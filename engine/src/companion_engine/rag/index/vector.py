"""向量索引：把知识切片、事件、记忆写进 vec 表或 BLOB 列。"""

from __future__ import annotations

from ..store import RagStore

MODEL = "BAAI/bge-small-zh-v1.5:1"


def _text_of(store: RagStore, object_type: str, object_id: str) -> str | None:
    if object_type == "chunk":
        row = store.chunk(object_id)
        return row["content"] if row else None
    with store.connect() as db:
        if object_type == "event":
            row = db.execute("SELECT title, summary FROM events WHERE event_id=?", (object_id,)).fetchone()
            return f"{row['title']}。{row['summary']}" if row else None
        row = db.execute("SELECT content FROM memories WHERE memory_id=?", (object_id,)).fetchone()
        return row["content"] if row else None


def unindexed(store: RagStore, kind: str, limit: int = 200) -> list[str]:
    table, key, _ = RagStore.EMBED_TABLES[kind]
    with store.connect() as db:
        rows = db.execute(
            f"SELECT {key} AS id FROM {table} t WHERE NOT EXISTS ("
            f"  SELECT 1 FROM index_map m WHERE m.object_type=? AND m.object_id = t.{key} AND m.model = ?)"
            f" LIMIT ?",
            (kind, MODEL, limit),
        ).fetchall()
        return [row["id"] for row in rows]


def index_pending(store: RagStore, embedder, limit: int = 200) -> dict[str, int]:
    """把未索引对象补齐；embedder 不可用时返回 unavailable 而不抛异常。"""
    stats = {"chunk": 0, "event": 0, "memory": 0, "unavailable": 1 if embedder is None else 0}
    for kind in ("chunk", "event", "memory"):
        for object_id in unindexed(store, kind, limit):
            text = _text_of(store, kind, object_id)
            if not text:
                continue
            vector = embedder.vector(text) if embedder is not None else None
            if vector is None:
                stats["unavailable"] = 1
                return stats
            store.put_embedding(kind, object_id, vector, MODEL)
            stats[kind] += 1
    return stats
