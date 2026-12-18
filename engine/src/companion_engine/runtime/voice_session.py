import asyncio
import io
import json
import sqlite3
from functools import partial
from time import monotonic, perf_counter, time_ns
from uuid import UUID

import httpx
from fastapi import HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from starlette.datastructures import Headers

from .conversation import Conversation
from .core.cancel import CancelReason
from .core.turns import InvalidTransition, TurnState
from ..diagnostics import TurnTrace, error_code, event, measure, report
from . import turn_execution
from ..providers.tts import pcm_chunks
from ..providers.streaming_asr import StreamingAsrConfig, transcribe_stream
from .audio_turn import AudioTurn
from .media import ImageInput, MAX_MEDIA_BYTES
from .speech_output import (SpeechError, request_speech, send_speech_frames,
                            stream_speech as send_pcm_reply)
from .speech_context import SpeechHints, recent
from ..perception.world_state import WorldSnapshot, parse_world_snapshot

from .realtime_protocol import (
    ASR_QUEUE_FRAMES, HEADER, IMAGE, IMAGE_WAIT_SECONDS, MAX_PCM_FRAMES,
    MAX_SENTENCE_LENGTH, MAX_SPEECH_SEGMENTS, PCM, PCM_FRAME_BYTES,
    PROTOCOL, SENTENCE_END, SPEECH, SPEECH_CHUNK_BYTES, SPEECH_PCM,
)

SCENE_OPENERS = {
    "map": "你打开地图了。要不要一起看看接下来往哪走？",
    "terminal": "到终端了。你是想整理一下队伍，还是看看有什么活动？",
    "character-event-convene": "你打开了角色活动招募。想聊聊页面上这个角色吗？",
}


