"""P0 验收：取消、超时、异常、断线四条异常路径，以及 Turn 状态在会话里的落地。

这些用例使用 VoiceSession、模拟 socket 和临时 SQLite 库，不依赖网络与模型；
`tests/companion_voice_smoke.py` 负责正常链路的等价性。
"""

import asyncio
import json
import os
import tempfile
import threading
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException

from companion_engine import diagnostics
from companion_engine.providers import streaming_asr
from companion_engine.rag import RagStore
from companion_engine.runtime import voice_session as realtime
from companion_engine.runtime import turn_service as turns
from companion_engine.runtime.conversation import Conversation
from companion_engine.runtime.core.cancel import Verdict
from companion_engine.runtime.core.turns import TurnState


def make_session(store=None):
    socket = AsyncMock()
    conversation = Conversation(rag_store=store)
    config = streaming_asr.StreamingAsrConfig("test")
    conversation.realtime_connected = True
    socket.app.state.conversation = conversation
    return socket, conversation, realtime.VoiceSession(socket, conversation, config)


def start_frame(turn, **extra):
    return json.dumps({"type": "start", "turn_id": str(turn), "reply_stream": True, **extra})


def finish_frame(turn, frames=1, keep=1):
    return json.dumps({"type": "finish", "turn_id": str(turn), "frames": frames,
                       "keep_frames": keep, "has_image": False})


async def submit(session, turn):
    """走一遍 start → finish（无音频帧），让 VoiceSession 真正启动回合。"""
    await session.control(start_frame(turn))
    await session.binary(realtime.HEADER.pack(realtime.PCM, turn.bytes, 0) + bytes(realtime.PCM_FRAME_BYTES))
    await session.control(finish_frame(turn))


async def check_error_becomes_warning():
    socket, conversation, session = make_session()
    turn = uuid4()

    async def boom(*_args, **_kwargs):
        raise RuntimeError("模拟模型崩溃")

    with patch.object(session, "stream_reply", boom):
        await submit(session, turn)
        await asyncio.wait_for(session.worker, 2)

    last = socket.send_json.await_args.args[0]
    assert last["type"] == "turn_result" and "未能完成" in last["warning"], last
    assert conversation.runtime.turns.active.state is TurnState.FAILED
    assert not conversation.runtime.is_current(turn)


async def check_timeout_becomes_warning():
    socket, conversation, session = make_session()
    turn = uuid4()

    async def slow(*_args, **_kwargs):
        # 与 turn_service 超时后抛出的错误一致。
        raise HTTPException(504, "本轮实时问答超时。")

    with patch.object(session, "stream_reply", slow):
        await submit(session, turn)
        await asyncio.wait_for(session.worker, 2)

    last = socket.send_json.await_args.args[0]
    assert last["type"] == "turn_result" and "超时" in last["warning"], last
    assert conversation.runtime.turns.active.state is TurnState.FAILED


async def check_recording_failure_releases_turn():
    with tempfile.TemporaryDirectory() as directory:
        store = RagStore(Path(directory) / "history.sqlite3")
        store.migrate()
        socket, conversation, session = make_session(store)
        first, second = uuid4(), uuid4()
        failed, saved = threading.Event(), threading.Event()
        errors = []

        def observe(fields):
            if fields["stage"] == "turn_record_failed":
                errors.append(fields)
                failed.set()

        with store.connect() as db:
            db.execute("""CREATE TRIGGER fail_answer BEFORE INSERT ON turns
                          WHEN NEW.role = 'assistant'
                          BEGIN SELECT RAISE(ABORT, 'private message'); END""")
        result = turns.TurnResult(transcript="问题", answer="回答")
        with (
            patch.object(diagnostics, "append_event", side_effect=observe),
            patch.object(session, "stream_reply", new=AsyncMock(return_value=(result, None))),
            patch.object(conversation.recorder, "flush", side_effect=saved.set) as flush,
        ):
            await submit(session, first)
            await asyncio.wait_for(session.worker, 2)
            assert not conversation.runtime.busy and session.streaming_audio is None
            assert conversation.runtime.current().state is TurnState.COMPLETED
            assert await asyncio.to_thread(failed.wait, 2)
            assert errors == [dict(stage="turn_record_failed", turn_id=str(first), error="IntegrityError")]
            assert not store.recent_turns()
            with store.connect() as db:
                assert db.execute("SELECT count(*) FROM turns_fts").fetchone()[0] == 0
                db.execute("DROP TRIGGER fail_answer")

            await submit(session, second)
            await asyncio.wait_for(session.worker, 2)
            assert await asyncio.to_thread(saved.wait, 2)
            flush.assert_called_once()
            assert not conversation.runtime.busy
            assert [row["role"] for row in store.recent_turns()] == ["user", "assistant"]
            results = [c.args[0] for c in socket.send_json.await_args_list if c.args[0]["type"] == "turn_result"]
            assert [(r["turn_id"], r["answer"]) for r in results] == [(str(first), "回答"), (str(second), "回答")]
        conversation.close()


