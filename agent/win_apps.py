"""win_apps.py — open installed programs and websites, focus windows reliably.

Why this exists:
  * "Open Discord" used to go through `execute_terminal_command("start discord")`. That only works
    for programs on PATH; for everything else the model fell back to the browser and opened the
    web version even when the desktop app was installed. `open_app` finds the program the way the
    Start menu does (Get-StartApps: desktop + Microsoft Store apps, plus desktop shortcuts),
    launches the desktop version, waits for its window and brings it to the front.
  * Windows refuses `SetForegroundWindow` from a background process (Pixie's agent never receives
    the user's keyboard input), so focus silently stayed on the old window and `type_text` pasted
    into the wrong place. `force_foreground` uses AttachThreadInput plus a harmless Shift tap and
    then CHECKS the result instead of reporting success blindly.
  * Websites go through `open_url` (default browser, new tab) instead of hotkeys typed into
    whatever browser window happens to be active.
"""

from __future__ import annotations

import ctypes
import difflib
import json
import logging
import os
import re
import subprocess
import time
import urllib.parse
from ctypes import wintypes
from pathlib import Path

logger = logging.getLogger("pixie")

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

SW_RESTORE = 9
VK_SHIFT = 0x10
KEYEVENTF_KEYUP = 0x2
_SHELL_CLASSES = {"Shell_TrayWnd", "Progman", "WorkerW", "Shell_SecondaryTrayWnd"}
_CACHE_TTL = 300.0
_apps_cache: dict = {"time": 0.0, "apps": []}

_TRANSLIT = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z",
    "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya", "і": "i", "ї": "yi", "є": "ye",
})


# ---------------------------------------------------------------------------
# Windows
# ---------------------------------------------------------------------------

def _title(hwnd) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _pid(hwnd) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _exe(pid: int) -> str:
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(handle)


def top_windows() -> list[tuple[int, str]]:
    """Visible, titled top-level windows (not tool windows / cloaked), in z-order."""
    found: list[tuple[int, str]] = []
    proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def handler(hwnd, _):
        if user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4):  # GW_OWNER: skip owned popups
            title = _title(hwnd)
            if title and _class(hwnd) not in _SHELL_CLASSES and not _cloaked(hwnd):
                found.append((hwnd, title))
        return True

    user32.EnumWindows(proc(handler), 0)
    return found


def _cloaked(hwnd) -> bool:
    try:
        value = ctypes.c_int(0)
        ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(value), ctypes.sizeof(value))
        return bool(value.value)
    except Exception:
        return False


def foreground_info() -> dict:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return {"hwnd": 0, "title": "", "ours": False, "shell": True}
    return {
        "hwnd": hwnd,
        "title": _title(hwnd),
        "ours": _pid(hwnd) == os.getpid(),
        "shell": _class(hwnd) in _SHELL_CLASSES,
    }


def force_foreground(hwnd) -> bool:
    """Bring a window to the front from a background process and verify it actually happened."""
    if not hwnd:
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    for attempt in range(3):
        fg = user32.GetForegroundWindow()
        our_thread = kernel32.GetCurrentThreadId()
        fg_thread = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = bool(fg_thread and fg_thread != our_thread and user32.AttachThreadInput(our_thread, fg_thread, True))
        try:
            if attempt:
                # Injected input makes us "the process that received the last input event", which
                # lifts the foreground lock. Shift alone does nothing in any app (unlike Alt → menus).
                user32.keybd_event(VK_SHIFT, 0, 0, 0)
                user32.keybd_event(VK_SHIFT, 0, KEYEVENTF_KEYUP, 0)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(our_thread, fg_thread, False)
        time.sleep(0.12)
        if user32.GetForegroundWindow() == hwnd:
            return True
    return user32.GetForegroundWindow() == hwnd


def find_window(title_part: str) -> tuple[int, str] | None:
    """Window by part of its title, or by its program name (e.g. 'notepad' → 'Безымянный — Блокнот')."""
    needle = title_part.strip().lower()
    if not needle:
        return None
    windows = top_windows()
    for hwnd, title in windows:
        if needle in title.lower():
            return hwnd, title
    key = _norm(needle)
    for hwnd, title in windows:
        exe = _norm(_exe(_pid(hwnd)).rsplit(".", 1)[0])
        if exe and (key == exe or key in exe or exe in key):
            return hwnd, title
    return None


def focus(title_part: str) -> str:
    hit = find_window(title_part)
    if not hit:
        return f"❌ Window «{title_part}» not found. If the program is not running, open it with open_app."
    hwnd, title = hit
    if force_foreground(hwnd):
        return f"✅ Active window: «{title}»"
    return (f"❌ Windows did not allow switching to «{title}» (the window is flashing on the taskbar). "
            "Ask the user to click it, then continue.")


# ---------------------------------------------------------------------------
# Installed apps
# ---------------------------------------------------------------------------

def _norm(text: str) -> str:
    return re.sub(r"[^0-9a-zа-яёіїє]+", "", text.lower())


def _variants(text: str) -> set[str]:
    base = _norm(text)
    return {v for v in (base, base.translate(_TRANSLIT)) if v}


def _shortcut_apps() -> list[dict]:
    """Desktop shortcuts (some programs live only there, not in the Start menu)."""
    apps = []
    dirs = [Path(os.environ.get("USERPROFILE", "")) / "Desktop",
            Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop",
            Path(os.environ.get("OneDrive", "~")) / "Desktop"]
    for folder in dirs:
        try:
            for item in folder.glob("*.lnk"):
                apps.append({"name": item.stem, "target": str(item)})
            for item in folder.glob("*.url"):
                apps.append({"name": item.stem, "target": str(item)})
        except Exception:
            continue
    return apps


