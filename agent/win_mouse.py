"""win_mouse.py — the real mouse cursor for Pixie (move, click, drag, scroll) on Windows.

Why this module exists and why the cursor used to land in the wrong place:
  * the screen picture Pixie sees (mss) is in PHYSICAL pixels of ONE monitor (3840x2160 on a 4K display at
    150 %), while a DPI-unaware process gets virtualised coordinates from GetSystemMetrics / SetCursorPos
    (2560x1440) — a pixel coordinate taken from the picture then lands somewhere else;
  * multi-monitor desktops have a negative origin (a monitor left of the primary), monitors of different
    sizes leave gaps in the virtual desktop, and `mss.monitors[1]` is the first ENUMERATED monitor — it is
    not guaranteed to be the primary one (the video could show one screen while the cursor math aimed at
    another);
  * the video frame is downscaled, so model coordinates are not screen pixels at all.

Coordinate spaces (`space=`):
  * "percent" (default): **0..1000 relative to the primary screen**: (0,0) = top-left corner,
    (500,500) = centre, (1000,1000) = bottom-right. Scale-free: the same call works on 1080p, 4K at 150 %
    and mixed-DPI desktops. Add `monitor=N` (from action="screens") to aim inside another monitor the same way.
  * "frame": **0..1000 inside the LAST screen picture the model was shown** (see set_frame_provider; the
    vision service registers the rectangle of every frame it attaches). The on-demand pictures are often
    CROPS — the automatic frame after a click is ~45 % of the monitor and an active-window frame is just that
    window — so 0..1000 of the picture is NOT 0..1000 of the screen: reading a point off the picture and
    passing it as "percent" landed the cursor far from the target. With "frame" the model gives the point's
    position inside the picture it sees and the tool maps it to real desktop pixels for any crop, monitor,
    resolution, downscaling or display scaling.
  * "desktop": 0..1000 relative to the WHOLE virtual desktop (all monitors, the picture a full-desktop
    screenshot shows). A point that falls in a gap between differently placed monitors is refused with a
    clear error instead of dropping the cursor on the nearest edge.
  * "pixels": real desktop pixels (as GetCursorPos returns them; negative on a monitor left of the
    primary). A pixel outside every monitor is refused.

Every move is closed-loop: SendInput absolute (virtual desktop normalised, physical pixels thanks to
per-monitor-v2 DPI awareness — the thread is switched to it for the duration of each call even if the
process was started otherwise), then GetCursorPos is polled and a mismatch is corrected with SetCursorPos
/ a second pass; the tool result always reports where the cursor really is. Refused input (SendInput
returns 0 — an elevated window in front or the secure desktop) is reported as ⚠️ instead of a fake ✅.

Pure standard library + ctypes; the Win32 calls are small patchable functions, so it is unit-testable.
"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Win32 structures (INPUT for SendInput: mouse events with absolute coordinates)
# ---------------------------------------------------------------------------

_ULONG_PTR = ctypes.c_void_p
_sleep = time.sleep          # indirection so unit tests can make waits instant


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR)]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


_MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC,
                                      ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000
WHEEL_DELTA = 120
MONITOR_DEFAULTTOPRIMARY = 1
MONITOR_DEFAULTTONULL = 0
MONITORINFOF_PRIMARY = 1
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4

SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79

_BUTTONS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}
SPACES = ("percent", "desktop", "pixels", "frame")
_SPACE_ALIASES = {"percent": "percent", "primary": "percent", "screen": "percent",
                  "desktop": "desktop", "virtual": "desktop", "all": "desktop",
                  "pixels": "pixels", "pixel": "pixels", "px": "pixels",
                  "frame": "frame", "image": "frame", "picture": "frame", "view": "frame",
                  "last_frame": "frame", "last": "frame", "crop": "frame", "shot": "frame",
                  "screenshot": "frame", "photo": "frame"}
ACTIONS = ("move", "click", "double_click", "right_click", "middle_click", "drag", "scroll", "position",
           "screens")


class MouseError(Exception):
    """A misuse the model can fix (bad coordinates, unknown action) — returned as ❌ text."""


_USER32 = None
_PROTOTYPES_READY = False
_LAST_INPUT_ERROR = 0


def _win32():
    """user32 as a cached WinDLL with use_last_error (so a refused SendInput reports WinError 5)."""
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
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        user32.SetCursorPos.restype = wintypes.BOOL
        user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
        user32.SendInput.restype = wintypes.UINT
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = wintypes.HANDLE
        user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFO)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, _MONITORENUMPROC,
                                               wintypes.LPARAM]
        user32.EnumDisplayMonitors.restype = wintypes.BOOL
        user32.GetDoubleClickTime.argtypes = []
        user32.GetDoubleClickTime.restype = wintypes.UINT
    except Exception:
        pass
    _PROTOTYPES_READY = True


class _DpiScope:
    """Switches the CALLING THREAD to per-monitor-v2 DPI awareness and restores it afterwards.

    Win32 geometry (GetSystemMetrics, GetCursorPos, SetCursorPos, SendInput absolute) follows the thread's
    DPI awareness context. A process whose awareness could not be set early (a window existed first, a
    system-aware manifest, mixed-DPI monitors) would otherwise work in virtualised logical pixels and every
    coordinate would be off by the display scale. Setting it per thread makes the calls physical even then;
    the rest of the process (Tk windows, screenshots) is not affected because the context is restored.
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
# Screen geometry and coordinate conversion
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
    """Primary first, then left-to-right / top-to-bottom: the numbering action='screens' prints."""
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
        # Windows always flags one monitor primary; if it somehow did not, the first one is the best guess.
        ordered[0] = Monitor(ordered[0].index, ordered[0].rect, True)
    return ordered


