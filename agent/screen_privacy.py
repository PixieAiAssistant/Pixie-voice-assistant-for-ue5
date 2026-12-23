"""Password managers and Windows' own security windows are blacked out on every picture of the screen before it leaves the
PC: the 3-second stream, read_screen_text and the cursor's pictures."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

import screen_targets
import win_apps


def private_rects() -> list[tuple[int, int, int, int]]:
    """Screen rectangles of the private windows that are visible at least in part."""
    user32 = ctypes.WinDLL("user32")
    user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
    user32.GetAncestor.argtypes, user32.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
    found = []
    for hwnd, title in win_apps.top_windows():
        if not screen_targets.is_private_window(win_apps._exe(win_apps.window_pid(hwnd) or win_apps._pid(hwnd)), title):
            continue
        rect = win_apps.window_rect(hwnd)
        if not rect or rect[2] <= rect[0] or rect[3] <= rect[1]:
            continue
        w, h = rect[2] - rect[0], rect[3] - rect[1]
        for i in range(36):          # a window wholly behind others shows nothing: do not black those out
            point = wintypes.POINT(rect[0] + (2 * (i % 6) + 1) * w // 12, rect[1] + (2 * (i // 6) + 1) * h // 12)
            if user32.GetAncestor(user32.WindowFromPoint(point), 2) == hwnd:
                found.append(rect)
                break
    return found


def redact(image, origin: tuple[int, int], rects=None) -> int:
    """Paints the private windows black on a PIL picture taken 1:1 at `origin`. Returns how many. When the windows cannot be
    listed the error goes up: no picture is better than a leaked password."""
    count = 0
    rects = private_rects() if rects is None else rects
    if rects:
        from PIL import ImageDraw
    for left, top, right, bottom in rects:
        box = (max(0, left - origin[0]), max(0, top - origin[1]),
               min(image.width, right - origin[0]), min(image.height, bottom - origin[1]))
        if box[2] > box[0] and box[3] > box[1]:
            ImageDraw.Draw(image).rectangle([box[0], box[1], box[2] - 1, box[3] - 1], fill=(0, 0, 0))
            count += 1
    return count
