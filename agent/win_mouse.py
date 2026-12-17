"""win_mouse.py — the real mouse cursor for Pixie (move, click, drag, scroll) on Windows.

Why this module exists and why the cursor used to land in the wrong place:
  * the screen picture Pixie sees (mss) is in PHYSICAL pixels of the primary monitor (3840x2160 on a 4K
    display at 150 %), while a DPI-unaware process gets virtualised coordinates from GetSystemMetrics /
    SetCursorPos (2560x1440) — a pixel coordinate taken from the picture then lands somewhere else;
  * multi-monitor desktops have a negative origin (a monitor left of the primary);
  * the video frame is downscaled, so model coordinates are not screen pixels at all.

So `mouse_control` works in a scale-free coordinate system by default: **0..1000 relative to the primary
screen** (the screen shown in the video): (0,0) = top-left corner, (500,500) = centre, (1000,1000) =
bottom-right. `space="pixels"` accepts real desktop pixels (as GetCursorPos returns them) when a tool gives
exact ones. Every move is closed-loop: SendInput absolute (virtual desktop normalised, physical pixels after
DPI awareness), then GetCursorPos is read back and a mismatch is corrected with SetCursorPos / a second pass;
the tool result always reports where the cursor really is.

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
MONITORINFOF_PRIMARY = 1

SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79

_BUTTONS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}
SPACES = ("percent", "pixels")
ACTIONS = ("move", "click", "double_click", "right_click", "middle_click", "drag", "scroll", "position")


class MouseError(Exception):
    """A misuse the model can fix (bad coordinates, unknown action) — returned as ❌ text."""


def _win32():
    return ctypes.windll.user32


_PROTOTYPES_READY = False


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
    except Exception:
        pass
    _PROTOTYPES_READY = True


def ensure_dpi_awareness() -> bool:
    """Per-monitor-v2 DPI awareness (falls back to system aware): physical pixels everywhere.

    Called by the agent before any window is created; harmless when Windows already set it.
    """
    _prototypes()
    try:
        user32 = _win32()
        fn = getattr(user32, "SetProcessDpiAwarenessContext", None)
        if fn is not None:
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = wintypes.BOOL
            if fn(ctypes.c_void_p(-4)):        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
                return True
    except Exception:
        pass
    try:
        if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:      # PROCESS_SYSTEM_DPI_AWARE
            return True
    except Exception:
        pass
    try:
        return bool(_win32().SetProcessDPIAware())
    except Exception:
        return False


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


def primary_rect() -> Rect:
    """The primary monitor in physical pixels (this is the screen Pixie's video shows)."""
    _prototypes()
    try:
        user32 = _win32()
        hmon = user32.MonitorFromPoint(wintypes.POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            rc = info.rcMonitor
            width, height = rc.right - rc.left, rc.bottom - rc.top
            if width > 0 and height > 0:
                return Rect(int(rc.left), int(rc.top), int(width), int(height))
    except Exception:
        pass
    try:
        user32 = _win32()
        return Rect(0, 0, int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1)))
    except Exception:
        return Rect(0, 0, 1920, 1080)


def virtual_rect() -> Rect:
    """The whole multi-monitor desktop in pixels (the origin can be negative)."""
    _prototypes()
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
    """One line about the display geometry (also used in system_info and every mouse result)."""
    p, v = primary_rect(), virtual_rect()
    text = f"primary screen {p.width}x{p.height} at ({p.left},{p.top})"
    if (v.left, v.top, v.width, v.height) != (p.left, p.top, p.width, p.height):
        text += f", virtual desktop {v.width}x{v.height} from ({v.left},{v.top})"
    return text


def _percent_to_axis(value, start: int, size: int) -> int:
    value = float(value)
    value = max(0.0, min(1000.0, value))
    return start + int(round(value / 1000.0 * (size - 1)))


def _axis_to_percent(value: int, start: int, size: int) -> int:
    if size <= 1:
        return 0
    return int(round(max(0, min(size - 1, value - start)) * 1000.0 / (size - 1)))


