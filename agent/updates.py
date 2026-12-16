"""Update checks for the home screen banner: a newer Pixie release and a newer PixieBridge plugin.

No UI and no third-party libraries: the dashboard runs `collect_update_info` in a background thread
(so a slow or missing network never blocks the window) and tests pass a fake `fetch` (no network).

Two independent signals:
* the app: the newest published GitHub release is newer than the running APP_VERSION
  (the JSON API first, then the github.com/releases/latest redirect when the API is rate-limited);
* the plugin: the packaged PixieBridge for the selected UE version differs from the installed one
  (a newer VersionName or a rebuilt DLL, see ue_versions.plugin_state).
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable

import ue_versions
from localization import _ as _loc
from config_loader import load_config

GITHUB_REPO = "PixieAiAssistant/Pixie-voice-assistant-for-ue5"
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases/latest"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
CHECK_TIMEOUT = 5.0

_VERSION_RE = re.compile(r"\d+(?:\.\d+)+")


def parse_version(text: str) -> tuple[int, ...]:
    """'v1.3.6' / 'Release 1.3.6' -> (1, 3, 6); anything without dotted digits -> (0,)."""
    match = _VERSION_RE.search(str(text or ""))
    if not match:
        return (0,)
    return tuple(int(part) for part in match.group(0).split("."))


def is_newer(candidate: str, current: str) -> bool:
    """True when `candidate` is a later version than `current` (1.3.10 > 1.3.9)."""
    return parse_version(candidate) > parse_version(current)


def _http_json(url: str, timeout: float = CHECK_TIMEOUT) -> dict:
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "Pixie-Update-Check",
    })
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", errors="replace"))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Stops at the 3xx answer: the tag is read from Location, no release page is downloaded."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _http_redirect_target(url: str, timeout: float = CHECK_TIMEOUT) -> str:
    """The URL github.com/<repo>/releases/latest redirects to (…/releases/tag/vX.Y.Z).

    A 200 answer (a proxy that followed the redirect itself) also ends up as the final url.
    """
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, headers={"User-Agent": "Pixie-Update-Check"})
    try:
        with opener.open(request, timeout=timeout) as response:
            return str(response.geturl() or "")
    except urllib.error.HTTPError as exc:
        location = (exc.headers.get("Location") or "") if exc.headers else ""
        if 300 <= exc.code < 400 and location:
            return urllib.parse.urljoin(url, location)
        raise


def _web_latest_release(get_url: Callable[[str, float], str] | None = None) -> tuple[str, str]:
    """(version, release page) from the github.com/releases/latest redirect — the no-API path.

    The JSON API gives anonymous callers only 60 requests per hour per IP: behind a shared or
    VPN address it answers 403 "rate limit exceeded" and the banner would never show. The plain
    web redirect has no such quota, so the check falls back to it when the API says nothing.
    """
    getter = get_url or _http_redirect_target
    try:
        final = str(getter(RELEASES_PAGE, CHECK_TIMEOUT) or "")
    except Exception:
        return "", ""
    match = re.search(r"/releases/tag/([^/?#]+)", final)
    if not match:
        return "", ""
    version = _VERSION_RE.search(match.group(1))
    if not version:
        return "", ""
    return version.group(0), final


def fetch_latest_release(fetch: Callable[[str, float], dict] | None = None,
                         web_fetch: Callable[[str, float], str] | None = None) -> tuple[str, str]:
    """(version, release page url) of the newest published release; ('', '') when offline or unknown.

    The GitHub API is asked first; when it yields no version (offline, 403 rate limit, a repo
    without a published "latest" release) the releases/latest redirect on github.com is used.
    """
    getter = fetch or _http_json
    try:
        data = getter(LATEST_RELEASE_API, CHECK_TIMEOUT)
    except Exception:
        data = None
    if isinstance(data, dict):
        raw = str(data.get("tag_name") or data.get("name") or "")
        match = _VERSION_RE.search(raw)
        if match:
            url = str(data.get("html_url") or "").strip() or RELEASES_PAGE
            return match.group(0), url
    if fetch is not None and web_fetch is None:
        return "", ""      # an injected API stub (tests): never touch the network
    return _web_latest_release(web_fetch)


def check_app_update(current_version: str, fetch=None, web_fetch=None) -> tuple[str, str]:
    """(new version, page url) when GitHub has a newer Pixie than `current_version`; ('', '') otherwise."""
    if not current_version:
        return "", ""
    latest, url = fetch_latest_release(fetch, web_fetch)
    if not latest or not is_newer(latest, current_version):
        return "", ""
    return latest, url


@dataclass(frozen=True)
class UpdateInfo:
    app_latest: str = ""
    app_url: str = ""
    plugin_latest: str = ""
    plugin_installed: str = ""
    plugin_project: str = ""

    @property
    def plugin_outdated(self) -> bool:
        return bool(self.plugin_latest)

    @property
    def has_update(self) -> bool:
        return bool(self.app_latest or self.plugin_latest)

    @property
    def kind(self) -> str:
        """'both' | 'app' | 'plugin' | 'none' — which banner to show."""
        if self.app_latest and self.plugin_latest:
            return "both"
        if self.app_latest:
            return "app"
        if self.plugin_latest:
            return "plugin"
        return "none"


def plugin_update_info(config: dict) -> tuple[bool, str, str, str]:
    """(outdated, package_version, installed_version, project_name) for the project's PixieBridge.

    A plugin built for another engine version or a project whose engine differs from the selected one
    is the Unreal Engine card's business, not an update: those return outdated=False.
    """
    if config.get("project_type") == "no_ue":
        return False, "", "", ""
    path = config.get("ue_project_path")
    version = ue_versions.selected_version(config)
    try:
        state = ue_versions.plugin_state(path, version)
    except Exception:
        return False, "", "", ""
    project = state.project.stem if state.project else ""
    if state.code != "outdated":
        return False, "", state.installed_version, ""
    if state.project_version and state.project_version != ue_versions.major_minor(version):
        return False, "", state.installed_version, ""
    return True, state.package_version, state.installed_version, project


def collect_update_info(config: dict | None = None, current_version: str = "",
                        fetch=None, app: tuple[str, str] | None = None, web_fetch=None) -> UpdateInfo:
    """What updates the home screen should offer.

    `app=(version, url)` reuses an already checked result instead of asking GitHub again.
    Network errors are silent: no update is reported, the banner simply stays hidden.
    """
    cfg = config if config is not None else load_config()
    if app is None:
        app_latest, app_url = check_app_update(current_version, fetch, web_fetch)
    else:
        app_latest, app_url = app
    outdated, plugin_latest, plugin_installed, project = plugin_update_info(cfg)
    return UpdateInfo(
        app_latest=app_latest,
        app_url=app_url,
        plugin_latest=plugin_latest if outdated else "",
        plugin_installed=plugin_installed,
        plugin_project=project if outdated else "",
    )


def banner_view(info: UpdateInfo, lang: str = "en", current_version: str = "") -> dict | None:
    """Localised banner contents for `info` (None = nothing to show). UI-free, so it is unit-testable."""
    if not info.has_update:
        return None
    kind = info.kind
    if kind == "both":
        desc = _loc("update_desc_both", lang, version=info.app_latest, plugin=info.plugin_latest)
    elif kind == "app":
        desc = _loc("update_desc_app", lang, version=info.app_latest, current=current_version or "—")
    else:
        desc = _loc("update_desc_plugin", lang, version=info.plugin_latest,
                    project=info.plugin_project or "Unreal")
    buttons = [name for name, present in (("app", kind in ("app", "both")),
                                          ("plugin", kind in ("plugin", "both"))) if present]
    return {
        "kind": kind,
        "title": _loc(f"update_title_{kind}", lang),
        "desc": desc,
        "buttons": buttons,
        "app_url": info.app_url or RELEASES_PAGE,
    }


# ---------------------------------------------------------------------------
# One-click app update: download PixieSetup.exe, keep the user's data, install over the same folder
# ---------------------------------------------------------------------------
# The installer never touches config.json / the licence state (they are not in [Files] and
# [UninstallDelete] only runs on a real uninstall), so an update keeps the API key, the licence and
# every setting. The Claude sign-in lives in %USERPROFILE%\.claude and the machine id in HKCU: an
# update does not touch them either. As an extra guard the files are copied to %LOCALAPPDATA% first
# and put back on the next start if anything went missing (for example a portable copy moved by hand).

INSTALLER_NAME = "PixieSetup.exe"
LATEST_INSTALLER_URL = f"https://github.com/{GITHUB_REPO}/releases/latest/download/{INSTALLER_NAME}"
DOWNLOAD_TIMEOUT = 30.0
MIN_INSTALLER_BYTES = 1_000_000
USER_DATA_FILES = ("config.json", "pixie_license_state.json", "pixie_config.json", ".env")
BACKUP_MAX_AGE_SEC = 3 * 24 * 3600


class DownloadCancelled(Exception):
    pass


def installer_urls(version: str) -> list[str]:
    """The installer of exactly `version` first, the latest release's installer as the fallback."""
    urls = []
    if version:
        urls.append(f"https://github.com/{GITHUB_REPO}/releases/download/v{version}/{INSTALLER_NAME}")
    urls.append(LATEST_INSTALLER_URL)
    return urls


