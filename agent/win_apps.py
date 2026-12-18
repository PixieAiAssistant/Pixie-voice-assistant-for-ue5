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
import sys
import time
import urllib.parse
from ctypes import wintypes
from pathlib import Path

logger = logging.getLogger("pixie")

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
try:
    # Explicit prototypes: HANDLE values are 64-bit, the default c_int restype truncated them.
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                    ctypes.POINTER(wintypes.DWORD)]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
except Exception:
    pass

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


# Windows Pixie opened (query/app name -> hwnd, title). A localized UWP app has a Russian title («Калькулятор»)
# while the model asks for 'Calculator'; remembering the window it just opened makes focus/type/close find it.
_recent_windows: dict[str, tuple[float, int, str]] = {}
_APP_FRAME_HOSTS = ("applicationframehost.exe", "applicationframehost")
_WEB_MARKERS = re.compile(r"\b(web|веб|online|онлайн|site|сайт)\b", re.IGNORECASE)


def _window_alive(hwnd) -> bool:
    try:
        return bool(hwnd) and bool(user32.IsWindow(hwnd)) and bool(user32.IsWindowVisible(hwnd))
    except Exception:
        return False


def _remember_window(name: str, hwnd, title: str) -> None:
    key = _norm(name)
    if key and hwnd:
        _recent_windows[key] = (time.time(), int(hwnd), title or "")


def _uwp_child_pid(hwnd) -> int:
    """UWP apps (Calculator, Notepad, Photos) live inside ApplicationFrameHost.exe; the real process is the
    CoreWindow child. Without this, the exe of a UWP window looked like 'ApplicationFrameHost.exe'."""
    found: list[int] = []
    proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def handler(child, _):
        try:
            if _class(child) == "Windows.UI.Core.CoreWindow":
                pid = _pid(child)
                if pid:
                    found.append(pid)
                    return False
        except Exception:
            pass
        return True

    try:
        user32.EnumChildWindows(hwnd, proc(handler), 0)
    except Exception:
        pass
    return found[0] if found else 0


def window_pid(hwnd) -> int:
    """The PID of the real app behind a window (UWP child process instead of ApplicationFrameHost)."""
    pid = _pid(hwnd)
    try:
        exe = _exe(pid).lower()
    except Exception:
        exe = ""
    if not exe or exe in _APP_FRAME_HOSTS:
        child = _uwp_child_pid(hwnd)
        if child:
            return child
    return pid


def find_window(title_part: str) -> tuple[int, str] | None:
    """Window by part of its title, by its program/exe name, or the window Pixie opened for this app a minute ago."""
    needle = (title_part or "").strip().lower()
    if not needle:
        return None
    now = time.time()
    for key in {_norm(title_part), needle}:
        hit = _recent_windows.get(key)
        if hit and now - hit[0] < 1800 and _window_alive(hit[1]):
            return hit[1], _title(hit[1]) or hit[2]
    windows = top_windows()
    for hwnd, title in windows:
        if needle in title.lower():
            return hwnd, title
    keys = _variants(title_part)
    for hwnd, title in windows:
        pid = window_pid(hwnd)
        exe = _norm(_exe(pid).rsplit(".", 1)[0]) if pid else ""
        if exe and any(k == exe or k in exe or exe in k for k in keys):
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
        except Exception:
            continue
    return apps


# Friendly names for programs registered only in the registry (no Start-menu entry to read the name from).
_EXE_NAMES = {
    "chrome": "Google Chrome", "msedge": "Microsoft Edge", "firefox": "Mozilla Firefox", "opera": "Opera",
    "brave": "Brave", "yandex": "Yandex Browser", "browser": "Yandex Browser", "vivaldi": "Vivaldi",
    "code": "Visual Studio Code", "vlc": "VLC media player", "7zfm": "7-Zip File Manager",
    "devenv": "Visual Studio", "adguardvpn": "AdGuard VPN", "powershell": "Windows PowerShell",
    "pwsh": "PowerShell 7", "notepad": "Notepad", "calc": "Calculator", "spotify": "Spotify",
    "telegram": "Telegram", "discord": "Discord", "steam": "Steam", "obs64": "OBS Studio",
    "mspaint": "Paint", "explorer": "File Explorer", "taskmgr": "Task Manager", "cmd": "Command Prompt",
    "wt": "Windows Terminal", "wmplayer": "Windows Media Player", "tabtip": "Touch Keyboard",
}
_REG_APP_PATHS = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"


