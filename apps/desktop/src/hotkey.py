"""Find game windows and monitor foreground changes. No keyboard hooks."""
import ctypes as c
from ctypes import wintypes as w
import re
import sys
import time
import unicodedata


def game_title(title: str, window_class: str) -> bool:
    title = unicodedata.normalize("NFKC", title).strip()
    import os
    target = os.environ.get("COMPANION_WINDOW_TITLE", "").strip()
    return bool(target and title == unicodedata.normalize("NFKC", target))


def main():
    user = c.WinDLL("user32")
    user.GetForegroundWindow.restype = w.HWND
    user.IsWindow.argtypes = user.IsWindowVisible.argtypes = [w.HWND]
    user.GetWindowTextW.argtypes = user.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
    if sys.argv[1] == "find":
        @c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        def visit(hwnd, _):
            if user.IsWindowVisible(hwnd):
                title, kind = c.create_unicode_buffer(512), c.create_unicode_buffer(128)
                user.GetWindowTextW(hwnd, title, len(title))
                user.GetClassNameW(hwnd, kind, len(kind))
                if game_title(title.value, kind.value):
                    print(hwnd)
            return True

        if not user.EnumWindows(visit, 0):
            raise OSError("Window enumeration failed")
        return

    hwnd = int(sys.argv[1])
    previous = None
    while user.IsWindow(hwnd):
        active = user.GetForegroundWindow() == hwnd
        if active != previous:
            print("focused" if active else "blurred", flush=True)
            previous = active
        time.sleep(0.1)


if __name__ == "__main__":
    main()
