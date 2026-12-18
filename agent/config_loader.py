"""
config_loader.py: the single place that loads config.json (assistant name, voice,
language, paths, license) + compatibility with PyInstaller --onedir / --onefile
and Nuitka --onefile/--standalone.
"""

from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path
from typing import Any


def get_base_dir() -> Path:
    """The folder where the .exe actually lives (or main.py during development).

    Detection strategy (in order of priority):
      1. PyInstaller --onefile: use sys._MEIPASS (temporary unpack folder).
         Resources that must live NEXT TO the .exe (config.json, .env, keys)
         are found through sys.executable. Since --onefile is not used
         (we use --onedir), this case is a fallback.
      2. PyInstaller --onedir / Nuitka --standalone: sys.frozen = True,
         sys.executable points to the real .exe.
         Path(sys.executable).parent is the folder with the .exe.
      3. Nuitka --onefile: sys.frozen = True, but __file__ may point
         to a temporary folder. In this case we also use sys.executable.
      4. Development (python main.py): sys.frozen = False,
         sys._MEIPASS is missing, use __file__.
    """
    # PyInstaller --onefile: temporary unpack folder
    if hasattr(sys, '_MEIPASS'):
        # For resources that must live next to the .exe, use sys.executable
        return Path(sys.executable).resolve().parent

    # PyInstaller --onedir / Nuitka --standalone / any frozen mode
    is_frozen = getattr(sys, "frozen", False) or "nuitka" in sys.modules or "__compiled__" in globals()
    if is_frozen:
        return Path(sys.executable).resolve().parent

    # Development (python main.py)
    return Path(__file__).resolve().parent


# Gemini Live models selectable in the UI (onboarding / settings), the default first.
LIVE_MODELS: tuple[str, ...] = (
    "gemini-4-live",
    "gemini-3.8-live",
    "gemini-3.1-flash-live-preview",
)
DEFAULT_LIVE_MODEL = "gemini-4-live"
# Defaults of older Pixie versions: a config that still holds one of them was never chosen by hand
# (the wizard always saved the default), so it moves to the new default once (see _migrate).
_OLD_DEFAULT_MODELS = ("gemini-3.1-flash-live-preview",)
CONFIG_VERSION = 3


def resolve_live_model(value: Any) -> str:
    """Returns a model from LIVE_MODELS; an unknown value → DEFAULT_LIVE_MODEL."""
    if isinstance(value, str) and value.strip() in LIVE_MODELS:
        return value.strip()
    return DEFAULT_LIVE_MODEL


def fallback_live_model(current: str, tried: set[str] | frozenset[str] = frozenset()) -> str | None:
    """The next model to try when `current` is not available to this API key (404 / unsupported model).
    Goes down LIVE_MODELS in order, skipping models already tried. None: nothing left."""
    for model in LIVE_MODELS:
        if model != current and model not in tried:
            return model
    return None


def is_model_unavailable_error(text: str) -> bool:
    """Errors that mean "this model does not exist for this key/API version", not a network problem."""
    low = str(text or "").lower()
    return any(p in low for p in (
        "is not found for api version", "not supported for bidigeneratecontent",
        "model not found", "unknown model", "is not supported", "not_found", "404",
    )) and not any(p in low for p in ("location", "1007", "timed out", "getaddrinfo", "quota",
                                      "resource_exhausted", "429", "api key", "permission"))


BASE_DIR = get_base_dir()
# PIXIE_CONFIG_PATH: tests (and the in-editor plugin tests) point Pixie at a throw-away config.
CONFIG_PATH = Path(os.environ["PIXIE_CONFIG_PATH"]) if os.environ.get("PIXIE_CONFIG_PATH") else BASE_DIR / "config.json"

