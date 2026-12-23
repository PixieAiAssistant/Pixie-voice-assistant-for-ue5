"""Project-level Unreal tools that need no per-engine-version debugging.

Two kinds, both chosen so the same code works on every UE 5.5 – 5.9:
* read straight from the project's files on disk, no engine API at all (works even when the editor is closed or
  has just crashed):
    ue_output_log     — the tail of Saved/Logs/<Project>.log: errors and warnings, a text filter;
    ue_project_files  — the .uproject (engine, modules, plugins) and Config/*.ini sections/keys;
* editor Python APIs that have kept the same names and signatures since 5.0 (UnrealEditorSubsystem,
  EditorAssetLibrary, SystemLibrary):
    ue_viewport       — where the level viewport camera is, move/aim it, a high-res screenshot;
    ue_asset_manage   — rename / move / duplicate assets, make a folder, save, list who references an asset.
"""

from __future__ import annotations

import configparser
import json
import os
import re
from pathlib import Path
from typing import Any

import licensing
from ue_blueprint_tools import _run, _s

LOG_MAX_LINES = 400
LOG_TAIL_BYTES = 4 * 1024 * 1024        # read at most the last 4 MB of a long log
_LEVEL_RE = {
    "error": re.compile(r"\b(Error|Fatal)\b\s*:", re.IGNORECASE),
    "warning": re.compile(r"\b(Error|Fatal|Warning)\b\s*:", re.IGNORECASE),
}


# ---------------------------------------------------------------------------------------------- project on disk
def _project_file(project_path: str = "") -> Path | None:
    """The .uproject: from the argument, else the project folder from Pixie's settings."""
    raw = (project_path or "").strip()
    if not raw:
        try:
            from config_loader import load_config
            raw = str(load_config().get("ue_project_path") or "").strip()
        except Exception:
            raw = ""
    if not raw:
        return None
    p = Path(os.path.expandvars(os.path.expanduser(raw)))
    if p.is_file() and p.suffix.lower() == ".uproject":
        return p
    if p.is_dir():
        found = sorted(p.glob("*.uproject"))
        if found:
            return found[0]
    return None


_NO_PROJECT = ("❌ The Unreal project folder is not known. Set it in Pixie's Settings (UE project folder) or pass "
               "project_path (a folder with a .uproject).")


def _tail_lines(path: Path, max_bytes: int = LOG_TAIL_BYTES) -> list[str]:
    size = path.stat().st_size
    with open(path, "rb") as fh:
        if size > max_bytes:
            fh.seek(size - max_bytes)
        data = fh.read()
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if size > max_bytes and lines:
        lines = lines[1:]                 # the first line was cut in the middle
    return lines


def _pick_log(project: Path) -> Path | None:
    logs = project.parent / "Saved" / "Logs"
    main = logs / (project.stem + ".log")
    if main.is_file():
        return main
    candidates = sorted(logs.glob("*.log"), key=lambda f: f.stat().st_mtime, reverse=True) if logs.is_dir() else []
    return candidates[0] if candidates else None


def filter_log(lines: list[str], level: str = "warning", contains: str = "", limit: int = 60) -> list[str]:
    """Keeps the lines of the level (error | warning | all) that contain the text, the newest `limit` of them."""
    level = (level or "warning").strip().lower()
    rx = _LEVEL_RE.get(level)
    needle = (contains or "").strip().lower()
    out = []
    for line in lines:
        if rx is not None and not rx.search(line):
            continue
        if needle and needle not in line.lower():
            continue
        out.append(line.rstrip())
    limit = max(1, min(int(limit or 60), LOG_MAX_LINES))
    return out[-limit:]


