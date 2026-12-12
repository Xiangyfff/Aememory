"""主动回顾冒烟：到期记忆会播报一次，播完即标记；没有到期记忆时安静退出。"""

import asyncio
import tempfile
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from companion_engine.__main__ import create_app
from companion_engine.rag import RagStore
from companion_engine.rag.models import EventRecord, MemoryRecord
from companion_engine.rag.recall import due_events, due_memories
from companion_engine.rag.store import now_iso
from companion_engine import diagnostics
from companion_engine.runtime import turn_execution
from companion_engine.runtime.realtime_protocol import PROTOCOL


def send(socket, kind, turn_id, **fields):
    socket.send_json({"type": kind, "turn_id": str(turn_id), **fields})


def main() -> int:
    supplied = []

    async def speech(text, *, client=None):
        supplied.append(text)
        return b"fake-audio"

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        store = RagStore(root / "rag.sqlite3")
        store.migrate()
        stamp = now_iso()
        store.put_event(EventRecord(
            event_id="e-walk", title="赶路", summary="你们在雨林里改走山路，绕开了哨卡。",
            event_time=stamp, session_id="s", confidence=0.9, importance=0.9,
        ))
        store.put_memory(MemoryRecord(
            memory_id="pref", kind="preference", subject="偏好",
            content="你更喜欢走山路，不喜欢走公路。", valid_from=stamp,
            importance=0.9, created_at=stamp, updated_at=stamp,
        ))
        store.link_memory_events("pref", ("e-walk",), 0.9)
        app = create_app("test", rag_store=store)
        session_id = uuid4()
        with (
            patch.object(turn_execution, "request_speech", side_effect=speech),
            patch.object(diagnostics, "LOG_DIR", root / "logs"),
            TestClient(app, headers={"Authorization": "Bearer test"}) as client,
        ):
            connection = f"/api/v1/realtime/{session_id}"
            with client.websocket_connect(connection, subprotocols=[PROTOCOL, "bearer.test"]) as socket:
                assert socket.receive_json()["type"] == "ready"
                turn_id = uuid4()
                send(socket, "proactive", turn_id, trigger={"kind": "recall"})
                assert socket.receive_bytes(), "应收到语音帧"
                end = socket.receive_json()
                assert end["type"] == "speech_end" and end["ok"], end
                assert "绕开了哨卡" in end["text"] and "你当时说" in end["text"], end
                assert supplied and "山路" in supplied[0], supplied
                assert due_events(store) == [] and due_memories(store) == [], "播报后应标记已回顾"
                print("recall spoken and marked passed")

                idle = uuid4()
                send(socket, "proactive", idle, trigger={"kind": "recall"})
                quiet = socket.receive_json()
                assert quiet["type"] == "speech_end" and not quiet["ok"], quiet
                print("no due memory stays quiet passed")
                socket.close()
                socket.portal.call(asyncio.sleep, 0.1)
        print("All recall checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