def to_pixels(x, y, space: str = "percent", primary: Rect | None = None,
              virtual: Rect | None = None) -> tuple[int, int]:
    """Model coordinates → desktop pixels.

    space="percent": 0..1000 relative to the primary screen (0,0 top-left, 500,500 centre, 1000,1000 bottom-right).
    space="pixels":  real desktop pixels (GetCursorPos coordinates; negative on a monitor left of the primary).
    """
    if x is None or y is None:
        raise MouseError("x and y are required (use action=position to read the current cursor position).")
    try:
        fx, fy = float(x), float(y)
    except (TypeError, ValueError):
        raise MouseError("x and y must be numbers.")
    space = str(space or "percent").strip().lower()
    if space not in SPACES:
        raise MouseError(f"space must be one of: {', '.join(SPACES)} (got {space!r}).")
    p = primary or primary_rect()
    v = virtual or virtual_rect()
    if space == "percent":
        px = _percent_to_axis(fx, p.left, p.width)
        py = _percent_to_axis(fy, p.top, p.height)
    else:
        px, py = int(round(fx)), int(round(fy))
    px = max(v.left, min(v.right, px))
    py = max(v.top, min(v.bottom, py))
    return px, py


def pixels_to_percent(px: int, py: int, primary: Rect | None = None) -> tuple[int, int]:
    """Desktop pixels → the 0..1000 primary-screen grid (for readable tool results)."""
    p = primary or primary_rect()
    return _axis_to_percent(int(px), p.left, p.width), _axis_to_percent(int(py), p.top, p.height)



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
    _prototypes()
    try:
        return bool(_win32().SetCursorPos(int(px), int(py)))
    except Exception:
        return False


def _send(payload: dict) -> bool:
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
        return _win32().SendInput(1, ctypes.byref(event), ctypes.sizeof(_INPUT)) == 1
    except Exception:
        return False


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



# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------

def _pos_text(px: int, py: int) -> str:
    pct = pixels_to_percent(px, py)
    return f"({px},{py}) px = ({pct[0]},{pct[1]}) of 1000"


def _near(actual: tuple[int, int], target: tuple[int, int], tolerance: int = 1) -> bool:
    return abs(int(actual[0]) - int(target[0])) <= tolerance and abs(int(actual[1]) - int(target[1])) <= tolerance


def _move_pixel(px: int, py: int) -> tuple[tuple[int, int], bool]:
    """Moves the cursor to pixel (px, py) and verifies it really got there (closed loop).

    SendInput with absolute coordinates over the virtual desktop is the primary path; SetCursorPos is the
    fallback; both are checked with GetCursorPos, so a DPI/coordinate mismatch is caught instead of silently
    dropping the cursor in the wrong place.
    """
    v = virtual_rect()
    px = max(v.left, min(v.right, int(px)))
    py = max(v.top, min(v.bottom, int(py)))
    target = (px, py)
    actual = _get_cursor_pos()
    if _near(actual, target):
        return actual, True
    for _attempt in range(3):
        _send_move_absolute(px, py)
        time.sleep(0.012)
        actual = _get_cursor_pos()
        if _near(actual, target):
            return actual, True
        if _set_cursor_pos(px, py):
            time.sleep(0.012)
            actual = _get_cursor_pos()
            if _near(actual, target):
                return actual, True
    return actual, False


def _click(button: str, count: int = 1) -> None:
    for index in range(max(1, count)):
        _send_button(button, True)
        time.sleep(0.03)
        _send_button(button, False)
        if index + 1 < count:
            time.sleep(0.08)


def _move_or_warn(x, y, space: str) -> tuple[tuple[int, int], tuple[int, int], bool]:
    """(requested, actual, reached) — the cursor is moved to the given coordinates."""
    px, py = to_pixels(x, y, space)
    actual, reached = _move_pixel(px, py)
    return (px, py), actual, reached


