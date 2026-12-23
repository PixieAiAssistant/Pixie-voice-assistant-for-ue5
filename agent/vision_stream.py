"""vision_stream.py — Pixie's sight: a steady screen stream, one frame every 3 seconds.

Pixie sees the primary screen through the Live API's realtime video channel. One JPEG of the primary
display (physical pixels, downscaled to <= 1280x720) is pushed every FRAME_INTERVAL_S seconds — 3 s by
default, about 0.33 FPS, well under the API's 1 FPS video cap. That is the whole vision system: no tools
to call, no on-demand frames and no mouse control — just a predictable picture of what the user sees, a
few seconds old.

The interval comes from `vision_frame_interval_s` in config.json (clamped to 1..30 s).
"""

from __future__ import annotations

import io
import time

import win_display as wd

FRAME_INTERVAL_S = 3.0
MIN_INTERVAL_S = 1.0
MAX_INTERVAL_S = 30.0
MAX_WIDTH = 1280
MAX_HEIGHT = 720
JPEG_QUALITY = 45


def frame_interval(config: dict | None = None) -> float:
    """Seconds between streamed frames: vision_frame_interval_s clamped to 1..30 s (default 3 s)."""
    raw = (config or {}).get("vision_frame_interval_s", FRAME_INTERVAL_S)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return FRAME_INTERVAL_S
    if value != value:  # NaN
        return FRAME_INTERVAL_S
    return max(MIN_INTERVAL_S, min(MAX_INTERVAL_S, value))


def grab_primary_jpeg(max_width: int = MAX_WIDTH, max_height: int = MAX_HEIGHT,
                      quality: int = JPEG_QUALITY) -> bytes:
    """One JPEG of the primary screen: physical pixels (DPI-aware), downscaled to fit max_width x max_height."""
    import mss
    from PIL import Image
    import screen_privacy
    with wd._dpi_scope():
        with mss.mss() as sct:
            monitor = wd.pick_video_monitor(sct.monitors[1:]) or sct.monitors[1]
            shot = sct.grab(monitor)
            image = Image.frombytes("RGB", shot.size, shot.rgb)
            screen_privacy.redact(image, (monitor["left"], monitor["top"]))     # password managers never leave the PC
    image.thumbnail((int(max_width), int(max_height)), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=int(quality))
    return buffer.getvalue()


class ScreenStream:
    """Stream state: the frame interval, counters and the grabber (patchable in unit tests)."""

    def __init__(self, grabber=None, clock=None, config=None):
        self._grabber = grabber or grab_primary_jpeg
        self._clock = clock or time.monotonic
        self.interval = FRAME_INTERVAL_S
        self.frames = 0
        self.failed = 0
        self.last_error = ""
        self.configure(config)

    def configure(self, config: dict | None) -> None:
        self.interval = frame_interval(config)

    def reset_session(self) -> None:
        self.frames = 0
        self.failed = 0
        self.last_error = ""

    def capture(self) -> bytes:
        """One frame as JPEG bytes; b'' when the capture failed (the reason lands in status())."""
        try:
            data = self._grabber()
            if data:
                self.frames += 1
                self.last_error = ""
                return bytes(data)
            self.last_error = "the capture returned no data"
        except Exception as exc:
            self.last_error = str(exc)
        self.failed += 1
        return b""

    def next_wait(self, elapsed: float = 0.0) -> float:
        """Seconds to sleep before the next frame so the cadence stays at the configured interval."""
        return max(0.05, float(self.interval) - max(0.0, float(elapsed)))

    def status(self) -> str:
        text = f"screen stream: 1 frame every {self.interval:g} s ({1.0 / self.interval:.2f} FPS), frames: {self.frames}"
        if self.failed:
            text += f", failed captures: {self.failed}"
        if self.last_error:
            text += f" ({self.last_error})"
        return text


SERVICE = ScreenStream()


def summarize_usage(usage_metadata) -> dict:
    """prompt / response / total tokens from a Live API usage_metadata object or dict."""
    def _get(name: str) -> int:
        if isinstance(usage_metadata, dict):
            value = usage_metadata.get(name)
        else:
            value = getattr(usage_metadata, name, 0)
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0
    return {"prompt": _get("prompt_token_count"), "response": _get("response_token_count"),
            "total": _get("total_token_count")}
