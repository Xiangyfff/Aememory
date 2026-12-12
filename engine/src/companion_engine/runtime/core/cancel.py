"""取消与结果有效性。

取消分三层：物理取消（asyncio 任务）、逻辑取消（CancelToken）、结果处置
（ResultGate）。设计理念强调「过期的是结果在当前交互中的使用资格，不一定是
结果本身」——因此这里只判断「能不能用」，不做「杀不杀」。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from enum import StrEnum
from uuid import UUID

from .turns import TurnState, TERMINAL_STATES


class CancelReason(StrEnum):
    BARGE_IN = "barge_in"
    USER = "user"
    SESSION_CLOSED = "session_closed"
    DEADLINE = "deadline"
    SUPERSEDED = "superseded"
    REJECTED = "rejected"


@dataclass(slots=True)
class CancelToken:
    turn_id: UUID
    reason: CancelReason | None = None
    _event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    def cancel(self, reason: CancelReason) -> None:
        if self._event.is_set():
            return
        self.reason = reason
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    async def wait(self) -> None:
        await self._event.wait()


class Verdict(StrEnum):
    ACCEPT = "accept"
    STALE = "stale"
    DROPPED = "dropped"


def check_result(*, result_turn_id: UUID, active_turn_id: UUID | None, turn_state: TurnState,
                 token: CancelToken | None) -> Verdict:
    """判断一个迟到的结果还能不能被当前 Turn 使用。

    这里只覆盖「回合级」结果（模型答案、上下文、检索）；TTS 分段属于
    OutputSession 自己管理，不经过这个入口。
    """
    if active_turn_id is None or result_turn_id != active_turn_id:
        return Verdict.STALE
    if token is not None and token.cancelled:
        return Verdict.STALE
    if turn_state in TERMINAL_STATES:
        return Verdict.DROPPED
    if turn_state is TurnState.OUTPUTTING:
        # 已经进入输出阶段，只接受同一 Turn 的输出相关结果；模型结果到达即视为过期。
        return Verdict.DROPPED
    return Verdict.ACCEPT


@dataclass(slots=True)
class CancelPolicy:
    """确认后的打断策略：开口即抢占。"""

    barge_in: bool = True
    keep_text_for_log: bool = True
