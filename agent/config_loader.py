"""
config_loader.py: the single place that loads config.json (assistant name, voice,
language, paths, license) + compatibility with PyInstaller --onedir / --onefile
and Nuitka --onefile/--standalone.
"""

from __future__ import annotations

import base64
from contextlib import contextmanager
import hashlib
import json
import os
import sys
import threading
import time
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
# gemini-live-1 (GA, Dec 16 2026) is Google's production real-time model and its recommended successor of the 3.x
# Live models; gemini-4-live stays as the alternative (no shutdown date announced). 3.8 Live and the 3.1 preview
# were removed from the list: a config that still names them falls back to the default.
LIVE_MODELS: tuple[str, ...] = (
    "gemini-live-1",
    "gemini-4-live",
)
DEFAULT_LIVE_MODEL = "gemini-live-1"
RECOMMENDED_LIVE_MODEL = "gemini-live-1"
# Defaults of older Pixie versions: a config that still holds one of them was never chosen by hand
# (the wizard always saved the default), so it moves to the new default once (see _migrate).
_OLD_DEFAULT_MODELS = ("gemini-3.1-flash-live-preview",)
# Models that left the list: always moved to the default (they are no longer selectable).
_REMOVED_MODELS = ("gemini-3.8-live", "gemini-3.1-flash-live-preview")
CONFIG_VERSION = 5


def resolve_live_model(value: Any) -> str:
    """Returns a model from LIVE_MODELS; an unknown value → DEFAULT_LIVE_MODEL. Accepts the picker's display text
    ("gemini-live-1  ★ recommended") too: the model id is its first word."""
    if isinstance(value, str) and value.strip():
        model = value.strip().split()[0]
        if model in LIVE_MODELS:
            return model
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



def is_quota_error(text: str) -> bool:
    """This model has no quota left for the key (per minute or per day): waiting a few seconds does not help, another
    model has a quota of its own."""
    low = str(text or "").lower()
    return "exceeded your current quota" in low or "resource_exhausted" in low or "quota exceeded" in low


