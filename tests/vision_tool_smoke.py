"""Tool-loop regressions for speech output, result replay, and the tool limit."""

import asyncio
import base64
from io import BytesIO
from time import time_ns
from copy import deepcopy
import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from PIL import Image
from fastapi import HTTPException
from companion_engine.runtime import turn_service as turns

from companion_engine.providers import vision_tools
from companion_engine.providers.chat import generate_reply
from companion_engine.runtime.vision_cache import CELLS, Frame, VisionCache

os.environ.setdefault("COMPANION_VISION_API_KEY", "test-key")
os.environ.setdefault("COMPANION_VISION_BASE_URL", "https://vision.example/v1")
os.environ.setdefault("COMPANION_VISION_MODEL", "fake-vision")

TOOL_ROUND = [
    {"choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [
        {"index": 0, "id": "call_1", "type": "function", "function": {"name": "look_screen", "arguments": ""}}]}}]},
    {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": "{\"detail\": "}}]}}]},
    {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": "\"overview\"}"}}]}}]},
    {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
]

ANSWER_ROUND = [
    {"choices": [{"index": 0, "delta": {"role": "assistant", "content": "这是"}}]},
    {"choices": [{"index": 0, "delta": {"content": "地图界面。"}}]},
    {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
]


def sse(events):
    return "".join(f"data: {json.dumps(event, ensure_ascii=False)}\n\n" for event in events) + "data: [DONE]\n\n"


def context():
    return SimpleNamespace(
        system_rules="你是游戏伙伴。", history=[], image=None,
        question_text=lambda: "这是哪里？",
        budget_report=SimpleNamespace(output_tokens=200),
    )


async def check_cache_respects_frame_and_requested_detail():
    cache = VisionCache()
    first = Frame(b"first", "map", bytes(CELLS * 3))
    moved = Frame(b"moved", "map", bytes([255]) * (CELLS * 3))
    describe = AsyncMock(side_effect=["地图概览", "地图细节", "新区域细节"])
    async with httpx.AsyncClient() as client:
        with patch.object(vision_tools, "describe_screen", describe):
            assert (await vision_tools.run(client, {}, first, cache))[2]
            assert (await vision_tools.run(client, {"detail": "detail"}, first, cache))[0] == "地图细节"
            assert await vision_tools.run(client, {}, first, cache) == ("地图概览", "stable", False)
            assert await vision_tools.run(client, {"detail": "detail"}, moved, cache) == ("新区域细节", "changed", True)
    assert [call.args[1:] for call in describe.await_args_list] == [
        (first.jpeg, "overview"), (first.jpeg, "detail"), (moved.jpeg, "detail"),
    ]


async def check_tool_text_is_not_published():
    bodies = []
    preamble = {"choices": [{"index": 0, "delta": {"content": "让我看一下。"}}]}
    streams = [sse([preamble, *TOOL_ROUND]), sse(ANSWER_ROUND)]

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, text=streams[len(bodies) - 1],
                              headers={"content-type": "text/event-stream"})

    seen = []
    deltas = []

    async def run_tools(calls):
        assert not deltas, deltas
        seen.extend(call.name for call in calls)
        return [{"role": "tool", "tool_call_id": calls[0].id,
                 "content": "地图界面，左侧有传送点，标记在西边。"}]

    async def publish(delta):
        deltas.append(delta)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        answer = await generate_reply(client, context(), publish,
                                      tools=vision_tools.specs(), run_tools=run_tools)

    assert seen == ["look_screen"], seen
    assert answer == "这是地图界面。", answer
    assert deltas == [answer]
    assert len(bodies) == 2
    first, second = bodies
    assert first["tools"][0]["function"]["name"] == "look_screen"
    assert first["messages"][-1]["role"] == "user"
    roles = [message["role"] for message in second["messages"]]
    assert roles[-2:] == ["assistant", "tool"], roles
    assert second["messages"][-2]["tool_calls"][0]["function"]["name"] == "look_screen"
    assert second["messages"][-1]["content"].startswith("地图界面")
    assert second["messages"][-1]["tool_call_id"] == "call_1"


async def check_answer_after_tool_limit(*, streaming: bool):
    bodies = []
    seen = []
    deltas = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        number = len(bodies)
        assert body.get("stream", False) is streaming
        if number <= 3:
            assert "tools" in body
            call_id = f"call_{number}"
            if streaming:
                events = deepcopy(TOOL_ROUND)
                events[0]["choices"][0]["delta"]["tool_calls"][0]["id"] = call_id
                return httpx.Response(200, text=sse(events))
            return httpx.Response(200, json={"choices": [{"message": {
                "content": None,
                "tool_calls": [{"id": call_id, "function": {
                    "name": "look_screen", "arguments": '{"detail":"overview"}',
                }}],
            }}]})
        assert number == 4 and "tools" not in body
        assert "证据不足" in body["messages"][0]["content"]
        tool_results = [msg for msg in body["messages"] if msg["role"] == "tool"]
        assert [(msg["tool_call_id"], msg["content"]) for msg in tool_results] == [
            (f"call_{i}", f"画面证据 {i}") for i in range(1, 4)
        ]
        if streaming:
            return httpx.Response(200, text=sse(ANSWER_ROUND))
        return httpx.Response(200, json={"choices": [{"message": {"content": "这是地图界面。"}}]})

    async def run_tools(calls):
        call, = calls
        assert call.arguments == {"detail": "overview"}
        seen.append(call.id)
        return [{"role": "tool", "tool_call_id": call.id, "content": f"画面证据 {len(seen)}"}]

    async def publish(delta):
        deltas.append(delta)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        answer = await generate_reply(client, context(), publish if streaming else None,
                                      tools=vision_tools.specs(), run_tools=run_tools)
    assert len(bodies) == 4
    assert seen == ["call_1", "call_2", "call_3"]
    assert answer == "这是地图界面。"
    assert deltas == (["这是", "地图界面。"] if streaming else [])


