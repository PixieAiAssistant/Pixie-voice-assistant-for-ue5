"""Unreal Engine versions: version selection, per-version files, and installing the PixieBridge plugin into a project.

Everything that depends on the engine version lives in ue_versions/<version>/ (version notes, the built plugin);
what holds for every UE 5 version lives in ue_versions/_shared/ (API rules, common errors, recipes), see
ue_versions/README.md. Every version 5.5 – 5.9 ships a built plugin; a version without a shipped build, or an engine
build/hotfix whose BuildId does not match the shipped DLL, gets one built on the user's PC from the shipped plugin
source by plugin_builder.py (their engine + Visual Studio), once. A DLL is tied to one engine BuildId too (Unreal's
module manager skips a module built for another build/hotfix), so a shipped package is installed only when its
UnrealEditor.modules BuildId equals the engine's; otherwise ensure_plugin() reports needs_build and the same on-PC
build makes a matching one.
The module does not depend on the UI or on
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
# PixieBridge builds made on this PC for versions without a shipped build (plugin_builder.py).
LOCAL_BUILDS_DIR = BASE_DIR / "plugin_builds"
DEFAULT_VERSION = "5.9"
SHARED = "_shared"
_VERSION_DIR_RE = re.compile(r"^\d+\.\d+$")
PLUGIN_NAME = "PixieBridge"
# Written into an installed plugin: the fingerprint of the package it came from, so an editor rebuild of THIS copy
# can be told apart from a leftover Intermediate/Build of an older install (see _rebuilt_matches_package).
INSTALL_MARKER = f"{PLUGIN_NAME}.pixie-install.json"
_MODULE_MANIFESTS = ("UnrealEditor.modules", f"{PLUGIN_NAME}.modules")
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
    found = [p.name for p in VERSIONS_DIR.iterdir()
             if p.is_dir() and _VERSION_DIR_RE.match(p.name) and (p / "cheatsheet.md").exists()]
    return sorted(found, key=_version_key, reverse=True) or [DEFAULT_VERSION]


def selected_version(config: dict | None = None) -> str:
    """The version selected on the main screen (or by default the newest available)."""
    cfg = config if config is not None else load_config()
    versions = available_versions()
    chosen = major_minor(str(cfg.get("ue_version") or ""))
    return chosen if chosen in versions else versions[0]


def version_dir(version: str) -> Path:
    return VERSIONS_DIR / major_minor(version)


def shared_dir() -> Path:
    return VERSIONS_DIR / SHARED


def recipes_dir(version: str) -> Path:
    """The version's own recipes if it has any, otherwise the recipes shared by every UE 5 version."""
    own = version_dir(version) / "recipes"
    try:
        if own.is_dir() and any(p.suffix.lower() in (".md", ".py") for p in own.iterdir()):
            return own
    except OSError:
        pass
    return shared_dir() / "recipes"


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _compose(version: str, name: str, title: str, shared_title: str) -> str:
    """Version notes first (they override), then the rules shared by every UE 5 version."""
    mm = major_minor(version) or DEFAULT_VERSION
    own = _read(version_dir(mm) / name)
    shared = _read(shared_dir() / name)
    if not shared:
        return own  # an old layout: the version file is the whole sheet
    parts = [title.format(v=mm), "=" * len(title.format(v=mm))]
    if own:
        parts += [f"UE {mm} SPECIFICS:", own, ""]
    parts += [shared_title, shared]
    return "\n".join(parts).strip()


def cheatsheet(version: str) -> str:
    return _compose(version, "cheatsheet.md", "UNREAL ENGINE {v} — CRITICAL API RULES", "RULES FOR EVERY UE 5 VERSION:")


def error_catalog(version: str) -> str:
    return _compose(version, "errors.md", "COMMON UE {v} PYTHON MISTAKES (avoid them)", "IN EVERY UE 5 VERSION:")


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


def _has_build(path: Path) -> bool:
    """A plugin package is usable only when it has the .uplugin and at least one file in Binaries/."""
    binaries = path / "Binaries"
    if not (path / f"{PLUGIN_NAME}.uplugin").exists() or not binaries.is_dir():
        return False
    try:
        return any(p.is_file() for p in binaries.rglob("*"))
    except OSError:
        return False


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _modules_build_id(folder: Path) -> str:
    """The engine BuildId a plugin was compiled for (Binaries/Win64/UnrealEditor.modules), '' when unknown.

    Unreal's FModuleManager::IsManifestFromCurrentBuild loads a module only when the manifest BuildId equals the
    engine's own (an engine hotfix or a source build has a different one), so a prebuilt DLL for another build of the
    same 5.x version is silently skipped. Used to pick a package that matches the engine installed on this PC."""
    for name in _MODULE_MANIFESTS:
        path = folder / "Binaries" / "Win64" / name
        if path.is_file():
            build = str(_read_json(path).get("BuildId") or "").strip()
            if build:
                return build
    return ""