class VoiceSession:
    """一个 WebSocket 语音连接的协议层与回合调度器。"""

    def __init__(self, socket: WebSocket, conversation: Conversation, asr_config: StreamingAsrConfig | None):
        self.socket = socket
        self.conversation = conversation
        self.audio: AudioTurn | None = None
        self.worker: asyncio.Task | None = None
        self.work_id: UUID | None = None
        self.asr_config = asr_config
        self.speech_hints = SpeechHints()
        self.streaming_audio: AudioTurn | None = None
        self.pending_image: AudioTurn | None = None
        self.latest_proactive: tuple[UUID, str | None, UUID | None] | None = None

    async def send(self, kind: str, turn_id: UUID, **fields):
        await self.socket.send_json({"type": kind, "turn_id": str(turn_id), **fields})

    async def reject(self, turn_id: UUID, message: str):
        if self.audio and self.audio.id == turn_id:
            self.audio = None
            self.conversation.runtime.cancel(turn_id, CancelReason.REJECTED)
            await self.stop_asr(turn_id)
        await self.send("error", turn_id, warning=message)

    async def cancel(self, turn_id: UUID):
        self.conversation.runtime.cancel(turn_id, CancelReason.USER)
        if self.audio and self.audio.id == turn_id:
            self.audio = None
        if self.pending_image and self.pending_image.id == turn_id:
            self.pending_image = None
        await self.stop_asr(turn_id)
        if self.work_id == turn_id and self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
            self.worker = None
            self.work_id = None

    async def stop_asr(self, turn_id: UUID):
        audio = self.streaming_audio
        if audio is None or audio.id != turn_id:
            return
        self.streaming_audio = None
        if audio.asr_task:
            audio.asr_task.cancel()
            await asyncio.gather(audio.asr_task, return_exceptions=True)

    async def streaming_transcript(self, audio: AudioTurn, config: StreamingAsrConfig, hotwords: tuple[str, ...]) -> str:
        assert audio.asr_queue is not None
        started = perf_counter()
        first = True

        async def partial(text: str):
            nonlocal first
            if first:
                audio.trace.record("asr_first_partial", started)
                first = False
            await self.send("transcript_partial", audio.id, text=text)

        error = None
        try:
            with audio.trace.activate(), measure("asr_stream"):
                report(stage="asr_hotwords", enabled=config.hotwords_enabled, count=len(hotwords),
                       **self.conversation.speech_adapter.diagnostics(hotwords))
                text = await transcribe_stream(config, audio.asr_queue, partial, hotwords=hotwords)
                if not text:
                    raise HTTPException(422, "这次没有识别出语音，请重试。")
                return text
        except httpx.TimeoutException as exc:
            error = error_code(exc)
            raise HTTPException(504, "普通话转写超时，请重新提问。") from exc
        except BaseException as exc:
            error = error_code(exc)
            raise
        finally:
            if audio.asr_sealed_at is not None:
                audio.trace.record("asr_finalize", audio.asr_sealed_at, error)

    async def queue_audio(self, audio: AudioTurn, frame: bytes | None) -> bool:
        if audio.asr_queue is not None and audio.asr_task and not audio.asr_task.done():
            try:
                audio.asr_queue.put_nowait(frame)
            except asyncio.QueueFull:
                await self.reject(audio.id, "流式语音发送积压，请重新提问。")
                return False
        return True

    async def run(self):
        try:
            while True:
                deadline = self.audio.deadline - monotonic() if self.audio else None
                try:
                    async with asyncio.timeout(deadline):
                        message = await self.socket.receive()
                except TimeoutError:
                    if self.audio:
                        await self.reject(self.audio.id, "收音超时，请重新提问。")
                    continue
                if message["type"] == "websocket.disconnect":
                    return
                if message.get("bytes") is not None:
                    await self.binary(message["bytes"])
                else:
                    await self.control(message["text"])
        except WebSocketDisconnect:
            pass
        except (ValueError, TypeError, KeyError, AttributeError):
            await self.socket.close(code=1002)
        finally:
            if self.audio:
                await self.cancel(self.audio.id)
            if self.work_id and self.worker and not self.worker.done():
                await self.cancel(self.work_id)
            elif self.worker:
                await asyncio.gather(self.worker, return_exceptions=True)
            if self.streaming_audio:
                await self.stop_asr(self.streaming_audio.id)

    async def control(self, text: str):
        if len(text) > 8192:
            raise ValueError("Control frame too large")
        message = json.loads(text)
        turn_id = UUID(message["turn_id"])
        action = message["type"]
        if action != "text" and len(text) > 2048:
            raise ValueError("Control frame too large")
        fault = message.get("fault")
        if fault not in (None, "", "asr_timeout", "vision_error", "tts_error"):
            raise ValueError("Unknown test fault")
        if action == "cancel":
            await self.cancel(turn_id)
            return
        if action == "image_unavailable":
            self.receive_image(turn_id, None)
            return
        if action == "proactive_played":
            opener = self.latest_proactive
            if opener and opener[0] == turn_id and not self.conversation.runtime.cancelled(turn_id):
                self.conversation.proactive_context = (monotonic() + 60, opener[1], opener[2])
                self.latest_proactive = None
            return
        if self.conversation.runtime.cancelled(turn_id):
            await self.send("error", turn_id, warning="本轮已中断。")
            return

        busy = self.worker is not None and not self.worker.done()
        if action == "start":
            if self.audio and self.audio.id == turn_id:
                return
            if self.audio or busy or self.conversation.runtime.busy or self.conversation.runtime.submitted(turn_id):
                await self.reject(turn_id, "本轮重复或上一轮尚未结束。")
                return
            if self.asr_config is None:
                await self.reject(turn_id, "火山流式识别未配置。请配置语音密钥后重启伴侣。")
                return
            self.conversation.runtime.ensure(turn_id)
            audio = self.audio = AudioTurn(turn_id, fault)
            audio.game_context = message.get("game_context") is True
            audio.stream_reply = message.get("reply_stream") is True
            audio.asr_queue = asyncio.Queue(maxsize=ASR_QUEUE_FRAMES)
            self.streaming_audio = audio
            hotwords = ()
            if self.asr_config.hotwords_enabled:
                # Only allowlisted terms reach the provider, even in voice-only sessions.
                context = self.speech_hints.for_start(audio.game_context, recent(self.conversation))
                hotwords = self.conversation.speech_adapter.hotwords(context)
            audio.asr_task = asyncio.create_task(self.streaming_transcript(audio, self.asr_config, hotwords))
        elif action == "finish":
            audio = self.audio
            if not audio or audio.id != turn_id:
                await self.reject(turn_id, "这一轮尚未开始。")
                return
            count = message.get("frames")
            keep = message.get("keep_frames")
            has_image = message.get("has_image", True)
            if type(has_image) is not bool:
                raise ValueError("Invalid image flag")
            if type(count) is not int or type(keep) is not int or not 0 < keep <= count == audio.frame_count:
                await self.reject(turn_id, "音频块不完整，请重新提问。")
                return
            if has_image:
                audio.world = parse_world_snapshot(message.get("world"), time_ns() // 1_000_000)
            if audio.asr_task and not audio.asr_task.done():
                audio.asr_sealed_at = perf_counter()
            if await self.queue_audio(audio, None):
                self.start_answer(audio, has_image)
        elif action == "speak":
            if busy or self.audio:
                await self.reject(turn_id, "上一阶段尚未结束。")
                return
            self.conversation.runtime.ensure(turn_id)
            self.work_id = turn_id
            self.worker = asyncio.create_task(self.speech(turn_id, fault))
        elif action == "proactive":
            if busy or self.audio or self.conversation.runtime.busy or self.conversation.runtime.submitted(turn_id):
                await self.send("speech_end", turn_id, ok=False)
                return
            trigger = message["trigger"]
            if trigger["kind"] == "scene":
                text, topic_id = SCENE_OPENERS[trigger["scene"]], None
            elif trigger["kind"] == "recall":
                text, topic_id = None, None
                self.conversation.runtime.ensure(turn_id)
                self.work_id = turn_id
                self.worker = asyncio.create_task(self.recall(turn_id))
                return
            elif trigger["kind"] == "topic":
                text, topic_id = None, UUID(trigger["id"])
                if topic_id in self.conversation.mentioned_topics:
                    await self.send("speech_end", turn_id, ok=False)
                    return
                self.conversation.mentioned_topics.add(topic_id)
            else:
                raise ValueError("Unknown proactive trigger")
            self.conversation.runtime.ensure(turn_id)
            self.work_id = turn_id
            self.worker = asyncio.create_task(self.proactive(turn_id, text, topic_id))
        else:
            raise ValueError("Unknown command")

    async def binary(self, message: bytes):
        kind, raw_id, sequence = HEADER.unpack_from(message) if len(message) >= HEADER.size else (0, bytes(16), 0)
        if kind not in (PCM, IMAGE):
            raise ValueError("Unknown media frame")
        turn_id = UUID(bytes=raw_id)
        if self.conversation.runtime.cancelled(turn_id):
            return
        data = message[HEADER.size:]
        if kind == IMAGE:
            self.receive_image(turn_id, data if sequence == 0 and 0 < len(data) <= MAX_MEDIA_BYTES else None)
            return
        audio = self.audio
        if not audio or audio.id != turn_id:
            # Late media belongs to its original turn and cannot enter a new one.
            return
        if sequence != audio.frame_count or len(data) != PCM_FRAME_BYTES or sequence >= MAX_PCM_FRAMES:
            await self.reject(turn_id, "音频块顺序或大小不正确，请重新提问。")
            return
        audio.frame_count += 1
        await self.queue_audio(audio, data)

    def receive_image(self, turn_id: UUID, image: bytes | None):
        audio = self.pending_image
        if (audio and audio.id == turn_id and audio.image is not None and not audio.image.done()
                and monotonic() < audio.image_deadline):
            audio.image.set_result(image)

    def start_answer(self, audio: AudioTurn, has_image: bool):
        return turn_execution.start_answer(self, audio, has_image)


    async def wait_for_image(self, audio: AudioTurn) -> UploadFile | None:
        return await turn_execution.wait_for_image(self, audio)


    async def answer(self, audio: AudioTurn):
        return await turn_execution.answer(self, audio)


    async def stream_reply(self, audio: AudioTurn, image: ImageInput, transcript: str):
        return await turn_execution.stream_reply(self, audio, image, transcript)


    async def stream_speech(self, turn_id: UUID, sentences: asyncio.Queue[str | None], trace: TurnTrace):
        return await turn_execution.stream_speech(self, turn_id, sentences, trace)


    async def send_speech_frames(self, turn_id: UUID, audio: bytes):
        return await turn_execution.send_speech_frames(self, turn_id, audio)


    async def speech(self, turn_id: UUID, fault: str | None):
        return await turn_execution.speech(self, turn_id, fault)


    async def proactive(self, turn_id: UUID, text: str | None, topic_id: UUID | None):
        return await turn_execution.proactive(self, turn_id, text, topic_id)

    async def recall(self, turn_id: UUID):
        return await turn_execution.recall(self, turn_id)
