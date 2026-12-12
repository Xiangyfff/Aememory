"""兼容旧导入路径；常量与鉴权判定已搬到 ``companion_engine.protocol``。"""

from ..protocol import (  # noqa: F401
    ASR_QUEUE_FRAMES,
    HEADER,
    IMAGE,
    IMAGE_WAIT_SECONDS,
    MAX_PCM_FRAMES,
    MAX_SENTENCE_LENGTH,
    MAX_SPEECH_BYTES,
    MAX_SPEECH_SEGMENTS,
    MAX_TEXT_LENGTH,
    PCM,
    PCM_FRAME_BYTES,
    PROTOCOL,
    SENTENCE_END,
    SPEECH,
    SPEECH_CHUNK_BYTES,
    SPEECH_PCM,
    authorized,
)
