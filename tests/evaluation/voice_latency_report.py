"""Join desktop and engine timing events without sending logs outside the machine."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
from math import isfinite
from pathlib import Path
from uuid import UUID

from benchmark_scoring import latency

ROOT = Path(__file__).resolve().parents[2]
LOCAL = timezone(timedelta(hours=8))
QUESTION_STAGES = {"context_build", "reply_text", "reply_image", "first_reply", "first_audio"}


def read_events(path, source):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                event = json.loads(line)
                UUID(event["turn_id"])
                if not isinstance(event["stage"], str):
                    continue
                stamp = datetime.fromisoformat(event["time"])
                if stamp.tzinfo is None:
                    continue
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            yield event["turn_id"], {**event, "origin": source, "stamp": stamp}


def first_metric(events, stage):
    for event in events:
        value = event.get("ms")
        if (event["origin"] == "desktop" and event["stage"] == stage and not event.get("error")
                and type(value) in (int, float) and isfinite(value) and value >= 0):
            return value, event["stamp"]
    return None, None


def observed_route(events):
    stages = {event["stage"] for event in events if event["origin"] == "engine"}
    vision = bool(stages & {"vision_tool", "vision_tool_failed"})
    retrieval = bool(stages & {"rag_tool", "rag_tool_failed", "local_retrieval"})
    if vision and retrieval:
        return "mixed_tools"
    if vision:
        return "vision_tool"
    if retrieval:
        return "retrieval"
    if "reply_image" in stages:
        return "image_other"
    if "reply_text" in stages:
        return "text_no_observed_tool"
    return "unclassified"


def aggregate(all_events, manifest=None):
    rows = []
    ids = set(all_events) if manifest is None else set(manifest)
    for turn in sorted(ids, key=lambda key: (min(
            (e["stamp"] for e in all_events.get(key, [])), default=datetime.max.replace(tzinfo=LOCAL)), key)):
        events = sorted(all_events.get(turn, []), key=lambda event: event["stamp"])
        desktop = [event for event in events if event["origin"] == "desktop"]
        stages = {event["stage"] for event in events}
        recorded = any(event["stage"] == "recording" and not event.get("error") for event in desktop)
        if manifest is None and (not recorded or not stages & QUESTION_STAGES or "proactive" in stages):
            continue
        audio, audio_at = first_metric(events, "first_audio")
        reply, _ = first_metric(events, "first_reply")
        stopped, _ = first_metric(events, "barge_in_stop")
        errors = {event["error"] for event in events if isinstance(event.get("error"), str)
                  and (audio_at is None or event["stamp"] <= audio_at)}
        if audio is not None:
            outcome = "started_playback"
        elif errors - {"cancelled"}:
            outcome = "recorded_error"
        elif "cancelled" in errors:
            outcome = "cancelled"
        else:
            outcome = "missing_first_audio"
        route = observed_route(events)
        planned = manifest.get(turn) if manifest else None
        rows.append({
            "sample": f"V{len(rows) + 1:03}",
            "local_day": events[0]["stamp"].astimezone(LOCAL).date().isoformat() if events else None,
            "mode": "vad" if "vad_endpoint" in stages else "other_or_unknown",
            "route": route, "outcome": outcome, "received_desktop_events": bool(desktop),
            "first_reply_ms": reply, "first_audio_ms": audio, "barge_in_stop_ms": stopped,
            "error_before_first_audio": bool(errors),
            **({"case": planned["case"], "expected_route": planned["expected_route"],
                "route_match": route == planned["expected_route"]} if planned else {}),
        })
    return rows


def summarize(rows):
    result = {}
    for route in ("all", *sorted({row["route"] for row in rows})):
        subset = [row for row in rows if route == "all" or row["route"] == route]
        counts = Counter(row["outcome"] for row in subset)
        values = [row["first_audio_ms"] for row in subset if row["first_audio_ms"] is not None]
        result[route] = {"n": len(subset), "outcomes": dict(counts),
                         "first_audio_ms": latency(values) if values else None,
                         "starts_with_prior_error": sum(row["error_before_first_audio"] for row in subset
                                                        if row["first_audio_ms"] is not None)}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop", type=Path, default=ROOT / "logs/desktop.jsonl")
    parser.add_argument("--engine", type=Path, default=ROOT / "logs/engine.jsonl")
    parser.add_argument("--manifest", type=Path, help="JSON with test metadata and turn IDs for a controlled run")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_bytes()) if args.manifest else None
    selected = {item["turn_id"]: item for item in manifest["turns"]} if manifest else None
    if manifest and (len(selected) != len(manifest["turns"]) or not selected):
        parser.error("Provide at least one unique planned turn ID")
    if selected:
        for turn in selected:
            UUID(turn)
    events = defaultdict(list)
    for source in ("desktop", "engine"):
        for turn, event in read_events(getattr(args, source), source):
            events[turn].append(event)
    rows = aggregate(events, selected)
    result = {"cohort": "manifest_selection" if manifest else "historical_observation",
              "metadata": manifest.get("metadata", {}) if manifest else {},
              "counts_by_local_day": dict(Counter(row["local_day"] or "unknown" for row in rows)),
              "summary": summarize(rows), "cases": rows}
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("cohort", "counts_by_local_day", "summary")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
