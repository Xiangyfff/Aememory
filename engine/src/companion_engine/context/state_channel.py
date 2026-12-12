import os

from ..memory.session import SessionMemory, fact_key
from .models import StateLine


def enabled() -> bool:
    """状态通道开关；设为 0 时退回旧的摘要证据路径，用于对照实验。"""
    return os.getenv("COMPANION_STATE_CHANNEL", "1").strip() != "0"


def state_lines(memory: SessionMemory) -> tuple[StateLine, ...]:
    """把已知状态转成上下文状态行（旧→新）；完成/冲突项带上此前版本，避免丢目标。"""
    if not enabled():
        return ()
    previous: dict[tuple[str, str], list] = {}
    for fact in memory.previous_facts:
        if fact.item.kind != "topic":
            previous.setdefault(fact_key(fact.item), []).append(fact)
    lines = []
    for fact in memory.active_state():
        summary = fact.item.summary
        if fact.status in ("completed", "disputed"):
            prior = [item for item in previous.get(fact_key(fact.item), [])
                     if item.valid_until == fact.item.turn]
            if prior:
                summary = f"{summary}（此前：{prior[-1].item.summary}）"
        lines.append(StateLine(fact.item.turn, fact.item.subject, summary, fact.status))
    return tuple(lines)


def state_keys(memory: SessionMemory) -> frozenset[tuple[str, str]]:
    """已进入状态通道的事实标识，供证据选择去重。"""
    if not enabled():
        return frozenset()
    return frozenset(key for key in memory.state if key in memory.facts)
