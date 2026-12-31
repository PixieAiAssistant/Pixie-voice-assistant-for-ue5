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
import shutil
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

# PostMessageW with GetLastError: ERROR_ACCESS_DENIED (5) = UIPI, the window belongs to an elevated process.
_u32e = ctypes.WinDLL("user32", use_last_error=True)
try:
    _u32e.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _u32e.PostMessageW.restype = wintypes.BOOL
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


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]


def process_table() -> dict[int, tuple[int, str]]:
    """{pid: (parent pid, exe name in lower case)} of every running process; {} when Windows did not answer."""
    table: dict[int, tuple[int, str]] = {}
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        snap = k32.CreateToolhelp32Snapshot(2, 0)      # TH32CS_SNAPPROCESS
        if not snap or snap == ctypes.c_void_p(-1).value:
            return {}
        try:
            entry = _PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(entry)
            more = k32.Process32FirstW(snap, ctypes.byref(entry))
            while more:
                table[int(entry.th32ProcessID)] = (int(entry.th32ParentProcessID), entry.szExeFile.lower())
                more = k32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            k32.CloseHandle(snap)
    except Exception as exc:
        logger.warning("process table: %s", exc)
    return table


# Programs Pixie runs for herself (the second brain, commands, content tools). Everything else under her process is a
# program she opened FOR THE USER.
_HELPER_EXES = {"claude", "codex", "gemini", "opencode", "node", "npm", "npx", "bun", "cmd", "powershell", "pwsh",
                "conhost", "openconsole", "python", "pythonw", "py", "git", "blender", "ffmpeg", "taskkill"}


def own_process_tree(root: int, table: dict[int, tuple[int, str]] | None = None,
                     with_windows: set[int] | None = None) -> list[int]:
    """The agent process `root` and the helpers under it, WITHOUT the programs she opened for the user.

    Windows makes every program Pixie starts (Unreal Editor, Notepad, a game) a child of her process, so
    `taskkill /T` on her closed all of them without saving when the user only pressed Stop."""
    table = process_table() if table is None else table
    if with_windows is None:
        try:
            with_windows = {window_pid(hwnd) for hwnd, _title_ in top_windows()}
        except Exception:
            with_windows = set()
    children: dict[int, list[int]] = {}
    for pid, (parent, _exe_name) in table.items():
        if pid and pid != parent:
            children.setdefault(parent, []).append(pid)
    root_exe = table.get(root, (0, ""))[1]
    me = os.getpid()
    found, seen = [root], {root, me}
    queue = [(root, True)]
    while queue:
        parent, is_pixie = queue.pop()
        for pid in children.get(parent, []):
            if pid in seen:
                continue
            seen.add(pid)
            exe = table[pid][1]
            same = is_pixie and exe == root_exe          # python.exe of a venv starts the real python.exe
            if not same and (pid in with_windows or (is_pixie and exe.rsplit(".", 1)[0] not in _HELPER_EXES)):
                continue                                 # the user's program with everything it started
            found.append(pid)
            queue.append((pid, same))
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


def window_rect(hwnd) -> tuple[int, int, int, int] | None:
    """(left, top, right, bottom) of a window in screen pixels (what the user sees: the DWM frame without the
    invisible resize borders when Windows knows it), or None. Used to read the text of one window."""
    rect = wintypes.RECT()
    try:
        if ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(int(hwnd)), 9, ctypes.byref(rect),
                                                       ctypes.sizeof(rect)) == 0:
            return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
    except Exception:
        pass
    try:
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
    except Exception:
        pass
    return None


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


# What Pixie opened in this session — «закрой всё, что мы открывали» closes exactly that and nothing else:
#   _opened_docs: hwnd -> title of the document Pixie opened there: the title of the window it opened, or the TAB it
#                 added to a Notepad window that was already open. Windows 11 Notepad keeps several documents as tabs
#                 of one window (the window title is the ACTIVE tab's name), so Ctrl+W closes the document the user
#                 sees and the window's other tabs stay.
#   _preexisting: windows that were ALREADY open before open_app (the program was only brought to the front, or Pixie
#                 added a tab to its window): close_opened never closes such a window itself.
# There is no «Pixie's own tab» anywhere: `type_text` writes into the ACTIVE tab of the window it is given. The old
# ownership tracking (its-tab titles, foreign-tab snapshots, Ctrl+Tab hunting) was removed on 2026-12-22: it refused
# to type after Notepad renamed the tab from the user's own pasted text, opened a second Notepad instead, and
# closed the wrong tab of a shared window.
_opened_docs: dict[int, str] = {}
_TABBED_EXES = {"notepad"}
# Launchers (Steam…) that were NOT running before Pixie started a game through them: "закрой всё, что мы открывали"
# must stop them too (UE 5.6 run E3.7/E3.8: Steam kept running while Pixie said everything was closed).
_launchers_started: set[str] = set()
# Windows that were ALREADY open before Pixie's open_app and were only brought to the front ('открой анрил' with the
# editor running): "закрой всё, что мы открывали" must leave them alone. UE 5.5 run E3.7: close_opened closed the
# user's Unreal Editor, which Pixie had merely focused.
_preexisting: set[int] = set()


def _note_preexisting(hwnd, existed: bool) -> None:
    if not hwnd:
        return
    if existed:
        # A second open_app for a window Pixie itself opened earlier only re-activates it: it is still Pixie's.
        if not _opened_by_pixie(hwnd):
            _preexisting.add(int(hwnd))
    else:
        _preexisting.discard(int(hwnd))


def _opened_by_pixie(hwnd) -> bool:
    """True for a window Pixie opened in this session (not one it only brought to the front)."""
    return bool(hwnd) and int(hwnd) in _opened_docs and int(hwnd) not in _preexisting


# Tabs Pixie added to Notepad windows: hwnd -> tab keys, newest last. close_opened closes them one after another while
# the tab on screen is one of them; _opened_docs keeps only the newest title.
_opened_tabs: dict[int, list[str]] = {}


def _track_tab(hwnd, title: str) -> None:
    key = _tab_key(title)
    if hwnd and key:
        _opened_tabs.setdefault(int(hwnd), []).append(key)


def _is_tracked_tab(hwnd, title: str) -> bool:
    key = _tab_key(title)
    return bool(key) and (key in _opened_tabs.get(int(hwnd), []) or key == _tab_key(_opened_docs.get(int(hwnd)) or ""))


def follow_renamed_document(hwnd, before: str, timeout: float = 0.8) -> None:
    """After typing: Notepad renames an untitled tab from its first line, so the title remembered for the tab Pixie
    added stopped matching and close_opened left the note open. Only the remembered title follows the rename — nothing
    is refused or switched because of it."""
    if not hwnd or _exe_stem_of(hwnd) != "notepad" or not _is_tracked_tab(hwnd, before):
        return
    old = _tab_key(before)
    if not _wait_title(hwnd, lambda t: _tab_key(t) != old, timeout) or not _window_alive(hwnd):
        return
    now = _title(hwnd)
    tabs = _opened_tabs.setdefault(int(hwnd), [])
    if old in tabs:
        tabs.remove(old)
    tabs.append(_tab_key(now))
    if _tab_key(_opened_docs.get(int(hwnd)) or "") == old:
        _opened_docs[int(hwnd)] = now


def _exe_stem_of(hwnd) -> str:
    try:
        pid = window_pid(hwnd)
        return (_exe(pid) if pid else "").lower().rsplit(".", 1)[0]
    except Exception:
        return ""


def _tab_key(title: str) -> str:
    """A window title without the 'unsaved' marks: '*Без имени — Блокнот' == 'Без имени — Блокнот'."""
    return re.sub(r"^[\s*●•]+", "", str(title or "")).strip().lower()


_VK = {"ctrl": 0x11, "tab": 0x09, "enter": 0x0D, "esc": 0x1B, "w": 0x57, "shift": 0x10, "n": 0x4E}

# The name Windows 11 Notepad gives a new, empty tab (per UI language).
_UNTITLED = ("без имени", "безымянный", "untitled", "без назви", "sin título", "sin titulo", "sans titre",
             "unbenannt", "senza titolo", "无标题", "शीर्षकहीन")


def _doc_part(title: str) -> str:
    """'*Без имени — Блокнот' -> 'без имени' (the tab's document name without the program name)."""
    text = _tab_key(title)
    for sep in (" — ", " – ", " - "):
        if sep in text:
            return text.rsplit(sep, 1)[0].strip()
    return text


def _is_untitled(title: str) -> bool:
    return any(_doc_part(title).startswith(word) for word in _UNTITLED)


def _title_dirty(title: str) -> bool:
    """True for a tab with unsaved changes («*Без имени — Блокнот», «● notes.txt»)."""
    return str(title or "").lstrip().startswith(("*", "●", "•"))


def _is_program_only_title(title: str) -> bool:
    """'Блокнот' / 'Notepad' alone is the window while Notepad is still loading — not a real tab name."""
    doc = _norm(_doc_part(title))
    return doc in ("notepad", "блокнот", "notepad11", "блокнот11")


def _is_notepad_target(app: dict | None = None, name: str = "") -> bool:
    target = str((app or {}).get("target") or "").lower().rsplit("\\", 1)[-1]
    if target in ("notepad.exe", "notepad"):
        return True
    return _norm(name) in {_norm(v) for v in ("notepad", "блокнот")}


def _ensure_fresh_notepad_tab(hwnd, title: str, force_new: bool = False) -> str:
    """Title of Pixie's OWN new empty tab in this Notepad window, or '' when none could be made.
    UE 5.9 run E1.2 and UE 5.8 run (1.9.2): Notepad restores the user's tabs and renames an untitled tab after the
    first line; the window was caught while its title was still bare «Блокнот», and Pixie reported «a new TAB» that
    never existed. A user's tab with unsaved changes («*Без имени», «*file.txt») is NEVER adopted: a dirty or
    existing tab gets a real Ctrl+N tab, and its settled title is returned for tracking."""
    last, settled = title, time.monotonic()
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        time.sleep(0.15)
        if not _window_alive(hwnd):
            return ""
        now = _title(hwnd)
        if now != last:
            last, settled = now, time.monotonic()
        elif time.monotonic() - settled >= 0.6 and not _is_program_only_title(last):
            break
    clean_untitled = _is_untitled(last) and not _title_dirty(last) and not _is_program_only_title(last)
    if clean_untitled:
        return last
    if not force_foreground(hwnd):
        return ""
    for _ in range(2):
        before_title = _title(hwnd)
        before = _tab_key(before_title)
        before_dirty = _title_dirty(before_title)
        _tap("ctrl", "n")
        # A dirty «*Без имени» and the fresh «Без имени» have the same key (the unsaved mark is ignored): when the
        # old tab was dirty, the clean untitled tab IS the new one even though the key did not change.
        if _wait_title(hwnd, lambda t: (_is_untitled(t) and not _title_dirty(t)
                                        and not _is_program_only_title(t)
                                        and (_tab_key(t) != before or before_dirty)), 2.2) and _window_alive(hwnd):
            current = _title(hwnd)
            if _is_untitled(current) and not _title_dirty(current) and not _is_program_only_title(current):
                return current
        time.sleep(0.2)
    if clean_untitled:
        return last
    return ""


def _tap(*names: str) -> None:
    """Press a key combination (virtual keys: independent of the keyboard layout) and release it."""
    codes = [_VK[n] for n in names]
    for code in codes:
        user32.keybd_event(code, 0, 0, 0)
    for code in reversed(codes):
        user32.keybd_event(code, 0, KEYEVENTF_KEYUP, 0)