def format_mb(num_bytes: int) -> str:
    """12_345_678 -> '11.8' (MB with one decimal)."""
    return f"{max(0, int(num_bytes)) / (1024 * 1024):.1f}"


def download_file(urls: list[str], dest, on_progress: Callable[[int, int], None] | None = None,
                  cancel=None, opener=None, chunk: int = 256 * 1024):
    """Downloads the first URL that answers into `dest` (through a .part file); returns dest as a Path.

    on_progress(done_bytes, total_bytes) — total is 0 when the server does not say. cancel: a
    threading.Event that stops the download (DownloadCancelled). Raises OSError when nothing worked.
    """
    from pathlib import Path
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    open_url = opener or (lambda url: urllib.request.urlopen(
        urllib.request.Request(url, headers={"User-Agent": "Pixie-Updater"}), timeout=DOWNLOAD_TIMEOUT))
    last_error: Exception | None = None
    for url in urls:
        try:
            with open_url(url) as response, open(part, "wb") as out:
                try:
                    total = int(response.headers.get("Content-Length") or 0)
                except (AttributeError, TypeError, ValueError):
                    total = 0
                done = 0
                if on_progress:
                    on_progress(0, total)
                while True:
                    if cancel is not None and cancel.is_set():
                        raise DownloadCancelled()
                    block = response.read(chunk)
                    if not block:
                        break
                    out.write(block)
                    done += len(block)
                    if on_progress:
                        on_progress(done, total)
            if total and done != total:
                raise OSError(f"incomplete download: {done} of {total} bytes")
            if done < MIN_INSTALLER_BYTES:
                raise OSError(f"the file is too small ({done} bytes)")
            with open(part, "rb") as check:
                if check.read(2) != b"MZ":
                    raise OSError("the file is not a Windows program")
            if dest.exists():
                dest.unlink()
            part.rename(dest)
            return dest
        except DownloadCancelled:
            _remove_quietly(part)
            raise
        except Exception as exc:
            last_error = exc
            _remove_quietly(part)
    raise OSError(str(last_error or "download failed"))