def is_overload_error(text: str) -> bool:
    """The Live API is overloaded or briefly unavailable (1011 'high demand', 503, UNAVAILABLE): temporary, the
    session must come back by itself. In the UE 5.8 live test Pixie went silent for half a minute on it and the
    user restarted her by hand."""
    low = str(text or "").lower()
    return any(p in low for p in (
        "high demand", "overloaded", "try again later", "503", "unavailable", "1013", "internal error",
    )) or ("1011" in low and "api key" not in low)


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
    "gdd_display_name": "",
    # Pixie's memory (pixie_memory.py): long-term history is recorded in the background and searched on demand;
    # short notes live only for the current session. No model calls are spent on recording.
    "memory_enabled": True,
    "memory_long_term": True,
    "memory_short_term": True,
    "memory_max_mb": 8.0,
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
    "local_materials": False,
    "local_model_root": "",
    "local_geometry_project": "",
    "cursor_control": False,            # Pixie's own cursor (cursor_engine.py); its files: cursor_setup.py
    # Screen vision (vision_stream.py): a steady stream — one frame of the primary screen every 3 seconds
    # (the Live API caps streamed video at 1 FPS). The model never aims by it: see cursor_engine.py.
    "vision_frame_interval_s": 3.0,         # seconds between streamed screen frames (1..30)
    "telemetry": False,  # reserved: telemetry is not implemented yet and sends nothing
    "onboarding_complete": False,
    # The second, "heavy" agent: Claude Code CLI or an OpenRouter model (claude_agent.py / openrouter_agent.py).
    "heavy_provider": "opencode",       # claude | codex | gemini | opencode | openrouter — the home screen switcher
    "openrouter_enabled": True,         # used only when an API key and a model are saved
    "openrouter_api_key": "",           # encrypted at rest with DPAPI (see _KEY_FIELDS)
    "openrouter_model": "",             # empty = the user has not chosen a model yet
    "openrouter_reasoning": "",         # "" = model default | off | minimal | low | medium | high | xhigh | max
    "openrouter_allow_shell": True,     # builds and checks need the shell
    "openrouter_max_parallel": 1,
    "openrouter_timeout_min": 60,
    "openrouter_max_turns": 100,        # model ↔ tool round trips per task (the cost limit is the real brake)
    "openrouter_max_cost_usd": 0.5,     # per task, USD; 0 = no limit
    "claude_enabled": True,             # used only when the CLI is installed and signed in
    "claude_auth": "subscription",      # subscription: API keys are hidden from the CLI | api_key: pass them through
    "claude_cli_path": "",              # empty = find it automatically
    "claude_model": "",                 # empty = the CLI default for the subscription
    "claude_reasoning": "",             # "" = CLI default | low | medium | high | xhigh | max
    "claude_permission_mode": "acceptEdits",
    "claude_allow_shell": True,         # builds and checks need the shell
    "claude_max_parallel": 1,
    "claude_timeout_min": 60,
    "claude_max_turns": 0,              # 0 = no limit
    # Codex CLI (ChatGPT subscription) and Gemini CLI (Google account) — cli_brains.py; shell/timeout follow Claude's.
    "codex_enabled": True,
    "codex_auth": "subscription",       # subscription: OPENAI_API_KEY is hidden from the CLI
    "codex_cli_path": "",
    "codex_model": "",
    "codex_reasoning": "",              # "" = model default | low | medium | high | xhigh | max | ultra
    "gemini_enabled": True,
    "gemini_auth": "subscription",      # subscription: GEMINI_API_KEY is hidden from the CLI (Login with Google)
    "gemini_cli_path": "",
    "gemini_model": "",                 # empty = Auto (orchestrator): Gemini CLI picks Pro/Flash per step
    "gemini_reasoning": "",             # "" = model default | low | medium | high
    # OpenCode (opencode.ai) — one CLI for any provider the user connected in it (cli_brains.py).
    "opencode_enabled": True,
    "opencode_auth": "subscription",    # subscription: OPENAI/ANTHROPIC/OPENCODE API keys are hidden from the CLI
    "opencode_cli_path": "",
    "opencode_model": "",               # provider/model; empty = OpenCode's own default
    "opencode_reasoning": "",           # model variant: "" = model default | minimal | low | medium | high | max
    # Content tools (content_tools.py). Google bills image models, so pictures from prompts are opt-in.
    "image_generation_enabled": False,
    "image_model": "",                  # empty = the first available of content_tools.IMAGE_MODELS
    "blender_path": "",                 # empty = find Blender automatically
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
        version = 3
        changed = True
    if version < 4:
        # 1.8.3: gemini-live-1 is the new default. The old default gemini-4-live (never picked by hand) and the
        # removed 3.8 / 3.1 models move to it; a hand-picked gemini-4-live stays.
        model = data.get("live_model")
        if model in _REMOVED_MODELS or (model == "gemini-4-live" and not data.get("live_model_user_set")):
            data["live_model"] = DEFAULT_LIVE_MODEL
        data["config_version"] = 4
        version = 4
        changed = True
    if version < 5:
        # The default second brain became OpenCode. A config from before the switcher has no heavy_provider and meant
        # Claude: without this its owner was silently moved to an OpenCode that is not even installed.
        data.setdefault("heavy_provider", "claude")
        data["config_version"] = 5
        changed = True
    return changed


# The dashboard and the voice agent are separate Windows processes. Atomic
# replacement alone does not serialize read-modify-write transactions.
_UPDATE_LOCK = threading.RLock()


@contextmanager
def config_transaction(path=None):
    """Serialize config operations across threads and Windows processes.

    A named OS mutex is released automatically if its process exits and
    doesn't leave persistent lock files. It is reentrant on the same thread.
    """
    with _UPDATE_LOCK:
        if os.name!="nt":
            yield
            return
        import ctypes
        from ctypes import wintypes
        k=ctypes.WinDLL("kernel32",use_last_error=True)
        k.CreateMutexW.argtypes=[ctypes.c_void_p,wintypes.BOOL,wintypes.LPCWSTR]
        k.CreateMutexW.restype=wintypes.HANDLE
        k.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD]
        k.WaitForSingleObject.restype=wintypes.DWORD
        k.ReleaseMutex.argtypes=[wintypes.HANDLE]
        k.ReleaseMutex.restype=wintypes.BOOL
        k.CloseHandle.argtypes=[wintypes.HANDLE]
        name=os.path.normcase(str(Path(path or CONFIG_PATH).resolve()))
        digest=hashlib.sha256(name.encode("utf8")).hexdigest()
        handle=k.CreateMutexW(None,False,"Local\\PixieConfig-"+digest)
        if not handle:
            raise OSError("Could not open settings lock")
        acquired=False
        try:
            result=k.WaitForSingleObject(handle,5000)
            acquired=result in (0,0x80)  # normal or abandoned mutex
            if not acquired:
                raise OSError("Settings are busy")
            yield
        finally:
            if acquired:
                k.ReleaseMutex(handle)
            k.CloseHandle(handle)


