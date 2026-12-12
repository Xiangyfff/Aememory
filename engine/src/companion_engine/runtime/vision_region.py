"""Resolve explicit screen-detail questions to a region of the current frame."""
import re
from io import BytesIO

from PIL import Image

_POSITION = re.compile(
    r"[左右][上下](?:角|方|侧|边)?|[左右上下](?:边|侧|面|方|半部|部)|顶部|底部|中央|中间|正中(?:间|央)?|中心"
)
_DETAIL = re.compile(r"什么|哪些|哪几个|多少|几个|图标|按钮|写的|显示|看一下|看看|读一下|是啥|是谁|是哪个|看清|有没有")
_ACTION = re.compile(r"怎么|如何|往哪|路线|导航|传送|点击|打开|操作|刚才|之前|上一张")


def requested_region(text: str) -> str | None:
    text = re.sub(r"\s+", "", text)
    if _ACTION.search(text) or not (_DETAIL.search(text) or re.search(r"呢[？?。]?$", text)):
        return None
    regions = set()
    for match in _POSITION.finditer(text):
        word = match.group()
        if word[:2] in ("左上", "左下", "右上", "右下"):
            regions.add(word[:2] + "角")
        else:
            direction = {"顶": "上", "底": "下"}.get(word[0], word[0])
            regions.add(direction + "侧" if direction in "左右上下" else "中央")
    if len(regions) > 1:
        return "全图"
    return next(iter(regions), None)


def _span(length: int, start: bool, end: bool, center: bool) -> tuple[int, int]:
    if center:
        return length // 4, length - length // 4
    return (length // 2 if end else 0, (length + 1) // 2 if start else length)


def crop_region(jpeg: bytes, region: str) -> bytes:
    if region == "全图":
        return jpeg
    with Image.open(BytesIO(jpeg)) as source:
        width, height = source.size
        if width * height > 16_000_000:
            raise ValueError("Oversized frame")
        x0, x1 = _span(width, "左" in region, "右" in region, region == "中央")
        y0, y1 = _span(height, "上" in region, "下" in region, region == "中央")
        crop = source.crop((x0, y0, x1, y1))
        output = BytesIO()
        crop.convert("RGB").save(output, "JPEG", quality=95, subsampling=0)
        return output.getvalue()
