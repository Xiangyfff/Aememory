"""语音合成：只用云端豆包 WebSocket。

本地 sherpa 与 GPT-SoVITS 两条路径已按 2026-12-08 的决定移除，
需要时从 git 历史取回（c7eae41 及之前）。
"""

import httpx

from .doubao_tts import SAMPLE_RATE, pcm_chunks as doubao_chunks

__all__ = ["SAMPLE_RATE", "pcm_chunks"]


async def pcm_chunks(text: str, *, client: httpx.AsyncClient | None = None):
    """合成一段文本，按到达顺序产出 24 kHz / 16 bit / 单声道 PCM。"""
    async for chunk in doubao_chunks(text):
        yield chunk
