"""记忆的合并与取代。

抽取交给模型（digest.py），这里只负责：引文校验、同主题合并、改口取代。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..models import MemoryRecord, Source
from ..store import fingerprint, now_iso

NEGATIVE = re.compile(r"(不|别|讨厌|受不了|算了)")


@dataclass(frozen=True)
class MemoryCandidate:
    kind: str
    subject: str
    content: str
    quote: str
    confidence: float
    importance: float


def _grams(text: str) -> set[str]:
    cleaned = "".join(ch for ch in text if ch.isalnum())
    return {cleaned[i:i + 2] for i in range(max(0, len(cleaned) - 1))}


def similar(left: str, right: str) -> float:
    a, b = _grams(left), _grams(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _active_memories(store) -> list[dict]:
    with store.connect() as db:
        rows = db.execute(
            "SELECT memory_id, kind, subject, content, importance FROM memories WHERE status='active'"
        ).fetchall()
        return [dict(row) for row in rows]


def save_memories(store, session_id: str, turn, candidates: list[MemoryCandidate],
                  event_ids: tuple[str, ...] = ()) -> dict[str, int]:
    """去重合并、冲突取代、新增；引文不在原文里的候选直接丢弃。

    event_ids 是本回合刚抽出的事件：新记忆会挂到这些经历上，便于回顾时讲"当时"。
    """
    stats = {"added": 0, "merged": 0, "superseded": 0, "rejected": 0, "linked": 0}
    active = _active_memories(store)
    for candidate in candidates:
        if candidate.quote not in turn.content:
            stats["rejected"] += 1
            continue
        same_subject = [row for row in active if row["subject"] == candidate.subject and row["kind"] == candidate.kind]
        duplicate = next((row for row in same_subject if similar(row["content"], candidate.content) >= 0.9), None)
        if duplicate is not None:
            with store.connect() as db:
                db.execute(
                    "UPDATE memories SET content=?, updated_at=?, confidence=?, importance=MAX(importance, ?)"
                    " WHERE memory_id=?",
                    (candidate.content, now_iso(), candidate.confidence, candidate.importance, duplicate["memory_id"]),
                )
            store.link_memory_events(duplicate["memory_id"], event_ids, candidate.confidence)
            stats["linked"] += len(event_ids)
            stats["merged"] += 1
            continue
        conflict = next(
            (row for row in same_subject
             if bool(NEGATIVE.search(row["content"])) != bool(NEGATIVE.search(candidate.content))),
            None,
        )
        memory_id = "m-" + fingerprint(candidate.kind, candidate.subject, candidate.content)
        stamp = now_iso()
        if conflict is not None:
            with store.connect() as db:
                db.execute(
                    "UPDATE memories SET status='superseded', superseded_by=?, valid_until=?, updated_at=?"
                    " WHERE memory_id=?",
                    (memory_id, stamp, stamp, conflict["memory_id"]),
                )
            stats["superseded"] += 1
        store.put_memory(
            MemoryRecord(
                memory_id=memory_id, kind=candidate.kind, subject=candidate.subject,
                content=candidate.content, valid_from=stamp, confidence=candidate.confidence,
                importance=candidate.importance, status="active", created_at=stamp, updated_at=stamp,
            ),
            [Source(memory_id, "memory", "turn", turn.turn_id, candidate.quote)],
        )
        store.link_memory_events(memory_id, event_ids, candidate.confidence)
        stats["linked"] += len(event_ids)
        active = [row for row in active if row["memory_id"] != (conflict or {}).get("memory_id")]
        active.append({"memory_id": memory_id, "kind": candidate.kind, "subject": candidate.subject,
                       "content": candidate.content, "importance": candidate.importance})
        stats["added"] += 1
    return stats
