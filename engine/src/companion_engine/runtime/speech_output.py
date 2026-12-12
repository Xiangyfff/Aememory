import asyncio
from time import perf_counter
from contextlib import aclosing
from uuid import UUID

import httpx
from fastapi import HTTPException

from .realtime_protocol import HEADER, SPEECH, SPEECH_CHUNK_BYTES, SPEECH_PCM
from ..diagnostics import TurnTrace, measure
from ..providers.doubao_tts import wav_from_pcm
from ..providers.tts import pcm_chunks

MAX_SPEECH_BYTES = 8 * 1024 * 1024
SPEECH_TIMEOUT_SECONDS = 27


async def request_speech(answer: str, *, client: httpx.AsyncClient | None = None) -> bytes:
    try:
        with measure("tts"), measure("tts_cloud"):
            return await fetch_speech(answer, client=client)
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, "语音合成失败。") from exc


async def fetch_speech(answer: str, *, client: httpx.AsyncClient | None = None) -> bytes:
    audio = bytearray()
    async with aclosing(pcm_chunks(answer, client=client)) as chunks:
        async for chunk in chunks:
            audio.extend(chunk)
            if len(audio) > MAX_SPEECH_BYTES - 44:
                raise ValueError("Speech exceeds size limit")
    if not audio or len(audio) % 2:
        raise ValueError("Invalid PCM audio")
    return wav_from_pcm(audio)


class SpeechError(Exception):
    pass


async def stream_speech(send_bytes, client, turn_id: UUID, sentences: asyncio.Queue[str | None], trace: TurnTrace,
                        *, chunks_for=pcm_chunks, on_segment=None):
    """逐句合成并发送 PCM 帧；句与句之间串行，保证序号连续。"""
    sequence = 0
    total_bytes = 0
    while (text := await sentences.get()) is not None:
        try:
            tail = b""
            announced = False
            started = perf_counter()
            with measure("tts"), measure("tts_cloud"):
                async with asyncio.timeout(SPEECH_TIMEOUT_SECONDS):
                    async with aclosing(chunks_for(text, client=client)) as chunks:
                        async for chunk in chunks:
                            pcm = tail + chunk
                            end = len(pcm) & ~1
                            tail = pcm[end:]
                            total_bytes += end
                            if total_bytes > MAX_SPEECH_BYTES:
                                raise SpeechError
                            if sequence == 0 and end:
                                trace.record("tts_first_pcm", started)
                            if end and not announced:
                                if on_segment is not None:
                                    await on_segment(sequence, text)
                                announced = True
                            for offset in range(0, end, SPEECH_CHUNK_BYTES):
                                await send_bytes(HEADER.pack(SPEECH_PCM, turn_id.bytes, sequence)
                                    + pcm[offset:min(offset + SPEECH_CHUNK_BYTES, end)])
                                sequence += 1
                    if tail:
                        raise SpeechError
        except (HTTPException, TimeoutError) as exc:
            raise SpeechError from exc


async def send_speech_frames(send_bytes, turn_id: UUID, audio: bytes):
    for sequence, offset in enumerate(range(0, len(audio), SPEECH_CHUNK_BYTES)):
        await send_bytes(
            HEADER.pack(SPEECH, turn_id.bytes, sequence) + audio[offset:offset + SPEECH_CHUNK_BYTES]
        )
