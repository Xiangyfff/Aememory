"""把回合写进 RAG 库，并让会话整理在后台跑。

对话主路径只做一次 INSERT；整理按批触发，失败不影响回复。
"""

from __future__ import annotations

import threading

from ..rag.ingest import digest
from ..rag.models import Turn
from ..rag.store import RagStore, fingerprint, now_iso


class TurnRecorder:
    def __init__(self, store: RagStore):
        self.store = store
        self._ord = 0
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None

    def record(self, session_id, role: str, text: str, ts: str | None = None, scene: str = "") -> Turn | None:
        content = (text or "").strip()
        if not content:
            return None
        with self._lock:
            self._ord += 1
            turn = Turn(
                turn_id="t-" + fingerprint(str(session_id), str(self._ord), content),
                session_id=str(session_id),
                ord=self._ord,
                role=role,
                content=content,
                ts=ts or now_iso(),
                scene=scene,
            )
        self.store.add_turn(turn)
        return turn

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
