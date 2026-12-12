import base64
import io
import json
import os
import wave
from urllib.parse import quote

from fastapi import HTTPException
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

SAMPLE_RATE = 24_000


async def pcm_chunks(text: str):
    key = os.getenv("COMPANION_TTS_API_KEY", "").strip()
    voice = os.getenv("COMPANION_TTS_VOICE_ID", "").strip()
    if not key or not voice:
        raise HTTPException(503, "请在 .env 配置豆包 3.0 的 API Key 和音色 ID。")
    url = f"wss://voice.cn-beijing.volces.com/api/v3/text-to-speech/{quote(voice, safe='')}/streaming-input"
    try:
        async with connect(url, additional_headers={"X-Api-Key": key}, open_timeout=8, close_timeout=1) as socket:
            await socket.send(json.dumps({
                "event": "init", "model_id": "doubao-seed-tts-3.0", "language_code": "zh",
                "output_format": {"format": "pcm", "sample_rate": SAMPLE_RATE},
            }))
            if json.loads(await socket.recv()).get("event") != "ready":
                raise ValueError("TTS not ready")
            await socket.send(json.dumps({"event": "text", "content": text}))
            await socket.send('{"event":"close"}')
            async for packet in socket:
                event = json.loads(packet)
                if event.get("event") == "audio":
                    yield base64.b64decode(event["audio"], validate=True)
                elif event.get("event") == "error":
                    raise ValueError("TTS provider failed")
                elif event.get("reason") == "TTS_STREAM_FINAL_REASON_CLOSED":
                    return
            raise ValueError("TTS ended without final")
    except (WebSocketException, OSError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(502, "豆包语音合成失败，请检查网络、音色权限和额度。") from exc


def wav_from_pcm(pcm: bytes) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm)
    return output.getvalue()
