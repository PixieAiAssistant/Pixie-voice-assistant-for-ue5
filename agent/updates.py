"""Update checks for the home screen banner: a newer Pixie release and a newer PixieBridge plugin.

No UI and no third-party libraries: the dashboard runs `collect_update_info` in a background thread
(so a slow or missing network never blocks the window) and tests pass a fake `fetch` (no network).

Two independent signals:
* the app: the newest published GitHub release is newer than the running APP_VERSION;
* the plugin: the packaged PixieBridge for the selected UE version differs from the installed one
  (a newer VersionName or a rebuilt DLL, see ue_versions.plugin_state).
"""

from __future__ import annotations

import json
import re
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


def fetch_latest_release(fetch: Callable[[str, float], dict] | None = None) -> tuple[str, str]:
    """(version, release page url) of the newest published release; ('', '') when offline or unknown."""
    getter = fetch or _http_json
    try:
        data = getter(LATEST_RELEASE_API, CHECK_TIMEOUT)
    except Exception:
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    raw = str(data.get("tag_name") or data.get("name") or "")
    match = _VERSION_RE.search(raw)
    if not match:
        return "", ""
    url = str(data.get("html_url") or "").strip() or RELEASES_PAGE
    return match.group(0), url


def check_app_update(current_version: str, fetch=None) -> tuple[str, str]:
    """(new version, page url) when GitHub has a newer Pixie than `current_version`; ('', '') otherwise."""
    if not current_version:
        return "", ""
    latest, url = fetch_latest_release(fetch)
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
                        fetch=None, app: tuple[str, str] | None = None) -> UpdateInfo:
    """What updates the home screen should offer.

    `app=(version, url)` reuses an already checked result instead of asking GitHub again.
    Network errors are silent: no update is reported, the banner simply stays hidden.
    """
    cfg = config if config is not None else load_config()
    if app is None:
        app_latest, app_url = check_app_update(current_version, fetch)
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
