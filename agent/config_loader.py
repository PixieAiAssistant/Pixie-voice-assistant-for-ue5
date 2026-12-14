"""
config_loader.py: the single place that loads config.json (assistant name, voice,
language, paths, license) + compatibility with PyInstaller --onedir / --onefile
and Nuitka --onefile/--standalone.
"""

from __future__ import annotations

import json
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


# Gemini Live models selectable in the UI (onboarding / settings).
LIVE_MODELS: tuple[str, ...] = (
    "gemini-3.1-flash-live-preview",
    "gemini-3.8-live",
    "gemini-4-live",
)
DEFAULT_LIVE_MODEL = "gemini-3.1-flash-live-preview"


def resolve_live_model(value: Any) -> str:
    """Returns a model from LIVE_MODELS; an unknown value → DEFAULT_LIVE_MODEL."""
    if isinstance(value, str) and value.strip() in LIVE_MODELS:
        return value.strip()
    return DEFAULT_LIVE_MODEL


BASE_DIR = get_base_dir()
CONFIG_PATH = BASE_DIR / "config.json"

DEFAULTS: dict[str, Any] = {
    "gemini_api_key": "",
    "ai_provider": "gemini",
    "language": "en",
    "assistant_name": "Pixie",
    "voice_name": "Aoede",
    "live_model": DEFAULT_LIVE_MODEL,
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
    "theme": "light",
    # Pixie's floating panel and sound (control_pill.py / audio_control.py / hotkeys.py).
    "pixie_volume": 60,
    "show_control_panel": True,
    "panel_pos": None,
    "mic_mute_hotkey": "ctrl+alt+m",
    "panel_hotkey": "ctrl+alt+p",
    "undo_hotkey": "ctrl+alt+z",  # undo Pixie's last command in Unreal
    "telemetry": False,  # reserved: telemetry is not implemented yet and sends nothing
    "onboarding_complete": False,
}


def load_config() -> dict[str, Any]:
    """Loads config.json, filling in missing fields with defaults.

    If the file does not exist, creates it with defaults (handy for the first run).
    """
    data: dict[str, Any] = {}
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    merged = {**DEFAULTS, **data}
    # Strict API key cleanup: strip extra whitespace and log content
    # that could end up in the string due to a race between the logger and the config write.
    if "gemini_api_key" in merged and merged["gemini_api_key"]:
        merged["gemini_api_key"] = merged["gemini_api_key"].strip().split("\n")[0].strip()
    if not CONFIG_PATH.exists():
        save_config(merged)
    return merged


def save_config(data: dict[str, Any]) -> None:
    try:
        CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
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