async def check_no_tools_still_streams():
    deltas = []

    class AnswerStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            first = json.dumps(ANSWER_ROUND[0])
            yield f"data: {first}\n\n".encode()
            assert deltas == ["这是"], deltas
            yield sse(ANSWER_ROUND[1:]).encode()

    def handler(request: httpx.Request) -> httpx.Response:
        assert "tools" not in json.loads(request.content)
        return httpx.Response(200, stream=AnswerStream())

    async def publish(delta):
        deltas.append(delta)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        answer = await generate_reply(client, context(), publish)
    assert "".join(deltas) == answer == "这是地图界面。"


async def check_region_crop():
    from companion_engine.runtime.vision_region import crop_region, requested_region

    grid = Image.new("RGB", (300, 300))
    for i in range(9):
        x, y = i % 3 * 100, i // 3 * 100
        grid.paste((i * 28,) * 3, (x, y, x + 100, y + 100))
    buf = BytesIO()
    grid.save(buf, "JPEG")
    for i, position in enumerate(("左上角", "上方", "右上角", "左边", "中间", "右侧", "左下角", "底部", "右下方")):
        region = requested_region(f"背包{position}写的是什么？")
        with Image.open(BytesIO(crop_region(buf.getvalue(), region))) as view:
            assert abs(view.getpixel((view.width // 2, view.height // 2))[0] - i * 28) <= 2
    assert requested_region("左上角和右下角有什么") == "全图"
    assert crop_region(buf.getvalue(), "全图") == buf.getvalue()
    assert requested_region("这里有什么？") is None
    assert requested_region("右侧按钮怎么用？") is None
    assert requested_region("那右上角呢？") == "右上角"
    picture = Image.new("RGB", (320, 180), "red")
    picture.paste("blue", (0, 90, 160, 180))
    data = BytesIO()
    picture.save(data, "JPEG")
    session = turns.Conversation()
    now = time_ns() // 1_000_000
    world = SimpleNamespace(current_scene=lambda: "map", capture_id="test", captured_at=now,
                            current=SimpleNamespace(verified_at=now))
    requests = []

    def handler(request):
        content = json.loads(request.content)["messages"][0]["content"]
        assert "左下角" in content[0]["text"]
        jpeg = base64.b64decode(content[1]["image_url"]["url"].split(",")[1])
        with Image.open(BytesIO(jpeg)) as crop:
            assert crop.size == (160, 90) and crop.getpixel((80, 45))[2] > 240
        requests.append(request)
        if len(requests) == 3:
            return httpx.Response(503)
        if len(requests) == 4:
            session.closed.set()
        return httpx.Response(200, json={"choices": [{"message": {"content": f"蓝色图标{len(requests)}"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with patch.object(turns, "generate_reply", AsyncMock(return_value="收到")) as reply, \
                patch.object(turns, "read_media", AsyncMock(return_value=data.getvalue())), \
                patch.dict(os.environ, {"COMPANION_VISION_TOOL": "1"}):
            async def ask(question):
                await turns.run_turn(object(), session, question, world=world, client=client)
                return reply.await_args.args[1]

            await ask("地图右下角怎么走？")
            assert not requests and reply.await_args.kwargs["tools"]
            with patch.object(turns, "read_media", AsyncMock(return_value=b"\xff\xd8\xfftest-image")):
                invalid = await ask("现在画面左边有什么？")
                assert invalid.image is None and "无法确认" in invalid.question_text() and not requests
            for question, expected in [("呃，画面左下角有哪些图标？", "蓝色图标1"),
                                       ("嗯，对，地图左下角是什么？", "蓝色图标2"),
                                       ("左下角是啥？", "无法确认")]:
                world.current_scene = lambda: "inventory" if "画面" in question else "map"
                result = await ask(question)
                assert result.image is None and expected in result.question_text()
                assert not reply.await_args.kwargs["tools"]
            try:
                await ask("左下角有什么？")
            except HTTPException as exc:
                assert exc.status_code == 409
            else:
                raise AssertionError("closed session published stale evidence")
            assert len(requests) == 4 and reply.await_count == 5


async def main() -> int:
    await check_region_crop()
    await check_tool_text_is_not_published()
    await check_answer_after_tool_limit(streaming=True)
    await check_answer_after_tool_limit(streaming=False)
    await check_no_tools_still_streams()
    await check_cache_respects_frame_and_requested_detail()
    print("Tool text isolation, tool-limit fallback, plain streaming and vision cache passed.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
