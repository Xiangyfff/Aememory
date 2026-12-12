"""会话整理调度：每积累一批消息，走一遍记忆形成流水线。

抽取、评估、整合分别在 rag/formation 下，本模块只负责：何时跑、跑哪一批、
水位怎么记、失败了怎么办。
"""

from __future__ import annotations

import os

import httpx

from ...providers.openai_client import endpoint
from ..formation import extractor, manager
from ..models import Turn
from ..store import RagStore

BATCH = 8


def enabled() -> bool:
    return os.getenv("COMPANION_MEMORY_DIGEST", "1").strip() != "0"


def _complete(prompt: str) -> str:
    ep = endpoint("DIGEST", "gpt-4o-mini", "deepseek-chat")
    response = httpx.post(
        ep.chat_url,
        headers=ep.headers,
        json={
            "model": ep.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
            "max_tokens": 4000,
        },
        timeout=30.0,
    )
    response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"]


def pending(store: RagStore, batch: int = BATCH) -> list[tuple[str, int]]:
    with store.connect() as db:
        rows = db.execute(
            "SELECT session_id, MAX(ord) AS last FROM turns GROUP BY session_id"
        ).fetchall()
    waiting = []
    for row in rows:
        watermark = int(store.setting(f"digest.{row['session_id']}") or 0)
        if row["last"] - watermark >= batch:
            waiting.append((row["session_id"], watermark))
    return waiting


def _turns(store: RagStore, session_id: str, after: int, limit: int) -> list[Turn]:
    with store.connect() as db:
        rows = db.execute(
            "SELECT * FROM turns WHERE session_id=? AND ord>? ORDER BY ord LIMIT ?",
            (session_id, after, limit),
        ).fetchall()
    return [
        Turn(turn_id=row["turn_id"], session_id=row["session_id"], ord=row["ord"],
             role=row["role"], content=row["content"], ts=row["ts"], scene=row["scene"])
        for row in rows
    ]


def run(store: RagStore, complete=None, force: bool = False, batch: int = BATCH) -> dict:
    stats = {"sessions": 0, "events": 0, "memories": 0, "candidates": 0, "failed": 0}
    if not enabled():
        return stats
    generation = store.memory_generation
    for session_id, watermark in pending(store, 1 if force else batch):
        turns = _turns(store, session_id, watermark, 20 if force else batch)
        if not turns:
            continue
        stats["sessions"] += 1
        try:
            raw = (complete or _complete)(extractor.build_prompt(turns))
            data = extractor.parse(raw, turns)
            with store.memory_lock:
                if generation != store.memory_generation:
                    break
                written = manager.apply(store, session_id, turns, data)
                store.set_setting(f"digest.{session_id}", str(turns[-1].ord))
        except Exception as error:  # noqa: BLE001 - 整理失败等下一批
            stats["failed"] += 1
            with store.memory_lock:
                if generation != store.memory_generation:
                    break
                store.set_setting("digest.last_error", f"{type(error).__name__}: {error}"[:300])
            continue
        stats["events"] += written["events"]
        stats["memories"] += written["promoted"]
        stats["candidates"] += written["held"]
    return stats
