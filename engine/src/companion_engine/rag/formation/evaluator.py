"""候选评分：决定进长期库、留候选，还是拒绝。"""

from __future__ import annotations

import re

from ..ingest.memory import similar

MIN_PROMOTE = 0.60
MIN_HOLD = 0.45

EXPLICIT = re.compile(r"(记住|记得|别忘了|不要忘|以后都|以后别|每次)")
FILLER = re.compile(r"^(嗯|哦|好的?|收到|行|可以|谢谢|晚安|明天见|再见|没事)[。！？!?]*$")
PROMISE = re.compile(r"(会|一定|说好|约好|答应|下次|明天|今晚|周末|到时候)")
COMMITMENT_BOOST = 0.18
COMMITMENT_FLOOR = 0.6


def _recurrence(store, candidate: dict) -> float:
    known = store.candidates()
    same = [
        row for row in known
        if row["memory_type"] == candidate["memory_type"] and row["subject"] == candidate["subject"]
    ]
    with store.connect() as db:
        active = db.execute(
            "SELECT COUNT(*) AS n FROM memories WHERE status='active' AND kind=? AND subject=?",
            (candidate["memory_type"], candidate["subject"]),
        ).fetchone()["n"]
    count = len(same) + active
    return min(1.0, count / 3.0)


def _novelty(store, candidate: dict) -> float:
    with store.connect() as db:
        rows = db.execute(
            "SELECT content FROM memories WHERE status='active' AND kind=? AND subject=?",
            (candidate["memory_type"], candidate["subject"]),
        ).fetchall()
    best = 0.0
    for row in rows:
        best = max(best, similar(row["content"], candidate["content"]))
    return 1.0 - best


def evaluate(store, candidate: dict) -> tuple[float, str, str]:
    """返回 (score, verdict, reason)；verdict 为 promote|hold|reject。"""
    content = candidate["content"].strip()
    quote = candidate["quote"].strip()
    if len(content) < 6:
        return 0.0, "reject", "too_short"
    if FILLER.match(content):
        return 0.0, "reject", "filler"
    if len(quote) < 4:
        return 0.0, "reject", "quote_too_short"
    if candidate["operation"] == "REJECT":
        return 0.0, "reject", "model_rejected"

    explicitness = candidate["explicitness"]
    if EXPLICIT.search(quote):
        explicitness = 1.0

    importance = candidate["importance"]
    commitment = candidate["memory_type"] == "commitment"
    if commitment:
        # 约定是「必须做到」的事，不因说得随意或只对今晚有效就被丢掉
        importance = max(importance, COMMITMENT_FLOOR)

    recurrence = _recurrence(store, candidate)
    novelty = _novelty(store, candidate)
    score = (
        0.30 * importance
        + 0.25 * candidate["durability"]
        + 0.20 * explicitness
        + 0.15 * recurrence
        + 0.10 * novelty
    )
    if commitment:
        score += COMMITMENT_BOOST
        if PROMISE.search(quote):
            score += 0.05
    if candidate["temporal_scope"] == "temporary" and not commitment:
        score -= 0.15
    if candidate.get("quote_strength", 1.0) < 0.7:
        score -= 0.05
    if EXPLICIT.search(quote) or candidate["importance"] >= 0.9:
        score = max(score, MIN_PROMOTE)
    if score >= MIN_PROMOTE:
        return score, "promote", "quality"
    if score >= MIN_HOLD:
        return score, "hold", "needs_confirmation"
    return score, "reject", "low_quality"