async def check_locked_history_allows_next_turn():
    with tempfile.TemporaryDirectory() as directory:
        store = RagStore(Path(directory) / "history.sqlite3")
        store.migrate()
        socket, conversation, session = make_session(store)
        writing = threading.Event()
        add_turns = store.add_turns

        def write(rows):
            writing.set()
            add_turns(rows)

        replies = [(turns.TurnResult(transcript=q, answer=a), None) for q, a in [("一", "壹"), ("二", "贰")]]
        with (
            patch.object(session, "stream_reply", new=AsyncMock(side_effect=replies)),
            patch.object(store, "add_turns", side_effect=write),
            patch.object(conversation.recorder, "flush") as flush,
        ):
            try:
                with store.connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    for index in range(2):
                        await submit(session, uuid4())
                        await asyncio.wait_for(session.worker, 2)
                        assert not conversation.runtime.busy
                        if index == 0:
                            assert await asyncio.to_thread(writing.wait, 2)
                    flush.assert_not_called()
                    assert [c.args[0]["type"] for c in socket.send_json.await_args_list].count("turn_result") == 2
            finally:
                await asyncio.to_thread(conversation.recorder.close, wait=True)
            assert flush.call_count == 2
            assert [row["content"] for row in store.recent_turns()] == ["一", "壹", "二", "贰"]
        conversation.close()


async def check_cancel_stops_frames():
    socket, conversation, session = make_session()
    turn = uuid4()
    released = asyncio.Event()

    async def reply(*_args, **_kwargs):
        # 让 stream_reply 停在等待里，模拟「模型还在生成」时玩家打断。
        await released.wait()
        return turns.TurnResult(transcript="你好", answer="我是不会说完的。"), None

    with patch.object(session, "stream_reply", reply):
        await submit(session, turn)
        await asyncio.sleep(0.01)
        assert conversation.runtime.is_current(turn)
        worker = session.worker
        await session.cancel(turn)
        released.set()
        await asyncio.gather(worker, return_exceptions=True)

    assert conversation.runtime.turns.active.state is TurnState.INTERRUPTED
    assert conversation.runtime.cancelled(turn)
    sent = [call.args[0]["type"] for call in socket.send_json.await_args_list]
    assert "turn_result" not in sent, sent


async def check_disconnect_cancels_work():
    socket, conversation, session = make_session()
    turn = uuid4()
    started = asyncio.Event()

    async def reply(*_args, **_kwargs):
        started.set()
        await asyncio.sleep(30)
        return turns.TurnResult(transcript="你好", answer="迟到的回答"), None

    socket.receive.side_effect = [
        {"type": "websocket.receive", "text": start_frame(turn)},
        {"type": "websocket.receive", "text": finish_frame(turn)},
        {"type": "websocket.disconnect"},
    ]
    with patch.object(session, "stream_reply", reply):
        await asyncio.wait_for(session.run(), 2)
        await asyncio.sleep(0.05)

    # 断线进来时排队中的回答可能还没开始，重点是不能留下一个「永远在跑」的回合。
    assert conversation.runtime.turns.active.state is TurnState.INTERRUPTED
    assert not conversation.runtime.is_current(turn)


async def check_stale_result_after_new_turn():
    socket, conversation, session = make_session()
    runtime = conversation.runtime
    old, new = uuid4(), uuid4()
    runtime.begin_turn(old)
    runtime.advance(old, TurnState.PREPARING)
    # 开口即抢占：先取消旧回合，才能注册新回合（同一会话同时只有一个活跃 Turn）。
    assert runtime.cancel(old) is Verdict.STALE
    runtime.begin_turn(new)
    assert runtime.is_stale(old)
    assert not runtime.is_stale(new)
    runtime.finish(new, TurnState.COMPLETED, answer="新的回答")
    # 完成之后自己不再是「当前回合」，但结果属于丢弃而不是过期。
    assert runtime.verdict(new) is Verdict.DROPPED
    assert runtime.is_stale(old)


async def check_missing_asr_rejects_without_starting_turn():
    socket = AsyncMock()
    conversation = Conversation()
    session = realtime.VoiceSession(socket, conversation, None)
    await session.control(start_frame(uuid4()))
    expected = socket.send_json.await_args.args[0]
    assert expected["type"] == "error" and "流式识别未配置" in expected["warning"]
    assert session.audio is None and not conversation.runtime.busy


async def check_asr_timeout_releases_turn():
    socket, conversation, session = make_session()
    turn = uuid4()
    with patch.dict(os.environ, {"COMPANION_ENABLE_FAULTS": "1"}):
        await session.control(start_frame(turn, fault="asr_timeout"))
        await session.binary(realtime.HEADER.pack(realtime.PCM, turn.bytes, 0) + bytes(realtime.PCM_FRAME_BYTES))
        await session.control(finish_frame(turn))
        await asyncio.wait_for(session.worker, 2)
    outcome = socket.send_json.await_args.args[0]
    assert outcome["type"] == "turn_result" and "转写超时" in outcome["warning"]
    assert any(metric["error"] == "simulated_asr_timeout" for metric in outcome["metrics"] if "error" in metric)
    assert session.streaming_audio is None and not conversation.runtime.busy


async def main():
    with patch.object(realtime, "transcribe_stream", new=AsyncMock(return_value="你好")):
        await check_error_becomes_warning()
        await check_timeout_becomes_warning()
        await check_recording_failure_releases_turn()
        await check_locked_history_allows_next_turn()
        await check_cancel_stops_frames()
        await check_disconnect_cancels_work()
        await check_asr_timeout_releases_turn()
    await check_missing_asr_rejects_without_starting_turn()
    await check_stale_result_after_new_turn()
    print("Runtime P0: error, timeout, cancel, disconnect, stale result and SQLite recovery passed.")


if __name__ == "__main__":
    asyncio.run(main())
