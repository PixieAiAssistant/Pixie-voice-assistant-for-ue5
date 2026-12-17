"""hotkeys.py: Pixie's global hotkeys (they work on top of UE and any other window).

  * mic_mute_hotkey (Ctrl+Alt+M by default): turn the microphone off/on;
  * panel_hotkey    (Ctrl+Alt+P by default): show/hide the floating panel;
  * undo_hotkey     (Ctrl+Alt+Z by default): undo Pixie's last action;
  * brain_hotkey    (Ctrl+Alt+B by default): show/hide the second-brain window.

WinAPI RegisterHotKey in a separate thread with its own message queue: no
third-party libraries and no hooking of the whole keyboard. The shortcuts are changed in the panel menu
(right click), which then calls reload().
"""

from __future__ import annotations

import ctypes
import logging
import threading
from ctypes import wintypes

import audio_control

logger = logging.getLogger("pixie")

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY = 0x0312
WM_APP_RELOAD = 0x8000 + 1
WM_QUIT = 0x0012

_MODS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT,
         "win": MOD_WIN, "cmd": MOD_WIN}
_NAMED_KEYS = {
    "space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "backspace": 0x08,
    "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "pause": 0x13, "scrolllock": 0x91,
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, ";": 0xBA, "'": 0xDE, ",": 0xBC,
    ".": 0xBE, "/": 0xBF, "\\": 0xDC,
}
for _i in range(1, 25):
    _NAMED_KEYS[f"f{_i}"] = 0x70 + _i - 1

_ACTIONS = {1: "mute", 2: "panel", 3: "undo", 4: "brain"}
_thread: threading.Thread | None = None
_thread_id = 0
_status: dict[str, str] = {}   # action -> "" (ok) or an error text (taken by another application)


def parse(combo: str) -> tuple[int, int] | None:
    """'ctrl+alt+m' -> (modifiers, vk). None if the shortcut is invalid."""
    mods, vk = 0, 0
    for part in [p.strip().lower() for p in str(combo or "").split("+") if p.strip()]:
        if part in _MODS:
            mods |= _MODS[part]
        elif len(part) == 1 and part.isascii() and part.isalnum():
            vk = ord(part.upper())
        elif part in _NAMED_KEYS:
            vk = _NAMED_KEYS[part]
        else:
            return None
    if not vk:
        return None
    # Without a modifier only F-keys and Pause are allowed: otherwise normal text input would break.
    if not mods and not (0x70 <= vk <= 0x87 or vk == 0x13):
        return None
    return mods, vk


def pretty(combo: str) -> str:
    names = {"ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win", "cmd": "Win"}
    return "+".join(names.get(p.strip().lower(), p.strip().upper()) for p in str(combo).split("+") if p.strip())


def status() -> dict[str, str]:
    return dict(_status)


def _register_all(user32) -> None:
    for hk_id in _ACTIONS:
        user32.UnregisterHotKey(None, hk_id)
    combos = audio_control.hotkeys()
    for hk_id, action in _ACTIONS.items():
        combo = combos.get(action, "")
        parsed = parse(combo)
        if not parsed:
            _status[action] = f"invalid hotkey '{combo}'"
            logger.warning("Hotkey %s: invalid combination %r", action, combo)
            continue
        mods, vk = parsed
        if user32.RegisterHotKey(None, hk_id, mods | MOD_NOREPEAT, vk):
            _status[action] = ""
            logger.info("Hotkey %s: %s", action, pretty(combo))
        else:
            _status[action] = f"{pretty(combo)} is used by another program"
            logger.warning("Hotkey %s (%s) is taken by another app", action, combo)


def _loop() -> None:
    global _thread_id
    user32 = ctypes.windll.user32
    _thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
    msg = wintypes.MSG()
    # Create the thread's message queue before the first registration.
    user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
    _register_all(user32)
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if msg.message == WM_HOTKEY:
            action = _ACTIONS.get(msg.wParam)
            if action == "mute":
                muted = audio_control.toggle_mic()
                logger.info("Microphone %s (hotkey)", "off" if muted else "on")
            elif action == "panel":
                audio_control.toggle_panel()
            elif action == "undo":
                try:
                    from action_journal import journal
                    journal.request_undo("hotkey")
                except Exception as exc:
                    logger.warning("Undo by hotkey: %s", exc)
            elif action == "brain":
                try:
                    import brain_console
                    brain_console.request_toggle()
                except Exception as exc:
                    logger.warning("Second brain window by hotkey: %s", exc)
        elif msg.message == WM_APP_RELOAD:
            _register_all(user32)
    for hk_id in _ACTIONS:
        user32.UnregisterHotKey(None, hk_id)


def start() -> None:
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _thread = threading.Thread(target=_loop, name="pixie-hotkeys", daemon=True)
    _thread.start()


def reload() -> None:
    """Re-read the shortcuts from config.json (after a change in the panel menu)."""
    if _thread_id:
        ctypes.windll.user32.PostThreadMessageW(_thread_id, WM_APP_RELOAD, 0, 0)
