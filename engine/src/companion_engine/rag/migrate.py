"""旧库迁移：memory.sqlite3(entries/words) → rag.sqlite3。

"""

import sqlite3
from pathlib import Path

from .models import Chunk, Document, EventRecord, MemoryRecord, Source
from .store import RagStore, fingerprint, now_iso


def migrate_legacy(store: RagStore, memory_db: Path, game_id: str = "generic") -> dict[str, int]:
    memory_db = Path(memory_db)
    result = {"documents": 0, "memory": 0, "event": 0}
    if not memory_db.exists():
        return result

    db = sqlite3.connect(memory_db)
    db.row_factory = sqlite3.Row
    try:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "entries" not in tables:
            return result
        rows = db.execute("SELECT * FROM entries").fetchall()
    finally:
        db.close()

    stamp = now_iso()
    for row in rows:
        entry = dict(row)
        entry_id = str(entry.get("id") or "")
        if not entry_id:
            continue
        kind = (entry.get("kind") or "").strip()
        summary = (entry.get("summary") or "").strip()
        if not summary:
            continue
        title = (entry.get("title") or "").strip()
        event_date = (entry.get("event_date") or entry.get("created_at") or stamp)[:10]
        source_url = (entry.get("source") or "").strip()
        sources = [Source("", "", "document", source_url or f"legacy:{entry_id}", summary[:80])]

        if kind == "guide":
            document_id = "legacy-" + fingerprint(game_id, entry_id)
            document = Document(
                document_id=document_id, game_id=game_id, title=title or entry_id,
                source=source_url or f"legacy:{entry_id}", source_hash=fingerprint(summary),
                version=(entry.get("version") or ""), kind="guide", created_at=stamp, updated_at=stamp,
            )
            chunk = Chunk(
                chunk_id=f"{document_id}:0", document_id=document_id, game_id=game_id, ord=0,
                content=summary, heading=title,
                metadata='{"aliases": "%s"}' % (entry.get("aliases") or "").replace('"', "'"),
            )
            store.put_document(document, [chunk])
            result["documents"] += 1
            continue

        if kind == "event":
            store.put_event(EventRecord(
                event_id="legacy:" + entry_id, title=title or summary[:24], summary=summary,
                event_time=event_date, session_id="legacy", importance=0.6,
                created_at=stamp, updated_at=stamp,
            ), sources)
            result["event"] += 1
            continue

        mapped = {"follow_up": "commitment", "preference": "preference", "fact": "fact"}.get(kind, "fact")
        store.put_memory(MemoryRecord(
            memory_id="legacy:" + entry_id, kind=mapped, content=summary,
            valid_from=event_date, subject=title, importance=0.6,
            created_at=stamp, updated_at=stamp,
        ), sources)
        result["memory"] += 1

    store.set_setting("legacy_migrated", stamp)
    return result
