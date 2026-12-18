"""vision_stream.py — on-demand vision for Pixie (Gemini Live).

Why on-demand instead of a constant screen stream:
  * the Live API hard-caps streamed video at JPEG <= 1 FPS (BidiGenerateContent spec) and every frame stays in
    the 131k-token context: even 0.2 FPS audio+video fills the window in ~30 min, 1 FPS in ~10 min;
  * free-tier keys have per-project TPM / concurrent-session limits, so frames go to the model only when a
    task really needs them.

How frames reach the model:
  * the user NEVER has to ask Pixie to look: at the start of a request after a pause the agent attaches one
    situational frame automatically (vision_turn_frame), so she already sees the current screen;
  * see_screen(action="look") — the model looks by itself whenever a request is about anything visible or
    unclear: capture the screen (or a region) and attach it to the model's view; main.py pushes the JPEG
    through the realtime video channel BEFORE the tool response (live-verified; a
    send_client_content(turn_complete=False) image is ignored by the server while a tool_call is open);
  * after every successful GUI action (mouse_control / window_control / open_app / focus_window / type_text /
    press_key / ...) a fresh frame is attached automatically (vision_auto_frame; cropped around the last click
    or the active window) so the model sees the result in the same turn without asking;
  * see_screen(action="watch", fps, seconds) — an optional short burst at up to 1 FPS (animations, drags);
  * vision_background_fps (default 0 = off) keeps a continuous stream for anyone who wants it.

Live-measured on gemini-4-live (Dec 2026): one 1280x720 still ~= 1100 image tokens; a streamed frame with
session media_resolution LOW ~= 45-70 tokens (165 at the default resolution); audio input 25 tokens/s.
Pure standard library at import (PIL/mss are imported only when a real screen grab happens).
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass

import win_mouse

API_MAX_FPS = 1.0              # BidiGenerateContent spec: images/video JPEG <= 1 FPS
CONTEXT_LIMIT = 131072         # gemini-4-live input token limit
STREAM_FRAME_TOKENS = 70       # measured ~45-70 tokens per frame with media_resolution LOW
STILL_TOKENS_FULL = 1120       # measured ~1100 for a 1280x720 image
_PIXELS_PER_TOKEN = 840.0      # 1280 * 720 / 1100

REGIONS = ("screen", "monitor", "active_window", "around_last_click", "around_cursor", "rect")
_REGION_ALIASES = {
    "screen": "screen", "full": "screen", "primary": "screen",
    "monitor": "monitor", "display": "monitor",
    "active_window": "active_window", "window": "active_window", "foreground": "active_window",
    "around_last_click": "around_last_click", "last_click": "around_last_click", "click": "around_last_click",
    "around_cursor": "around_cursor", "cursor": "around_cursor",
    "rect": "rect", "region": "rect", "area": "rect",
}

# Tools whose successful result changes the screen: a fresh frame is attached automatically after them.
GUI_TOOLS = frozenset({
    "mouse_control", "window_control", "open_app", "open_url", "focus_window", "type_text", "press_key",
    "show_desktop", "minimize_current_window", "close_current_window", "close_window_by_name",
    "ue_open_asset", "ue_play", "ue_play_in_editor",
})


# ---------------------------------------------------------------------------
# Display geometry (patchable in tests)
# ---------------------------------------------------------------------------

def _monitors():
    return win_mouse.monitors()


def _primary():
    return win_mouse.primary_rect()


def _virtual():
    return win_mouse.virtual_rect()


def _cursor() -> tuple[int, int]:
    return win_mouse._get_cursor_pos()


def _foreground_rect():
    """(Rect, pid) of the foreground window, or None. Explicit 64-bit prototypes (HWND is a pointer).

    Runs inside win_mouse._dpi_scope(): GetWindowRect then returns PHYSICAL pixels like the mouse and the
    screenshots, even if the process DPI awareness could not be applied at startup (mixed-DPI desktops)."""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL
        with win_mouse._dpi_scope():
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return None
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return None
            width = int(rect.right - rect.left)
            height = int(rect.bottom - rect.top)
        if width <= 0 or height <= 0:
            return None
        return win_mouse.Rect(int(rect.left), int(rect.top), width, height), int(pid.value)
    except Exception:
        return None



def _intersect(rect: win_mouse.Rect, bounds: win_mouse.Rect):
    left = max(rect.left, bounds.left)
    top = max(rect.top, bounds.top)
    right = min(rect.right, bounds.right)
    bottom = min(rect.bottom, bounds.bottom)
    if right < left or bottom < top:
        return None
    return win_mouse.Rect(int(left), int(top), int(right - left + 1), int(bottom - top + 1))


def _usable_window_rect(fg_rect: win_mouse.Rect, pid: int):
    """The foreground window cropped to the desktop, or None when it is unusable (tiny / Pixie's own)."""
    try:
        if pid == os.getpid():
            return None
        inter = _intersect(fg_rect, _virtual())
        if inter is None:
            return None
        primary = _primary()
        if inter.width * inter.height < 0.02 * primary.width * primary.height:
            return None
        return inter
    except Exception:
        return None


def _around_point(px: int, py: int, frac: float, max_edge: int = 1280):
    """A crop of ~frac of its monitor centred on (px, py), clamped inside that monitor.

    The long edge is capped at `max_edge` (1280 px): on a 4K / 8K screen a 45 % crop would otherwise be
    downscaled before the model sees it (1.35-3 screen pixels per picture pixel). Capped, the picture around the
    point stays 1:1 with the screen — small UI details and the grid labels stay readable."""
    mons = _monitors()
    mon = win_mouse.monitor_at(px, py, mons) or (mons[0] if mons else None)
    base = mon.rect if mon is not None else _primary()
    width = max(320, int(round(base.width * frac)))
    height = max(180, int(round(base.height * frac)))
    width = min(width, base.width)
    height = min(height, base.height)
    cap = int(max_edge or 0)
    longest = max(width, height)
    if cap > 0 and longest > cap:
        scale = cap / float(longest)
        width = max(320, min(base.width, int(round(width * scale))))
        height = max(180, min(base.height, int(round(height * scale))))
    left = max(base.left, min(base.right - width + 1, int(px) - width // 2))
    top = max(base.top, min(base.bottom - height + 1, int(py) - height // 2))
    rect = win_mouse.Rect(int(left), int(top), int(width), int(height))
    label = "primary screen" if (mon is None or mon.primary) else f"monitor {mon.index}"
    desc = f"a {width}x{height} crop centred on ({int(px)},{int(py)}) of the {label}"
    return rect, desc


def resolve_region(region: str = "screen", monitor=None, x=None, y=None, w=None, h=None,
                   space: str = "percent", last_click=None, frac: float = 0.45):
    """Region name + optional rect → (win_mouse.Rect, short human description)."""
    raw = str(region or "screen").strip().lower()
    key = _REGION_ALIASES.get(raw, raw)
    if key not in REGIONS:
        raise ValueError(f"region must be one of: {', '.join(REGIONS)} (got {raw!r}).")
    primary = _primary()

    if key == "screen":
        return primary, f"the full primary screen ({primary.width}x{primary.height})"

    if key == "monitor":
        mons = _monitors()
        if monitor in (None, ""):
            index, base = 1, primary
        else:
            try:
                index = int(monitor)
            except (TypeError, ValueError):
                raise ValueError(f"monitor must be a whole number (got {monitor!r}).")
            if not 1 <= index <= len(mons):
                raise ValueError(f"monitor must be between 1 and {len(mons)} "
                                 f"(mouse_control action='screens' lists them).")
            base = mons[index - 1].rect
        return base, f"monitor {index} ({base.width}x{base.height} at ({base.left},{base.top}))"

    if key == "active_window":
        fg = _foreground_rect()
        if fg is not None:
            usable = _usable_window_rect(fg[0], fg[1])
            if usable is not None:
                return usable, f"the active window ({usable.width}x{usable.height} at ({usable.left},{usable.top}))"
        return primary, f"the full primary screen ({primary.width}x{primary.height}) — no usable active window"

    if key in ("around_cursor", "around_last_click"):
        point = last_click if key == "around_last_click" else None
        if point is None:
            point = _cursor()
        return _around_point(int(point[0]), int(point[1]), float(frac or 0.45))

    for _name, value in (("x", x), ("y", y), ("w", w), ("h", h)):
        if value is None:
            raise ValueError("region='rect' needs x, y, w and h (the same coordinate space as mouse_control).")
    try:
        x0, y0, width, height = float(x), float(y), float(w), float(h)
    except (TypeError, ValueError):
        raise ValueError("rect x, y, w and h must be numbers.")
    if width <= 0 or height <= 0:
        raise ValueError("rect w and h must be positive.")
    px1, py1 = win_mouse.to_pixels(x0, y0, space)
    px2, py2 = win_mouse.to_pixels(x0 + width, y0 + height, space)
    left, right = min(px1, px2), max(px1, px2)
    top, bottom = min(py1, py2), max(py1, py2)
    virtual = _virtual()
    left, top = max(virtual.left, left), max(virtual.top, top)
    right, bottom = min(virtual.right, right), min(virtual.bottom, bottom)
    if right <= left or bottom <= top:
        raise ValueError("rect is outside the desktop.")
    rect = win_mouse.Rect(int(left), int(top), int(right - left + 1), int(bottom - top + 1))
    return rect, f"the region ({rect.width}x{rect.height} px at ({rect.left},{rect.top}))"



# ---------------------------------------------------------------------------
# Picture annotations: the coordinate grid and the cursor crosshair
# ---------------------------------------------------------------------------
# Two things were missing from every picture Pixie was shown, and both made the cursor land in the wrong place:
#   * a COORDINATE GRID — a model estimating "where is the button on a 0..1000 scale" with no ruler is tens of
#     pixels off. Thin lines every 100 units and labels 200/400/600/800 let it read a position off the picture
#     like off a ruler, in the same numbers mouse_control space='frame' takes;
#   * the CURSOR — Windows screen grabs (GDI / mss) never contain the mouse pointer, so the model literally did
#     not know where the pointer was ("it does not understand where the cursor stands even before moving it").
#     A green crosshair marks its real position: after a move the model SEES whether the cursor is on the
#     target and can correct it.
# The overlay is drawn on the picture only — the desktop is never touched.
# NOTE: the 0..1000 grid is disabled by default (OVERLAY_GRID = False) — see the note above OVERLAY_GRID.
GRID_COLOR = (0, 255, 190)
CURSOR_COLOR = (0, 255, 0)
OVERLAY_INK = (0, 0, 0)
# What goes on a picture: the crosshair at the cursor, and (optionally) the 0..1000 grid. Measured on
# gemini-4-live: the grid on the picture did not help the model read a position and made a small target
# noticeably harder to find (a zoomed window: 1-3 px error without a grid, 16-563 px with it), so the grid
# is off and the quiet cursor crosshair is on.
OVERLAY_GRID = False
OVERLAY_CURSOR = True


def _overlay_font(size: int):
    from PIL import ImageFont
    try:
        return ImageFont.load_default(size=int(size))
    except TypeError:                                     # old Pillow without a scalable default font
        return ImageFont.load_default()


def annotate_picture(img, rect, cursor=None):
    """Draws the 0..1000 grid and the cursor crosshair on a screen picture (in place).

    rect: the desktop rectangle the picture shows; cursor: mouse position in desktop pixels (None = unknown).
    Everything is drawn in the picture's OWN 0..1000 frame — exactly the numbers mouse_control space='frame'
    accepts. Returns {"cursor_inside": bool}.
    """
    from PIL import ImageDraw
    width, height = img.size
    if width < 2 or height < 2:
        return {"cursor_inside": False}
    draw = ImageDraw.Draw(img)
    line = max(1, width // 640)                            # 2 px on a 1280-wide picture
    font = _overlay_font(max(12, width // 64))             # ~20 px on a 1280-wide picture
    if OVERLAY_GRID:
        for step in range(1, 10):
            x = round(step / 10.0 * (width - 1))
            y = round(step / 10.0 * (height - 1))
            draw.line([(x, 0), (x, height - 1)], fill=GRID_COLOR, width=line)
            draw.line([(0, y), (width - 1, y)], fill=GRID_COLOR, width=line)
        for step in (2, 4, 6, 8):
            label = str(step * 100)
            x = round(step / 10.0 * (width - 1))
            y = round(step / 10.0 * (height - 1))
            draw.text((x + line + 2, 2), label, fill=GRID_COLOR, font=font, stroke_width=2,
                      stroke_fill=OVERLAY_INK)
            draw.text((2, y + 1), label, fill=GRID_COLOR, font=font, stroke_width=2, stroke_fill=OVERLAY_INK)
    inside = False
    if OVERLAY_CURSOR and cursor is not None:
        try:
            cx, cy = int(cursor[0]), int(cursor[1])
        except (TypeError, ValueError, IndexError):
            cx = cy = None
        if cx is not None and rect is not None and rect.contains(cx, cy):
            ix = round((cx - rect.left) / max(1, rect.width - 1) * (width - 1))
            iy = round((cy - rect.top) / max(1, rect.height - 1) * (height - 1))
            ix = max(0, min(width - 1, ix))
            iy = max(0, min(height - 1, iy))
            radius = max(10, width // 55)
            arm = radius + max(6, width // 100)
            draw.ellipse([ix - radius, iy - radius, ix + radius, iy + radius], outline=OVERLAY_INK, width=5)
            draw.ellipse([ix - radius, iy - radius, ix + radius, iy + radius], outline=CURSOR_COLOR, width=2)
            for start, end in (((ix - arm, iy), (ix + arm, iy)), ((ix, iy - arm), (ix, iy + arm))):
                draw.line([start, end], fill=OVERLAY_INK, width=5)
                draw.line([start, end], fill=CURSOR_COLOR, width=2)
            inside = True
    return {"cursor_inside": inside}


def grab_jpeg(rect: win_mouse.Rect, max_edge: int = 1280, quality: int = 45, overlay: bool = True,
              cursor=None):
    """Grabs rect from the real desktop and encodes it as JPEG → (bytes, (width, height)).

    The grab runs inside win_mouse._dpi_scope(): mss reads the screen with GetSystemMetrics/GDI in the
    CALLING THREAD's DPI context, so the pixels of the picture are the same physical pixels the mouse uses —
    on any monitor, resolution and Windows scaling (4K at 150 % and 1080p at 100 % in one desktop included).
    With overlay=True the picture gets the green cursor crosshair (annotate_picture; the 0..1000 grid is off
    by default — see OVERLAY_GRID)."""
    import io
    import mss
    from PIL import Image
    if overlay and cursor is None:
        try:
            cursor = win_mouse._get_cursor_pos()
        except Exception:
            cursor = None
    region = {"left": int(rect.left), "top": int(rect.top), "width": int(rect.width), "height": int(rect.height)}
    with win_mouse._dpi_scope():
        with mss.MSS() as sct:
            shot = sct.grab(region)
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    limit = int(max_edge or 0)
    if limit > 0 and (img.width > limit or img.height > limit):
        img.thumbnail((limit, limit), Image.LANCZOS)
    if overlay:
        try:
            annotate_picture(img, rect, cursor)
        except Exception:
            pass
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=int(quality))
    return buf.getvalue(), img.size


def estimate_still_tokens(width: int, height: int) -> int:
    """Rough token cost of a still image (measured: 1280x720 = ~1100 tokens)."""
    try:
        w, h = int(width), int(height)
    except (TypeError, ValueError):
        return STILL_TOKENS_FULL
    if w <= 0 or h <= 0:
        return 70
    return max(70, min(STILL_TOKENS_FULL, int(round(w * h / _PIXELS_PER_TOKEN))))


@dataclass
class Attachment:
    """A screen frame to attach to the conversation (sent before the tool response)."""
    jpeg: bytes
    caption: str
    width: int
    height: int
    region_desc: str
    tokens: int
    rect: win_mouse.Rect | None = None
    cursor: tuple[int, int] | None = None


@dataclass
class VisionConfig:
    background_fps: float = 0.0        # 0 = no continuous stream (free-tier friendly); max 1.0
    watch_max_fps: float = 1.0         # cap for see_screen watch; never above the 1 FPS API limit
    watch_max_seconds: int = 60
    auto_frame: bool = True            # attach a fresh frame after every successful GUI action
    auto_frame_settle_ms: int = 250    # wait for the UI to redraw before that frame
    auto_frame_region: str = "crop"    # crop (around click / active window) | screen | active_window | off
    click_crop_frac: float = 0.45
    jpeg_quality: int = 45
    max_edge: int = 1280
    overlay: bool = True               # draw the green cursor crosshair on every picture (the grid is off)
    context_soft_limit: float = 0.80   # above this context fill a watch/background stream slows down
    context_reduce_fps: float = 0.5
    turn_frame: bool = True            # one fresh frame when the user starts a new request after a pause
    turn_idle_s: float = 20.0          # how long the user must have been quiet to count as a new request
    turn_min_interval_s: float = 10.0  # never send an automatic turn frame more often than this

    @classmethod
    def from_config(cls, config) -> "VisionConfig":
        cfg = config if isinstance(config, dict) else {}

        def number(key, default, low, high):
            try:
                value = float(cfg.get(key, default))
            except (TypeError, ValueError):
                value = float(default)
            return max(low, min(high, value))

        def flag(key, default):
            value = cfg.get(key, default)
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "yes", "on")
            return bool(value)

        region = str(cfg.get("vision_auto_frame_region") or "crop").strip().lower()
        if region not in ("crop", "screen", "active_window", "off"):
            region = "crop"
        return cls(
            background_fps=number("vision_background_fps", 0.0, 0.0, API_MAX_FPS),
            watch_max_fps=number("vision_watch_max_fps", 1.0, 0.2, API_MAX_FPS),
            watch_max_seconds=int(number("vision_watch_max_seconds", 60, 5, 300)),
            auto_frame=flag("vision_auto_frame", True),
            auto_frame_settle_ms=int(number("vision_auto_frame_settle_ms", 250, 0, 2000)),
            auto_frame_region=region,
            click_crop_frac=number("vision_click_crop_frac", 0.45, 0.15, 1.0),
            jpeg_quality=int(number("vision_jpeg_quality", 45, 20, 90)),
            max_edge=int(number("vision_max_edge", 1280, 320, 3840)),
            overlay=flag("vision_overlay", True),
            context_soft_limit=number("vision_context_soft_limit", 0.80, 0.3, 0.98),
            context_reduce_fps=number("vision_context_reduce_fps", 0.5, 0.1, API_MAX_FPS),
            turn_frame=flag("vision_turn_frame", True),
            turn_idle_s=number("vision_turn_idle_s", 20.0, 3.0, 600.0),
            turn_min_interval_s=number("vision_turn_min_interval_s", 10.0, 2.0, 600.0),
        )



class VisionService:
    """On-demand screen vision: see_screen tool, automatic post-action frames, optional short watch stream."""

    def __init__(self, config: VisionConfig | None = None, grabber=None, clock=None):
        self.cfg = config if isinstance(config, VisionConfig) else VisionConfig()
        self._grabber = grabber or grab_jpeg
        self.clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._pending: list[Attachment] = []
        self._watch_until = 0.0
        self._watch_fps = 0.0
        self._watch_spec: dict = {"region": "screen"}
        self._last_stream_at = -1e9
        self._last_stream_jpeg: bytes | None = None
        self._last_frame_at = -1e9
        self._turn_frame_requested = False
        self._last_click: tuple[int, int] | None = None
        self._last_frame_rect: win_mouse.Rect | None = None
        self._context_tokens = 0
        self._context_limit = CONTEXT_LIMIT
        self._stills = 0
        self._still_tokens = 0
        self._stream_frames = 0

    # ------------------------------------------------------------------ lifecycle
    def configure(self, config) -> None:
        """Applies the vision_* keys of config.json (clamped to safe ranges)."""
        try:
            self.cfg = VisionConfig.from_config(config)
        except Exception:
            pass

    def reset_session(self) -> None:
        """New Live session (reconnect): forget pending frames, stop the stream, reset the counters."""
        with self._lock:
            self._pending.clear()
            self._turn_frame_requested = False
        self._watch_until = 0.0
        self._watch_fps = 0.0
        self._last_stream_at = -1e9
        self._last_stream_jpeg = None
        self._last_frame_at = -1e9
        self._context_tokens = 0
        self._stills = 0
        self._still_tokens = 0
        self._stream_frames = 0

    # ------------------------------------------------------------------ usage / context
    def note_usage(self, usage) -> None:
        """Receives usage_metadata from the Live server (prompt_token_count = current context size)."""
        try:
            if isinstance(usage, dict):
                value = usage.get("prompt_token_count") or usage.get("total_token_count")
            else:
                value = getattr(usage, "prompt_token_count", None) or getattr(usage, "total_token_count", None)
            if value:
                self._context_tokens = int(value)
        except Exception:
            pass

    def context_fill(self) -> float:
        if not self._context_limit:
            return 0.0
        return max(0.0, min(1.0, self._context_tokens / float(self._context_limit)))

    def _context_throttled(self) -> bool:
        return bool(self._context_limit > 0 and self.cfg.context_soft_limit > 0
                    and self._context_tokens >= self.cfg.context_soft_limit * self._context_limit)

    def _effective_fps(self) -> float:
        base = self._watch_fps if self._watch_until > self.clock() else self.cfg.background_fps
        fps = min(float(base or API_MAX_FPS), self.cfg.watch_max_fps, API_MAX_FPS)
        if self._context_throttled() and self.cfg.context_reduce_fps > 0:
            fps = min(fps, self.cfg.context_reduce_fps)
        return max(0.05, fps)

    def status(self) -> str:
        now = self.clock()
        if now < self._watch_until and self._watch_fps > 0:
            seconds_left = max(0, int(round(self._watch_until - now)))
            mode = f"watch stream ON (up to {self._effective_fps():g} FPS, {seconds_left} s left)"
        elif self.cfg.background_fps > 0:
            mode = f"continuous background stream at {self._effective_fps():g} FPS"
        else:
            mode = "on-demand only (no continuous stream — free-tier friendly)"
        return (f"✅ Vision: {mode}. Stills attached: {self._stills} (~{self._still_tokens} tokens); "
                f"stream frames: {self._stream_frames} (~{self._stream_frames * STREAM_FRAME_TOKENS} tokens est.); "
                f"context fill: {int(round(self.context_fill() * 100))}% of {self._context_limit} tokens. "
                f"Limits: streamed video JPEG ≤ 1 FPS; one 1280x720 still ≈ 1100 tokens; audio input 25 tokens/s.")

    # ------------------------------------------------------------------ capture helpers
    def _grab(self, rect):
        """(jpeg, size, cursor) through the configured grabber.

        The real grab_jpeg gets the overlay flag and the cursor position (it draws the green cursor crosshair
        on the picture); test grabbers keep their 3-argument signature."""
        cursor = None
        try:
            cursor = _cursor()
        except Exception:
            cursor = None
        grab = self._grabber
        if grab is grab_jpeg:
            jpeg, size = grab_jpeg(rect, self.cfg.max_edge, self.cfg.jpeg_quality,
                                   overlay=bool(self.cfg.overlay), cursor=cursor)
        else:
            jpeg, size = grab(rect, self.cfg.max_edge, self.cfg.jpeg_quality)
        return jpeg, size, cursor

    def _make_attachment(self, rect, region_desc: str, caption: str):
        jpeg, size, cursor = self._grab(rect)
        if not jpeg:
            return None
        width, height = int(size[0]), int(size[1])
        self._last_frame_at = self.clock()
        # The picture the model is about to see covers `rect` of the desktop: remember it so mouse_control
        # space='frame' can map a point read off THIS picture back to real pixels (crop, window, monitor, scale).
        self._last_frame_rect = rect if isinstance(rect, win_mouse.Rect) else win_mouse.Rect(
            int(rect.left), int(rect.top), int(rect.width), int(rect.height))
        return Attachment(jpeg=jpeg, caption=caption, width=width, height=height,
                          region_desc=region_desc, tokens=estimate_still_tokens(width, height),
                          rect=self._last_frame_rect, cursor=cursor)

    def last_frame_rect(self):
        """The desktop rectangle the last screen picture shown to the model covered (None before any picture)."""
        return self._last_frame_rect

    # ------------------------------------------------------------------ autonomous "turn" frame
    def note_user_speech(self, quiet_seconds: float, now: float | None = None) -> bool:
        """The user started a new phrase after `quiet_seconds` of silence (called by the audio loop, never by
        the model). When the pause was long enough to be a new request and no fresh frame was shown recently,
        one situational frame is requested — Pixie sees the current screen by herself, the user does not have
        to ask her to look. Returns True when a frame was requested."""
        if not self.cfg.turn_frame:
            return False
        now = self.clock() if now is None else float(now)
        if float(quiet_seconds) < self.cfg.turn_idle_s:
            return False                      # a pause mid-sentence, not a new request
        if now < self._watch_until and self._watch_fps > 0:
            return False                      # a live stream is already showing the screen
        if self.cfg.background_fps > 0:
            return False                      # the background stream already covers the screen
        if now - self._last_frame_at < self.cfg.turn_min_interval_s:
            return False                      # the model just saw a fresh frame (look / auto frame / stream)
        with self._lock:
            self._turn_frame_requested = True
        return True

    def take_turn_frame(self) -> dict | None:
        """Spec for the pending automatic turn frame (consumed once), or None.

        The ACTIVE WINDOW when there is a usable one, else the whole primary screen. Measured on the real model
        with a 4K screen: a full-screen picture (downscaled 3x) makes a small button practically unfindable
        (0/8 hits), while a readable window / crop picture is aimed at with 1-3 px accuracy — so the first
        picture of a new request is the readable one."""
        with self._lock:
            if not self._turn_frame_requested:
                return None
            self._turn_frame_requested = False
        return {"region": "active_window"}

    def _look_attachment(self, args: dict):
        rect, desc = resolve_region(
            args.get("region") or "screen", monitor=args.get("monitor"),
            x=args.get("x"), y=args.get("y"), w=args.get("w"), h=args.get("h"),
            space=args.get("space") or "percent", last_click=self._last_click,
            frac=self.cfg.click_crop_frac)
        caption = (f"FRESH SCREENSHOT captured right now: {desc}. "
                   f"This is the CURRENT screen — use it to decide what to do next.")
        return self._make_attachment(rect, desc, caption)


    # ------------------------------------------------------------------ see_screen tool
    def tool(self, args: dict | None) -> str:
        """The `see_screen` tool: look / watch / stop / status."""
        args = args if isinstance(args, dict) else {}
        action = str(args.get("action") or "look").strip().lower()
        action = {"still": "look", "screenshot": "look", "see": "look",
                  "stream": "watch", "boost": "watch", "off": "stop"}.get(action, action)
        try:
            if action == "status":
                return self.status()

            if action == "look":
                try:
                    att = self._look_attachment(args)
                except ValueError as exc:
                    return f"❌ {exc}"
                if att is None:
                    return "❌ Could not capture the screen."
                with self._lock:
                    self._pending.append(att)
                self._stills += 1
                self._still_tokens += att.tokens
                return (f"✅ Captured {att.region_desc} — {att.width}x{att.height} px, ~{att.tokens} tokens. "
                        f"The fresh frame is attached to this conversation as your latest screen view: look at "
                        f"it now and continue.")

            if action == "watch":
                fps_raw = args.get("fps")
                try:
                    fps = float(fps_raw) if fps_raw not in (None, "") else API_MAX_FPS
                except (TypeError, ValueError):
                    return f"❌ fps must be a number (got {fps_raw!r})."
                fps = max(0.2, min(self.cfg.watch_max_fps, API_MAX_FPS, fps))
                sec_raw = args.get("seconds")
                try:
                    seconds = int(sec_raw) if sec_raw not in (None, "") else 15
                except (TypeError, ValueError):
                    return f"❌ seconds must be a whole number (got {sec_raw!r})."
                seconds = max(5, min(self.cfg.watch_max_seconds, seconds))
                spec = {"region": args.get("region") or "screen", "space": args.get("space") or "percent"}
                for key in ("monitor", "x", "y", "w", "h"):
                    if args.get(key) is not None:
                        spec[key] = args.get(key)
                try:
                    resolve_region(spec["region"], monitor=spec.get("monitor"), x=spec.get("x"),
                                   y=spec.get("y"), w=spec.get("w"), h=spec.get("h"),
                                   space=spec.get("space") or "percent", last_click=self._last_click,
                                   frac=self.cfg.click_crop_frac)
                except ValueError as exc:
                    return f"❌ {exc}"
                self._watch_spec = spec
                self._watch_fps = fps
                self._watch_until = self.clock() + seconds
                self._last_stream_at = -1e9
                return (f"✅ Screen stream ON: up to {fps:g} FPS for {seconds} s (API hard limit: JPEG ≤ 1 FPS). "
                        f"Frames arrive automatically while you work; call see_screen(action='stop') to end early.")

            if action == "stop":
                self._watch_until = 0.0
                self._watch_fps = 0.0
                return ("✅ Screen stream stopped: frames are again sent only on demand "
                        "(see_screen look or automatically after actions).")

            return f"❌ action must be one of: look, watch, stop, status (got {action!r})."
        except Exception as exc:
            return f"❌ see_screen: {exc}"


    # ------------------------------------------------------------------ after a tool finished
    def collect_after_tool(self, name: str, args: dict | None, result) -> list[Attachment]:
        """Frames to attach after a tool call: stills requested by see_screen + the automatic post-action frame.

        Runs in a worker thread (main.py calls it through asyncio.to_thread); the settle delay inside
        _auto_frame gives the UI time to redraw after the action.
        """
        args = args if isinstance(args, dict) else {}
        with self._lock:
            pending = list(self._pending)
            self._pending.clear()
        attachments = list(pending)
        if name == "mouse_control":
            try:
                self._remember_click(args)
            except Exception:
                pass
        text = str(result or "").lstrip()
        mode = (self.cfg.auto_frame_region or "crop").lower()
        if self.cfg.auto_frame and name in GUI_TOOLS and text.startswith("✅") and mode != "off":
            attachments.extend(self._auto_frame(name))
        return attachments

    def _remember_click(self, args: dict) -> None:
        action = str(args.get("action") or "move").strip().lower()
        if action in ("screens", "position"):
            return
        if action == "scroll" and args.get("x") is None:
            return
        if action == "drag" and args.get("to_x") is not None and args.get("to_y") is not None:
            x, y = args.get("to_x"), args.get("to_y")
        else:
            x, y = args.get("x"), args.get("y")
        if x is None or y is None:
            try:
                self._last_click = tuple(_cursor())
            except Exception:
                pass
            return
        try:
            self._last_click = win_mouse.to_pixels(x, y, args.get("space") or "percent",
                                                   monitor=args.get("monitor"))
        except Exception:
            pass

    def _auto_frame(self, name: str) -> list[Attachment]:
        settle = max(0, int(self.cfg.auto_frame_settle_ms)) / 1000.0
        if settle:
            time.sleep(settle)
        mode = (self.cfg.auto_frame_region or "crop").lower()
        try:
            rect = desc = None
            if mode == "active_window":
                rect, desc = resolve_region("active_window")
            elif mode == "crop":
                if name == "mouse_control" and self._last_click is not None:
                    rect, desc = _around_point(int(self._last_click[0]), int(self._last_click[1]),
                                               self.cfg.click_crop_frac)
                if rect is None:
                    fg = _foreground_rect()
                    if fg is not None:
                        usable = _usable_window_rect(fg[0], fg[1])
                        if usable is not None:
                            rect, desc = usable, (f"the active window ({usable.width}x{usable.height} "
                                                  f"at ({usable.left},{usable.top}))")
                if rect is None:
                    rect, desc = resolve_region("screen")
            else:
                rect, desc = resolve_region("screen")
            caption = (f"FRESH SCREENSHOT taken right after {name}: {desc}. "
                       f"This is the CURRENT state of the screen after the action.")
            att = self._make_attachment(rect, desc, caption)
            return [att] if att else []
        except Exception:
            return []

    # ------------------------------------------------------------------ optional watch / background stream
    def stream_tick(self) -> tuple[float, dict | None]:
        """(seconds_to_wait, frame_spec_or_None): when the video loop should send the next frame."""
        now = self.clock()
        if now < self._watch_until and self._watch_fps > 0:
            interval = 1.0 / max(0.05, self._effective_fps())
            elapsed = now - self._last_stream_at
            if elapsed >= interval:
                return 0.0, dict(self._watch_spec)
            return max(0.02, interval - elapsed), None
        background = min(self.cfg.background_fps, self.cfg.watch_max_fps, API_MAX_FPS)
        if background > 0:
            fps = background
            if self._context_throttled() and self.cfg.context_reduce_fps > 0:
                fps = min(fps, self.cfg.context_reduce_fps)
            interval = 1.0 / max(0.05, fps)
            elapsed = now - self._last_stream_at
            if elapsed >= interval:
                return 0.0, {"region": "screen"}
            return max(0.05, interval - elapsed), None
        return 0.25, None

    def capture_stream(self, spec: dict | None) -> bytes:
        """JPEG for a stream frame; b'' when the frame is byte-identical to the previous one (saves tokens)."""
        spec = spec if isinstance(spec, dict) else {}
        rect, _desc = resolve_region(spec.get("region") or "screen", monitor=spec.get("monitor"),
                                     x=spec.get("x"), y=spec.get("y"), w=spec.get("w"), h=spec.get("h"),
                                     space=spec.get("space") or "percent", last_click=self._last_click,
                                     frac=self.cfg.click_crop_frac)
        jpeg, _size, _cursor_at_grab = self._grab(rect)
        if not jpeg:
            return b""
        self._last_frame_rect = rect        # the picture the model sees is this rectangle of the desktop
        if self._last_stream_jpeg is not None and jpeg == self._last_stream_jpeg:
            return b""
        self._last_stream_jpeg = jpeg
        return jpeg

    def mark_stream_sent(self, jpeg: bytes | None = None) -> None:
        self._last_stream_at = self.clock()
        self._last_frame_at = self._last_stream_at
        self._stream_frames += 1
        if jpeg is not None:
            self._last_stream_jpeg = jpeg

    def note_stream_skipped(self) -> None:
        """The frame was identical: count the slot as used so the loop does not spin."""
        self._last_stream_at = self.clock()



def attachments_note(attachments) -> str:
    """Text appended to the tool result so the model knows a fresh frame was just shown to it, WHERE on the
    desktop that picture was taken from, and HOW TO USE IT to aim: the picture's own 0..1000 frame (left/top 0,
    right/bottom 1000) is passed with mouse_control space='frame'; a green crosshair marks the mouse cursor
    (Windows screenshots never show the pointer). A downscaled full-screen picture says so — small UI is hard
    to read there, aim from a zoomed picture instead."""
    if not attachments:
        return ""
    parts = [f"{att.region_desc} ({att.width}x{att.height} px, ~{att.tokens} tokens)" for att in attachments]
    note = ("📷 Fresh screen frame(s) attached as your latest view: " + "; ".join(parts) +
            ". Treat them as the CURRENT state of the screen.\n"
            "HOW TO AIM WITH IT: a position is given with mouse_control space='frame' as 0..1000 INSIDE THIS "
            "PICTURE (x = 0 left edge … 1000 right edge, y = 0 top edge … 1000 bottom edge — read the target's "
            "place in the picture you see; the tool converts it to real screen pixels). A green CROSSHAIR with "
            "a circle marks the mouse cursor's CURRENT position — Windows screenshots never include the "
            "pointer, so the crosshair is the pointer (it is drawn on the picture, not part of the app).")
    try:
        primary, mons = _primary(), _monitors()
    except Exception:
        primary, mons = None, None
    seen = set()
    for att in attachments:
        rect = getattr(att, "rect", None)
        if rect is None:
            continue
        key = (rect.left, rect.top, rect.width, rect.height)
        if key in seen:
            continue
        seen.add(key)
        try:
            text = win_mouse.frame_note(rect, primary=primary, mons=mons)
        except Exception:
            text = ""
        if text:
            note += "\n" + text
        try:
            scale = float(rect.width) / max(1, int(att.width))
            if scale >= 1.5:
                note += (f" The picture is DOWNSCALED: 1 picture pixel = {scale:.1f} screen pixels, so small "
                         f"text and small buttons are hard to locate on it — for a small target take a zoomed "
                         f"look first (see_screen look region='active_window', 'around_cursor' or 'rect' around "
                         f"the target) and aim from that picture.")
        except Exception:
            pass
        cursor = getattr(att, "cursor", None)
        if cursor is not None:
            try:
                cx, cy = int(cursor[0]), int(cursor[1])
                if rect.contains(cx, cy):
                    fx, fy = win_mouse.pixels_to_percent(cx, cy, rect)
                    note += (f" The green crosshair (the mouse cursor) is at ({fx},{fy}) of 0..1000 in this "
                             f"picture.")
                else:
                    note += (f" The mouse cursor is OUTSIDE this picture (it is at desktop pixels ({cx},{cy})): "
                             f"move it into view, or look wider with see_screen.")
            except Exception:
                pass
    return note


def summarize_usage(usage) -> dict:
    """Small helper for logging: prompt/response/total counts of a Live usage_metadata object."""
    try:
        return {
            "prompt": int(getattr(usage, "prompt_token_count", 0) or 0),
            "response": int(getattr(usage, "response_token_count", 0) or 0),
            "total": int(getattr(usage, "total_token_count", 0) or 0),
        }
    except Exception:
        return {}


SERVICE = VisionService()


def _registered_frame_rect():
    """Getter registered in win_mouse: space='frame' maps 0..1000 inside the last picture shown to the model."""
    return SERVICE.last_frame_rect()


try:
    win_mouse.set_frame_provider(_registered_frame_rect)
except Exception:
    pass