@licensing.requires_pro("UE project tools")
def ue_output_log(args: dict) -> str:
    project = _project_file(_s(args, "project_path"))
    if project is None:
        return _NO_PROJECT
    log = _pick_log(project)
    if log is None:
        return f"❌ No editor log yet in {project.parent / 'Saved' / 'Logs'} (open the project in Unreal once)."
    try:
        lines = _tail_lines(log)
    except OSError as exc:
        return f"❌ Could not read {log}: {exc}"
    level = _s(args, "level", "warning") or "warning"
    try:
        limit = int(args.get("limit") or 60)
    except (TypeError, ValueError):
        limit = 60
    picked = filter_log(lines, level, _s(args, "contains"), limit)
    errors = sum(1 for line in lines if _LEVEL_RE["error"].search(line))
    warnings = sum(1 for line in lines if _LEVEL_RE["warning"].search(line)) - errors
    head = (f"✅ {log.name} ({len(lines)} lines read): {errors} errors, {warnings} warnings. "
            f"Showing {len(picked)} {'line' if len(picked) == 1 else 'lines'} (level={level}"
            + (f", contains='{_s(args, 'contains')}'" if _s(args, "contains") else "") + "):")
    if not picked:
        return head + "\n(nothing matches)"
    body = "\n".join(line[:400] for line in picked)
    return head + "\n" + body


def _read_ini(path: Path) -> configparser.RawConfigParser:
    # UE ini files repeat keys (+Key=, -Key=, arrays) and have no default section: read them leniently.
    cp = configparser.RawConfigParser(strict=False, allow_no_value=True, interpolation=None, delimiters=("=",))
    cp.optionxform = str
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    cp.read_string(re.sub(r"^\s*[;#].*$", "", text, flags=re.MULTILINE))
    return cp


@licensing.requires_pro("UE project tools")
def ue_project_files(args: dict) -> str:
    project = _project_file(_s(args, "project_path"))
    if project is None:
        return _NO_PROJECT
    action = (_s(args, "action", "summary") or "summary").lower()
    try:
        meta = json.loads(project.read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, ValueError) as exc:
        return f"❌ Could not read {project.name}: {exc}"
    if action in ("summary", "plugins", "modules"):
        plugins = meta.get("Plugins") or []
        modules = meta.get("Modules") or []
        data: dict[str, Any] = {"project": project.stem, "file": str(project),
                                "engine": meta.get("EngineAssociation", "")}
        if action in ("summary", "modules"):
            data["modules"] = [{"name": m.get("Name"), "type": m.get("Type"), "phase": m.get("LoadingPhase")}
                               for m in modules if isinstance(m, dict)]
            data["has_cpp"] = (project.parent / "Source").is_dir()
        if action in ("summary", "plugins"):
            data["plugins_enabled"] = sorted(p.get("Name", "") for p in plugins
                                             if isinstance(p, dict) and p.get("Enabled", True))
            data["plugins_disabled"] = sorted(p.get("Name", "") for p in plugins
                                              if isinstance(p, dict) and not p.get("Enabled", True))
            local = project.parent / "Plugins"
            data["project_plugins"] = sorted(f.stem for f in local.glob("*/*.uplugin")) if local.is_dir() else []
        if action == "summary":
            cfg = project.parent / "Config"
            data["config_files"] = sorted(f.name for f in cfg.glob("*.ini")) if cfg.is_dir() else []
            try:
                engine = _read_ini(cfg / "DefaultEngine.ini")
                sect = "/Script/EngineSettings.GameMapsSettings"
                if engine.has_section(sect):
                    for key in ("EditorStartupMap", "GameDefaultMap", "GlobalDefaultGameMode"):
                        if engine.has_option(sect, key):
                            data[key] = engine.get(sect, key)
            except Exception:
                pass
        return "✅ " + json.dumps(data, ensure_ascii=False)
    if action == "config":
        name = _s(args, "file", "DefaultEngine") or "DefaultEngine"
        if not name.lower().endswith(".ini"):
            name += ".ini"
        path = project.parent / "Config" / Path(name).name
        if not path.is_file():
            have = sorted(f.name for f in (project.parent / "Config").glob("*.ini"))
            return f"❌ No {path.name} in Config. Files: {', '.join(have) or 'none'}"
        try:
            cp = _read_ini(path)
        except Exception as exc:
            return f"❌ Could not parse {path.name}: {exc}"
        section, key = _s(args, "section"), _s(args, "key")
        sections = [s for s in cp.sections() if not section or section.lower() in s.lower()]
        if not sections:
            return f"❌ No section like '{section}' in {path.name}. Sections: {', '.join(cp.sections()[:40])}"
        out: dict[str, dict] = {}
        for sect in sections[:12]:
            values = {k: v for k, v in cp.items(sect) if not key or key.lower() in k.lower()}
            if values or not key:
                out[sect] = dict(list(values.items())[:60])
        text = json.dumps({"file": path.name, "sections": out}, ensure_ascii=False)
        return "✅ " + (text[:6000] + " …(truncated: narrow with section/key)" if len(text) > 6000 else text)
    return "❌ action: summary | plugins | modules | config"


