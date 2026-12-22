"""忘记记忆冒烟：删除正文、索引、来源与关联，事件删除不动记忆。"""

import sys
import tempfile
import threading
from unittest.mock import patch
from uuid import uuid4
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from companion_engine.__main__ import create_app
from companion_engine.providers import rag_tools
from companion_engine.rag import RagStore, knowledge
from companion_engine.rag.ingest import digest
from companion_engine.rag.models import EventRecord, MemoryRecord, Source
from companion_engine.rag.store import now_iso
from companion_engine.runtime.conversation import Conversation


def make_store() -> RagStore:
    store = RagStore(Path(tempfile.mkdtemp()) / "rag.sqlite3")
    store.migrate()
    return store


def count(store, table: str) -> int:
    with store.connect() as db:
        return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def main() -> int:
    store = make_store()
    event = EventRecord(event_id="e-walk", title="走山路", summary="你们改走了山路",
                        event_time=now_iso(), session_id="s", status="active",
                        confidence=0.7, importance=0.8)
    store.put_event(event, [Source("e-walk", "event", "turn", "t-1", "改走了山路")])
    memory = MemoryRecord(memory_id="m-road", kind="preference", subject="路线",
                          content="更喜欢走山路", valid_from=now_iso(), valid_until=None,
                          confidence=0.7, importance=0.7, status="active")
    store.put_memory(memory, [Source("m-road", "memory", "turn", "t-1", "更喜欢走山路")])
    store.link_memory_events("m-road", ["e-walk"], weight=0.9)

    assert [row["memory_id"] for row in store.active_memories()] == ["m-road"]
    assert store.search_memories_fts("山路", limit=5)
    print("seed passed")

    assert store.forget_memory("m-road") is True
    assert store.forget_memory("m-road") is False
    assert store.active_memories() == []
    assert store.search_memories_fts("山路", limit=5) == []
    assert count(store, "memory_events") == 0
    assert count(store, "sources") == 1  # 只剩事件的来源
    print("forget memory cascades passed")

    assert store.forget_event("e-walk") is True
    assert store.search_events_fts("山路", limit=5) == []
    assert count(store, "sources") == 0
    print("forget event passed")

    game = make_store()
    query = {"query": "如何开始游戏"}
    before = rag_tools.run(game, "search_gameplay", query)
    assert "没有查到" in before
    store.put_memory(memory)
    store.put_event(event)
    store.link_memory_events("m-road", ["e-walk"])
    store.enqueue_job("memory", "m-road")
    vector = np.ones(store.dim, dtype="float32")
    store.put_embedding("memory", "m-road", vector, "test")
    app = create_app("test", rag_store=store, knowledge_store=game)
    session = Conversation(rag_store=store)
    app.state.conversation = session
    session.history.append(("走哪边", "山路"))
    session.recorder.record(session.id, "user", "更喜欢走山路")
    with TestClient(app) as client:
        path = "/api/v1/rag/memories"
        assert client.delete(path).status_code == 401
        client.headers["Authorization"] = "Bearer test"

        def clear_during_extraction(_prompt):
            assert client.delete(path).json() == {"ok": True}
            return '{"events":[],"candidates":[],"links":[]}'

        recorder = session.recorder
        save = recorder._save
        release = threading.Event()

        def delayed_save(*args):
            release.wait(5)
            save(*args)

        with patch.object(recorder, "_save", side_effect=delayed_save) as delayed:
            recorder.enqueue(session.id, uuid4(), "待写入的问题", "待写入的回答")
            try:
                result = digest.run(store, complete=clear_during_extraction, force=True)
            finally:
                release.set()
                recorder.close(wait=True)
            delayed.assert_called_once()
        assert result["sessions"] == 1 and not result["failed"]
        assert session.closed.is_set() and not session.history and session.recorder is None
        assert app.state.conversation is None
        assert not store.setting(f"digest.{session.id}")
        store.put_embedding("memory", "m-road", vector, "test")
        for table in ("turns", "memories", "events", "memory_events", "turns_fts",
                      "events_fts", "memories_fts", "index_map", "index_jobs"):
            assert count(store, table) == 0, table
        if store.vec_mode == "vec":
            assert count(store, "vec_memories") == 0
        assert client.delete(path).json() == {"ok": True}
        assert rag_tools.run(game, "search_gameplay", query) == before
        new_session = Conversation(rag_store=store)
        new_session.recorder.record(new_session.id, "user", "新对话")
        assert client.get("/api/v1/rag/history").json()["turns"][0]["content"] == "新对话"
    print("All memory forget checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