def primary_rect() -> Rect:
    """The primary monitor in physical pixels (this is the screen Pixie's video shows)."""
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


# The rectangle of the last screen picture the model was shown (see_screen look / an automatic frame /
# a stream frame). vision_stream.py registers its getter on import — space='frame' maps 0..1000 inside that
# picture onto real desktop pixels, so a point read off ANY picture (a 45 % crop, an active window, a zoomed
# region, the whole screen, a downscaled JPEG, on any monitor with any scaling) lands where it was seen.
_FRAME_RECT_PROVIDER = None


def set_frame_provider(provider) -> None:
    """Registers the getter of the last shown picture's desktop rectangle (None clears it)."""
    global _FRAME_RECT_PROVIDER
    _FRAME_RECT_PROVIDER = provider if callable(provider) else None


def last_frame_rect() -> Rect | None:
    """The desktop rectangle of the last screen picture shown to the model, or None when none was shown."""
    provider = _FRAME_RECT_PROVIDER
    if provider is None:
        return None
    try:
        rect = provider()
    except Exception:
        return None
    if isinstance(rect, Rect):
        return rect
    if isinstance(rect, (tuple, list)) and len(rect) == 4:
        try:
            left, top, width, height = (int(value) for value in rect)
        except (TypeError, ValueError):
            return None
        if width > 0 and height > 0:
            return Rect(left, top, width, height)
    return None


def monitor_at(px: int, py: int, mons: list[Monitor] | None = None) -> Monitor | None:
    """The monitor that contains the desktop pixel (px, py), or None for a gap between displays."""
    for mon in (mons if mons is not None else monitors()):
        if mon.rect.contains(int(px), int(py)):
            return mon
    return None


def screen_summary() -> str:
    """One line about the display geometry (used in system_info and every mouse result)."""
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
    """Picks the monitor dict mss should grab as the video frame: the PRIMARY display.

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
    """How a full-desktop screenshot's pixels map onto desktop pixels (appended to the screenshot tool result)."""
    try:
        w, h = int(width), int(height)
    except (TypeError, ValueError):
        return ""
    if w <= 0 or h <= 0:
        return ""
    with _dpi_scope():
        v, p = virtual_rect(), primary_rect()
    if (w, h) == (v.width, v.height):
        mapping = f"desktop pixel = ({v.left} + image x, {v.top} + image y)"
    else:
        mapping = (f"desktop pixel = ({v.left} + round(image x * {v.width}/{w}), "
                   f"{v.top} + round(image y * {v.height}/{h}))")
    return (f" The image is {w}x{h} px and covers the whole desktop ({v.width}x{v.height} px from "
            f"({v.left},{v.top})); {mapping}. For mouse_control use the image's own proportions: "
            f"space='desktop' takes 0..1000 across this whole image, space='percent' is the primary screen "
            f"({p.width}x{p.height}) and accepts monitor=N, space='pixels' takes the desktop pixels above.")

