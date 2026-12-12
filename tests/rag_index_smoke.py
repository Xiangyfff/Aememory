"""索引 worker：outbox 消费、向量落库、embedding 不可用时保留任务。"""

import sys
import tempfile
from pathlib import Path

import numpy as np

from companion_engine.rag import RagStore
from companion_engine.rag.index import worker

SESSION = "00000000-0000-0000-0000-000000000001"


class FakeEmbedder:
    def __init__(self, dim=512):
        self.dim = dim
        self.calls = 0

    def vector(self, text, query=False):
        self.calls += 1
        seed = sum(ord(ch) for ch in text) % 97
        rng = np.random.default_rng(seed)
        vector = rng.normal(size=self.dim).astype("<f4")
        return vector / float(np.linalg.norm(vector))


def main() -> int:
    tmp = Path(tempfile.mkdtemp())
    store = RagStore(tmp / "rag.sqlite3")
    store.migrate()
    store.migrate()

    with store.connect() as db:
        db.execute(
            "INSERT INTO documents (document_id, game_id, title, source, source_hash, version, kind, created_at, updated_at)"
            " VALUES ('d1','generic','测试文档','test','h1','1','markdown','2026-01-01','2026-01-01')"
        )
        db.execute(
            "INSERT INTO chunks (chunk_id, document_id, game_id, ord, content, heading, token_count, created_at)"
            " VALUES ('ch1','d1','generic',0,'石巨人弱火，建议带火属性角色','石巨人',20,'2026-01-01')"
        )
        db.execute(
            "INSERT INTO events (event_id, session_id, title, summary, event_time, importance, created_at, updated_at) VALUES ('e1','s1','打过石巨人','第一次打石巨人没过','2026-01-02',0.5,'2026-01-02','2026-01-02')"
        )
        db.execute(
            "INSERT INTO memories (memory_id, kind, subject, content, confidence, importance, valid_from, created_at, updated_at)"
            " VALUES ('m1','procedural','石巨人打法','打石巨人要带火属性',0.7,0.8,'2026-01-02','2026-01-02','2026-01-02')"
        )
    for kind, object_id in (("chunk", "ch1"), ("event", "e1"), ("memory", "m1")):
        store.enqueue_job(kind, object_id)

    jobs = store.jobs()
    assert len(jobs) == 3, jobs
    embedder = FakeEmbedder()
    stats = worker.drain(store, embedder)
    assert stats["done"] == 3, stats
    assert stats["left"] == 0, stats
    assert embedder.calls == 3, embedder.calls
    assert store.jobs() == [], store.jobs()
    print("drain passed:", stats)

    with store.connect() as db:
        rows = db.execute("SELECT object_type, object_id FROM index_map WHERE model LIKE '%bge-small%'").fetchall()
    assert len(rows) == 3, rows
    print("index map passed:", [dict(row) for row in rows])

    hits = store.search_vector("memory", FakeEmbedder().vector("打石巨人"), limit=3)
    assert hits and hits[0]["object_id"] == "m1", hits
    print("vector search passed:", hits[:1])

    assert worker.drain(store, None)["unavailable"] == 1
    print("unavailable passed")

    # 对象被删：任务作废而不是永远重试
    store.enqueue_job("memory", "gone")
    done = worker.drain(store, FakeEmbedder())
    assert done["done"] == 1 and store.jobs() == [], done
    print("missing object passed")

    # embedding 不可用：任务保留
    store.enqueue_job("memory", "m1")

    class Broken:
        def vector(self, text, query=False):
            return None

    kept = worker.drain(store, Broken())
    assert kept["unavailable"] == 1 and len(store.jobs()) == 1, kept
    print("unavailable keeps job passed:", kept)
    print("All index checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
