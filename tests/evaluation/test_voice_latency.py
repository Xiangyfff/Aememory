from datetime import datetime, timedelta, timezone

from voice_latency_report import aggregate, summarize


def test_voice_report_attributes_first_playback_to_its_turn():
    stamp = datetime(2026, 12, 12, tzinfo=timezone.utc)

    def event(origin, stage, offset, **fields):
        return {"origin": origin, "stage": stage, "stamp": stamp + timedelta(seconds=offset), **fields}

    rows = aggregate({
        "played": [event("desktop", "recording", 0), event("engine", "rag_tool", 1),
                   event("engine", "first_audio", 2, ms=50),
                   event("desktop", "first_audio", 3, ms=1200),
                   event("desktop", "turn_total", 4, error="cancelled")],
        "timeout": [event("desktop", "recording", 5), event("engine", "context_build", 6),
                    event("engine", "reply_text", 7),
                    event("desktop", "turn_total", 8, error="timeout")],
    })
    assert [row["outcome"] for row in rows] == ["started_playback", "recorded_error"]
    assert rows[0]["route"] == "retrieval" and not rows[0]["error_before_first_audio"]
    assert summarize(rows)["all"]["first_audio_ms"] == {"n": 1, "p50_ms": 1200, "p95_ms": 1200}
    assert aggregate({}, {"missing": {"case": "S01", "expected_route": "retrieval"}})[0][
        "outcome"] == "missing_first_audio"