def frame_note(rect: Rect, primary: Rect | None = None, mons: list[Monitor] | None = None) -> str:
    """Tells the model how the screen picture it was just shown maps to mouse_control coordinates.

    The on-demand pictures are usually CROPS (the automatic frame after a click covers ~45 % of the monitor,
    an active-window frame is just that window), so a point's 0..1000 inside the picture is NOT 0..1000 of the
    screen. The note points at space='frame' (0..1000 inside the picture — the tool does the mapping) and, for
    a crop on the primary screen, also gives its 0..1000 span in space='percent'.
    """
    try:
        rect = Rect(int(rect.left), int(rect.top), int(rect.width), int(rect.height))
    except Exception:
        return ""
    if rect.width <= 0 or rect.height <= 0:
        return ""
    p = primary or primary_rect()
    if (rect.left, rect.top, rect.width, rect.height) == (p.left, p.top, p.width, p.height):
        return (f"The picture shows the whole primary screen ({p.width}x{p.height} px): 0..1000 inside the picture "
                f"IS space='percent' of the primary screen (space='frame' is identical).")
    where = f"desktop pixels ({rect.left},{rect.top})-({rect.right},{rect.bottom}), {rect.width}x{rect.height} px"
    span = ""
    if p.contains(rect.left, rect.top) and p.contains(rect.right, rect.bottom):
        x0 = _axis_to_percent(rect.left, p.left, p.width)
        x1 = _axis_to_percent(rect.right, p.left, p.width)
        y0 = _axis_to_percent(rect.top, p.top, p.height)
        y1 = _axis_to_percent(rect.bottom, p.top, p.height)
        span = (f" In space='percent' (primary screen {p.width}x{p.height}) this picture spans "
                f"x={x0}..{x1}, y={y0}..{y1}.")
    else:
        mon = monitor_at(rect.left, rect.top, mons) if mons is not None else None
        if mon is not None and not mon.primary:
            span = (f" It lies on monitor {mon.index} ({mon.rect.width}x{mon.rect.height} at "
                    f"({mon.rect.left},{mon.rect.top})): add monitor={mon.index} to space='percent', or simply use "
                    f"space='frame'.")
    return (f"THIS PICTURE IS ONLY A CROP OF THE SCREEN ({where}), NOT the whole screen — 0..1000 inside the picture "
            f"is NOT 0..1000 of the screen. To point at anything you see in it, call mouse_control with "
            f"space='frame' and x, y = the point's position INSIDE THIS PICTURE as 0..1000 (left edge x=0, right "
            f"edge x=1000, top edge y=0, bottom edge y=1000): the tool maps it to the real desktop for you — the "
            f"same call works for any crop, monitor, resolution, downscaling and display scaling.{span}")


def _percent_to_axis(value, start: int, size: int) -> int:
    value = float(value)
    value = max(0.0, min(1000.0, value))
    return start + int(round(value / 1000.0 * (size - 1)))


def _axis_to_percent(value: int, start: int, size: int) -> int:
    if size <= 1:
        return 0
    return int(round(max(0, min(size - 1, value - start)) * 1000.0 / (size - 1)))


def _monitor_rect(monitor, mons: list[Monitor]) -> Rect:
    try:
        index = int(monitor)
    except (TypeError, ValueError):
        raise MouseError(f"monitor must be a whole number: 1 is the primary screen (got {monitor!r}); "
                         f"action='screens' lists the monitors.")
    if not 1 <= index <= len(mons):
        raise MouseError(f"monitor must be between 1 and {len(mons)} (there are {len(mons)} monitor(s); "
                         f"action='screens' lists them; got {monitor!r}).")
    return mons[index - 1].rect


def _space_name(space) -> str:
    raw = str(space or "percent").strip().lower()
    resolved = _SPACE_ALIASES.get(raw)
    if resolved is None:
        raise MouseError(f"space must be one of: {', '.join(SPACES)} (got {raw!r}).")
    return resolved


