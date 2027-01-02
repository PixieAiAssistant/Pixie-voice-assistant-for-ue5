"""Resource locks: who is working on which part of the project right now.

Why: Pixie (the voice model) and Claude (the background heavy-lifting agent) can work at the same
time. Claude holds locks on the zone of its task (files, folders, Blueprint/material assets, the level,
the C++ build). Before every MODIFYING tool call Pixie asks this module whether the call touches a
locked zone; if it does, the call is not run and Pixie tells the user that Claude is busy with it.

Resource keys (strings):
  file:<absolute path, lower case, forward slashes>   a file or a whole folder (prefix match)
  asset:/game/<path>                                  a UE asset or a whole Content folder (prefix match)
  ue:level                                            the open level (actors, level save/load)
  ue:build                                            compiling C++ / Live Coding / packaging
  ue:editor                                           the whole editor (free-form Python, undo):
                                                      conflicts with ue:level and every asset:* key
                                                      (not with ue:build: compiling is a separate process)

Owners are strings like "claude:3" or "pixie:active:7". An owner never conflicts with itself or with its
own sub-owners ("pixie" ignores "pixie:active:7"), so Pixie's parallel calls do not block each other.

The module has no dependencies on Gemini, Tk or Unreal and is fully thread-safe.
"""

from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------


def file_key(path: str) -> str:
    """'D:\\Proj\\Source\\' -> 'file:d:/proj/source'."""
    text = str(path or "").strip().strip('"').strip("'")
    if not text:
        return ""
    try:
        text = os.path.abspath(os.path.expandvars(os.path.expanduser(text)))
    except (OSError, ValueError):
        pass
    text = text.replace("\\", "/").rstrip("/").lower()
    return "file:" + text


def asset_key(path: str) -> str:
    """'/Game/BP/BP_Hero.BP_Hero_C' -> 'asset:/game/bp/bp_hero'. Non-/Game paths are kept as they are."""
    text = str(path or "").strip().strip('"').strip("'").replace("\\", "/")
    if not text:
        return ""
    if text.lower().startswith(("blueprint'", "/script/")) or "'" in text:
        match = re.search(r"'(/[^']+)'?", text)
        if match:
            text = match.group(1)
    if not text.startswith("/"):
        text = "/Game/" + text
    text = text.split(".", 1)[0].rstrip("/")
    return "asset:" + text.lower()


LEVEL = "ue:level"
BUILD = "ue:build"
EDITOR = "ue:editor"


def normalize(resource: str) -> str:
    """Accepts a ready key or a loose description from the model and returns a key ('' if empty)."""
    text = str(resource or "").strip()
    if not text:
        return ""
    low = text.lower()
    if low.startswith(("file:", "asset:", "ue:")):
        kind, _, rest = text.partition(":")
        kind = kind.lower()
        if kind == "file":
            return file_key(rest)
        if kind == "asset":
            return asset_key(rest)
        return "ue:" + rest.strip().lower()
    if low in ("level", "map", "ue:level"):
        return LEVEL
    if low in ("build", "compile", "c++ build", "live coding"):
        return BUILD
    if low in ("editor", "unreal", "whole editor"):
        return EDITOR
    if text.startswith("/"):
        return asset_key(text)
    return file_key(text)


def _path_overlap(a: str, b: str) -> bool:
    """'d:/p/source' and 'd:/p/source/x.cpp' overlap; 'd:/p/src' and 'd:/p/source' do not."""
    if a == b:
        return True
    return b.startswith(a + "/") or a.startswith(b + "/")


def overlaps(a: str, b: str) -> bool:
    """Do two resource keys conflict?"""
    if not a or not b:
        return False
    ka, _, ra = a.partition(":")
    kb, _, rb = b.partition(":")
    # The whole editor overlaps the level and every asset, but not the C++ build (a different process).
    if a == EDITOR and (kb == "asset" or (kb == "ue" and b != BUILD)):
        return True
    if b == EDITOR and (ka == "asset" or (ka == "ue" and a != BUILD)):
        return True
    if ka != kb:
        return False
    if ka in ("file", "asset"):
        return _path_overlap(ra, rb)
    return ra == rb


# ---------------------------------------------------------------------------
# Lock manager
# ---------------------------------------------------------------------------


@dataclass
class Conflict:
    owner: str          # e.g. "claude:3"
    label: str          # human title of the owner's task
    held: str           # the resource the owner holds
    requested: str      # the resource that was asked for

    def describe(self) -> str:
        return f"{_pretty(self.held)} (held by {self.owner}: {self.label})"


@dataclass
class _Hold:
    owner: str
    label: str
    resources: set[str] = field(default_factory=set)
    since: float = field(default_factory=time.time)


