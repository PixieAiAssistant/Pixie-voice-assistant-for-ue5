"""win_display.py — display geometry and DPI awareness for Pixie (Windows).

The screen stream (vision_stream.py) and the second brain's screenshot tool need the real, physical
pixels of every monitor: a DPI-unaware process gets virtualised coordinates from GetSystemMetrics and
mss (e.g. 2560x1440 on a 4K display at 150 %), and Windows' EnumDisplayMonitors order is not guaranteed
to start with the primary display. This module keeps the process per-monitor-v2 DPI aware, can switch a
single thread into that scope for a capture, and describes the primary screen / monitor layout.

There is no mouse control here: Pixie only looks at the screen.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


_MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC,
                                      ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

MONITOR_DEFAULTTOPRIMARY = 1
MONITORINFOF_PRIMARY = 1
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4

SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79

_USER32 = None
_PROTOTYPES_READY = False


def _win32():
    """user32 as a cached WinDLL (so the DPI calls are available)."""
    global _USER32
    if _USER32 is None:
        try:
            _USER32 = ctypes.WinDLL("user32", use_last_error=True)
        except Exception:
            _USER32 = ctypes.windll.user32
    return _USER32


def _prototypes() -> None:
    """Explicit argtypes/restypes: handles are 64-bit and structs are passed by value."""
    global _PROTOTYPES_READY
    if _PROTOTYPES_READY:
        return
    try:
        user32 = _win32()
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = wintypes.HANDLE
        user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFO)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, _MONITORENUMPROC,
                                               wintypes.LPARAM]
        user32.EnumDisplayMonitors.restype = wintypes.BOOL
    except Exception:
        pass
    _PROTOTYPES_READY = True


class _DpiScope:
    """Switches the CALLING THREAD to per-monitor-v2 DPI awareness and restores it afterwards.

    Win32 geometry and mss captures follow the thread's DPI awareness context. A process whose awareness
    could not be set early (a window existed first, mixed-DPI monitors) would otherwise work in virtualised
    logical pixels and every captured frame would be the wrong size. Setting it per thread makes the
    capture physical even then; the rest of the process (Tk windows) is not affected because the context is
    restored.
    """

    def __enter__(self):
        self._prev = None
        try:
            user32 = _win32()
            setter = getattr(user32, "SetThreadDpiAwarenessContext", None)
            if setter is not None:
                setter.argtypes = [ctypes.c_void_p]
                setter.restype = ctypes.c_void_p
                prev = setter(ctypes.c_void_p(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2))
                if prev:
                    self._prev = int(prev)
        except Exception:
            self._prev = None
        return self

    def __exit__(self, *_exc):
        if self._prev is not None:
            try:
                setter = getattr(_win32(), "SetThreadDpiAwarenessContext", None)
                if setter is not None:
                    setter.argtypes = [ctypes.c_void_p]
                    setter.restype = ctypes.c_void_p
                    setter(ctypes.c_void_p(self._prev))
            except Exception:
                pass
        return False


def _dpi_scope() -> _DpiScope:
    return _DpiScope()


def ensure_dpi_awareness() -> bool:
    """Per-monitor-v2 DPI awareness (falls back to per-monitor then system aware): physical pixels everywhere.

    Called by the agent before any window is created; harmless when Windows already set it.
    """
    _prototypes()
    try:
        user32 = _win32()
        fn = getattr(user32, "SetProcessDpiAwarenessContext", None)
        if fn is not None:
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = wintypes.BOOL
            if fn(ctypes.c_void_p(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)):
                return True
    except Exception:
        pass
    try:
        if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:      # PROCESS_PER_MONITOR_DPI_AWARE
            return True
    except Exception:
        pass
    try:
        return bool(_win32().SetProcessDPIAware())
    except Exception:
        return False


def dpi_awareness_name() -> str:
    """What DPI awareness the current thread has: 'unaware' / 'system-aware' / 'per-monitor-aware'."""
    _prototypes()
    try:
        user32 = _win32()
        get_ctx = getattr(user32, "GetThreadDpiAwarenessContext", None)
        get_aw = getattr(user32, "GetAwarenessFromDpiAwarenessContext", None)
        if get_ctx is not None and get_aw is not None:
            get_ctx.argtypes = []
            get_ctx.restype = ctypes.c_void_p
            get_aw.argtypes = [ctypes.c_void_p]
            get_aw.restype = ctypes.c_int
            level = int(get_aw(get_ctx()))
            return {0: "unaware", 1: "system-aware", 2: "per-monitor-aware"}.get(level, "unknown")
    except Exception:
        pass
    return "unknown"


# ---------------------------------------------------------------------------
# Screen geometry
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.left + self.width - 1

    @property
    def bottom(self) -> int:
        return self.top + self.height - 1

    def contains(self, x: int, y: int) -> bool:
        return self.left <= x <= self.right and self.top <= y <= self.bottom


@dataclass(frozen=True)
class Monitor:
    """One physical display: 1-based index (primary is always 1), its pixel rectangle, primary flag."""
    index: int
    rect: Rect
    primary: bool


def _order_monitors(found: list[tuple[Rect, bool]]) -> list[Monitor]:
    """Primary first, then left-to-right / top-to-bottom."""
    ordered = sorted(found, key=lambda item: (not item[1], item[0].left, item[0].top, item[0].width))
    return [Monitor(position + 1, rect, bool(is_primary))
            for position, (rect, is_primary) in enumerate(ordered)]


def _primary_from_point() -> Rect | None:
    try:
        user32 = _win32()
        hmon = user32.MonitorFromPoint(wintypes.POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            rc = info.rcMonitor
            width, height = int(rc.right - rc.left), int(rc.bottom - rc.top)
            if width > 0 and height > 0:
                return Rect(int(rc.left), int(rc.top), width, height)
    except Exception:
        pass
    return None


def _monitors_raw() -> list[tuple[Rect, bool]]:
    """Every display through EnumDisplayMonitors (physical pixels inside _dpi_scope)."""
    found: list[tuple[Rect, bool]] = []
    try:
        user32 = _win32()

        def _collect(hmon, _hdc, _rect, _data):
            try:
                info = _MONITORINFO()
                info.cbSize = ctypes.sizeof(_MONITORINFO)
                if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                    rc = info.rcMonitor
                    width, height = int(rc.right - rc.left), int(rc.bottom - rc.top)
                    if width > 0 and height > 0:
                        found.append((Rect(int(rc.left), int(rc.top), width, height),
                                      bool(info.dwFlags & MONITORINFOF_PRIMARY)))
            except Exception:
                pass
            return True

        callback = _MONITORENUMPROC(_collect)
        user32.EnumDisplayMonitors(None, None, callback, 0)
    except Exception:
        found = []
    return found


def monitors() -> list[Monitor]:
    """All monitors, primary first. Falls back to MonitorFromPoint / GetSystemMetrics if enumeration fails."""
    _prototypes()
    with _dpi_scope():
        found = _monitors_raw()
    if not found:
        primary = _primary_from_point()
        if primary is None:
            try:
                primary = Rect(0, 0, int(_win32().GetSystemMetrics(0)), int(_win32().GetSystemMetrics(1)))
            except Exception:
                primary = Rect(0, 0, 1920, 1080)
        return [Monitor(1, primary, True)]
    ordered = _order_monitors(found)
    if not any(m.primary for m in ordered):
        ordered[0] = Monitor(ordered[0].index, ordered[0].rect, True)
    return ordered


def primary_rect() -> Rect:
    """The primary monitor in physical pixels (this is the screen Pixie's stream shows)."""
    _prototypes()
    with _dpi_scope():
        mons = [m for m in monitors() if m.primary]
        if mons:
            return mons[0].rect
        fallback = _primary_from_point()
        if fallback is not None:
            return fallback
        try:
            return Rect(0, 0, int(_win32().GetSystemMetrics(0)), int(_win32().GetSystemMetrics(1)))
        except Exception:
            return Rect(0, 0, 1920, 1080)


def virtual_rect() -> Rect:
    """The whole multi-monitor desktop in pixels (the origin can be negative)."""
    _prototypes()
    with _dpi_scope():
        try:
            user32 = _win32()
            left = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
            top = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
            width = int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
            height = int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
            if width > 0 and height > 0:
                return Rect(left, top, width, height)
        except Exception:
            pass
    return primary_rect()


def screen_summary() -> str:
    """One line about the display geometry (used in the prompt, logs and system_info)."""
    with _dpi_scope():
        p, v = primary_rect(), virtual_rect()
        text = f"primary screen {p.width}x{p.height} at ({p.left},{p.top})"
        if (v.left, v.top, v.width, v.height) != (p.left, p.top, p.width, p.height):
            text += f", virtual desktop {v.width}x{v.height} from ({v.left},{v.top})"
        mons = monitors()
        if len(mons) > 1:
            text += "; monitors: " + ", ".join(
                f"{m.index}{' [primary]' if m.primary else ''} {m.rect.width}x{m.rect.height} "
                f"at ({m.rect.left},{m.rect.top})" for m in mons)
        return text


def pick_video_monitor(sct_monitors, primary: Rect | None = None):
    """Picks the monitor dict mss should grab: the PRIMARY display.

    mss puts the union of all screens at index 0 and then the monitors in EnumDisplayMonitors order — that
    order is not guaranteed to start with the primary one, so sct.monitors[1] can be a secondary display.
    Prefers the is_primary flag (mss 10+), then the geometry matching the Win32 primary monitor, then the
    first entry. Pass sct.monitors[1:] (the single-monitor entries).
    """
    items = [m for m in (sct_monitors or []) if isinstance(m, dict)
             and int(m.get("width") or 0) > 0 and int(m.get("height") or 0) > 0]
    if not items:
        return None
    for item in items:
        if item.get("is_primary"):
            return item
    try:
        want = primary or primary_rect()
        for item in items:
            got = (int(item.get("left", 0)), int(item.get("top", 0)),
                   int(item["width"]), int(item["height"]))
            if got == (want.left, want.top, want.width, want.height):
                return item
    except Exception:
        pass
    return items[0]


def screenshot_note(width: int, height: int) -> str:
    """How a full-desktop screenshot's pixels map onto desktop pixels (appended to the screenshot result)."""
    try:
        w, h = int(width), int(height)
    except (TypeError, ValueError):
        return ""
    if w <= 0 or h <= 0:
        return ""
    with _dpi_scope():
        v = virtual_rect()
    if (w, h) == (v.width, v.height):
        mapping = f"desktop pixel = ({v.left} + image x, {v.top} + image y)"
    else:
        mapping = (f"desktop pixel = ({v.left} + round(image x * {v.width}/{w}), "
                   f"{v.top} + round(image y * {v.height}/{h}))")
    return (f" The image is {w}x{h} px and covers the whole desktop ({v.width}x{v.height} px from "
            f"({v.left},{v.top})); {mapping}.")


try:
    ensure_dpi_awareness()
except Exception:
    pass
