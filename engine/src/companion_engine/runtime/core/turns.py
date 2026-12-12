"""Turn：一次交互的生命周期。

Turn 表达「交互资格」，而不是一次模型调用：一次 Turn 里可以有多次模型调用
（工具循环）、多个 Task，以及一条独立的语音输出管线。状态迁移规则集中在这里，
其它模块只能通过 `advance()` 修改状态，避免状态散落在闭包里。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Mapping, Any
from uuid import UUID, uuid4


class TurnState(StrEnum):
    CREATED = "CREATED"
    PREPARING = "PREPARING"
    RUNNING = "RUNNING"
    WAITING_TOOL = "WAITING_TOOL"
    GENERATING = "GENERATING"
    OUTPUTTING = "OUTPUTTING"
    COMPLETED = "COMPLETED"
    INTERRUPTED = "INTERRUPTED"
    TIMED_OUT = "TIMED_OUT"
    FAILED = "FAILED"


TERMINAL_STATES = frozenset({
    TurnState.COMPLETED,
    TurnState.INTERRUPTED,
    TurnState.TIMED_OUT,
    TurnState.FAILED,
})

# 只允许前进或终止，不允许回到 CREATED/PREPARING。
_TERMINALS = frozenset({
    TurnState.COMPLETED, TurnState.INTERRUPTED, TurnState.TIMED_OUT, TurnState.FAILED,
})

ALLOWED: Mapping[TurnState, frozenset[TurnState]] = {
    TurnState.CREATED: frozenset({TurnState.PREPARING, TurnState.INTERRUPTED, TurnState.FAILED}),
    TurnState.PREPARING: frozenset({
        TurnState.RUNNING, TurnState.INTERRUPTED, TurnState.TIMED_OUT, TurnState.FAILED,
    }),
    TurnState.RUNNING: frozenset({
        TurnState.GENERATING, TurnState.WAITING_TOOL, TurnState.INTERRUPTED,
        TurnState.TIMED_OUT, TurnState.FAILED,
    }),
    TurnState.WAITING_TOOL: frozenset({
        TurnState.RUNNING, TurnState.INTERRUPTED, TurnState.TIMED_OUT, TurnState.FAILED,
    }),
    TurnState.GENERATING: frozenset({
        TurnState.OUTPUTTING, TurnState.INTERRUPTED, TurnState.TIMED_OUT, TurnState.FAILED,
    }),
    TurnState.OUTPUTTING: frozenset({TurnState.COMPLETED, TurnState.INTERRUPTED, TurnState.FAILED}),
}

# 任何非终态都可以被打断/超时/失败/直接完成：终态是任意时刻可达的出口。
ALLOWED = {state: targets | _TERMINALS for state, targets in ALLOWED.items()}


class InvalidTransition(RuntimeError):
    """非法状态迁移：说明编排逻辑有 bug，应该立刻暴露而不是静默吞掉。"""


@dataclass(frozen=True, slots=True)
class Turn:
    session_id: UUID
    sequence: int
    created_at: int
    deadline_at: int | None = None
    state: TurnState = TurnState.CREATED
    answer: str | None = None
    warning: str | None = None
    interrupted_by: UUID | None = None
    meta: Mapping[str, Any] = field(default_factory=dict)
    turn_id: UUID = field(default_factory=uuid4)

    @property
    def finished(self) -> bool:
        return self.state in TERMINAL_STATES

    def advance(self, target: TurnState) -> "Turn":
        if target not in ALLOWED.get(self.state, frozenset()):
            raise InvalidTransition(f"{self.state} -> {target}")
        return replace(self, state=target)

    def finish(self, target: TurnState, *, answer: str | None = None, warning: str | None = None) -> "Turn":
        if target not in TERMINAL_STATES:
            raise InvalidTransition(f"finish 只能进入终态，收到 {target}")
        return replace(self, state=target, answer=answer, warning=warning)

    def interrupted_by_barge_in(self, by: UUID) -> "Turn":
        if self.finished:
            return self
        return replace(self, state=TurnState.INTERRUPTED, interrupted_by=by)


class TurnStore:
    """单个会话的 Turn 表：同一时刻只有一个活跃 Turn。"""

    def __init__(self, *, history: int = 32) -> None:
        self._turns: deque[Turn] = deque(maxlen=history)
        self._active: Turn | None = None
        self._sequence = 0

    @property
    def active(self) -> Turn | None:
        return self._active

    @property
    def active_turn_id(self) -> UUID | None:
        return self._active.turn_id if self._active else None

    def create(self, session_id: UUID, *, now_ms: int, deadline_ms: int | None = None,
               turn_id: UUID | None = None) -> Turn:
        if self._active is not None and not self._active.finished:
            raise InvalidTransition("同一会话已存在活跃 Turn，必须先取消或结束")
        self._sequence += 1
        self._active = Turn(session_id=session_id, sequence=self._sequence, created_at=now_ms,
                            deadline_at=deadline_ms, turn_id=turn_id or uuid4())
        self._turns.append(self._active)
        return self._active

    def update(self, turn: Turn) -> Turn:
        if self._active is None or self._active.turn_id != turn.turn_id:
            raise InvalidTransition("只能更新当前活跃 Turn")
        self._active = turn
        self._turns[-1] = turn
        return turn

    def advance(self, target: TurnState) -> Turn:
        if self._active is None:
            raise InvalidTransition("没有活跃 Turn")
        return self.update(self._active.advance(target))

    def finish(self, target: TurnState, *, answer: str | None = None,
               warning: str | None = None) -> Turn:
        if self._active is None:
            raise InvalidTransition("没有活跃 Turn")
        return self.update(self._active.finish(target, answer=answer, warning=warning))

    def is_current(self, turn_id: UUID) -> bool:
        return (self._active is not None and self._active.turn_id == turn_id
                and not self._active.finished)

    def history(self) -> tuple[Turn, ...]:
        return tuple(self._turns)
