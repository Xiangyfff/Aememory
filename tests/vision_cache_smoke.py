"""Frame fingerprints, cache lifetime and scene invalidation."""

import io
import sys

from PIL import Image, ImageDraw

from companion_engine.runtime.vision_cache import (
    CELLS, Frame, VisionCache, changed_fraction, fingerprint, similar,
)


def jpeg(colour, patch=None) -> bytes:
    image = Image.new("RGB", (320, 180), colour)
    if patch is not None:
        ImageDraw.Draw(image).rectangle(patch[0], fill=patch[1])
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=80)
    return buffer.getvalue()


def check_fingerprint() -> None:
    size = len(fingerprint(jpeg((10, 10, 10))))
    assert size == CELLS * 3, size
    red = fingerprint(jpeg((200, 20, 20)))
    assert len(red) == size
    assert similar(fingerprint(jpeg((200, 20, 20))), red)
    far = fingerprint(jpeg((20, 20, 200)))
    assert changed_fraction(red, far) > 0.5
    assert not similar(red, far)
    assert changed_fraction(red, red[:10]) == 1.0
    print("fingerprint ok")


def check_lifetime() -> None:
    cache = VisionCache()
    frame = Frame.of(jpeg((30, 30, 30)), "explore")
    assert cache.lookup(frame, now=1.0).reason == "empty"
    cache.remember(frame, "an empty clearing", now=1.0)

    same = cache.lookup(Frame.of(jpeg((30, 30, 30)), "explore"), now=2.0)
    assert same.hit and same.reason == "stable", same

    moved = Frame.of(jpeg((30, 30, 30), ((0, 0, 160, 90), (240, 240, 0))), "explore")
    changed = cache.lookup(moved, now=3.0)
    assert not changed.hit and changed.reason == "changed", changed

    stable = Frame.of(jpeg((30, 30, 30)), "explore")
    third = cache.lookup(stable, now=6.0)
    assert third.hit and third.reason == "stable", third

    changed = cache.lookup(moved, now=20.0)
    assert not changed.hit and changed.reason == "changed", changed

    assert cache.lookup(stable, now=90.0).hit
    aged = cache.lookup(stable, now=122.0)
    assert not aged.hit and aged.reason == "aged", aged
    print("lifetime ok")


def check_scene() -> None:
    cache = VisionCache()
    frame = Frame.of(jpeg((60, 60, 60)), "map")
    cache.remember(frame, "map screen", now=5.0)
    assert len(cache) == 1
    other = Frame.of(jpeg((60, 60, 60)), "inventory")
    result = cache.lookup(other, now=5.5)
    assert not result.hit and result.reason == "scene"
    assert len(cache) == 0
    print("scene ok")


def check_capacity() -> None:
    cache = VisionCache(capacity=2)
    frame = Frame.of(jpeg((120, 0, 0)), "explore")
    cache.remember(frame, "overview")
    assert not cache.lookup(frame, detail="detail").hit
    cache.remember(frame, "detail", detail="detail")
    cache.remember(frame, "updated overview")
    assert len(cache) == 2
    assert cache.lookup(frame).description == "updated overview"
    assert cache.lookup(frame, detail="detail").description == "detail"
    cache.clear()
    assert len(cache) == 0
    print("capacity ok")


def main() -> int:
    check_fingerprint()
    check_lifetime()
    check_scene()
    check_capacity()
    print("Vision cache fingerprint, lifetime, scene and capacity passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
