"""audio_utils.py — вспомогательные функции для опроса аудиоустройств.

Вынесены из main.py в отдельный модуль, чтобы избежать циклического импорта
между main.py и onboarding.py (main.py импортирует onboarding для онбординга,
а onboarding импортировал get_audio_device_list из main.py — но функция
объявлялась уже после того, как main.py начинал загружать onboarding).

Используется:
  - main.py          → _select_audio_devices(), audio_input_loop(), audio_output_and_logic_loop()
  - onboarding.py    → QuickSettingsWindow._build_field_audio()
"""

from __future__ import annotations

import logging
from typing import List, Tuple

logger = logging.getLogger("pixie_agent")


def fix_device_name(name: str) -> str:
    """PortAudio отдаёт часть имён (MME) в UTF-8, прочитанном как cp1251: «РњРёРєСЂРѕС„РѕРЅ» → «Микрофон»."""
    try:
        fixed = name.encode("cp1251").decode("utf-8")
        return fixed if fixed else name
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name


def device_label(p, index: int) -> str:
    """Понятное имя устройства по индексу: без мусорной кодировки и обрезки MME (31 символ)."""
    info = p.get_device_info_by_index(index)
    want_input = info.get("maxInputChannels", 0) > 0
    return _full_name(p, fix_device_name(info.get("name", "?")), want_input)


def _full_name(p, short: str, want_input: bool) -> str:
    """MME обрезает имена до 31 символа — берём полное имя того же устройства из другого host API."""
    best = short
    try:
        for i in range(p.get_device_count()):
            info = p.get_device_info_by_index(i)
            channels = info.get("maxInputChannels" if want_input else "maxOutputChannels", 0)
            if channels <= 0:
                continue
            full = fix_device_name(info.get("name", ""))
            if full.startswith(short) and len(full) > len(best):
                best = full
    except Exception:
        pass
    return best


def get_audio_device_list(want_input: bool) -> List[Tuple[int, str]]:
    """Список (index, имя) для выпадающих списков: каждое физическое устройство — один раз.

    Windows показывает одно и то же устройство через 4 интерфейса (MME, DirectSound, WASAPI,
    WDM-KS), отсюда были десятки «одинаковых» пунктов. Берём только системный интерфейс
    по умолчанию (MME: он сам подстраивает частоту, поток открывается всегда), без служебного
    «Sound Mapper» (это и есть «По умолчанию»), и подписываем полным именем устройства.
    """
    devices: List[Tuple[int, str]] = []
    try:
        import pyaudio
    except ImportError:
        logger.warning("pyaudio не установлен — список устройств пуст")
        return devices

    p = pyaudio.PyAudio()
    try:
        try:
            host = p.get_default_host_api_info()
            host_index = host.get("index", 0)
            host_is_mme = "mme" in (host.get("name") or "").lower()
        except Exception:
            host_index, host_is_mme = 0, False
        key = "maxInputChannels" if want_input else "maxOutputChannels"
        seen: dict = {}
        first = True
        for i in range(p.get_device_count()):
            try:
                info = p.get_device_info_by_index(i)
            except Exception:
                continue
            if info.get("hostApi") != host_index or info.get(key, 0) <= 0:
                continue
            if first and host_is_mme:
                first = False   # PortAudio всегда ставит первым WAVE_MAPPER («Sound Mapper»)
                continue
            first = False
            name = _full_name(p, fix_device_name(info.get("name", "?")), want_input)
            seen[name] = seen.get(name, 0) + 1
            if seen[name] > 1:
                name = f"{name} ({seen[name]})"
            devices.append((i, name))
    finally:
        try:
            p.terminate()
        except Exception:
            pass

    logger.debug("Найдено %d аудиоустройств (want_input=%s)", len(devices), want_input)
    return devices
