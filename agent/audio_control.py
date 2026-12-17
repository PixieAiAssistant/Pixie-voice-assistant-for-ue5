"""audio_control.py: Pixie's volume and microphone mute.

Shared state for the agent's three threads:
  * the asyncio loop (main.py): playback multiplies the sound by the volume; while muted,
    the microphone input sends silence to Gemini;
  * the floating panel (control_pill.py, its own Tk thread) reads and changes the state;
  * global hotkeys (hotkeys.py, its own thread).

Volume is applied to the sound itself, not to the Windows mixer, so it works on any
output device (Sonar, Voicemeeter, exclusive drivers).
"""

from __future__ import annotations

import array
import threading
import time

from config_loader import load_config, update_config

try:  # stdlib up to and including Python 3.12 (the build uses 3.11); fast C code
    import audioop as _audioop  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - Python 3.13+
    _audioop = None

_LOCK = threading.Lock()

DEFAULT_MUTE_HOTKEY = "ctrl+alt+m"
DEFAULT_PANEL_HOTKEY = "ctrl+alt+p"
DEFAULT_UNDO_HOTKEY = "ctrl+alt+z"
DEFAULT_BRAIN_HOTKEY = "ctrl+alt+b"     # the second-brain window (brain_console.py)


def _clamp_volume(value) -> int:
    try:
        return max(0, min(100, int(round(float(value)))))
    except (TypeError, ValueError):
        return 100


_cfg = load_config()
_state = {
    "volume": _clamp_volume(_cfg.get("pixie_volume", 60)),   # 0..100 %
    "output_muted": False,                                    # quick "speaker off" on the panel
    "mic_muted": False,                                       # always on at startup
    "connected": False,
    "mic_level": 0.0,                                         # 0..1 for the panel animation
    "speaking_until": 0.0,                                    # until when Pixie's voice is playing
    "panel_visible": bool(_cfg.get("show_control_panel", True)),
    "changed": time.monotonic(),
}
del _cfg


def _touch() -> None:
    _state["changed"] = time.monotonic()


def snapshot() -> dict:
    with _LOCK:
        return dict(_state)


# ---------------- volume ----------------

def volume() -> int:
    return _state["volume"]


def set_volume(value, persist: bool = True) -> int:
    v = _clamp_volume(value)
    with _LOCK:
        _state["volume"] = v
        if v > 0:
            _state["output_muted"] = False
        _touch()
    if persist:
        save_volume()
    return v


def change_volume(delta: int) -> int:
    return set_volume(volume() + delta)


def save_volume() -> None:
    try:
        update_config(pixie_volume=_state["volume"])
    except Exception:
        pass


def toggle_output_mute() -> bool:
    with _LOCK:
        _state["output_muted"] = not _state["output_muted"]
        _touch()
        return _state["output_muted"]


def effective_gain() -> float:
    if _state["output_muted"]:
        return 0.0
    return _state["volume"] / 100.0


def apply_volume(pcm16: bytes) -> bytes:
    """Multiplies mono PCM16 by the volume (saturating, no overflow)."""
    gain = effective_gain()
    if gain >= 0.999:
        return pcm16
    if gain <= 0.0:
        return bytes(len(pcm16))
    # Loudness is perceived logarithmically: squaring gives an even scale on the slider.
    gain = gain * gain
    if _audioop is not None:
        return _audioop.mul(pcm16, 2, gain)
    samples = array.array("h")
    samples.frombytes(pcm16[: len(pcm16) - (len(pcm16) % 2)])
    for i, s in enumerate(samples):
        samples[i] = int(s * gain)
    return samples.tobytes()


# ---------------- microphone ----------------

def mic_muted() -> bool:
    return _state["mic_muted"]


def set_mic_muted(muted: bool) -> bool:
    with _LOCK:
        _state["mic_muted"] = bool(muted)
        if muted:
            _state["mic_level"] = 0.0
        _touch()
    return _state["mic_muted"]


def toggle_mic() -> bool:
    return set_mic_muted(not _state["mic_muted"])


def report_mic_level(rms: float) -> None:
    """Microphone level for the "live" dot on the panel (updated from the recording thread)."""
    level = 0.0 if _state["mic_muted"] else min(1.0, max(0.0, (rms - 150.0) / 2500.0))
    _state["mic_level"] = level


def report_speaking(until: float) -> None:
    _state["speaking_until"] = until


def set_connected(connected: bool) -> None:
    with _LOCK:
        _state["connected"] = bool(connected)
        _touch()


# ---------------- panel ----------------

def panel_visible() -> bool:
    return _state["panel_visible"]


def toggle_panel() -> bool:
    with _LOCK:
        _state["panel_visible"] = not _state["panel_visible"]
        _touch()
        visible = _state["panel_visible"]
    try:
        update_config(show_control_panel=visible)
    except Exception:
        pass
    return visible


def hotkeys() -> dict:
    cfg = load_config()
    return {
        "mute": str(cfg.get("mic_mute_hotkey") or DEFAULT_MUTE_HOTKEY),
        "panel": str(cfg.get("panel_hotkey") or DEFAULT_PANEL_HOTKEY),
        "undo": str(cfg.get("undo_hotkey") or DEFAULT_UNDO_HOTKEY),
        "brain": str(cfg.get("brain_hotkey") or DEFAULT_BRAIN_HOTKEY),
    }


def pcm16_rms(chunk: bytes) -> float:
    if _audioop is not None:
        try:
            return float(_audioop.rms(chunk, 2))
        except Exception:
            return 0.0
    samples = array.array("h")
    samples.frombytes(chunk[: len(chunk) - (len(chunk) % 2)])
    if not samples:
        return 0.0
    return (sum(s * s for s in samples) / len(samples)) ** 0.5
