"""The look_screen tool: a short description of the screen, rarely a second call."""

from __future__ import annotations

import os

import httpx

from ..runtime.vision_cache import Frame, VisionCache
from .vision import describe as describe_screen

LOOK_SCREEN = {
    "type": "function",
    "function": {
        "name": "look_screen",
        "description": "查看玩家当前的游戏画面。需要知道界面、位置、可见物体或文字时调用。",
        "parameters": {
            "type": "object",
            "properties": {
                "detail": {
                    "type": "string",
                    "enum": ["overview", "detail"],
                    "description": "overview 看整体界面；detail 看细小文字或地图细节。",
                }
            },
            "required": [],
        },
    },
}

SYSTEM_HINT = (
    "本轮有一张可通过 look_screen 查看、尚未附到消息里的游戏截图。"
    "已有本轮本机地图字段时，按给出的字段作答。"
    "其他问题依赖当前画面且已有证据不足时，先调用 look_screen，再按返回的可见细节作答。"
    "与画面无关时直接回应；工具未能确认时，说明缺少哪个画面细节。"
)


def enabled() -> bool:
    return os.getenv("COMPANION_VISION_TOOL", "1").strip() != "0"


def specs() -> list[dict]:
    return [LOOK_SCREEN]


async def run(
    client: httpx.AsyncClient, arguments: dict, frame: Frame, cache: VisionCache,
) -> tuple[str, str, bool]:
    """Return (description, cache reason, whether a model was called)."""
    detail = "detail" if arguments.get("detail") == "detail" else "overview"
    lookup = cache.lookup(frame, detail=detail)
    if lookup.hit:
        return lookup.description or "", lookup.reason, False
    text = await describe_screen(client, frame.jpeg, detail)
    cache.remember(frame, text, detail=detail)
    return text, lookup.reason, True
