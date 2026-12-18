"""回合执行：start_answer / answer / stream_reply / stream_speech / speech / proactive。

这些函数只通过传入的 ``session``（VoiceSession）读连接状态、发帧，不持有自己的状态；
协议解析仍留在 ``voice_session.py``。测试可以照旧 patch``session.stream_reply`` 等属性，
因为 VoiceSession 上的同名方法只是转调这里。
"""

from __future__ import annotations

import asyncio
import io
import sqlite3
from collections import Counter
from dataclasses import dataclass
from functools import partial
from time import monotonic, perf_counter
from uuid import UUID

from fastapi import HTTPException, UploadFile
from starlette.datastructures import Headers

from .audio_turn import AudioTurn
from .speech_context import current_context, recent
from ..speech.contracts import SpeechContext
from .media import ImageInput
from .realtime_protocol import IMAGE_WAIT_SECONDS, MAX_SENTENCE_LENGTH, MAX_SPEECH_SEGMENTS, SENTENCE_END
from .core.session import SessionRuntime
from .core.turns import InvalidTransition, TurnState
from .turn_service import submit_turn
from ..diagnostics import TurnTrace, event, measure, report
from .speech_output import SpeechError, request_speech, send_speech_frames as emit_frames, stream_speech as send_pcm_reply
from ..providers.tts import pcm_chunks


def start_answer(session, audio: AudioTurn, has_image: bool):
    session.audio = None
    session.work_id = audio.id
    try:
        session.conversation.runtime.ensure(audio.id, deadline_ms=None)
    except InvalidTransition:
        event(stage="runtime_turn_conflict", turn_id=str(audio.id))
    if has_image:
        audio.image = asyncio.get_running_loop().create_future()
        audio.image_deadline = monotonic() + IMAGE_WAIT_SECONDS
        session.pending_image = audio
    session.worker = asyncio.create_task(session.answer(audio))

async def wait_for_image(session, audio: AudioTurn) -> UploadFile | None:
    if audio.image is None:
        return None
    try:
        with measure("image_wait"):
            async with asyncio.timeout(max(0, audio.image_deadline - monotonic())):
                image = await audio.image
            if image is None:
                raise HTTPException(422, "本轮没有可用的游戏截图。请保持已连接的游戏窗口在前台后再试。")
    except TimeoutError as exc:
        raise HTTPException(504, "本轮游戏截图准备超时。请在游戏前台再问一次。") from exc
    return upload(image, "image/jpeg")

@dataclass(slots=True)
class TurnRun:
    """一轮问答在内存里的全部中间值，四段之间只传这个对象。"""

    audio: AudioTurn
    trace: TurnTrace
    runtime: SessionRuntime
    transcript: str = ""
    speech_context: SpeechContext = SpeechContext()
    image: object = None
    result: object = None
    speech_warning: str | None = None


async def prepare(session, run: TurnRun) -> None:
    """等转写、把本轮标成 PREPARING。"""
    audio = run.audio
    run.runtime.advance(audio.id, TurnState.PREPARING)
    if audio.asr_task is None:
        raise HTTPException(503, "本轮未启动火山流式识别，请重新提问。")
    try:
        async with asyncio.timeout(10):
            run.transcript = await audio.asr_task
    except TimeoutError as exc:
        raise HTTPException(504, "等待流式转写结果超时，请重新提问。") from exc
    # 最终转写只纠正一次；字幕、主 Agent 输入和本轮记录共用 correction.text。
    adapter = session.conversation.speech_adapter
    context = run.speech_context = current_context(audio, recent(session.conversation))
    started = perf_counter()
    correction = await adapter.correct(run.transcript, context)
    if run.runtime.is_stale(audio.id) or run.runtime.cancelled(audio.id) or session.conversation.closed.is_set():
        raise asyncio.CancelledError
    elapsed_ms = round((perf_counter() - started) * 1000)
    run.transcript = correction.text
    run.trace.metrics.append({"stage": "asr_correction", "ms": elapsed_ms})
    report(
        stage="asr_correction", version=adapter.version, terms=adapter.term_count,
        party_size=len(context.members), active_confirmed=bool(context.active),
        game_context=audio.game_context, candidates=correction.candidates, paired=correction.paired,
        ms=elapsed_ms,
        applied=len(correction.changes),
        rejected=len(correction.rejections),
        categories=sorted({change.category for change in correction.changes}),
        rules=dict(Counter(change.rule for change in correction.changes)),
        rejected_reasons=dict(Counter(rejection.reason for rejection in correction.rejections)),
    )
    await session.send("transcript_final", audio.id, text=run.transcript)


async def ask(session, run: TurnRun) -> None:
    """取截图，走流式或一次性问答。"""
    audio = run.audio
    run.image = (partial(session.wait_for_image, audio) if audio.world is not None
                 else await session.wait_for_image(audio))
    if audio.stream_reply:
        run.result, run.speech_warning = await session.stream_reply(audio, run.image, run.transcript)
        return
    run.result = await submit_turn(
        session.socket, run.image,
        session.conversation.id, audio.id, run.transcript, world=audio.world,
    )
    run.speech_warning = None


