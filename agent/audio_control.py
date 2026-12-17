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
DEFAULT_PTT_HOTKEY = "ctrl+shift+space"  # push-to-talk: hold to talk
DEFAULT_PANEL_HOTKEY = "ctrl+alt+p"
DEFAULT_UNDO_HOTKEY = "ctrl+alt+z"
DEFAULT_BRAIN_HOTKEY = "ctrl+alt+b"     # the second-brain window (brain_console.py)

# How the microphone is activated (the Voice input card in Settings):
#   free   — always listening (hands-free); the mic button / hotkey mutes it
#   toggle — the mic starts off; the mic button / hotkey switches it on and off
#   ptt    — push-to-talk (рация): listening only while the PTT hotkey is held down
MIC_MODES = ("free", "toggle", "ptt")
DEFAULT_MIC_MODE = "free"
_MODE_TTL = 0.4             # seconds a read of mic_mode from config.json is cached


def normalize_mic_mode(value) -> str:
    mode = str(value or "").strip().lower()
    return mode if mode in MIC_MODES else DEFAULT_MIC_MODE


def _clamp_volume(value) -> int:
    try:
        return max(0, min(100, int(round(float(value)))))
    except (TypeError, ValueError):
        return 100


_cfg = load_config()
_initial_mode = normalize_mic_mode(_cfg.get("mic_mode"))
_state = {
    "volume": _clamp_volume(_cfg.get("pixie_volume", 60)),   # 0..100 %
    "output_muted": False,                                    # quick "speaker off" on the panel
    "mic_muted": _initial_mode == "toggle" or _initial_mode == "ptt",   # effective "not listening"
    "manual_muted": _initial_mode == "toggle",                # the user's own mute switch
    "mic_mode": _initial_mode,
    "ptt_held": False,                                        # push-to-talk key is held down right now
    "connected": False,
    "mic_level": 0.0,                                         # 0..1 for the panel animation
    "speaking_until": 0.0,                                    # until when Pixie's voice is playing
    "panel_visible": bool(_cfg.get("show_control_panel", True)),
    "changed": time.monotonic(),
}
del _cfg
_mode_cache = {"at": 0.0, "mode": _initial_mode}


def _touch() -> None:
    _state["changed"] = time.monotonic()


def _effective_muted_locked(mode: str) -> bool:
    """True when the microphone is not listening right now (for the panel, the lamp and the input loop)."""
    if mode == "ptt":
        return not (_state["ptt_held"] and not _state["manual_muted"])
    return bool(_state["manual_muted"])


def _sync_muted_locked() -> None:
    _state["mic_muted"] = _effective_muted_locked(_state["mic_mode"])


def _apply_mode_locked(mode: str, force: bool = False) -> None:
    """Switches the microphone mode: toggle starts with the mic off (the key turns it on), free/ptt unmuted."""
    if mode == _state["mic_mode"] and not force:
        return
    _state["mic_mode"] = mode
    _state["ptt_held"] = False
    _state["manual_muted"] = mode == "toggle"
    _sync_muted_locked()
    _touch()


def voice_mode(refresh: bool = False) -> str:
    """Current microphone mode (free | toggle | ptt), re-read from config.json at most every 0.4 s.

    The Settings window runs in the dashboard process and writes config.json; reading it back here lets a
    running Pixie switch mode without a restart.
    """
    now = time.monotonic()
    if not refresh and now - _mode_cache["at"] < _MODE_TTL:
        with _LOCK:
            return _state["mic_mode"]
    try:
        mode = normalize_mic_mode(load_config().get("mic_mode"))
    except Exception:
        with _LOCK:
            return _state["mic_mode"]
    with _LOCK:
        _mode_cache.update(at=now, mode=mode)
        _apply_mode_locked(mode)
        return _state["mic_mode"]


def set_voice_mode(mode: str) -> str:
    """Switches the mode right away (tests, the panel) and stores it in config.json."""
    mode = normalize_mic_mode(mode)
    with _LOCK:
        _apply_mode_locked(mode, force=True)
        _mode_cache.update(at=time.monotonic(), mode=mode)
    try:
        update_config(mic_mode=mode)
    except Exception:
        pass
    return mode


def snapshot() -> dict:
    mode = voice_mode()
    with _LOCK:
        snap = dict(_state)
        snap["mic_mode"] = mode
        snap["mic_muted"] = _effective_muted_locked(mode)
        return snap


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

def listening() -> bool:
    """Is the microphone being sent to Pixie right now? (mode-aware: free / toggle / push-to-talk)"""
    return not mic_muted()


def mic_muted() -> bool:
    """Effective state: True when the microphone is not listening right now (for the panel and the lamp)."""
    mode = voice_mode()
    with _LOCK:
        return _effective_muted_locked(mode)


def set_mic_muted(muted: bool) -> bool:
    """The user's mute switch (the panel button, the mic hotkey, the voice command)."""
    mode = voice_mode()
    with _LOCK:
        _state["manual_muted"] = bool(muted)
        if muted:
            _state["mic_level"] = 0.0
        _sync_muted_locked()
        _touch()
        return _effective_muted_locked(mode)


def toggle_mic() -> bool:
    with _LOCK:
        muted = not _state["manual_muted"]
    return set_mic_muted(muted)


def ptt_held() -> bool:
    return bool(_state["ptt_held"])


def set_ptt_held(held: bool) -> bool:
    """Push-to-talk key state (called by the hotkey listener on key down / key up)."""
    mode = voice_mode()
    with _LOCK:
        held = bool(held)
        if held == _state["ptt_held"]:
            return _effective_muted_locked(mode)
        _state["ptt_held"] = held
        if held:
            _state["manual_muted"] = False     # holding the key always talks
        _sync_muted_locked()
        _touch()
        return _effective_muted_locked(mode)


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
        "ptt": str(cfg.get("ptt_hotkey") or DEFAULT_PTT_HOTKEY),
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