def to_pixels(x, y, space: str = "percent", primary: Rect | None = None,
              virtual: Rect | None = None, monitor=None, mons: list[Monitor] | None = None) -> tuple[int, int]:
    """Model coordinates → desktop pixels.

    space="percent": 0..1000 relative to the primary screen (0,0 top-left, 500,500 centre, 1000,1000 bottom-right);
                     with monitor=N (1-based, from action="screens") relative to that monitor instead.
    space="desktop": 0..1000 relative to the whole virtual desktop (all monitors together).
    space="pixels":  real desktop pixels (GetCursorPos coordinates; negative on a monitor left of the primary).
    space="frame":   0..1000 inside the LAST screen picture shown to the model (crop / active window / monitor /
                     full screen — whatever that picture covered; see set_frame_provider).
    When `mons` is given, a target that falls outside every monitor (a gap between differently placed displays)
    is refused with a MouseError instead of silently landing on the nearest edge.
    """
    if x is None or y is None:
        raise MouseError("x and y are required (use action=position to read the current cursor position).")
    try:
        fx, fy = float(x), float(y)
    except (TypeError, ValueError):
        raise MouseError("x and y must be numbers.")
    space = _space_name(space)
    p = primary or primary_rect()
    v = virtual or virtual_rect()
    has_monitor = monitor not in (None, "")
    if space == "percent":
        base = _monitor_rect(monitor, mons if mons is not None else monitors()) if has_monitor else p
        px = _percent_to_axis(fx, base.left, base.width)
        py = _percent_to_axis(fy, base.top, base.height)
    elif space == "desktop":
        if has_monitor:
            raise MouseError("monitor is only used with space='percent' (space='desktop' already covers all "
                             "monitors and space='pixels' is absolute).")
        px = _percent_to_axis(fx, v.left, v.width)
        py = _percent_to_axis(fy, v.top, v.height)
    elif space == "frame":
        if has_monitor:
            raise MouseError("monitor is only used with space='percent' (space='frame' is already one picture of "
                             "one monitor; space='pixels' is absolute).")
        frame = last_frame_rect()
        if frame is None:
            raise MouseError("space='frame' aims inside the last screen picture you were shown, but no picture "
                             "has been shown yet: call see_screen(action='look') first, or use space='percent' "
                             "(0..1000 of the primary screen) / space='pixels' (desktop pixels).")
        px = _percent_to_axis(fx, frame.left, frame.width)
        py = _percent_to_axis(fy, frame.top, frame.height)
    else:
        if has_monitor:
            raise MouseError("monitor is only used with space='percent' (pixels are absolute desktop coordinates).")
        px, py = int(round(fx)), int(round(fy))
    px = max(v.left, min(v.right, px))
    py = max(v.top, min(v.bottom, py))
    if mons is not None and monitor_at(px, py, mons) is None:
        raise MouseError(f"({px},{py}) px is not on any monitor: the point lies in a gap between displays. "
                         f"Use action='screens' to see the monitor rectangles, space='percent' with monitor=N "
                         f"to aim inside one monitor, or the 0..1000 grid of space='desktop' inside a screen.")
    return px, py


def pixels_to_percent(px: int, py: int, primary: Rect | None = None) -> tuple[int, int]:
    """Desktop pixels → the 0..1000 primary-screen grid (for readable tool results)."""
    p = primary or primary_rect()
    return _axis_to_percent(int(px), p.left, p.width), _axis_to_percent(int(py), p.top, p.height)


def describe_position(px: int, py: int, mons: list[Monitor] | None = None) -> str:
    """Human/model readable cursor position: desktop pixels plus the 0..1000 grid of its own monitor."""
    x, y = int(px), int(py)
    mons = mons if mons is not None else monitors()
    mon = monitor_at(x, y, mons)
    text = f"({x},{y}) px"
    if mon is None:
        return text + " (not on any monitor)"
    gx = _axis_to_percent(x, mon.rect.left, mon.rect.width)
    gy = _axis_to_percent(y, mon.rect.top, mon.rect.height)
    if mon.primary:
        return f"{text} = ({gx},{gy}) of 1000 on the primary screen"
    return (f"{text} = ({gx},{gy}) of 1000 on monitor {mon.index} "
            f"({mon.rect.width}x{mon.rect.height} at ({mon.rect.left},{mon.rect.top}))")