DEFAULTS: dict[str, Any] = {
    "gemini_api_key": "",
    "ai_provider": "gemini",
    "language": "en",
    "assistant_name": "Pixie",
    "voice_name": "Aoede",
    "live_model": DEFAULT_LIVE_MODEL,
    "live_model_user_set": False,  # True once the user picked a model by hand (then migrations keep it)
    "personality": "witty_gamer",
    "project_type": "ue_shooter",
    "ue_project_path": "",
    "ue_engine_path": "",
    # UE version selected on the main screen ("" = from the .uproject, or the newest in ue_versions/).
    "ue_version": "",

    "gdd_path": "./gdd.pdf",
    "license_key": "",
    "license_auto_check": True,
    "audio_input_device": None,
    "audio_output_device": None,
    "theme": "system",            # system | light | dark: a new install follows the Windows app mode
    # Pixie's floating panel and sound (control_pill.py / audio_control.py / hotkeys.py).
    "pixie_volume": 60,
    "show_control_panel": True,
    "panel_pos": None,
    "mic_mute_hotkey": "ctrl+alt+m",
    "ptt_hotkey": "ctrl+shift+space",   # push-to-talk: hold to talk, release to stop
    "mic_mode": "free",                 # free (always listening) | toggle (mic on/off key) | ptt (push-to-talk)
    "panel_hotkey": "ctrl+alt+p",
    "undo_hotkey": "ctrl+alt+z",  # undo Pixie's last command in Unreal
    # Voice interaction: Pixie waits for the end of the user's phrase instead of talking over it.
    "vad_silence_ms": 1150,             # how long a pause ends the user's turn (server VAD)
    "vad_prefix_ms": 300,               # speech needed before the server commits the start of a turn
    "vad_end_sensitivity": "low",       # low = the server ends the user's speech less often
    "voice_hold_ms": 450,               # local hold of a reply while the microphone still hears the user
    # Screen vision (vision_stream.py): on-demand by default — frames are attached when the model looks
    # (see_screen) or right after a GUI action. No continuous stream (free-tier TPM/concurrency friendly);
    # the Live API hard-caps streamed video at JPEG <= 1 FPS.
    "vision_background_fps": 0.0,           # 0 = no continuous stream; up to 1.0
    "vision_watch_max_fps": 1.0,            # cap for see_screen(action="watch"), never above 1.0
    "vision_watch_max_seconds": 60,         # longest watch burst
    "vision_auto_frame": True,              # attach a fresh frame after every successful GUI action
    "vision_auto_frame_settle_ms": 250,     # wait for the UI to redraw before that frame
    "vision_auto_frame_region": "crop",     # crop (around click / active window) | screen | active_window | off
    "vision_click_crop_frac": 0.45,         # crop size as a fraction of the monitor
    "vision_jpeg_quality": 45,
    "vision_max_edge": 1280,                # longest side of an attached frame in pixels
    "vision_context_soft_limit": 0.80,      # above this context fill a watch stream slows down
    "vision_context_reduce_fps": 0.5,       # the slowed-down fps
    "vision_turn_frame": True,              # one fresh frame when the user starts a new request after a pause
    "vision_turn_idle_s": 20.0,             # how long the user must be quiet to count as a new request
    "vision_turn_min_interval_s": 10.0,     # never send an automatic turn frame more often than this
    "telemetry": False,  # reserved: telemetry is not implemented yet and sends nothing
    "onboarding_complete": False,
    # The second, "heavy" agent: Claude Code CLI or an OpenRouter model (claude_agent.py / openrouter_agent.py).
    "heavy_provider": "claude",         # claude | openrouter — what the home screen switcher picked
    "openrouter_enabled": True,         # used only when an API key and a model are saved
    "openrouter_api_key": "",           # encrypted at rest with DPAPI (see _KEY_FIELDS)
    "openrouter_model": "",             # empty = the user has not chosen a model yet
    "openrouter_allow_shell": True,     # builds and checks need the shell
    "openrouter_max_parallel": 1,
    "openrouter_timeout_min": 60,
    "openrouter_max_turns": 100,        # model ↔ tool round trips per task (the cost limit is the real brake)
    "openrouter_max_cost_usd": 0.5,     # per task, USD; 0 = no limit
    "claude_enabled": True,             # used only when the CLI is installed and signed in
    "claude_auth": "subscription",      # subscription: API keys are hidden from the CLI | api_key: pass them through
    "claude_cli_path": "",              # empty = find it automatically
    "claude_model": "",                 # empty = the CLI default for the subscription
    "claude_permission_mode": "acceptEdits",
    "claude_allow_shell": True,         # builds and checks need the shell
    "claude_max_parallel": 1,
    "claude_timeout_min": 60,
    "claude_max_turns": 0,              # 0 = no limit
    "config_version": CONFIG_VERSION,
}

# ---------------------------------------------------------------------------
# API keys at rest: Windows DPAPI (per Windows user), never plain text in config.json.
# An environment variable (GEMINI_API_KEY / OPENROUTER_API_KEY) always wins over the stored key.
# ---------------------------------------------------------------------------
_KEY_FIELDS = {
    "gemini_api_key": "gemini_api_key_dpapi",
    "openrouter_api_key": "openrouter_api_key_dpapi",
}
_KEY_FIELD = "gemini_api_key"
_KEY_FIELD_ENC = "gemini_api_key_dpapi"