def _pretty(resource: str) -> str:
    kind, _, rest = resource.partition(":")
    if kind == "file":
        return rest
    if kind == "asset":
        return rest
    return {"level": "the open level", "build": "the C++ build", "editor": "the whole Unreal editor"}.get(rest, resource)


class LockManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._holds: dict[str, _Hold] = {}

    @property
    def mutex(self) -> threading.RLock:
        """Hold it to make a check + hold sequence atomic (re-entrant)."""
        return self._lock

    def conflict_for(self, resources, owner: str | None = None) -> Conflict | None:
        """The first lock held by SOMEONE ELSE that overlaps one of the resources (or None)."""
        wanted = [r for r in (normalize(x) for x in resources or []) if r]
        with self._lock:
            for hold in self._holds.values():
                if same_family(hold.owner, owner):
                    continue
                for held in hold.resources:
                    for req in wanted:
                        if overlaps(held, req):
                            return Conflict(hold.owner, hold.label, held, req)
        return None

    def acquire(self, owner: str, resources, label: str = "") -> Conflict | None:
        """All-or-nothing: takes every resource or none (returns the conflict). Re-entrant per owner."""
        wanted = {r for r in (normalize(x) for x in resources or []) if r}
        with self._lock:
            conflict = self.conflict_for(wanted, owner=owner)
            if conflict is not None:
                return conflict
            hold = self._holds.get(owner)
            if hold is None:
                hold = self._holds[owner] = _Hold(owner, label or owner)
            elif label:
                hold.label = label
            hold.resources |= wanted
        return None

    def hold(self, owner: str, resources, label: str = "") -> None:
        """Adds resources without a conflict check (the caller checked under `mutex`)."""
        wanted = {r for r in (normalize(x) for x in resources or []) if r}
        with self._lock:
            hold = self._holds.setdefault(owner, _Hold(owner, label or owner))
            hold.resources |= wanted

    def release(self, owner: str) -> None:
        with self._lock:
            self._holds.pop(owner, None)

    def held_by(self, owner: str) -> set[str]:
        with self._lock:
            hold = self._holds.get(owner)
            return set(hold.resources) if hold else set()

    def covers(self, owner: str, resources) -> bool:
        """True if every resource is inside a zone the owner already holds."""
        held = self.held_by(owner)
        for res in (normalize(x) for x in resources or []):
            if not res:
                continue
            if not any(_covers(h, res) for h in held):
                return False
        return True

    def snapshot(self) -> list[dict]:
        with self._lock:
            return [{"owner": h.owner, "label": h.label, "resources": sorted(h.resources), "since": h.since}
                    for h in self._holds.values()]

    def any_held(self) -> bool:
        with self._lock:
            return bool(self._holds)


def same_family(holder: str, owner: str | None) -> bool:
    """'pixie' and 'pixie:active:3' are one family; 'claude:1' and 'claude:12' are not."""
    if owner is None:
        return False
    return holder == owner or holder.startswith(owner + ":")


def _covers(held: str, res: str) -> bool:
    if held == EDITOR:
        return res.split(":", 1)[0] == "asset" or (res.startswith("ue:") and res != BUILD)
    kh, _, rh = held.partition(":")
    kr, _, rr = res.partition(":")
    if kh != kr:
        return False
    if kh in ("file", "asset"):
        return rr == rh or rr.startswith(rh + "/")
    return rh == rr


locks = LockManager()


# ---------------------------------------------------------------------------
# Which resources a tool call touches
# ---------------------------------------------------------------------------

# Tools that change the open level.
_LEVEL_TOOLS = {
    "ue_set_property", "ue_set_component_property", "ue_teleport_actor", "ue_set_actor_label", "ue_attach_actor",
    "ue_spawn_actor", "ue_add_brush", "ue_delete_actor", "ue_duplicate_actor", "ue_save_level", "ue_load_level",
}
# Tools whose target is one asset; value = the argument names that may hold its path.
_ASSET_TOOLS = {
    "ue_delete_asset": ("paths",),
    "ue_set_blueprint_property": ("blueprint_path",),
    "ue_compile_blueprint": ("blueprint_path",),
    "ue_bp_create": ("asset_path",),
    "ue_bp_components": ("blueprint_path",),
    "ue_bp_variables": ("blueprint_path",),
    "ue_bp_functions": ("blueprint_path",),
    "ue_bp_graph_edit": ("blueprint_path",),
    "ue_bp_manage": ("blueprint_path", "new_path"),
    "ue_bp_template": ("blueprint_path",),
    "ue_material_create": ("material_path", "asset_path"),
    "ue_material_edit": ("material_path",),
    "ue_input": ("action_path", "context_path", "blueprint_path", "asset_path"),
    "ue_asset_manage": ("asset_path", "new_path"),
}
# The whole editor: free-form code and undo can touch anything.
_EDITOR_TOOLS = {"execute_unreal_python", "ue_undo"}
_READ_ACTIONS = {"list", "list_interfaces", "plugin_status", "open", "read", "find", "describe", "status",
                 "list_mappings", "find_nodes", "history", "list_templates", "references"}
