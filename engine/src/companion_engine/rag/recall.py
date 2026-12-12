"""主动回顾：优先讲一段经历，经历不够再退回偏好。

事件是回忆的骨架——它有场景、时间、结果；偏好是挂在事件上的判断。
先讲「上次你们在哪儿、干了什么、你当时怎么说」，比直接念「你喜欢简单角色」自然。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from .store import RagStore, now_iso

RECALL_MIN_IMPORTANCE = 0.6
RECALL_STALE_DAYS = 30
RECALL_LIMIT = 2


def _cutoff(stale_days: int) -> str:
    return (datetime.now().astimezone() - timedelta(days=stale_days)).isoformat()


def due_events(store: RagStore, limit: int = RECALL_LIMIT,
               min_importance: float = RECALL_MIN_IMPORTANCE,
               stale_days: int = RECALL_STALE_DAYS) -> list[dict]:
    """到期待回顾的经历：有效、够重要、超期没提过。"""
    with store.connect() as db:
        rows = db.execute(
            "SELECT event_id, title, summary, event_time, importance, last_recalled_at FROM events"
            " WHERE status = 'active' AND importance >= ?"
            " AND (last_recalled_at IS NULL OR last_recalled_at < ?)"
            " ORDER BY importance DESC, event_time DESC LIMIT ?",
            (min_importance, _cutoff(stale_days), max(1, limit)),
        ).fetchall()
        return [dict(row) for row in rows]


def due_memories(store: RagStore, limit: int = RECALL_LIMIT,
                 min_importance: float = RECALL_MIN_IMPORTANCE,
                 stale_days: int = RECALL_STALE_DAYS) -> list[dict]:
    """没有可讲经历时的兜底：足够重要、超期没提的偏好/身份/计划。"""
    with store.connect() as db:
        rows = db.execute(
            "SELECT memory_id, subject, content, importance, last_recalled_at FROM memories"
            " WHERE status = 'active' AND importance >= ?"
            " AND (last_recalled_at IS NULL OR last_recalled_at < ?)"
            " ORDER BY importance DESC, created_at ASC LIMIT ?",
            (min_importance, _cutoff(stale_days), max(1, limit)),
        ).fetchall()
        return [dict(row) for row in rows]


def pick(store: RagStore) -> tuple[dict | None, str]:
    """先挑经历，再挑偏好。返回 (记录, "event"|"memory"|"")。"""
    events = due_events(store)
    if events:
        return events[0], "event"
    memories = due_memories(store)
    if memories:
        return memories[0], "memory"
    return None, ""


def _days_ago(stamp: str) -> int:
    try:
        moment = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return 0
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return max(0, (datetime.now().astimezone() - moment).days)


def format_event_recall(store: RagStore, event: dict) -> str:
    days = _days_ago(str(event.get("event_time") or ""))
    prefix = "上次" if days <= 1 else f"{days} 天前"
    text = f"（{prefix}）{str(event.get('summary') or '').strip()}"
    linked = store.memories_for_event(str(event["event_id"]), limit=1)
    if linked:
        text += f"，你当时说「{linked[0]['content']}」"
    return text


def format_recall(store: RagStore, item: dict, kind: str = "memory") -> str:
    if kind == "event":
        return format_event_recall(store, item)
    text = str(item.get("content") or "").strip()
    return f"（你还记得吗）{text}"


def mark_recalled(store: RagStore, memory_ids=(), event_ids=()) -> None:
    """播报成功后打时间戳，避免同一件事反复被提起。"""
    stamp = now_iso()
    with store.connect() as db:
        for memory_id in memory_ids:
            db.execute("UPDATE memories SET last_recalled_at = ? WHERE memory_id = ?", (stamp, memory_id))
        for event_id in event_ids:
            db.execute("UPDATE events SET last_recalled_at = ? WHERE event_id = ?", (stamp, event_id))