# ---------------------------------------------------------------------------------------------- editor APIs
VIEWPORT_SCRIPT = r'''
import math
import os
ues = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)

def _vec(text):
    parts = [float(p) for p in str(text).replace(";", ",").split(",") if p.strip()]
    if len(parts) != 3:
        raise ValueError("give three numbers X,Y,Z")
    return unreal.Vector(*parts)

def _info():
    loc, rot = ues.get_level_viewport_camera_info()
    return {"location": [round(loc.x, 1), round(loc.y, 1), round(loc.z, 1)],
            # the editor keeps adding up yaw while you orbit (-854 degrees): report it in -180..180
            "rotation": {"pitch": round(rot.pitch, 1), "yaw": round((rot.yaw + 180.0) % 360.0 - 180.0, 1),
                         "roll": round(rot.roll, 1)}}

act = (action or "get").strip().lower()
try:
    if act == "get":
        _output(_info())
    elif act == "set":
        loc, rot = ues.get_level_viewport_camera_info()
        if location:
            loc = _vec(location)
        if rotation:
            p, y, r = [float(v) for v in str(rotation).replace(";", ",").split(",")]
            rot = unreal.Rotator(roll=r, pitch=p, yaw=y)
        ues.set_level_viewport_camera_info(loc, rot)
        _output({"moved": _info()})
    elif act == "look_at":
        loc, _rot = ues.get_level_viewport_camera_info()
        target_loc = None
        if target:
            eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
            low = str(target).lower()
            for a in eas.get_all_level_actors():
                if a.get_actor_label().lower() == low or a.get_name().lower() == low:
                    target_loc = a.get_actor_location()
                    break
            if target_loc is None:
                for a in eas.get_all_level_actors():
                    if low in a.get_actor_label().lower():
                        target_loc = a.get_actor_location()
                        break
            if target_loc is None:
                try:
                    target_loc = _vec(target)
                except ValueError:
                    raise ValueError("actor not found: %s (use ue_find_actors for the exact label)" % target)
        else:
            raise ValueError("give target: an actor label or X,Y,Z")
        if distance:
            d = float(distance)
            direction = loc - target_loc
            length = math.sqrt(direction.x ** 2 + direction.y ** 2 + direction.z ** 2) or 1.0
            loc = target_loc + direction * (d / length)
        rot = unreal.MathLibrary.find_look_at_rotation(loc, target_loc)
        ues.set_level_viewport_camera_info(loc, rot)
        _output({"looking_at": [round(target_loc.x, 1), round(target_loc.y, 1), round(target_loc.z, 1)], "camera": _info()})
    elif act == "screenshot":
        mult = max(1, min(4, int(float(scale or 1))))
        unreal.SystemLibrary.execute_console_command(None, "HighResShot %d" % mult)
        folder = os.path.join(unreal.Paths.project_saved_dir(), "Screenshots")
        _output({"screenshot": "requested (HighResShot %dx); the PNG appears in a moment in" % mult,
                 "folder": os.path.abspath(folder)})
    else:
        _output({"error": "action: get | set | look_at | screenshot"})
except ValueError as exc:
    _output({"error": str(exc)})
'''

