"""hotkeys.py: Pixie's global hotkeys (they work on top of UE and any other window).

  * mic_mute_hotkey (Ctrl+Alt+M by default): turn the microphone off/on;
  * ptt_hotkey      (Ctrl+Shift+Space by default): push-to-talk — hold to talk, release to stop
    (push-to-talk mode in Settings: the microphone listens only while this shortcut is held down);
  * panel_hotkey    (Ctrl+Alt+P by default): show/hide the floating panel;
  * undo_hotkey     (Ctrl+Alt+Z by default): undo Pixie's last action;
  * brain_hotkey    (Ctrl+Alt+B by default): show/hide the second-brain window.

WinAPI RegisterHotKey in a separate thread with its own message queue for the tap-style shortcuts: no
third-party libraries and no hooking of the whole keyboard. Push-to-talk needs the key-up edge, which
RegisterHotKey does not report, so it is polled with GetAsyncKeyState in a second small thread (25 ms).
The shortcuts are changed in the panel menu (right click) or in Settings, which then call reload().
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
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
_ptt_thread: threading.Thread | None = None
_ptt_stop = threading.Event()
_thread_id = 0
_status: dict[str, str] = {}   # action -> "" (ok) or an error text (taken by another application)
PTT_POLL_SEC = 0.025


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


_PRETTY_NAMES = {
    "ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win", "cmd": "Win",
    "space": "Space", "enter": "Enter", "tab": "Tab", "esc": "Esc", "escape": "Esc", "backspace": "Backspace",
    "insert": "Insert", "delete": "Delete", "home": "Home", "end": "End", "pageup": "PgUp", "pagedown": "PgDn",
    "up": "Up", "down": "Down", "left": "Left", "right": "Right", "pause": "Pause", "scrolllock": "ScrollLock",
}


def pretty(combo: str) -> str:
    """'ctrl+shift+space' -> 'Ctrl+Shift+Space' (for the panel, Settings and the second-brain window)."""
    parts = []
    for part in str(combo).split("+"):
        key = part.strip()
        if not key:
            continue
        low = key.lower()
        if low in _PRETTY_NAMES:
            parts.append(_PRETTY_NAMES[low])
        else:
            parts.append(key.upper())
    return "+".join(parts)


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


# ---------------------------------------------------------------------------
# Push-to-talk (hold to talk): the mode needs the key-up edge, so it is polled
# ---------------------------------------------------------------------------

# Virtual keys of the modifier bits used by parse(): ctrl, alt, shift, win.
_MOD_VKS = (
    (MOD_CONTROL, (0x11,)),        # VK_CONTROL
    (MOD_ALT, (0x12,)),            # VK_MENU
    (MOD_SHIFT, (0x10,)),          # VK_SHIFT
    (MOD_WIN, (0x5B, 0x5C)),       # VK_LWIN, VK_RWIN
)


def ptt_is_down(combo: str, is_down) -> bool:
    """Is the push-to-talk shortcut held down right now?

    `is_down(vk) -> bool` is injected (GetAsyncKeyState in production, a fake in tests). The trigger key and
    every modifier named in the shortcut must be down.
    """
    parsed = parse(combo)
    if not parsed:
        return False
    mods, vk = parsed
    for bit, vks in _MOD_VKS:
        if mods & bit and not any(is_down(code) for code in vks):
            return False
    return bool(is_down(vk))


def _async_key_down(vk: int) -> bool:
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(int(vk)) & 0x8000)
    except Exception:
        return False


def _ptt_loop() -> None:
    combo, combo_at = "", 0.0
    warned = ""
    while not _ptt_stop.wait(PTT_POLL_SEC):
        try:
            if audio_control.voice_mode() != "ptt":
                audio_control.set_ptt_held(False)
                _ptt_stop.wait(0.2)      # no push-to-talk now: check again a few times a second
                continue
            now = time.monotonic()
            if now - combo_at > 1.0:       # pick up a hotkey changed in Settings / the panel menu
                combo = str(audio_control.hotkeys().get("ptt") or "")
                combo_at = now
            if not parse(combo):
                if warned != combo:
                    warned = combo
                    _status["ptt"] = f"invalid hotkey '{combo}'"
                    logger.warning("Hotkey ptt: invalid combination %r", combo)
                audio_control.set_ptt_held(False)
                continue
            if warned:
                warned = ""
                _status["ptt"] = ""
            audio_control.set_ptt_held(ptt_is_down(combo, _async_key_down))
        except Exception as exc:
            logger.debug("Push-to-talk listener: %s", exc)


def start() -> None:
    global _thread, _ptt_thread
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_loop, name="pixie-hotkeys", daemon=True)
        _thread.start()
    if _ptt_thread is None or not _ptt_thread.is_alive():
        _ptt_stop.clear()
        _ptt_thread = threading.Thread(target=_ptt_loop, name="pixie-ptt", daemon=True)
        _ptt_thread.start()


def stop() -> None:
    """Stops the push-to-talk listener (tests, shutdown)."""
    _ptt_stop.set()


def reload() -> None:
    """Re-read the shortcuts from config.json (after a change in the panel menu or in Settings)."""
    if _thread_id:
        ctypes.windll.user32.PostThreadMessageW(_thread_id, WM_APP_RELOAD, 0, 0)