async def reply(session, run: TurnRun) -> None:
    """把结果发回客户端；迟到的结果只记一笔，不发。"""
    audio = run.audio
    if run.runtime.is_stale(audio.id):
        event(stage="runtime_stale_result", turn_id=str(audio.id))
    else:
        await session.send(
            "turn_result", audio.id, **run.result.model_dump(), metrics=run.trace.metrics,
            streamed_speech=audio.stream_reply, speech_warning=run.speech_warning,
        )
        if (run.result.answer and not run.runtime.cancelled(audio.id)
                and not session.conversation.closed.is_set()):
            session.speech_hints.commit(audio, run.speech_context)
        _record(session, run)
    run.runtime.finish(audio.id, TurnState.COMPLETED, answer=getattr(run.result, "answer", None))


def _record(session, run: "TurnRun") -> None:
    recorder = getattr(session.conversation, "recorder", None)
    if recorder is None:
        return
    transcript = run.result.transcript
    if transcript:
        recorder.record(session.conversation.id, "user", transcript)
    answer = run.result.answer
    if answer:
        recorder.record(session.conversation.id, "assistant", answer)
    recorder.flush()


async def answer(session, audio: AudioTurn):
    run = TurnRun(audio, audio.trace, session.conversation.runtime)
    try:
        with run.trace.activate(), measure("engine_turn"):
            await prepare(session, run)
            await ask(session, run)
            await reply(session, run)
    except HTTPException as error:
        run.runtime.finish(audio.id, TurnState.FAILED, warning=error.detail)
        await session.send("turn_result", audio.id, transcript=run.transcript or None, warning=error.detail, metrics=run.trace.metrics)
    except (OSError, RuntimeError):
        run.runtime.finish(audio.id, TurnState.FAILED, warning="本轮实时问答未能完成。")
        await session.send("turn_result", audio.id, warning="本轮实时问答未能完成。", metrics=run.trace.metrics)
    except asyncio.CancelledError:
        run.runtime.finish(audio.id, TurnState.INTERRUPTED)
        raise
    finally:
        if session.pending_image is audio:
            session.pending_image = None
        await session.stop_asr(audio.id)
        run.runtime.forget(audio.id)


async def stream_reply(session, audio: AudioTurn, image: ImageInput, transcript: str):
    sentences: asyncio.Queue[str | None] = asyncio.Queue(maxsize=MAX_SPEECH_SEGMENTS + 1)
    session.conversation.runtime.advance(audio.id, TurnState.RUNNING)
    speech = asyncio.create_task(session.stream_speech(audio.id, sentences, audio.trace))
    session.conversation.runtime.advance(audio.id, TurnState.GENERATING)
    pending = ""
    count = 0
    exceeded = False
    first_delta_at = None

    def enqueue(text: str):
        nonlocal count, exceeded
        text = text.strip()
        if not any(char.isalnum() for char in text):
            return
        if count == MAX_SPEECH_SEGMENTS:
            exceeded = True
        elif not speech.done():
            if count == 0 and first_delta_at is not None:
                audio.trace.record("tts_first_segment_ready", first_delta_at)
            count += 1
            sentences.put_nowait(text)

    async def on_reply(_question: str, delta: str):
        nonlocal pending, first_delta_at
        if first_delta_at is None and delta.strip():
            first_delta_at = perf_counter()
        await session.send("answer_delta", audio.id, text=delta)
        pending += delta
        while pending:
            boundary = SENTENCE_END.search(pending)
            if boundary and boundary.end() <= MAX_SENTENCE_LENGTH:
                end = boundary.end()
            elif len(pending) >= MAX_SENTENCE_LENGTH:
                end = MAX_SENTENCE_LENGTH
            else:
                break
            enqueue(pending[:end])
            pending = pending[end:]

    try:
        result = await submit_turn(
            session.socket, image,
            session.conversation.id, audio.id, transcript, on_reply, world=audio.world,
        )
        if not result.answer:
            return result, None
        await session.send("answer_final", audio.id)
        enqueue(pending)
        sentences.put_nowait(None)
        try:
            async with asyncio.timeout(15):
                await speech
        except (SpeechError, TimeoutError):
            return result, "本轮语音播报未完成，可继续查看文字回答。"
        return result, "回答较长，已播报前几句，可查看完整文字。" if exceeded else None
    finally:
        if not speech.done():
            speech.cancel()
        await asyncio.gather(speech, return_exceptions=True)

async def stream_speech(session, turn_id: UUID, sentences: asyncio.Queue[str | None], trace: TurnTrace):
    async def announce(sequence: int, text: str):
        from ..providers.chat import checked_text
        await session.send("speech_caption", turn_id, sequence=sequence, text=checked_text(text))

    await send_pcm_reply(session.socket.send_bytes,
                         getattr(session.socket.app.state, "http_client", None),
                         turn_id, sentences, trace, chunks_for=pcm_chunks, on_segment=announce)

async def send_speech_frames(session, turn_id: UUID, audio: bytes):
    await emit_frames(session.socket.send_bytes, turn_id, audio)