# ---------------------------------------------------------------------------
# Low-level Win32 calls (patched in unit tests)
# ---------------------------------------------------------------------------

def _get_cursor_pos() -> tuple[int, int]:
    _prototypes()
    point = wintypes.POINT()
    try:
        _win32().GetCursorPos(ctypes.byref(point))
    except Exception:
        pass
    return int(point.x), int(point.y)


def _set_cursor_pos(px: int, py: int) -> bool:
    global _LAST_INPUT_ERROR
    _prototypes()
    try:
        ok = bool(_win32().SetCursorPos(int(px), int(py)))
    except Exception:
        ok = False
    if not ok:
        try:
            _LAST_INPUT_ERROR = int(ctypes.get_last_error())
        except Exception:
            pass
    return ok



def _send(payload: dict) -> bool:
    global _LAST_INPUT_ERROR
    _prototypes()
    event = _INPUT()
    event.type = INPUT_MOUSE
    event.union.mi.dx = int(payload.get("dx", 0))
    event.union.mi.dy = int(payload.get("dy", 0))
    event.union.mi.mouseData = int(payload.get("mouseData", 0)) & 0xFFFFFFFF
    event.union.mi.dwFlags = int(payload.get("dwFlags", 0))
    event.union.mi.time = 0
    event.union.mi.dwExtraInfo = None
    try:
        ok = _win32().SendInput(1, ctypes.byref(event), ctypes.sizeof(_INPUT)) == 1
    except Exception:
        ok = False
    if ok:
        _LAST_INPUT_ERROR = 0
    else:
        try:
            _LAST_INPUT_ERROR = int(ctypes.get_last_error())
        except Exception:
            _LAST_INPUT_ERROR = 0
    return ok


def _send_move_absolute(px: int, py: int) -> bool:
    """Normalises a pixel position over the virtual desktop and moves the cursor (no DPI virtualisation)."""
    v = virtual_rect()
    nx = round((int(px) - v.left) * 65535 / max(1, v.width - 1))
    ny = round((int(py) - v.top) * 65535 / max(1, v.height - 1))
    nx = max(0, min(65535, nx))
    ny = max(0, min(65535, ny))
    return _send({"dx": nx, "dy": ny,
                  "dwFlags": MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK})


def _send_button(button: str, down: bool) -> bool:
    flags = _BUTTONS.get(button, _BUTTONS["left"])
    return _send({"dwFlags": flags[0] if down else flags[1]})


def _send_wheel(notches: int) -> bool:
    return _send({"mouseData": int(notches) * WHEEL_DELTA, "dwFlags": MOUSEEVENTF_WHEEL})


def _input_failed_hint() -> str:
    """Why Windows refused input: the usual cause is an elevated window in front or the secure desktop."""
    code = f", WinError {_LAST_INPUT_ERROR}" if _LAST_INPUT_ERROR else ""
    return (" — Windows refused the input (SendInput failed" + code + "): the active window is probably "
            "running as administrator (elevated) or the secure desktop (UAC prompt / lock screen) is showing; "
            "run Pixie as administrator or bring an ordinary window to the front")


def _double_click_gap() -> float:
    """Pause between the two clicks: short enough for a slow system double-click time."""
    _prototypes()
    try:
        ms = int(_win32().GetDoubleClickTime())
        if ms > 0:
            return max(0.02, min(0.08, ms / 1000.0 * 0.3))
    except Exception:
        pass
    return 0.08


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------

def _pos_text(px: int, py: int) -> str:
    return describe_position(px, py)


def _near(actual: tuple[int, int], target: tuple[int, int], tolerance: int = 1) -> bool:
    return abs(int(actual[0]) - int(target[0])) <= tolerance and abs(int(actual[1]) - int(target[1])) <= tolerance


def _poll(target: tuple[int, int], tries: int = 5) -> tuple[tuple[int, int], bool]:
    """Reads the cursor back; polls briefly because RDP/hooks can move it a few ms after SendInput."""
    actual = _get_cursor_pos()
    if _near(actual, target):
        return actual, True
    for _ in range(max(0, tries)):
        _sleep(0.01)
        actual = _get_cursor_pos()
        if _near(actual, target):
            return actual, True
    return actual, False


