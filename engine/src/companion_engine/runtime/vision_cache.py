"""Screens the player already asked about, so a second glance is free.

Reuse a description for up to two minutes when scene, detail level and
frame fingerprint still match.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from time import monotonic
from typing import Literal

from PIL import Image

GRID_COLUMNS = 16
GRID_ROWS = 9
CELLS = GRID_COLUMNS * GRID_ROWS
CHANNEL_DELTA = 20
MAX_VALID_SECONDS = 120.0
SIMILAR_COVERAGE = 0.08
VisionDetail = Literal["overview", "detail"]


def fingerprint(jpeg: bytes) -> bytes:
    """Reduce a JPEG to a 16x9 colour grid; the size of the source never matters."""
    image = Image.open(io.BytesIO(jpeg)).convert("RGB")
    return image.resize((GRID_COLUMNS, GRID_ROWS), Image.Resampling.BILINEAR).tobytes()


def changed_fraction(left: bytes, right: bytes) -> float:
    if len(left) != len(right):
        return 1.0
    changed = 0
    for index in range(CELLS):
        base = index * 3
        for channel in range(3):
            if abs(left[base + channel] - right[base + channel]) >= CHANNEL_DELTA:
                changed += 1
                break
    return changed / CELLS


def similar(left: bytes, right: bytes) -> bool:
    return changed_fraction(left, right) <= SIMILAR_COVERAGE


@dataclass(slots=True)
class Frame:
    jpeg: bytes
    scene: str
    fingerprint: bytes
    captured_at: float = field(default_factory=monotonic)

    @classmethod
    def of(cls, jpeg: bytes, scene: str) -> "Frame":
        return cls(jpeg=jpeg, scene=scene, fingerprint=fingerprint(jpeg))


@dataclass(slots=True)
class Entry:
    fingerprint: bytes
    scene: str
    description: str
    detail: VisionDetail
    created_at: float


@dataclass(slots=True)
class Lookup:
    description: str | None
    reason: str

    @property
    def hit(self) -> bool:
        return self.description is not None


class VisionCache:
    """Keeps at most two descriptions; games change scenes more often than that."""

    def __init__(self, capacity: int = 2) -> None:
        self._entries: list[Entry] = []
        self._capacity = capacity

    def lookup(self, frame: Frame, now: float | None = None, *, detail: VisionDetail = "overview") -> Lookup:
        now = monotonic() if now is None else now
        if not self._entries:
            return Lookup(None, "empty")
        if self._entries[-1].scene != frame.scene:
            self._entries.clear()
            return Lookup(None, "scene")
        entry = next((entry for entry in self._entries if entry.detail == detail), None)
        if entry is None:
            return Lookup(None, "detail")
        if not similar(entry.fingerprint, frame.fingerprint):
            return Lookup(None, "changed")
        if now - entry.created_at > MAX_VALID_SECONDS:
            return Lookup(None, "aged")
        return Lookup(entry.description, "stable")

    def remember(self, frame: Frame, description: str, now: float | None = None, *, detail: VisionDetail = "overview") -> None:
        now = monotonic() if now is None else now
        self._entries = [entry for entry in self._entries if entry.scene == frame.scene and entry.detail != detail]
        self._entries.append(Entry(frame.fingerprint, frame.scene, description, detail, now))
        del self._entries[: max(0, len(self._entries) - self._capacity)]

    def clear(self) -> None:
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)
