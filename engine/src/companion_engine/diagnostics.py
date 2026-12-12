import asyncio
import json
import os
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from uuid import UUID

import httpx
from fastapi import HTTPException


LOG_DIR = Path(__file__).resolve().parents[3] / "logs"
_TRACE: ContextVar["TurnTrace | None"] = ContextVar("turn_trace", default=None)
SIMULATIONS = {"asr_timeout": "asr_stream", "vision_error": "vision", "tts_error": "tts"}


def error_code(error: BaseException) -> str:
    if isinstance(error, (TimeoutError, httpx.TimeoutException)):
        return "timeout"
    if isinstance(error, asyncio.CancelledError):
        return "cancelled"
    if isinstance(error, httpx.HTTPStatusError):
        return f"upstream_http_{error.response.status_code}"
    if isinstance(error, httpx.RequestError):
        return "upstream_network"
    if isinstance(error, HTTPException):
        return f"http_{error.status_code}"
    if isinstance(error, (ValueError, KeyError, TypeError, AttributeError, IndexError)):
        return "invalid_response"
    return "internal_error"


class TurnTrace:
    def __init__(self, turn_id: UUID | None, fault: str | None):
        self.turn_id = str(turn_id) if turn_id else None
        self.fault = fault if os.getenv("COMPANION_ENABLE_FAULTS") == "1" else None
        self.metrics: list[dict] = []

    @contextmanager
    def activate(self):
        token = _TRACE.set(self)
        try:
            yield
        finally:
            _TRACE.reset(token)

    def record(self, stage: str, started: float, error: str | None = None) -> None:
        event = {"stage": stage, "ms": round((perf_counter() - started) * 1000)}
        if error:
            event["error"] = error
        self.metrics.append(event)
        if self.turn_id:
            append_event({"turn_id": self.turn_id, **event})


def append_event(fields: dict) -> None:
    """把一条诊断事件写入 logs/engine.jsonl，失败不影响对话。"""
    payload = {"time": datetime.now(timezone.utc).isoformat(), **fields}
    try:
        LOG_DIR.mkdir(exist_ok=True)
        with (LOG_DIR / "engine.jsonl").open("a", encoding="utf8") as file:
            file.write(json.dumps(payload) + "\n")
    except OSError:
        pass


def report(**fields) -> None:
    """给当前回合附带一条带数据的诊断记录（如上下文预算、记忆水位）。"""
    trace = _TRACE.get()
    if trace is not None and trace.turn_id:
        append_event({"turn_id": trace.turn_id, **fields})


def event(**fields) -> None:
    """写下与具体回合无关的诊断事件（如摘要发布、后台压缩）。"""
    append_event(fields)


@contextmanager
def measure(stage: str):
    started = perf_counter()
    trace = _TRACE.get()
    fault = trace.fault if trace else None
    simulated = bool(fault and SIMULATIONS.get(fault) == stage)
    try:
        if simulated:
            if fault == "asr_timeout":
                raise httpx.ReadTimeout("Simulated")
            raise httpx.RequestError("Simulated")
        yield
    except BaseException as error:
        if trace:
            trace.record(stage, started, f"simulated_{fault}" if simulated else error_code(error))
        raise
    else:
        if trace:
            trace.record(stage, started)