def _dpapi(data: bytes, protect: bool) -> bytes | None:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
        buf = ctypes.create_string_buffer(data, len(data))
        blob_in = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob_out = BLOB()
        entropy_raw = b"Pixie voice assistant"
        ebuf = ctypes.create_string_buffer(entropy_raw, len(entropy_raw))
        entropy = BLOB(len(entropy_raw), ctypes.cast(ebuf, ctypes.POINTER(ctypes.c_char)))
        fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
        ok = fn(ctypes.byref(blob_in), None, ctypes.byref(entropy), None, None, 0x1, ctypes.byref(blob_out))
        if not ok:
            return None
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            kernel32.LocalFree(blob_out.pbData)
    except Exception:
        return None


def protect_secret(text: str) -> str | None:
    raw = _dpapi(text.encode("utf-8"), True)
    return base64.b64encode(raw).decode("ascii") if raw else None


def unprotect_secret(token: str) -> str:
    try:
        raw = _dpapi(base64.b64decode(token), False)
    except (ValueError, TypeError):
        raw = None
    return raw.decode("utf-8", "replace") if raw else ""


def _clean_key(value: Any) -> str:
    return str(value or "").strip().split("\n")[0].strip()


def _migrate(data: dict[str, Any]) -> bool:
    """One-time upgrades of an existing config. Returns True if something changed."""
    changed = False
    try:
        version = int(str(data.get("config_version") or 1).strip().lstrip("vV") or 1)
    except (TypeError, ValueError):
        version = 1  # a hand-edited / damaged value: migrate again (the steps are idempotent)
    if version >= 2 and data.get("config_version") != version:
        data["config_version"] = version  # "v2" / "2" -> 2
        changed = True
    if version < 2:
        if not data.get("live_model_user_set") and data.get("live_model") in _OLD_DEFAULT_MODELS:
            data["live_model"] = DEFAULT_LIVE_MODEL
        data["config_version"] = 2
        version = 2
        changed = True
    if version < 3:
        # 1.3.11–1.3.13 saved 30 OpenRouter steps per task: too few for real C++/Blueprint work (Claude has no
        # step limit). The per-task cost limit stays the brake on spending.
        if data.get("openrouter_max_turns") in (30, "30"):
            data["openrouter_max_turns"] = 100
        data["config_version"] = 3
        changed = True
    return changed


def load_config() -> dict[str, Any]:
    """Loads config.json, filling in missing fields with defaults.

    If the file does not exist, creates it with defaults (handy for the first run).
    """
    data: dict[str, Any] = {}
    existed = CONFIG_PATH.exists()
    if existed:
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    else:
        data = {"config_version": CONFIG_VERSION}
    if not isinstance(data, dict):
        data = {}
    needs_save = _migrate(data) or not existed
    resolved_keys: dict[str, str] = {}
    for field, enc_field in _KEY_FIELDS.items():
        plain = _clean_key(data.get(field))
        enc = data.pop(enc_field, "")
        if plain:
            needs_save = True                 # a legacy plain-text key: re-save it encrypted
        elif enc:
            plain = _clean_key(unprotect_secret(enc))
            if not plain:
                data[enc_field] = enc         # cannot decrypt (another Windows user/PC): keep it, ask again
        resolved_keys[field] = plain
    merged = {**DEFAULTS, **data, **resolved_keys}
    if needs_save:
        save_config(merged)
    return merged


def api_key(config: dict[str, Any] | None = None) -> str:
    """The Gemini key to use: the GEMINI_API_KEY environment variable first, then the stored one."""
    env = _clean_key(os.environ.get("GEMINI_API_KEY"))
    if env:
        return env
    return _clean_key((config if config is not None else load_config()).get(_KEY_FIELD))


def save_config(data: dict[str, Any]) -> None:
    out = dict(data)
    for field, enc_field in _KEY_FIELDS.items():
        key = _clean_key(out.pop(field, ""))
        out[field] = ""
        if key:
            token = protect_secret(key)
            if token:
                out[enc_field] = token
            else:
                out[field] = key              # no DPAPI (not Windows): keep the old behaviour
        # No key in `out`: an existing encrypted field (another Windows user's token) is left untouched.
    try:
        tmp = CONFIG_PATH.with_name(CONFIG_PATH.name + ".tmp")
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, CONFIG_PATH)          # atomic: the dashboard and the agent never read half a file
    except OSError:
        pass


def update_config(**kwargs: Any) -> dict[str, Any]:
    """Partial update of config.json (for example, from the settings window)."""
    data = load_config()
    data.update(kwargs)
    save_config(data)
    return data


def resolve_path(relative_or_absolute: str) -> Path:
    """Resolves a config path relative to BASE_DIR if it is not absolute."""
    p = Path(relative_or_absolute)
    if p.is_absolute():
        return p
    return (BASE_DIR / p).resolve()


if __name__ == "__main__":
    cfg = load_config()
    print(json.dumps(cfg, ensure_ascii=False, indent=2))