def mouse_control(action: str = "move", x=None, y=None, to_x=None, to_y=None, space: str = "percent",
                  button: str = "left", clicks=None, duration_ms=350) -> str:
    """The `mouse_control` tool: move / click / double_click / right_click / middle_click / drag / scroll / position."""
    action = str(action or "move").strip().lower()
    space = str(space or "percent").strip().lower()
    button = str(button or "left").strip().lower()
    if button not in _BUTTONS:
        raise MouseError(f"button must be one of: {', '.join(_BUTTONS)} (got {button!r}).")

    if action == "position":
        actual = _get_cursor_pos()
        return f"✅ Cursor is at {_pos_text(*actual)}; {screen_summary()}."

    if action == "move":
        requested, actual, reached = _move_or_warn(x, y, space)
        if reached:
            return f"✅ Moved the mouse to {_pos_text(*actual)}; {screen_summary()}."
        return (f"⚠️ Asked Windows to move to ({requested[0]},{requested[1]}) px, but the cursor is at "
                f"{_pos_text(*actual)}; {screen_summary()}. Do not click blindly: check the screen again.")

    if action in ("click", "double_click", "right_click", "middle_click"):
        click_button = {"right_click": "right", "middle_click": "middle"}.get(action, button)
        count = 2 if action == "double_click" else 1
        actual = _get_cursor_pos()
        if x is not None and y is not None:
            requested, actual, reached = _move_or_warn(x, y, space)
            if not reached:
                return (f"⚠️ The cursor did not reach ({requested[0]},{requested[1]}) px (it is at "
                        f"{_pos_text(*actual)}) — the click was NOT sent. Check the screen and try again.")
            time.sleep(0.03)
        _click(click_button, count)
        verb = "Double-clicked" if count == 2 else "Clicked"
        return f"✅ {verb} with the {click_button} button at {_pos_text(*actual)}; {screen_summary()}."


    if action == "drag":
        if x is None or y is None or to_x is None or to_y is None:
            raise MouseError("drag needs x, y (start) and to_x, to_y (end).")
        start_px, start_py = to_pixels(x, y, space)
        end_px, end_py = to_pixels(to_x, to_y, space)
        actual, reached = _move_pixel(start_px, start_py)
        if not reached:
            return (f"⚠️ The cursor did not reach the drag start ({start_px},{start_py}) px (it is at "
                    f"{_pos_text(*actual)}) — nothing was dragged.")
        try:
            duration = max(0.0, min(10.0, float(duration_ms or 0) / 1000.0))
        except (TypeError, ValueError):
            duration = 0.35
        steps = max(8, min(48, int(duration * 40) or 8))
        _send_button(button, True)
        try:
            time.sleep(0.05)
            for step in range(1, steps + 1):
                ix = int(round(start_px + (end_px - start_px) * step / steps))
                iy = int(round(start_py + (end_py - start_py) * step / steps))
                _send_move_absolute(ix, iy)
                if duration > 0:
                    time.sleep(duration / steps)
            actual = _get_cursor_pos()
            if not _near(actual, (end_px, end_py), tolerance=2):
                actual, _reached = _move_pixel(end_px, end_py)
        finally:
            _send_button(button, False)
        return (f"✅ Dragged with the {button} button from {_pos_text(start_px, start_py)} to "
                f"{_pos_text(*actual)}; {screen_summary()}.")

    if action == "scroll":
        try:
            notches = int(clicks) if clicks not in (None, "") else 3
        except (TypeError, ValueError):
            raise MouseError("clicks must be a whole number: positive scrolls up, negative scrolls down.")
        if notches == 0:
            raise MouseError("clicks must not be 0 (positive = up, negative = down).")
        actual = _get_cursor_pos()
        if x is not None and y is not None:
            requested, actual, reached = _move_or_warn(x, y, space)
            if not reached:
                return (f"⚠️ The cursor did not reach ({requested[0]},{requested[1]}) px (it is at "
                        f"{_pos_text(*actual)}) — nothing was scrolled.")
            time.sleep(0.03)
        parts = max(1, min(6, abs(notches)))
        sign = 1 if notches > 0 else -1
        base, extra = divmod(abs(notches), parts)
        for index in range(parts):
            _send_wheel(sign * (base + (1 if index < extra else 0)))
            if parts > 1:
                time.sleep(0.02)
        direction = "up" if notches > 0 else "down"
        return (f"✅ Scrolled {direction} {abs(notches)} notch(es) at {_pos_text(*actual)}; "
                f"{screen_summary()}.")

    raise MouseError(f"action must be one of: {', '.join(ACTIONS)} (got {action!r}).")


def run(args: dict | None) -> str:
    """Runs the tool from a raw argument dict: tool problems come back as ❌ text, never as exceptions."""
    args = args if isinstance(args, dict) else {}
    try:
        return mouse_control(
            action=args.get("action", "move"), x=args.get("x"), y=args.get("y"),
            to_x=args.get("to_x"), to_y=args.get("to_y"), space=args.get("space", "percent"),
            button=args.get("button", "left"), clicks=args.get("clicks"),
            duration_ms=args.get("duration_ms", 350))
    except MouseError as exc:
        return f"❌ {exc}"
    except Exception as exc:
        return f"❌ mouse_control: {exc}"


# Set DPI awareness as early as possible when this module is imported by the agent.
try:
    ensure_dpi_awareness()
except Exception:
    pass

