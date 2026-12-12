"""OpenAI 兼容接口的唯一出口。

地址、鉴权头和对话 URL 只在这里拼一次，别处一律拿 ``Endpoint``。
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from fastapi import HTTPException

ARK_URL = "https://ark.cn-beijing.volces.com/api/v3"
DEEPSEEK_URL = "https://api.deepseek.com/v1"


@dataclass(frozen=True, slots=True)
class Endpoint:
    base_url: str
    key: str
    model: str

    @property
    def ark(self) -> bool:
        """火山方舟要额外的 thinking 开关与 max_tokens 约束。"""
        return self.base_url == ARK_URL

    @property
    def chat_url(self) -> str:
        return f"{self.base_url}/chat/completions"

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.key}"}


def endpoint(prefix: str, openai_model: str, deepseek_model: str) -> Endpoint:
    """先看 COMPANION_<PREFIX>_*，再退回 DeepSeek/OpenAI 的默认值。"""
    deepseek_key = os.getenv("DEEPSEEK_API_KEY")
    base_url = os.getenv(
        f"COMPANION_{prefix}_BASE_URL",
        DEEPSEEK_URL if deepseek_key else "https://api.openai.com/v1",
    ).rstrip("/")
    deepseek = base_url == DEEPSEEK_URL
    key = os.getenv(f"COMPANION_{prefix}_API_KEY") or (
        deepseek_key if deepseek else os.getenv("OPENAI_API_KEY")
    )
    if not key:
        raise HTTPException(503, "模型服务尚未配置。请在项目根目录的 .env 配置 API Key 后重启。")
    model = os.getenv(f"COMPANION_{prefix}_MODEL", deepseek_model if deepseek else openai_model)
    return Endpoint(base_url, key, model)