def _wait_title(hwnd, predicate, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _window_alive(hwnd) or predicate(_title(hwnd)):
            return True
        time.sleep(0.1)
    return not _window_alive(hwnd) or predicate(_title(hwnd))


# The save question of Windows 11 Notepad lives INSIDE its window (a XAML ContentDialog: no separate window, no owned
# popup), so UI Automation is the only way to know whether it is there. Checked live on Windows 11 (2026-12-22):
# PrimaryButton = Save, SecondaryButton = Don't save, CloseButton = Cancel in every UI language; the classic Notepad
# uses a task dialog with CommandButton_7 (IDNO). The button is pressed through InvokePattern: no keyboard, no focus.
_SAVE_PROMPT_PS = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$A=[System.Windows.Automation.AutomationElement];$D=[System.Windows.Automation.TreeScope]::Descendants
$w=$A::FromHandle([IntPtr]__HWND__)
$n=$null
foreach($id in 'SecondaryButton','CommandButton_7'){
  $c=New-Object System.Windows.Automation.PropertyCondition($A::AutomationIdProperty,$id)
  $n=$w.FindFirst($D,$c); if($n){break}
}
if(-not $n){'NONE';exit}
if(__CLICK__){$n.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke();'CLICKED'}else{'ASKING'}
"""


def _save_prompt(hwnd, dont_save: bool = False) -> str:
    """'asking' | 'none' | 'clicked' (Don't save was pressed) | '' when Windows could not tell."""
    script = _SAVE_PROMPT_PS.replace("__HWND__", str(int(hwnd))).replace("__CLICK__", "$true" if dont_save else "$false")
    try:
        proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                              timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
        lines = decode_console_output(proc.stdout or b"").split()
    except Exception as exc:
        logger.warning("Notepad save question: %s", exc)
        return ""
    word = lines[-1].lower() if lines else ""
    return word if word in ("asking", "none", "clicked") else ""


def close_notepad_tab(hwnd, force: bool = False) -> str:
    """Close the ACTIVE tab of a Windows 11 Notepad window (Ctrl+W — the same as clicking the tab's ×) and verify.
    A tab IS a document there: «закрой важно» with «важно.md» open closes that document, the window's other tabs
    stay. No tab hunting with Ctrl+Tab: the old code looked for «Pixie's own tab», switched tabs and closed the
    first one instead of the named document (2026-12-22 08:13 run: «закрой важно» closed the wrong tab twice).
    The next tab may have the very same title («Без имени»), so an unchanged title proves nothing: the save question
    itself is looked up, and «Don't save» is pressed only on that question — never blind keys, which used to land in
    the user's next document."""
    title = _title(hwnd)
    shown = title.lstrip("*●• ").strip() or "the document"
    if not _window_alive(hwnd):
        return f"✅ «{shown}» is already closed."

    def closed(how: str = "") -> str:
        _forget_tab(hwnd, title)
        rest = "" if not _window_alive(hwnd) else " The other tabs of that window stay open."
        return f"✅ Closed «{shown}»{how} (verified).{rest}"

    dirty = _title_dirty(title)
    # The question may already be on screen from the previous call («close» → «don't save»).
    prompt = _save_prompt(hwnd) if force and dirty else "none"
    if prompt != "asking":
        if not force_foreground(hwnd) or _title(hwnd) != title:
            return (f"❌ Windows did not let Pixie switch to «{title}», so nothing was closed. Ask the user to close it.")
        _tap("ctrl", "w")
        if _wait_title(hwnd, lambda t: t != title, 1.5):
            return closed()
        prompt = _save_prompt(hwnd)
        if prompt == "none" or (not prompt and not dirty):
            return closed()       # no question: the tab is gone and the next one has the same title
    if not force:
        return (f"⚠️ «{shown}» is still open: Notepad asks whether to save changes (the question is in its window). "
                "Ask the user: save it, or close WITHOUT saving (then call window_control action=close_by_name or "
                "close_active with force=true — it answers «Don't save» for this document only).")
    if prompt == "asking" and _save_prompt(hwnd, dont_save=True) == "clicked":
        _wait_title(hwnd, lambda t: t != title, 1.5)
        if not _window_alive(hwnd) or _title(hwnd) != title or _save_prompt(hwnd) == "none":
            return closed(" WITHOUT saving")
    return (f"❌ Could not answer the save question of «{shown}»: ask the user to click «Не сохранять» (Don't save) "
            "in that window.")


def _forget_tab(hwnd, title: str) -> None:
    key = _tab_key(title)
    tabs = _opened_tabs.get(int(hwnd), [])
    if key in tabs:
        tabs.remove(key)
    if _tab_key(_opened_docs.get(int(hwnd)) or "") == key and int(hwnd) in _opened_docs:
        _opened_docs[int(hwnd)] = ""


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


def _program_matches(exe: str, keys: set[str]) -> bool:
    """Does a normalised exe stem mean the program the user named? 'word' -> winword, 'obs' -> obs64, 'vscode' -> code;
    a short exe name inside a longer request is another program ('code notes' is not Code.exe)."""
    if not exe:
        return False
    for k in keys:
        if not k:
            continue
        if k == exe or (len(k) >= 4 and k in exe) or (len(k) == 3 and exe.startswith(k)):
            return True
        if len(exe) >= 3 and exe in k and len(exe) >= 0.6 * len(k):
            return True
    return False


def _program_part(title: str) -> str:
    """'важно.md — Блокнот' -> 'блокнот'; a title without a separator is the program's own name."""
    text = _tab_key(title)
    for sep in (" — ", " – ", " - "):
        if sep in text:
            text = text.rsplit(sep, 1)[1]
            break
    return _norm(text)


def _program_keys(name: str) -> set[str]:
    keys = set(_variants(name))
    for target in _alias_targets(name):
        keys |= _variants(target)
    return keys


def _matches_program(hwnd, keys: set[str], title: str | None = None) -> bool:
    """True when the window belongs to the program named by the localized/translit `keys` (its exe, or the program
    name at the end of the title: «важно.md — Блокнот»)."""
    if title is not None and _program_part(title) in keys:
        return True
    pid = window_pid(hwnd)
    return _program_matches(_norm(_exe(pid).rsplit(".", 1)[0]) if pid else "", keys)


def find_window(title_part: str) -> tuple[int, str] | None:
    """Window by part of its title, by its program/exe name, or the window Pixie opened for this app a minute ago.

    The window that is in front comes FIRST when it matches: focus_window('Впервые в Unreal Engine') followed by
    type_text(window='Блокнот') used to jump back to the Notepad Pixie had opened last, so the text went into
    another document even though the right window had just been brought to the front (2026-12-22 run).
    A window of the named PROGRAM beats one that only mentions the word in its title: with a browser tab
    «How to use Notepad - Google Chrome» in front, type_text(window='Notepad') typed into the browser."""
    needle = (title_part or "").strip().lower()
    if not needle:
        return None
    now = time.time()
    keys = _program_keys(title_part)
    windows = top_windows()
    fg = user32.GetForegroundWindow()
    fg_hit = None
    if fg and _window_alive(fg):
        fg_title = _title(fg)
        if _matches_program(fg, keys, fg_title):
            return fg, fg_title
        if needle in fg_title.lower():
            fg_hit = (fg, fg_title)
    for key in {_norm(title_part), needle}:
        hit = _recent_windows.get(key)
        if hit and now - hit[0] < 1800 and _window_alive(hit[1]):
            return hit[1], _title(hit[1]) or hit[2]
    for hwnd, title in windows:
        if title.strip().lower() == needle:
            return hwnd, title
    for hwnd, title in windows:
        if _matches_program(hwnd, keys, title):
            return hwnd, title
    if fg_hit:
        return fg_hit
    for hwnd, title in windows:
        if needle in title.lower():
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


_WEB_SCHEME = re.compile(r"^(https?|ftp)://", re.IGNORECASE)
# Start-menu entries that are documents (help pages, release notes, web links): launching them opens the browser.
_DOC_EXT = (".htm", ".html", ".url", ".pdf", ".chm", ".txt", ".md", ".rtf")


def _classify(entry: dict) -> dict:
    """Mark what an entry really launches.
    Only http(s) links and documents are 'web' (they open in the browser). Other URL schemes are programs:
    Steam lists every installed game in the Start menu as steam://rungameid/<id>, Epic/Ubisoft/Battle.net use their
    own schemes too — these used to be flagged as websites and skipped, so 'открой доту' answered 'not installed'
    and the model offered (or silently opened) a browser."""
    ref = str(entry.get("app_id") or entry.get("target") or "")
    low = ref.lower()
    if _WEB_SCHEME.match(ref):
        entry["web"] = True
    elif re.match(r"^[a-z][a-z0-9+.-]{1,}://", ref, re.IGNORECASE):
        entry["protocol"] = True
    elif low.endswith(_DOC_EXT):
        entry["web"] = True
    return entry


def _read_url_file(path: Path) -> str:
    """The URL= line of an Internet Shortcut (.url): Steam/Epic desktop game shortcuts are .url files."""
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip().lower().startswith("url="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def _shortcut_apps() -> list[dict]:
    """Desktop shortcuts (some programs live only there, not in the Start menu), including .url game shortcuts."""
    apps = []
    dirs = [Path(os.environ.get("USERPROFILE", "")) / "Desktop",
            Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop",
            Path(os.environ.get("OneDrive", "~")) / "Desktop"]
    seen: set[str] = set()
    for folder in dirs:
        try:
            key = str(folder.resolve()).lower()
        except OSError:
            key = str(folder).lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            for item in folder.glob("*.lnk"):
                apps.append({"name": item.stem, "target": str(item)})
            for item in folder.glob("*.url"):
                url = _read_url_file(item)
                if url:
                    apps.append(_classify({"name": item.stem, "target": url}))
        except Exception:
            continue
    return apps


# System programs that exist on every Windows, launched by their command — the Start menu shows them under
# localized names («Проводник», «Параметры», «Диспетчер задач»), and 'explorer' used to match the
# 'Internet Explorer' folder of IEXPLORE.EXE (which opens Edge, i.e. a browser) instead of File Explorer.
_BUILTINS: tuple[dict, ...] = (
    {"name": "File Explorer", "target": "explorer.exe"},
    {"name": "This PC", "target": "explorer.exe", "args": "shell:MyComputerFolder"},
    {"name": "Recycle Bin", "target": "explorer.exe", "args": "shell:RecycleBinFolder"},
    {"name": "Settings", "target": "ms-settings:"},
    {"name": "Task Manager", "target": "taskmgr.exe"},
    {"name": "Command Prompt", "target": "cmd.exe"},
    {"name": "Control Panel", "target": "control.exe"},
    {"name": "Registry Editor", "target": "regedit.exe"},
    {"name": "Calculator", "target": "calc.exe"},
    {"name": "Notepad", "target": "notepad.exe"},
    {"name": "Paint", "target": "mspaint.exe"},
    {"name": "Device Manager", "target": "devmgmt.msc"},
)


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


_STEAM_SKIP = re.compile(r"redistributable|steamworks|proton|steam linux runtime|dedicated server|\bsdk\b|"
                         r"soundtrack|benchmark", re.IGNORECASE)


def _steam_root() -> Path | None:
    try:
        import winreg
        for root, sub, value in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                                 (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
                                 (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath")):
            try:
                with winreg.OpenKey(root, sub) as key:
                    path = Path(str(winreg.QueryValueEx(key, value)[0]))
                if (path / "steamapps").is_dir():
                    return path
            except OSError:
                continue
    except ImportError:
        pass
    return None


def _steam_library_apps() -> list[dict]:
    """Installed Steam games from the Steam libraries themselves (libraryfolders.vdf + appmanifest_*.acf). A game
    has a Start-menu entry only if the user let Steam create one; without it 'открой <игру>' answered 'not installed'
    and the model offered the browser (the store page) instead of launching the game."""
    root = _steam_root()
    if root is None:
        return []
    libraries = {root / "steamapps"}
    try:
        vdf = (root / "steamapps" / "libraryfolders.vdf").read_text(encoding="utf-8", errors="replace")
        for raw in re.findall(r'"path"\s+"([^"]+)"', vdf):
            libraries.add(Path(raw.replace("\\\\", "\\")) / "steamapps")
    except OSError:
        pass
    apps, seen = [], set()
    for lib in libraries:
        try:
            manifests = list(lib.glob("appmanifest_*.acf"))
        except OSError:
            continue
        for manifest in manifests:
            try:
                text = manifest.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            appid = re.search(r'"appid"\s+"(\d+)"', text)
            name = re.search(r'"name"\s+"([^"]+)"', text)
            if not appid or not name or appid.group(1) in seen or _STEAM_SKIP.search(name.group(1)):
                continue
            seen.add(appid.group(1))
            apps.append({"name": name.group(1), "target": f"steam://rungameid/{appid.group(1)}", "protocol": True,
                         "store": "steam"})
    return apps


def _epic_library_apps() -> list[dict]:
    """Installed Epic Games Store games from the launcher's manifests (launched through the launcher's own URL)."""
    folder = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    apps = []
    try:
        items = list(folder.glob("*.item"))
    except OSError:
        return apps
    for item in items:
        try:
            data = json.loads(item.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        name, app_name = str(data.get("DisplayName") or ""), str(data.get("AppName") or "")
        ns, cat = str(data.get("CatalogNamespace") or ""), str(data.get("CatalogItemId") or "")
        if not name or not app_name or data.get("bIsIncompleteInstall"):
            continue
        if "UE_" in app_name or name.lower().startswith("unreal engine"):
            continue   # engine installs are opened by the Unreal branch of open_app
        target = (f"com.epicgames.launcher://apps/{ns}%3A{cat}%3A{app_name}?action=launch&silent=true"
                  if ns and cat else f"com.epicgames.launcher://apps/{app_name}?action=launch&silent=true")
        apps.append({"name": name, "target": target, "protocol": True, "store": "epic"})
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
                apps.append(_classify({"name": name, "app_id": app_id}))
    except Exception as exc:
        logger.warning("Get-StartApps failed: %s", exc)
    start_menu_ok = bool(apps)
    if not start_menu_ok:
        # Get-StartApps timed out (a cold PowerShell on a slow PC), is blocked by policy, or PowerShell is missing:
        # every Start-menu program then read as "not installed" and the model went to the web version in a browser.
        # The Start-menu folders themselves hold the same shortcuts (classic desktop programs).
        apps.extend(_start_menu_folder_apps())
    apps.extend(_shortcut_apps())
    apps.extend(_registry_app_paths())
    for loader in (_steam_library_apps, _epic_library_apps):
        try:
            known = {_norm(a["name"]) for a in apps}
            apps.extend(a for a in loader() if _norm(a["name"]) not in known)
        except Exception as exc:
            logger.warning("game library scan failed: %s", exc)
    apps.extend(dict(b, builtin=True) for b in _BUILTINS)
    for app in apps:
        _mark_browser_app(app)
    # A failed Get-StartApps is retried after a minute instead of keeping the poorer list for five.
    _apps_cache.update(time=time.time() - (0.0 if start_menu_ok else _CACHE_TTL - 60.0), apps=apps)
    return apps


def _start_menu_folder_apps() -> list[dict]:
    """Shortcuts (.lnk) of the Start-menu folders (all users + this user), without uninstallers and help links."""
    roots = [Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
             Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"]
    found: list[dict] = []
    seen: set[str] = set()
    for root in roots:
        try:
            items = list(root.rglob("*.lnk"))
        except OSError:
            continue
        for item in items[:2000]:
            key = item.stem.lower()
            if key in seen:
                continue
            seen.add(key)
            found.append({"name": item.stem, "target": str(item)})
    return found


# A website installed as an app by a browser (Chrome/Edge/Yandex "Install app" PWAs): it opens in a browser window.
# The real desktop program of the same name must win; when only the web app exists, the result says so.
_BROWSER_APP_ID = re.compile(r"(^|[._])_?crx_[a-p]{32}|chrome_proxy\.exe|msedge_proxy\.exe|--app-id=", re.IGNORECASE)


def _mark_browser_app(app: dict) -> dict:
    ref = " ".join(str(app.get(k) or "") for k in ("app_id", "target", "args"))
    if _BROWSER_APP_ID.search(ref):
        app["browser_app"] = True
    return app


_NOISE = ("uninstall", "удал", "readme", "help", "справк", "website", "web site", "веб-сайт", "documentation",
          "release notes", "faq", "часто задаваемые")

# Common ways users/models name programs (including Russian), mapped to the real installed-app names.
_ALIASES: dict[str, tuple[str, ...]] = {
    # System programs: the English name, the Russian Start-menu name and the built-in launcher (_BUILTINS).
    "проводник": ("File Explorer", "Проводник"), "provodnik": ("File Explorer", "Проводник"),
    "explorer": ("File Explorer", "Проводник"), "file explorer": ("File Explorer", "Проводник"),
    "файлы": ("File Explorer", "Проводник"), "папки": ("File Explorer", "Проводник"),
    "этот компьютер": ("This PC", "Этот компьютер"), "мой компьютер": ("This PC", "Этот компьютер"),
    "компьютер": ("This PC", "Этот компьютер"), "this pc": ("This PC",), "my computer": ("This PC",),
    "корзина": ("Recycle Bin", "Корзина"), "recycle bin": ("Recycle Bin", "Корзина"),
    "настройки": ("Settings", "Настройки", "Параметры"), "параметры": ("Settings", "Настройки", "Параметры"),
    "nastroyki": ("Settings", "Настройки"), "settings": ("Settings", "Настройки", "Параметры"),
    "параметры windows": ("Settings", "Настройки", "Параметры"), "настройки windows": ("Settings", "Настройки"),
    "диспетчер задач": ("Task Manager", "Диспетчер задач"), "task manager": ("Task Manager", "Диспетчер задач"),
    "taskmgr": ("Task Manager", "Диспетчер задач"), "диспетчер": ("Task Manager", "Диспетчер задач"),
    "таск менеджер": ("Task Manager", "Диспетчер задач"), "таскменеджер": ("Task Manager", "Диспетчер задач"),
    "диспетчер устройств": ("Device Manager", "Диспетчер устройств"), "device manager": ("Device Manager",),
    "командная строка": ("Command Prompt", "Командная строка"), "cmd": ("Command Prompt", "Командная строка"),
    "command prompt": ("Command Prompt", "Командная строка"), "консоль": ("Command Prompt", "Командная строка"),
    "панель управления": ("Control Panel", "Панель управления"), "control panel": ("Control Panel",),
    "редактор реестра": ("Registry Editor", "Редактор реестра"), "regedit": ("Registry Editor", "Редактор реестра"),
    "реестр": ("Registry Editor", "Редактор реестра"),
    "calc": ("Calculator", "Калькулятор"), "калк": ("Calculator", "Калькулятор"),
    "пэйнт": ("Paint",), "пейнт": ("Paint",), "паинт": ("Paint",), "paint": ("Paint",), "mspaint": ("Paint",),
    "почта": ("Outlook", "Почта", "Mail"), "mail": ("Outlook", "Почта", "Mail"),
    "магазин": ("Microsoft Store",), "store": ("Microsoft Store",), "microsoft store": ("Microsoft Store",),
    "магазин приложений": ("Microsoft Store",),
    "часы": ("Часы", "Clock", "Alarms & Clock"), "будильник": ("Часы", "Clock", "Alarms & Clock"),
    "таймер": ("Часы", "Clock", "Alarms & Clock"), "clock": ("Clock", "Часы", "Alarms & Clock"),
    "скриншот": ("Snipping Tool", "Ножницы"), "снимок экрана": ("Snipping Tool", "Ножницы"),
    "камера": ("Camera", "Камера"), "camera": ("Camera", "Камера"),
    "медиаплеер": ("Media Player", "Медиаплеер"), "media player": ("Media Player", "Медиаплеер"),
    "терминал": ("Terminal", "Терминал", "Windows Terminal"), "terminal": ("Terminal", "Терминал", "Windows Terminal"),
    "windows terminal": ("Terminal", "Терминал", "Windows Terminal"),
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
    "танки": ("World of Tanks",), "вот": ("World of Tanks",), "wot": ("World of Tanks",),
    "world of tanks": ("World of Tanks",), "мир танков": ("Мир танков", "World of Tanks"),
    "блокнот": ("Notepad", "Блокнот"), "notepad": ("Notepad", "Блокнот"),
    "калькулятор": ("Calculator", "Калькулятор"), "calculator": ("Calculator", "Калькулятор"),
    "ножницы": ("Snipping Tool", "ScreenSketch"), "snipping tool": ("Snipping Tool", "ScreenSketch"),
    "фотографии": ("Photos", "Фотографии"), "фото": ("Photos", "Фотографии"), "photos": ("Photos", "Фотографии"),
    "погода": ("Weather", "Погода"), "weather": ("Weather", "Погода"),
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


# Words that name a KIND of program, not which one: 'task manager' matched 'Debuggable Package Manager' by
# 'manager', 'ножницы' (Snipping Tool) matched 'AMD Bug Report Tool' by 'tool'. They count only as part of the
# whole name, never as a lone matching word.
_GENERIC_WORDS = {"tool", "tools", "manager", "player", "center", "centre", "prompt", "command", "app", "apps",
                  "launcher", "edition", "client", "help", "native", "cross", "package", "packaging", "for", "the",
                  "and", "of", "new", "classic", "legacy", "x86", "x64", "software", "kit", "development", "sdk",
                  "documentation", "samples", "sample", "uwp", "preview", "beta", "setup", "installer", "service",
                  "services", "editor", "viewer", "monitor", "settings", "options", "version", "free", "pro",
                  "plus", "лаунчер", "редактор", "средство", "просмотр", "монитор", "служба", "службы",
                  "инструменты", "управление", "версия", "для"}


def _skeleton(text: str) -> str:
    """A rough phonetic key: transliterate, unify the letters that sound alike in English and Russian spelling,
    drop vowels. «зум» == zoom, «клод» == Claude, «иксбокс» == Xbox, «павер поинт» == PowerPoint,
    «вижуал студио» == Visual Studio, «фейсит» == FACEIT, «танки» == Tanks."""
    s = _norm(text).translate(_TRANSLIT)
    for a, b in (("dzh", "g"), ("sch", "sh"), ("tch", "ch"), ("wh", "v"), ("ph", "f"), ("ck", "k"), ("qu", "kv"), ("th", "t"),
                 ("kh", "h"), ("ch", "h"), ("zh", "z"), ("ts", "s"), ("tz", "s"), ("x", "ks"), ("q", "k"),
                 ("w", "v"), ("j", "dz"), ("y", "i")):
        s = s.replace(a, b)
    s = re.sub(r"c(?=[eiy])", "s", s).replace("c", "k").replace("z", "s")
    s = re.sub(r"(.)\1+", r"\1", s)                      # doubled letters: Terraria == Терария
    s = re.sub(r"[aeiou0-9]", "", s)
    if len(s) > 3 and s.endswith("s"):
        s = s[:-1]                                         # plural: tanks == танки
    return s


def _skeleton_score(query: str, name: str) -> float:
    """Fallback for a program name said in the other alphabet ('зум', 'эпик геймс', 'вижуал студио')."""
    q = _skeleton(query)
    if len(q) < 2 or len(_norm(query)) < 3:
        return 0.0
    toks = _tokens(name)
    wholes = {_skeleton("".join(toks)), _skeleton("".join(t for t in toks if t not in _VENDOR_WORDS))}
    best = 0.0
    for w in wholes:
        if len(q) >= 3 and q == w:
            best = max(best, 0.8)
    # A prefix counts only as whole leading words: «арена брейкаут» == Arena Breakout (Infinite), «валпейпер» ==
    # Wallpaper (Engine); «контра» (kntr) is not the start of «Control Panel» (kntrl…) — it opened Control Panel.
    core = [t for t in toks if t not in _VENDOR_WORDS] or toks
    for words in (toks, core):
        for k in range(1, len(words)):
            if len(q) >= 4 and _skeleton("".join(words[:k])) == q:
                best = max(best, 0.78)
    for i, tok in enumerate(toks):
        if tok in _GENERIC_WORDS:
            continue
        t = _skeleton(tok)
        # Any word for a 4+ letter key; a short key only for the FIRST word ('зум' -> Zoom Workplace): 'эксель'
        # (ksl) must not open 'Solitaire & Casual Games' by its third word when Excel is not installed.
        if t == q and (len(q) >= 4 or i == 0):
            best = max(best, 0.78)
    return best


def _name_score(q_variants: set[str], name: str) -> float:
    best = 0.0
    forms = _forms(name)
    tokens = _token_forms(name) - _GENERIC_WORDS
    for q in q_variants:
        if not q:
            continue
        for n in forms:
            if q == n:
                score = 1.0
            elif len(q) >= 3 and n.startswith(q):
                score = 0.93                                   # 'калк' -> Калькулятор, 'fire' -> Firefox
            elif len(n) >= 3 and q.startswith(n) and len(n) >= 0.6 * len(q):
                score = 0.93                                   # 'steam client' -> Steam (not 'дискорд' -> 'Диск…')
            elif len(q) >= 4 and q in n:
                score = 0.86
            elif min(len(q), len(n)) >= 6:
                ratio = difflib.SequenceMatcher(None, q, n).ratio()
                score = ratio * 0.9 if ratio >= 0.86 else 0.0   # near-typos of a long name only
            else:
                score = 0.0
            best = max(best, score)
        for tok in tokens:
            if len(tok) < 2:
                continue
            if q == tok:
                score = 0.95
            elif len(q) >= 4 and len(tok) >= 4 and tok.startswith(q):
                score = 0.9
            elif len(tok) >= 4 and q.startswith(tok) and len(tok) >= 0.75 * len(q):
                score = 0.9
            elif len(q) >= 4 and len(tok) >= 5 and q in tok:
                score = 0.84
            elif min(len(q), len(tok)) >= 6:
                ratio = difflib.SequenceMatcher(None, q, tok).ratio()
                score = ratio * 0.9 if ratio >= 0.88 else 0.0   # 'word' no longer matches 'world' (short words)
            else:
                score = 0.0
            best = max(best, score)
    return best


def _id_pieces(app: dict) -> list[str]:
    """English words hidden in the app ID / exe (localized «Блокнот» is Microsoft.WindowsNotepad!App).
    For a file path only the file name counts: folder names matched by accident ('explorer' hit the
    'Internet Explorer' folder of IEXPLORE.EXE)."""
    ref = str(app.get("app_id") or app.get("target") or "")
    if not ref or app.get("protocol"):
        return []
    if "\\" in ref or "/" in ref:
        ref = re.split(r"[\\/]", ref)[-1]
        ref = re.sub(r"\.(exe|lnk|msc)$", "", ref, flags=re.IGNORECASE)
    return [p for p in (_norm(x) for x in re.split(r"[!_.\s]+", ref)) if p]


def match_apps(query: str, apps: list[dict] | None = None) -> list[tuple[float, dict]]:
    apps = installed_apps() if apps is None else apps
    q_variants = set(_variants(query))
    alias_names = _alias_targets(query)
    for target in alias_names:
        # Whole names only: the separate words of an alias target ('Visual', 'Tool') matched unrelated programs.
        q_variants |= _variants(target)
        q_variants |= _forms(target)
    noisy_query = any(n in query.lower() for n in _NOISE)
    scored = []
    for app in apps:
        name = app["name"]
        if not noisy_query and any(n in name.lower() for n in _NOISE):
            continue
        if app.get("web") and not noisy_query:
            continue   # a website / help page in the Start menu is never "the installed program"
        best = _name_score(q_variants, name)
        for piece in _id_pieces(app):
            if len(piece) >= 4 and piece not in ("microsoft", "windows", "program", "files", "app", "exe", "lnk"):
                for q in q_variants:
                    if q == piece or (len(q) >= 5 and q in piece):
                        best = max(best, 0.88)
        if best < 0.8:
            for spoken in [query, *alias_names]:
                best = max(best, _skeleton_score(spoken, name))
        if app.get("exe") and app.get("name") == app.get("exe") and best < 0.95:
            # A registry App Paths entry is often a helper exe of a bigger product (SKYPESERVER.EXE of Office for
            # 'skype'): only an exact name may launch it, a near match is a different program.
            best = min(best, 0.7)
        if best >= 0.5:
            # tie-break: a real installed entry beats the built-in launcher of the same program, then the shorter name
            # A browser-installed web app of the same name loses to the desktop program (still found when it is the
            # only one: the user installed it as their "app").
            scored.append((best - len(name) * 0.0005 - (0.001 if app.get("builtin") else 0.0)
                           - (0.04 if app.get("browser_app") else 0.0), app))
    scored.sort(key=lambda t: -t[0])
    return scored


def _launch(app: dict) -> None:
    ref = app.get("app_id") or ""
    if app.get("protocol"):
        os.startfile(ref or app["target"])  # noqa: S606 — steam://rungameid/..., the launcher starts the game
    elif ref:
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{ref}"],
                         creationflags=subprocess.CREATE_NO_WINDOW)
    elif app.get("args"):
        subprocess.Popen([app["target"], app["args"]], creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        os.startfile(app["target"])  # noqa: S606 — a shortcut the user has on their own desktop


# Launcher processes: their windows (Steam client, "Preparing to launch", Epic's overlay) are not the game.
_LAUNCHER_EXES = ("steam", "steamwebhelper", "steamservice", "epicgameslauncher", "epicwebhelper", "ubisoftconnect",
                  "upc", "uplaywebcore", "battle.net", "agent", "eadesktop", "eabackgroundservice", "origin",
                  "galaxyclient", "riotclientux", "riotclientservices")


# Re-activating an already open window is accepted only after this long without a new window: Notepad opens its
# new document a moment later, and the user's own Notepad document in front was taken for "the opened app" — Pixie
# then typed into the user's file (UE 5.6 stress run E1.3, reproduced).
_REUSE_GRACE = 2.0


def _wait_window(before: set[int], name: str, timeout: float = 12.0,
                 skip_launchers: bool = False, before_titles: dict | None = None,
                 fg_before: int = 0) -> tuple[int, str] | None:
    start = time.monotonic()
    deadline = start + timeout
    keys = _variants(name)
    before_titles = before_titles or {}
    while time.monotonic() < deadline:
        time.sleep(0.3)
        for hwnd, title in top_windows():
            if hwnd not in before and _pid(hwnd) != os.getpid():
                if skip_launchers:
                    pid = window_pid(hwnd)
                    exe = (_exe(pid) if pid else "").lower().rsplit(".", 1)[0]
                    if exe in _LAUNCHER_EXES:
                        continue
                return hwnd, title
        # The app was already running and re-activated its existing window (or opened a tab in it).
        fg = user32.GetForegroundWindow()
        if fg and _pid(fg) != os.getpid():
            title = _title(fg)
            pid = window_pid(fg)
            exe_raw = (_exe(pid) if pid else "").lower().rsplit(".", 1)[0]
            exe = _norm(exe_raw)
            if title and any(k in _norm(title) or (exe and (exe in k or k in exe)) for k in keys):
                changed = fg != fg_before or (fg in before_titles and title != before_titles.get(fg))
                waited = time.monotonic() - start >= _REUSE_GRACE
                # A tabbed program's unchanged front window is the USER's document, never "the new one".
                if changed or (waited and exe_raw not in _TABBED_EXES):
                    return fg, title
    return None


def _is_shell_error(hwnd) -> bool:
    """A Windows shell error box instead of the program ('Problem with Shortcut' / «Проблема с ярлыком» when a
    Start-menu shortcut is broken): UE 5.6 run E3.1 reported it as 'Opened Steam, active window «Problem with
    Shortcut»'."""
    try:
        return _class(hwnd) == "#32770" and _exe_stem_of(hwnd) in ("explorer", "rundll32")
    except Exception:
        return False


def _running_exe_stems() -> set[str]:
    try:
        proc = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, timeout=10,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        lines = decode_console_output(proc.stdout or b"").splitlines()
    except Exception:
        return set()
    stems = set()
    for line in lines:
        exe = line.split('","', 1)[0].strip().strip('"').lower()
        if exe:
            stems.add(exe.rsplit(".", 1)[0])
    return stems


_UNREAL_WORDS = re.compile(r"^(ue|ue4|ue5|уе|уе5|unreal|unrealengine|unrealengine5|unrealeditor|unreal5|анрил|анреал|"
                           r"унреал|анрилэнджин|анрилэнжин|анрилдвижок|анрилредактор|движок|движокунреал|"
                           r"движоканрил|редакторанрил|редакторunreal|редактордвижка)"
                           r"(\d{1,3})?$")
# 'Unreal Engine 5.7' / 'UE 5.8' / 'анрил 5 7' normalise to ue57 / unrealengine57: the version suffix made the name
# miss the Unreal shortcut and fall through to "not installed" (UE 5.8 live test: Pixie could not open Unreal).


def _is_unreal_query(name: str) -> bool:
    return bool(_UNREAL_WORDS.match(_norm(name)))


def _unreal_query_version(name: str) -> str:
    """'5.7' from 'Unreal Engine 5.7' / 'ue57'; '' when no version was said."""
    m = re.search(r"(\d)\s*[.,]?\s*(\d)\s*$", str(name or ""))
    if m and m.group(1) == "5":
        return f"{m.group(1)}.{m.group(2)}"
    return ""


def _unreal_window() -> tuple[int, str] | None:
    for hwnd, title in top_windows():
        pid = window_pid(hwnd)
        exe = (_exe(pid) if pid else "").lower()
        if exe.startswith("unrealeditor") and title.strip():
            return hwnd, title
    return None


def _unreal_process_running() -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq UnrealEditor.exe", "/NH"], capture_output=True,
                             text=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return "unrealeditor.exe" in out.lower()


def _open_epic_launcher(reason: str) -> str:
    """Last resort: the Epic Games Launcher, where the user starts Unreal from the Library tab."""
    matches = [m for m in match_apps("Epic Games Launcher") if m[0] >= 0.8]
    if not matches:
        return ""
    app = matches[0][1]
    before = {hwnd for hwnd, _ in top_windows()}
    try:
        _launch(app)
    except Exception as exc:
        logger.warning("open_app epic launcher: %s", exc)
        return ""
    hit = _wait_window(before, app["name"], timeout=10.0)
    if hit:
        _remember_window(app["name"], hit[0], hit[1])
        _note_preexisting(hit[0], hit[0] in before)
    return (f"⚠️ {reason} Opened the Epic Games Launcher instead: Unreal Engine is started from its Library tab "
            "(Launch). Tell the user so; to let Pixie open the editor directly, set the engine folder or the project "
            "in Pixie's settings.")


def _open_unreal(name: str = "") -> str:
    """'открой анрил': Unreal Engine has no Start-menu entry (the Launcher installs it without one), so the name was
    'not installed' and the model looked for it on the web. Focus the running editor, or start the editor of the
    asked/project/selected UE version with the user's project from Pixie's settings; then the project file through
    its Windows association; then the Epic Games Launcher. Never returns '' for an Unreal request: the generic app
    search only found unrelated programs or opened a website."""
    hit = _unreal_window()
    if hit:
        hwnd, title = hit
        _remember_window("Unreal Editor", hwnd, title)
        _note_preexisting(hwnd, True)   # only focused: not "opened by Pixie" for close_opened
        if force_foreground(hwnd):
            return f"✅ The Unreal editor is already open, active window «{title}»."
        return f"✅ The Unreal editor is already open («{title}»), but Windows did not let it become active."
    if _unreal_process_running():
        # Started a moment ago and still loading (no window yet): a second launch would open a second editor.
        return ("✅ The Unreal editor is already starting (its process is running, the window is not there yet). "
                "It takes a minute or two to load; do not start it again.")
    project = None
    engines: dict = {}
    version = ""
    try:
        import ue_versions
        from config_loader import load_config
        cfg = load_config()
        project = ue_versions.find_uproject(cfg.get("ue_project_path"))
        engines = ue_versions.installed_engines(cfg)
        asked = _unreal_query_version(name)
        project_version = ue_versions.project_engine_version(project) if project else ""
        # The project's own engine first: opening it in another version would start a project conversion.
        version = asked or project_version or ue_versions.selected_version(cfg)
        if asked and project_version and asked != project_version:
            project = None   # 'открой анрил 5.7' with a 5.8 project: open 5.7 with its Project Browser, no conversion
        if version not in engines and not asked and engines:
            if project is None:
                version = max(engines, key=lambda v: [int(x) for x in v.split(".") if x.isdigit()])
    except Exception as exc:
        logger.warning("open_app unreal: %s", exc)
    engine = engines.get(version) if version else None
    editor = Path(engine) / "Engine" / "Binaries" / "Win64" / "UnrealEditor.exe" if engine else None
    if editor and editor.is_file():
        before = {hwnd for hwnd, _ in top_windows()}
        try:
            launch = [str(editor)] + ([str(project)] if project else [])
            if (project and cfg.get("local_materials") and cfg.get("local_geometry_project")==str(project)
                    and (Path(engine)/"Engine/Plugins/Runtime/GeometryScripting/GeometryScripting.uplugin").is_file()):
                launch.append("-EnablePlugins=GeometryScripting")
            subprocess.Popen(launch,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as exc:
            return f"❌ Could not start the Unreal editor ({editor}): {exc}"
        what = f"project «{project.stem}»" if project else "the Project Browser (no project is set in Pixie's settings)"
        hit = _wait_window(before, "Unreal Editor", timeout=8.0)
        if hit:
            _remember_window("Unreal Editor", hit[0], hit[1])
            _note_preexisting(hit[0], hit[0] in before)
        return (f"✅ Started Unreal Editor {version} with {what}. The editor takes a minute or two to load — "
                "Unreal tools work once it is open.")
    if project is not None and project.is_file():
        # The engine folder is unknown to Pixie, but Windows knows which engine opens .uproject files
        # (UnrealVersionSelector registered by the Launcher or the engine).
        try:
            os.startfile(str(project))  # noqa: S606 — the user's own project from Pixie's settings
            return (f"✅ Opened the project «{project.stem}» through Windows (its associated Unreal version). The editor "
                    "takes a minute or two to load.")
        except OSError as exc:
            logger.warning("open_app uproject: %s", exc)
    want = f"Unreal Engine {version}" if version else "Unreal Engine"
    reason = (f"{want} was not found on this PC (Epic Games Launcher installs, registered engines, Pixie's engine "
              "folder setting).")
    launcher = _open_epic_launcher(reason)
    if launcher:
        return launcher
    found = ", ".join(sorted(engines)) or "none"
    return (f"❌ {reason} Installed versions Pixie found: {found}. Do NOT open a website: tell the user to install it "
            "in the Epic Games Launcher or set the engine folder in Pixie's settings.")


_SHELL_FOLDERS = {
    "загрузки": "shell:Downloads", "downloads": "shell:Downloads", "закачки": "shell:Downloads",
    "документы": "shell:Personal", "мои документы": "shell:Personal", "documents": "shell:Personal",
    "рабочий стол": "shell:Desktop", "desktop": "shell:Desktop",
    "изображения": "shell:My Pictures", "картинки": "shell:My Pictures", "pictures": "shell:My Pictures",
}
_CYR_DRIVE = {"с": "C", "д": "D", "е": "E", "ф": "F", "г": "G", "а": "A", "б": "B", "х": "H"}


def _folder_target(name: str) -> tuple[str, str] | None:
    """(explorer argument, shown name) when 'open X' means a FOLDER: Downloads/Documents/Desktop, a drive
    ('диск E', 'E:'), or an existing folder path. 'Открой папку Загрузки' used to end in manage_file list (a text
    listing, no window) and 'открой диск E' in a terminal command."""
    text = (name or "").strip().strip('"').strip("'")
    low = re.sub(r"^(папк[ау]|папочк[ау]|folder)\s+", "", text.lower()).strip()
    if low in _SHELL_FOLDERS:
        return _SHELL_FOLDERS[low], text
    m = re.fullmatch(r"(?:(?:локальный\s+)?диск|drive)?\s*([a-zа-я])\s*(?::\\?|:/?)?", low)
    if m and (low.startswith(("диск", "drive", "локальный")) or ":" in low):
        letter = _CYR_DRIVE.get(m.group(1), m.group(1)).upper()
        root = f"{letter}:\\"
        if re.fullmatch(r"[A-Z]", letter) and os.path.isdir(root):
            return root, f"drive {letter}:"
    if (":" in text or text.startswith(("\\", "~", "%"))) and os.path.isdir(resolve_file_path(text)):
        return resolve_file_path(text), text
    return None


def _document_target(name: str) -> str:
    """An existing document named by the user: a path, or a bare file name inside Desktop/Documents/Downloads."""
    raw = str(name or "").strip().strip('"').strip("'")
    if not raw or len(raw) > 500:
        return ""
    direct = resolve_file_path(raw)
    if direct and os.path.isfile(direct):
        return direct
    if os.path.isdir(direct):
        return ""
    base = os.path.basename(raw.replace("/", os.sep).rstrip("\\/"))
    if not base or "." not in base:
        return ""
    for root in _user_folder_roots():
        candidate = os.path.join(root, base)
        if os.path.isfile(candidate):
            return candidate
    return ""


def _open_documents(items: list[str]) -> str:
    """Opens the user's documents (all .txt/.md notes on the Desktop and so on) in their default programs.

    The model called open_app('Notepad') after listing the Desktop, which opened an EMPTY Notepad instead of the
    notes (UE 5.8 live run, 1.9.3). Existing documents are the user's files: they are not marked as Pixie's tabs and
    close_opened leaves them open.
    """
    paths: list[str] = []
    missing: list[str] = []
    for item in items:
        text = str(item or "").strip().strip('"').strip("'")
        if not text:
            continue
        found = _document_target(text)
        if not found and os.path.isfile(text):
            found = os.path.abspath(text)
        if found:
            if found not in paths:
                paths.append(found)
        else:
            missing.append(text)
    if not paths:
        return ("❌ No such document(s): " + ", ".join(f"«{m}»" for m in missing[:6]) +
                ". List the folder with manage_file action=list first (for example path=Desktop), or give full paths.")
    opened: list[str] = []
    errors: list[str] = []
    for path in paths:
        try:
            if os.path.isdir(path):
                subprocess.Popen(["explorer.exe", path], creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                os.startfile(path)  # noqa: S606 — the user's own document in its default program
            opened.append(path)
        except OSError as exc:
            errors.append(f"{os.path.basename(path)}: {exc}")
        time.sleep(0.25)
    target_title = ""
    if opened:
        last = os.path.basename(opened[-1])
        stem = os.path.splitext(last)[0].lower()
        wanted = {last.lower(), stem}
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            for hwnd, title in top_windows():
                low = title.lower()
                if any(w and w in low for w in wanted):
                    if force_foreground(hwnd):
                        target_title = title
                    break
            if target_title:
                break
            time.sleep(0.2)
    names = ", ".join(f"«{os.path.basename(p)}»" for p in opened[:12])
    more = f" and {len(opened) - 12} more" if len(opened) > 12 else ""
    msg = f"✅ Opened {len(opened)} document(s): {names}{more}."
    if target_title:
        msg += f" Active window «{target_title}»."
    if missing:
        msg += " ⚠️ Not found: " + ", ".join(f"«{m}»" for m in missing[:5]) + "."
    if errors:
        msg += " ⚠️ Could not open: " + "; ".join(errors[:4]) + "."
    return msg


def open_app(name: str, files: list[str] | str | None = None) -> str:
    name = (name or "").strip()
    items: list[str] = []
    if isinstance(files, str):
        items = [part.strip() for part in files.splitlines() if part.strip()]
    elif isinstance(files, (list, tuple)):
        items = [str(part) for part in files if str(part or "").strip()]
    if not items and name:
        doc = _document_target(name)
        if doc:
            items, name = [doc], ""
    if items:
        return _open_documents(items)
    name = (name or "").strip()
    if not name:
        return "❌ Give the program name."
    if _WEB_MARKERS.search(name):
        # "открой дискорд веб": this is a website request, not a desktop program (never fall back to a browser here).
        return (f"❌ «{name}» is a web-version request, so no desktop program was launched and no browser was opened. "
                "For a website use open_url (for example https://web.telegram.org or https://discord.com/app).")
    folder = _folder_target(name)
    if folder:
        target, shown = folder
        listing = top_windows()
        before = {hwnd for hwnd, _ in listing}
        fg_before = user32.GetForegroundWindow() or 0
        try:
            subprocess.Popen(["explorer.exe", target], creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as exc:
            return f"❌ Could not open the folder {shown}: {exc}"
        hit = _wait_window(before, "explorer", timeout=6.0, before_titles=dict(listing), fg_before=fg_before)
        if hit:
            _remember_window(name, hit[0], hit[1])
            _note_preexisting(hit[0], hit[0] in before)
            if not _opened_by_pixie(hit[0]):
                _opened_docs[int(hit[0])] = "" if hit[0] in before else hit[1]
            force_foreground(hit[0])
            return f"✅ Opened the folder «{shown}» in File Explorer, window «{hit[1]}»."
        return f"✅ Opened the folder «{shown}» in File Explorer."
    if _is_unreal_query(name):
        return _open_unreal(name)
    matches = match_apps(name)
    if not matches or matches[0][0] < 0.75:
        matches = match_apps(name, installed_apps(refresh=True))
    if (not matches or matches[0][0] < 0.75) and re.fullmatch(r"[A-Za-z0-9_.-]{2,40}", name):
        # A program on PATH that has no Start-menu entry (obs64, blender, a portable tool the user added to PATH).
        exe = shutil.which(name) or shutil.which(name + ".exe")
        if exe and exe.lower().endswith(".exe"):
            matches = [(1.0, {"name": Path(exe).stem, "target": exe})]
    if not matches or matches[0][0] < 0.75:
        near = ", ".join(dict.fromkeys(a["name"] for s, a in matches[:5] if s >= 0.6)) or "—"
        return (f"❌ Program «{name}» was not found among installed apps (Start menu, desktop shortcuts and registry "
                f"App Paths). Similar: {near}. Do NOT open a website or browser yourself: tell the user the desktop "
                "program is not installed and ASK whether to open the web version (then use open_url).")
    # The same program often has several entries (Start menu, desktop shortcut, registry exe): when one is broken
    # (a 'Problem with Shortcut' box) the next one is tried.
    best = matches[0][0]
    candidates: list[dict] = []
    seen_targets: set[str] = set()
    for score, cand in matches:
        if score < best - 0.03 or len(candidates) >= 3:
            break
        target = str(cand.get("app_id") or cand.get("target") or "").lower()
        if target in seen_targets:
            continue
        seen_targets.add(target)
        candidates.append(cand)
    errors: list[str] = []
    for app in candidates:
        result = _start_and_wait(app, name)
        if result is None:
            errors.append(app["name"])
            continue
        return result
    return (f"❌ «{candidates[0]['name']}» did not start: Windows showed an error instead of the program (a broken "
            f"shortcut; tried {len(errors)} launch entries). Do not open a website: tell the user the program's "
            "shortcut is broken and it may need repairing or reinstalling.")


def _start_and_wait(app: dict, name: str) -> str | None:
    """Launch one entry and wait for its window. None = Windows showed a shell error box (it was closed)."""
    listing = top_windows()
    before = {hwnd for hwnd, _ in listing}
    before_titles = dict(listing)
    fg_before = user32.GetForegroundWindow() or 0
    running_before = _running_exe_stems() if app.get("protocol") else set()
    try:
        _launch(app)
    except Exception as exc:
        return f"❌ Could not start «{app['name']}»: {exc}"
    fresh_ready = False
    if app.get("protocol"):
        # steam://rungameid/...: os.startfile only asks the launcher; the Steam client window used to count as
        # "the game opened" (UE 5.7 run). Wait for a window that is not the launcher's own.
        hit = _wait_window(before, app["name"], timeout=30.0, skip_launchers=True, before_titles=before_titles,
                           fg_before=fg_before)
        started = (_running_exe_stems() - running_before) & set(_LAUNCHER_EXES)
        if "steam" in started or "steamwebhelper" in started:
            _launchers_started.add("steam")
        if hit and _is_shell_error(hit[0]):
            user32.PostMessageW(hit[0], WM_CLOSE, 0, 0)
            return None
        if not hit:
            return (f"⚠️ Asked the launcher to start «{app['name']}», but no game window appeared in 30 s (the launcher "
                    "may be updating it, waiting for a login or showing a dialog). Do not say the game is running: "
                    "tell the user to check the launcher window.")
    else:
        is_note = _is_notepad_target(app, name)
        hit = _wait_window(before, app["name"], timeout=4.0 if is_note else 12.0,
                           before_titles=before_titles, fg_before=fg_before)
        if hit and _is_shell_error(hit[0]):
            user32.PostMessageW(hit[0], WM_CLOSE, 0, 0)
            return None
        if not hit and is_note:
            # Notepad was already running in front of the user's document: launching it only re-activated that
            # window (1.9.2 bug: open_app said «started, window has not appeared yet»). Use that window and add a
            # new empty tab (Ctrl+N) to it — a new note, the user's document stays where it is.
            notes = [(h, t) for h, t in top_windows() if _exe_stem_of(h) == "notepad"]
            if notes:
                hwnd = next((h for h, _t in notes if user32.GetForegroundWindow() == h), notes[0][0])
                fresh = _ensure_fresh_notepad_tab(hwnd, _title(hwnd), force_new=True)
                if fresh:
                    hit = (hwnd, fresh)
                    fresh_ready = True
    if not hit:
        return (f"✅ «{app['name']}» started, but its window has not appeared yet (the program may still be loading "
                "or went to the tray). Call focus_window before typing.")
    hwnd, title = hit
    window_existed = hwnd in before
    is_notepad = _exe_stem_of(hwnd) == "notepad"
    fresh_note = ""
    if is_notepad and not fresh_ready:
        fresh = _ensure_fresh_notepad_tab(hwnd, title, force_new=window_existed)
        if fresh:
            title = fresh
        else:
            fresh_note = (" WARNING: Notepad is open on an existing document (or on a tab restored from an earlier "
                          "session) and Pixie could not make a new empty tab: `type_text` will write into the tab "
                          "that is active now. Tell the user.")
    _remember_window(app["name"], hwnd, title)
    _remember_window(name, hwnd, title)
    # A window that was already open is not Pixie's own: close_opened leaves it (the title of the tab Pixie added
    # is remembered in _opened_docs, so close_opened can close that tab while it is the one on screen).
    ours_before = window_existed and _opened_by_pixie(hwnd)
    _note_preexisting(hwnd, window_existed)
    _opened_docs[int(hwnd)] = "" if fresh_note else title
    if is_notepad and not fresh_note:
        _track_tab(hwnd, title)
    extra = ""
    if is_notepad and not fresh_note:
        extra = (f" It is a new TAB «{title}» of a Notepad window that may also hold other documents: `type_text` with "
                 "window=" + json.dumps(app["name"], ensure_ascii=False) + " writes into the tab that is ACTIVE in "
                 "that window (this new one, unless the user clicks another), and `window_control "
                 "action=close_active` closes that one tab.")
    if app.get("browser_app"):
        extra += (" Note: this «app» is a website the user installed from their browser (a web app), so it opens in "
                  "a browser-style window — there is no desktop program of this name. Say so if the user expected one.")
    if fresh_note:
        extra = fresh_note
    if window_existed and not is_notepad and force_foreground(hwnd):
        # It was already open (Discord with the user's chat): say so, it is the user's window, not a new one.
        return (f"✅ «{app['name']}» was already running: its window «{title}» is now in front (nothing new was opened"
                + ("; Pixie opened it earlier in this session)." if ours_before
                   else "; «закрой всё, что открывала» leaves it alone)."))
    if force_foreground(hwnd):
        return f"✅ Opened «{app['name']}», active window «{title}»: you can type right away.{extra}"
    return f"✅ Opened «{app['name']}» (window «{title}»), but Windows did not let it become active.{extra}"


def terminal_start_redirect(command: str) -> str | None:
    """`start <program>` / `start <https-url>` typed into the terminal: the program goes through open_app (desktop
    version, verified window) and a website through open_url. `start discord` used to end in nothing or in the browser
    when the program was not on PATH. Returns the result, or None for an ordinary command."""
    text = str(command or "").strip()
    if re.search(r"[&|<>]", text):
        return None
    m = re.fullmatch(r'start\s+(?:"[^"]*"\s+)?(?:/[a-z]+\s+)*("?)([^"]+)\1', text, re.IGNORECASE)
    if not m:
        return None
    target = m.group(2).strip()
    if re.match(r"^https?://", target, re.IGNORECASE):
        return open_url(target) + " (opened with open_url instead of a terminal `start`)"
    if re.fullmatch(r"[\w.+ -]{2,60}", target) and not re.search(r"\.(bat|cmd|ps1|vbs|js)$", target, re.IGNORECASE):
        name = re.sub(r"\.exe$", "", target, flags=re.IGNORECASE)
        return open_app(name) + " (opened with open_app instead of a terminal `start`: use open_app for programs)"
    return None


# ---------------------------------------------------------------------------
# Websites
# ---------------------------------------------------------------------------

# Web versions of desktop programs: (host regex, path regex for the app's start page, program name for open_app).
# 'открой телеграм' answered with web.telegram.org in the browser although Telegram Desktop was installed — the model
# skipped open_app. Only the start pages are redirected; a specific page (a video, a channel link) stays a website.
_APP_SITES: tuple[tuple[str, str, str], ...] = (
    (r"(web\.)?telegram\.org", r"(/[akz])?/?", "Telegram"),
    (r"(www\.)?discord\.com", r"/(app|channels/@me|login)?/?", "Discord"),
    (r"open\.spotify\.com", r"/?", "Spotify"),
    (r"web\.whatsapp\.com", r"/?", "WhatsApp"),
    (r"teams\.(microsoft|live)\.com", r"/?(v2/?)?", "Microsoft Teams"),
    (r"app\.zoom\.us", r"/?(wc/?)?", "Zoom"),
    (r"(app\.)?slack\.com", r"/?(client/?)?", "Slack"),
    (r"(www\.)?notion\.so", r"/?", "Notion"),
    (r"(www\.)?figma\.com", r"/?(files/?)?", "Figma"),
    (r"claude\.ai", r"/?(new/?)?", "Claude"),
    (r"chatgpt\.com", r"/?", "ChatGPT"),
    (r"store\.steampowered\.com", r"/?", "Steam"),
)


def _desktop_app_for_url(url: str) -> dict | None:
    """The installed desktop program whose web version this URL is (start page only), or None."""
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").lower()
    path = parsed.path or "/"
    for host_re, path_re, program in _APP_SITES:
        if re.fullmatch(host_re, host) and re.fullmatch(path_re, path, re.IGNORECASE) and not parsed.query:
            for score, app in match_apps(program):
                if score >= 0.9 and not app.get("web") and not app.get("browser_app"):
                    return app
            return None
    return None


def open_url(url: str, web_version: bool = False) -> str:
    url = (url or "").strip()
    if not url:
        return "❌ Give the website address."
    if not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
        url = "https://" + url
    if not re.match(r"^https?://", url, re.I):
        return "❌ I only open http:// and https:// addresses."
    if not web_version:
        try:
            app = _desktop_app_for_url(url)
        except Exception as exc:   # never block a website on a lookup error
            logger.warning("open_url desktop lookup: %s", exc)
            app = None
        if app is not None:
            result = open_app(app["name"])
            return (f"{result} (The desktop program «{app['name']}» is installed, so it was opened instead of {url}. "
                    "If the user explicitly wants the WEBSITE / web version in the browser, call open_url again with "
                    "web_version=true.)")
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

_BROWSER_EXES = {"chrome", "msedge", "firefox", "opera", "brave", "browser", "yandex", "vivaldi", "chromium", "iexplore",
                 "arc", "zen", "librewolf", "waterfox"}


def _windows_matching(name: str) -> list[tuple[int, str, int, str]]:
    """[(hwnd, title, pid, exe)] of visible windows of this program; without one, windows whose title has the name.
    A title match alone is weak: «закрой дискорд» used to close the browser window whose tab was called Discord too."""
    needle = (name or "").strip().lower()
    if not needle:
        return []
    keys = _program_keys(name)
    strong: list[tuple[int, str, int, str]] = []
    weak: list[tuple[int, str, int, str]] = []
    for hwnd, title in top_windows():
        pid = window_pid(hwnd)
        exe_stem = _exe(pid).rsplit(".", 1)[0] if pid else ""
        if _program_matches(_norm(exe_stem), keys) or _program_part(title) in keys:
            strong.append((hwnd, title, pid, exe_stem))
        elif needle in title.lower():
            weak.append((hwnd, title, pid, exe_stem))
    return strong or weak


def _only_a_browser_tab(name: str, hit: tuple[int, str, int, str]) -> bool:
    """The name is just the page shown in a browser window: closing the window would close all its tabs."""
    _hwnd, title, _pid_, exe = hit
    exe = _norm(exe)
    if exe not in _BROWSER_EXES:
        return False
    keys = _program_keys(name)
    return not (_program_matches(exe, keys) or _program_part(title) in keys)


def pid_alive(pid: int) -> bool:
    """True while the process exists (language-independent, no console output to parse)."""
    if not pid:
        return False
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.GetExitCodeProcess.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    except Exception:
        return False
    if not handle:
        # ERROR_ACCESS_DENIED (5): the process exists but belongs to another user / runs elevated.
        return ctypes.get_last_error() == 5
    try:
        code = wintypes.DWORD()
        if k32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return code.value == STILL_ACTIVE
        return True
    finally:
        k32.CloseHandle(handle)


def kill_pid_verified(pid: int, tree: bool = False, timeout: float = 3.0) -> tuple[bool, str]:
    """taskkill one PID and CHECK that the process is gone.
    Success used to be detected by the English word 'SUCCESS' in taskkill's output, but taskkill prints in the
    console language and OEM code page («Успешно: процесс … завершен» in cp866 on Russian Windows), so every close
    on a non-English Windows was reported as ❌ with mojibake although the program was closed."""
    if not pid:
        return False, "no process id"
    args = ["taskkill", "/pid", str(int(pid)), "/f"] + (["/t"] if tree else [])
    try:
        proc = subprocess.run(args, capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
        out = (decode_console_output(proc.stdout or b"") + " " + decode_console_output(proc.stderr or b"")).strip()
    except Exception as exc:
        return (not pid_alive(pid)), str(exc)
    deadline = time.monotonic() + timeout
    while pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    return (not pid_alive(pid)), out[:200]


def _kill_pid(pid: int, exe: str = "") -> tuple[bool, str]:
    return kill_pid_verified(pid)


def _wait_until_gone(hwnds: list[int], timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not any(_window_alive(hwnd) for hwnd in hwnds):
            return True
        time.sleep(0.12)
    return not any(_window_alive(hwnd) for hwnd in hwnds)


def _kill_processes_by_name(name: str) -> str:
    """Kill processes whose image name matches (English name or translit); returns their exe names."""
    # Exact program names only: this is a forced kill of something that shows no window, and a loose match stopped
    # other programs («close Code Notes» → Code.exe with every unsaved file).
    keys = _program_keys(name)
    try:
        proc = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True,
                              creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
        lines = decode_console_output(proc.stdout or b"").splitlines()
    except Exception:
        return ""
    killed = []
    for line in lines:
        parts = [p.strip().strip('"') for p in line.split('","')]
        if len(parts) < 2:
            continue
        exe, raw_pid = parts[0], parts[1]
        stem = _norm(exe.rsplit(".", 1)[0])
        if stem and any(k == stem or (len(k) >= 4 and stem.startswith(k) and len(k) >= 0.7 * len(stem))
                        for k in keys):
            pid = int(raw_pid) if raw_pid.isdigit() else 0
            if pid == os.getpid() or stem in _NEVER_KILL:
                continue
            ok, _detail = _kill_pid(pid, exe)
            if ok:
                killed.append(exe)
    return ", ".join(sorted(set(killed)))


WM_CLOSE = 0x0010
# Never force-killed: explorer.exe is the taskbar/desktop shell too (its folder windows are closed politely).
_NEVER_KILL = {"explorer", "dwm", "csrss", "winlogon", "lsass", "services", "svchost", "smss", "wininit",
               "searchhost", "startmenuexperiencehost", "shellexperiencehost", "textinputhost"}


def _owned_popups(hwnd) -> list[str]:
    """Titles of visible windows owned by hwnd — a 'Save changes?' dialog after WM_CLOSE."""
    titles: list[str] = []
    proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def handler(win, _):
        try:
            if user32.IsWindowVisible(win) and user32.GetWindow(win, 4) == hwnd:
                titles.append(_title(win) or _class(win))
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(proc(handler), 0)
    except Exception:
        pass
    return titles


def close_windows(hits: list[tuple[int, str, int, str]], force: bool = False) -> str:
    """Close exactly these windows and verify.
    First the polite way (WM_CLOSE — what the X button does): the program closes only that window and asks about
    unsaved changes itself. A whole-process 'taskkill /f' used to close every other window of the program too
    (all Notepad tabs with unsaved text, all browser windows, and for 'проводник' the Windows taskbar itself).
    The process is killed only with force=True (the user asked to close without saving / the whole program)."""
    hits = [h for h in hits if h[2] != os.getpid()]
    if not hits:
        return "❌ Nothing to close (that is Pixie's own window)."
    hwnds = [h[0] for h in hits]
    denied: set[int] = set()
    for hwnd in hwnds:
        try:
            if not _u32e.PostMessageW(hwnd, WM_CLOSE, 0, 0) and ctypes.get_last_error() == 5:
                denied.add(hwnd)   # UIPI: the window belongs to an elevated (administrator) process
        except Exception:
            pass
    _wait_until_gone(hwnds, timeout=3.0)
    closed = [t or e for h, t, _p, e in hits if not _window_alive(h)]
    left = [hit for hit in hits if _window_alive(hit[0])]
    asking: list[str] = []
    killed: list[str] = []
    discarded: list[str] = []
    stuck: list[str] = []
    elevated: list[str] = []
    shared_proc: list[str] = []
    for hwnd, title, pid, exe in left:
        if hwnd in denied:
            # Task Manager, Registry Editor and programs started "as administrator": Windows blocks both the polite
            # close and taskkill from Pixie. It used to be reported as "asking whether to save" (UE 5.6 run E1.12).
            elevated.append(title or exe)
            continue
        if force and _norm(exe) == "notepad":
            # One Notepad process shows several windows and keeps the user's tabs: it is never killed. The user said
            # «without saving», so every save question of THIS window is answered «Don't save».
            for _ in range(20):
                if not _window_alive(hwnd) or _save_prompt(hwnd, dont_save=True) != "clicked":
                    break
                _wait_until_gone([hwnd], timeout=0.6)
            (stuck if _window_alive(hwnd) else discarded).append(title or exe)
            continue
        if force and _norm(exe) not in _NEVER_KILL:
            others = [t for h, t in top_windows() if h not in hwnds and window_pid(h) == pid]
            if others:
                # One process behind several windows (Windows 11 Notepad): killing it would close the user's other
                # windows and their unsaved text too.
                shared_proc.append(f"«{title or exe}» (the same process also shows «{others[0]}»)")
                continue
            ok, _detail = kill_pid_verified(pid)
            (killed if ok else stuck).append(title or exe)
            continue
        # Still open after the polite close: almost always a 'Save changes?' question (a dialog, or an in-app
        # prompt like Windows 11 Notepad's). Killing it here would throw the user's text away.
        popups = _owned_popups(hwnd)
        asking.append(f"«{title}»" + (f" shows «{popups[0]}»" if popups else ""))
    parts = []
    if closed:
        parts.append(f"✅ Closed «{', '.join(closed)}» (verified: the window is gone)")
    if killed:
        parts.append(f"✅ Force-closed «{', '.join(killed)}» (the process was stopped; unsaved changes are lost)")
    if discarded:
        parts.append(f"✅ Closed «{', '.join(discarded)}» WITHOUT saving (verified: the window is gone)")
    if asking:
        parts.append("⚠️ Still open: " + "; ".join(asking) + ". It is most likely asking whether to save changes "
                     "(or is busy). Ask the user: save, or close WITHOUT saving (then call window_control "
                     "action=close_by_name with force=true — that stops the whole program).")
    if stuck:
        parts.append(f"❌ Could not close «{', '.join(stuck)}»: it is still open. Ask the user to close it.")
    if elevated:
        parts.append(f"❌ «{', '.join(elevated)}» runs as administrator: Windows does not let Pixie close it, so it is "
                     "still open. Tell the user to close it themselves (do not say it is closed).")
    if shared_proc:
        parts.append("⚠️ Not force-closed: " + "; ".join(shared_proc) + ". Stopping that process would close the "
                     "user's other windows and lose their unsaved text: ask the user to answer the save question in "
                     "that window themselves.")
    return " ".join(parts) or "❌ Nothing was closed."


def _names_document(name: str, title: str) -> bool:
    """«важно» / «важно.md» names the document open in this window, not the program: the document part of
    «*важно.md — Блокнот» is «важно.md», of «notes.txt — Notepad» — «notes.txt». «блокнот» / «notepad» name the
    program instead and close its window."""
    low = (name or "").strip().lower()
    if not low or _is_notepad_target(name=name) or _norm(name) == _program_part(title):
        return False      # «блокнот» stays the program even when the document is called «мой блокнот.txt»
    return low in _doc_part(title)


def close_by_name(name: str, force: bool = False) -> str:
    """Close a program's window(s) by exe name, title or app name (localized UWP apps too) and verify it closed.
    A DOCUMENT named by its title in Notepad («закрой важно» with «важно.md» open) is the ACTIVE TAB of its window:
    that tab is closed (Ctrl+W) and the window's other tabs stay. A program name ('notepad', 'Блокнот') or any
    other program closes the window itself. When Pixie itself opened a window for this name, only that window is
    closed (the user's own windows stay)."""
    name = (name or "").strip()
    if not name:
        return "❌ Give a program or window name (e.g. notepad, Calculator, Блокнот)."
    hits = _windows_matching(name)
    remembered = _recent_windows.get(_norm(name))
    if not (remembered and _window_alive(remembered[1])):
        # 'Notepad' after open_app('Блокнот'): any name of the same program finds the window Pixie opened.
        keys = {_norm(t) for t in [name, *_alias_targets(name)]}
        for key, hit in _recent_windows.items():
            if _window_alive(hit[1]) and (key in keys or _norm(_title(hit[1]) or hit[2]) in keys):
                remembered = hit
                break
    if remembered and _window_alive(remembered[1]):
        # The window Pixie opened for exactly this name ('папку Загрузки' -> «Загрузки — проводник»).
        hwnd = remembered[1]
        pid = window_pid(hwnd)
        hits = [(hwnd, _title(hwnd) or remembered[2], pid, _exe(pid).rsplit(".", 1)[0] if pid else "")]
    if not hits:
        killed = _kill_processes_by_name(name)
        if killed:
            return f"✅ Closed the process «{killed}»"
        return (f"❌ Window/process «{name}» was not found: nothing was closed (it may already be closed or named "
                "differently). A Notepad document that is an INACTIVE tab is not found by its name either — switch "
                "to that tab and ask again. open_app opens programs; focus_window lists the exact window title.")
    tabs = [h for h in hits if _only_a_browser_tab(name, h)]
    if tabs and len(tabs) == len(hits):
        return (f"❌ Nothing was closed: «{name}» is only a page in the browser window «{tabs[0][1]}», and closing that "
                "window would close all its tabs. To close just this tab: focus_window with this title, then press_key "
                "ctrl+w. To close the whole browser, name the browser.")
    hits = [h for h in hits if h not in tabs]
    # The named document is the active tab of its Notepad window: close that tab, not the whole window.
    docs = [h for h in hits if _exe_stem_of(h[0]) == "notepad" and _names_document(name, h[1])]
    windows = [h for h in hits if h not in docs]
    parts = [close_notepad_tab(h[0], force=force) for h in docs]
    if windows:
        parts.append(close_windows(windows, force=force))
    return " ".join(parts)


def _close_tracked_tabs(hwnd, force: bool) -> list[str]:
    """Close the tabs Pixie added to this Notepad window while the one on screen is hers."""
    out: list[str] = []
    for _ in range(max(1, len(_opened_tabs.get(int(hwnd), [])))):
        if out and not (_window_alive(hwnd) and _title(hwnd) and _is_tracked_tab(hwnd, _title(hwnd))):
            break
        out.append(close_notepad_tab(hwnd, force=force))
        if not out[-1].startswith("✅"):
            break
    return out


def close_opened(force: bool = False) -> str:
    """'Закрой всё, что мы открывали': every window Pixie opened in this session and the launchers it started
    (Steam). A window that was already open before open_app is left as it is; when Pixie only added a tab to it
    (Notepad) and that tab is the one on screen, the tab is closed. The model used to close by guessed names,
    missed Task Manager / Steam, closed the user's Notepad and said 'всё закрыто' (UE 5.6 run E1.12, E3.7, E3.8)."""
    done: list[str] = []
    seen: set[int] = set()
    kept: list[str] = []
    # _recent_windows is keyed by NAME: opening the same program twice forgets its first window, _opened_docs does not.
    mine = [(hwnd, title) for _t, hwnd, title in sorted(_recent_windows.values(), key=lambda v: -v[0])]
    mine += [(hwnd, title) for hwnd, title in _opened_docs.items()]
    for hwnd, title in mine:
        if hwnd in seen:
            continue
        seen.add(hwnd)
        if not _window_alive(hwnd):
            continue
        current = _title(hwnd) or title
        if int(hwnd) in _preexisting:
            if _exe_stem_of(hwnd) == "notepad" and _is_tracked_tab(hwnd, current):
                done += _close_tracked_tabs(hwnd, force)
            else:
                kept.append(current)
            continue
        pid = window_pid(hwnd)
        exe = _exe(pid).rsplit(".", 1)[0] if pid else ""
        if force and _norm(exe) == "notepad":
            # «Without saving» is about Pixie's notes: the user's own tabs that Notepad restored into this window are
            # never discarded, the rest of the window gets the polite close.
            if _is_tracked_tab(hwnd, current):
                done += _close_tracked_tabs(hwnd, True)
            if _window_alive(hwnd):
                done.append(close_windows([(hwnd, _title(hwnd) or current, pid, exe)], force=False))
            continue
        done.append(close_windows([(hwnd, current, pid, exe)], force=force))
    for launcher in sorted(_launchers_started):
        if launcher == "steam" and "steam" in _running_exe_stems():
            try:
                os.startfile("steam://exit")  # noqa: S606 — Steam's own graceful shutdown
            except OSError as exc:
                done.append(f"❌ Could not ask Steam to exit: {exc}")
                continue
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and "steam" in _running_exe_stems():
                time.sleep(0.5)
            if "steam" in _running_exe_stems():
                done.append("⚠️ Steam (started by Pixie for the game) is still shutting down or asked something: tell "
                            "the user to check it.")
            else:
                _launchers_started.discard("steam")
                done.append("✅ Closed Steam (Pixie had started it for the game; verified: the process is gone).")
    note = ""
    if kept:
        note = (" Left open (they were already open before Pixie, which only brought them to the front): "
                + ", ".join(f"«{t}»" for t in kept[:6]) + ". Tell the user they stay open; close one only if the "
                "user names it (close_by_name).")
    if not done:
        return ("✅ Nothing to close: no window Pixie opened in this session is still open." + note +
                " Websites opened with open_url are tabs in the user's browser — they close those tabs themselves.")
    return " ".join(done) + note + (" Websites opened with open_url stay as tabs in the user's browser (not closed).")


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


_KNOWN_USER_FOLDERS = ("desktop", "documents", "downloads", "pictures", "music", "videos", "appdata", "onedrive",
                       "favorites", "contacts", "links", "saved games", "searches", "3d objects", "рабочий стол",
                       "документы", "загрузки", "изображения", "музыка", "видео")


def new_profile_folder_reason(path: str, resolved: str) -> str:
    """'' when fine; otherwise why a RELATIVE path must not create a new top-level folder in the user profile.
    A misheard folder name («прожекты» for «Projects» on the desktop) silently created C:\\Users\\<user>\\прожекты and the
    file went there (UE 5.7 run D-06). Absolute paths, ~/..., and existing folders are fine."""
    import difflib
    raw = str(path or "").strip().strip('"').strip("'")
    if not raw or os.path.isabs(os.path.expandvars(raw)) or raw.startswith("~") or "%" in raw:
        return ""
    parts = [p for p in raw.replace("\\", "/").split("/") if p and p != "."]
    if len(parts) < 2 and not resolved.endswith(os.sep):
        return ""   # a bare name: a file (or a folder asked for explicitly) right in the profile
    profile = os.path.expanduser("~")
    top = os.path.join(profile, parts[0])
    if os.path.isdir(top):
        return ""
    try:
        names = [n for n in os.listdir(profile) if os.path.isdir(os.path.join(profile, n)) and not n.startswith(".")]
    except OSError:
        names = []
    similar = difflib.get_close_matches(parts[0], names, 4, 0.5)
    # The folder the user meant usually lives in Desktop/Documents/Downloads, not in the profile root: «pixie_test»
    # heard as «test» got only profile-root suggestions, so the model invented «Desktop/piki test» (UE 5.5 run E2.1).
    nearby = _similar_in_user_folders(parts[0])
    hint = ""
    if nearby:
        hint = (" Existing folders with a similar name: " + ", ".join(nearby) + " — most likely the one the user meant: "
                "ASK «нашла <folder> — туда?» before creating anything; never make up a new folder name.")
    elif similar:
        hint = " Similar folders: " + ", ".join(similar) + "."
    return (f"there is no folder «{parts[0]}» in the user profile ({profile}); a relative path would create it there. "
            f"Check the name with the user (speech recognition may have misheard it), or give the full path "
            f"(e.g. Desktop/{'/'.join(parts)} or an absolute path).{hint}")


def _user_folder_roots() -> list[str]:
    profile = os.path.expanduser("~")
    roots = [os.path.join(profile, n) for n in ("Desktop", "Documents", "Downloads")]
    onedrive = os.environ.get("OneDrive", "")
    if onedrive:
        roots += [os.path.join(onedrive, n) for n in ("Desktop", "Documents", "Рабочий стол", "Документы")]
    return [r for r in dict.fromkeys(roots) if os.path.isdir(r)]


def _similar_in_user_folders(name: str, limit: int = 4) -> list[str]:
    """Full paths of folders one level inside Desktop/Documents/Downloads whose name looks like `name`."""
    hits: list[str] = []
    for root in _user_folder_roots():
        try:
            entries = [n for n in os.listdir(root) if os.path.isdir(os.path.join(root, n))]
        except OSError:
            continue
        for entry in entries:
            if entry.lower() == name.lower() or _looks_like(name, entry):
                hits.append(os.path.join(root, entry))
                if len(hits) >= limit:
                    return hits
    return hits


def _looks_like(asked: str, existing: str) -> bool:
    a, e = asked.lower(), existing.lower()
    if len(a) < 3 or a == e:
        return False
    tokens = [t for t in re.split(r"[\s_.\-]+", e) if t]
    if a in tokens or e.startswith(a) or e.endswith(a):
        return True
    if difflib.SequenceMatcher(None, a, e).ratio() >= 0.8:
        return True
    # Without separators and spaces: «piki test» vs «pixie_test» (0.74 as written, 0.82 squeezed).
    sa, se = _norm(a), _norm(e)
    return len(sa) >= 4 and difflib.SequenceMatcher(None, sa, se).ratio() >= 0.8


def similar_folder_reason(folder: str) -> str:
    """'' when fine; otherwise why creating the missing folder(s) of `folder` looks like a misheard existing name.
    Speech recognition dropped «pixie_» from «папка pixie_test» four times out of four; Pixie then created
    Desktop\\test\\заметки\\список.txt next to the real Desktop\\pixie_test (UE 5.6 stress run E2)."""
    path = os.path.abspath(folder)
    missing: list[str] = []
    current = path
    while current and not os.path.exists(current):
        parent = os.path.dirname(current)
        if parent == current:
            return ""
        missing.append(os.path.basename(current))
        current = parent
    if not missing or not os.path.isdir(current):
        return ""
    first = missing[-1]
    try:
        siblings = [n for n in os.listdir(current) if os.path.isdir(os.path.join(current, n))]
    except OSError:
        return ""
    similar = [n for n in siblings if _looks_like(first, n)][:3]
    if not similar:
        return ""
    return (f"there is no folder «{first}» in {current}, but there is " + ", ".join(f"«{n}»" for n in similar) +
            ". Speech recognition may have dropped part of the name: ask the user which folder they mean (nothing "
            f"was created). If they really want a NEW folder «{first}», create it first with action=mkdir "
            f"path={os.path.join(current, first)} and then repeat this call.")


def protected_folder_reason(path: str) -> str:
    """Why this path must not be deleted/renamed as a whole ('' = fine): a drive root, the user profile or one of
    its parents, a top-level user folder (Desktop, Documents, Downloads…), or a parent of Pixie itself.
    'удали папку рабочий стол' resolved to the whole Desktop, '.' to the whole profile."""
    try:
        full = os.path.normcase(os.path.abspath(path)).rstrip("\\/")
    except Exception:
        return "the path could not be read"
    drive, rest = os.path.splitdrive(full)
    if not rest.strip("\\/"):
        return "it is a whole drive"
    profile = os.path.normcase(os.path.abspath(os.path.expanduser("~"))).rstrip("\\/")
    if full == profile or profile.startswith(full + os.sep):
        return "it is your user folder (or contains it)"
    parent = os.path.dirname(full)
    name = os.path.basename(full).lower()
    onedrive = os.path.normcase(os.environ.get("OneDrive", "") or "").rstrip("\\/")
    if name in _KNOWN_USER_FOLDERS and (parent == profile or (onedrive and parent == onedrive)):
        return f"it is the whole «{os.path.basename(os.path.abspath(path))}» folder of your profile"
    here = os.path.normcase(os.path.abspath(os.path.dirname(__file__)))
    if here == full or here.startswith(full + os.sep):
        return "Pixie itself lives in it"
    # System folders (found by the Windows check: C:\Windows was not protected). Nothing inside Windows may be
    # deleted or renamed; Program Files / ProgramData only not as a whole (an app folder inside is the user's call).
    windir = os.path.normcase(os.path.abspath(os.environ.get("SystemRoot") or os.environ.get("windir")
                                              or (drive + "\\Windows"))).rstrip("\\/")
    if full == windir or full.startswith(windir + os.sep):
        return "it is the Windows system folder (or inside it)"
    for var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData"):
        value = os.environ.get(var)
        if value and full == os.path.normcase(os.path.abspath(value)).rstrip("\\/"):
            return f"it is the system folder «{value}»"
    return ""


def send_to_recycle_bin(path: str) -> tuple[bool, str]:
    """Delete to the Recycle Bin (recoverable), never permanently. Refuses drives without a Recycle Bin
    (removable/network), where the shell would delete for good without asking."""
    full = os.path.abspath(path)
    try:
        drive_type = kernel32.GetDriveTypeW(os.path.splitdrive(full)[0] + "\\")
    except Exception:
        drive_type = 0
    if drive_type != 3:   # DRIVE_FIXED
        return False, ("this drive has no Recycle Bin (removable or network drive), so it would be deleted forever — "
                       "nothing was deleted; the user can delete it by hand")

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI, FOF_WANTNUKEWARNING = (
        3, 0x4, 0x10, 0x40, 0x400, 0x4000)
    op = SHFILEOPSTRUCTW(None, FO_DELETE, full + "\0", None,
                         FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI | FOF_WANTNUKEWARNING,
                         False, None, None)
    try:
        rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    except Exception as exc:
        return False, str(exc)
    if rc != 0 or op.fAnyOperationsAborted:
        return False, f"Windows refused (code {rc}; the file may be open in another program)"
    if os.path.exists(full):
        return False, "it is still there (open in another program?)"
    return True, ""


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
