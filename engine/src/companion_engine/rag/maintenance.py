"""知识库维护：去重合并、纠错重灌、过期清理、体积体检。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .store import RagStore, now_iso

RETENTION_DAYS = 365
STALE_DAYS = 180
FADE_DAYS = 30
FADE_MAX_IMPORTANCE = 0.5
MAX_REPORT = 20


@dataclass(frozen=True)
class DuplicateGroup:
    content: str
    chunk_ids: tuple[str, ...]


def duplicate_chunks(store: RagStore, game_id: str | None = None) -> list[DuplicateGroup]:
    """同一段文字在多个文档/标题下重复出现的情况。"""
    sql = (
        "SELECT chunk.content AS content, GROUP_CONCAT(chunk.chunk_id) AS ids"
        " FROM chunks chunk JOIN documents doc ON doc.document_id = chunk.document_id"
    )
    params: list = []
    if game_id:
        sql += " WHERE doc.game_id = ?"
        params.append(game_id)
    sql += " GROUP BY chunk.content HAVING COUNT(*) > 1 ORDER BY COUNT(*) DESC LIMIT ?"
    params.append(MAX_REPORT)
    with store.connect() as db:
        rows = db.execute(sql, params).fetchall()
        return [DuplicateGroup(content=row["content"], chunk_ids=tuple(row["ids"].split(","))) for row in rows]


def merge_duplicates(store: RagStore, game_id: str | None = None) -> dict:
    """每组重复只保留第一条，其余删除；返回清理数量。"""
    removed = 0
    for group in duplicate_chunks(store, game_id):
        extra = group.chunk_ids[1:]
        with store.connect() as db:
            db.executemany("DELETE FROM chunks WHERE chunk_id = ?", [(chunk_id,) for chunk_id in extra])
        removed += len(extra)
    return {"groups": len(duplicate_chunks(store, game_id)), "removed": removed, "at": now_iso()}


def expire_memories(store: RagStore, days: int = RETENTION_DAYS) -> int:
    """超过保存期限且不再被回顾的记忆置为 expired（不物理删除，保留可追溯）。"""
    cutoff = (datetime.now().astimezone() - timedelta(days=days)).isoformat()
    with store.connect() as db:
        cursor = db.execute(
            "UPDATE memories SET status='expired', updated_at=?"
            " WHERE status='active' AND COALESCE(last_recalled_at, created_at) < ?",
            (now_iso(), cutoff),
        )
        return cursor.rowcount


def start_sweep(store: RagStore, interval_hours: int = 6) -> None:
    """启动时体检一次，之后每隔几小时再跑，让久不用的记忆自然下沉。"""
    import threading
    import time

    def loop() -> None:
        while True:
            try:
                archived = fade_memories(store)
                expired = expire_memories(store)
            except (OSError, ValueError) as exc:
                print(f"[rag] memory sweep failed: {type(exc).__name__}", flush=True)
            else:
                print(f"[rag] memory sweep archived={archived} expired={expired}", flush=True)
            time.sleep(max(1, interval_hours) * 3600)

    threading.Thread(target=loop, name="rag-memory-sweep", daemon=True).start()


def touch_after_use(store: RagStore, memory_ids) -> int:
    """回答用上了这些记忆：刷新最近使用时间、次数加一、重要度微涨。"""
    return store.touch_memories(memory_ids)


def fade_memories(store: RagStore, days: int = FADE_DAYS,
                  max_importance: float = FADE_MAX_IMPORTANCE) -> int:
    """久未使用且不重要的记忆归档：不删除，列表里仍能看到。"""
    cutoff = (datetime.now().astimezone() - timedelta(days=days)).isoformat()
    stale = store.stale_memories(cutoff, max_importance)
    return store.archive_memories(stale)


def stale_documents(store: RagStore, days: int = STALE_DAYS) -> list[dict]:
    cutoff = (datetime.now().astimezone() - timedelta(days=days)).isoformat()
    with store.connect() as db:
        rows = db.execute(
            "SELECT document_id, game_id, title, source, updated_at FROM documents"
            " WHERE updated_at < ? ORDER BY updated_at LIMIT ?",
            (cutoff, MAX_REPORT),
        ).fetchall()
        return [dict(row) for row in rows]


def correct_document(store: RagStore, game_id: str, rel_path: str, markdown: str, title: str = "") -> dict:
    """纠错：用新正文重灌同一路径，旧 chunk 全量替换，版本号加一。"""
    from .ingest.documents import parse_markdown

    document, chunks = parse_markdown(
        markdown,
        game_id=game_id,
        rel_path=rel_path,
        title=title or rel_path,
        source=f"knowledge/{game_id}/{rel_path}",
        version=str(int(datetime.now().timestamp())),
    )
    store.put_document(document, chunks)
    return {"document_id": document.document_id, "chunks": len(chunks)}


def health(store: RagStore) -> dict:
    counts = store.counts()
    file_bytes = store.path.stat().st_size if store.path.exists() else 0
    return {
        **counts,
        "duplicate_groups": len(duplicate_chunks(store)),
        "stale_documents": len(stale_documents(store)),
        "file_bytes": file_bytes,
        "at": now_iso(),
    }