_BUILD_RE = re.compile(r"(unrealbuildtool|\bubt\b|build\.bat|runuat|msbuild|\bdevenv\b|livecoding|generateprojectfiles)",
                       re.IGNORECASE)


def split_asset_paths(paths) -> list[str]:
    """The deletion tool accepts commas, semicolons and a list of path strings."""
    if isinstance(paths, (tuple, list)):
        paths = ",".join(str(p) for p in paths)
    return [p.strip() for p in str(paths or "").replace(";", ",").split(",") if p.strip()]


def tool_resources(name: str, args: dict | None) -> list[str]:
    """Resources a tool call WRITES to ([] = read-only or not tracked)."""
    args = dict(args or {})
    action = str(args.get("action") or "").strip().lower()
    if action in _READ_ACTIONS:
        return []
    if name == "ue_bp_manage" and action in ("plugin_status", "install_plugin"):
        return []
    if name == "ue_bp_template" and str(args.get("template") or "").strip().lower() in ("", "list", "help"):
        return []
    if name in _EDITOR_TOOLS:
        return [] if action == "history" else [EDITOR]
    if name == "ue_import":
        dest = str(args.get("destination") or "/Game/Pixie/Imported").strip()
        return [asset_key(dest)]
    if name in ("generate_texture", "generate_sound", "generate_image", "blender"):
        dest = str(args.get("import_to") or "").strip()
        return [asset_key(dest)] if dest else []
    if name == "unreal_mcp":
        return [EDITOR] if action == "call" else []
    if name == "ue_save_level" and truthy(args.get("save_all")):
        return [EDITOR]  # saves every modified package, including assets a background task is editing
    if name == "ue_play":
        return [LEVEL]
    if name in _LEVEL_TOOLS:
        return [LEVEL]
    if name == "ue_configure_camera":
        target = str(args.get("target") or "")
        res = [LEVEL]
        if target.startswith("/"):
            res.append(asset_key(target))
        return res
    if name == "ue_delete_asset":
        return list(dict.fromkeys(asset_key(p) for p in split_asset_paths(args.get("paths")))) or [EDITOR]
    if name in _ASSET_TOOLS:
        res = [asset_key(str(args.get(k))) for k in _ASSET_TOOLS[name] if str(args.get(k) or "").strip()]
        return res or [EDITOR]
    if name == "ue_set_material":
        target = str(args.get("target") or args.get("identifier") or "").strip()
        if not target:
            return []
        return [asset_key(target)] if target.startswith("/") else [LEVEL]
    if name == "ue_run_console":
        cmd = str(args.get("command") or "").lower()
        return [BUILD] if "livecoding" in cmd else []
    if name == "manage_file" and action == "write":
        return [file_key(str(args.get("path") or ""))]
    return []


_TRUE_WORDS = ("1", "true", "yes", "y", "on", "да", "так", "ja", "oui", "si", "sí", "是")


def truthy(value) -> bool:
    """Boolean from a tool argument or config value: only a real True/'true'/'1'/'yes' is True.

    Models and MCP clients send flags as strings ('false', '0'): the built-in bool('false') is True,
    which used to create levels and save everything when the user asked for the opposite.
    None, '', 'false', '0', 'no', 'off' and anything unknown are False.
    """
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in _TRUE_WORDS
    return bool(value)


# Older callers (and tests) use the private name.
_truthy = truthy


def terminal_conflict(command: str, owner: str | None = None, manager: LockManager | None = None) -> Conflict | None:
    """A shell command conflicts if it names a locked file/folder or starts a build while the build is locked."""
    mgr = manager or locks
    text = str(command or "")
    low = text.replace("\\", "/").lower()
    for hold in mgr.snapshot():
        if same_family(hold["owner"], owner):
            continue
        for held in hold["resources"]:
            kind, _, rest = held.partition(":")
            if kind == "file" and rest and rest in low:
                return Conflict(hold["owner"], hold["label"], held, "terminal command")
            if held in (BUILD, EDITOR) and _BUILD_RE.search(text):
                return Conflict(hold["owner"], hold["label"], held, "build command")
    return None