def _registry_app_paths() -> list[dict]:
    """Programs from the 'App Paths' registry keys: the key's default value is the exe path.
    Some installers create no Start-menu shortcut (Chrome on this PC), so Get-StartApps never lists them and
    open_app answered 'not installed' — after which the web version in a browser looked like the only option.
    Launching the exe directly keeps desktop programs desktop."""
    found: list[dict] = []
    try:
        import winreg
    except ImportError:
        return found
    views = []
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (getattr(winreg, "KEY_WOW64_64KEY", 0), getattr(winreg, "KEY_WOW64_32KEY", 0), 0):
            views.append((root, winreg.KEY_READ | view))
    seen: set[str] = set()
    for root, flags in views:
        try:
            base = winreg.OpenKey(root, _REG_APP_PATHS, 0, flags)
        except OSError:
            continue
        try:
            index = 0
            while True:
                try:
                    sub = winreg.EnumKey(base, index)
                except OSError:
                    break
                index += 1
                try:
                    with winreg.OpenKey(base, sub) as key:
                        path, _kind = winreg.QueryValueEx(key, "")
                except OSError:
                    continue
                path = str(path or "").strip().strip('"')
                if not path.lower().endswith(".exe"):
                    continue
                if "\\windowsapps\\" in path.lower():
                    continue   # Store apps live in an ACL-protected folder: they are launched by AppID (Start menu)
                try:
                    if not Path(path).is_file():
                        continue
                except OSError:
                    continue
                norm = path.lower()
                if norm in seen:
                    continue
                seen.add(norm)
                stem = Path(path).stem
                name = _EXE_NAMES.get(_norm(stem)) or stem
                found.append({"name": name, "target": path, "exe": stem})
        finally:
            try:
                winreg.CloseKey(base)
            except OSError:
                pass
    return found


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
                entry = {"name": name, "app_id": app_id}
                if re.match(r"^[a-z][a-z0-9+.-]*://", app_id, re.IGNORECASE):
                    entry["web"] = True   # a Start-menu website entry, not a program
                apps.append(entry)
    except Exception as exc:
        logger.warning("Get-StartApps failed: %s", exc)
    apps.extend(_shortcut_apps())
    apps.extend(_registry_app_paths())
    _apps_cache.update(time=time.time(), apps=apps)
    return apps


_NOISE = ("uninstall", "удал", "readme", "help", "справк", "website", "web site", "веб-сайт", "documentation",
          "release notes", "faq", "часто задаваемые")

# Common ways users/models name programs (including Russian), mapped to the real installed-app names.
_ALIASES: dict[str, tuple[str, ...]] = {
    "проводник": ("File Explorer", "explorer"), "provodnik": ("File Explorer", "explorer"),
    "explorer": ("File Explorer", "explorer"),
    "настройки": ("Settings",), "параметры": ("Settings",), "nastroyki": ("Settings",),
    "диспетчер задач": ("Task Manager",), "task manager": ("Task Manager",), "taskmgr": ("Task Manager",),
    "командная строка": ("Command Prompt",), "cmd": ("Command Prompt",), "command prompt": ("Command Prompt",),
    "терминал": ("Terminal",), "terminal": ("Terminal",),
    "vs code": ("Visual Studio Code", "Visual Studio Code"), "vscode": ("Visual Studio Code",),
    "вс код": ("Visual Studio Code",), "vs code insiders": ("Visual Studio Code Insiders",),
    "хром": ("Google Chrome", "Chrome", "chrome"), "chrome": ("Google Chrome", "Chrome", "chrome"),
    "google chrome": ("Google Chrome", "Chrome", "chrome"), "гугл хром": ("Google Chrome", "Chrome", "chrome"),
    "браузер": ("Google Chrome", "Chrome", "Microsoft Edge", "Yandex Browser"),
    "browser": ("Google Chrome", "Chrome", "Microsoft Edge", "Yandex Browser"),
    "edge": ("Microsoft Edge", "MSEdge", "msedge"), "эдж": ("Microsoft Edge", "MSEdge", "msedge"),
    "яндекс": ("Yandex Browser", "Yandex"), "yandex": ("Yandex Browser", "Yandex"),
    "яндекс браузер": ("Yandex Browser", "Yandex"), "yandex browser": ("Yandex Browser", "Yandex"),
    "опера": ("Opera",), "opera": ("Opera",),
    "фаерфокс": ("Mozilla Firefox", "Firefox"), "firefox": ("Mozilla Firefox", "Firefox"),
    "телеграм": ("Telegram", "Telegram Desktop"), "telegram": ("Telegram", "Telegram Desktop"),
    "тг": ("Telegram", "Telegram Desktop"),
    "дискорд": ("Discord",), "discord": ("Discord",),
    "стим": ("Steam",), "steam": ("Steam",),
    "блокнот": ("Notepad", "Блокнот"), "notepad": ("Notepad", "Блокнот"),
    "калькулятор": ("Calculator", "Калькулятор"), "calculator": ("Calculator", "Калькулятор"),
    "ножницы": ("Snipping Tool", "ScreenSketch"), "snipping tool": ("Snipping Tool", "ScreenSketch"),
    "фотографии": ("Photos",), "photos": ("Photos",),
    "погода": ("Weather",), "weather": ("Weather",),
    "панель управления": ("Control Panel",), "control panel": ("Control Panel",),
    "ворд": ("Microsoft Word", "Word"), "word": ("Microsoft Word", "Word"),
    "эксель": ("Microsoft Excel", "Excel"), "excel": ("Microsoft Excel", "Excel"),
    "обсидиан": ("Obsidian",), "obsidian": ("Obsidian",),
    "фотошоп": ("Adobe Photoshop",), "photoshop": ("Adobe Photoshop",),
}