def engine_build_id(engine_dir: str | os.PathLike | None) -> str:
    """BuildId of an installed engine (Engine/Binaries/Win64/UnrealEditor.modules), '' when it cannot be read."""
    if not engine_dir:
        return ""
    return _modules_build_id(Path(str(engine_dir)) / "Engine")


def _engine_dir_for(version: str, engines: dict | None = None) -> Path | None:
    mm = major_minor(version)
    try:
        found = engines if engines is not None else installed_engines()
    except Exception:
        return None
    path = found.get(mm) if isinstance(found, dict) else None
    return Path(path) if path else None


def _package_matches_engine(folder: Path, engine_dir: Path | None) -> bool:
    """False only when both BuildIds are known and differ: Unreal would skip that module as out of date."""
    if engine_dir is None:
        return True
    want = engine_build_id(engine_dir)
    have = _modules_build_id(folder)
    return not (want and have) or want == have


def shipped_package(version: str) -> Path | None:
    """The PixieBridge build shipped with Pixie for a version, or None.

    None also when the shipped DLL was built for another build/hotfix of this engine: Unreal ignores such a module,
    and a plugin built on this PC from the shipped source (plugin_builder.py) replaces it."""
    path = version_dir(version) / "plugin" / PLUGIN_NAME
    if not _has_build(path):
        return None
    if not _package_matches_engine(path, _engine_dir_for(version)):
        return None
    return path


