"""巩固与衰减：召回记账、保底、封顶、久不用归档。"""

import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from companion_engine.rag import MemoryRecord, RagStore
from companion_engine.rag.maintenance import fade_memories, touch_after_use
from companion_engine.rag.store import now_iso


def make(store: RagStore, key: str, importance: float = 0.5, days_old: int = 0) -> str:
    stamp = (datetime.now().astimezone() - timedelta(days=days_old)).isoformat()
    memory_id = f"m-{key:0>8}"
    store.put_memory(MemoryRecord(
        memory_id=memory_id, kind="preference", subject=key, content=f"{key} 的内容",
        valid_from=stamp, importance=importance, created_at=stamp, updated_at=stamp,
    ))
    return memory_id


def row(store: RagStore, memory_id: str) -> dict:
    with store.connect() as db:
        return dict(db.execute("SELECT * FROM memories WHERE memory_id = ?", (memory_id,)).fetchone())


def main() -> int:
    tmp = Path(tempfile.mkdtemp())
    store = RagStore(tmp / "rag.sqlite3")
    store.migrate()

    # 1. 用一次：时间刷新、次数加一、重要度 +0.02
    first = make(store, "a", importance=0.5)
    assert touch_after_use(store, [first]) == 1
    after = row(store, first)
    assert after["access_count"] == 1, after
    assert round(after["importance"], 2) == 0.52, after
    assert after["last_recalled_at"], after
    print("touch passed:", after["access_count"], round(after["importance"], 2))

    # 2. 保底：用到 3 次，重要度抬到 0.6 以上
    weak = make(store, "b", importance=0.3)
    for _ in range(3):
        touch_after_use(store, [weak])
    held = row(store, weak)
    assert held["access_count"] == 3, held
    assert held["importance"] >= 0.6, held
    print("floor passed:", held["access_count"], round(held["importance"], 2))

    # 3. 封顶：反复用也不超过 0.95
    for _ in range(30):
        touch_after_use(store, [first])
    assert row(store, first)["importance"] <= 0.95, row(store, first)
    print("cap passed:", round(row(store, first)["importance"], 3))

    # 4. 衰减：31 天没提且不重要 -> 归档；32 天但重要 -> 保留
    old_weak = make(store, "c", importance=0.4, days_old=31)
    old_strong = make(store, "d", importance=0.8, days_old=32)
    fresh_weak = make(store, "e", importance=0.4)
    archived = fade_memories(store, days=30, max_importance=0.5)
    assert archived == 1, archived
    assert row(store, old_weak)["status"] == "archived"
    assert row(store, old_strong)["status"] == "active"
    assert row(store, fresh_weak)["status"] == "active"
    print("fade passed:", archived)

    # 5. 最近用过的不会被归档：把老条目召回一次再体检
    rescued = make(store, "f", importance=0.4, days_old=60)
    touch_after_use(store, [rescued])
    assert fade_memories(store, days=30, max_importance=0.5) == 0
    assert row(store, rescued)["status"] == "active"
    print("rescue passed")

    # 6. 列表：归档的仍然可见，并带状态
    listed = {item["memory_id"]: item for item in store.listed_memories(limit=50)}
    assert listed[old_weak]["status"] == "archived", listed.get(old_weak)
    assert listed[first]["status"] == "active"
    print("listing passed:", len(listed))

    # 7. 空输入不报错
    assert touch_after_use(store, []) == 0
    print("All maintenance checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