async def speech(session, turn_id: UUID, fault: str | None):
    runtime = session.conversation.runtime
    trace = TurnTrace(turn_id, fault)
    try:
        with trace.activate(), measure("engine_speech"):
            if not session.conversation.history:
                raise HTTPException(409, "没有可播报的本轮回答。")
            _, answer = session.conversation.history[-1]
            async with asyncio.timeout(27):
                audio = await request_speech(answer, client=session.socket.app.state.http_client)
        await session.send_speech_frames(turn_id, audio)
        await session.send("speech_end", turn_id, metrics=trace.metrics, ok=True)
        runtime.finish(turn_id, TurnState.COMPLETED)
    except HTTPException as error:
        await session.send("speech_end", turn_id, metrics=trace.metrics, ok=False, warning=error.detail)
        runtime.finish(turn_id, TurnState.FAILED, warning=error.detail)
    except (OSError, RuntimeError):
        await session.send("speech_end", turn_id, metrics=trace.metrics, ok=False)
        runtime.finish(turn_id, TurnState.FAILED, warning="语音合成失败。")

async def recall(session, turn_id: UUID):
    """主动回顾：挑一条到期记忆说出来；说出来就标记「已提过」。"""
    from ..rag.recall import due_events, due_memories, format_recall, mark_recalled, pick

    runtime = session.conversation.runtime
    trace = TurnTrace(turn_id, None)
    store = getattr(session.conversation, "rag_store", None)
    if store is None:
        await session.send("speech_end", turn_id, metrics=trace.metrics, ok=False)
        runtime.finish(turn_id, TurnState.COMPLETED)
        return

    def choose() -> tuple[dict | None, str]:
        return pick(store)

    try:
        with trace.activate(), measure("engine_speech"):
            item, kind = await asyncio.to_thread(choose)
            if item is None:
                await session.send("speech_end", turn_id, metrics=trace.metrics, ok=False)
                runtime.finish(turn_id, TurnState.COMPLETED)
                return
            text = format_recall(store, item, kind)
            async with asyncio.timeout(27):
                audio = await request_speech(text, client=session.socket.app.state.http_client)
            still_due = await asyncio.to_thread(
                lambda: due_events(store) if kind == "event" else due_memories(store)
            )
            key = "event_id" if kind == "event" else "memory_id"
            if not any(row[key] == item[key] for row in still_due):
                await session.send("speech_end", turn_id, metrics=trace.metrics, ok=False)
                runtime.finish(turn_id, TurnState.FAILED, warning="记忆已失效。")
                return
        await session.send_speech_frames(turn_id, audio)
        if kind == "event":
            linked = [row["memory_id"] for row in store.memories_for_event(item["event_id"], limit=2)]
            await asyncio.to_thread(mark_recalled, store, linked, [item["event_id"]])
        else:
            await asyncio.to_thread(mark_recalled, store, [item["memory_id"]], [])
        await session.send("speech_end", turn_id, metrics=trace.metrics, ok=True, text=text)
        runtime.finish(turn_id, TurnState.COMPLETED)
    except (HTTPException, TimeoutError, OSError, RuntimeError, sqlite3.Error):
        await session.send("speech_end", turn_id, metrics=trace.metrics, ok=False)
        runtime.finish(turn_id, TurnState.FAILED, warning="主动回顾失败。")

async def proactive(session, turn_id: UUID, text: str | None, topic_id: UUID | None):
    runtime = session.conversation.runtime
    trace = TurnTrace(turn_id, None)
    try:
        with trace.activate(), measure("engine_speech"):
            if topic_id is not None:
                rag = getattr(session.socket.app.state, "rag", None)
                summary = await asyncio.to_thread(rag.reminder, str(topic_id)) if rag else None
                if not summary:
                    await session.send("speech_end", turn_id, metrics=trace.metrics, ok=False)
                    runtime.finish(turn_id, TurnState.FAILED, warning="没有可播报的话题。")
                    return
                text = f"你上次想聊这个：{summary[:100].rstrip('。！？…')}。现在想接着聊吗？"
            async with asyncio.timeout(27):
                audio = await request_speech(text, client=session.socket.app.state.http_client)
            if topic_id is not None and await asyncio.to_thread(rag.reminder, str(topic_id)) != summary:
                await session.send("speech_end", turn_id, metrics=trace.metrics, ok=False)
                runtime.finish(turn_id, TurnState.FAILED, warning="话题已失效。")
                return
        session.latest_proactive = (turn_id, text if topic_id is None else None, topic_id)
        await session.send_speech_frames(turn_id, audio)
        await session.send("speech_end", turn_id, metrics=trace.metrics, ok=True, text=text)
        runtime.finish(turn_id, TurnState.COMPLETED)
    except (HTTPException, TimeoutError, OSError, RuntimeError, sqlite3.Error):
        await session.send("speech_end", turn_id, metrics=trace.metrics, ok=False)
        runtime.finish(turn_id, TurnState.FAILED, warning="主动播报失败。")


def upload(data: bytes, content_type: str) -> UploadFile:
    return UploadFile(io.BytesIO(data), headers=Headers({"content-type": content_type}))
