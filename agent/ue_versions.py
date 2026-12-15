"""Unreal Engine versions: version selection, per-version files, and installing the PixieBridge plugin into a project.

Everything that depends on the engine version (API reference, common errors, recipes, the built plugin)
lives in ue_versions/<version>/, see ue_versions/README.md. The module does not depend on the UI or on
a connection to Unreal: it works with files, so it is used both by the main screen
(the "Install" button) and by the agent (prompt, recipe library, voice install).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from config_loader import BASE_DIR, load_config

VERSIONS_DIR = BASE_DIR / "ue_versions"
DEFAULT_VERSION = "5.8"
PLUGIN_NAME = "PixieBridge"
_LAUNCHER_DAT = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Epic" / "UnrealEngineLauncher" / "LauncherInstalled.dat"


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in re.findall(r"\d+", version)) or (0,)


def major_minor(version: str) -> str:
    """'5.8.1' / 'UE_5.8' / '5.8.0-12345+++UE5' -> '5.8' ('' if the version cannot be recognized)."""
    match = re.search(r"(\d+)\.(\d+)", version or "")
    return f"{match.group(1)}.{match.group(2)}" if match else ""


# ---------------------------------------------------------------------------
# Which versions this Pixie build supports
# ---------------------------------------------------------------------------

def available_versions() -> list[str]:
    """Versions that have files (a folder with cheatsheet.md), newest first."""
    if not VERSIONS_DIR.is_dir():
        return [DEFAULT_VERSION]
    found = [p.name for p in VERSIONS_DIR.iterdir() if p.is_dir() and (p / "cheatsheet.md").exists()]
    return sorted(found, key=_version_key, reverse=True) or [DEFAULT_VERSION]


def selected_version(config: dict | None = None) -> str:
    """The version selected on the main screen (or by default the newest available)."""
    cfg = config if config is not None else load_config()
    versions = available_versions()
    chosen = major_minor(str(cfg.get("ue_version") or ""))
    return chosen if chosen in versions else versions[0]


def version_dir(version: str) -> Path:
    return VERSIONS_DIR / major_minor(version)


def recipes_dir(version: str) -> Path:
    return version_dir(version) / "recipes"


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def cheatsheet(version: str) -> str:
    return _read(version_dir(version) / "cheatsheet.md")


def error_catalog(version: str) -> str:
    return _read(version_dir(version) / "errors.md")


# Python helpers that Pixie prepends to every script in Unreal (finding actors,
# properties, asset paths). This is code, not data, so it lives in the agent module
# (where the exe bundler can see it), and here is only the "version -> module" mapping.
# A new version with a different API: copy ue58_core.py to ue59_core.py, adjust it and register it here.
HELPER_MODULES = {"5.8": "ue58_core"}


def helpers_module(version: str) -> str:
    """Helper module for a version; for a version without its own module, the closest older one."""
    mm = major_minor(version) or DEFAULT_VERSION
    if mm in HELPER_MODULES:
        return HELPER_MODULES[mm]
    older = [v for v in HELPER_MODULES if _version_key(v) <= _version_key(mm)]
    pool = older or list(HELPER_MODULES)
    return HELPER_MODULES[max(pool, key=_version_key)]


def common_helpers(version: str | None = None) -> str:
    import importlib
    module = importlib.import_module(helpers_module(version or selected_version()))
    return module.PIXIE_COMMON_HELPERS


def plugin_package(version: str) -> Path | None:
    """The built PixieBridge for a version (with binaries), or None."""
    path = version_dir(version) / "plugin" / PLUGIN_NAME
    if (path / f"{PLUGIN_NAME}.uplugin").exists() and (path / "Binaries").is_dir():
        return path
    return None


# ---------------------------------------------------------------------------
# What the user has installed
# ---------------------------------------------------------------------------

def installed_engines() -> dict[str, Path]:
    """UE versions installed through the Epic Games Launcher: {'5.8': Path(...)}."""
    result: dict[str, Path] = {}
    try:
        data = json.loads(_LAUNCHER_DAT.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return result
    for item in data.get("InstallationList", []):
        app = str(item.get("AppName", ""))
        location = Path(str(item.get("InstallLocation", "")))
        if app.startswith("UE_") and location.is_dir():
            version = major_minor(app)
            if version:
                result[version] = location
    return result


def find_uproject(project_path: str | os.PathLike | None) -> Path | None:
    """Project folder or the .uproject itself -> path to the .uproject."""
    if not project_path:
        return None
    path = Path(str(project_path).strip().strip('"'))
    if path.suffix.lower() == ".uproject":
        return path if path.is_file() else None
    if path.is_dir():
        projects = sorted(path.glob("*.uproject"))
        return projects[0] if projects else None
    return None


def project_engine_version(uproject: Path | None) -> str:
    """Project engine version from the .uproject (EngineAssociation). '' for source builds."""
    if not uproject:
        return ""
    try:
        data = json.loads(uproject.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return ""
    return major_minor(str(data.get("EngineAssociation", "")))


def _read_uplugin(folder: Path) -> dict:
    try:
        return json.loads((folder / f"{PLUGIN_NAME}.uplugin").read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}


def plugin_fingerprint(folder: Path) -> str:
    """Short hash of the plugin binaries: a rebuilt DLL is a new build even with the same VersionName.

    Only Binaries/ is hashed: Unreal may add Intermediate/ and the installed .uplugin differs from the
    source one (Installed/EngineVersion), which is not a new plugin.
    """
    binaries = folder / "Binaries"
    if not binaries.is_dir():
        return ""
    digest = hashlib.sha256()
    try:
        files = sorted(p for p in binaries.rglob("*") if p.is_file())
    except OSError:
        return ""
    if not files:
        return ""
    for path in files:
        digest.update(path.relative_to(folder).as_posix().lower().encode("utf-8"))
        try:
            digest.update(path.read_bytes())
        except OSError:
            return ""
    return digest.hexdigest()[:16]


# ---------------------------------------------------------------------------
# Plugin status and installation
# ---------------------------------------------------------------------------

@dataclass
class PluginState:
    code: str            # no_project | no_package | not_installed | outdated | wrong_engine | installed
    project: Path | None = None
    project_version: str = ""
    installed_version: str = ""
    package_version: str = ""
    installed_fingerprint: str = ""
    package_fingerprint: str = ""

    @property
    def can_install(self) -> bool:
        return self.code in ("not_installed", "outdated", "wrong_engine")


def _plugin_outdated(installed_version: str, package_version: str,
                     installed_fingerprint: str, package_fingerprint: str) -> bool:
    """Newer VersionName, or the same version with a different build (a rebuilt DLL)."""
    installed_key, package_key = _version_key(installed_version), _version_key(package_version)
    if installed_key != package_key:
        return installed_key < package_key
    return bool(installed_fingerprint and package_fingerprint
                and installed_fingerprint != package_fingerprint)


def plugin_state(project_path: str | os.PathLike | None, version: str) -> PluginState:
    uproject = find_uproject(project_path)
    if uproject is None:
        return PluginState("no_project")
    state = PluginState("not_installed", project=uproject, project_version=project_engine_version(uproject))
    package = plugin_package(version)
    if package is not None:
        state.package_version = str(_read_uplugin(package).get("VersionName", ""))
        state.package_fingerprint = plugin_fingerprint(package)
    installed = uproject.parent / "Plugins" / PLUGIN_NAME
    if (installed / f"{PLUGIN_NAME}.uplugin").exists():
        info = _read_uplugin(installed)
        state.installed_version = str(info.get("VersionName", ""))
        state.installed_fingerprint = plugin_fingerprint(installed)
        installed_engine = major_minor(str(info.get("EngineVersion", "")))
        if installed_engine and installed_engine != major_minor(version):
            state.code = "wrong_engine"
        elif package is not None and _plugin_outdated(
                state.installed_version, state.package_version,
                state.installed_fingerprint, state.package_fingerprint):
            state.code = "outdated"
        else:
            state.code = "installed"
    if package is None and state.code != "installed":
        state.code = "no_package"
    return state


def install_plugin(project_path: str | os.PathLike | None, version: str) -> tuple[bool, str, str]:
    """Copies the built plugin to <Project>/Plugins/PixieBridge.

    Returns (success, code, details). Codes: installed, no_project, no_package, locked, error.
    """
    uproject = find_uproject(project_path)
    if uproject is None:
        return False, "no_project", str(project_path or "")
    package = plugin_package(version)
    if package is None:
        return False, "no_package", major_minor(version)
    target = uproject.parent / "Plugins" / PLUGIN_NAME
    staging = target.with_name(PLUGIN_NAME + ".pixie_new")
    try:
        if staging.exists():
            shutil.rmtree(staging)
        shutil.copytree(package, staging, ignore=shutil.ignore_patterns("Intermediate", "*.pdb"))
        old = target.with_name(PLUGIN_NAME + ".pixie_old")
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)
        if target.exists():
            # Rename first instead of deleting: if Unreal has this project open,
            # its DLL is locked and the rename fails right away, so the old version
            # stays intact, with no half-deleted files.
            target.rename(old)
        staging.rename(target)
        shutil.rmtree(old, ignore_errors=True)
    except PermissionError as exc:
        shutil.rmtree(staging, ignore_errors=True)
        return False, "locked", str(exc)
    except OSError as exc:
        shutil.rmtree(staging, ignore_errors=True)
        return False, "error", str(exc)
    return True, "installed", str(target)


# ---------------------------------------------------------------------------
# Automatic installation (no button): called when the dashboard opens, when the version or the project
# changes, and by the agent at startup.
# ---------------------------------------------------------------------------

@dataclass
class EnsureResult:
    code: str            # installed_now | up_to_date | no_project | no_package | version_mismatch | locked | error
    state: PluginState
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.code in ("installed_now", "up_to_date")


def ensure_plugin(project_path: str | os.PathLike | None, version: str, install=None) -> EnsureResult:
    """Makes sure the project has the PixieBridge built for `version`, installing/updating it if needed.

    Never installs a plugin built for one engine version into a project of another version (UE would
    ask to rebuild the module and fail without a compiler): that is reported as version_mismatch.
    """
    state = plugin_state(project_path, version)
    if state.code == "no_project":
        return EnsureResult("no_project", state)
    wanted = major_minor(version)
    if state.project_version and wanted and state.project_version != wanted:
        return EnsureResult("version_mismatch", state, state.project_version)
    if state.code == "installed":
        return EnsureResult("up_to_date", state)
    if state.code == "no_package":
        return EnsureResult("no_package", state, wanted)
    ok, code, detail = (install or install_plugin)(project_path, version)
    if ok:
        return EnsureResult("installed_now", plugin_state(project_path, version), detail)
    return EnsureResult(code if code in ("locked", "no_package", "no_project") else "error", state, detail)


def best_version_for_project(project_path: str | os.PathLike | None) -> str:
    """The supported version that matches the project's .uproject ('' if unknown or unsupported)."""
    version = project_engine_version(find_uproject(project_path))
    return version if version in available_versions() else ""
