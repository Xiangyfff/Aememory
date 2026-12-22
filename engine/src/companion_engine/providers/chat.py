"""对话模型：消息拼装、流式与非流式生成、工具循环。"""

from __future__ import annotations

import base64
import json
import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx

from ..context.builder import AgentContext
from ..diagnostics import report
from . import openai_client


_INVALID_TEXT = re.compile(r"[\ufffd\ud800-\udfff\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def checked_text(text: str) -> str:
    if not isinstance(text, str) or _INVALID_TEXT.search(text):
        report(stage="answer_text_invalid", error="invalid_unicode",
               chars=len(text) if isinstance(text, str) else 0)
        raise ValueError("Invalid response text")
    return text


@dataclass(slots=True)
class ToolCall:
    id: str
    name: str
    arguments: dict = field(default_factory=dict)


def parse_arguments(raw: str) -> dict:
    if not raw.strip():
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


MAX_STREAMED_ANSWER = 1200
MAX_TOOL_ROUNDS = 3
TOOL_USE_RULE = (
    "需要查证时，通过接口发出实际的工具调用（tool_calls），该次消息的正文留空。"
    "工具结果只作事实依据，保留角色视角和说话习惯，用自己的话回答，别照读条目和来源编号。正文只放给玩家说的话，"
    "不要写工具名、调用计划、括号动作或模拟工具返回。无需查证时直接回答。"
    "资料不足时不要用现实常识、相似名称或猜测补出游戏内地点、人物和剧情，直接说明不知道。"
)
TOOL_LIMIT_RULE = (
    "本轮工具查询已结束。请根据已取得的证据，保持角色口吻，直接回答玩家。"
    "如果证据不足，请明确说明哪些信息无法确认，不要补写游戏内地点、人物或剧情。"
)


def build_messages(context: AgentContext) -> list[dict]:
    messages = [{"role": "system", "content": context.system_rules}]
    for question, answer in context.history:
        messages.extend([
            {"role": "user", "content": question},
            {"role": "assistant", "content": answer},
        ])
    question = context.question_text()
    image = context.image
    if image is None:
        messages.append({"role": "user", "content": question})
        return messages
    encoded_image = base64.b64encode(image).decode("ascii")
    messages.append({
        "role": "user",
        "content": [
            {"type": "text", "text": question},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded_image}"}},
        ],
    })
    return messages


def bounded_request(body: dict, limit: int) -> dict:
    """发送前核算文本、工具定义及完整工具往返。图像载荷单独受媒体大小限制。"""
    messages = list(body["messages"])

    def size():
        rows = [{**m, "content": m["content"][0]["text"]} if isinstance(m.get("content"), list) else m
                for m in messages]
        return len(json.dumps({**body, "messages": rows}, ensure_ascii=False, separators=(",", ":")).encode())

    while size() > limit and len(messages) > 3 and messages[1]["role"] == "user" and (
            messages[2]["role"] == "assistant" and not messages[2].get("tool_calls")):
        del messages[1:3]
    used = size()
    report(stage="request_budget", used=used, limit=limit)
    if used > limit:
        raise ValueError("Model request text budget exceeded")
    return {**body, "messages": messages}


async def generate_reply(client, context, publish=None, tools: list[dict] | None = None,
                         run_tools: Callable[[list[ToolCall]], Awaitable[list[dict]]] | None = None):
    prefix = "CHAT" if os.getenv("COMPANION_CHAT_MODEL", "").strip() else "VISION"
    api = openai_client.endpoint(prefix, "gpt-4.1-mini", "deepseek-flash")
    url_endpoint = api.chat_url
    headers = api.headers
    messages = build_messages(context)
    body = {"model": api.model, "messages": messages}
    # 组装预算之外另留工具 schema、函数参数和多轮证据空间。
    wire_limit = 24 * 1024 if tools else 16 * 1024
    if api.ark:
        body["max_tokens"] = context.budget_report.output_tokens
        if os.getenv(f"COMPANION_{prefix}_THINKING", "").strip().lower() == "disabled":
            body["thinking"] = {"type": "disabled"}
    elif api.base_url == openai_client.DEEPSEEK_URL:
        # The tool loop replays tool calls and results without reasoning_content.
        body["thinking"] = {"type": "disabled"}
        body["max_tokens"] = context.budget_report.output_tokens
    if not tools or run_tools is None:
        return await _generate_answer(client, url_endpoint, headers, bounded_request(body, wire_limit), publish)
    messages[0]["content"] += f"\n{TOOL_USE_RULE}"
    tool_body = {**body, "tools": tools}
    for _ in range(MAX_TOOL_ROUNDS):
        tool_body = bounded_request(tool_body, wire_limit)
        if publish is not None:
            answer, calls = await stream_with_tools(client, url_endpoint, headers, tool_body)
        else:
            answer, calls = await call_with_tools(client, url_endpoint, headers, tool_body)
        checked_text(answer)
        if not calls:
            if not answer:
                raise ValueError("Empty answer")
            if publish is not None:
                await publish(answer)
            return answer
        results = await run_tools(calls)
        messages = [*messages, {
            "role": "assistant",
            "content": answer,
            "tool_calls": [
                {"id": call.id, "type": "function",
                 "function": {"name": call.name, "arguments": json.dumps(call.arguments, ensure_ascii=False)}}
                for call in calls
            ],
        }, *results]
        tool_body = {**body, "messages": messages, "tools": tools}
    # The final request carries the tool results but exposes no callable tools.
    final_system = {"role": "system", "content": f"{context.system_rules}\n{TOOL_LIMIT_RULE}"}
    final_body = {**body, "messages": [final_system, *messages[1:]]}
    return await _generate_answer(client, url_endpoint, headers, bounded_request(final_body, wire_limit), publish)


