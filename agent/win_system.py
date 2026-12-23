"""win_system.py — system-level Windows tools for Pixie's second brain (whole-PC, IDE-agent reach).

The heavy models (Claude Code and OpenRouter) do not work only inside the Unreal project any more: they can
work across the whole Windows PC like a desktop IDE agent:

  * files anywhere the user can write (`list_dir`, `read_file`, `write_file`, `edit_file`, `search_files`,
    `find_files`, `delete_path`) — used by OpenRouter's local tools; Claude Code has its own native ones;
  * the desktop: Pixie's own Windows tools (open_app, open_url, focus_window, type_text, press_key,
    window_control) are published on Pixie's MCP endpoint for both brains;
  * this module's MCP tools: `system_info`, `list_processes`, `kill_process`, `list_windows`, `screenshot`,
    `clipboard`.

Safety (shared with Pixie's own terminal): destructive disk/system commands are refused, and writes/deletes
inside Windows, Program Files, ProgramData\\Microsoft, boot/recovery, drive roots, the user profile folder
itself and Pixie's own folder are blocked. Reading is allowed everywhere.

Standard library only (ctypes + win_apps); unit-testable on Windows without any third-party module.
"""

from __future__ import annotations

import csv
import fnmatch
import io
import os
import re
import subprocess
import tempfile
import time

import win_apps

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# ---------------------------------------------------------------------------
# Safety: what must never be destroyed from a tool
# ---------------------------------------------------------------------------

_ALWAYS_BLOCKED = [
    (r"\bformat(\.com)?\s+[a-z]:", "disk formatting"),
    (r"\bdiskpart\b", "diskpart"),
    (r"\bbcdedit\b", "Windows boot loader"),
    (r"\bvssadmin\b.*\bdelete\b", "deleting shadow copies"),
    (r"\bwbadmin\b.*\bdelete\b", "deleting backups"),
    (r"\bcipher\b.*\s/w", "wiping a disk"),
    (r"\breg(\.exe)?\s+delete\s+hk(lm|ey_local_machine)", "deleting HKLM registry keys"),
    (r"\b(rd|rmdir)\b.*\s/s\b.*\b[a-z]:\\?\s*$", "deleting a whole disk"),
    (r"\b(del|erase)\b.*\s/s\b.*\b[a-z]:\\(\*(\\.\*)?)?\s*$", "deleting every file on a disk"),
    (r"remove-item\b.*-recurse.*\b[a-z]:\\?\s*['\"]?\s*$", "deleting a whole disk"),
    (r"\b(shutdown|restart-computer|stop-computer)\b", "shutting down the PC"),
]
_SYSTEM_PATHS = (r"([a-z]:\\windows\b|\\system32\b|\\syswow64\b|program files|programdata\\microsoft"
                 r"|[a-z]:\\boot\b|[a-z]:\\recovery\b|%windir%|%systemroot%|\$env:windir|\$env:systemroot)")
_DESTRUCTIVE_VERBS = (r"\b(del|erase|rd|rmdir|rm|remove-item|move|ren|rename|takeown|icacls|attrib|"
                      r"set-content|clear-content|out-file)\b")

_CRITICAL_PROCESSES = {
    "system", "system idle process", "registry", "memory compression", "smss.exe", "csrss.exe",
    "wininit.exe", "services.exe", "lsass.exe", "winlogon.exe", "dwm.exe", "svchost.exe", "fontdrvhost.exe",
    "explorer.exe", "sihost.exe", "ctfmon.exe",
}


def blocked_terminal_reason(command: str) -> str | None:
    """The reason a shell command must not be run, or None (same rules as Pixie's own terminal)."""
    text = " ".join(str(command or "").lower().split())
    for pattern, reason in _ALWAYS_BLOCKED:
        if re.search(pattern, text):
            return reason
    if re.search(_DESTRUCTIVE_VERBS, text):
        match = re.search(_SYSTEM_PATHS, text)
        if match:
            return f"changing a system folder ({match.group(0)})"
    return None