def _move_pixel(px: int, py: int) -> tuple[tuple[int, int], bool]:
    """Moves the cursor to pixel (px, py) and verifies it really got there (closed loop).

    SendInput with absolute coordinates over the virtual desktop is the primary path; SetCursorPos is the
    fallback; both are checked with GetCursorPos (polled briefly), so a DPI/coordinate mismatch is caught
    instead of silently dropping the cursor in the wrong place.
    """
    v = virtual_rect()
    px = max(v.left, min(v.right, int(px)))
    py = max(v.top, min(v.bottom, int(py)))
    target = (px, py)
    actual, ok = _poll(target, tries=0)
    if ok:
        return actual, True
    for _attempt in range(3):
        _send_move_absolute(px, py)
        actual, ok = _poll(target)
        if ok:
            return actual, True
        if _set_cursor_pos(px, py):
            actual, ok = _poll(target)
            if ok:
                return actual, True
    return actual, False


def _click(button: str, count: int = 1) -> bool:
    """Sends the click(s); False when Windows refused any of the button events (UIPI / secure desktop)."""
    ok = True
    total = max(1, count)
    for index in range(total):
        down = _send_button(button, True)
        _sleep(0.03)
        up = _send_button(button, False)
        ok = ok and down and up
        if index + 1 < total:
            _sleep(_double_click_gap())
    return ok


def _move_or_warn(x, y, space: str, monitor=None,
                  mons: list[Monitor] | None = None) -> tuple[tuple[int, int], tuple[int, int], bool]:
    """(requested, actual, reached) — the cursor is moved to the given coordinates."""
    px, py = to_pixels(x, y, space, monitor=monitor, mons=mons)
    actual, reached = _move_pixel(px, py)
    return (px, py), actual, reached


def _screens_text(mons: list[Monitor]) -> str:
    v = virtual_rect()
    parts = ", ".join(
        f"{m.index}{' [primary]' if m.primary else ''}: {m.rect.width}x{m.rect.height} px at "
        f"({m.rect.left},{m.rect.top}) [monitor={m.index}]" for m in mons)
    many = len(mons) > 1
    if many:
        tail = ("space='desktop' takes 0..1000 across all monitors (points in a gap between displays are "
                "refused); space='percent' is the primary screen — add monitor=N to aim at monitor N; "
                "space='frame' takes 0..1000 inside the last screen picture you were shown (a crop or the whole "
                "screen); space='pixels' takes exact desktop pixels (negative left of the primary).")
    else:
        tail = ("space='percent' 0..1000 addresses this screen; space='frame' takes 0..1000 inside the last "
                "screen picture you were shown (a crop or the whole screen); space='pixels' takes exact desktop "
                "pixels.")
    return (f"✅ {len(mons)} monitor(s): {parts}. Virtual desktop: {v.width}x{v.height} at ({v.left},{v.top}). "
            + tail)



_GRID_ACTIONS = ("move", "click", "double_click", "right_click", "middle_click", "drag", "scroll")


def _grid_note(action, x, y, to_x, to_y, space) -> str:
    """A hint when pixel-like numbers were passed into the 0..1000 grid (they are clamped to the edge)."""
    try:
        if str(action or "").strip().lower() not in _GRID_ACTIONS:
            return ""
        if _space_name(space) == "pixels":
            return ""
    except MouseError:
        return ""
    values = [value for value in (x, y, to_x, to_y) if value not in (None, "")]
    try:
        numbers = [float(value) for value in values]
    except (TypeError, ValueError):
        return ""
    if not numbers or (max(numbers) <= 1005 and min(numbers) >= -5):
        return ""
    return ("\nNote: x/y were outside the 0..1000 grid (pixel-like numbers) and were clamped to the edge — pass "
            "space='pixels' for exact desktop pixels, space='frame' for 0..1000 of the last picture you were "
            "shown, or 0..1000 for percent (primary screen) / desktop (all monitors).")