def _remove_quietly(path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def user_backup_dir():
    import os
    from pathlib import Path
    root = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(root) / "Pixie" / "update_backup"


def backup_user_data(base_dir, backup_dir=None, from_version: str = "", to_version: str = "") -> list[str]:
    """Copies the settings/licence files to the backup folder before an update; returns the names copied."""
    import shutil
    import time
    from pathlib import Path
    base = Path(base_dir)
    target = Path(backup_dir) if backup_dir else user_backup_dir()
    target.mkdir(parents=True, exist_ok=True)
    copied = []
    for name in USER_DATA_FILES:
        src = base / name
        if src.is_file():
            shutil.copy2(src, target / name)
            copied.append(name)
    (target / "backup.json").write_text(json.dumps({
        "created": time.time(), "from": from_version, "to": to_version,
        "app_dir": str(base), "files": copied,
    }), encoding="utf-8")
    return copied


def restore_user_data(base_dir, backup_dir=None, now: float | None = None) -> list[str]:
    """On start after an update: puts back any backed-up file that is missing, then drops the backup.

    Existing files are never overwritten. A backup older than BACKUP_MAX_AGE_SEC is dropped unused
    (an update that never ran; after a deliberate uninstall no stale key comes back). Returns the
    names restored.
    """
    import shutil
    import time
    from pathlib import Path
    source = Path(backup_dir) if backup_dir else user_backup_dir()
    meta_path = source / "backup.json"
    if not meta_path.is_file():
        return []
    restored = []
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        age = (time.time() if now is None else now) - float(meta.get("created") or 0)
        if 0 <= age <= BACKUP_MAX_AGE_SEC:
            base = Path(base_dir)
            for name in meta.get("files") or []:
                if name not in USER_DATA_FILES:
                    continue
                src, dst = source / name, base / name
                if src.is_file() and not dst.exists():
                    shutil.copy2(src, dst)
                    restored.append(name)
    except Exception:
        pass
    shutil.rmtree(source, ignore_errors=True)
    return restored


def installer_command(installer, app_dir) -> list[str]:
    """Silent install over the current folder; /RELAUNCH makes the installer start Pixie again."""
    return [str(installer), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
            "/RELAUNCH", f"/DIR={app_dir}"]
