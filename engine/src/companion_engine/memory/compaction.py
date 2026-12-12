import asyncio
from collections import deque
from time import monotonic

import httpx

from ..diagnostics import event
from .session import PENDING_BYTES, Segment, SessionMemory

SUMMARY_SLOTS = asyncio.Semaphore(2)
SUMMARY_SESSION_INTERVAL = 15
SUMMARY_WINDOW = 60
SUMMARY_WINDOW_LIMIT = 6


class SummaryRateLimit:
    def __init__(self):
        self.starts: deque[float] = deque()

    def reserve(self, now: float, session_ready_at: float) -> float:
        """Reserve a request start or return seconds to wait without consuming quota."""
        while self.starts and now - self.starts[0] >= SUMMARY_WINDOW:
            self.starts.popleft()
        ready_at = session_ready_at
        if len(self.starts) >= SUMMARY_WINDOW_LIMIT:
            ready_at = max(ready_at, self.starts[0] + SUMMARY_WINDOW)
        if ready_at > now:
            return ready_at - now
        self.starts.append(now)
        return 0.0


SUMMARY_RATE_LIMIT = SummaryRateLimit()


class ConversationCompaction:
    def __init__(self, memory: SessionMemory):
        self.memory = memory
        self.worker: asyncio.Task | None = None
        self.retry_after = 0.0
        self.next_summary_at = 0.0

    def start(self, generate):
        if not self.memory.closed and monotonic() >= self.retry_after and (self.worker is None or self.worker.done()) and self.memory.select():
            self.worker = asyncio.create_task(self.run(generate))

    async def run(self, generate):
        while not self.memory.closed and (chunk := self.memory.select()):
            version = self.memory.version
            if chunk[0].size > PENDING_BYTES:
                self.memory.gaps += 1
                self.memory.publish(version, chunk, Segment(items=()))
                event(stage="summary_skip", turns=[chunk[0].number, chunk[-1].number], reason="pending_bytes")
                continue
            for attempt in range(3):
                try:
                    segment = await self.generate_segment(generate, chunk)
                    published = self.memory.publish(version, chunk, segment)
                    event(stage="summary_publish", turns=[chunk[0].number, chunk[-1].number],
                          items=len(segment.items), published=published,
                          watermark=self.memory.watermark, version=self.memory.version)
                    break
                except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, RuntimeError, TimeoutError):
                    if attempt == 2:
                        self.retry_after = monotonic() + 60
                        event(stage="summary_failed", turns=[chunk[0].number, chunk[-1].number],
                              attempts=attempt + 1)
                        return
                    await asyncio.sleep(2 ** attempt)

    async def generate_segment(self, generate, chunk):
        while True:
            async with SUMMARY_SLOTS:
                if self.memory.closed:
                    raise asyncio.CancelledError()
                now = monotonic()
                delay = SUMMARY_RATE_LIMIT.reserve(now, self.next_summary_at)
                if not delay:
                    self.next_summary_at = now + SUMMARY_SESSION_INTERVAL
                    async with asyncio.timeout(20):
                        return await generate(chunk, tuple(self.memory.state.values())[-24:])
            await asyncio.sleep(delay)

    def close(self):
        if self.worker is not None:
            self.worker.cancel()
            self.worker = None
