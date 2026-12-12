"""把同一个游戏知识库和独立的玩家记忆暴露为模型工具。"""

from __future__ import annotations

import json
import os

from ..rag.search import search_hybrid, search_memories

MAX_LIMIT = 5
MAX_CHARS = 900
DEFAULT_GAME = "generic"
KNOWLEDGE_SCOPES = {
    "search_gameplay": ("角色攻略", "机制指南", "图鉴属性"),
    "search_game_lore": ("世界书", "角色关系", "图鉴简介"),
}

SPECS = [
    {
        "type": "function",
        "function": {
            "name": "search_gameplay",
            "description": (
                "查游戏怎么玩：装备与配队、技能和战斗机制、材料、地图操作、版本规则。"
                "同时问世界观时也调用 search_game_lore，查齐后逐项回答。"
                "按玩家给定的条件选用资料，查不到就说明缺少依据。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "具体玩法问题，保留游戏名、角色名和版本"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_game_lore",
            "description": (
                "查游戏世界观、地点背景、原作剧情、人物关系和角色在原作中的经历，"
                "例如你最初的纸飞机在哪折的、远航星讲了什么、你怎么看椿。"
                "这类问题缺资料时先调用再回答；把「你」写成所扮演角色的名字。"
                "同时问玩法时也调用 search_gameplay，查齐后逐项回答。"
                "按玩家的剧透要求回答，查不到就说明缺少依据。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "保留题目中的角色、对象、地点或篇名"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_personal_memory",
            "description": (
                "玩家问以前的经历、偏好、约定或称呼，且当前对话没有足够依据时调用。"
                "返回记录中的经历、记忆和相关原话。查不到时说明没有找到记录或请玩家补充。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "要回忆的主题或关键词"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
]

NAMES = frozenset(spec["function"]["name"] for spec in SPECS)


def enabled() -> bool:
    return os.getenv("COMPANION_RAG_TOOLS", "1").strip() != "0"


def game_id() -> str:
    return os.getenv("COMPANION_GAME_ID", DEFAULT_GAME).strip() or DEFAULT_GAME


def specs(store) -> list[dict]:
    return list(SPECS) if store is not None and enabled() else []


def _arguments(raw: str | dict) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def result_limit(data: dict) -> int:
    try:
        value = int(data.get("limit", 3))
    except (TypeError, ValueError):
        value = 3
    return max(1, min(MAX_LIMIT, value))


def _knowledge(store, query: str, limit: int, sources: list[dict] | None = None,
               trace: dict | None = None, *, categories: tuple[str, ...]) -> str:
    trace = trace if trace is not None else {}
    items = search_hybrid(store, getattr(store, "embedder", None), query,
                          game_id=game_id(), limit=limit, trace=trace, categories=categories)
    if not items:
        return "没有查到相关游戏知识，不要编造，直接说明不知道。"
    seen = {item.get("url") for item in sources or ()}
    lines: list[str] = []
    remaining = MAX_CHARS
    for index, item in enumerate(items, 1):
        title = item.entry_name or item.title
        version = f"（版本 {item.version}）" if item.version and item.version != "未知" else ""
        prefix = f"[{index}] {title}{version}："
        if remaining <= len(prefix):
            break
        excerpt = item.content[:remaining - len(prefix)]
        lines.append(prefix + excerpt)
        remaining -= len(lines[-1]) + 1
        if sources is not None and item.source_url and item.source_url not in seen:
            seen.add(item.source_url)
            sources.append({
                "title": title, "url": item.source_url,
                "version": item.version or "未知", "revision": item.revision or "未知",
            })
    return "\n".join(lines)


def _personal(store, query: str, limit: int, used: list[str] | None = None) -> str:
    lines: list[str] = []
    events = store.search_events_fts(query, limit=limit) if hasattr(store, "search_events_fts") else []
    for event in events:
        when = str(event.get("event_time") or "")[:10]
        lines.append(f"[经历] {event['summary']}（{when}）")
        for memory in store.memories_for_event(event["event_id"], limit=1):
            lines.append(f"  当时说：「{memory['content']}」")
    for memory in search_memories(store, query, limit=limit):
        lines.append(f"[记忆] {memory.title}：{memory.content}")
        if used is not None:
            used.append(memory.source_id)
    if not lines:
        return "没有查到相关个人记忆，不要编造，直接说明不知道。"
    return "\n".join(lines)[:MAX_CHARS]


def run(store, name: str, arguments: str | dict, used: list[str] | None = None,
        sources: list[dict] | None = None, trace: dict | None = None) -> str:
    data = _arguments(arguments)
    query = str(data.get("query") or "").strip()
    if len(query) < 2:
        return "查询太短，请给出更具体的关键词。"
    limit = result_limit(data)
    if name in KNOWLEDGE_SCOPES:
        return _knowledge(store, query, limit, sources, trace, categories=KNOWLEDGE_SCOPES[name])
    if name == "search_personal_memory":
        return _personal(store, query, limit, used)
    raise KeyError(name)