def resolve_path(path: str, base: str = "") -> str:
    """Expand ~, %VARS% and forward slashes; a relative path starts in `base` (project folder) or the profile."""
    text = str(path or "").strip().strip('"').strip("'")
    if not text:
        return ""
    text = os.path.expandvars(text)
    text = os.path.expanduser(text)
    text = text.replace("/", os.sep)
    if not os.path.isabs(text):
        anchor = base if base else os.path.expanduser("~")
        text = os.path.join(anchor, text)
    return os.path.normpath(text)


def fixed_drives() -> list[str]:
    """Roots of the fixed (hard disk / SSD) drives, e.g. ['C:\\\\', 'D:\\\\']."""
    try:
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
    except Exception:
        return []
    roots = []
    for i in range(26):
        if mask & (1 << i):
            root = f"{chr(65 + i)}:\\"
            try:
                if ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)) == 3:  # DRIVE_FIXED
                    roots.append(root)
            except Exception:
                continue
    return roots


def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _same_or_inside(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([_norm(path), _norm(root)]) == _norm(root)
    except ValueError:
        return False


def _protected_roots() -> list[tuple[str, str]]:
    """(root, human label) folders that tools may read but never write or delete inside."""
    roots: list[tuple[str, str]] = []
    windir = os.environ.get("WINDIR") or os.environ.get("SystemRoot") or r"C:\Windows"
    roots += [(windir, "a Windows system folder"),
              (os.path.join(windir, "System32"), "a Windows system folder"),
              (os.path.join(windir, "SysWOW64"), "a Windows system folder")]
    for env_name in ("ProgramFiles", "ProgramFiles(x86)"):
        value = os.environ.get(env_name)
        if value:
            roots.append((value, "Program Files"))
    program_data = os.environ.get("ProgramData")
    if program_data:
        roots.append((os.path.join(program_data, "Microsoft"), "ProgramData\\Microsoft"))
    for drive in fixed_drives():
        roots += [(os.path.join(drive, "$Recycle.Bin"), "the Recycle Bin"),
                  (os.path.join(drive, "System Volume Information"), "System Volume Information"),
                  (os.path.join(drive, "Boot"), "the boot folder"),
                  (os.path.join(drive, "Recovery"), "the recovery folder")]
    home = os.path.expanduser("~")
    if home:
        roots.append((home, "the user profile folder itself"))
        roots.append((os.path.dirname(home), "the Users folder"))
    try:
        from config_loader import BASE_DIR
        roots.append((str(BASE_DIR), "Pixie's own folder"))
    except Exception:
        pass
    return roots


def in_system_folder(path: str) -> bool:
    """True inside the real Windows / Program Files / boot / recovery folders (compared folder by folder, not by a
    word somewhere in the path)."""
    full = resolve_path(path)
    if not full:
        return False
    drive = os.path.splitdrive(full)[0] + os.sep
    roots = [os.environ.get("WINDIR") or os.environ.get("SystemRoot") or r"C:\Windows",
             os.path.join(os.environ.get("ProgramData") or r"C:\ProgramData", "Microsoft")]
    roots += [os.environ.get(v) or d for v, d in (("ProgramFiles", r"C:\Program Files"),
                                                  ("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                                                  ("ProgramW6432", r"C:\Program Files"))]
    roots += [os.path.join(drive, n) for n in ("Boot", "Recovery", "EFI", "System Volume Information", "$Recycle.Bin")]
    return any(_same_or_inside(full, root) for root in roots)


# Text that is neither UTF-8 nor UTF-16: the Windows language of this PC first.
ANSI_CODECS = ("mbcs", "cp1251") if os.name == "nt" else ("cp1251",)


def decode_text(raw: bytes, partial: bool = False) -> str | None:
    """The text of a file in any usual Windows encoding (UTF-8/16 with or without BOM, then the ANSI code page), or
    None for binary data. partial=True: `raw` is only the beginning and may end in the middle of a character."""
    decoded = _decode_exact(raw, partial)
    return None if decoded is None else decoded[0]


def _decode_exact(raw: bytes, partial: bool = False) -> tuple[str, str] | None:
    """(text, python codec that writes it back the same way) or None for binary data."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", "replace"), "utf-8-sig"
    for bom, codec in ((b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
        if raw.startswith(bom):
            return raw[2:].decode(codec, "replace"), codec
    if b"\x00" in raw:
        return None
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError as exc:
        if partial and exc.start >= len(raw) - 4:
            return raw[:exc.start].decode("utf-8"), "utf-8"
    for codec in ANSI_CODECS:
        try:
            return raw.decode(codec), codec
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("latin-1"), "latin-1"


def write_block_reason(path: str) -> str:
    """Why a file/folder path must not be written or deleted, or '' when it is allowed."""
    full = resolve_path(path)
    if not full:
        return "the path is empty"
    _drive, tail = os.path.splitdrive(full)
    if not tail or tail in ("\\", "/"):
        return f"{full} is a drive root: whole drives are never changed by tools"
    for root, label in _protected_roots():
        if not root:
            continue
        if _same_or_inside(full, root):
            if label in ("the user profile folder itself", "the Users folder") and _norm(full) != _norm(root):
                continue          # subfolders like Downloads / Desktop are fine
            return f"{full} is inside {label}: writes and deletes there are blocked for safety"
    return ""


# ---------------------------------------------------------------------------
# Files anywhere on the PC
# ---------------------------------------------------------------------------

_BINARY_EXT = {".uasset", ".umap", ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".dll", ".exe", ".pdb",
               ".lib", ".obj", ".bin", ".pdf", ".zip", ".7z", ".rar", ".pak", ".ttf", ".otf", ".wav", ".mp3",
               ".ogg", ".mp4", ".avi", ".mov", ".dds", ".fbx", ".glb", ".sys", ".msi", ".cab"}
_SKIP_DIRS = {".git", "binaries", "intermediate", "saved", "deriveddatacache", "node_modules", "__pycache__",
              ".venv", "venv", ".idea", ".vs", "$recycle.bin", "system volume information"}


class SystemToolError(Exception):
    """A tool misuse the model can fix: returned as a ❌ text, never a crash."""


def fmt_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def looks_text(path: str) -> bool:
    if os.path.splitext(path)[1].lower() in _BINARY_EXT:
        return False
    try:
        with open(path, "rb") as handle:
            head = handle.read(1024)
    except OSError:
        return False
    return b"\x00" not in head


def list_dir(path: str, base: str = "", limit: int = 250) -> str:
    full = resolve_path(path or ".", base)
    if not os.path.isdir(full):
        raise SystemToolError(f"Not a folder: {full}")
    with os.scandir(full) as scan:
        entries = sorted(scan, key=lambda e: (not e.is_dir(), e.name.lower()))
    lines: list[str] = []
    for index, entry in enumerate(entries):
        if index >= limit:
            lines.append(f"… ({len(entries) - index} more entries not shown)")
            break
        if entry.is_dir():
            lines.append(f"{entry.name}/")
        else:
            try:
                size = entry.stat().st_size
            except OSError:
                size = 0
            lines.append(f"{entry.name} ({fmt_size(size)})")
    return "\n".join(lines) or "(empty folder)"


def read_file(path: str, start_line=None, end_line=None, base: str = "", max_chars: int = 30000) -> str:
    full = resolve_path(path, base)
    if not full:
        raise SystemToolError("Give a file path.")
    if not os.path.exists(full):
        raise SystemToolError(f"No such file: {full}")
    if os.path.isdir(full):
        raise SystemToolError(f"{full} is a folder: use list_dir.")
    try:
        with open(full, "rb") as handle:
            text = decode_text(handle.read())
    except OSError as exc:
        raise SystemToolError(f"Could not read {full}: {exc}")
    if text is None:
        raise SystemToolError(f"{full} is a binary file, not text.")
    lines = text.splitlines()
    try:
        start = max(1, int(start_line)) if start_line not in (None, "") else 1
    except (TypeError, ValueError):
        start = 1
    try:
        end = int(end_line) if end_line not in (None, "") else len(lines)
    except (TypeError, ValueError):
        end = len(lines)
    text = "\n".join(lines[start - 1:max(start - 1, end)])
    if not text:
        return "(empty file)"
    if len(text) > max_chars:
        text = text[:max_chars] + "\n… (truncated: read a smaller line range)"
    return text



def write_file(path: str, content: str, base: str = "", append: bool = False) -> str:
    full = resolve_path(path, base)
    if not full:
        raise SystemToolError("Give a file path.")
    reason = write_block_reason(full)
    if reason:
        raise SystemToolError(reason)
    content = "" if content is None else str(content)
    try:
        parent = os.path.dirname(full)
        if parent:
            os.makedirs(parent, exist_ok=True)
        mode = "a" if append else "w"
        with open(full, mode, encoding="utf-8", newline="\n") as handle:
            handle.write(content)
    except OSError as exc:
        raise SystemToolError(f"Could not write {full}: {exc}")
    return f"✅ Wrote {len(content)} characters to {full}."


def edit_file(path: str, old_text: str, new_text: str, base: str = "") -> str:
    full = resolve_path(path, base)
    if not full:
        raise SystemToolError("Give a file path.")
    reason = write_block_reason(full)
    if reason:
        raise SystemToolError(reason)
    old = "" if old_text is None else str(old_text)
    new = "" if new_text is None else str(new_text)
    if not old:
        raise SystemToolError("Give old_text: the exact text to replace.")
    if os.path.isdir(full):
        raise SystemToolError(f"{full} is a folder: use write_file.")
    try:
        with open(full, "rb") as handle:
            raw = handle.read()
    except OSError as exc:
        raise SystemToolError(f"Could not read {full}: {exc}")
    # The file keeps its encoding and line ends. It used to be read as UTF-8 with replacement characters and written
    # back with LF: one edit destroyed every Cyrillic letter of a cp1251 file and rewrote all CRLF lines.
    decoded = _decode_exact(raw)
    if decoded is None:
        raise SystemToolError(f"{full} is a binary file: it was not changed.")
    text, codec = decoded
    crlf = "\r\n" in text
    if crlf:
        text, old, new = (t.replace("\r\n", "\n") for t in (text, old, new))
    count = text.count(old)
    if count == 0:
        raise SystemToolError(f"old_text was not found in {full}. Read the file again and copy the exact text, "
                              "including whitespace.")
    if count > 1:
        raise SystemToolError(f"old_text appears {count} times in {full}: add more surrounding text so it matches "
                              "exactly once.")
    try:
        result = text.replace(old, new, 1)
        if crlf:
            result = result.replace("\n", "\r\n")
        try:
            data = result.encode(codec)
        except UnicodeEncodeError:
            raise SystemToolError(f"{full} is saved in {codec}, which has no such characters as in new_text: nothing was "
                                  "changed. Rewrite the file with write_file (UTF-8) if that is fine.")
        if codec in ("utf-16-le", "utf-16-be"):
            data = raw[:2] + data
        with open(full, "wb") as handle:
            handle.write(data)
    except OSError as exc:
        raise SystemToolError(f"Could not write {full}: {exc}")
    return f"✅ Edited {full}."


def delete_path(path: str, recursive: bool = False, base: str = "") -> str:
    full = resolve_path(path, base)
    if not full:
        raise SystemToolError("Give a path to delete.")
    if not os.path.exists(full):
        raise SystemToolError(f"Nothing to delete: {full} does not exist.")
    reason = write_block_reason(full)
    if reason:
        raise SystemToolError(reason)
    try:
        if os.path.isdir(full):
            if recursive:
                import shutil
                shutil.rmtree(full)
                return f"✅ Deleted the folder {full} with everything inside."
            os.rmdir(full)
            return f"✅ Deleted the empty folder {full}."
        os.remove(full)
        return f"✅ Deleted the file {full}."
    except OSError as exc:
        raise SystemToolError(f"Could not delete {full}: {exc}")



def search_files(query: str, path: str = "", max_results: int = 50, base: str = "") -> str:
    query = str(query or "").strip()
    if not query:
        raise SystemToolError("Give query: the text or regular expression to find.")
    try:
        pattern = re.compile(query, re.IGNORECASE)
    except re.error:
        pattern = re.compile(re.escape(query), re.IGNORECASE)
    root = resolve_path(path or ".", base)
    if not os.path.exists(root):
        raise SystemToolError(f"Not found: {root}")
    limit = max(1, min(200, int(max_results or 50)))
    files = [root] if os.path.isfile(root) else []
    if not files:
        for folder, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d.lower() not in _SKIP_DIRS)
            files.extend(os.path.join(folder, name) for name in sorted(filenames))
    matches: list[str] = []
    scanned = 0
    for file_path in files:
        if scanned >= 400 or len(matches) >= limit:
            break
        if not looks_text(file_path):
            continue
        scanned += 1
        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as handle:
                for number, line in enumerate(handle, 1):
                    if pattern.search(line):
                        matches.append(f"{file_path}:{number}: {line.strip()[:300]}")
                        if len(matches) >= limit:
                            break
        except OSError:
            continue
    return "\n".join(matches) or "No matches."


def find_files(pattern: str, path: str = "", base: str = "") -> str:
    pattern = str(pattern or "").strip().replace("\\", "/")
    if not pattern:
        raise SystemToolError("Give pattern: a glob such as **/*.ps1.")
    root = resolve_path(path or ".", base)
    if not os.path.isdir(root):
        raise SystemToolError(f"Not a folder: {root}")
    bare = "/" not in pattern
    found: list[str] = []
    for folder, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in _SKIP_DIRS)
        for name in sorted(filenames):
            rel = os.path.relpath(os.path.join(folder, name), root).replace("\\", "/")
            if fnmatch.fnmatch(name if bare else rel, pattern) or (
                    pattern.startswith("**/") and fnmatch.fnmatch(rel, pattern[3:])):
                found.append(os.path.join(folder, name))
                if len(found) >= 300:
                    return "\n".join(found) + "\n… (more than 300 files: narrow the pattern)"
    return "\n".join(found) or "No files match."



# ---------------------------------------------------------------------------
# System, processes, windows, screen, clipboard
# ---------------------------------------------------------------------------

def _console_output(raw: bytes | str) -> str:
    return win_apps.decode_console_output(raw)


def _screen_summary() -> str:
    """Geometry of the primary screen and the virtual desktop (from win_display)."""
    try:
        import win_display
        return win_display.screen_summary()
    except Exception:
        return "unknown"


def _run_short(args: list[str], timeout: float = 15.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
        text = _console_output(proc.stdout or b"") + _console_output(proc.stderr or b"")
        return proc.returncode, text.strip()
    except Exception as exc:
        return -1, str(exc)


def system_info() -> str:
    """OS, user, folders, CPU/RAM, disks and Python — one compact text."""
    import sys as _sys
    info = win_apps.windows_info()
    lines = [
        f"OS: {info.get('os', '')} (build {info.get('build', 0)})",
        f"User: {info.get('user', '')} — profile: {info.get('profile', '')}",
        f"Screen: {_screen_summary()}",
        f"Desktop: {info.get('desktop', '')}",
        f"Downloads: {info.get('downloads', '')}",
        f"Documents: {info.get('documents', '')}",
        f"Computer: {os.environ.get('COMPUTERNAME', '')}  ·  Python: {_sys.version.split()[0]}",
    ]
    try:
        import shutil
        for drive in fixed_drives():
            try:
                usage = shutil.disk_usage(drive)
                lines.append(f"Disk {drive} {usage.total // (1024 ** 3)} GB total, "
                             f"{usage.free // (1024 ** 3)} GB free")
            except OSError:
                continue
    except Exception:
        pass
    rc, out = _run_short(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                          "$c=Get-CimInstance Win32_Processor | Select-Object -First 1; "
                          "$m=(Get-CimInstance Win32_OperatingSystem).TotalVisibleMemorySize; "
                          "Write-Output ('CPU: ' + $c.Name.Trim()); "
                          "Write-Output ('Cores: ' + $c.NumberOfCores + ' / ' + $c.NumberOfLogicalProcessors); "
                          "Write-Output ('RAM: ' + [math]::Round($m/1MB,1) + ' GB')"], timeout=12.0)
    if rc == 0 and out:
        lines.extend(line.strip() for line in out.splitlines() if line.strip())
    return "\n".join(lines)


def _tasklist_rows() -> list[tuple[str, int, str]]:
    """[(image name, pid, memory)] from `tasklist` (CSV, OEM/UTF-8 decoded)."""
    rc, out = _run_short(["tasklist", "/fo", "csv", "/nh"], timeout=15.0)
    rows: list[tuple[str, int, str]] = []
    if rc != 0 or not out:
        return rows
    for row in csv.reader(io.StringIO(out)):
        if len(row) < 5:
            continue
        name = str(row[0]).strip()
        try:
            pid = int(str(row[1]).strip())
        except ValueError:
            continue
        rows.append((name, pid, str(row[4]).strip()))
    return rows


def list_processes(name_filter: str = "", limit: int = 60) -> str:
    """Running processes (name, PID, memory); optional case-insensitive name filter."""
    needle = str(name_filter or "").strip().lower()
    rows = [r for r in _tasklist_rows() if not needle or needle in r[0].lower()]
    if not rows:
        return "No processes match." if needle else "Could not read the process list."
    rows = rows[:max(1, min(200, int(limit or 60)))]
    return "\n".join(f"{name}  pid={pid}  mem={memory}" for name, pid, memory in rows)


def _kill_pid_safe(pid: int) -> tuple[bool, str]:
    if not pid:
        return False, "no pid"
    if pid == os.getpid():
        return False, "that is Pixie's own process"
    for name, row_pid, _memory in _tasklist_rows():
        if row_pid == pid and name.lower() in _CRITICAL_PROCESSES:
            return False, f"{name} is a critical system process"
    # Verified by the process being gone: taskkill prints «Успешно» on a Russian Windows, so looking for the word
    # SUCCESS reported every stopped program as a failure.
    return win_apps.kill_pid_verified(pid)



def kill_process(pid=None, name: str = "") -> str:
    """Stop a process by PID or by image name (critical Windows processes and Pixie itself are refused)."""
    if pid not in (None, ""):
        try:
            pid_int = int(pid)
        except (TypeError, ValueError):
            raise SystemToolError("pid must be a number from list_processes.")
        ok, detail = _kill_pid_safe(pid_int)
        if ok:
            return f"✅ Stopped process pid={pid_int}."
        raise SystemToolError(f"Could not stop pid={pid_int}: {detail}")
    needle = str(name or "").strip().lower()
    if not needle:
        raise SystemToolError("Give pid or name (from list_processes).")
    rows = _tasklist_rows()
    # The exact image name first: name='code' must not also stop CodeHelper.exe, or 'node' every program with it.
    targets = [(n, p) for n, p, _m in rows if n.lower() in (needle, needle + ".exe")]
    if not targets and len(needle) >= 4:
        targets = [(n, p) for n, p, _m in rows if needle in n.lower()]
    if not targets:
        raise SystemToolError(f"No running process matches «{name}».")
    killed, failed = [], []
    for exe, row_pid in targets:
        ok, detail = _kill_pid_safe(row_pid)
        if ok:
            killed.append(f"{exe} ({row_pid})")
        else:
            failed.append(f"{exe}: {detail}")
    if killed:
        return "✅ Stopped: " + ", ".join(killed) + (("; refused: " + "; ".join(failed)) if failed else "")
    raise SystemToolError("Nothing was stopped: " + "; ".join(failed))


def list_windows() -> str:
    """Visible top-level windows with their program name and PID."""
    try:
        lines = []
        for hwnd, title in win_apps.top_windows():
            pid = win_apps.window_pid(hwnd)
            try:
                exe = win_apps._exe(pid)
            except Exception:
                exe = ""
            lines.append(f"{title}  ·  {exe or '?'}  pid={pid}")
            if len(lines) >= 80:
                lines.append("… (more windows not shown)")
                break
        return "\n".join(lines) or "No visible windows."
    except Exception as exc:
        return f"❌ Could not list windows: {exc}"


def screenshot(path: str = "") -> str:
    """Save a screenshot of the whole screen as PNG and return its path (Claude can open the image)."""
    target = resolve_path(path) if path else os.path.join(tempfile.gettempdir(),
                                                          f"pixie_screenshot_{int(time.time())}.png")
    parent = os.path.dirname(target)
    if parent:
        try:
            os.makedirs(parent, exist_ok=True)
        except OSError as exc:
            raise SystemToolError(f"Could not create {parent}: {exc}")
    note = ""
    try:
        from PIL import ImageGrab
        import win_display
        # Physical pixels on every monitor, whatever the process awareness.
        with win_display._dpi_scope():
            image = ImageGrab.grab(all_screens=True)
            import ctypes
            import screen_privacy
            user32 = ctypes.windll.user32
            screen_privacy.redact(image, (user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)))
        image.save(target)
        try:
            note = win_display.screenshot_note(image.size[0], image.size[1])
        except Exception:
            note = ""
    except Exception as exc:
        raise SystemToolError(f"Could not take a screenshot: {exc}")
    return f"✅ Screenshot saved: {target}{note}"


def clipboard(action: str = "read", text: str = "") -> str:
    """Read or write the Windows clipboard text: action=read | write (with text)."""
    action = str(action or "read").strip().lower()
    try:
        import pyperclip
    except Exception as exc:
        raise SystemToolError(f"The clipboard is not available ({exc}).")
    if action == "write":
        if text is None:
            raise SystemToolError("Give text for clipboard action=write.")
        pyperclip.copy(str(text))
        return f"✅ Copied {len(str(text))} characters to the clipboard."
    if action == "read":
        data = pyperclip.paste()
        return str(data) if data else "(the clipboard has no text)"
    raise SystemToolError("action must be read or write.")



# ---------------------------------------------------------------------------
# MCP tools published to the second brain (JSON Schema, used by Claude and OpenRouter)
# ---------------------------------------------------------------------------

def _tool(name: str, description: str, properties: dict | None = None,
          required: list[str] | None = None) -> dict:
    schema: dict = {"type": "object", "properties": properties or {}}
    if required:
        schema["required"] = required
    return {"name": name, "description": description, "inputSchema": schema}


SYSTEM_TOOLS: list[dict] = [
    _tool("system_info", "Windows facts of this PC: OS version, user, folders (Desktop/Downloads/Documents), "
                         "disks free space, CPU and RAM. Read this before system-level work."),
    _tool("list_processes", "List running Windows processes (image name, PID, memory). Optional filter=name part.",
          {"filter": {"type": "string", "description": "Only processes whose name contains this text."},
           "limit": {"type": "integer", "description": "Maximum rows (default 60)."}}),
    _tool("kill_process", "Stop a process by PID or image name (e.g. a stuck program the task started). "
                          "Critical Windows processes and Pixie itself are refused.",
          {"pid": {"type": "integer", "description": "Process id from list_processes."},
           "name": {"type": "string", "description": "Image name or part of it, e.g. 'notepad'."}}),
    _tool("list_windows", "List the visible top-level windows on the desktop (title, program, PID) — to see "
                          "which app windows are open before focusing or closing one."),
    _tool("screenshot", "Take a screenshot of the whole desktop (all monitors together) and save it as PNG; returns "
                        "the file path plus how the image pixels map to desktop pixels. "
                        "Use it to see the state of the desktop/apps (Claude can read the PNG file).",
          {"path": {"type": "string", "description": "Optional file path; default is a file in %TEMP%."}}),
    _tool("clipboard", "Read or write the Windows clipboard text.",
          {"action": {"type": "string", "enum": ["read", "write"]},
           "text": {"type": "string", "description": "Text to copy for action=write."}},
          ["action"]),
]
TOOL_NAMES = {t["name"] for t in SYSTEM_TOOLS}


def call(name: str, args: dict | None = None) -> str:
    """Runs one of SYSTEM_TOOLS. Tool problems come back as ❌ text, never as exceptions."""
    args = args if isinstance(args, dict) else {}
    try:
        if name == "system_info":
            return system_info()
        if name == "list_processes":
            return list_processes(args.get("filter", ""), args.get("limit", 60))
        if name == "kill_process":
            return kill_process(args.get("pid"), args.get("name", ""))
        if name == "list_windows":
            return list_windows()
        if name == "screenshot":
            return screenshot(args.get("path", ""))
        if name == "clipboard":
            return clipboard(args.get("action", "read"), args.get("text", ""))
    except SystemToolError as exc:
        return f"❌ {exc}"
    except Exception as exc:
        return f"❌ {name}: {exc}"
    return f"❌ Unknown system tool: {name}"

