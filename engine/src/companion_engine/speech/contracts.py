"""一次识别使用不可变的上下文。适配器不得跨轮持有队伍、原话或历史。"""
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class SpeechContext:
    game_context: bool = False
    members: tuple[str, ...] = ()
    active: str | None = None
    scene: str | None = None
    category: str | None = None
    recent: tuple[str, ...] = ()


@dataclass(frozen=True)
class Change:
    surface: str
    name: str
    category: str
    rule: str
    cost: float
    start: int


@dataclass(frozen=True)
class Rejection:
    surface: str
    name: str
    reason: str


@dataclass(frozen=True)
class Correction:
    text: str
    changes: tuple[Change, ...] = ()
    rejections: tuple[Rejection, ...] = ()
    ms: float = 0.0
    candidates: int = 0
    paired: bool = False

    @property
    def applied(self) -> int:
        return len(self.changes)

    @property
    def rules(self) -> tuple[str, ...]:
        return tuple(sorted({change.rule for change in self.changes}))

    @property
    def reasons(self) -> tuple[str, ...]:
        return tuple(sorted({rejection.reason for rejection in self.rejections}))


class SpeechAdapter(Protocol):
    version: str
    term_count: int

    def warm(self) -> None: ...
    def hotwords(self, context: SpeechContext) -> tuple[str, ...]: ...
    def diagnostics(self, words: tuple[str, ...]) -> dict[str, bool]: ...
    async def correct(self, text: str, context: SpeechContext) -> Correction: ...


class PlainSpeech:
    version = "plain"
    term_count = 0

    def warm(self):
        pass

    def hotwords(self, context: SpeechContext) -> tuple[str, ...]:
        return ()

    def diagnostics(self, words: tuple[str, ...]) -> dict[str, bool]:
        return {}

    async def correct(self, text: str, context: SpeechContext) -> Correction:
        return Correction(text)