def _mouse_control_impl(action: str = "move", x=None, y=None, to_x=None, to_y=None, space: str = "percent",
                        button: str = "left", clicks=None, duration_ms=350, monitor=None) -> str:
    """The `mouse_control` tool: move / click / double_click / right_click / middle_click / drag / scroll /
    position / screens."""
    global _LAST_INPUT_ERROR
    action = str(action or "move").strip().lower()
    space = str(space or "percent").strip().lower()
    button = str(button or "left").strip().lower()
    if button not in _BUTTONS:
        raise MouseError(f"button must be one of: {', '.join(_BUTTONS)} (got {button!r}).")
    if action in ("monitors", "displays", "screen"):
        action = "screens"
    if action not in ACTIONS:
        raise MouseError(f"action must be one of: {', '.join(ACTIONS)} (got {action!r}).")

    with _dpi_scope():
        _LAST_INPUT_ERROR = 0
        mons = monitors()

        if action == "screens":
            return _screens_text(mons)

        if action == "position":
            actual = _get_cursor_pos()
            return (f"✅ Cursor is at {describe_position(*actual, mons=mons)}; "
                    f"{dpi_awareness_name()}; {screen_summary()}.")

        if action == "move":
            requested, actual, reached = _move_or_warn(x, y, space, monitor, mons)
            if reached:
                return f"✅ Moved the mouse to {describe_position(*actual, mons=mons)}; {screen_summary()}."
            return (f"⚠️ Asked Windows to move to ({requested[0]},{requested[1]}) px, but the cursor is at "
                    f"{describe_position(*actual, mons=mons)}{_input_failed_hint()}. Do not click blindly: "
                    f"check the screen again.")

        if action in ("click", "double_click", "right_click", "middle_click"):
            click_button = {"right_click": "right", "middle_click": "middle"}.get(action, button)
            count = 2 if action == "double_click" else 1
            actual = _get_cursor_pos()
            if x is not None and y is not None:
                requested, actual, reached = _move_or_warn(x, y, space, monitor, mons)
                if not reached:
                    return (f"⚠️ The cursor did not reach ({requested[0]},{requested[1]}) px (it is at "
                            f"{describe_position(*actual, mons=mons)}){_input_failed_hint()} — the click was NOT "
                            f"sent. Check the screen and try again.")
                _sleep(0.03)
            ok = _click(click_button, count)
            verb = "Double-clicked" if count == 2 else "Clicked"
            if not ok:
                return (f"⚠️ The cursor is at {describe_position(*actual, mons=mons)}, but the click was NOT "
                        f"delivered{_input_failed_hint()}.")
            return (f"✅ {verb} with the {click_button} button at {describe_position(*actual, mons=mons)}; "
                    f"{screen_summary()}.")

        if action == "drag":
            if x is None or y is None or to_x is None or to_y is None:
                raise MouseError("drag needs x, y (start) and to_x, to_y (end).")
            start_px, start_py = to_pixels(x, y, space, monitor=monitor, mons=mons)
            end_px, end_py = to_pixels(to_x, to_y, space, monitor=monitor, mons=mons)
            actual, reached = _move_pixel(start_px, start_py)
            if not reached:
                return (f"⚠️ The cursor did not reach the drag start ({start_px},{start_py}) px (it is at "
                        f"{describe_position(*actual, mons=mons)}){_input_failed_hint()} — nothing was dragged.")
            try:
                duration = max(0.0, min(10.0, float(duration_ms or 0) / 1000.0))
            except (TypeError, ValueError):
                duration = 0.35
            steps = max(8, min(48, int(duration * 40) or 8))
            if not _send_button(button, True):
                return (f"⚠️ The cursor is at the drag start ({start_px},{start_py}) px, but Windows refused to "
                        f"press the {button} button{_input_failed_hint()} — nothing was dragged.")
            release_ok = True
            try:
                _sleep(0.05)
                for step in range(1, steps + 1):
                    ix = int(round(start_px + (end_px - start_px) * step / steps))
                    iy = int(round(start_py + (end_py - start_py) * step / steps))
                    _send_move_absolute(ix, iy)
                    if duration > 0:
                        _sleep(duration / steps)
                actual = _get_cursor_pos()
                if not _near(actual, (end_px, end_py), tolerance=2):
                    actual, _reached = _move_pixel(end_px, end_py)
            finally:
                release_ok = _send_button(button, False)
            if not _near(actual, (end_px, end_py), tolerance=2):
                return (f"⚠️ Dragged from {describe_position(start_px, start_py, mons=mons)} and the button was "
                        f"released, but the cursor ended at {describe_position(*actual, mons=mons)} instead of "
                        f"({end_px},{end_py}) px. Check the screen.")
            if not release_ok:
                return (f"⚠️ Dragged to {describe_position(*actual, mons=mons)}, but Windows refused to release "
                        f"the {button} button{_input_failed_hint()} — press Esc or click once if the button seems "
                        f"stuck.")
            return (f"✅ Dragged with the {button} button from {describe_position(start_px, start_py, mons=mons)} "
                    f"to {describe_position(*actual, mons=mons)}; {screen_summary()}.")

        if action == "scroll":
            try:
                notches = int(clicks) if clicks not in (None, "") else 3
            except (TypeError, ValueError):
                raise MouseError("clicks must be a whole number: positive scrolls up, negative scrolls down.")
            if notches == 0:
                raise MouseError("clicks must not be 0 (positive = up, negative = down).")
            actual = _get_cursor_pos()
            if x is not None and y is not None:
                requested, actual, reached = _move_or_warn(x, y, space, monitor, mons)
                if not reached:
                    return (f"⚠️ The cursor did not reach ({requested[0]},{requested[1]}) px (it is at "
                            f"{describe_position(*actual, mons=mons)}){_input_failed_hint()} — nothing was scrolled.")
                _sleep(0.03)
            parts = max(1, min(6, abs(notches)))
            sign = 1 if notches > 0 else -1
            base, extra = divmod(abs(notches), parts)
            sent = 0
            for index in range(parts):
                if _send_wheel(sign * (base + (1 if index < extra else 0))):
                    sent += 1
                if parts > 1:
                    _sleep(0.02)
            direction = "up" if notches > 0 else "down"
            if sent == 0:
                return (f"⚠️ The cursor is at {describe_position(*actual, mons=mons)}, but nothing was scrolled"
                        f"{_input_failed_hint()}.")
            if sent < parts:
                return (f"⚠️ Scrolled {direction} only partially ({sent} of {parts} wheel events) at "
                        f"{describe_position(*actual, mons=mons)}{_input_failed_hint()}.")
            return (f"✅ Scrolled {direction} {abs(notches)} notch(es) at {describe_position(*actual, mons=mons)}; "
                    f"{screen_summary()}.")

    raise MouseError(f"action must be one of: {', '.join(ACTIONS)} (got {action!r}).")


