"""候选抽取：模型只提建议，不直接写库。

输出两类东西：事件（发生过什么）与候选记忆（可能值得长期记住的结论）。
"""

from __future__ import annotations

import difflib
import json
import re

from ..ingest.memory import similar

MAX_CANDIDATES = 4
MAX_SUMMARY = 60
_VAGUE = re.compile(r"^(?:用户|玩家|对方|我们|他|她)?(?:提到|表示|询问|问起|聊到|聊了|讨论|谈到|回复|回答)")
MAX_EVENTS = 4
MEMORY_TYPES = ("preference", "fact", "commitment", "procedural")
OPERATIONS = ("ADD", "UPDATE", "MERGE", "SUPERSEDE", "REJECT")

PROMPT = """你在整理一段游戏陪伴对话，把"真正发生过的事"记成经历，把"值得长期记住的结论"记成候选。

经历的标准：有动作、有对象或地点、能看出结果。不是"聊到了什么"，而是"做了什么、发生了什么"。
反例（禁止这样写）：用户在聊饰品、玩家询问了打法、用户表示喜欢简单角色。
正例：在石巨人那里灭了一次，改成先清小怪后过了；玩家嫌操作太复杂，换回了简单角色。

输出 JSON，不要解释：
{{"events":[{{"title":"不超过十二个字的事件名","summary":"谁在哪做了什么、结果如何，一句话",
   "quote":"原文片段","turn":序号,"event_time":"YYYY-MM-DD 或空","outcome":"结果或空"}}],
 "candidates":[{{"memory_type":"preference|fact|commitment|procedural","subject":"三到六个字的主题",
   "content":"一句可复述的记忆","quote":"原文片段","turn":序号,"importance":0.5,"durability":0.8,
   "explicitness":0.8,"operation":"ADD|UPDATE|MERGE|SUPERSEDE|REJECT","temporal_scope":"durable|session|temporary"}}],
 "links":[[候选下标,事件下标]]}}

规则：
- 只以玩家说的话为依据，助手的话只用来判断结果；
- quote 复制原文的一小段，不要改写；
- event_time 只在玩家明确说了日期或可推定的相对日期时填（"昨天""周六"换算成具体日期），否则留空；
- summary 必须是叙事句，禁止"用户提到/玩家表示/讨论了/询问了"这类空话；
- 一轮里只记真正发生的事，寒暄、客套、重复内容不记；
- 不抽性别、年龄、健康、政治等敏感属性；
- 一次性寒暄、临时抱怨、重复内容不要提候选，或 operation 给 REJECT；
- 同一主题重复出现只留一条；新说法推翻旧说法时 operation 给 SUPERSEDE；
- 最多 {max_candidates} 条候选、{max_events} 条经历。

对话：
{lines}
"""


def build_prompt(turns: list) -> str:
    lines = "\n".join(f"[{index}] {turn.role}: {turn.content}" for index, turn in enumerate(turns))
    return PROMPT.format(max_candidates=MAX_CANDIDATES, max_events=MAX_EVENTS, lines=lines)


def decode(raw: str) -> dict:
    text = raw.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    if fenced:
        text = fenced.group(1)
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("模型输出不是 JSON 对象")
    return data


def _number(value, default: float) -> float:
    try:
        return min(1.0, max(0.0, float(value)))
    except (TypeError, ValueError):
        return default


_SENTENCE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")


def _resolve(quote: str, text: str) -> tuple[str, float]:
    """把模型引文落回原文：逐字 1.0，去标点 0.8，近似句 0.6，否则 0。"""
    if quote and quote in text:
        return quote, 1.0
    compact = re.sub(r"\s+", "", quote)
    if compact and f" {compact} " in f" {re.sub(r'\s+', '', text)} ":
        return quote, 0.8
    best, strength = "", 0.0
    compact_quote = re.sub(r"\s+", "", quote)
    for sentence in _SENTENCE.findall(text):
        plain = sentence.strip()
        if compact_quote and compact_quote in re.sub(r"\s+", "", plain):
            return plain[:80], 0.8
        score = max(similar(plain, quote), difflib.SequenceMatcher(None, plain, quote).ratio())
        if score > strength:
            best, strength = sentence.strip(), score
    if best and strength >= 0.6:
        return best[:80], 0.6
    return "", 0.0


def parse(raw: str, turns: list) -> dict:
    """洗成可评估的结构；引文不在原文里的条目直接丢弃。"""
    data = decode(raw)
    events = []
    for item in data.get("events") or []:
        if not isinstance(item, dict):
            continue
        index = item.get("turn")
        if not isinstance(index, int) or not 0 <= index < len(turns):
            continue
        quote = str(item.get("quote") or "").strip()
        summary = str(item.get("summary") or "").strip()
        quote, strength = _resolve(quote, turns[index].content)
        if not quote or not summary or strength < 0.6:
            continue
        if _VAGUE.match(summary):
            continue
        title = str(item.get("title") or "").strip()[:12] or summary[:12]
        when = str(item.get("event_time") or "").strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", when):
            when = ""
        events.append({
            "title": title,
            "summary": summary[:MAX_SUMMARY],
            "quote": quote[:80],
            "turn": index,
            "event_time": when,
            "outcome": str(item.get("outcome") or "").strip()[:40],
        })
        if len(events) >= MAX_EVENTS:
            break
    candidates = []
    for item in data.get("candidates") or []:
        if not isinstance(item, dict):
            continue
        index = item.get("turn")
        if not isinstance(index, int) or not 0 <= index < len(turns):
            continue
        quote = str(item.get("quote") or "").strip()
        content = str(item.get("content") or "").strip()
        subject = str(item.get("subject") or "").strip()
        memory_type = str(item.get("memory_type") or "").strip()
        operation = str(item.get("operation") or "ADD").strip().upper()
        if memory_type not in MEMORY_TYPES or not quote or not content or not subject:
            continue
        if operation not in OPERATIONS:
            operation = "ADD"
        quote, strength = _resolve(quote, turns[index].content)
        if not quote or strength < 0.6:
            continue
        candidates.append({
            "memory_type": memory_type,
            "subject": subject[:8],
            "content": content[:120],
            "quote": quote[:80],
            "turn": index,
            "importance": _number(item.get("importance"), 0.5),
            "durability": _number(item.get("durability"), 0.7),
            "explicitness": _number(item.get("explicitness"), 0.7),
            "operation": operation,
            "quote_strength": strength,
            "temporal_scope": str(item.get("temporal_scope") or "durable")[:12],
        })
        if len(candidates) >= MAX_CANDIDATES:
            break
    links = []
    for pair in data.get("links") or []:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            candidate, event = pair
            if isinstance(candidate, int) and isinstance(event, int):
                if 0 <= candidate < len(candidates) and 0 <= event < len(events):
                    links.append((candidate, event))
    return {"events": events, "candidates": candidates, "links": links}
