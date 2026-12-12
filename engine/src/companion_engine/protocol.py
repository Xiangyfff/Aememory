"""线路协议：WebSocket 子协议名、二进制头与各类帧的上限。

客户端 apps/desktop/src/transport/wire.ts 有同名同值的一份，改这里必须同步。
"""

import re
import secrets
import struct

PROTOCOL = "companion.v1"
HEADER = struct.Struct("!B16sI")
PCM, IMAGE, SPEECH = 1, 2, 3
SPEECH_PCM = 4
PCM_FRAME_BYTES = 640
MAX_PCM_FRAMES = 1500
SPEECH_CHUNK_BYTES = 32 * 1024
MAX_SPEECH_BYTES = 8 * 1024 * 1024
# Manual recordings can submit a complete turn before the provider connects.
ASR_QUEUE_FRAMES = MAX_PCM_FRAMES + 1
IMAGE_WAIT_SECONDS = 4
MAX_SPEECH_SEGMENTS = 12
MAX_SENTENCE_LENGTH = 100
MAX_TEXT_LENGTH = 1_000
SENTENCE_END = re.compile(r"[。！？!?；;\n]+|\.(?=\s)")


def authorized(protocols: list[str], token: str) -> bool:
    """子协议既报协议名，也报 ``bearer.<token>``。"""
    return PROTOCOL in protocols and any(
        secrets.compare_digest(candidate.encode(), f"bearer.{token}".encode())
        for candidate in protocols
    )
