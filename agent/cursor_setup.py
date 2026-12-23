"""Background installation of the cursor control: one button, no questions, the rest of the app keeps working.

Two files are fetched into <Pixie>/cursor: the icon detector (Microsoft OmniParser v3, MIT, converted to ONNX by
.github/workflows/cursor-model.yml) from our GitHub release, and ONNX Runtime + DirectML from PyPI's own wheel. Both are
pinned by size and SHA-256. An interrupted download goes on from where it stopped, also after a restart of the app.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

import config_loader

logger = logging.getLogger("pixie.cursor")

VERSION = 1                 # raise it when the files change: an older set is then replaced
MODEL = {
    "file": "pixie-icon-detector.onnx",
    "url": "https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/download/cursor-model-1/"
           "pixie-icon-detector.onnx",
    "size": 116397591,
    "sha256": "aa26938d7e81975b662a48d27693ab5ad7e34b6029e8c4882c705e2d01078e65",
}
RUNTIME = {
    "file": "runtime.zip",
    "url": "https://files.pythonhosted.org/packages/be/90/99566dc6398028e7691a5b12720fd85f757a0901818b84599d28abb3f085/"
           "onnxruntime_directml-1.24.4-cp311-cp311-win_amd64.whl",
    "size": 25106000,
    "sha256": "96642a787e5a6f33bf043521c0f06eb1eb663f6b830e5862a2026d03f9c90543",
}
_FROM_WHEEL = {"onnxruntime/capi/onnxruntime.dll": "onnxruntime.dll", "onnxruntime/capi/DirectML.dll": "DirectML.dll",
               "onnxruntime/LICENSE": "ONNXRUNTIME-LICENSE.txt",
               "onnxruntime/ThirdPartyNotices.txt": "ONNXRUNTIME-THIRD-PARTY-NOTICES.txt"}
NOTICE = """Icon detector: icon_detect_v3 from Microsoft OmniParser v2.0
https://huggingface.co/microsoft/OmniParser-v2.0
Converted to ONNX for Pixie; the weights are unchanged except for being stored in 16 bits.