def _alias_targets(query: str) -> list[str]:
    q = _norm(query)
    out: list[str] = []
    if not q:
        return out
    for key, targets in _ALIASES.items():
        if q == _norm(key):
            for target in targets:
                if target not in out:
                    out.append(target)
    return out


# Vendor words that say nothing about WHICH program it is: "Microsoft Word" vs "Microsoft To Do" matched 0.75+
# by their shared "microsoft" part (open_app('Word') launched To Do). Compared on the core words instead.
_VENDOR_WORDS = {"microsoft", "google", "windows", "adobe", "nvidia", "mozilla", "logitech", "steelseries",
                 "epic", "games", "apple", "samsung", "intel", "amd", "realtek", "razer", "corsair", "sony",
                 "corporation", "inc", "ltd", "studio", "desktop", "store"}


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^0-9a-zа-яёіїє]+", str(text or "").lower()) if t]


def _forms(text: str) -> set[str]:
    """Whole name and its vendor-stripped core, each in the original and transliterated spelling."""
    toks = _tokens(text)
    core = [t for t in toks if t not in _VENDOR_WORDS] or toks
    out: set[str] = set()
    for words in (toks, core):
        joined = "".join(words)
        if joined:
            out.add(joined)
            out.add(joined.translate(_TRANSLIT))
    return out


def _token_forms(text: str) -> set[str]:
    out: set[str] = set()
    for tok in _tokens(text):
        if tok in _VENDOR_WORDS:
            continue
        out.add(tok)
        out.add(tok.translate(_TRANSLIT))
    return out


def _name_score(q_variants: set[str], name: str) -> float:
    best = 0.0
    forms = _forms(name)
    tokens = _token_forms(name)
    for q in q_variants:
        if not q:
            continue
        for n in forms:
            if q == n:
                score = 1.0
            elif n.startswith(q) or q.startswith(n):
                score = 0.93
            elif q in n:
                score = 0.86
            else:
                ratio = difflib.SequenceMatcher(None, q, n).ratio()
                score = ratio * 0.9 if ratio >= 0.86 else 0.0   # near-typos only
            best = max(best, score)
        for tok in tokens:
            if q == tok:
                score = 0.95
            elif len(q) >= 4 and len(tok) >= 4 and (tok.startswith(q) or q.startswith(tok)):
                score = 0.9
            elif len(q) >= 4 and len(tok) >= 5 and q in tok:
                score = 0.84
            elif len(q) >= 4 and len(tok) >= 4:
                ratio = difflib.SequenceMatcher(None, q, tok).ratio()
                score = ratio * 0.9 if ratio >= 0.88 else 0.0
            else:
                score = 0.0
            best = max(best, score)
    return best