# The last configuration read successfully: {path: data}. Used while another program holds the file.
_LAST_GOOD: dict[str, dict[str, Any]] = {}


def _while_locked() -> dict[str, Any]:
    return dict(_LAST_GOOD.get(str(CONFIG_PATH)) or DEFAULTS)


def load_config(*, strict: bool = False) -> dict[str, Any]:
    try:
        with config_transaction():
            return _load_config(strict=strict)
    except OSError:
        if strict:
            raise
        return _while_locked()


def _load_config(*, strict: bool = False) -> dict[str, Any]:
    """Loads config.json, filling in missing fields with defaults.

    If the file does not exist, creates it with defaults (handy for the first run).
    """
    data: dict[str, Any] = {}
    existed = CONFIG_PATH.exists()
    if existed:
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
        except OSError:
            # Held by an antivirus or a backup for a moment: work with the defaults now, never write them over the file.
            time.sleep(0.1)
            try:
                data = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                if strict:
                    raise
                return _while_locked()
        except ValueError:
            # A damaged file: the defaults replace it, but the user's settings and key stay in a copy.
            try:
                os.replace(CONFIG_PATH, CONFIG_PATH.with_name(CONFIG_PATH.name + ".broken"))
            except OSError:
                if strict:
                    raise
                return _while_locked()
            data, existed = {"config_version": CONFIG_VERSION}, False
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
    _LAST_GOOD[str(CONFIG_PATH)] = dict(merged)
    return merged


def _readable() -> bool:
    """False while config.json exists but cannot be read: saving now would replace the settings with defaults."""
    for _attempt in range(10):
        try:
            if CONFIG_PATH.exists():
                CONFIG_PATH.read_bytes()
            return True
        except OSError:
            time.sleep(0.05)
    return False


def api_key(config: dict[str, Any] | None = None) -> str:
    """The Gemini key to use: the GEMINI_API_KEY environment variable first, then the stored one."""
    env = _clean_key(os.environ.get("GEMINI_API_KEY"))
    if env:
        return env
    return _clean_key((config if config is not None else load_config()).get(_KEY_FIELD))


def save_config(data: dict[str, Any]) -> bool:
    try:
        with config_transaction():
            saved = _save_config(data)
            if saved:
                _LAST_GOOD[str(CONFIG_PATH)] = dict(data)
            return saved
    except (OSError,ValueError):
        return False


def _save_config(data: dict[str, Any]) -> bool:
    out = dict(data)
    for field, enc_field in _KEY_FIELDS.items():
        key = _clean_key(out.pop(field, ""))
        out[field] = ""
        if key:
            token = protect_secret(key)
            if token:
                out[enc_field] = token
            elif os.name=="nt":
                # A failed DPAPI call must not downgrade the security of an
                # existing config or persist a new key in plaintext.
                raise OSError("Windows could not encrypt the API key")
            else:
                out[field] = key              # non-Windows development only
        # No key in `out`: an existing encrypted field (another Windows user's token) is left untouched.
    # A name of its own per process and thread. Always clean a failed staging
    # write, even if it is not the common Windows sharing violation.
    tmp = CONFIG_PATH.with_name(f"{CONFIG_PATH.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        for attempt in range(10):
            try:
                os.replace(tmp, CONFIG_PATH)
                return True
            except PermissionError:
                time.sleep(0.02)
        return False
    except OSError:
        return False
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def update_config_checked(**kwargs: Any) -> tuple[bool,dict[str,Any]]:
    """One read/merge/write transaction; return actual saved state or prior data."""
    try:
        with config_transaction():
            if not _readable():
                return False,_while_locked()
            prior=load_config(strict=True)
            data={**prior,**kwargs}
            if save_config(data):
                return True,data
            return False,prior
    except (OSError,ValueError):
        return False,_while_locked()


def update_config(**kwargs: Any) -> dict[str, Any]:
    """Partial update; never report unpersisted settings as the saved state."""
    return update_config_checked(**kwargs)[1]


def resolve_path(relative_or_absolute: str) -> Path:
    """Resolves a config path relative to BASE_DIR if it is not absolute."""
    p = Path(relative_or_absolute)
    if p.is_absolute():
        return p
    return (BASE_DIR / p).resolve()


if __name__ == "__main__":
    cfg = load_config()
    print(json.dumps(cfg, ensure_ascii=False, indent=2))