def _frame_result_note(space, text: str) -> str:
    """When the call used space='frame', say which picture rectangle it was mapped through (self-check)."""
    try:
        if _space_name(space) != "frame" or not str(text or "").lstrip().startswith(("✅", "⚠️")):
            return ""
    except MouseError:
        return ""
    frame = last_frame_rect()
    if frame is None:
        return ""
    return (f"\n(space='frame' mapped through the picture that covered desktop pixels "
            f"({frame.left},{frame.top})-({frame.right},{frame.bottom}), {frame.width}x{frame.height} px; "
            f"the newest picture replaces it.)")


def mouse_control(action: str = "move", x=None, y=None, to_x=None, to_y=None, space: str = "percent",
                  button: str = "left", clicks=None, duration_ms=350, monitor=None) -> str:
    """The `mouse_control` tool (adds the out-of-grid hint and the frame-mapping echo to the result)."""
    text = _mouse_control_impl(action, x, y, to_x, to_y, space, button, clicks, duration_ms, monitor)
    return text + _grid_note(action, x, y, to_x, to_y, space) + _frame_result_note(space, text)


def run(args: dict | None) -> str:
    """Runs the tool from a raw argument dict: tool problems come back as ❌ text, never as exceptions."""
    args = args if isinstance(args, dict) else {}
    try:
        return mouse_control(
            action=args.get("action", "move"), x=args.get("x"), y=args.get("y"),
            to_x=args.get("to_x"), to_y=args.get("to_y"), space=args.get("space", "percent"),
            button=args.get("button", "left"), clicks=args.get("clicks"),
            duration_ms=args.get("duration_ms", 350), monitor=args.get("monitor"))
    except MouseError as exc:
        return f"❌ {exc}"
    except Exception as exc:
        return f"❌ mouse_control: {exc}"


# Set DPI awareness as early as possible when this module is imported by the agent.
try:
    ensure_dpi_awareness()
except Exception:
    pass