MIT License. Copyright (c) Microsoft Corporation.
Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation
files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy,
modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the
Software is furnished to do so, subject to the following conditions: The above copyright notice and this permission notice
shall be included in all copies or substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY
OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR
PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR
THE USE OR OTHER DEALINGS IN THE SOFTWARE.
"""
_CHUNK = 256 * 1024
_RETRY_WAITS = (1, 3, 8, 15, 30, 60)


def folder() -> Path:
    return config_loader.CONFIG_PATH.parent / "cursor"


def is_installed(base: Path | None = None) -> bool:
    base = base or folder()
    try:
        done = json.loads((base / "installed.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return done.get("version") == VERSION and all(
        (base / name).is_file() for name in (MODEL["file"], "onnxruntime.dll", "DirectML.dll"))


class _Cancelled(Exception):
    pass


class Eta:
    """Seconds left from the speed of the last few seconds (the average of the whole download lies after a pause)."""

    def __init__(self, clock=time.monotonic, window: float = 8.0) -> None:
        self._clock, self._window, self._points = clock, window, []

    def left(self, done: int, total: int) -> float | None:
        now = self._clock()
        self._points = [p for p in self._points if now - p[0] <= self._window and p[1] <= done] + [(now, done)]
        spent, got = now - self._points[0][0], done - self._points[0][1]
        return None if spent < 1.0 or got <= 0 else max(0.0, (total - done) * spent / got)


class Installer:
    """idle → downloading → preparing → ready | error. `snapshot()` is polled by the windows."""

    def __init__(self, base: Path | None = None, opener=None, sleep=None, check=None) -> None:
        self._base, self._opener, self._check = base, opener, check
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._sleep = sleep or (lambda s: self._cancel.wait(s))
        self._thread: threading.Thread | None = None
        self._state, self._error = "idle", ""
        self._done, self._eta = 0, None

    @property
    def base(self) -> Path:
        return self._base or folder()

    def snapshot(self) -> dict:
        with self._lock:
            state = self._state
            if state in ("idle", "ready"):
                state = "ready" if is_installed(self.base) else "idle"
            total = MODEL["size"] + RUNTIME["size"]
            return {"state": state, "progress": min(1.0, self._done / total) if total else 0.0, "eta": self._eta,
                    "error": self._error}

    def busy(self) -> bool:
        return self.snapshot()["state"] in ("downloading", "preparing")

    def start(self) -> None:
        with self._lock:
            if (self._thread and self._thread.is_alive() and not self._cancel.is_set()) or is_installed(self.base):
                return
            previous = self._thread
            self._cancel = threading.Event()
            self._state, self._error, self._eta = "downloading", "", None
            self._thread = threading.Thread(target=self._run, args=(self._cancel, previous), name="pixie-cursor-setup",
                                            daemon=True)
            self._thread.start()

    def cancel(self) -> None:
        """The user switched it off: what is already here stays for the next time."""
        with self._lock:
            self._cancel.set()
            if self._state in ("downloading", "preparing", "error"):
                self._state, self._eta = "idle", None

    def _set(self, cancel: threading.Event, **values) -> None:
        with self._lock:
            if cancel is self._cancel and not cancel.is_set():
                for key, value in values.items():
                    setattr(self, "_" + key, value)

    def _run(self, cancel: threading.Event, previous: threading.Thread | None) -> None:
        if previous:
            previous.join(DOWNLOAD_TIMEOUT + 5)       # two threads must not write one file
        try:
            self.base.mkdir(parents=True, exist_ok=True)
            need = MODEL["size"] + RUNTIME["size"] * 3
            if shutil.disk_usage(self.base).free < need + 200_000_000:
                raise OSError("disk")
            eta = Eta()
            before = 0
            for part in (RUNTIME, MODEL):
                def progress(done: int, before=before) -> None:
                    self._set(cancel, done=before + done, eta=eta.left(before + done, MODEL["size"] + RUNTIME["size"]))
                self._fetch(part, cancel, progress)
                before += part["size"]
            self._set(cancel, state="preparing", eta=2.0)
            self._unpack()
            (self.base / "NOTICE.txt").write_text(NOTICE, encoding="utf-8")
            if self._check:
                self._check(self.base)
            (self.base / "installed.json").write_text(json.dumps({"version": VERSION}), encoding="utf-8")
            (self.base / RUNTIME["file"]).unlink(missing_ok=True)
            self._set(cancel, state="ready", eta=None)
            logger.info("Cursor control is installed")
        except _Cancelled:
            pass
        except Exception as exc:
            logger.warning("Cursor control was not installed: %s", exc)
            kind = "disk" if str(exc) == "disk" or getattr(exc, "winerror", 0) == 112 else (
                "write" if isinstance(exc, PermissionError) else "network")
            self._set(cancel, state="error", error=kind, eta=None)

    def _fetch(self, item: dict, cancel: threading.Event, progress: Callable[[int], None]) -> None:
        target, part = self.base / item["file"], self.base / (item["file"] + ".part")
        if target.is_file() and _sha256(target) == item["sha256"]:
            progress(item["size"])
            return
        if part.is_file() and part.stat().st_size > item["size"]:
            part.unlink()
        last: Exception | None = None
        for wait in (0, *_RETRY_WAITS):
            if wait:
                self._sleep(wait)
            if cancel.is_set():
                raise _Cancelled()
            try:
                have = part.stat().st_size if part.is_file() else 0
                if have < item["size"]:
                    self._download(item, part, have, cancel, progress)
                if _sha256(part) != item["sha256"]:
                    part.unlink()
                    raise OSError("the file is damaged")
                os.replace(part, target)
                return
            except (_Cancelled, PermissionError):
                raise
            except (OSError, urllib.error.URLError, ValueError) as exc:       # HTTPException is caught below
                last = exc
            except Exception as exc:
                last = exc
            if getattr(last, "winerror", 0) == 112 or getattr(last, "errno", 0) == 28:
                raise OSError("disk")
            logger.info("Download of %s: %s", item["file"], last)
        raise OSError(str(last))

    def _download(self, item: dict, part: Path, have: int, cancel: threading.Event, progress) -> None:
        headers = {"User-Agent": "Pixie-Updater"}
        if have:
            headers["Range"] = f"bytes={have}-"
        request = urllib.request.Request(item["url"], headers=headers)
        with (self._opener or urllib.request.urlopen)(request, timeout=DOWNLOAD_TIMEOUT) as reply:
            if have and getattr(reply, "status", 200) != 206:
                have = 0                               # the server ignored the range: from the beginning
            with open(part, "ab" if have else "wb") as out:
                while True:
                    if cancel.is_set():
                        raise _Cancelled()
                    block = reply.read(_CHUNK)
                    if not block:
                        break
                    out.write(block)
                    have += len(block)
                    if have > item["size"]:
                        out.close()
                        part.unlink()
                        raise OSError("unexpected size")
                    progress(have)
        if have != item["size"]:
            raise OSError(f"incomplete: {have} of {item['size']}")

    def _unpack(self) -> None:
        with zipfile.ZipFile(self.base / RUNTIME["file"]) as archive:
            for inside, name in _FROM_WHEEL.items():
                temporary = self.base / (name + ".new")
                with archive.open(inside) as source, open(temporary, "wb") as out:
                    shutil.copyfileobj(source, out)
                os.replace(temporary, self.base / name)


DOWNLOAD_TIMEOUT = 20


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


INSTALLER = Installer()


def enabled(config: dict | None = None) -> bool:
    """Switched on and ready to use."""
    config = config if config is not None else config_loader.load_config()
    return bool(config.get("cursor_control")) and is_installed()


def resume(config: dict) -> None:
    """Switched on, but the files are not all here (the app was closed during the download, or a new version needs others)."""
    if config.get("cursor_control") and not is_installed():
        INSTALLER.start()


def minutes_left(eta: float | None) -> int:
    """Whole minutes for the label; 0 = less than one, -1 = not known yet."""
    if eta is None:
        return -1
    return 0 if eta < 55 else max(1, round(eta / 60))
