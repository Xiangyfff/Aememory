"""SessionRuntime：单个会话的运行时状态持有者。

P0 阶段只做「状态与判定」，不接管执行：VoiceSession 仍然是执行器，
但它的 Turn 注册、取消令牌、迟到结果判定都从这里出，避免状态散落在闭包里。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from time import time_ns
from uuid import UUID

from .cancel import CancelReason, CancelToken, Verdict, check_result
from .turns import InvalidTransition, Turn, TurnState, TurnStore


@dataclass(slots=True)
class SessionRuntime:
    session_id: UUID
    turns: TurnStore = field(default_factory=TurnStore)
    _tokens: dict[UUID, CancelToken] = field(default_factory=dict)

    def begin_turn(self, turn_id: UUID, *, deadline_ms: int | None = None) -> Turn:
        turn = self.turns.create(
            self.session_id,
            now_ms=time_ns() // 1_000_000,
            deadline_ms=deadline_ms,
            turn_id=turn_id,
        )
        self._tokens[turn_id] = CancelToken(turn_id=turn_id)
        return turn


    def has(self, turn_id: UUID) -> bool:
        return turn_id in self._tokens

    def ensure(self, turn_id: UUID, *, deadline_ms: int | None = None) -> Turn:
        """登记 Turn（幂等）：start 阶段就要有取消令牌，后续判定不必再看别的台账。"""
        if turn_id in self._tokens:
            return self.turns.active
        return self.begin_turn(turn_id, deadline_ms=deadline_ms)

    @property
    def busy(self) -> bool:
        active = self.turns.active
        return active is not None and not active.finished

    def current(self) -> Turn | None:
        return self.turns.active

    def submitted(self, turn_id: UUID) -> bool:
        """该 Turn 是否已经进入处理阶段（START 之后又收到同一 turn_id 的提交）。"""
        active = self.turns.active
        return (active is not None and active.turn_id == turn_id
                and active.state is not TurnState.CREATED)

    def cancelled(self, turn_id: UUID) -> bool:
        token = self._tokens.get(turn_id)
        return token is not None and token.cancelled

    def token(self, turn_id: UUID) -> CancelToken | None:
        return self._tokens.get(turn_id)

    def is_current(self, turn_id: UUID) -> bool:
        return self.turns.is_current(turn_id)

    def is_stale(self, turn_id: UUID) -> bool:
        """该 Turn 的结果是否已经过期：它不再是会话里正在进行的回合。"""
        return not self.is_current(turn_id)

    def advance(self, turn_id: UUID, state: TurnState) -> Turn | None:
        if not self.is_current(turn_id):
            return None
        try:
            return self.turns.advance(state)
        except InvalidTransition:
            return None

    def finish(self, turn_id: UUID, state: TurnState, *, answer: str | None = None,
               warning: str | None = None) -> Turn | None:
        if not self.is_current(turn_id):
            return None
        try:
            return self.turns.finish(state, answer=answer, warning=warning)
        except InvalidTransition:
            return None

    def cancel(self, turn_id: UUID, reason: CancelReason = CancelReason.USER) -> Verdict:
        token = self._tokens.get(turn_id)
        if token is None:
            return Verdict.STALE
        token.cancel(reason)
        if self.is_current(turn_id):
            self.finish(turn_id, TurnState.INTERRUPTED)
        # 被取消的回合，其结果在取消那一刻起就不再有使用资格。
        return Verdict.STALE

    def verdict(self, turn_id: UUID) -> Verdict:
        turn = self.turns.active
        token = self._tokens.get(turn_id)
        return check_result(
            result_turn_id=turn_id,
            active_turn_id=turn.turn_id if turn else None,
            turn_state=turn.state if turn else TurnState.FAILED,
            token=token,
        )

    def forget(self, turn_id: UUID) -> None:
        """Turn 结束后只保留最近的令牌，避免长会话累积。"""
        if len(self._tokens) > 64:
            for key in list(self._tokens)[:-32]:
                if key != self.turns.active_turn_id:
                    self._tokens.pop(key, None)
