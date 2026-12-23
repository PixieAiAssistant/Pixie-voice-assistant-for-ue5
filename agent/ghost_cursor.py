"""Pixie's own cursor: a second pointer drawn over the screen, so the user sees what she is doing.

It is a picture, not a system cursor: a layered, click-through, always-on-top window that never takes focus. The user's own
pointer stays theirs. A small badge says what is going on (looking, clicking, typing, scrolling, asking, done, not found,
stopped). HIDE_AFTER seconds after the last action it fades out; while hidden the thread sleeps and costs nothing.
"""

from __future__ import annotations

import contextlib
import ctypes
import logging
import math
import threading
import time
from ctypes import wintypes

logger = logging.getLogger("pixie.cursor")

HIDE_AFTER = 5.0
FADE = 0.25
FPS = 40
STATES = ("move", "look", "click", "type", "scroll", "drag", "ask", "done", "fail", "stop")
_BOX = 88                    # the canvas side at 100 % scale; the pointer's tip is at _TIP
_TIP = (30, 30)
_LOOP = {"look": 0.9, "type": 0.9, "scroll": 0.8, "ask": 1.2, "click": 0.45}     # seconds of one animation cycle
_STEPS = 18
_BODY, _EDGE = (94, 92, 230), (255, 255, 255)
_BADGE = {"look": (94, 92, 230), "click": (94, 92, 230), "type": (94, 92, 230), "scroll": (94, 92, 230),
          "drag": (94, 92, 230),
          "ask": (255, 159, 10), "done": (48, 178, 87), "fail": (142, 142, 147), "stop": (232, 72, 62)}


def flight_time(distance: float) -> float:
    """Long enough to follow with the eyes, short enough not to slow a click down."""
    return 0.0 if distance < 2 else min(0.26, 0.10 + distance / 9000.0)


