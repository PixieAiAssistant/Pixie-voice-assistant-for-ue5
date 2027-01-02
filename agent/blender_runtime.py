"""Discover existing Blender or install a private, checksum-pinned portable copy.

Official Windows x64 ZIP and SHA-256 from:
https://download.blender.org/release/Blender4.5/blender-4.5.9.sha256
This is Blender GPL software run as a separate executable; its archive includes licenses.
"""
from functools import lru_cache
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import zipfile
import uuid

PACKAGE = "Blender-portable"
VERSION = (4, 5, 9)
MIN_VERSION = (4, 5, 0)
STEM = "blender-4.5.9-windows-x64"
ARCHIVE = f"packages/{STEM}.zip"
SIZE = 399051129
SHA256 = "41da973b9bf95bb312cbeff4d1982feb13259b43c821686b9bafea4dfe5477cf"
EXPANSION = 2 * 1024**3
SPEC = dict(url=f"https://download.blender.org/release/Blender4.5/{STEM}.zip",
            license="GPL-3.0-or-later", files={ARCHIVE: [SIZE, SHA256]})
MARKER = ".pixie-blender.json"


@lru_cache(maxsize=32)
def _version(path: str, mtime_ns: int, size: int):
    """Version is probed, not inferred from a folder name. Cache only the file identity."""
    try:
        result = subprocess.run([path, "--version"], stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
            timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        match = re.search(r"(?m)^Blender (\d+)\.(\d+)\.(\d+)\b", result.stdout)
        if result.returncode == 0 and match:
            return tuple(map(int, match.groups()))
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _validated(path):
    try:
        if not path:
            return None
        exe = Path(path).resolve(strict=True)
        if not exe.is_file() or exe.name.lower() != "blender.exe":
            return None
        s = exe.stat()
        version = _version(str(exe), s.st_mtime_ns, s.st_size)
        return exe if version and version >= MIN_VERSION else None
    except (OSError, RuntimeError, TypeError):
        return None


def _managed(root):
    """Only a completed managed installation is reused; no global installation happens."""
    if root is None:
        return None
    try:
        root = Path(root).resolve()
        folder = root / "blender" / STEM
        if folder.is_symlink() or not folder.resolve().is_relative_to(root):
            return None
        marker = folder / MARKER
        if marker.is_symlink() or json.loads(marker.read_text("utf-8")) != {"sha256": SHA256}:
            return None
        return _validated(folder / "blender.exe")
    except (OSError, ValueError, RuntimeError):
        return None


def resolve_blender(root=None):
    """Return a compatible Blender executable, preferring the user's existing one."""
    # Use the same non-recursive discovery as the second brain. If its first
    # candidate is too old, check the other bounded locations before downloading.
    candidates = []
    try:
        from content_tools import find_blender, _blender_from_registry, _blender_from_folders
        first = _validated(find_blender())
        if first:
            return first
        for source in (_blender_from_registry, _blender_from_folders):
            try:
                candidates.extend(source())
            except OSError:
                pass
        for path in dict.fromkeys(candidates):
            valid = _validated(path)
            if valid:
                return valid
    except (ImportError, OSError):
        pass
    found = _managed(root)
    if found:
        return found
    # A portable Blender previously provisioned in the other Pixie profile is
    # reusable as well. Limit search to the two known profiles and fixed disks.
    roots = []
    if root is not None:
        roots.append(Path(root).parent)
    if os.environ.get("LOCALAPPDATA"):
        roots.append(Path(os.environ["LOCALAPPDATA"]) / "PixieLocal")
    try:
        from content_tools import _local_drives
        roots.extend(drive / "PixieLocal" for drive in _local_drives())
    except (ImportError, OSError):
        pass
    for folder in dict.fromkeys(roots):
        for profile in ("sg", "eco"):
            found = _managed(folder / profile)
            if found:
                return found
    return None


def required_space(root, partial):
    """Additional conservative download/expansion requirement if Blender is missing."""
    if resolve_blender(root):
        return 0
    target = Path(root) / ARCHIVE
    try:
        if target.is_file() and target.stat().st_size == SIZE:
            return EXPANSION
    except OSError:
        pass
    cached, scratch = partial(target, SIZE)
    return max(0, 2 * SIZE - cached - scratch) + EXPANSION


def _safe_under(path, root):
    """Allow only normal paths under the chosen root; refuse Windows junctions."""
    path, root = Path(path), Path(root).resolve()
    if not path.resolve().is_relative_to(root):
        raise ValueError("Unsafe Blender destination")
    for child in (path, *path.parents):
        if child == root:
            break
        if child.is_symlink() or bool(getattr(child, "is_junction", lambda: False)()):
            raise ValueError("Unsafe Blender destination")
    return path


def _extract(root, archive, stop, progress):
    """Extract a verified ZIP in a private staging folder with cancellable chunks."""
    root = Path(root).resolve()
    base = _safe_under(root / "blender", root)
    final = _safe_under(base / STEM, root)
    repair = final.exists()
    if repair:
        # Only a positively identified Pixie-owned folder may be replaced.
        # Unknown or unmarked user folders are never moved or overwritten.
        marker=_safe_under(final/MARKER,root)
        try:
            owned=(not marker.is_symlink() and json.loads(marker.read_text("utf8"))=={"sha256":SHA256})
        except (OSError,ValueError,TypeError):
            owned=False
        if not owned:
            raise ValueError("Existing portable Blender folder is incomplete or unmanaged; choose another model location")
    stage = _safe_under(base / (".staging-" + STEM), root)
    stage.mkdir(exist_ok=True, parents=True)
    with zipfile.ZipFile(archive) as z:
        files = [entry for entry in z.infolist() if not entry.is_dir()]
        total = sum(entry.file_size for entry in files)
        if not files or total > EXPANSION or len(files) > 40000:
            raise ValueError("Unexpected Blender archive contents")
        checked = []
        seen = set()
        for entry in files:
            source = PurePosixPath(entry.filename)
            if (source.is_absolute() or not source.parts or source.parts[0] != STEM or
                ".." in source.parts or "\\" in entry.filename or
                any(":" in part for part in source.parts) or
                stat.S_ISLNK(entry.external_attr >> 16)):
                raise ValueError("Unsafe Blender archive entry")
            dest = _safe_under(stage.joinpath(*source.parts), root)
            # ZIP entry names can collide on case-insensitive Windows volumes.
            key = str(dest).casefold()
            if key in seen:
                raise ValueError("Duplicate Blender archive entry")
            seen.add(key)
            checked.append((entry, dest))
        completed, last = 0, -1
        for entry, dest in checked:
            if stop.is_set():
                raise InterruptedError("Paused")
            dest.parent.mkdir(parents=True, exist_ok=True)
            temp = _safe_under(dest.with_name(dest.name + ".pixie-extracting"), root)
            # A paused extraction can overwrite its own partial file safely;
            # nothing outside the staging folder is touched.
            with z.open(entry) as src, temp.open("wb") as out:
                while True:
                    if stop.is_set():
                        raise InterruptedError("Paused")
                    block = src.read(1024**2)
                    if not block:
                        break
                    out.write(block)
                    completed += len(block)
                    pct = int(100 * completed / max(total, 1))
                    if pct != last:
                        progress(f"Blender extraction {pct}%")
                        last = pct
            # zipfile raises on invalid CRC before this atomic replacement.
            temp.replace(dest)
    if stop.is_set():
        raise InterruptedError("Paused")
    extracted = stage / STEM
    exe = _validated(extracted / "blender.exe")
    if not exe:
        raise ValueError("Portable Blender failed its CLI version check")
    (extracted / MARKER).write_text(json.dumps({"sha256": SHA256}), encoding="utf-8")
    if stop.is_set():
        raise InterruptedError("Paused")
    backup=None
    if repair:
        # Validate a complete replacement before moving the old copy.
        backup=_safe_under(base/(STEM+".pixie-corrupt-"+uuid.uuid4().hex),root)
        final.rename(backup)
    try:
        extracted.rename(final)
        installed=_validated(final/"blender.exe")
        if not installed:
            raise ValueError("Portable Blender failed post-replacement version check")
    except (OSError,ValueError):
        if backup is not None:
            if final.exists():
                final.rename(_safe_under(base/(STEM+".pixie-failed-"+uuid.uuid4().hex),root))
            backup.rename(final)
        raise
    try:
        stage.rmdir()
    except OSError:
        pass
    return installed


def ensure_blender(root, stop, progress, install):
    """Reuse a compatible Blender; otherwise download and provision locally."""
    if stop.is_set():
        raise InterruptedError("Paused")
    existing = resolve_blender(root)
    if existing:
        progress("Blender: existing installation")
        return existing
    root = Path(root).resolve()
    # The common resumable downloader checks the pinned SHA-256 before returning.
    install(root, PACKAGE, stop, progress)
    if stop.is_set():
        raise InterruptedError("Paused")
    result = _extract(root, root / ARCHIVE, stop, progress)
    if not result:
        raise ValueError("Blender is unavailable after installation")
    progress("Blender: ready")
    return result