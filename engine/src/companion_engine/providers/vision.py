"""视觉描述：把一张截图变成一小段文字，供 look_screen 工具使用。"""

from __future__ import annotations

import base64

import httpx

from . import openai_client

PROMPT = (
    "你是游戏画面观察员。用一两句话描述画面：当前是什么界面、可见的关键文字/物体/敌人/任务目标。"
    "只描述看到的，不推测玩家意图，不评价画面好坏。"
)
MAX_DESCRIPTION = 160


async def describe(client: httpx.AsyncClient, jpeg: bytes, detail: str = "overview") -> str:
    api = openai_client.endpoint("VISION", "gpt-4.1-mini", "deepseek-flash")
    hint = "需要时放大细节，尽量读出小字。" if detail == "detail" else "先给整体，再补关键细节。"
    if detail.startswith("region:"):
        hint = (f"这是当前游戏画面的{detail.removeprefix('region:')}。读出可见文字、数字，按位置描述物体、图标外观和按键。"
                "功能不确定时只说外观，模糊的部分单独说明。")
    encoded = base64.b64encode(jpeg).decode("ascii")
    body = {
        "model": api.model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": f"{PROMPT}{hint}"},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}},
            ],
        }],
        "max_tokens": 200,
    }
    if api.ark:
        body["thinking"] = {"type": "disabled"}
    response = await client.post(api.chat_url, headers=api.headers, json=body)
    response.raise_for_status()
    text = (response.json()["choices"][0]["message"]["content"] or "").strip()
    if not text:
        raise ValueError("Empty screen description")
    return text[:MAX_DESCRIPTION]
