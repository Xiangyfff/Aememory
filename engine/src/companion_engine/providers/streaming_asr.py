import asyncio
import gzip
import io
import json
import os
import struct
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from uuid import uuid4

from fastapi import HTTPException
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus, WebSocketException

PACKET_FRAMES = 5
MAX_RESPONSE_BYTES = 256 * 1024
ENDPOINTS = {
    "doubao-voice": "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async",
    "ark-plan": "wss://openspeech.bytedance.com/api/v3/plan/sauc/bigmodel_async",
}


@dataclass(frozen=True)
class StreamingAsrConfig:
    key: str = field(repr=False)
    mode: str = "doubao-voice"
    resource_id: str = "volc.seedasr.sauc.duration"
    hotwords_enabled: bool = True

    @classmethod
    def from_environment(cls):
        key = os.getenv("VOLCENGINE_STREAMING_ASR_API_KEY", "").strip()
        return cls(
            key,
            os.getenv("VOLCENGINE_STREAMING_ASR_MODE", "doubao-voice").strip(),
            os.getenv("VOLCENGINE_STREAMING_ASR_RESOURCE_ID", "volc.seedasr.sauc.duration").strip(),
            os.getenv("VOLCENGINE_STREAMING_ASR_HOTWORDS", "1").strip() != "0",
        ) if key else None


def packet(kind: int, sequence: int, payload: bytes) -> bytes:
    compressed = gzip.compress(payload, mtime=0)
    flags = 3 if sequence < 0 else 1
    serialization = 1 if kind == 1 else 0
    return (
        bytes((0x11, kind << 4 | flags, serialization << 4 | 1, 0))
        + struct.pack(">iI", sequence, len(compressed)) + compressed
    )


def parse_response(message: bytes | str) -> tuple[str, bool]:
    if not isinstance(message, bytes) or len(message) < 8 or message[0] >> 4 != 1:
        raise ValueError("Invalid ASR packet")
    header_size = (message[0] & 15) * 4
    if not 4 <= header_size <= len(message):
        raise ValueError("Invalid ASR header size")
    kind, flags = message[1] >> 4, message[1] & 15
    serialization, compression = message[2] >> 4, message[2] & 15
    offset = header_size + 4 * (bool(flags & 1) + bool(flags & 4))
    if kind == 15:
        if offset + 8 > len(message):
            raise ValueError("Invalid ASR error packet")
        code = struct.unpack_from(">I", message, offset)[0]
        if code == 45000010:
            raise HTTPException(401, "火山语音鉴权失败（45000010）。请确认语音专用密钥和开通渠道。")
        raise HTTPException(502, f"火山语音拒绝了本轮请求（{code}），请检查渠道和资源配置。")
    if kind != 9 or offset + 4 > len(message) or compression not in (0, 1):
        raise ValueError("Invalid ASR response")
    size = struct.unpack_from(">I", message, offset)[0]
    data = message[offset + 4:]
    if len(data) != size:
        raise ValueError("Invalid ASR response size")
    if compression and data:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as compressed:
            data = compressed.read(MAX_RESPONSE_BYTES + 1)
    if len(data) > MAX_RESPONSE_BYTES or (data and serialization != 1):
        raise ValueError("Unsupported ASR response payload")
    payload = json.loads(data) if data else {}
    result = payload.get("result", {})
    text = result.get("text", "") if isinstance(result, dict) else ""
    if not isinstance(text, str):
        raise ValueError("Invalid ASR result text")
    return text.strip(), bool(flags & 2)


async def send_audio(socket, frames: asyncio.Queue[bytes | None], sealed: asyncio.Event):
    sequence = 2
    batch = []
    while True:
        frame = await frames.get()
        if frame is None:
            sealed.set()
            await socket.send(packet(2, -sequence, b"".join(batch)))
            return
        batch.append(frame)
        # Keep one full batch until the next frame, so the last packet carries audio.
        if len(batch) > PACKET_FRAMES:
            await socket.send(packet(2, sequence, b"".join(batch[:PACKET_FRAMES])))
            sequence += 1
            batch = batch[PACKET_FRAMES:]


async def receive_text(socket, on_partial: Callable[[str], Awaitable[None]], sealed: asyncio.Event) -> str:
    latest = ""
    async for message in socket:
        text, final = parse_response(message)
        if text and text != latest:
            latest = text
            if not final:
                await on_partial(latest)
        if final:
            if not sealed.is_set():
                raise ValueError("Premature final ASR response")
            return latest
    raise ValueError("ASR stream ended without final result")


async def transcribe_stream(
    config: StreamingAsrConfig,
    frames: asyncio.Queue[bytes | None],
    on_partial: Callable[[str], Awaitable[None]],
    *, hotwords: tuple[str, ...] = (),
) -> str:
    endpoint = ENDPOINTS.get(config.mode)
    if not endpoint or not config.resource_id:
        raise HTTPException(503, "火山语音渠道或资源 ID 配置无效。")
    connection_id = str(uuid4())
    headers = {
        "X-Api-Key": config.key,
        "X-Api-Resource-Id": config.resource_id,
        "X-Api-Connect-Id": connection_id,
        "X-Api-Request-Id": connection_id,
        "X-Api-Sequence": "-1",
    }
    request = {"model_name": "bigmodel", "enable_itn": True, "enable_punc": True,
               "enable_nonstream": False, "result_type": "full"}
    if config.hotwords_enabled and hotwords:
        request["corpus"] = {"context": json.dumps({"hotwords": [{"word": word} for word in hotwords]}, ensure_ascii=False)}
    initial = json.dumps({
        "user": {"uid": "ai-game-companion"},
        "audio": {"format": "pcm", "codec": "raw", "rate": 16000, "bits": 16, "channel": 1},
        "request": request,
    }).encode()
    try:
        async with connect(endpoint, additional_headers=headers, open_timeout=5, close_timeout=1,
                           max_size=MAX_RESPONSE_BYTES, max_queue=16, compression=None) as socket:
            await socket.send(packet(1, 1, initial))
            sealed = asyncio.Event()
            sender = asyncio.create_task(send_audio(socket, frames, sealed))
            receiver = asyncio.create_task(receive_text(socket, on_partial, sealed))
            try:
                done, _ = await asyncio.wait((sender, receiver), return_when=asyncio.FIRST_COMPLETED)
                if sender in done:
                    await sender
                result = await receiver
                await sender
                return result
            finally:
                for task in (sender, receiver):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(sender, receiver, return_exceptions=True)
    except InvalidStatus as exc:
        code = exc.response.status_code
        if code in (401, 403):
            raise HTTPException(code, "火山语音鉴权失败，请检查语音专用密钥、开通渠道和资源 ID。") from None
        if code == 429:
            raise HTTPException(429, "火山语音请求受限，请稍后再试。") from None
        raise HTTPException(502, "无法连接火山语音识别服务。") from None
    except TimeoutError:
        raise HTTPException(504, "连接火山语音超时，请重新提问。") from None
    except (WebSocketException, OSError, ValueError, AttributeError, TypeError):
        raise HTTPException(502, "火山语音流式识别中断，请重新提问。") from None