ASSET_SCRIPT = r'''
eal = unreal.EditorAssetLibrary
act = (action or "").strip().lower()

def _pkg(p):
    return _normalize_game_path(p).split(".")[0]

try:
    if act in ("rename", "move"):
        if act == "rename" and new_path and "/" not in str(new_path):
            new_path = _pkg(asset_path).rsplit("/", 1)[0] + "/" + str(new_path)    # only a new name: same folder
        src, dst = _pkg(asset_path), _pkg(new_path)
        if not asset_path or not new_path:
            raise ValueError("give asset_path and new_path (/Game/Folder/NewName)")
        # move into a folder: "/Game/Props/" or an existing folder keeps the asset's own name
        folder = _normalize_game_path(new_path).rstrip("/")
        if act == "move" and (str(new_path).endswith("/") or eal.does_directory_exist(folder)):
            dst = folder + "/" + src.rsplit("/", 1)[-1]
        if not eal.does_asset_exist(src):
            raise ValueError("asset not found: %s (find it with ue_find_assets)" % src)
        if eal.does_asset_exist(dst):
            raise ValueError("an asset already exists at " + dst)
        if not eal.rename_asset(src, dst):
            raise ValueError("UE could not rename %s (is it open or checked out?)" % src)
        _output({"renamed": src, "to": dst, "note": "references were updated by the editor (redirectors may remain; "
                                                     "fix them with Fix Up Redirectors in the Content Browser)"})
    elif act == "duplicate":
        src, dst = _pkg(asset_path), _pkg(new_path)
        if new_path and "/" not in str(new_path):
            dst = src.rsplit("/", 1)[0] + "/" + str(new_path)
        elif new_path and (str(new_path).endswith("/") or eal.does_directory_exist(dst)):
            dst = _normalize_game_path(new_path).rstrip("/") + "/" + src.rsplit("/", 1)[-1]
        if not eal.does_asset_exist(src):
            raise ValueError("asset not found: " + src)
        if not new_path or eal.does_asset_exist(dst):
            raise ValueError("give a free new_path like /Game/Folder/Copy")
        if not eal.duplicate_asset(src, dst):
            raise ValueError("UE could not duplicate " + src)
        eal.save_asset(dst, only_if_is_dirty=False)
        _output({"duplicated": src, "to": dst})
    elif act == "make_folder":
        folder = _normalize_game_path(new_path or asset_path).rstrip("/")
        if eal.does_directory_exist(folder):
            _output({"exists": folder})
        else:
            _output({"created_folder": folder} if eal.make_directory(folder) else {"error": "UE could not create " + folder})
    elif act == "save":
        if asset_path:
            src = _pkg(asset_path)
            if eal.does_directory_exist(src):
                ok = eal.save_directory(src, only_if_is_dirty=True, recursive=True)
            else:
                ok = eal.save_asset(src, only_if_is_dirty=False)
            _output({"saved": src} if ok else {"error": "UE could not save " + src})
        else:
            raise ValueError("give asset_path (an asset or a /Game folder); the level is saved with ue_save_level")
    elif act == "references":
        src = _pkg(asset_path)
        if not eal.does_asset_exist(src):
            raise ValueError("asset not found: " + src)
        refs = [str(r) for r in eal.find_package_referencers_for_asset(src, load_assets_to_confirm=False)]
        _output({"asset": src, "referenced_by": refs[:80], "count": len(refs),
                 "safe_to_delete": not refs})
    else:
        _output({"error": "action: rename | move | duplicate | make_folder | save | references"})
except ValueError as exc:
    _output({"error": str(exc)})
'''


@licensing.requires_pro("UE project tools")
def ue_viewport(args: dict) -> str:
    return _run(VIEWPORT_SCRIPT, _transact=False, action=_s(args, "action", "get"), location=_s(args, "location"),
                rotation=_s(args, "rotation"), target=_s(args, "target"), distance=_s(args, "distance"),
                scale=_s(args, "scale", "1"))


@licensing.requires_pro("UE project tools")
def ue_asset_manage(args: dict) -> str:
    return _run(ASSET_SCRIPT, _transact=False, action=_s(args, "action"), asset_path=_s(args, "asset_path"),
                new_path=_s(args, "new_path"))


HANDLERS = {
    "ue_output_log": ue_output_log,
    "ue_project_files": ue_project_files,
    "ue_viewport": ue_viewport,
    "ue_asset_manage": ue_asset_manage,
}
READ_ONLY = frozenset({"ue_output_log", "ue_project_files", "ue_viewport"})


