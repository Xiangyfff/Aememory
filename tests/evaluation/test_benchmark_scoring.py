import pytest

from benchmark_scoring import latency, score


def test_multiple_facts_and_alternate_chunks():
    assert score(["irrelevant", "a2", "irrelevant", "irrelevant", "irrelevant", "b"],
                 [{"a1", "a2"}, {"b"}]) == {
        "hit_at_3": True, "recall_at_5": 0.5, "mrr_at_5": 0.5, "complete_at_5": False,
    }
    assert score(["a1", "a2", "b"], [{"a1", "a2"}, {"b"}])["complete_at_5"]


def test_negative_and_percentile():
    assert score([], []) == {"false_retrieval": False}
    assert score(["unrelated"], []) == {"false_retrieval": True}
    assert latency(list(range(20, 0, -1))) == {"p50_ms": 10.5, "p95_ms": 19, "n": 20}
