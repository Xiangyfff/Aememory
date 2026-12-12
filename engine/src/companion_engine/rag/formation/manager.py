"""整合：按评估结果决定候选去向，并把提升的候选写进长期记忆。"""

from __future__ import annotations

from ..ingest.memory import MemoryCandidate, save_memories, similar
from ..store import fingerprint, now_iso
from .evaluator import evaluate

MERGE_SIMILARITY = 0.9
UPDATE_SIMILARITY = 0.6


def _active(store, memory_type: str, subject: str) -> list[dict]:
    with store.connect() as db:
        rows = db.execute(
            "SELECT memory_id, content FROM memories WHERE status='active' AND kind=? AND subject=?",
            (memory_type, subject),
        ).fetchall()
    return [dict(row) for row in rows]


def _supersede(store, memory_type: str, subject: str, keep_id: str) -> int:
    stamp = now_iso()
    with store.connect() as db:
        rows = db.execute(
            "SELECT memory_id FROM memories WHERE kind=? AND subject=? AND status='active' AND memory_id<>?",
            (memory_type, subject, keep_id),
        ).fetchall()
        for row in rows:
            db.execute(
                "UPDATE memories SET status='superseded', superseded_by=?, valid_until=?, updated_at=?"
                " WHERE memory_id=?",
                (keep_id, stamp, stamp, row["memory_id"]),
            )
        return len(rows)


def _touch(store, memory_id: str):
    with store.connect() as db:
        db.execute(
            "UPDATE memories SET recurrence=recurrence+1, last_confirmed_at=?, updated_at=? WHERE memory_id=?",
            (now_iso(), now_iso(), memory_id),
        )


def _write_events(store, session_id: str, turns: list, data: dict) -> list[str]:
    from ..models import EventRecord, Source

    event_ids = []
    for item in data["events"]:
        turn = turns[item["turn"]]
        summary = f"{item['summary']}（{item['outcome']}）" if item["outcome"] else item["summary"]
        event_id = "e-" + fingerprint(session_id, item["quote"], turn.ts)
        importance = 0.55 + (0.1 if item["outcome"] else 0.0) + (0.05 if item["event_time"] else 0.0)
        store.put_event(
            EventRecord(event_id=event_id, title=item["title"][:12], summary=summary,
                        event_time=item["event_time"] or turn.ts, session_id=session_id,
                        importance=min(0.8, importance), created_at=now_iso()),
            [Source(event_id, "event", "turn", turn.turn_id, item["quote"])],
        )
        store.enqueue_job("event", event_id)
        event_ids.append(event_id)
    return event_ids


def apply(store, session_id: str, turns: list, data: dict) -> dict:
    stats = {"events": 0, "promoted": 0, "held": 0, "rejected": 0, "superseded": 0}
    event_ids = _write_events(store, session_id, turns, data)
    stats["events"] = len(event_ids)

    for index, item in enumerate(data["candidates"]):
        turn = turns[item["turn"]]
        score, verdict, reason = evaluate(store, item)
        candidate_id = "c-" + fingerprint(session_id, item["quote"], item["content"])
        row = {
            "candidate_id": candidate_id,
            "session_id": session_id,
            "memory_type": item["memory_type"],
            "subject": item["subject"],
            "content": item["content"],
            "quote": item["quote"],
            "turn_id": turn.turn_id,
            "importance": item["importance"],
            "durability": item["durability"],
            "explicitness": item["explicitness"],
            "operation": item["operation"],
            "status": {"promote": "promoted", "hold": "candidate", "reject": "rejected"}[verdict],
            "score": score,
            "reason": reason,
            "created_at": now_iso(),
            "decided_at": now_iso() if verdict != "hold" else None,
        }
        store.put_candidate(row)
        if verdict == "reject":
            stats["rejected"] += 1
            continue
        if verdict == "hold":
            stats["held"] += 1
            continue

        existing = _active(store, item["memory_type"], item["subject"])
        best = max((similar(one["content"], item["content"]) for one in existing), default=0.0)
        operation = item["operation"]
        if existing and best >= MERGE_SIMILARITY:
            operation = "MERGE"
        elif existing and operation == "ADD" and best >= UPDATE_SIMILARITY:
            operation = "UPDATE"

        linked = tuple(event_ids[event] for candidate, event in data["links"] if candidate == index)
        result = save_memories(
            store, session_id, turn,
            [MemoryCandidate(kind=item["memory_type"], subject=item["subject"],
                             content=item["content"], quote=item["quote"],
                             confidence=max(0.4, min(0.9, score)), importance=item["importance"])],
            linked,
        )
        if result["rejected"]:
            store.decide_candidate(candidate_id, "rejected", score, "quote_mismatch")
            stats["rejected"] += 1
            continue

        memory_id = "m-" + fingerprint(item["memory_type"], item["subject"], item["content"])
        if operation in ("SUPERSEDE", "UPDATE"):
            stats["superseded"] += _supersede(store, item["memory_type"], item["subject"], memory_id)
        _touch(store, memory_id)
        store.enqueue_job("memory", memory_id)
        stats["promoted"] += 1
    return stats
