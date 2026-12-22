"""会调整理的调度契约：批量触发、水位、失败不前进、重复不叠加。"""

import json
import os
import sys
import tempfile
from pathlib import Path

from companion_engine.rag import RagStore
from companion_engine.rag.ingest import digest
from companion_engine.runtime.turn_recorder import TurnRecorder

SESSION = "00000000-0000-0000-0000-000000000001"


def main() -> int:
    tmp = Path(tempfile.mkdtemp())
    store = RagStore(tmp / "rag.sqlite3")
    store.migrate()
    recorder = TurnRecorder(store)
    lines = [
        "记住，我更喜欢操作简单的角色。",
        "好。",
        "我一般晚上九点后才有空。",
        "行。",
        "我们下次先清小怪。",
        "好。",
        "今天先到这里。",
        "晚安。",
    ]
    for index, text in enumerate(lines):
        recorder.record(SESSION, "user" if index % 2 == 0 else "assistant", text)
    assert digest.pending(store) == [(SESSION, 0)], digest.pending(store)

    payload = {
        "events": [],
        "candidates": [{
            "memory_type": "preference", "subject": "角色偏好", "content": "更喜欢操作简单的角色",
            "quote": "记住，我更喜欢操作简单的角色。", "turn": 0,
            "importance": 0.8, "durability": 0.9, "explicitness": 1.0,
            "operation": "ADD", "temporal_scope": "durable",
        }],
        "links": [],
    }
    result = digest.run(store, complete=lambda _p: json.dumps(payload, ensure_ascii=False), force=True)
    assert result["memories"] == 1, result
    assert store.setting(f"digest.{SESSION}") == "8", store.setting(f"digest.{SESSION}")
    assert digest.pending(store) == [], digest.pending(store)
    print("batch and watermark passed:", result)

    again = digest.run(store, complete=lambda _p: json.dumps(payload, ensure_ascii=False), force=True)
    assert again["sessions"] == 0, again
    print("watermark idempotent passed:", again)

    # 同一批重跑：候选幂等、记忆合并，不产生重复行
    store.set_setting(f"digest.{SESSION}", "0")
    before = store.counts()["memories"]
    digest.run(store, complete=lambda _p: json.dumps(payload, ensure_ascii=False), force=True)
    assert store.counts()["memories"] == before, (store.counts(), before)
    print("candidate idempotent passed:", store.count_candidates())

    # 模型不可用：水位不动，只记失败
    store.set_setting(f"digest.{SESSION}", "0")
    os.environ.pop("DEEPSEEK_API_KEY", None)
    os.environ.pop("COMPANION_DIGEST_API_KEY", None)
    failed = digest.run(store, force=True)
    assert failed["failed"] == 1, failed
    assert store.setting(f"digest.{SESSION}") == "0", store.setting(f"digest.{SESSION}")
    print("failure keeps watermark passed:", failed)

    print("All digest checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