def run_tool(name: str, args: dict | None) -> str:
    try:
        return HANDLERS[name](dict(args or {}))
    except Exception as exc:
        return f"❌ {name}: Pixie internal error: {exc}"


def build_declarations(types: Any) -> list:
    S = types.Schema
    F = types.FunctionDeclaration
    return [
        F(name="ue_output_log",
          description=("Read the Unreal editor's own log (Saved/Logs/<Project>.log) from disk: compile errors, "
                       "warnings, crashes, 'Accessed None', failed asset loads. Works even when the editor is closed "
                       "or just crashed. Use it when something 'does not work' before guessing."),
          parameters=S(type="OBJECT", properties={
              "level": S(type="STRING", format="enum", enum=["error", "warning", "all"],
                         description="error = errors only, warning = errors + warnings (default), all = every line"),
              "contains": S(type="STRING", description="Only lines containing this text (e.g. a Blueprint name, LogBlueprint)"),
              "limit": S(type="INTEGER", description="How many newest matching lines (default 60, max 400)"),
              "project_path": S(type="STRING", description="Optional: another project folder"),
          })),
        F(name="ue_project_files",
          description=("The project's files on disk, no editor needed: action=summary (engine version, C++ modules, "
                       "enabled plugins, startup map and default GameMode), plugins, modules, or config (read a "
                       "Config/*.ini: file=DefaultEngine|DefaultGame|DefaultInput…, optional section/key filters)."),
          parameters=S(type="OBJECT", properties={
              "action": S(type="STRING", format="enum", enum=["summary", "plugins", "modules", "config"]),
              "file": S(type="STRING", description="For config: DefaultEngine, DefaultGame, DefaultInput, DefaultEditor…"),
              "section": S(type="STRING", description="For config: part of a section name, e.g. GameMapsSettings"),
              "key": S(type="STRING", description="For config: part of a key name"),
              "project_path": S(type="STRING", description="Optional: another project folder"),
          }, required=["action"])),
        F(name="ue_viewport",
          description=("The level editor viewport camera (what the user sees): get its position, set location "
                       "'X,Y,Z' / rotation 'pitch,yaw,roll', look_at an actor label or point (optional distance), "
                       "or screenshot (HighResShot, scale 1-4, saved to Saved/Screenshots). Does not change the level."),
          parameters=S(type="OBJECT", properties={
              "action": S(type="STRING", format="enum", enum=["get", "set", "look_at", "screenshot"]),
              "location": S(type="STRING", description="For set: X,Y,Z in cm"),
              "rotation": S(type="STRING", description="For set: pitch,yaw,roll in degrees (top-down view: -90,0,0)"),
              "target": S(type="STRING", description="For look_at: actor label or X,Y,Z"),
              "distance": S(type="NUMBER", description="For look_at: keep this distance (cm) from the target"),
              "scale": S(type="INTEGER", description="For screenshot: resolution multiplier 1-4"),
          }, required=["action"])),
        F(name="ue_asset_manage",
          description=("Content Browser housekeeping: rename / move an asset (new_path; references are fixed by the "
                       "editor), duplicate, make_folder, save an asset or a whole /Game folder, references (who uses "
                       "this asset — check before deleting). Not undoable with Ctrl+Z: rename back to revert. "
                       "Deleting is ue_delete_asset."),
          parameters=S(type="OBJECT", properties={
              "action": S(type="STRING", format="enum",
                          enum=["rename", "move", "duplicate", "make_folder", "save", "references"]),
              "asset_path": S(type="STRING", description="/Game/... asset (or a folder for save)"),
              "new_path": S(type="STRING", description="For rename/move/duplicate: /Game/Folder/NewName; for make_folder: the folder"),
          }, required=["action"])),
    ]


PROJECT_TOOLS_PROMPT = """
🧰 PROJECT TOOLS: "почему не работает / что за ошибка" → `ue_output_log` (level=error first) BEFORE guessing.
"какие плагины / какая карта по умолчанию / версия движка" → `ue_project_files` summary. Camera "покажи сверху /
посмотри на X" → `ue_viewport` (look_at / set; it never changes the level). Rename, move, copy, new folder, who uses an
asset → `ue_asset_manage` (check `references` before deleting anything).
"""
