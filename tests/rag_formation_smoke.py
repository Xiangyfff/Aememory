"""记忆形成流水线：评估分档、候选落库、索引任务、取代与幂等。"""

import json
import sys
import tempfile
from types import SimpleNamespace
from pathlib import Path

from companion_engine.rag import RagStore
from companion_engine.rag.formation import evaluator, extractor, manager
from companion_engine.rag.ingest import digest
from companion_engine.runtime.turn_recorder import TurnRecorder

SESSION = "00000000-0000-0000-0000-000000000001"


def turns_of(store):
    import companion_engine.rag.ingest.digest as d
    return d._turns(store, SESSION, 0, 8)


def main() -> int:
    tmp = Path(tempfile.mkdtemp())
    store = RagStore(tmp / "rag.sqlite3")
    store.migrate()
    recorder = TurnRecorder(store)
    lines = [
        "记住，我更喜欢操作简单的角色。",
        "好，我记下了。",
        "今天这个 BOSS 真难打，死了三次。",
        "下次我们换个打法。",
        "我一般晚上九点后才有空。",
        "行。",
        "好的。",
        "明天见。",
    ]
    for index, text in enumerate(lines):
        recorder.record(SESSION, "user" if index % 2 == 0 else "assistant", text)

    turns = turns_of(store)

    strong = {
        "memory_type": "preference", "subject": "角色偏好", "content": "更喜欢操作简单的角色",
        "quote": "记住，我更喜欢操作简单的角色。", "turn": 0,
        "importance": 0.8, "durability": 0.9, "explicitness": 1.0,
        "operation": "ADD", "temporal_scope": "durable",
    }
    weak = {
        "memory_type": "fact", "subject": "今天进度", "content": "今天这个 BOSS 打了三次",
        "quote": "今天这个 BOSS 真难打，死了三次。", "turn": 2,
        "importance": 0.3, "durability": 0.2, "explicitness": 0.4,
        "operation": "ADD", "temporal_scope": "temporary",
    }
    filler = {
        "memory_type": "commitment", "subject": "道别", "content": "明天见",
        "quote": "明天见。", "turn": 6,
        "importance": 0.2, "durability": 0.1, "explicitness": 0.2,
        "operation": "ADD", "temporal_scope": "temporary",
    }
    strong_score, strong_verdict, _ = evaluator.evaluate(store, strong)
    weak_score, weak_verdict, weak_reason = evaluator.evaluate(store, weak)
    filler_score, filler_verdict, filler_reason = evaluator.evaluate(store, filler)
    assert strong_verdict == "promote", (strong_score, strong_verdict)
    assert weak_verdict in ("reject", "hold"), (weak_score, weak_verdict)
    assert filler_verdict == "reject" and filler_reason in ("too_short", "filler"), filler
    print("evaluator tiers passed:", round(strong_score, 2), round(weak_score, 2), filler_reason)

    payload = {
        "events": [{"summary": "玩家打了三次 BOSS", "quote": "今天这个 BOSS 真难打，死了三次。", "turn": 2, "outcome": "没过"}],
        "candidates": [strong, weak, filler],
        "links": [[0, 0]],
    }
    result = digest.run(store, complete=lambda _prompt: __import__("json").dumps(payload, ensure_ascii=False), force=True)
    assert result["events"] == 1, result
    assert result["memories"] == 1, result
    assert result["candidates"] >= 0, result
    counts = store.counts()
    assert counts["memories"] == 1 and counts["events"] == 1, counts
    statuses = store.count_candidates()
    assert statuses.get("promoted") == 1, statuses
    assert statuses.get("rejected", 0) >= 1, statuses
    print("pipeline write passed:", result, statuses)

    jobs = store.jobs()
    assert any(job["kind"] == "memory" for job in jobs), jobs
    assert any(job["kind"] == "event" for job in jobs), jobs
    print("index outbox passed:", len(jobs))

    # 改写：同主题新说法 + SUPERSEDE
    store.set_setting(f"digest.{SESSION}", "0")
    changed = {
        "events": [],
        "candidates": [{
            "memory_type": "preference", "subject": "角色偏好", "content": "其实更喜欢高操作难度的角色",
            "quote": "记住，我更喜欢操作简单的角色。", "turn": 0,
            "importance": 0.9, "durability": 0.9, "explicitness": 0.9,
            "operation": "SUPERSEDE", "temporal_scope": "durable",
        }],
        "links": [],
    }
    digest.run(store, complete=lambda _prompt: __import__("json").dumps(changed, ensure_ascii=False), force=True)
    with store.connect() as db:
        rows = [dict(row) for row in db.execute("SELECT content, status, superseded_by FROM memories")]
    assert len(rows) == 2, rows
    old = [row for row in rows if row["status"] == "superseded"]
    assert len(old) == 1 and old[0]["superseded_by"], rows
    print("supersede passed:", len(rows), "rows")

    # 合并：同内容重复出现不新建
    store.set_setting(f"digest.{SESSION}", "0")
    same = {
        "events": [],
        "candidates": [{
            "memory_type": "preference", "subject": "角色偏好", "content": "其实更喜欢高操作难度的角色",
            "quote": "记住，我更喜欢操作简单的角色。", "turn": 0,
            "importance": 0.9, "durability": 0.9, "explicitness": 0.9,
            "operation": "ADD", "temporal_scope": "durable",
        }],
        "links": [],
    }
    digest.run(store, complete=lambda _prompt: __import__("json").dumps(same, ensure_ascii=False), force=True)
    after = store.counts()["memories"]
    assert after == len(rows), (after, len(rows))
    print("merge passed:", after, "memories")

    # 承诺：临时安排也要落库
    store.set_setting(f"digest.{SESSION}", "0")
    promise = {
        "events": [],
        "candidates": [{
            "memory_type": "commitment", "subject": "上线时间", "content": "今晚九点以后再上线",
            "quote": "我一般晚上九点后才有空。", "turn": 4,
            "importance": 0.4, "durability": 0.3, "explicitness": 0.5,
            "operation": "ADD", "temporal_scope": "temporary",
        }],
        "links": [],
    }
    written = digest.run(store, complete=lambda _p: __import__("json").dumps(promise, ensure_ascii=False), force=True)
    assert written["memories"] == 1, written
    with store.connect() as db:
        row = db.execute("SELECT kind, content FROM memories WHERE kind='commitment'").fetchone()
    assert row is not None, "commitment dropped"
    print("commitment promoted passed:", row["kind"])

    # 转述引文：落回最近的原句，仍可入库
    from companion_engine.rag.formation import extractor
    from companion_engine.rag.models import Turn
    turn = Turn(turn_id="t9", session_id="s9", ord=0, role="user",
                content="我之前说过：我更喜欢高难度角色。", ts="2026-01-02T10:00:00")
    data = extractor.parse(
        '{"events": [], "candidates": [{"memory_type": "preference", "subject": "角色偏好",'
        ' "content": "更喜欢高难度角色", "quote": "我喜欢高难度角色", "turn": 0,'
        ' "importance": 0.8, "durability": 0.9, "explicitness": 0.8, "operation": "ADD",'
        ' "temporal_scope": "durable"}], "links": []}',
        [turn],
    )
    assert data["candidates"], data
    assert data["candidates"][0]["quote_strength"] < 1.0, data["candidates"][0]
    print("paraphrase quote passed:", data["candidates"][0]["quote"], data["candidates"][0]["quote_strength"])

    # 8. 事件质量：空话被丢弃，叙事句保留标题、日期与结果
    turns = [SimpleNamespace(role="user", content="昨晚在守关者那里又灭了，改成先清小怪才过。")]
    raw = json.dumps({
        "events": [
            {"title": "守关者", "summary": "昨晚在守关者那里灭了一次，改成先清小怪后过了",
             "quote": "昨晚在守关者那里又灭了，改成先清小怪才过。", "turn": 0,
             "event_time": "2026-12-08", "outcome": "通关"},
            {"title": "闲聊", "summary": "用户提到了装备", "quote": "昨晚在守关者那里又灭了", "turn": 0},
            {"title": "坏日期", "summary": "在守关者那里灭了", "quote": "又灭了", "turn": 0,
             "event_time": "昨天"},
        ],
        "candidates": [], "links": [],
    }, ensure_ascii=False)
    parsed = extractor.parse(raw, turns)
    assert len(parsed["events"]) == 2, parsed
    good = parsed["events"][0]
    assert good["title"] == "守关者" and good["event_time"] == "2026-12-08" and good["outcome"] == "通关", good
    assert parsed["events"][1]["event_time"] == "", parsed["events"][1]
    print("event quality passed:", len(parsed["events"]))

    print("All formation checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
