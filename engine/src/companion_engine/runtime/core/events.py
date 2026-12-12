"""RuntimeEvent：所有输入在进入 Runtime 之前被规范化为同一形状。

现有 WebSocket 控制帧、二进制音频帧、HTTP 文字请求、主动交流与内部定时器
都通过这里统一表达，Runtime 只需要消费一个队列。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Mapping
from uuid import UUID, uuid4


class EventKind(StrEnum):
    SPEECH_START = "speech_start"
    SPEECH_FRAME = "speech_frame"
    SPEECH_FINISH = "speech_finish"
    TEXT_SUBMIT = "text_submit"
    IMAGE_READY = "image_ready"
    IMAGE_UNAVAILABLE = "image_unavailable"
    WORLD_SNAPSHOT = "world_snapshot"
    SCENE_CHANGED = "scene_changed"
    CANCEL = "cancel"
    CLOSE_SESSION = "close_session"
    PROACTIVE_TRIGGER = "proactive_trigger"
    PROACTIVE_PLAYED = "proactive_played"
    TASK_FINISHED = "task_finished"
    TASK_FAILED = "task_failed"
    DEADLINE_REACHED = "deadline_reached"


class EventSource(StrEnum):
    PLAYER = "player"
    GAME = "game"
    SYSTEM = "system"
    RUNTIME = "runtime"


@dataclass(frozen=True, slots=True)
class RuntimeEvent:
    kind: EventKind
    source: EventSource
    occurred_at: int
    session_id: UUID | None = None
    turn_id: UUID | None = None
    payload: Mapping[str, Any] = field(default_factory=dict)
    dedupe_key: str | None = None
    event_id: UUID = field(default_factory=uuid4)

    def __post_init__(self) -> None:
        # payload 跨协程传递，冻结成只读视图，避免调用方中途改内容。
        object.__setattr__(self, "payload", MappingProxyType(dict(self.payload)))
        if self.occurred_at < 0:
            raise ValueError("occurred_at 必须是非负毫秒时间戳")

    def with_turn(self, turn_id: UUID) -> "RuntimeEvent":
        return RuntimeEvent(
            kind=self.kind,
            source=self.source,
            occurred_at=self.occurred_at,
            session_id=self.session_id,
            turn_id=turn_id,
            payload=self.payload,
            dedupe_key=self.dedupe_key,
            event_id=self.event_id,
        )


def event(kind: EventKind, source: EventSource, *, occurred_at: int, **payload: Any) -> RuntimeEvent:
    """构造事件的便捷函数，payload 以关键字参数传入。"""
    return RuntimeEvent(kind=kind, source=source, occurred_at=occurred_at, payload=payload)
