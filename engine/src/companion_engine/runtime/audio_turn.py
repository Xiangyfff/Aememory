import asyncio
from dataclasses import dataclass, field
from time import monotonic
from uuid import UUID

from ..diagnostics import TurnTrace
from ..perception.world_state import WorldSnapshot

@dataclass
class AudioTurn:
    id: UUID
    fault: str | None
    deadline: float = field(default_factory=lambda: monotonic() + 35)
    frame_count: int = 0
    stream_reply: bool = False
    trace: TurnTrace = field(init=False)
    asr_queue: asyncio.Queue[bytes | None] | None = None
    asr_task: asyncio.Task[str] | None = None
    asr_sealed_at: float | None = None
    image: asyncio.Future[bytes | None] | None = None
    image_deadline: float = 0
    world: WorldSnapshot | None = None
    game_context: bool = False

    def __post_init__(self):
        self.trace = TurnTrace(self.id, self.fault)
