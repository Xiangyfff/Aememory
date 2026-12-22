"""Metrics shared by the report and benchmark regression tests."""
from math import ceil
from statistics import median


def score(ranking, gold):
    """Each gold set represents interchangeable chunks supporting one required fact."""
    if not gold:
        return {"false_retrieval": bool(ranking)}
    ranks = [
        next((rank for rank, chunk in enumerate(ranking[:5], 1) if chunk in choices), 0)
        for choices in gold
    ]
    first = min((rank for rank in ranks if rank), default=0)
    return {
        "hit_at_3": 0 < first <= 3,
        "recall_at_5": sum(bool(rank) for rank in ranks) / len(ranks),
        "mrr_at_5": 1 / first if first else 0,
        "complete_at_5": all(ranks),
    }


def latency(samples):
    ordered = sorted(samples)
    return {"p50_ms": median(ordered), "p95_ms": ordered[ceil(0.95 * len(ordered)) - 1],
            "n": len(ordered)}
