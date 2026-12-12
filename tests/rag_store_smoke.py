"""P0 契约：RAG 存储、FTS、游戏隔离、旧库迁移。

跑法：engine/.venv/Scripts/python.exe tests/rag_store_smoke.py
"""

import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine" / "src"))

from companion_engine.rag import (  # noqa: E402
    Chunk,
    Document,
    RagStore,
    Turn,
    fingerprint,
    migrate_legacy,
    now_iso,
)


def legacy_db(path: Path):
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE entries (id TEXT PRIMARY KEY, kind TEXT, summary TEXT, title TEXT, version TEXT, source TEXT,"
        " aliases TEXT, updated_at TEXT, event_date TEXT, created_at TEXT, vector BLOB, model TEXT, remind INTEGER)"
    )
    rows = [
        ("g1", "guide", "石巨人有三个阶段，一阶段主要用突进。", "石巨人攻略", "3.0",
         "https://example.org/main/news/detail/1", "巨人", "2026-01-01T10:00:00+08:00", "", "2026-01-01T10:00:00+08:00", 0),
        ("m1", "preference", "用户更喜欢操作简单的角色", "角色操作", "", "",
         "", "2026-02-01T10:00:00+08:00", "", "2026-02-01T10:00:00+08:00", 0),
        ("m2", "follow_up", "下周提醒用户试试法师", "试试法师", "", "",
         "", "2026-02-03T10:00:00+08:00", "2026-02-03", "2026-02-03T10:00:00+08:00", 1),
        ("e1", "event", "用户讨论了石巨人的战斗体验", "讨论石巨人", "", "",
         "", "2026-02-03T11:00:00+08:00", "2026-02-03", "2026-02-03T11:00:00+08:00", 0),
    ]
    db.executemany("INSERT INTO entries VALUES (?,?,?,?,?,?,?,?,?,?,NULL,NULL,?)", rows)
    db.commit()
    db.close()


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="rag-store-"))
    store = RagStore(root / "rag.sqlite3")
    mode = store.migrate()
    assert mode in ("vec", "fallback"), mode

    counts = store.counts()
    assert set(counts) >= {"documents", "chunks", "turns", "events", "memories"}, counts
    assert store.setting("schema_version") == "1"
    store.set_setting("enabled", "1")
    assert store.setting("enabled") == "1"
    print("RAG store schema, settings passed.")

    display = Chunk(chunk_id="d1:0", document_id="d1", game_id="generic", ord=0,
                    content="石巨人的技能机制：突进后会接一记横扫。", heading="技能机制")
    store.put_document(Document(document_id="d1", game_id="generic", title="石巨人",
                                source="builtin", source_hash="h1", created_at=now_iso(), updated_at=now_iso()),
                       [display])
    hits = store.search_chunks_fts("石巨人的技能机制")
    assert hits and hits[0]["chunk_id"] == "d1:0", hits

    other = Chunk(chunk_id="d2:0", document_id="d2", game_id="future_game", ord=0,
                  content="石巨人的技能机制：换皮版本。", heading="技能机制")
    store.put_document(Document(document_id="d2", game_id="future_game", title="石巨人(其他游戏)",
                                source="builtin", source_hash="h2", created_at=now_iso(), updated_at=now_iso()),
                       [other])
    only_demo = store.search_chunks_fts("石巨人的技能机制", game_id="generic")
    assert [hit["chunk_id"] for hit in only_demo] == ["d1:0"], only_demo
    print("RAG game separation and FTS passed.")

    turn = Turn(turn_id="t1", session_id="s1", ord=1, role="user", content="这个 BOSS 有点难", ts=now_iso())
    store.add_turn(turn)
    store.add_turn(turn)
    assert store.counts()["turns"] == 1
    print("RAG turn idempotency passed.")

    legacy = root / "memory.sqlite3"
    legacy_db(legacy)
    first = migrate_legacy(store, legacy)
    second = migrate_legacy(store, legacy)
    assert first == second == {"documents": 1, "memory": 2, "event": 1}, (first, second)
    after = store.counts()
    assert after["documents"] == 3 and after["memories"] == 2 and after["events"] == 1, after
    print("RAG legacy migration passed.")

    reopened = RagStore(root / "rag.sqlite3")
    reopened.migrate()
    assert reopened.counts()["chunks"] == after["chunks"]
    assert reopened.setting("legacy_migrated") is not None
    print("All RAG store checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
