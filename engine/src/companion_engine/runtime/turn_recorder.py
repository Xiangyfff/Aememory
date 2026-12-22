"""按会话顺序在后台保存已交付的问答，提交成功后触发记忆整理。"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

from ..diagnostics import event
from ..rag.ingest import digest
from ..rag.models import Turn
from ..rag.store import RagStore, fingerprint, now_iso


class TurnRecorder:
    def __init__(self, store: RagStore):
        self.store = store
        self._ord = 0
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="turn-recorder")
        self._slots = threading.BoundedSemaphore(8)
        self._generation = store.memory_generation

    def _turn(self, session_id, role: str, text: str | None, ts=None, scene="") -> Turn | None:
        content = (text or "").strip()
        if not content:
            return None
        with self._lock:
            self._ord += 1
            return Turn(
                turn_id="t-" + fingerprint(str(session_id), str(self._ord), content),
                session_id=str(session_id),
                ord=self._ord,
                role=role,
                content=content,
                ts=ts or now_iso(),
                scene=scene,
            )

    def record(self, session_id, role: str, text: str, ts: str | None = None, scene: str = "") -> Turn | None:
        turn = self._turn(session_id, role, text, ts, scene)
        if turn:
            self.store.add_turn(turn)
        return turn

    def enqueue(self, session_id, turn_id, transcript: str | None, answer: str | None) -> None:
        # 锁等待不能拖住下一次收音，也不能无限积压对话正文。
        if not self._slots.acquire(blocking=False):
            event(stage="turn_record_failed", turn_id=str(turn_id), error="queue_full")
            return
        try:
            self._writer.submit(self._save, session_id, turn_id, transcript, answer, now_iso())
        except (RuntimeError, OSError) as exc:
            self._slots.release()
            event(stage="turn_record_failed", turn_id=str(turn_id), error=type(exc).__name__)

    def _save(self, session_id, turn_id, transcript, answer, ts) -> None:
        try:
            with self.store.memory_lock:
                if self._generation != self.store.memory_generation:
                    return  # 清空记忆后，丢弃清空前已排队的问答。
                rows = [self._turn(session_id, "user", transcript, ts), self._turn(session_id, "assistant", answer, ts)]
                self.store.add_turns([row for row in rows if row is not None])
            self.flush()
        except Exception as exc:
            # 后台任务的异常不会返回给已完成的语音轮次。日志不含正文或数据库错误详情。
            event(stage="turn_record_failed", turn_id=str(turn_id), error=type(exc).__name__)
        finally:
            self._slots.release()

    def close(self, *, wait: bool = False) -> None:
        self._writer.shutdown(wait=wait)

    def flush(self) -> None:
        """后台整理；已有线程在跑就不重复起。"""
        if self._worker is not None and self._worker.is_alive():
            return
        self._worker = threading.Thread(target=self._drain, name="rag-digest", daemon=True)
        self._worker.start()

    def _drain(self) -> None:
        try:
            digest.run(self.store)
        except Exception:  # noqa: BLE001 - 后台任务失败只丢日志
            pass