def match_apps(query: str, apps: list[dict] | None = None) -> list[tuple[float, dict]]:
    apps = installed_apps() if apps is None else apps
    q_variants = set(_variants(query))
    for target in _alias_targets(query):
        q_variants |= _variants(target)
        q_variants |= _forms(target)
        q_variants |= _token_forms(target)
    noisy_query = any(n in query.lower() for n in _NOISE)
    scored = []
    for app in apps:
        name = app["name"]
        if not noisy_query and any(n in name.lower() for n in _NOISE):
            continue
        if app.get("web") and not noisy_query:
            continue   # a website shortcut in the Start menu is never "the installed program"
        best = _name_score(q_variants, name)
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
    keys = _variants(name)
    while time.monotonic() < deadline:
        time.sleep(0.3)
        for hwnd, title in top_windows():
            if hwnd not in before and _pid(hwnd) != os.getpid():
                return hwnd, title
        # The app was already running and just re-activated its existing window.
        fg = user32.GetForegroundWindow()
        if fg and _pid(fg) != os.getpid():
            title = _title(fg)
            pid = window_pid(fg)
            exe = _norm(_exe(pid).rsplit(".", 1)[0]) if pid else ""
            if title and any(k in _norm(title) or (exe and (exe in k or k in exe)) for k in keys):
                return fg, title
    return None


def open_app(name: str) -> str:
    name = (name or "").strip()
    if not name:
        return "❌ Give the program name."
    if _WEB_MARKERS.search(name):
        # "открой дискорд веб": this is a website request, not a desktop program (never fall back to a browser here).
        return (f"❌ «{name}» is a web-version request, so no desktop program was launched and no browser was opened. "
                "For a website use open_url (for example https://web.telegram.org or https://discord.com/app).")
    matches = match_apps(name)
    if not matches or matches[0][0] < 0.75:
        matches = match_apps(name, installed_apps(refresh=True))
    if not matches or matches[0][0] < 0.75:
        near = ", ".join(dict.fromkeys(a["name"] for s, a in matches[:5] if s >= 0.6)) or "—"
        return (f"❌ Program «{name}» was not found among installed apps (Start menu, desktop shortcuts and registry "
                f"App Paths). Similar: {near}. Do NOT open a website or browser yourself: tell the user the desktop "
                "program is not installed and ASK whether to open the web version (then use open_url).")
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
    _remember_window(app["name"], hwnd, title)
    _remember_window(name, hwnd, title)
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


# ---------------------------------------------------------------------------
# Closing apps (verified)
# ---------------------------------------------------------------------------

def _windows_matching(name: str) -> list[tuple[int, str, int, str]]:
    """[(hwnd, title, pid, exe)] of visible windows whose title or program name matches."""
    needle = (name or "").strip().lower()
    if not needle:
        return []
    keys = _variants(name)
    hits: list[tuple[int, str, int, str]] = []
    seen: set[int] = set()
    for hwnd, title in top_windows():
        pid = window_pid(hwnd)
        exe_stem = _exe(pid).rsplit(".", 1)[0] if pid else ""
        exe = _norm(exe_stem)
        if needle in title.lower() or (exe and any(k == exe or k in exe or exe in k for k in keys)):
            if hwnd not in seen:
                seen.add(hwnd)
                hits.append((hwnd, title, pid, exe_stem))
    return hits


