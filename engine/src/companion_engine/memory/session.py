import re
from collections import deque
from dataclasses import dataclass, replace
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

RECENT_TURNS = 12
PENDING_BYTES = 8 * 1024
TRIGGER_BYTES = 6 * 1024
RAW_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class Turn:
    number: int
    question: str
    answer: str

    @property
    def size(self):
        return len(self.question.encode("utf-8")) + len(self.answer.encode("utf-8"))


class Item(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid", frozen=True)
    turn: int
    kind: Literal["topic", "decision", "goal", "preference"]
    operation: Literal["add", "supersede", "complete", "retract"]
    subject: str = Field(min_length=1, max_length=40)
    quote: str = Field(min_length=2, max_length=180)
    summary: str = Field(min_length=2, max_length=180)


class Segment(BaseModel):
    items: tuple[Item, ...] = Field(max_length=12)


def fact_key(item: Item) -> tuple[str, str]:
    """状态事实的稳定标识：同一 kind + subject 视为同一条状态。"""
    return item.kind, re.sub(r"\s+", "", item.subject).casefold()


@dataclass(frozen=True)
class FactVersion:
    item: Item
    valid_until: int | None = None
    replacement_turn: int | None = None
    status: Literal["active", "superseded", "completed", "retracted", "disputed"] = "active"


class SessionMemory:
    def __init__(self):
        self.raw: deque[Turn] = deque()
        self.segments: deque[tuple[int, int, tuple[Item, ...]]] = deque(maxlen=64)
        self.state: dict[tuple[str, str], Item] = {}
        self.facts: dict[tuple[str, str], FactVersion] = {}
        self.previous_facts: deque[FactVersion] = deque(maxlen=192)
        self.number = self.watermark = self.version = self.gaps = self.raw_size = 0
        self.closed = False

    def append(self, question: str, answer: str):
        self.number += 1
        item = Turn(self.number, question, answer)
        self.raw.append(item)
        self.raw_size += item.size
        while len(self.raw) > 512 or self.raw_size > RAW_BYTES:
            removed = self.raw.popleft()
            self.raw_size -= removed.size
            if removed.number > self.watermark:
                self.gaps += 1
                self.watermark = removed.number
                self.version += 1

    def active_state(self) -> tuple[FactVersion, ...]:
        """当前已知的状态事实，旧→新排序；被替换的旧版本不进状态通道，但撤回项要保留为「已撤回」。"""
        return tuple(sorted((self.facts[key] for key in self.state
                             if key in self.facts and self.facts[key].status in
                             ("active", "completed", "disputed", "retracted")),
                            key=lambda fact: (fact.item.turn, fact.item.subject)))

    def recent(self, limit: int) -> tuple[tuple[str, str], ...]:
        """按时间顺序返回最近 limit 轮原文，供上下文按预算回填。"""
        return tuple((turn.question, turn.answer) for turn in list(self.raw)[-limit:])

    def select(self):
        pending = [turn for turn in list(self.raw)[:-RECENT_TURNS] if turn.number > self.watermark]
        if len(pending) < 12 and sum(turn.size for turn in pending) < TRIGGER_BYTES:
            return ()
        chunk = []
        size = 0
        for turn in pending:
            if chunk and size + turn.size > PENDING_BYTES:
                break
            chunk.append(turn)
            size += turn.size
            if len(chunk) == 12:
                break
        return tuple(chunk)

    def publish(self, version, chunk, segment):
        if self.closed or version != self.version or chunk[0].number != self.watermark + 1:
            return False
        originals = {turn.number: turn.question for turn in chunk}
        if any(item.quote not in originals.get(item.turn, "") for item in segment.items):
            raise ValueError("Unverified summary quote")
        for item in sorted(segment.items, key=lambda item: item.turn):
            if item.kind == "topic":
                continue
            key = fact_key(item)
            previous = self.facts.pop(key, None)
            status = {"complete": "completed", "retract": "retracted"}.get(item.operation, "active")
            if previous is not None:
                if item.operation == "add" and previous.item.summary != item.summary:
                    status = "disputed"
                self.previous_facts.append(replace(previous, valid_until=item.turn, replacement_turn=item.turn,
                                                   status="disputed" if status == "disputed" else "superseded"))
            self.facts[key] = FactVersion(item, status=status)
            self.state.pop(key, None)
            self.state[key] = item
            if len(self.state) > 96:
                oldest = next(iter(self.state))
                self.state.pop(oldest)
                self.facts.pop(oldest)
        self.segments.append((chunk[0].number, chunk[-1].number, segment.items))
        self.watermark = chunk[-1].number
        self.version += 1
        return True

    def snapshot(self):
        return (*self.facts.values(), *self.previous_facts,
                *(FactVersion(item) for _, _, items in self.segments for item in items if item.kind == "topic"))

    def close(self):
        self.closed = True
        self.version += 1
        self.raw.clear()
        self.raw_size = 0
        self.segments.clear()
        self.state.clear()
        self.facts.clear()
        self.previous_facts.clear()