def installed_apps(refresh: bool = False) -> list[dict]:
    if not refresh and _apps_cache["apps"] and time.time() - _apps_cache["time"] < _CACHE_TTL:
        return _apps_cache["apps"]
    apps: list[dict] = []
    try:
        cmd = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
               "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress")
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout.strip()
        data = json.loads(out) if out else []
        if isinstance(data, dict):
            data = [data]
        for item in data:
            name, app_id = item.get("Name") or "", item.get("AppID") or ""
            if name and app_id:
                apps.append({"name": name, "app_id": app_id})
    except Exception as exc:
        logger.warning("Get-StartApps failed: %s", exc)
    apps.extend(_shortcut_apps())
    _apps_cache.update(time=time.time(), apps=apps)
    return apps


_NOISE = ("uninstall", "удал", "readme", "help", "справк", "website", "веб-сайт", "documentation", "release notes")


def match_apps(query: str, apps: list[dict] | None = None) -> list[tuple[float, dict]]:
    apps = installed_apps() if apps is None else apps
    q_variants = _variants(query)
    noisy_query = any(n in query.lower() for n in _NOISE)
    scored = []
    for app in apps:
        name = app["name"]
        if not noisy_query and any(n in name.lower() for n in _NOISE):
            continue
        best = 0.0
        for q in q_variants:
            for n in _variants(name):
                if q == n:
                    score = 1.0
                elif n.startswith(q) or q.startswith(n):
                    score = 0.93
                elif q in n:
                    score = 0.86
                else:
                    score = difflib.SequenceMatcher(None, q, n).ratio() * 0.9
                best = max(best, score)
        # System programs have localized names («Блокнот» in Russian Windows), but the model often calls them
        # by English names ("notepad"): the app ID / exe path contains the English name.
        for piece in re.split(r"[\\/!_.\s]+", app.get("app_id", "") or app.get("target", "")):
            piece = _norm(piece)
            if len(piece) >= 4 and piece not in ("microsoft", "windows", "program", "files", "app", "exe", "lnk"):
                for q in q_variants:
                    if q == piece or (len(q) >= 5 and q in piece):
                        best = max(best, 0.88)
        if best >= 0.5:
            scored.append((best - len(name) * 0.0005, app))   # tie-break: the shorter name
    scored.sort(key=lambda t: -t[0])
    return scored


def _launch(app: dict) -> None:
    if app.get("app_id"):
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app['app_id']}"],
                         creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        os.startfile(app["target"])  # noqa: S606 — a shortcut the user has on their own desktop


def _wait_window(before: set[int], name: str, timeout: float = 12.0) -> tuple[int, str] | None:
    deadline = time.monotonic() + timeout
    key = _norm(name)
    while time.monotonic() < deadline:
        time.sleep(0.3)
        for hwnd, title in top_windows():
            if hwnd not in before and _pid(hwnd) != os.getpid():
                return hwnd, title
        # The app was already running and just re-activated its existing window.
        fg = user32.GetForegroundWindow()
        if fg and _pid(fg) != os.getpid():
            title, exe = _title(fg), _norm(_exe(_pid(fg)).rsplit(".", 1)[0])
            if title and (key in _norm(title) or (exe and (exe in key or key in exe))):
                return fg, title
    return None


def open_app(name: str) -> str:
    name = (name or "").strip()
    if not name:
        return "❌ Give the program name."
    matches = match_apps(name)
    if not matches or matches[0][0] < 0.75:
        matches = match_apps(name, installed_apps(refresh=True))
    if not matches or matches[0][0] < 0.75:
        near = ", ".join(a["name"] for _, a in matches[:5]) or "—"
        return (f"❌ Program «{name}» was not found among installed apps (Start menu and desktop shortcuts). "
                f"Similar: {near}. Do not open a website yourself: ask the user whether to open the web version.")
    app = matches[0][1]
    before = {hwnd for hwnd, _ in top_windows()}
    try:
        _launch(app)
    except Exception as exc:
        return f"❌ Could not start «{app['name']}»: {exc}"
    hit = _wait_window(before, app["name"])
    if not hit:
        return (f"✅ «{app['name']}» started, but its window has not appeared yet (the program may still be loading "
                "or went to the tray). Call focus_window before typing.")
    hwnd, title = hit
    if force_foreground(hwnd):
        return f"✅ Opened «{app['name']}», active window «{title}»: you can type right away."
    return f"✅ Opened «{app['name']}» (window «{title}»), but Windows did not let it become active."


# ---------------------------------------------------------------------------
# Websites
# ---------------------------------------------------------------------------

def open_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return "❌ Give the website address."
    if not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
        url = "https://" + url
    if not re.match(r"^https?://", url, re.I):
        return "❌ I only open http:// and https:// addresses."
    # Spaces and non-ASCII text in the query (youtube.com/results?search_query=котики смешные): encode them.
    url = urllib.parse.quote(url.strip(), safe=":/?&=#%+@,;~!$'()*[]")
    try:
        os.startfile(url)  # noqa: S606 — default browser, new tab
    except Exception as exc:
        return f"❌ Could not open {url}: {exc}"
    return f"✅ Opened in the default browser, in a new tab: {url}"
