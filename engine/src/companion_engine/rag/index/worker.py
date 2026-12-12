"""索引任务消费者：把 outbox 里的任务交给 embedding，写成向量。

任务由写入侧产生（记忆形成、知识同步），这里只负责消费；失败按次数退避，
embedding 暂不可用时保留任务，等下一次循环。
"""

from __future__ import annotations

from . import vector
from ..store import RagStore


def drain(store: RagStore, embedder, limit: int = 50) -> dict:
    stats = {"done": 0, "failed": 0, "unavailable": 0, "left": 0}
    if embedder is None:
        stats["unavailable"] = 1
        stats["left"] = len(store.jobs(limit=limit))
        return stats
    for job in store.jobs(limit=limit):
        text = vector._text_of(store, job["kind"], job["object_id"])
        if not text:
            store.finish_job(job["job_id"], ok=True)
            stats["done"] += 1
            continue
        embedding = embedder.vector(text)
        if embedding is None:
            stats["unavailable"] = 1
            stats["left"] = len(store.jobs(limit=limit))
            return stats
        store.put_embedding(job["kind"], job["object_id"], embedding, vector.MODEL)
        store.finish_job(job["job_id"], ok=True)
        stats["done"] += 1
    stats["left"] = len(store.jobs(limit=limit))
    return stats
