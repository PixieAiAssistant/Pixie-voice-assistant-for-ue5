"""
config_loader.py — единая точка загрузки config.json (имя ассистента, голос,
язык, пути, лицензия) + совместимость с PyInstaller --onedir / --onefile
и Nuitka --onefile/--standalone.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


def get_base_dir() -> Path:
    """Папка, где реально лежит .exe (или main.py при разработке).

    Стратегия определения (в порядке приоритета):
      1. PyInstaller --onefile: используем sys._MEIPASS (временная распаковка).
         Ресурсы, которые должны быть РЯДОМ с .exe (config.json, .env, ключи),
         получаем через sys.executable. Так как --onefile не используется
         (мы используем --onedir), этот кейс — запасной.
      2. PyInstaller --onedir / Nuitka --standalone: sys.frozen = True,
         sys.executable указывает на реальный .exe.
         Path(sys.executable).parent — папка, где лежит .exe.
      3. Nuitka --onefile: sys.frozen = True, но __file__ может указывать
         во временную папку. В этом случае тоже используем sys.executable.
      4. Разработка (python main.py): sys.frozen = False,
         sys._MEIPASS отсутствует, используем __file__.
    """
    # PyInstaller --onefile: временная папка распаковки
    if hasattr(sys, '_MEIPASS'):
        # Для ресурсов, которые должны быть рядом с .exe, используем sys.executable
        return Path(sys.executable).resolve().parent

    # PyInstaller --onedir / Nuitka --standalone / любой frozen-режим
    is_frozen = getattr(sys, "frozen", False) or "nuitka" in sys.modules or "__compiled__" in globals()
    if is_frozen:
        return Path(sys.executable).resolve().parent

    # Разработка (python main.py)
    return Path(__file__).resolve().parent


# Модели Gemini Live, доступные для выбора в UI (онбординг / настройки).
LIVE_MODELS: tuple[str, ...] = (
    "gemini-3.1-flash-live-preview",
    "gemini-3.8-live",
    "gemini-4-live",
)
DEFAULT_LIVE_MODEL = "gemini-3.1-flash-live-preview"


def resolve_live_model(value: Any) -> str:
    """Возвращает модель из списка LIVE_MODELS; неизвестное значение → DEFAULT_LIVE_MODEL."""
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
    # Версия UE, выбранная на главном экране ("" = по .uproject или самая новая из ue_versions/).
    "ue_version": "",

    "gdd_path": "./gdd.pdf",
    "license_key": "",
    "license_auto_check": True,
    "audio_input_device": None,
    "audio_output_device": None,
    "theme": "dark",
    # Плавающая панель и звук Пикси (control_pill.py / audio_control.py / hotkeys.py).
    "pixie_volume": 100,
    "show_control_panel": True,
    "panel_pos": None,
    "mic_mute_hotkey": "ctrl+alt+m",
    "panel_hotkey": "ctrl+alt+p",
    "undo_hotkey": "ctrl+alt+z",  # отменить последнюю команду Pixie в Unreal
    "telemetry": False,  # зарезервировано: телеметрия пока не реализована и ничего не отправляет
    "onboarding_complete": False,
}


def load_config() -> dict[str, Any]:
    """Загружает config.json, дополняя отсутствующие поля значениями по умолчанию.

    Если файла нет — создаёт его с дефолтами (удобно для первого запуска).
    """
    data: dict[str, Any] = {}
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    merged = {**DEFAULTS, **data}
    # Строгая очистка API-ключа: удаляем лишние пробелы и содержимое лога,
    # который мог попасть в строку из-за race condition логгера и записи конфига.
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
    """Частичное обновление config.json (например, из окна настроек)."""
    data = load_config()
    data.update(kwargs)
    save_config(data)
    return data


def resolve_path(relative_or_absolute: str) -> Path:
    """Резолвит путь из конфига относительно BASE_DIR, если он не абсолютный."""
    p = Path(relative_or_absolute)
    if p.is_absolute():
        return p
    return (BASE_DIR / p).resolve()


if __name__ == "__main__":
    cfg = load_config()
    print(json.dumps(cfg, ensure_ascii=False, indent=2))