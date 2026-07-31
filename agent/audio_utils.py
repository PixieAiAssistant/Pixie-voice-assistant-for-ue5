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


def get_audio_device_list(want_input: bool) -> List[Tuple[int, str]]:
    """Возвращает список кортежей (index, display_name) для GUI-выпадающих списков.

    Создаёт внутри собственный экземпляр PyAudio и гарантированно закрывает его
    в блоке finally, чтобы не было утечки ресурсов PortAudio.

    want_input=True  → устройства с maxInputChannels > 0 (микрофоны)
    want_input=False → устройства с maxOutputChannels > 0 (динамики)

    Формат имени: "[WASAPI] SteelSeries Sonar - Gaming (ID: 3)"
    или "Microphone (Realtek Audio) (ID: 1)" если host API не определён.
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
            dev_count = p.get_device_count()
        except Exception as exc:
            logger.error("Не удалось получить число аудиоустройств: %s", exc)
            return devices

        # Собираем host API names
        host_api_names = {}
        try:
            for h in range(p.get_host_api_count()):
                ha = p.get_host_api_info(h)
                host_api_names[h] = ha.get("name", "")
        except Exception:
            pass

        for i in range(dev_count):
            try:
                info = p.get_device_info_by_index(i)
                if want_input and info.get("maxInputChannels", 0) <= 0:
                    continue
                if not want_input and info.get("maxOutputChannels", 0) <= 0:
                    continue
                name = info.get("name", "Unknown")
                host_name = host_api_names.get(info.get("hostApi", -1), "")
                if host_name:
                    display = f"[{host_name}] {name} (ID: {i})"
                else:
                    display = f"{name} (ID: {i})"
                devices.append((i, display))
            except Exception:
                # Ошибка на одном устройстве не должна ломать весь список
                continue
    finally:
        try:
            p.terminate()
        except Exception:
            pass

    logger.debug("Найдено %d аудиоустройств (want_input=%s)", len(devices), want_input)
    return devices
