"""audio_utils.py: helper functions for querying audio devices.

Moved out of main.py into a separate module to avoid a circular import
between main.py and onboarding.py (main.py imports onboarding for the onboarding flow,
and onboarding imported get_audio_device_list from main.py, but the function
was defined after main.py had already started loading onboarding).

Used by:
  - main.py          → _select_audio_devices(), audio_input_loop(), audio_output_and_logic_loop()
  - onboarding.py    → QuickSettingsWindow._build_field_audio()
"""

from __future__ import annotations

import logging
from typing import List, Tuple

logger = logging.getLogger("pixie_agent")


def fix_device_name(name: str) -> str:
    """PortAudio returns some names (MME) as UTF-8 read as cp1251: «РњРёРєСЂРѕС„РѕРЅ» → «Микрофон»."""
    try:
        fixed = name.encode("cp1251").decode("utf-8")
        return fixed if fixed else name
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name


def device_label(p, index: int) -> str:
    """Readable device name by index: no mojibake and no MME truncation (31 characters)."""
    info = p.get_device_info_by_index(index)
    want_input = info.get("maxInputChannels", 0) > 0
    return _full_name(p, fix_device_name(info.get("name", "?")), want_input)


def _full_name(p, short: str, want_input: bool) -> str:
    """MME truncates names to 31 characters: take the full name of the same device from another host API."""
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
    """List of (index, name) for drop-downs: each physical device appears once.

    Windows exposes the same device through 4 interfaces (MME, DirectSound, WASAPI,
    WDM-KS), which used to produce dozens of "identical" entries. We take only the system's default
    interface (MME: it adapts the sample rate itself, the stream always opens), skip the service
    "Sound Mapper" (that is the "Default" entry), and label each device with its full name.
    """
    devices: List[Tuple[int, str]] = []
    try:
        import pyaudio
    except ImportError:
        logger.warning("pyaudio is not installed: the device list is empty")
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
                first = False   # PortAudio always puts WAVE_MAPPER ("Sound Mapper") first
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

    logger.debug("Found %d audio devices (want_input=%s)", len(devices), want_input)
    return devices