def _kill_pid(pid: int, exe: str = "") -> tuple[bool, str]:
    """taskkill one PID. Only a real 'SUCCESS' counts: taskkill also exits 0 with 'No tasks running'."""
    if not pid:
        return False, "no process id"
    try:
        proc = subprocess.run(["taskkill", "/pid", str(pid), "/f"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
        out = ((proc.stdout or "") + " " + (proc.stderr or "")).strip()
        upper = out.upper()
        ok = proc.returncode == 0 and "SUCCESS" in upper and "NO TASKS" not in upper
        return ok, out[:160]
    except Exception as exc:
        return False, str(exc)


def _wait_until_gone(hwnds: list[int], timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not any(_window_alive(hwnd) for hwnd in hwnds):
            return True
        time.sleep(0.12)
    return not any(_window_alive(hwnd) for hwnd in hwnds)


def _kill_processes_by_name(name: str) -> str:
    """Kill processes whose image name matches (English name or translit); returns their exe names."""
    keys = _variants(name)
    try:
        proc = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
                              timeout=10)
        lines = (proc.stdout or "").splitlines()
    except Exception:
        return ""
    killed = []
    for line in lines:
        parts = [p.strip().strip('"') for p in line.split('","')]
        if len(parts) < 2:
            continue
        exe, raw_pid = parts[0], parts[1]
        stem = _norm(exe.rsplit(".", 1)[0])
        if stem and any(k == stem or (len(k) >= 4 and (k in stem or stem in k)) for k in keys):
            pid = int(raw_pid) if raw_pid.isdigit() else 0
            if pid == os.getpid():
                continue
            ok, _detail = _kill_pid(pid, exe)
            if ok:
                killed.append(exe)
    return ", ".join(sorted(set(killed)))


def close_by_name(name: str) -> str:
    """Close a window/process by exe name, title or app name (localized UWP apps too) and verify it closed."""
    name = (name or "").strip()
    if not name:
        return "❌ Give a program or window name (e.g. notepad, Calculator, Блокнот)."
    hits = _windows_matching(name)
    if not hits:
        killed = _kill_processes_by_name(name)
        if killed:
            return f"✅ Closed the process «{killed}»"
        return (f"❌ Window/process «{name}» was not found: nothing was closed (it may already be closed or named "
                "differently). open_app opens programs; focus_window lists the exact window title.")
    killed_titles: list[str] = []
    failed: list[str] = []
    for hwnd, title, pid, exe in hits:
        if pid and pid == os.getpid():
            failed.append(f"{title or exe} (Pixie itself)")
            continue
        ok, detail = _kill_pid(pid, exe)
        if ok:
            killed_titles.append(title or exe or str(pid))
        else:
            failed.append(f"{title or exe}: {detail}")
    still = [title for hwnd, title, _pid_, _exe_ in hits if _window_alive(hwnd)]
    if killed_titles and _wait_until_gone([hwnd for hwnd, *_ in hits]):
        return f"✅ Closed «{', '.join(killed_titles)}» (verified: its window is gone)"
    if killed_titles:
        return (f"⚠️ Sent close to «{', '.join(killed_titles)}», but the window(s) are still open: "
                f"{', '.join(still) or 'unknown'}. Tell the user what the result says.")
    return f"❌ Could not close «{name}»: {'; '.join(failed) or 'Windows refused'}"


# ---------------------------------------------------------------------------
# Paths, console output, system facts
# ---------------------------------------------------------------------------

def resolve_file_path(path: str) -> str:
    """Expand ~, %VARS% and forward slashes; a relative path starts in the user's profile folder, so
    'Downloads/plan.txt' works without knowing the user name (the model used to invent C:\\Users\\username)."""
    text = str(path or "").strip().strip('"').strip("'")
    if not text:
        return ""
    text = os.path.expandvars(text)
    text = os.path.expanduser(text)
    text = text.replace("/", os.sep)
    if not os.path.isabs(text):
        text = os.path.join(os.path.expanduser("~"), text)
    return os.path.normpath(text)


def decode_console_output(data: bytes | str) -> str:
    """Decode cmd/PowerShell output: UTF-8 first, then the OEM code page (cp866 on Russian Windows).
    cmd's echo/type and PowerShell pipes write OEM bytes, which used to show up as '??????'."""
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    if not data:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    candidates: list[str] = []
    try:
        oem = ctypes.windll.kernel32.GetOEMCP()
        if oem:
            candidates.append(f"cp{oem}")
    except Exception:
        pass
    candidates += ["cp866", "cp1251", "mbcs"]
    for enc in candidates:
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def windows_info() -> dict:
    """Facts about this Windows user/system for the system prompt (paths and the real OS version: `ver` prints
    "Windows 10" even on Windows 11, so the model answered Windows 10)."""
    home = os.path.expanduser("~")
    info = {
        "user": os.environ.get("USERNAME") or os.path.basename(home),
        "profile": home,
        "downloads": str(Path(home) / "Downloads"),
        "desktop": str(Path(home) / "Desktop"),
        "documents": str(Path(home) / "Documents"),
        "os": "",
        "build": 0,
    }
    try:
        v = sys.getwindowsversion()
        info["build"] = int(v.build)
        if v.major >= 10 and v.build >= 22000:
            info["os"] = f"Windows 11 (build {v.build})"
        elif v.major >= 10:
            info["os"] = f"Windows 10 (build {v.build})"
        else:
            info["os"] = f"Windows {v.major}.{v.minor} (build {v.build})"
    except Exception:
        info["os"] = sys.platform
    return info