def ease(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def render(state: str, phase: float, scale: float = 1.0):
    """One frame as a PIL RGBA picture (`phase` 0..1 inside the state's animation)."""
    from PIL import Image, ImageDraw, ImageFilter
    ss = 4
    k = scale * ss
    size = int(round(_BOX * scale)) * ss
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    tx, ty = _TIP

    def pts(points):
        return [((tx + x) * k, (ty + y) * k) for x, y in points]

    draw = ImageDraw.Draw(img)
    if state == "click":                                  # a ring runs out from the tip
        r = 5 + 19 * ease(phase)
        draw.ellipse([(tx - r) * k, (ty - r) * k, (tx + r) * k, (ty + r) * k],
                     outline=_BODY + (int(230 * (1 - phase)),), width=max(1, int(2.6 * k)))
    press = 0.9 + 0.1 * abs(2 * phase - 1) if state == "click" else 1.0
    arrow = [(x * press, y * press) for x, y in ((0, 0), (7.6, 24.6), (11.9, 14.6), (22.4, 11.2))]
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).polygon(pts([(x + 0.6, y + 1.8) for x, y in arrow]), fill=(0, 0, 0, 120))
    img = Image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(2.0 * k)), img)
    draw = ImageDraw.Draw(img)
    body = pts(arrow)
    for width, colour in ((5.6, _EDGE), (2.0, _BODY)):    # thick round joints make the corners soft
        w = width * k
        draw.line(body + body[:2], fill=colour + (255,), width=int(w), joint="curve")
        for x, y in body:
            draw.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=colour + (255,))
    draw.polygon(body, fill=_BODY + (255,))
    if state in _BADGE and state != "click":
        _badge(draw, state, phase, (tx + 27) * k, (ty + 27) * k, k)
    return img.resize((size // ss, size // ss), Image.LANCZOS)


def _badge(draw, state: str, phase: float, cx: float, cy: float, k: float) -> None:
    radius = 9.5 * k * (1 + (0.09 * math.sin(phase * 2 * math.pi) if state == "ask" else 0))
    draw.ellipse([cx - radius - 1.6 * k, cy - radius - 1.6 * k, cx + radius + 1.6 * k, cy + radius + 1.6 * k],
                 fill=_EDGE + (255,))
    draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=_BADGE[state] + (255,))
    white, w = (255, 255, 255, 255), max(1, int(1.9 * k))

    def line(*points):
        scaled = [(cx + x * k, cy + y * k) for x, y in points]
        draw.line(scaled, fill=white, width=w, joint="curve")
        for x, y in (scaled[0], scaled[-1]):
            draw.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=white)

    if state == "look":                                   # a magnifier that wanders in a small circle
        ox, oy = 1.1 * math.cos(phase * 2 * math.pi), 1.1 * math.sin(phase * 2 * math.pi)
        r = 3.3
        draw.ellipse([cx + (ox - 1 - r) * k, cy + (oy - 1 - r) * k, cx + (ox - 1 + r) * k, cy + (oy - 1 + r) * k],
                     outline=white, width=w)
        line((ox + 1.6, oy + 1.6), (ox + 4.4, oy + 4.4))
    elif state == "type":                                 # a text caret with letters appearing before it
        shown = int(phase * 3.99)
        for i in range(min(3, shown)):
            line((-5 + i * 2.7, 3.2), (-4.2 + i * 2.7, 3.2))
        if phase < 0.8:
            x = -5 + shown * 2.7 + 0.6
            line((x, -4), (x, 4))
    elif state == "scroll":
        dy = 1.3 * math.sin(phase * 2 * math.pi)
        line((-3, -1.8 - dy), (0, -4.8 - dy), (3, -1.8 - dy))
        line((-3, 1.8 + dy), (0, 4.8 + dy), (3, 1.8 + dy))
    elif state == "drag":                                 # the dots of a drag handle
        for x in (-2.2, 2.2):
            for y in (-3.9, 0, 3.9):
                draw.ellipse([cx + (x - 1.25) * k, cy + (y - 1.25) * k, cx + (x + 1.25) * k, cy + (y + 1.25) * k],
                             fill=white)
    elif state == "ask":
        r = 2.9
        draw.arc([cx - r * k, cy - (r + 2.6) * k, cx + r * k, cy + (r - 2.6) * k], 180, 90, fill=white, width=w)
        line((0, 0.4), (0, 1.8))
        draw.ellipse([cx - 1.2 * k, cy + 3.6 * k, cx + 1.2 * k, cy + 6.0 * k], fill=white)
    elif state == "done":
        line((-4, 0.3), (-1.2, 3.2), (4.2, -3))
    elif state == "fail":
        line((-3.2, 0), (3.2, 0))
    elif state == "stop":
        draw.rounded_rectangle([cx - 3.4 * k, cy - 3.4 * k, cx + 3.4 * k, cy + 3.4 * k], radius=1.1 * k, fill=white)


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte), ("fmt", ctypes.c_ubyte)]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class _LayeredWindow:
    """The Win32 side. Created and used only in the cursor's thread."""

    def __init__(self) -> None:
        self.user, self.gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        u, g = self.user, self.gdi
        u.CreateWindowExW.restype = wintypes.HWND
        u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                      wintypes.HINSTANCE, wintypes.LPVOID]
        u.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.c_void_p, ctypes.c_void_p, wintypes.HDC,
                                          ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, wintypes.UINT]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        u.PeekMessageW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
        u.DispatchMessageW.argtypes = [ctypes.c_void_p]
        u.DispatchMessageW.restype = ctypes.c_ssize_t
        g.CreateCompatibleDC.restype, g.CreateCompatibleDC.argtypes = wintypes.HDC, [wintypes.HDC]
        g.CreateDIBSection.restype = wintypes.HBITMAP
        g.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, wintypes.HANDLE,
                                       wintypes.DWORD]
        g.SelectObject.restype, g.SelectObject.argtypes = wintypes.HGDIOBJ, [wintypes.HDC, wintypes.HGDIOBJ]
        g.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        # LAYERED | TRANSPARENT (clicks go through) | TOPMOST | TOOLWINDOW (not in Alt+Tab) | NOACTIVATE
        self.hwnd = u.CreateWindowExW(0x80000 | 0x20 | 0x8 | 0x80 | 0x08000000, "Static", "Pixie cursor", 0x80000000,
                                      0, 0, 1, 1, None, None, None, None)
        if not self.hwnd:
            raise ctypes.WinError()
        self.dc = g.CreateCompatibleDC(None)
        self.bitmap, self.bits, self.size, self.shown, self.last = None, None, 0, False, None

    def _surface(self, size: int) -> None:
        if size == self.size:
            return
        header = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), size, -size, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bitmap = self.gdi.CreateDIBSection(None, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
        self.gdi.SelectObject(self.dc, bitmap)
        if self.bitmap:
            self.gdi.DeleteObject(self.bitmap)
        self.bitmap, self.bits, self.size = bitmap, bits, size

    def paint(self, frame: bytes, size: int, x: int, y: int, alpha: int) -> None:
        self._surface(size)
        if self.last is not frame:
            ctypes.memmove(self.bits, frame, len(frame))
            self.last = frame
        pos, extent, zero = wintypes.POINT(x, y), wintypes.SIZE(size, size), wintypes.POINT(0, 0)
        blend = _BLENDFUNCTION(0, 0, max(0, min(255, alpha)), 1)
        self.user.UpdateLayeredWindow(self.hwnd, None, ctypes.byref(pos), ctypes.byref(extent), self.dc,
                                      ctypes.byref(zero), 0, ctypes.byref(blend), 2)
        if not self.shown:
            self.shown = True
            self.user.ShowWindow(self.hwnd, 4)                                  # SW_SHOWNOACTIVATE
            self.user.SetWindowPos(self.hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10)   # above new topmost ones

    def hide(self) -> None:
        if self.shown:
            self.shown = False
            self.user.ShowWindow(self.hwnd, 0)

    def camera(self, allowed: bool) -> None:
        self.user.SetWindowDisplayAffinity(self.hwnd, 0 if allowed else 0x11)      # WDA_EXCLUDEFROMCAPTURE
        if not allowed:
            ctypes.windll.dwmapi.DwmFlush()               # the next composed frame is without it

    def pump(self) -> None:
        msg = wintypes.MSG()
        while self.user.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            self.user.DispatchMessageW(ctypes.byref(msg))


def _premultiplied(img) -> bytes:
    from PIL import Image, ImageChops
    r, g, b, a = img.split()
    return Image.merge("RGBA", [ImageChops.multiply(c, a) for c in (b, g, r)] + [a]).tobytes()


def _scale_at(x: int, y: int) -> float:
    try:
        user = ctypes.windll.user32
        user.MonitorFromPoint.restype, user.MonitorFromPoint.argtypes = wintypes.HMONITOR, [wintypes.POINT, wintypes.DWORD]
        dx, dy = wintypes.UINT(), wintypes.UINT()
        ctypes.windll.shcore.GetDpiForMonitor(wintypes.HMONITOR(user.MonitorFromPoint(wintypes.POINT(x, y), 2)), 0,
                                              ctypes.byref(dx), ctypes.byref(dy))
        return max(1.0, min(4.0, dx.value / 96.0))
    except Exception:
        return 1.0


class GhostCursor:
    def __init__(self, window_factory=_LayeredWindow, clock=time.monotonic) -> None:
        self._factory, self._clock = window_factory, clock
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._window = None
        self._from = self._to = None            # screen pixels of the tip
        self._leave = self._arrive = 0.0
        self._state, self._since = "move", 0.0
        self._used = -1e9
        self._frames: dict[tuple, bytes] = {}
        self.on_tick = None                     # called while visible (the Esc watcher)

    # ---------------------------------------------------------------- called from any thread
    def visible(self) -> bool:
        return self._to is not None and self._clock() - self._used < HIDE_AFTER + FADE

    def position(self) -> tuple[int, int] | None:
        with self._lock:
            return self._at(self._clock())

    def go(self, x: int, y: int, state: str = "move", start: tuple[int, int] | None = None,
           took: float | None = None) -> float:
        """Fly to a point; returns the seconds it takes. `start`: where to appear when it was hidden, `took`: a given
        flight time (a drag flies together with the real pointer)."""
        with self._lock:
            now = self._clock()
            here = self._at(now) if now - self._used < HIDE_AFTER else None
            here = here or start or (x - 90, y + 70)
            if took is None:
                took = flight_time(math.hypot(x - here[0], y - here[1]))
            self._from, self._to, self._leave, self._arrive = here, (x, y), now, now + took
            self._set(state, now)
        self._start()
        return took

    def show(self, state: str) -> None:
        """Change the badge where the cursor stands."""
        with self._lock:
            if self._to is None:
                return
            self._set(state, self._clock())
        self._start()

    def hide(self) -> None:
        with self._lock:
            self._used = self._clock() - HIDE_AFTER

    @contextlib.contextmanager
    def off_camera(self):
        """Pixie's own screenshots must not contain her cursor (recordings the user makes still show it)."""
        window = self._window
        if window is None or not window.shown:
            yield
            return
        window.camera(False)
        try:
            yield
        finally:
            window.camera(True)

    # ---------------------------------------------------------------- the drawing thread
    def _set(self, state: str, now: float) -> None:
        self._state, self._since, self._used = state if state in STATES else "move", now, now

    def _at(self, now: float):
        if self._to is None:
            return None
        if now >= self._arrive or self._arrive <= self._leave:
            return self._to
        t = ease((now - self._leave) / (self._arrive - self._leave))
        return tuple(round(a + (b - a) * t) for a, b in zip(self._from, self._to))

    def _start(self) -> None:
        self._wake.set()
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="pixie-ghost-cursor", daemon=True)
            self._thread.start()

    def _frame(self, state: str, elapsed: float, scale: float) -> tuple[bytes, int]:
        cycle = _LOOP.get(state)
        step = 0
        if cycle:
            step = int(elapsed / cycle * _STEPS)
            if state == "click" and step >= _STEPS:       # one ring per click, then the plain pointer
                state, step = "move", 0
            step %= _STEPS
        key = (state, step, round(scale, 2))
        if key not in self._frames:
            self._frames[key] = _premultiplied(render(state, step / _STEPS, scale))
        return self._frames[key], int(round(_BOX * scale))

    def _run(self) -> None:
        import win_display
        with win_display._dpi_scope():
            try:
                window = self._window = self._factory()
            except Exception as exc:
                logger.warning("Pixie's cursor cannot be drawn: %s", exc)
                return
            while True:
                now = self._clock()
                with self._lock:
                    idle, at, state, since = now - self._used, self._at(now), self._state, self._since
                if at is None or idle >= HIDE_AFTER + FADE:
                    window.hide()
                    self._frames.clear()
                    self._wake.clear()
                    if self._clock() - self._used >= HIDE_AFTER + FADE:
                        self._wake.wait()
                    continue
                try:
                    scale = _scale_at(*at)
                    frame, size = self._frame(state, now - since, scale)
                    alpha = 255 if idle < HIDE_AFTER else int(255 * (1 - (idle - HIDE_AFTER) / FADE))
                    window.paint(frame, size, at[0] - round(_TIP[0] * scale), at[1] - round(_TIP[1] * scale), alpha)
                    window.pump()
                    if self.on_tick:
                        self.on_tick()
                except Exception as exc:
                    logger.debug("ghost cursor frame: %s", exc)
                moving = now < self._arrive or state in _LOOP or idle > HIDE_AFTER
                time.sleep(1 / FPS if moving else 0.05)


GHOST = GhostCursor()