async def _generate_answer(client, url, headers, body, publish) -> str:
    if publish is not None:
        answer = await stream_vision(client, url, headers, body, publish)
    else:
        response = await client.post(url, headers=headers, json=body)
        response.raise_for_status()
        answer = (response.json()["choices"][0]["message"]["content"] or "").strip()
    if not answer:
        raise ValueError("Empty answer")
    return checked_text(answer)


def _collect_calls(slots: dict[int, dict]) -> list[ToolCall]:
    calls = []
    for index in sorted(slots):
        slot = slots[index]
        if not slot["name"]:
            continue
        calls.append(ToolCall(slot["id"] or f"call_{index}", slot["name"], parse_arguments(slot["arguments"])))
    return calls


async def call_with_tools(client, url: str, headers: dict, body: dict) -> tuple[str, list[ToolCall]]:
    response = await client.post(url, headers=headers, json=body)
    response.raise_for_status()
    message = response.json()["choices"][0]["message"]
    slots = {
        index: {
            "id": call.get("id", ""),
            "name": (call.get("function") or {}).get("name", ""),
            "arguments": (call.get("function") or {}).get("arguments", ""),
        }
        for index, call in enumerate(message.get("tool_calls") or [])
    }
    return (message.get("content") or "").strip(), _collect_calls(slots)


async def stream_with_tools(
    client: httpx.AsyncClient, url: str, headers: dict, body: dict,
) -> tuple[str, list[ToolCall]]:
    # A tool call can arrive after content, so the caller publishes only final answers.
    parts = []
    length = 0
    slots: dict[int, dict] = {}
    finish = None
    async with client.stream("POST", url, headers=headers, json={**body, "stream": True}) as response:
        response.raise_for_status()
        # SSE is UTF-8 even when a gateway advertises a legacy charset.
        response.encoding = "utf-8"
        async for line in response.aiter_lines():
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            event = json.loads(payload)
            if event.get("error"):
                raise ValueError("Stream reported an error")
            for choice in event.get("choices", []):
                if choice.get("index", 0) != 0:
                    continue
                delta = choice.get("delta") or {}
                content = delta.get("content")
                if content:
                    checked_text(content)
                    length += len(content)
                    if length > MAX_STREAMED_ANSWER:
                        raise ValueError("Streamed answer exceeds size limit")
                    parts.append(content)
                for call in delta.get("tool_calls") or []:
                    slot = slots.setdefault(call.get("index", 0), {"id": "", "name": "", "arguments": ""})
                    if call.get("id"):
                        slot["id"] = call["id"]
                    function = call.get("function") or {}
                    if function.get("name"):
                        slot["name"] = function["name"]
                    if function.get("arguments"):
                        slot["arguments"] += function["arguments"]
                if choice.get("finish_reason"):
                    finish = choice["finish_reason"]
    calls = _collect_calls(slots)
    if calls:
        return "".join(parts).strip(), calls
    if finish != "stop":
        raise ValueError("Stream ended before a complete answer")
    return "".join(parts).strip(), []


async def stream_vision(
    client: httpx.AsyncClient, url: str, headers: dict, body: dict, publish: Callable[[str], Awaitable[None]],
) -> str:
    """不带工具时的流式回答。"""
    parts = []
    length = 0
    finish = None
    async with client.stream("POST", url, headers=headers, json={**body, "stream": True}) as response:
        response.raise_for_status()
        # SSE is UTF-8 even when a gateway advertises a legacy charset.
        response.encoding = "utf-8"
        async for line in response.aiter_lines():
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            event = json.loads(payload)
            if event.get("error"):
                raise ValueError("Stream reported an error")
            for choice in event.get("choices", []):
                if choice.get("index", 0) != 0:
                    continue
                content = choice.get("delta", {}).get("content")
                if content:
                    checked_text(content)
                    length += len(content)
                    if length > MAX_STREAMED_ANSWER:
                        raise ValueError("Streamed answer exceeds size limit")
                    parts.append(content)
                    await publish(content)
                if choice.get("finish_reason"):
                    finish = choice["finish_reason"]
    if finish != "stop":
        raise ValueError("Stream ended before a complete answer")
    return "".join(parts).strip()