def local_package(version: str) -> Path | None:
    """A PixieBridge build made on this PC (plugin_builder.py) from the current plugin source, or None.
    A build from an older source (Pixie was updated) does not count: it is rebuilt. A build for another engine
    build (the engine was updated after it) does not count either."""
    folder = LOCAL_BUILDS_DIR / (major_minor(version) or "?")
    path = folder / PLUGIN_NAME
    if not _has_build(path):
        return None
    if not _package_matches_engine(path, _engine_dir_for(version)):
        return None
    source = plugin_source()
    if source is not None:
        wanted = str(_read_uplugin(source).get("VersionName", ""))
        if wanted and str(_read_uplugin(path).get("VersionName", "")) != wanted:
            return None
        # The source can change without a VersionName bump: the build status records the source hash.
        try:
            status = json.loads((folder / "status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            status = {}
        recorded = str(status.get("source_fingerprint") or "") if isinstance(status, dict) else ""
        if recorded and recorded != source_fingerprint(source):
            return None
    return path


def plugin_package(version: str) -> Path | None:
    """The PixieBridge build for a version (with binaries): shipped, or built on this PC. None: none yet."""
    return shipped_package(version) or local_package(version)


def plugin_source() -> Path | None:
    """The version-independent PixieBridge source shipped with Pixie (the plugin folder of the newest version
    that carries Source/), used to build the plugin for other versions on the user's PC."""
    if not VERSIONS_DIR.is_dir():
        return None
    for version in available_versions():
        path = version_dir(version) / "plugin" / PLUGIN_NAME
        if (path / f"{PLUGIN_NAME}.uplugin").exists() and (path / "Source").is_dir():
            return path
    return None


# ---------------------------------------------------------------------------
# What the user has installed
# ---------------------------------------------------------------------------

def engine_dir_version(folder: str | os.PathLike | None) -> str:
    """'5.6' for an Unreal Engine folder (from Engine/Build/Build.version), '' if it is not one."""
    if not folder:
        return ""
    try:
        data = json.loads((Path(str(folder)) / "Engine" / "Build" / "Build.version").read_text(encoding="utf-8-sig"))
        return f"{int(data['MajorVersion'])}.{int(data['MinorVersion'])}"
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def _registry_builds() -> list[Path]:
    """Engines registered by the editor itself (HKCU\\Software\\Epic Games\\Unreal Engine\\Builds): source
    builds and engines copied by hand, which the Launcher does not list."""
    try:
        import winreg
    except ImportError:
        return []
    found: list[Path] = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Epic Games\Unreal Engine\Builds") as key:
            index = 0
            while True:
                try:
                    _name, value, _kind = winreg.EnumValue(key, index)
                except OSError:
                    break
                index += 1
                if isinstance(value, str) and value.strip():
                    found.append(Path(value.strip()))
    except OSError:
        pass
    return found


def _epic_dirs() -> list[Path]:
    """UE_x.y folders in the Launcher's default location."""
    found: list[Path] = []
    for base in {os.environ.get("ProgramFiles", r"C:\Program Files"), r"C:\Program Files"}:
        try:
            found += [p for p in (Path(base) / "Epic Games").iterdir() if p.name.upper().startswith("UE_")]
        except OSError:
            pass
    return found


def installed_engines(config: dict | None = None) -> dict[str, Path]:
    """UE versions on this PC: {'5.8': Path(...)}. Sources: the Epic Games Launcher, engines registered by the
    editor (source builds, copied engines), the default Epic Games folders and ue_engine_path from the config.
    The version is read from the engine's own Build.version where possible."""
    result: dict[str, Path] = {}
    try:
        data = json.loads(_LAUNCHER_DAT.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    for item in data.get("InstallationList", []) if isinstance(data, dict) else []:
        app = str(item.get("AppName", ""))
        raw_location = str(item.get("InstallLocation") or "").strip()
        if not app.startswith("UE_") or not raw_location:
            continue                     # an entry without a folder used to register the current directory
        location = Path(raw_location)
        if location.is_dir() and (location / "Engine").is_dir():
            version = engine_dir_version(location) or major_minor(app)
            if version:
                result.setdefault(version, location)
    candidates = list(_registry_builds()) + _epic_dirs()
    try:
        cfg = config if config is not None else load_config()
    except Exception:
        cfg = {}
    configured = str(cfg.get("ue_engine_path") or "").strip().strip('"')
    if configured:
        candidates.append(Path(configured))
    for path in candidates:
        version = engine_dir_version(path)
        if version:
            result.setdefault(version, path)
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
        if projects:
            return projects[0]
        # The folder ABOVE the project is a common pick (D:/Projects with D:/Projects/MyGame/MyGame.uproject inside):
        # it used to give "no project", so nothing was installed or enabled and Unreal stayed unreachable.
        # One level down, and only when exactly one project is there (several would be a guess).
        try:
            nested = sorted(p for sub in path.iterdir() if sub.is_dir() and not sub.name.startswith(".")
                            for p in sub.glob("*.uproject"))
        except OSError:
            return None
        return nested[0] if len(nested) == 1 else None
    return None


# ---------------------------------------------------------------------------
# Python Remote Execution: the channel every ue_* tool uses. Off by default in every engine
# (UPythonScriptPluginSettings::bRemoteExecution = false, PythonScriptPlugin is not EnabledByDefault), so a fresh
# project answered the very first request with "UE5 not found". Pixie switches both on in the project by itself.
# ---------------------------------------------------------------------------

PYTHON_PLUGIN = "PythonScriptPlugin"
PYTHON_SETTINGS_SECTION = "/Script/PythonScriptPlugin.PythonScriptPluginSettings"


def set_ini_key(path: Path, section: str, key: str, value: str) -> bool:
    """Sets one key in one section of an Unreal .ini, leaving every other line byte-for-byte. True if the file
    changed. Raises OSError when the file cannot be written (read-only under source control)."""
    text, codec = "", "utf-8"
    if path.is_file():
        text, codec = read_ini(path)
    eol = "\r\n" if "\r\n" in text or not text else "\n"
    header = f"[{section}]"
    entry = f"{key}={value}"
    out: list[str] = []
    in_section = found_section = written = False
    lines = text.replace("\r\n", "\n").split("\n")
    if lines[-1] == "":
        lines.pop()
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if in_section and not written:
                out.append(entry)
                written = True
            in_section = stripped == header
            found_section = found_section or in_section
            out.append(line)
            continue
        if in_section and stripped.split("=", 1)[0].strip() == key:
            if not written:
                out.append(line if stripped == entry else entry)
                written = True
            continue
        out.append(line)
    if in_section and not written:
        out.append(entry)
        written = True
    if not found_section:
        if out and out[-1].strip():
            out.append("")
        out += [header, entry]
    if out == lines:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    bom = {"utf-16-le": b"\xff\xfe", "utf-16-be": b"\xfe\xff"}.get(codec, b"")
    path.write_bytes(bom + (eol.join(out) + eol).encode(codec))
    return True


def read_ini(path: Path) -> tuple[str, str]:
    """(text, codec) of an Unreal .ini. Unreal saves it as UTF-16 as soon as it holds a non-English character (a
    Cyrillic path or project name): read as UTF-8 it failed, and Pixie could not switch Remote Execution on."""
    from win_system import _decode_exact
    return _decode_exact(path.read_bytes()) or ("", "utf-8")


def _remote_execution_in_ini(path: Path) -> bool:
    if not path.is_file():
        return False
    section = ""
    try:
        lines = read_ini(path)[0].splitlines()
    except OSError:
        return False
    on = False
    for line in lines:
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1]
        elif section == PYTHON_SETTINGS_SECTION and s.split("=", 1)[0].strip() == "bRemoteExecution":
            on = s.split("=", 1)[-1].strip().lower() in ("true", "1")
    return on


def _enable_python_plugin(uproject: Path) -> bool:
    """Lists PythonScriptPlugin as enabled in the .uproject. True if the file changed."""
    data = json.loads(read_ini(uproject)[0])        # UTF-16 when it holds a non-English description
    plugins = data.setdefault("Plugins", [])
    if not isinstance(plugins, list):
        return False
    for entry in plugins:
        if isinstance(entry, dict) and str(entry.get("Name", "")).lower() == PYTHON_PLUGIN.lower():
            if entry.get("Enabled") is True:
                return False
            entry["Enabled"] = True
            break
    else:
        plugins.append({"Name": PYTHON_PLUGIN, "Enabled": True})
    tmp = uproject.with_name(uproject.name + ".pixie-tmp")
    tmp.write_text(json.dumps(data, indent="\t", ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, uproject)
    return True


def ensure_remote_execution(project_path: str | os.PathLike | None) -> tuple[str, str]:
    """Makes sure the project has Python and Remote Execution on. Returns (code, detail):
    enabled_now — Pixie just switched something on: an editor that is already open needs one restart;
    on — already on; no_project; error — could not write (detail says why)."""
    uproject = find_uproject(project_path)
    if uproject is None:
        return "no_project", ""
    changed = []
    try:
        if _enable_python_plugin(uproject):
            changed.append(f"{PYTHON_PLUGIN} enabled in {uproject.name}")
    except (OSError, ValueError) as exc:
        return "error", f"{uproject.name}: {exc}"
    ini = uproject.parent / "Config" / "DefaultEngine.ini"
    # A per-user override (Saved/Config/WindowsEditor/Engine.ini) wins over DefaultEngine.ini: fix it as well if
    # it turns Remote Execution off.
    override = uproject.parent / "Saved" / "Config" / "WindowsEditor" / "Engine.ini"
    try:
        if set_ini_key(ini, PYTHON_SETTINGS_SECTION, "bRemoteExecution", "True"):
            changed.append("Remote Execution turned on in Config/DefaultEngine.ini")
        if override.is_file() and PYTHON_SETTINGS_SECTION in read_ini(override)[0] \
                and not _remote_execution_in_ini(override):
            if set_ini_key(override, PYTHON_SETTINGS_SECTION, "bRemoteExecution", "True"):
                changed.append("Remote Execution turned on in Saved/Config/WindowsEditor/Engine.ini")
    except (OSError, UnicodeDecodeError) as exc:
        return "error", f"{ini}: {exc}"
    if changed:
        return "enabled_now", "; ".join(changed)
    return "on", ""


def project_engine_version(uproject: Path | None) -> str:
    """Project engine version from the .uproject (EngineAssociation). '' for source builds."""
    if not uproject:
        return ""
    try:
        data = json.loads(read_ini(uproject)[0])
    except (OSError, ValueError):
        return ""
    return major_minor(str(data.get("EngineAssociation", ""))) if isinstance(data, dict) else ""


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


def source_fingerprint(folder: str | os.PathLike | None) -> str:
    """Short hash of the plugin SOURCE (uplugin + Source/): a rebuilt plugin with the same VersionName but
    different source is a new build. Used by plugin_builder (saved with the build status) and local_package."""
    if not folder:
        return ""
    root = Path(folder)
    files: list[Path] = []
    uplugin = root / f"{PLUGIN_NAME}.uplugin"
    if uplugin.is_file():
        files.append(uplugin)
    source = root / "Source"
    if source.is_dir():
        try:
            files += sorted(p for p in source.rglob("*") if p.is_file())
        except OSError:
            return ""
    if not files:
        return ""
    digest = hashlib.sha256()
    for path in files:
        try:
            digest.update(path.relative_to(root).as_posix().lower().encode("utf-8"))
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
                     installed_fingerprint: str, package_fingerprint: str,
                     locally_rebuilt: bool = False, rebuilt_same_package: bool = False) -> bool:
    """Newer VersionName, or the same version with a different build (a rebuilt DLL).

    locally_rebuilt: Unreal compiled the plugin itself inside a C++ project (Intermediate/Build exists) — the
    binaries changed, but that is not an older plugin, so it must not be re-installed on every start.
    rebuilt_same_package: that rebuild came from THIS package. A leftover Intermediate/Build from an older install
    must not hide a newer DLL with the same VersionName (review of 1.7.6)."""
    installed_key, package_key = _version_key(installed_version), _version_key(package_version)
    if installed_key != package_key:
        return installed_key < package_key
    if locally_rebuilt and rebuilt_same_package:
        return False
    return bool(installed_fingerprint and package_fingerprint
                and installed_fingerprint != package_fingerprint)


def _editor_rebuilt(folder: Path) -> bool:
    """True when Unreal compiled this plugin inside the project: UBT leaves Intermediate/Build and replaces
    the DLL. In a C++ project the editor did that for the shipped plugin because the package carried Source/."""
    return (folder / "Intermediate" / "Build").is_dir()


def _rebuilt_after_package(installed: Path, package: Path) -> bool:
    """True when a binary of the installed copy is newer than the same-named file in the package: the editor
    recompiled the plugin after it was copied (an install made before markers is judged this way)."""
    binaries = installed / "Binaries"
    if not binaries.is_dir():
        return False
    try:
        files = [p for p in binaries.rglob("*") if p.is_file()]
    except OSError:
        return False
    for path in files:
        counterpart = package / path.relative_to(installed)
        try:
            if counterpart.is_file() and path.stat().st_mtime > counterpart.stat().st_mtime + 1.0:
                return True
        except OSError:
            continue
    return False


def _rebuilt_matches_package(installed: Path, package: Path | None) -> bool:
    """True when the editor's rebuild inside `installed` was made from the DLL of THIS package.

    New installs carry an install marker with the package fingerprint; old installs (no marker) are judged by time:
    a DLL the editor recompiled after the copy is newer than the package's DLL, while a newer shipped package (the
    same VersionName, a different build) is newer than the old rebuild and must be installed."""
    package_fingerprint = plugin_fingerprint(package) if package is not None else ""
    recorded = str(_read_json(installed / INSTALL_MARKER).get("package_fingerprint") or "")
    if recorded and package_fingerprint:
        return recorded == package_fingerprint
    if package is None:
        return False
    return _rebuilt_after_package(installed, package)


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
        engine_dir = _engine_dir_for(version)
        want_build = engine_build_id(engine_dir) if engine_dir is not None else ""
        installed_build = _modules_build_id(installed)
        if installed_engine and installed_engine != major_minor(version):
            state.code = "wrong_engine"
        elif want_build and installed_build and installed_build != want_build:
            # Compiled for another build of this engine (a hotfix / a source build): Unreal's module manager
            # skips the DLL as out of date, so the plugin would silently not load.
            state.code = "wrong_engine"
        elif package is not None and _plugin_outdated(
                state.installed_version, state.package_version,
                state.installed_fingerprint, state.package_fingerprint,
                locally_rebuilt=_editor_rebuilt(installed),
                rebuilt_same_package=_rebuilt_matches_package(installed, package)):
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
        # Source/ is NOT copied into the project: a C++ project compiles a plugin that carries source together with
        # its own target, which replaced the shipped DLL (fingerprint changed -> "outdated" + a locked re-install on
        # every start, F6) and cost 10-20 s per editor start. The shipped/local build has its Binaries; the source
        # stays in Pixie's own ue_versions folder (plugin_source() -> builds for every version). If the DLL does not
        # fit this engine build, ensure_plugin builds a matching one here instead of relying on the project compiler.
        shutil.copytree(package, staging, ignore=shutil.ignore_patterns("Intermediate", "*.pdb", "Source",
                                                                         INSTALL_MARKER))
        staged_uplugin = staging / f"{PLUGIN_NAME}.uplugin"
        try:
            info = json.loads(staged_uplugin.read_text(encoding="utf-8-sig"))
            if info.get("Installed") is not True:
                # Without Source/ Unreal loads the precompiled Binaries only for a plugin marked as installed;
                # otherwise it asks for a rebuild from source (that no longer exists).
                info["Installed"] = True
                staged_uplugin.write_text(json.dumps(info, indent="\t"), encoding="utf-8")
        except (OSError, ValueError):
            pass
        try:
            # Which package this installed copy came from: an editor rebuild of it stays that package; a newer
            # package (same VersionName, different DLL) is detected by the fingerprint and installed.
            (staging / INSTALL_MARKER).write_text(json.dumps({
                "package_fingerprint": plugin_fingerprint(package),
                "version": str(_read_uplugin(package).get("VersionName", "")),
                "build_id": _modules_build_id(package),
            }, indent="\t"), encoding="utf-8")
        except OSError:
            pass
        old = target.with_name(PLUGIN_NAME + ".pixie_old")
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)
        moved_old = False
        if target.exists():
            # Rename first instead of deleting: if Unreal has this project open,
            # its DLL is locked and the rename fails right away, so the old version
            # stays intact, with no half-deleted files.
            target.rename(old)
            moved_old = True
        try:
            # Freshly copied DLLs can be inspected briefly by Windows/AV.
            # Retry only the new staged directory, never the existing plugin
            # that an open Unreal Editor may actually be using.
            import time
            for attempt in range(6):
                try:
                    staging.rename(target)
                    break
                except PermissionError as exc:
                    if getattr(exc,"winerror",None) not in (5,32,33) or attempt==5 or target.exists():
                        raise
                    time.sleep(.1*(attempt+1))
        except OSError:
            if moved_old and not target.exists():
                try:
                    old.rename(target)      # put the previous plugin back: never leave the project without one
                except OSError:
                    pass
            raise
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
    code: str            # installed_now | up_to_date | no_project | needs_build | no_package | version_mismatch | locked | error
    state: PluginState
    detail: str = ""
    # ensure_remote_execution(): "enabled_now" (restart an open editor once) | "on" | "error" | "" (not checked)
    remote_exec: str = ""
    remote_exec_detail: str = ""

    @property
    def ok(self) -> bool:
        return self.code in ("installed_now", "up_to_date")


def ensure_plugin(project_path: str | os.PathLike | None, version: str, install=None) -> EnsureResult:
    """Makes sure the project has the PixieBridge built for `version`, installing/updating it if needed, and that
    Python Remote Execution (the channel every ue_* tool uses) is on in the project.

    Never installs a plugin built for one engine version into a project of another version (UE would
    ask to rebuild the module and fail without a compiler): that is reported as version_mismatch.
    """
    result = _ensure_plugin(project_path, version, install)
    if result.code != "no_project":
        try:
            result.remote_exec, result.remote_exec_detail = ensure_remote_execution(project_path)
        except Exception as exc:  # never let the settings step break the plugin install
            result.remote_exec, result.remote_exec_detail = "error", str(exc)
    return result


def _ensure_plugin(project_path: str | os.PathLike | None, version: str, install=None) -> EnsureResult:
    state = plugin_state(project_path, version)
    if state.code == "no_project":
        return EnsureResult("no_project", state)
    wanted = major_minor(version)
    if state.project_version and wanted and state.project_version != wanted:
        return EnsureResult("version_mismatch", state, state.project_version)
    # UE 5.9+: switch on the engine's own MCP server for this project too (Pixie proxies it as `unreal_mcp`),
    # so the user never has to find the checkbox in Editor Preferences.
    try:
        import unreal_mcp
        up = find_uproject(project_path)
        if up is not None:
            unreal_mcp.enable_autostart(up.parent, wanted or version)
    except Exception:
        pass
    if state.code == "installed":
        return EnsureResult("up_to_date", state)
    if plugin_package(version) is None:
        # No usable build for this engine build (nothing shipped for the version, or the shipped DLL was made for
        # another build/hotfix of that engine): Pixie can build one on this PC from the shipped source
        # (plugin_builder.py, the user's own engine and Visual Studio). The caller starts that build.
        if plugin_source() is not None:
            return EnsureResult("needs_build", state, wanted)
        return EnsureResult("no_package", state, wanted)
    ok, code, detail = (install or install_plugin)(project_path, version)
    if ok:
        return EnsureResult("installed_now", plugin_state(project_path, version), detail)
    if code == "no_package" and plugin_source() is not None:
        return EnsureResult("needs_build", state, wanted)
    return EnsureResult(code if code in ("locked", "no_package", "no_project") else "error", state, detail)


def best_version_for_project(project_path: str | os.PathLike | None) -> str:
    """The supported version that matches the project's .uproject ('' if unknown or unsupported)."""
    version = project_engine_version(find_uproject(project_path))
    return version if version in available_versions() else ""
