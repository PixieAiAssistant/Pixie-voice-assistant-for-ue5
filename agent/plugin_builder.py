"""Builds PixieBridge on the user's PC when the engine does not match a shipped package.

Why: an editor plugin is a DLL compiled against one engine version AND one engine BuildId (Unreal's module manager
skips a module whose UnrealEditor.modules BuildId differs from the engine's), and building it needs that engine. Every
supported UE 5 version (5.5 – 5.9) ships a prebuilt package; this module compiles the same version-independent source
(all API differences sit behind PIXIE_UE_AT_LEAST in PixieCommon.h) on the user's PC for a hotfix / source build of
that version whose BuildId does not match the shipped DLL, for a version without a shipped package yet, or for a newer
engine before its package is added — with the engine the user already has and their Visual Studio, the same
`RunUAT BuildPlugin` that ue_plugin/build_plugin.ps1 runs for a shipped build.

Result: <BASE_DIR>/plugin_builds/<version>/PixieBridge, picked up by ue_versions.plugin_package(). Progress and the
outcome are written to status.json next to it, so the dashboard and the agent (two processes) see the same build;
a lock file keeps them from building twice. Everything except Blueprint graph editing works without the plugin,
so a missing compiler or a failed build costs only that.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import ue_versions

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
BUILD_TIMEOUT = 40 * 60          # seconds: a cold build of a small editor plugin takes 2-10 minutes
STATUS_FILE = "status.json"
LOG_FILE = "build.log"
LOCK_FILE = "building.lock"
VSWHERE = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
_SECRET_ENV = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENAI_API_KEY", "PIXIE_LICENSE_KEY",
               "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENROUTER_API_KEY")

# Visual Studio majors each engine line is known to build with (16 = 2019, 17 = 2022, 18 = 2026). Another major is
# still tried — Unreal's build tool decides — but the user is told which one the engine expects if it fails.
# UE 5.3 moved to C++20 and Visual Studio 2022 (VS 2019 is no longer expected from 5.3 on).
_KNOWN_VS = {(5, 0): (16, 17), (5, 1): (16, 17), (5, 2): (16, 17), (5, 3): (17,)}
_DEFAULT_VS = (17, 18)


def expected_vs(version: str) -> tuple[int, ...]:
    key = ue_versions._version_key(ue_versions.major_minor(version) or "0.0")[:2]
    return _KNOWN_VS.get(tuple(key), _DEFAULT_VS)


def vs_label(major: int) -> str:
    return {16: "Visual Studio 2019", 17: "Visual Studio 2022", 18: "Visual Studio 2026"}.get(major, f"Visual Studio {major}")


# ---------------------------------------------------------------------------
# What is needed: the engine of that version and a C++ toolchain
# ---------------------------------------------------------------------------

def find_visual_studio(run=subprocess.run, vswhere: Path | None = None) -> list[dict]:
    """Visual Studio / Build Tools installations that have the C++ toolset: [{"path", "major", "name"}]."""
    exe = Path(vswhere or VSWHERE)
    if not exe.is_file():
        return []
    try:
        proc = run([str(exe), "-products", "*", "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                    "-format", "json", "-utf8"], capture_output=True, timeout=30, creationflags=CREATE_NO_WINDOW)
        data = json.loads((proc.stdout or b"[]").decode("utf-8", "replace") or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    found = []
    for item in data if isinstance(data, list) else []:
        version = str(item.get("installationVersion") or "")
        major = int(version.split(".")[0]) if version[:1].isdigit() else 0
        found.append({"path": str(item.get("installationPath") or ""), "major": major,
                      "name": str(item.get("displayName") or vs_label(major))})
    return found


@dataclass
class Readiness:
    code: str                     # ready | no_source | no_engine | no_compiler
    version: str
    engine: Path | None = None
    compilers: list[dict] = field(default_factory=list)
    note: str = ""                # e.g. "UE 5.2 expects Visual Studio 2019 or 2022"

    @property
    def ready(self) -> bool:
        return self.code == "ready"


def readiness(version: str, config: dict | None = None, engines: dict | None = None,
              compilers: list[dict] | None = None) -> Readiness:
    mm = ue_versions.major_minor(version)
    if ue_versions.plugin_source() is None:
        return Readiness("no_source", mm)
    engine = (engines if engines is not None else ue_versions.installed_engines(config)).get(mm)
    if not engine or not (Path(engine) / "Engine" / "Build" / "BatchFiles" / "RunUAT.bat").is_file():
        return Readiness("no_engine", mm)
    tools = compilers if compilers is not None else find_visual_studio()
    expected = expected_vs(mm)
    note = f"UE {mm} expects " + " or ".join(vs_label(m) for m in expected)
    if not tools:
        return Readiness("no_compiler", mm, Path(engine), [], note)
    return Readiness("ready", mm, Path(engine), tools, "" if any(t["major"] in expected for t in tools) else note)


# ---------------------------------------------------------------------------
# Status shared by the dashboard and the agent
# ---------------------------------------------------------------------------

def build_dir(version: str) -> Path:
    return ue_versions.LOCAL_BUILDS_DIR / (ue_versions.major_minor(version) or "unknown")


def log_path(version: str) -> Path:
    return build_dir(version) / LOG_FILE


def _write_status(version: str, **data) -> None:
    folder = build_dir(version)
    folder.mkdir(parents=True, exist_ok=True)
    data.setdefault("version", ue_versions.major_minor(version))
    tmp = folder / (STATUS_FILE + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, folder / STATUS_FILE)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        # Explicit prototypes: OpenProcess returns a 64-bit HANDLE (the default c_int restype truncates it).
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    except (AttributeError, OSError):
        return True  # cannot tell: trust the lock's age instead
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def status(version: str) -> dict:
    """{"state": idle|building|done|failed, ...}. A build whose process died is reported as failed."""
    folder = build_dir(version)
    try:
        data = json.loads((folder / STATUS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    state = data.get("state") or "idle"
    if state == "building":
        started = float(data.get("started") or 0)
        if not _pid_alive(int(data.get("pid") or 0)) or time.time() - started > BUILD_TIMEOUT + 300:
            data.update(state="failed", code="interrupted", detail="the build stopped (Pixie was closed?)")
    data.setdefault("state", state)
    return data


def _acquire_lock(version: str) -> bool:
    folder = build_dir(version)
    folder.mkdir(parents=True, exist_ok=True)
    lock = folder / LOCK_FILE
    for _ in range(2):
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                owner = json.loads(lock.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                owner = {}
            stale = (not _pid_alive(int(owner.get("pid") or 0))
                     or time.time() - float(owner.get("time") or 0) > BUILD_TIMEOUT + 300)
            if not stale:
                return False
            try:
                lock.unlink()
            except OSError:
                return False
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "time": time.time()}, f)
        return True
    return False


def _release_lock(version: str) -> None:
    try:
        (build_dir(version) / LOCK_FILE).unlink()
    except OSError:
        pass


def is_building(version: str) -> bool:
    return status(version).get("state") == "building"


# ---------------------------------------------------------------------------
# The build
# ---------------------------------------------------------------------------

def _work_root(version: str) -> Path:
    """Unreal's build tool dislikes long and non-ASCII paths (a Cyrillic user name is common): build in a short
    ASCII folder when the Pixie folder is not one, then copy the result back."""
    preferred = build_dir(version) / "work"
    text = str(preferred)
    if text.isascii() and len(text) < 90:
        return preferred
    drive = os.environ.get("SystemDrive", "C:")
    return Path(drive + os.sep) / "PixieBuild" / ue_versions.major_minor(version)


def _prepare_source(source: Path, target: Path, version: str) -> Path:
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("Binaries", "Intermediate", "*.pdb"))
    uplugin = target / f"{ue_versions.PLUGIN_NAME}.uplugin"
    data = json.loads(uplugin.read_text(encoding="utf-8-sig"))
    data["EngineVersion"] = f"{ue_versions.major_minor(version)}.0"
    data.pop("Installed", None)
    uplugin.write_text(json.dumps(data, indent="\t"), encoding="utf-8")
    return uplugin


def _bundled_dotnet(engine: Path | None) -> Path | None:
    """The engine's own dotnet SDK folder, when it ships one (Engine/Binaries/ThirdParty/DotNet/...).
    UE 5.0-5.3 installed builds run `dotnet AutomationTool.dll` from PATH without adding it themselves."""
    if engine is None:
        return None
    root = Path(engine) / "Engine" / "Binaries" / "ThirdParty" / "DotNet"
    try:
        for candidate in root.rglob("dotnet.exe"):
            return candidate.parent
    except OSError:
        return None
    return None


def _child_env(engine: Path | None = None) -> dict:
    env = {k: v for k, v in os.environ.items() if k.upper() not in _SECRET_ENV}
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    dotnet = _bundled_dotnet(engine)
    if dotnet is not None:
        env["DOTNET_ROOT"] = str(dotnet)
        env["PATH"] = str(dotnet) + os.pathsep + env.get("PATH", "")
    return env


_ERROR_LINE = re.compile(r"(error\s*[A-Z]*\d*\s*:|: error|ERROR:|fatal error|Unable to find|not installed|"
                         r"must be installed|No .*compiler|BUILD FAILED|AutomationException)", re.IGNORECASE)
_BANNED_MSVC = re.compile(r"banned the MSVC\s+([0-9.]+(?:\s*-\s*[0-9.]+)?)\s+toolchains?", re.IGNORECASE)
_PREFERRED_TOOLCHAIN = re.compile(r"\bpreferred\s+([0-9.]+(?:\.[0-9]+)*)", re.IGNORECASE)


def toolchain_problem(text: str) -> str:
    """A plain-language reason when UnrealBuildTool refuses the installed C++ compiler, '' when the log shows none.
    UE 5.9 bans MSVC 14.51 (VS 2026) with 'Optimizer miscompile causes memory corruption'; the old summarize_log
    missed those lines and the user only saw 'BUILD FAILED' (F7)."""
    banned = _BANNED_MSVC.search(text or "")
    if banned:
        preferred = _PREFERRED_TOOLCHAIN.search(text or "")
        want = f" Install the MSVC {preferred.group(1)} build tools (Visual Studio Installer -> Build Tools -> Individual components)." if preferred else ""
        return ("UnrealBuildTool has BANNED the MSVC %s compiler toolchain for this engine: Pixie cannot build "
                "PixieBridge with it (the engine rejects it, not Pixie).%s" % (banned.group(1).strip(), want))
    lowered = (text or "").lower()
    if "is out of date or missing a valid c++ toolchain" in lowered or "missing a valid c++ toolchain" in lowered:
        return ("Visual Studio is installed, but this UE version is out of date with it / the C++ toolchain is "
                "missing: install the 'Desktop development with C++' workload (MSVC + Windows SDK) that matches "
                "this engine.")
    if "unable to find visual studio" in lowered or re.search(r"no .{0,30}compiler", lowered):
        return ("Visual Studio with the C++ game development workload was not found: install Visual Studio 2022 "
                "(or Build Tools) with 'Desktop development with C++'.")
    return ""


def summarize_log(text: str, limit: int = 6) -> str:
    """The lines a human needs from a failed BuildPlugin log (compiler errors, missing toolchain)."""
    picked: list[str] = []
    problem = toolchain_problem(text)
    if problem:
        picked.append(problem)
    for line in text.splitlines():
        line = line.strip()
        if line and _ERROR_LINE.search(line) and line not in picked:
            picked.append(line[:300])
            if len(picked) >= limit:
                break
    return "\n".join(picked) or "\n".join(text.strip().splitlines()[-limit:])


def build(version: str, config: dict | None = None, popen=subprocess.Popen, on_line: Callable[[str], None] | None = None,
          timeout: float = BUILD_TIMEOUT, ready: Readiness | None = None) -> tuple[bool, str, str]:
    """Builds PixieBridge for `version` synchronously. Returns (ok, code, detail).
    Codes: built | building (another build is running) | no_source | no_engine | no_compiler | build_failed | error."""
    mm = ue_versions.major_minor(version)
    check = ready or readiness(mm, config)
    if not check.ready:
        _write_status(mm, state="failed", code=check.code, detail=check.note, finished=time.time())
        return False, check.code, check.note
    if not _acquire_lock(mm):
        return False, "building", ""
    work = _work_root(mm)
    out = work / "package"
    log = log_path(mm)
    started = time.time()
    _write_status(mm, state="building", pid=os.getpid(), started=started, engine=str(check.engine), log=str(log))
    try:
        uplugin = _prepare_source(ue_versions.plugin_source(), work / "source" / ue_versions.PLUGIN_NAME, mm)
        uat = Path(check.engine) / "Engine" / "Build" / "BatchFiles" / "RunUAT.bat"
        cmd = [str(uat), "BuildPlugin", f"-Plugin={uplugin}", f"-Package={out}", "-TargetPlatforms=Win64"]
        lines: list[str] = []
        with open(log, "w", encoding="utf-8", errors="replace", buffering=1) as log_file:
            log_file.write(f"Pixie: building PixieBridge for UE {mm} with {check.engine}\n{' '.join(cmd)}\n\n")
            try:
                proc = popen(cmd, cwd=str(work), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             env=_child_env(check.engine), creationflags=CREATE_NO_WINDOW)
            except OSError as exc:
                _write_status(mm, state="failed", code="error", detail=str(exc), finished=time.time(), log=str(log))
                return False, "error", str(exc)
            timer = threading.Timer(timeout, lambda: _kill(proc))
            timer.daemon = True
            timer.start()
            try:
                for raw in proc.stdout:
                    line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
                    log_file.write(line)
                    lines.append(line.rstrip())
                    if len(lines) > 4000:
                        del lines[:1000]
                    if on_line:
                        on_line(line.rstrip())
                rc = proc.wait()
            finally:
                timer.cancel()
                stream = getattr(proc, "stdout", None)
                if hasattr(stream, "close"):
                    stream.close()
        if time.time() - started >= timeout:
            detail = f"the build took longer than {int(timeout // 60)} minutes and was stopped"
            _write_status(mm, state="failed", code="build_failed", detail=detail, finished=time.time(), log=str(log))
            return False, "build_failed", detail
        package = out
        if rc != 0 or not (package / "Binaries").is_dir():
            detail = summarize_log("\n".join(lines))
            if check.note:
                detail = (detail + "\n" + check.note).strip()
            _write_status(mm, state="failed", code="build_failed", detail=detail, finished=time.time(), log=str(log))
            return False, "build_failed", detail
        shutil.rmtree(package / "Intermediate", ignore_errors=True)
        for pdb in package.rglob("*.pdb"):
            try:
                pdb.unlink()
            except OSError:
                pass
        final = build_dir(mm) / ue_versions.PLUGIN_NAME
        staging = build_dir(mm) / (ue_versions.PLUGIN_NAME + ".new")
        shutil.rmtree(staging, ignore_errors=True)
        shutil.copytree(package, staging)
        shutil.rmtree(final, ignore_errors=True)
        staging.rename(final)
        _write_status(mm, state="done", code="built", finished=time.time(), seconds=round(time.time() - started),
                      engine=str(check.engine), log=str(log),
                      source_fingerprint=ue_versions.source_fingerprint(ue_versions.plugin_source()))
        return True, "built", str(final)
    except Exception as exc:  # a full disk, a locked folder...
        _write_status(mm, state="failed", code="error", detail=str(exc), finished=time.time(), log=str(log))
        return False, "error", str(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        _release_lock(mm)


def _kill(proc) -> None:
    try:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=30,
                       creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        try:
            proc.kill()
        except OSError:
            pass


_threads: dict[str, threading.Thread] = {}


def start(version: str, config: dict | None = None, on_done: Callable[[bool, str, str], None] | None = None,
          **kwargs) -> str:
    """Starts a background build unless one is running. Returns started | building | <readiness code>."""
    mm = ue_versions.major_minor(version)
    thread = _threads.get(mm)
    if (thread is not None and thread.is_alive()) or is_building(mm):
        return "building"
    check = readiness(mm, config)
    if not check.ready:
        _write_status(mm, state="failed", code=check.code, detail=check.note, finished=time.time())
        return check.code

    def run():
        result = build(mm, config, ready=check, **kwargs)
        if on_done:
            try:
                on_done(*result)
            except Exception:
                pass

    thread = threading.Thread(target=run, name=f"pixie-plugin-build-{mm}", daemon=True)
    _threads[mm] = thread
    thread.start()
    return "started"
