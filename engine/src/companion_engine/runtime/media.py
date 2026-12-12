from collections.abc import Awaitable, Callable

from fastapi import HTTPException, UploadFile

MAX_MEDIA_BYTES = 1_000_000
ImageInput = UploadFile | Callable[[], Awaitable[UploadFile | None]] | None

async def read_media(upload: UploadFile, content_type: str, signature: bytes) -> bytes:
    if upload.content_type != content_type:
        raise HTTPException(415, "音频或截图格式不受支持。")
    data = await upload.read(MAX_MEDIA_BYTES + 1)
    if len(data) > MAX_MEDIA_BYTES:
        raise HTTPException(413, "录音或截图超过本轮大小限制。")
    if not data.startswith(signature):
        raise HTTPException(422, "录音或截图无效，请重新录制。")
    return data
