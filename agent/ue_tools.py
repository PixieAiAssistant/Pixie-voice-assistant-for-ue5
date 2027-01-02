"""Extended UE tools: project, assets, Blueprint, camera (API of the UE 5 version selected on the home screen, 5.0-5.8)."""

from __future__ import annotations

import json
import re

from ue_bridge import get_bridge, pie_guarded
import licensing
from resource_locks import truthy, split_asset_paths


GET_PROJECT_CONTEXT_SCRIPT = """
world = _get_editor_world()
try:
    engine_version = unreal.SystemLibrary.get_engine_version()
except Exception:
    engine_version = "unknown"
project_file = unreal.Paths.get_project_file_path()
project_name = unreal.Paths.get_base_filename(project_file) if project_file else ""

project_dir = unreal.SystemLibrary.get_project_directory()
content_dir = unreal.Paths.project_content_dir()

map_path = ""
map_name = ""
les = _les()
if les:
    try:
        level = les.get_current_level()
        if level:
            map_path = level.get_path_name()
            map_name = level.get_name()
    except Exception:
        pass
if not map_name and world:
    map_name = world.get_name()

game_mode_class = ""
default_pawn = ""
if world:
    ws = world.get_world_settings()
    if ws:
        try:
            gm = ws.get_editor_property("default_game_mode")
            if gm:
                game_mode_class = gm.get_path_name()
                gm_cdo = unreal.get_default_object(gm)
                pawn = gm_cdo.get_editor_property("default_pawn_class")
                if pawn:
                    default_pawn = pawn.get_path_name()
        except Exception:
            pass

selected = _eas().get_selected_level_actors()
sel_rows = [{"name": a.get_name(), "label": _safe_label(a)} for a in selected[:8]]

_output({
    "engine_version": engine_version,
    "project_name": project_name,

    "project_file": project_file,
    "project_dir": project_dir,
    "content_dir": content_dir,
    "current_map_name": map_name,
    "current_map_path": map_path,
    "default_game_mode": game_mode_class,
    "default_pawn_class": default_pawn,
    "selected_actors": sel_rows,
    "content_root": "/Game",
})
"""

LIST_ASSETS_SCRIPT = """
_fp = (folder_path or "").strip().replace(chr(92), "/")
# /Engine/..., /PluginName/...: do not rewrite to /Game (/Engine/BasicShapes used to turn into /Game/Engine/...)
folder = _fp.rstrip("/") if _fp.startswith("/") and not _fp.startswith("/Game") else (_normalize_game_path(_fp) or "/Game")
query = query.lower().strip()
class_filter = class_filter.lower().strip()
recursive = recursive
limit = limit

def _pixie_asset_paths(root, deep):
    # All asset paths under a folder. EditorAssetLibrary.list_assets loads packages in some engines and a single
    # broken asset (a template's death animation with an invalid skeleton) aborted the whole listing, so a failure
    # falls back to the asset registry, which never loads packages.
    try:
        return [str(p) for p in (unreal.EditorAssetLibrary.list_assets(root, deep) or [])]
    except Exception:
        pass
    try:
        registry = unreal.AssetRegistryHelpers.get_asset_registry()
        if hasattr(registry, "get_assets_by_path"):
            data = registry.get_assets_by_path(root, deep)
        else:
            data = registry.get_assets(unreal.ARFilter(package_paths=[root], recursive_paths=deep))
        return [str(getattr(d, "package_name", d)) for d in (data or [])]
    except Exception:
        return []


def _pixie_asset_class(path):
    # Class name without loading the asset when the registry knows it (fast, never raises).
    try:
        registry = unreal.AssetRegistryHelpers.get_asset_registry()
        data = registry.get_assets_by_package_name(str(path).split(".")[0], True)
        if data:
            d = data[0]
            acp = getattr(d, "asset_class_path", None)
            if acp is not None and getattr(acp, "asset_name", None) is not None and str(acp.asset_name):
                return str(acp.asset_name)
            if str(getattr(d, "asset_class", "") or ""):
                return str(d.asset_class)
    except Exception:
        pass
    try:
        asset = unreal.EditorAssetLibrary.load_asset(path)
        if asset and asset.get_class():
            return asset.get_class().get_name()
    except Exception:
        pass
    return ""


paths = _pixie_asset_paths(folder, recursive)
rows = []
for path in paths:
    if query and query not in path.lower():
        continue
    cls = _pixie_asset_class(path)
    if class_filter and class_filter not in cls.lower():
        continue
    rows.append({"path": path, "name": path.split("/")[-1], "class": cls})
    if len(rows) >= limit:
        break

_res = {"folder": folder, "count": len(rows), "assets": rows}
if len(rows) >= limit:
    _res["truncated"] = True
    _res["note"] = "limit reached: there may be more assets; count is only how many are listed"
if _pixie_in_pie():
    _res["warning"] = ("Play In Editor is running: asset listing may come back empty or incomplete now. "
                       "Do not conclude assets are missing; stop the game first (ue_play action=stop).")
_output(_res)
"""

FIND_ASSETS_SCRIPT = r"""
query = (query or "").lower().strip()
class_filter = (class_filter or "").lower().strip()
_limit = int(limit)

if not query:
    _output({"error": "query is required"})
else:
    rows = []
    try:
        registry = unreal.AssetRegistryHelpers.get_asset_registry()
        # /Game + the engine's basic shapes (Cube, Sphere, Cylinder, Cone, Plane).
        filter_data = unreal.ARFilter(
            recursive_paths=True,
            package_paths=[unreal.Name("/Game"), unreal.Name("/Engine/BasicShapes")],
        )
        assets = registry.get_assets(filter_data)
        for data in assets:
            name = ""
            pkg = ""
            obj_path = ""
            cls = ""

            if hasattr(data, "asset_name"):
                name = str(data.asset_name).lower()
            if hasattr(data, "package_name"):
                pkg = str(data.package_name).lower()
            if hasattr(data, "object_path"):
                obj_path = str(data.object_path)
            elif hasattr(data, "package_name"):
                obj_path = str(data.package_name)
            # UE 5.1+: the class is in asset_class_path (TopLevelAssetPath); the old asset_class is empty there ("None").
            acp = getattr(data, "asset_class_path", None)
            if acp is not None:
                try:
                    cls = str(acp.asset_name).lower()
                except Exception:
                    cls = ""
            if not cls or cls == "none":
                cls = str(getattr(data, "asset_class", "") or "").lower()

            if query not in name and query not in pkg:
                continue
            if class_filter and class_filter not in cls:
                continue

            if obj_path and "." not in obj_path.split("/")[-1]:
                obj_path = obj_path + "." + str(data.asset_name)
            rows.append({"path": obj_path, "name": str(data.asset_name), "class": cls})
            if len(rows) >= _limit:
                break
    except Exception:
        paths = unreal.EditorAssetLibrary.list_assets("/Game", True)
        for path in paths:
            if query and query not in path.lower():
                continue
            asset = unreal.EditorAssetLibrary.load_asset(path)
            if not asset:
                continue
            cls = ""
            try:
                cls = asset.get_class().get_name() if asset.get_class() else ""
            except Exception:
                cls = ""
            if class_filter and class_filter not in cls.lower():
                continue
            rows.append({"path": path, "name": path.split("/")[-1], "class": cls})
            if len(rows) >= _limit:
                break

    _res = {"query": query, "count": len(rows), "assets": rows}
    if len(rows) >= _limit:
        _res["truncated"] = True
        _res["note"] = "limit reached: there may be more matches; count is only how many are listed"
    _output(_res)
"""

LIST_ACTOR_COMPONENTS_SCRIPT = r"""
_amb = _pixie_ambiguous(identifier)
actor = None if _amb else _find_actor(identifier)
if _amb:
    _output(_pixie_ambiguous_error(identifier, _amb))
elif not actor:
    _err = _pixie_not_found(identifier)
    if _pixie_in_pie():
        _err["error"] = PIXIE_PIE_ERROR
    _output(_err)
else:
    rows = [_component_snapshot(comp, display) for comp, display in _list_components(actor)]
    bp_path = _resolve_blueprint_path(actor)
    _output({
        "actor": actor.get_name(),
        "label": _safe_label(actor),
        "class": actor.get_class().get_name(),
        "blueprint_path": bp_path,
        "components": rows,
        "hint": "To edit the camera use ue_configure_camera with apply_to=both",
    })
"""

GET_BLUEPRINT_INFO_SCRIPT = r"""
bp = _load_blueprint(blueprint_path)
if not bp:
    _output({"error": "Blueprint not found", "path": blueprint_path})
else:
    rows = []
    cdo = _get_blueprint_cdo(bp)
    if cdo:
        for comp, display in _list_components(cdo, blueprint=bp):
            snap = _component_snapshot(comp, display)
            snap["source"] = "blueprint_cdo"
            rows.append(snap)

    class_props = {}
    if cdo:
        for prop in (class_properties or []):
            try:
                class_props[prop] = _serialize(cdo.get_editor_property(prop))
            except Exception as exc:
                class_props[prop] = f"<error: {exc}>"

    parent_cls = ""
    try:
        p = bp.get_blueprint_parent_class()
        if p:
            parent_cls = p.get_name()
    except Exception:
        parent_cls = "(unavailable)"

    _output({
        "path": _normalize_game_path(blueprint_path),
        "name": bp.get_name(),
        "parent_class": parent_cls,
        "components": rows,
        "class_default_properties": class_props,
        "note": "SCS nodes not accessible via Python in this build; using CDO components",
    })
"""

SET_BLUEPRINT_PROPERTY_SCRIPT = r"""
bp = _load_blueprint(blueprint_path)
if not bp:
    _output({"error": "Blueprint not found", "path": blueprint_path})
else:
    _component_name = (component_name or "").strip()
    _property_name = (property_name or "").strip()
    target = None
    matched = None

    if _component_name:
        cdo = _get_blueprint_cdo(bp)
        if cdo:
            comp, display = _find_component(cdo, _component_name)
            if comp:
                target = comp
                matched = display
    else:
        target = _get_blueprint_cdo(bp)
        matched = "ClassDefaults"

    if not target:
        _cdo = _get_blueprint_cdo(bp)
        _output(_pixie_component_error(_cdo, _component_name) if _cdo is not None and _component_name
                else {"error": "Component or ClassDefaults not found", "component_name": component_name})
    else:
        prop = _property_name if _property_name else ""
        values_json = json.dumps({prop: _parse_value(value)}, ensure_ascii=False)
        used_toolset = _toolset_set_properties(target, values_json)
        if not used_toolset:
            new_val = _apply_property(target, prop, value)
        else:
            new_val = _pixie_read_prop(target, prop)
        _compile_and_save_blueprint(bp)
        _output({
            "blueprint": bp.get_name(),
            "target": matched,
            "property": _property_name,
            "value": _serialize(new_val),
            "saved": True,
        })
"""

CONFIGURE_CAMERA_SCRIPT = r"""
target = (target or "").strip()
mode = (mode or "").strip().lower() or "custom"
apply_to = (apply_to or "").strip().lower() or "both"
_arm_length = arm_length
_camera_pitch = camera_pitch
_camera_yaw = camera_yaw

if mode == "fix_horizon" and _camera_pitch is None:
    _camera_pitch = 0.0

result = {"target": target, "mode": mode, "apply_to": apply_to, "changes": []}
errors = []
is_asset = target.startswith("/Game") or target.startswith("Game/")

if apply_to in ("instance", "both") and not is_asset:
    actor = _find_actor(target)
    if actor:
        result["actor"] = actor.get_name()
        result["blueprint_path"] = _resolve_blueprint_path(actor)
        result["changes"].extend(_configure_camera_on_owner(actor, mode, _arm_length, _camera_pitch, _camera_yaw))
        try:
            actor.modify()
        except Exception:
            pass
    else:
        errors.append(f"Actor '{target}' not found in the level")

bp_path = _normalize_game_path(target) if is_asset else _resolve_blueprint_path_from_target(target)
if apply_to in ("blueprint", "both") and bp_path:
    bp = _load_blueprint(bp_path)
    if bp:
        bp_changes, bp_err = _configure_blueprint_camera(bp, mode, _arm_length, _camera_pitch, _camera_yaw)
        result["blueprint_path"] = bp_path
        result["changes"].extend(bp_changes)
        if bp_err:
            errors.append(bp_err)
    else:
        errors.append(f"Blueprint not found: {bp_path}")

if mode == "fix_horizon":
    result["note"] = "fix_horizon: camera pitch=0 (horizon)"

if errors:
    result["errors"] = errors
if not result["changes"] and errors:
    result["error"] = "; ".join(errors)

_output(result)
"""

COMPILE_BLUEPRINT_SCRIPT = r"""
bp = _load_blueprint(blueprint_path)
if not bp:
    _output({"error": "Blueprint not found", "path": blueprint_path})
else:
    _pixie = getattr(unreal, "PixieBlueprintLibrary", None)
    if _pixie is not None:
        # PixieBridge returns the real compiler log (errors/warnings with nodes).
        _res = json.loads(_pixie.execute(json.dumps({"cmd": "compile", "blueprint": blueprint_path})))
        _comp = _res.get("compile") or {}
        unreal.EditorAssetLibrary.save_asset(_normalize_game_path(blueprint_path).split(".")[0], only_if_is_dirty=False)
        _output({"compiled": not _comp.get("errors"), "path": _normalize_game_path(blueprint_path),
                 "name": bp.get_name(), "compile": _comp})
    else:
        _compile_and_save_blueprint(bp)
        _output({"compiled": True, "path": _normalize_game_path(blueprint_path), "name": bp.get_name()})
"""

OPEN_ASSET_SCRIPT = r"""
path = _normalize_game_path(asset_path)
if not path:
    _output({"error": "asset_path is empty"})
else:
    asset = _load_asset(path)
    if asset is None:
        _output({"error": f"Asset not loaded: {path}"})
    else:
        opened = False
        note = ""
        try:
            if hasattr(unreal, "AssetEditorSubsystem"):
                aes = unreal.get_editor_subsystem(unreal.AssetEditorSubsystem)
                if aes and hasattr(aes, "open_editor_for_assets"):
                    aes.open_editor_for_assets([asset])
                    opened = True
        except Exception as exc:
            note = f"AssetEditorSubsystem: {exc}"
        if not opened:
            try:
                if hasattr(unreal.EditorAssetLibrary, "open_editor_for_assets"):
                    unreal.EditorAssetLibrary.open_editor_for_assets([asset])
                    opened = True
            except Exception as exc:
                note = (note + "; " if note else "") + f"EditorAssetLibrary: {exc}"
        _output({
            "opened": opened,
            "loaded": True,
            "path": path,
            "note": note or ("opened in editor" if opened else "asset loaded; open Content Browser manually if editor did not open"),
        })
"""

RUN_CONSOLE_SCRIPT = """
world = _get_active_world()
cmd = command.strip()
if not cmd:
    _output({"error": "command is empty"})
else:
    if not world:
        _output({"error": "World not found. Make sure UE is running and Remote Execution is available."})
    elif cmd.lower().strip().startswith(("open", "changelevel", "servertravel", "map", "travel", "quit", "exit", "restart", "stat")):
        _output({"error": "This console command is too dangerous for ue_run_console. Use the safe ue_* tools."})
    else:
        try:
            unreal.SystemLibrary.execute_console_command(world, cmd)
            _output({"executed": cmd, "world": world.get_name()})
        except Exception as exc:
            _output({"error": f"Command failed: {exc}"})
"""

SET_COMPONENT_PROPERTY_SCRIPT = r"""
_actor_ident, _comp_hint = _split_actor_identifier(identifier)
_comp_name = (component_name or "").strip() or _comp_hint
actor = _find_actor(_actor_ident)
if not actor:
    _output(_pixie_not_found(identifier))
else:
    _cls_name = (component_class or "").strip()
    cls = getattr(unreal, _cls_name, None) if _cls_name else None
    target, display = _find_component(actor, _comp_name, cls)
    if not target:
        _err = _pixie_component_error(actor, _comp_name or _cls_name or "")
        _err.update({"identifier": identifier, "component_class": component_class})
        _output(_err)
    else:
        prop = _normalize_prop_name((property_name or "").strip())
        values_json = json.dumps({prop: _parse_value(value)}, ensure_ascii=False)
        if not _toolset_set_properties(target, values_json):
            new_val = _apply_property(target, prop, value)
        else:
            new_val = _pixie_read_prop(target, prop)
        _output({
            "actor": actor.get_name(),
            "component": display,
            "class": target.get_class().get_name(),
            "property": prop,
            "value": _serialize(new_val),
        })
"""

INSPECT_OBJECT_SCRIPT = r"""
target = (target or "").strip()
_properties = [p.strip() for p in (properties or "").split(",") if p.strip()]
_component_name = (component_name or "").strip()
_actor_ident, _comp_hint = _split_actor_identifier(target)
if not _component_name and _comp_hint:
    _component_name = _comp_hint

if target.startswith("/Game") or target.startswith("Game/"):
    asset = _load_asset(target)
    if not asset:
        _output({"error": "Asset not found", "target": target})
    else:
        obj = asset
        if isinstance(asset, unreal.Blueprint):
            obj = _get_blueprint_cdo(asset) or asset
        if _component_name and isinstance(obj, unreal.Actor):
            comp, display = _find_component(obj, _component_name)
            if comp:
                obj = comp
        rows = _toolset_get_properties(obj, _properties)
        _output({"type": "asset", "path": _normalize_game_path(target), "properties": rows})
else:
    _ident = _actor_ident or target
    _amb = _pixie_ambiguous(_ident)
    actor = None if _amb else _find_actor(_ident)
    if _amb:
        _output(_pixie_ambiguous_error(_ident, _amb))
    elif not actor:
        _output({"error": PIXIE_PIE_ERROR if _pixie_in_pie() else "Object not found", "target": target})
    else:
        obj = actor
        comp_display = None
        _routed = {}
        _comp_missing = None
        if _component_name:
            comp, comp_display = _find_component(actor, _component_name)
            if comp:
                obj = comp
            else:
                _comp_missing = _pixie_component_error(actor, _component_name)
        if _comp_missing:
            _output(_comp_missing)
        else:
            if obj is actor:
                # Mesh, scale, material, collision live on the components: read them there instead of
                # answering "no property" for the actor (5.7 run: RelativeScale3D/StaticMesh on actors).
                rows, _routed = _pixie_read_with_components(actor, _properties)
            else:
                rows = _toolset_get_properties(obj, _properties)
            _res = {
                "type": "actor",
                "name": actor.get_name(),
                "blueprint_path": _resolve_blueprint_path(actor),
                "component": comp_display,
                "properties": rows,
            }
            if _routed:
                _res["read_on_components"] = _routed
            _output(_res)
"""


# Placement next to another actor by its real bounds (the model guessed heights from coordinates and spawned
# "above" objects inside them). Directions left/right/front/behind follow the editor camera, like the user sees it.
PLACE_HELPER = r"""
def _pixie_target(ident):
    ident = (ident or "").strip()
    if not ident:
        return None
    if _pixie_is_selection_word(ident):
        _sel = list(_eas().get_selected_level_actors())
        return _sel[0] if _sel else None
    return _find_actor(ident)

def _pixie_view_axes():
    import math
    _yaw = 0.0
    try:
        _info = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_level_viewport_camera_info()
        if _info and _info[1] is not None:
            _yaw = float(_info[1].yaw)
    except Exception:
        pass
    _r = math.radians(_yaw)
    _fwd = (math.cos(_r), math.sin(_r))
    return _fwd, (-_fwd[1], _fwd[0])

def _pixie_placed_location(actor, target, placement, gap):
    _to, _te = _pixie_actor_bounds(target)
    _ao, _ae = _pixie_actor_bounds(actor)
    _loc = actor.get_actor_location()
    _off = (_ao.x - _loc.x, _ao.y - _loc.y, _ao.z - _loc.z)
    _p = (placement or "above").strip().lower()
    _cx, _cy = _to.x, _to.y
    if _p in ("above", "on_top", "on", "top", "над", "сверху"):
        _cz = _to.z + _te.z + _ae.z + gap
    elif _p in ("below", "under", "под", "снизу"):
        _cz = _to.z - _te.z - _ae.z - gap
    else:
        _fwd, _right = _pixie_view_axes()
        _d = {"front": (-_fwd[0], -_fwd[1]), "in_front": (-_fwd[0], -_fwd[1]), "behind": _fwd, "back": _fwd,
              "right": _right, "left": (-_right[0], -_right[1])}.get(_p)
        if _d is None:
            return None
        _reach = abs(_d[0]) * (_te.x + _ae.x) + abs(_d[1]) * (_te.y + _ae.y) + gap
        _cx, _cy = _to.x + _d[0] * _reach, _to.y + _d[1] * _reach
        # Beside the target: stand on the surface under the NEW spot at/below the target's bottom (floor, table,
        # shelf), not on the target's own bottom height: a cube beside a floating/raised actor drifted off the floor
        # (A4, D3, B13: tables +25 cm, a door +90 cm, a cube half-buried in the floor).
        _ref_bottom = _to.z - _te.z
        _support = _pixie_support_surface(actor, _cx, _cy, _ref_bottom + 1.0)
        _base = _support if _support is not None else _ref_bottom
        _cz = _base + _ae.z
    return unreal.Vector(_cx - _off[0], _cy - _off[1], _cz - _off[2])

def _pixie_explicit_z(placed, placement, loc):
    # Beside a target the height came from the floor under the new spot, and a z the user asked for («рядом, но на
    # высоте 300») was silently dropped (UE 5.5 run A3.4, reproduced: z stayed 50). A given z that is HIGHER than the
    # floor height wins: the actor floats there on purpose. Lower ones would sink it into the floor: ignored.
    _p = (placement or "above").strip().lower()
    if placed is None or not loc or len(loc) < 3 or _p in ("above", "on_top", "on", "top", "над", "сверху",
                                                          "below", "under", "под", "снизу"):
        return placed, None
    try:
        _z = float(loc[2])
    except (TypeError, ValueError):
        return placed, None
    if _z <= placed.z + 0.5:
        return placed, None
    return (unreal.Vector(placed.x, placed.y, _z),
            f"z={_z:g} from location was kept (the floor beside the target is at z={placed.z:g}): it hangs in the air "
            "there on purpose")

def _pixie_unique_label(actor, wanted):
    # (label, renamed_from): keeps labels unique so a later call by label never hits an ambiguity (Floor vs Floor).
    wanted = str(wanted or "").strip()
    if not wanted:
        return "", None
    taken = set()
    self_name = ""
    try:
        self_name = actor.get_name()
    except Exception:
        pass
    try:
        for other in _eas().get_all_level_actors():
            if other is actor or (self_name and other.get_name() == self_name):
                continue
            try:
                taken.add(str(_safe_label(other)).lower())
                taken.add(str(other.get_name()).lower())
            except Exception:
                pass
    except Exception:
        return wanted, None
    if wanted.lower() not in taken:
        return wanted, None
    i = 1
    while True:
        cand = f"{wanted} ({i})"
        if cand.lower() not in taken:
            return cand, wanted
        i += 1
"""

SPAWN_ACTOR_SCRIPT = r"""
_class_path = (class_path or "").strip()
if not _class_path:
    _output({"error": "class_path is required, e.g. StaticMeshActor, PointLight, /Game/Blueprints/BP_Enemy"})
else:
    _BASIC = {"cube": "Cube", "box": "Cube", "куб": "Cube", "sphere": "Sphere", "сфера": "Sphere", "шар": "Sphere",
              "cylinder": "Cylinder", "цилиндр": "Cylinder", "cone": "Cone", "конус": "Cone",
              "plane": "Plane", "плоскость": "Plane"}
    actor_class = None
    mesh = None   # StaticMesh/SkeletalMesh asset: place a mesh actor with this mesh

    def _from_asset(path):
        # "…/BP_Hero.BP_Hero_C" is a Blueprint class path: load the asset itself without _C.
        obj_path = path[:-2] if path.endswith("_C") else path
        asset = _pixie_load(obj_path)
        if asset is None and path.endswith("_C"):
            try:
                return unreal.load_class(None, path), None
            except Exception:
                return None, None
        if isinstance(asset, unreal.Blueprint):
            return asset.generated_class(), None
        if isinstance(asset, (unreal.StaticMesh, unreal.SkeletalMesh)):
            return None, asset
        if isinstance(asset, unreal.Class):
            return asset, None
        return None, None

    key = _class_path.lower().strip()
    _HUMAN = {"human", "person", "man", "woman", "npc", "mannequin", "manny", "quinn", "humanoid", "человек",
              "человечек", "персонаж", "манекен", "нпс", "нпц"}
    if key in _HUMAN:
        # A placed figure: the third-person character (animated in Play) or the mannequin mesh. Never the
        # FirstPerson character: in the editor it shows its first-person and third-person bodies overlapped.
        _reg = unreal.AssetRegistryHelpers.get_asset_registry()
        _found = {}
        for _d in _reg.get_assets(unreal.ARFilter(package_paths=["/Game"], recursive_paths=True)):
            _found.setdefault(str(_d.asset_name).lower(), str(_d.package_name) + "." + str(_d.asset_name))
        for _want in ("bp_thirdpersoncharacter", "skm_manny_simple", "skm_manny", "skm_quinn_simple", "skm_quinn"):
            if _want in _found:
                actor_class, mesh = _from_asset(_found[_want])
                if actor_class or mesh:
                    break
    elif key in _BASIC:
        mesh = _pixie_load(f"/Engine/BasicShapes/{_BASIC[key]}.{_BASIC[key]}")
    elif _class_path.startswith("/Script/") or (not _class_path.startswith("/") and "." in _class_path and "/" not in _class_path):
        # /Script/Engine.PointLight, Engine.PointLight → PointLight
        actor_class = getattr(unreal, _class_path.rsplit(".", 1)[-1], None)
    elif _class_path.startswith("/") or _class_path.startswith("Game/"):
        _path = _class_path if _class_path.startswith("/") else "/" + _class_path
        actor_class, mesh = _from_asset(_path)
    else:
        actor_class = getattr(unreal, _class_path, None)
        if actor_class is None:
            # Short name of a Blueprint from the project: "BP_FirstPersonCharacter".
            _reg = unreal.AssetRegistryHelpers.get_asset_registry()
            _want = _class_path[:-2] if _class_path.endswith("_C") else _class_path
            for _d in _reg.get_assets(unreal.ARFilter(package_paths=["/Game"], recursive_paths=True)):
                if str(_d.asset_name).lower() == _want.lower():
                    actor_class, mesh = _from_asset(str(_d.package_name) + "." + str(_d.asset_name))
                    if actor_class or mesh:
                        break
    if mesh is not None:
        actor_class = unreal.SkeletalMeshActor if isinstance(mesh, unreal.SkeletalMesh) else unreal.StaticMeshActor

    _rel_amb = _pixie_ambiguous(relative_to) if relative_to else []
    _target = None if _rel_amb else (_pixie_target(relative_to) if relative_to else None)
    if relative_to and _rel_amb:
        _err = _pixie_ambiguous_error(relative_to, _rel_amb)
        _err["error"] += " Nothing was spawned."
        _output(_err)
    elif relative_to and _target is None:
        _err = _pixie_not_found(relative_to, "Reference actor")
        _err["error"] += (" Nothing was spawned. 'selection' = the actor selected in the editor (select one first), or "
                          "give its name/label from ue_list_actors.")
        _output(_err)
    elif not actor_class:
        _output({"error": f"Class/Blueprint not found: {_class_path}. Find the exact path with ue_find_assets "
                          "(a project Blueprint is /Game/.../BP_Name), an engine class is a short name (PointLight), "
                          "basic shapes are cube/sphere/cylinder/cone/plane."})
    elif (location and _pixie_vec3(location) is None) or (rotation and _pixie_vec3(rotation, "rotator") is None):
        _output({"error": f"Could not read location={location!r} / rotation={rotation!r}: give [x, y, z] in cm and "
                          "[pitch, yaw, roll] in degrees. Nothing was spawned."})
    else:
        loc = _pixie_vec3(location) if location else None
        rot = _pixie_vec3(rotation, "rotator") if rotation else None
        new_loc = unreal.Vector(*loc) if loc else unreal.Vector(0.0, 0.0, 0.0)
        # [pitch, yaw, roll] (positionally unreal.Rotator is roll, pitch, yaw)
        new_rot = unreal.Rotator(pitch=rot[0], yaw=rot[1], roll=rot[2]) if rot else unreal.Rotator(0.0, 0.0, 0.0)
        subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        actor = subsystem.spawn_actor_from_class(actor_class, new_loc, new_rot)
        if not actor:
            _output({"error": PIXIE_PIE_ERROR if _pixie_in_pie() else f"Could not spawn an actor of class {_class_path}"})
        else:
            if mesh is not None:
                _mc = actor.get_component_by_class(unreal.SkeletalMeshComponent if isinstance(mesh, unreal.SkeletalMesh) else unreal.StaticMeshComponent)
                if _mc is not None:
                    _mc.modify()
                    if isinstance(mesh, unreal.SkeletalMesh):
                        _pixie_set_skel_mesh(_mc, mesh)
                    else:
                        _mc.set_static_mesh(mesh)
            _label_to_set = label.strip() if label else ""
            if not _label_to_set and mesh is not None:
                _label_to_set = mesh.get_name()
            _final_label = ""
            _label_adjusted_from = None
            if _label_to_set:
                _final_label, _label_adjusted_from = _pixie_unique_label(actor, _label_to_set)
                try:
                    actor.set_actor_label(_final_label)
                except Exception:
                    pass
            _pixie_mark_created(actor)
            _result = {"spawned": True}
            if _label_adjusted_from:
                _result["label_adjusted_from"] = _label_adjusted_from
                _result["label_note"] = (f"a label '{_label_adjusted_from}' already existed, so the new actor is "
                                         f"'{_final_label}' — use '{_final_label}' in every follow-up call "
                                         f"(ue_set_property / ue_teleport_actor / ue_delete_actor); '{_label_adjusted_from}' "
                                         f"is the pre-existing actor (leave it alone unless the user meant it)")
            if _target is not None:
                _placed = _pixie_placed_location(actor, _target, placement, float(gap))
                _placed, _z_note = _pixie_explicit_z(_placed, placement, loc)
                if _z_note:
                    _result["z_note"] = _z_note
                if _placed is not None:
                    actor.set_actor_location(_placed, False, True)
                    new_loc = _placed
                    _result["placed"] = f"{placement or 'above'} {_safe_label(_target)} (by its bounds)"
                    if (placement or "above").strip().lower() not in ("below", "under", "под", "снизу"):
                        # Beside the target may still be inside ANOTHER solid (the Third Person block).
                        _b_loc, _b_info = _pixie_snap_to_surface(actor)
                        if _b_loc is not None and _b_info and _b_info.get("was_inside"):
                            actor.set_actor_location(_b_loc, False, True)
                            new_loc = _b_loc
                            _result["snapped_to_surface"] = _b_info
                            _result["floor_note"] = (f"that spot was INSIDE the solid «{_b_info['was_inside']}», so the "
                                                     f"actor was put ON its top at z={_b_info['surface_z']:g}. Tell "
                                                     "the user; for the open floor pick another side.")
                else:
                    _result["placement_error"] = "placement must be above, below, left, right, front or behind"
            else:
                _snap_loc, _snap_info = _pixie_snap_to_surface(actor)
                if _snap_loc is not None:
                    try:
                        actor.modify()
                    except Exception:
                        pass
                    actor.set_actor_location(_snap_loc, False, True)
                    new_loc = _snap_loc
                    _result["snapped_to_surface"] = _snap_info
                    if _snap_info.get("was_inside"):
                        _result["floor_note"] = (f"the given spot was INSIDE the solid «{_snap_info['was_inside']}» (it "
                                                 "would have been invisible), so the actor was put ON its top at z="
                                                 f"{_snap_info['surface_z']:g} (lifted {_snap_info['lifted_by']:g} cm). "
                                                 "Tell the user where it stands; for the open floor pick another spot.")
                    else:
                        _result["floor_note"] = (f"location is the actor CENTRE: it straddled a surface, so it was lifted by "
                                                 f"{_snap_info['lifted_by']:g} cm to stand on z={_snap_info['surface_z']:g}")
                elif _snap_info:
                    _result["snap_skipped"] = _snap_info
                    _result["warning"] = ("Floor check skipped: " + _snap_info.get("refused", "no surface found") +
                                          ". The actor was left at the given location — tell the user if it is not "
                                          "standing where they wanted or move it with ue_teleport_actor.")
            try:
                # Two identical actors in one spot look like one, and the model reported «a character» while two
                # stood there (UE 5.5 run A2.1: a second spawn after a set_property in between was not deduped).
                _here = actor.get_actor_location()
                _twins = []
                for _o in _eas().get_all_level_actors():
                    if _o is actor or _o.get_class() != actor.get_class():
                        continue
                    _ol = _o.get_actor_location()
                    if abs(_ol.x - _here.x) < 1.0 and abs(_ol.y - _here.y) < 1.0 and abs(_ol.z - _here.z) < 1.0:
                        _twins.append(_safe_label(_o) or _o.get_name())
                if _twins:
                    _result["warning_overlap"] = ("an actor of the same class already stands EXACTLY here: " + ", ".join(_twins[:3])
                                                  + ". If the user wanted one, delete this new one (or move it apart); "
                                                  "otherwise say there are now two in the same spot.")
            except Exception:
                pass
            try:
                _skel = list(actor.get_components_by_class(unreal.SkeletalMeshComponent))
                if len(_skel) > 1 and any(c.get_editor_property("only_owner_see") for c in _skel):
                    _result["note"] = ("First-person character: in the editor its first-person and third-person bodies "
                                       "overlap (in Play it is one body). For a human/NPC figure spawn class_path=human.")
                if _skel and all(_pixie_skel_mesh(c) is None for c in _skel):
                    _result["warning"] = ("The spawned actor has NO skeletal mesh, so it is INVISIBLE in the level. "
                                          "Assign one first: ue_set_blueprint_property(component_name='CharacterMesh0', "
                                          "property_name='skeletal_mesh_asset', value='/Game/.../SKM_Name'), or create the "
                                          "Character with ue_bp_create (it gets the default character mesh automatically).")
                elif not _skel:
                    _static = list(actor.get_components_by_class(unreal.StaticMeshComponent))
                    if _static and all(c.get_editor_property("static_mesh") is None for c in _static):
                        _result["warning"] = ("The spawned actor has NO mesh, so it is INVISIBLE in the level. Pass a "
                                              "mesh asset or a basic shape (cube/sphere/...) instead of an empty "
                                              "StaticMeshActor/Blueprint, or set its mesh in the Blueprint first.")
                    elif not _static:
                        _lights = []
                        try:
                            _lights = list(actor.get_components_by_class(unreal.LightComponent))
                        except Exception:
                            _lights = []
                        if not _lights and str(actor.get_class().get_name()).endswith("_C"):
                            _result["warning"] = ("The spawned Blueprint actor has NO mesh component, so it is "
                                                  "INVISIBLE in the level (nothing to see there). Add a "
                                                  "StaticMeshComponent (ue_bp_components action=add "
                                                  "component_class=StaticMeshComponent) AND give it a mesh: "
                                                  "ue_set_blueprint_property(blueprint_path=..., component_name=<name>, "
                                                  "property_name='StaticMesh', value='/Engine/BasicShapes/Cube.Cube') "
                                                  "— a component without a StaticMesh stays invisible; then spawn again.")
            except Exception:
                pass
            try:
                _has_light = bool(list(actor.get_components_by_class(unreal.LightComponent)))
            except Exception:
                _has_light = False
            if _has_light and "INVISIBLE" in str(_result.get("warning", "")):
                # A lamp Blueprint is seen by its light, a mesh is optional (UE 5.9 run B1.10: a false «invisible»).
                _result.pop("warning", None)
            if _has_light and not _pixie_has_solid_mesh(actor):
                _lb = _pixie_buried_in(actor)
                if _lb is not None:
                    _result["visibility_warning"] = ("this light is INSIDE the solid «%s» (its top is z=%g): it lights "
                                                     "nothing there. Move it (ue_teleport_actor) to a free spot or above "
                                                     "that object." % (_lb[0], round(_lb[1], 2)))
            elif _pixie_has_solid_mesh(actor):
                _orient = _pixie_orientation(actor)
                if _orient and rot:
                    _result["orientation"] = _orient
            _bottom = _pixie_bottom_z(actor)
            _result.update({
                "mesh": mesh.get_path_name() if mesh is not None else None,
                "name": actor.get_name(),
                "label": _safe_label(actor),
                "class": actor.get_class().get_name(),
                "location": [round(new_loc.x, 2), round(new_loc.y, 2), round(new_loc.z, 2)],
            })
            if _bottom is not None:
                _result["bottom_z"] = _bottom
            _output(_result)
"""

DELETE_ACTOR_SCRIPT = r"""
_all_created = bool(globals().get("all_created"))
_selection = (not _all_created) and _pixie_is_selection_word(identifier)
_amb = None if (_all_created or _selection) else _pixie_ambiguous(identifier)
actor = None if (_amb or _all_created or _selection) else _find_actor(identifier)
if _selection:
    # 'удали выделенное' deletes exactly what the user selected (all of it), never a guessed name.
    _sel = _pixie_selected_actors()
    if not _sel:
        _output(_pixie_not_found(identifier))
    else:
        subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        _gone, _failed = [], []
        for a in _sel:
            _lbl = _safe_label(a) or a.get_name()
            (_gone if subsystem.destroy_actor(a) else _failed).append(_lbl)
        _res = {"deleted": bool(_gone), "deleted_count": len(_gone), "deleted_labels": _gone,
                "note": "deleted the actors selected in the editor"}
        if _failed:
            _res["error"] = "Unreal refused to delete: " + ", ".join(_failed)
        _output(_res)
elif _all_created:
    subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    _mine = [a for a in subsystem.get_all_level_actors() if _pixie_created_here(a)]
    _gone, _failed = [], []
    for a in _mine:
        _lbl = _safe_label(a) or a.get_name()
        (_gone if subsystem.destroy_actor(a) else _failed).append(_lbl)
    _left = [_safe_label(a) or a.get_name() for a in subsystem.get_all_level_actors() if _pixie_created_here(a)]
    _res = {"deleted_count": len(_gone), "deleted": _gone, "left_created_by_pixie": _left,
            "note": "every actor Pixie created since it was started (also the first ones); actors of the level "
                    "itself and the user's own were not touched"}
    if _failed:
        _res["error"] = "Unreal refused to delete: " + ", ".join(_failed)
    elif not _gone:
        _res["note"] = "Pixie has not created any actor on this level since it was started: nothing to delete"
    _output(_res)
elif _amb:
    _output(_pixie_ambiguous_error(identifier, _amb))
elif not actor:
    _output(_pixie_not_found(identifier))
else:
    name = actor.get_name()
    label = _safe_label(actor)
    subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    ok = subsystem.destroy_actor(actor)
    if ok:
        _output({"deleted": True, "name": name, "label": label})
    else:
        _output({"error": f"Unreal refused to delete {label or name} (it may be locked or part of a level instance)",
                 "name": name, "label": label})
"""

DUPLICATE_ACTOR_SCRIPT = r"""
# Copies one actor, several (comma list) or the editor selection ('selection'), `count` times each, with the offset
# applied per copy (copy k at k*offset) and an optional rotation. The UE 5.8 live test: "copy the selected cylinders"
# was answered "I have to do it one by one and cannot rotate them". visual_only=true copies only the LOOK (meshes and
# materials as a plain StaticMeshActor), without the Blueprint logic and variables of the source.
def _vec3(raw, default=None):
    vals = _pixie_vec3(raw, "vector") if raw not in (None, "") else None
    return [float(v) for v in vals] if vals is not None else default

_ident = (identifier or "").strip()
_count = max(1, min(50, int(float(count or 1))))
_off = _vec3(offset, [100.0, 0.0, 0.0])
_rot_abs = _pixie_vec3(rotation, "rotator") if rotation not in (None, "") else None
_rot_by = _pixie_vec3(rotate_by, "rotator") if rotate_by not in (None, "") else None
_visual = bool(visual_only)

_sources, _missing, _amb_err = [], [], None
if _pixie_is_selection_word(_ident):
    _sources = _pixie_selected_actors()
    if not _sources:
        _amb_err = _pixie_not_found(_ident)
else:
    for _part in [p.strip() for p in _ident.split(",") if p.strip()]:
        _amb = _pixie_ambiguous(_part)
        if _amb:
            _amb_err = _pixie_ambiguous_error(_part, _amb)
            break
        _a = _find_actor(_part)
        if _a is None:
            _missing.append(_part)
        elif _a not in _sources:
            _sources.append(_a)

def _visual_copy(src, delta):
    # A plain StaticMeshActor per mesh component of the source, at the component's world transform + delta.
    made = []
    for comp in src.get_components_by_class(unreal.StaticMeshComponent):
        mesh = comp.get_editor_property("static_mesh")
        if mesh is None:
            continue
        xf = comp.get_world_transform()
        loc = xf.translation + delta
        new = _eas().spawn_actor_from_class(unreal.StaticMeshActor, loc, xf.rotation.rotator())
        if new is None:
            continue
        smc = new.static_mesh_component
        smc.set_editor_property("mobility", unreal.ComponentMobility.MOVABLE)
        smc.set_static_mesh(mesh)
        new.set_actor_scale3d(xf.scale3d)
        for i in range(comp.get_num_materials()):
            mat = comp.get_material(i)
            if mat is not None:
                smc.set_material(i, mat)
        made.append(new)
    return made

if _amb_err:
    _output(_amb_err)
elif not _sources:
    _output(_pixie_not_found(_ident))
else:
    _rows, _failed = [], []
    for src in _sources:
        for k in range(1, _count + 1):
            delta = unreal.Vector(_off[0] * k, _off[1] * k, _off[2] * k)
            if _visual:
                copies = _visual_copy(src, delta)
                if not copies:
                    _failed.append((_safe_label(src) or src.get_name()) + ": it has no static mesh to copy the look of")
                    break
            else:
                dup = _eas().duplicate_actor(src, None, delta)
                copies = [dup] if dup else []
                if not copies:
                    _failed.append(_safe_label(src) or src.get_name())
                    continue
            for dup in copies:
                _pixie_mark_created(dup)
                if _rot_abs is not None:
                    dup.set_actor_rotation(unreal.Rotator(pitch=float(_rot_abs[0]), yaw=float(_rot_abs[1]),
                                                          roll=float(_rot_abs[2])), False)
                if _rot_by is not None:
                    _r = dup.get_actor_rotation()
                    dup.set_actor_rotation(unreal.Rotator(pitch=_r.pitch + float(_rot_by[0]), yaw=_r.yaw + float(_rot_by[1]),
                                                          roll=_r.roll + float(_rot_by[2])), False)
                if label:
                    try:
                        dup.set_actor_label(label if (_count == 1 and len(_sources) == 1 and len(copies) == 1)
                                            else "%s_%d" % (label, len(_rows) + 1))
                    except Exception:
                        pass
                loc = dup.get_actor_location()
                rot = dup.get_actor_rotation()
                _rows.append({"source": _safe_label(src) or src.get_name(), "name": dup.get_name(),
                              "label": _safe_label(dup), "class": dup.get_class().get_name(),
                              "location": [round(loc.x, 2), round(loc.y, 2), round(loc.z, 2)],
                              "rotation": [round(rot.pitch, 2), round(rot.yaw, 2), round(rot.roll, 2)]})
    _res = {"duplicated": len(_rows), "copies": _rows}
    if _visual:
        _res["note"] = ("visual_only: plain StaticMeshActor copies of the look; no Blueprint logic, variables or "
                        "collision events of the source were copied")
    else:
        _res["note"] = "full copies: the same class, components, variables and logic as the source"
    if _missing:
        _res["not_found"] = _missing
    if _failed:
        _res["error"] = "not copied: " + "; ".join(_failed)
    if not _rows:
        _res["error"] = _res.get("error") or "nothing was copied"
    _output(_res)
"""

# Deleting assets through the editor (UE 5.7 run D-02/D-07: Pixie had no way to delete a Blueprint, so the model
# deleted the .uasset file on disk behind the editor's back, or pointed manage_file at C:\Game\...). EditorAssetLibrary
# exists with the same calls on 5.0-5.8; find_package_referencers_for_asset too.
DELETE_ASSET_SCRIPT = r"""
_eal = unreal.EditorAssetLibrary
_paths = [p.strip() for p in str(paths or "").replace(";", ",").split(",") if p.strip()]
_force = bool(force)
_deleted, _blocked, _missing, _failed, _refused = [], [], [], [], []

def _pkg(path):
    raw = str(path).strip()
    # /Engine/..., /Script/..., plugin roots keep their root (normalising made them /Game/Engine/... = "not found").
    p = raw if (raw.startswith("/") and not raw.lower().startswith(("/game/", "/game"))) else _normalize_game_path(raw)
    return p.split(".")[0] if "." in p.rsplit("/", 1)[-1] else p

try:
    _aes = unreal.get_editor_subsystem(unreal.AssetEditorSubsystem)
except Exception:
    _aes = None

# The asset registry learns a package's references when it is saved and indexed, not at once: right after saving a
# material instance its parent had NO referencers, and the parent was deleted (1.8.3 live scenario). Finish pending
# scans and rescan the target folders synchronously (where related assets usually are) before asking.
_ar = unreal.AssetRegistryHelpers.get_asset_registry()
_registry_ready = True
try:
    _ar.wait_for_completion()
except Exception:
    _registry_ready = False
try:
    _ar.scan_paths_synchronous(sorted(set(_pkg(p).rsplit("/", 1)[0] for p in _paths if _pkg(p).startswith("/Game/"))), True)
except Exception:
    _registry_ready = False
# The USERS of an asset usually live in other folders: the template character in /Game/ThirdPerson/Blueprints used
# the Input Action /Game/Input/Actions/IA_Run that Pixie had just added to its graph (and saved), the registry still
# had the old dependency list, IA_Run was deleted and the character stopped compiling ("EnhancedInputAction None"),
# UE 5.6 stress run D1/D2, reproduced on 5.8. A forced rescan of the whole project brings the saved packages in.
try:
    _ar.scan_paths_synchronous(["/Game"], True)
except Exception:
    _registry_ready = False
# Unsaved assets are invisible to the registry: their references cannot be checked at all.
_dirty = []
try:
    _dirty = [str(p.get_name()) for p in (unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages() or [])]
except Exception:
    _dirty = None


def _level_users(pkg):
    # Actors of the open level that use the asset (an unsaved level is invisible to the registry as well):
    # their class (a Blueprint), meshes and materials.
    users = []
    try:
        actors = _eas().get_all_level_actors()
    except Exception:
        return users
    for a in actors:
        hit = False
        try:
            hit = str(a.get_class().get_path_name()).split(".")[0] == pkg
        except Exception:
            pass
        if not hit:
            try:
                for comp in a.get_components_by_class(unreal.MeshComponent):
                    objs = []
                    for getter in ("get_materials",):
                        fn = getattr(comp, getter, None)
                        if fn:
                            objs.extend(fn() or [])
                    for prop in ("static_mesh", "skeletal_mesh_asset", "skeletal_mesh"):
                        try:
                            objs.append(comp.get_editor_property(prop))
                        except Exception:
                            pass
                    if any(o is not None and str(o.get_path_name()).split(".")[0] == pkg for o in objs):
                        hit = True
                        break
            except Exception:
                pass
        if hit:
            users.append(_safe_label(a) or a.get_name())
            if len(users) >= 10:
                break
    return users

for raw in _paths:
    pkg = _pkg(raw)
    if not pkg.startswith("/Game/"):
        _refused.append(f"{raw}: only project assets under /Game can be deleted (engine and plugin content stay)")
        continue
    if _eal.does_directory_exist(pkg) and not _eal.does_asset_exist(pkg):
        inside = list(_eal.list_assets(pkg, True, False) or [])
        if not _force:
            _blocked.append({"path": pkg, "reason": "it is a FOLDER with %d assets; pass force=true to delete the "
                             "folder with everything in it" % len(inside), "contains": [a.split(".")[0] for a in inside[:15]]})
            continue
        if _eal.delete_directory(pkg) and not _eal.does_directory_exist(pkg):
            _deleted.append(pkg + "/ (folder, %d assets)" % len(inside))
        else:
            _failed.append(pkg + " (folder)")
        continue
    if not _eal.does_asset_exist(pkg):
        _missing.append(pkg)
        continue
    try:
        refs = [str(r) for r in (_eal.find_package_referencers_for_asset(pkg, False) or []) if str(r) != pkg]
    except Exception:
        refs = None
    if not _force and (refs is None or _dirty is None or not _registry_ready):
        _blocked.append({"path": pkg, "reason": "Unreal failed to check asset references or unsaved content; no deletion was performed. Save the project and retry."})
        continue
    users = _level_users(pkg)
    unsaved = [d for d in (_dirty or []) if d != pkg and not d.startswith("/Temp") and d not in _paths]
    if (refs or users) and not _force:
        _blocked.append({"path": pkg, "reason": "other assets or actors of the level use it; deleting would break "
                         "them (a Blueprint would stop compiling). If YOU added those uses in this conversation (a "
                         "node in a Blueprint graph, a material on a mesh), remove them first (ue_bp_graph_edit "
                         "remove_node, or ue_undo) and delete again; pass force=true only if the user agrees to break "
                         "them", "used_by": refs[:15], "actors_on_level": users})
        continue
    if unsaved and not _force:
        _blocked.append({"path": pkg, "reason": "there are UNSAVED assets, and Unreal cannot tell whether they use it. "
                         "Ask the user to save them (File > Save All) and try again, or pass force=true if they agree",
                         "unsaved": unsaved[:15]})
        continue
    try:
        asset = _eal.load_asset(pkg)
        if asset is not None and _aes is not None:
            _aes.close_all_editors_for_asset(asset)
        asset = None
    except Exception:
        pass
    ok = False
    try:
        ok = _eal.delete_asset(pkg)
    except Exception as exc:
        _failed.append(f"{pkg}: {exc}")
        continue
    if ok and not _eal.does_asset_exist(pkg):
        _deleted.append(pkg)
    else:
        _failed.append(f"{pkg}: Unreal did not delete it (it may be in use by the level or open)")

_res = {"deleted": _deleted, "deleted_count": len(_deleted)}
if _deleted:
    _res["note"] = "deleted from the project in the editor; this cannot be undone with ue_undo"
if _blocked:
    _res["not_deleted_in_use"] = _blocked
if _missing:
    _res["not_found"] = _missing
if _refused:
    _res["refused"] = _refused
if _failed:
    _res["error"] = "failed: " + "; ".join(_failed)
elif not _deleted:
    # Only refusals: an error, so the reply never starts with ✅ while nothing was deleted.
    _res["error"] = ("nothing was deleted: " + "; ".join(b["reason"] for b in _blocked)) if _blocked else "nothing was deleted"
_output(_res)
"""


SAVE_LEVEL_SCRIPT = r"""
les = _les()
if not les:
    _output({"error": "LevelEditorSubsystem not found"})
else:
    try:
        if save_all:
            ok = les.save_all_dirty_levels()
            if ok is False:
                _output({"error": "Unreal could not save all levels (a file may be read-only or checked out)"})
            else:
                _output({"saved_all": True})
        else:
            ok = les.save_current_level()
            if not ok:
                _output({"error": "Unreal did not save the current level (an unsaved new map needs a path: use "
                                  "ue_load_level create=true; or the file is read-only)"})
            else:
                _output({"saved_current_level": True})
    except Exception as exc:
        _output({"error": f"Save failed: {exc}"})
"""

PLAY_IN_EDITOR_SCRIPT = r"""
les = _les()
if not les:
    _output({"error": "LevelEditorSubsystem not found"})
else:
    try:
        if les.is_in_play_in_editor():
            _output({"already_playing": True})
        else:
            les.editor_request_begin_play()
            _output({"play_requested": True})
    except Exception as exc:
        _output({"error": f"Could not start Play In Editor: {exc}"})
"""

STOP_PLAY_SCRIPT = r"""
les = _les()
if not les:
    _output({"error": "LevelEditorSubsystem not found"})
else:
    try:
        if not les.is_in_play_in_editor():
            _output({"not_playing": True})
        else:
            les.editor_request_end_play()
            _output({"stop_requested": True})
    except Exception as exc:
        _output({"error": f"Could not stop Play In Editor: {exc}"})
"""

SET_ACTOR_LABEL_SCRIPT = r"""
_amb = _pixie_ambiguous(identifier)
actor = None if _amb else _find_actor(identifier)
if _amb:
    _output(_pixie_ambiguous_error(identifier, _amb))
elif not actor:
    _output(_pixie_not_found(identifier))
else:
    old_label = _safe_label(actor)
    try:
        actor.set_actor_label(new_label)
        _output({"renamed": True, "old_label": old_label, "new_label": _safe_label(actor), "name": actor.get_name()})
    except Exception as exc:
        _output({"error": f"Could not rename: {exc}"})
"""

ATTACH_ACTOR_SCRIPT = r"""
_amb_child = _pixie_ambiguous(child_identifier)
_amb_parent = _pixie_ambiguous(parent_identifier)
child = None if _amb_child else _find_actor(child_identifier)
parent = None if _amb_parent else _find_actor(parent_identifier)
if _amb_child:
    _err = _pixie_ambiguous_error(child_identifier, _amb_child)
    _err["error"] += " Nothing was attached."
    _output(_err)
elif _amb_parent:
    _err = _pixie_ambiguous_error(parent_identifier, _amb_parent)
    _err["error"] += " Nothing was attached."
    _output(_err)
elif not child:
    _output(_pixie_not_found(child_identifier, "Child actor"))
elif not parent:
    _output(_pixie_not_found(parent_identifier, "Parent actor"))
else:
    try:
        socket = socket_name.strip() if socket_name else ""
        for _obj in (child, child.root_component, parent, parent.root_component):
            if _obj:
                _obj.modify()   # otherwise the attachment does not get into the undo history
        child.attach_to_actor(
            parent,
            socket,
            unreal.AttachmentRule.KEEP_WORLD,
            unreal.AttachmentRule.KEEP_WORLD,
            unreal.AttachmentRule.KEEP_WORLD,
            False,
        )

        _output({
            "attached": True,
            "child": child.get_name(),
            "parent": parent.get_name(),
            "socket": socket or None,
        })
    except Exception as exc:
        _output({"error": f"Could not attach: {exc}"})
"""


def _python_literal(value):

    if value is None:
        return "None"
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (list, tuple)):
        items = ", ".join(_python_literal(v) for v in value)
        return f"[{items}]"
    if isinstance(value, dict):
        items = ", ".join(
            f"{_python_literal(k)}: {_python_literal(v)}" for k, v in value.items()
        )
        return f"{{{items}}}"
    return repr(value)


def _prepare_script(script: str, args: dict) -> str:
    bindings = "\n".join(
        f"{name} = {_python_literal(value)}" for name, value in args.items()
    )
    return f"{bindings}\n{script}" if bindings else script


def _run(script: str, **kwargs) -> str:
    prepared = _prepare_script(script, kwargs)
    return get_bridge().run_and_format(prepared)


@licensing.requires_pro("UE tools")
def ue_get_project_context() -> str:
    reply=_run(GET_PROJECT_CONTEXT_SCRIPT)
    if reply.startswith("✅") and "{" in reply:
        from ue_bridge import follow_editor
        try:
            follow_editor(json.loads(reply[reply.index("{"):reply.rindex("}")+1]))
        except (ValueError,OSError) as exc:
            return f"❌ {exc}"
    return reply


@licensing.requires_pro("UE asset tools")
def ue_list_assets(folder_path: str = "/Game", query: str = "", class_filter: str = "", recursive: bool = True, limit: int = 60) -> str:

    return _run(
        LIST_ASSETS_SCRIPT,
        folder_path=folder_path,
        query=query,
        class_filter=class_filter,
        recursive=truthy(recursive),
        limit=max(1, min(limit, 200)),
    )


@licensing.requires_pro("UE asset tools")
def ue_find_assets(query: str, class_filter: str = "", limit: int = 40) -> str:

    if not query.strip():
        return "❌ query is required to search assets."
    return _run(
        FIND_ASSETS_SCRIPT,
        query=query.strip(),
        class_filter=class_filter,
        limit=max(1, min(limit, 100)),
    )


@licensing.requires_pro("UE actor tools")
def ue_list_actor_components(identifier: str) -> str:
    if not identifier.strip():
        return "❌ Give the actor identifier."
    return _run(LIST_ACTOR_COMPONENTS_SCRIPT, identifier=identifier.strip())


@licensing.requires_pro("UE Blueprint tools")
def ue_get_blueprint_info(blueprint_path: str, class_properties: str = "") -> str:
    if not blueprint_path.strip():
        return "❌ Give blueprint_path, e.g. /Game/Blueprints/BP_Character."
    props = [p.strip() for p in class_properties.split(",") if p.strip()] if class_properties else []
    return _run(GET_BLUEPRINT_INFO_SCRIPT, blueprint_path=blueprint_path.strip(), class_properties=props)


@licensing.requires_pro("UE Blueprint tools")
def ue_set_blueprint_property(blueprint_path: str, property_name: str, value: str, component_name: str = "") -> str:

    if not blueprint_path.strip() or not property_name.strip():
        return "❌ blueprint_path and property_name are required."
    return _run(
        SET_BLUEPRINT_PROPERTY_SCRIPT,
        blueprint_path=blueprint_path.strip(),
        component_name=component_name,
        property_name=property_name.strip(),
        value=value,
    )


@licensing.requires_pro("UE camera tools")
def ue_configure_camera(
    target: str, mode: str = "custom", apply_to: str = "both",

    arm_length: str = "", camera_pitch: str = "", camera_yaw: str = "",
) -> str:
    if not target.strip():
        return "❌ Give target: an actor name in the level or a Blueprint path (/Game/...)."

    def _opt(s: str):
        s = (s or "").strip()
        if not s or s.lower() in ("none", "null"):
            return None
        return s

    return _run(
        CONFIGURE_CAMERA_SCRIPT,
        target=target.strip(),
        mode=mode.strip().lower(),
        apply_to=apply_to.strip().lower(),
        arm_length=_opt(arm_length),
        camera_pitch=_opt(camera_pitch),
        camera_yaw=_opt(camera_yaw),
    )


@licensing.requires_pro("UE Blueprint tools")
def ue_compile_blueprint(blueprint_path: str) -> str:

    if not blueprint_path.strip():
        return "❌ Give blueprint_path."
    result = _run(COMPILE_BLUEPRINT_SCRIPT, blueprint_path=blueprint_path.strip())
    if str(result).lstrip().startswith("✅") and re.search(r'"compiled":\s*false', str(result)):
        # «✅ UE5: {"compiled": false, "status": "error"}» read as a success (UE 5.9 run B1.6).
        result = ("❌ The Blueprint does NOT compile (errors below): do not say it works; fix them first.\n"
                  + str(result).split("\n", 1)[-1])
    return result


@licensing.requires_pro("UE tools")
def ue_open_asset(asset_path: str) -> str:

    if not asset_path.strip():
        return "❌ Give asset_path."
    return _run(OPEN_ASSET_SCRIPT, asset_path=asset_path.strip())


@licensing.requires_pro("UE tools")
def ue_run_console(command: str) -> str:

    if not command.strip():
        return "❌ Give command."
    command_lower = command.strip().lower()
    dangerous_prefixes = ("open", "changelevel", "servertravel", "map", "travel", "quit", "exit", "restart")
    if command_lower.startswith(dangerous_prefixes) or any(k in command_lower for k in (" map ", "openmap", "servertravel", "changelevel", "travel ")):
        return "❌ ue_run_console must not be used to change maps or move things. Use the safe UE tools and scripts."
    return _run(RUN_CONSOLE_SCRIPT, command=command.strip())


@licensing.requires_pro("UE actor tools")
def ue_set_component_property(

    identifier: str, property_name: str, value: str,
    component_name: str = "", component_class: str = "",
) -> str:
    if not identifier.strip() or not property_name.strip():
        return "❌ identifier and property_name are required."
    return _run(
        pie_guarded(SET_COMPONENT_PROPERTY_SCRIPT),
        identifier=identifier.strip(),
        component_name=component_name,
        component_class=component_class,
        property_name=property_name.strip(),
        value=value,
    )


@licensing.requires_pro("UE actor tools")
def ue_inspect_properties(target: str, properties: str, component_name: str = "") -> str:

    if not target.strip() or not properties.strip():
        return "❌ target and properties (comma-separated) are required."
    return _run(
        INSPECT_OBJECT_SCRIPT,
        target=target.strip(),
        properties=properties,
        component_name=component_name,
    )


LOAD_LEVEL_SCRIPT = """
import gc as _gc
import __main__ as _main
# Never delete Python globals belonging to the user's console. A world-owned
# reference can prevent Unreal from unloading a map, so detect direct references
# and ask the user to release them themselves. Isolated Pixie scripts do not leak globals.
def _world_ref_names():
    types = tuple(t for name in ("Actor", "ActorComponent", "World", "Level")
                  if isinstance((t := getattr(unreal, name, None)), type))
    return [str(k) for k, v in vars(_main).items() if not k.startswith("__")
            and types and isinstance(v, types)]
level_path = _normalize_game_path(level_path)
_dirty = []
try:
    _dirty = [str(p.get_name()) for p in (unreal.EditorLoadingAndSavingUtils.get_dirty_map_packages() or [])]
except Exception:
    _dirty = None
_mode = str(if_unsaved or "stop").lower()
if not level_path:
    _output({"error": "level_path is empty"})
elif _pixie_in_pie():
    _output({"error": PIXIE_PIE_ERROR})
elif _dirty is None:
    _output({"error": "Unreal could not check unsaved maps; the level was NOT switched. Save changes and retry."})
elif _world_ref_names():
    _output({"error": "Python console holds world references that can prevent map unloading. Release them yourself before changing maps; Pixie did not delete your variables.", "console_references": _world_ref_names()[:10]})
elif _dirty and _mode not in ("save", "discard"):
    _output({"error": "The open level has UNSAVED changes (" + ", ".join(_dirty[:5]) + "). Opening another level now "
                      "would throw them away, so nothing was done. Ask the user: save them first (call ue_load_level "
                      "again with if_unsaved=save) or drop them (if_unsaved=discard).", "unsaved": _dirty[:10]})
elif _dirty and _mode == "save" and not _les().save_all_dirty_levels():
    _output({"error": "Could not save the unsaved levels, so the level was NOT switched.", "unsaved": _dirty[:10]})
else:
    _gc.collect()
    les = _les()
    if not les:
        _output({"error": "LevelEditorSubsystem not found"})
    elif create:
        templates = {"basic": "/Engine/Maps/Templates/Template_Default", "open_world": "/Engine/Maps/Templates/OpenWorld",
                     "empty": ""}
        tpl = templates.get(str(template or "basic").lower(), "/Engine/Maps/Templates/Template_Default")
        if unreal.EditorAssetLibrary.does_asset_exist(level_path):
            _output({"error": "A level or asset already exists at this path: open it (create=false) or pick another name",
                     "level_path": level_path})
        else:
            try:
                ok = les.new_level_from_template(level_path, tpl) if tpl else les.new_level(level_path)
                if ok:
                    _output({"created": True, "opened": True, "level_path": level_path, "template": template or "basic",
                             "note": "The new level is open. It is saved; spawn actors with ue_spawn_actor."})
                else:
                    _output({"error": "Unreal could not create the level (check that the folder is under /Game)",
                             "level_path": level_path})
            except Exception as exc:
                _output({"error": f"Level creation failed: {exc}"})
    else:
        if not unreal.EditorAssetLibrary.does_asset_exist(level_path):
            _output({"error": "No level at this path. To make a NEW level call ue_load_level with create=true; "
                              "to find existing ones use ue_find_assets with class World.", "level_path": level_path})
        else:
            try:
                loaded = les.load_level(level_path)
                if loaded:
                    _output({"loaded": True, "level_path": level_path})
                else:
                    _output({"error": "Could not load the level", "level_path": level_path})
            except Exception as exc:
                _output({"error": f"Level load failed: {exc}"})
"""

TELEPORT_ACTOR_SCRIPT = """
identifier = identifier.strip()
_amb = _pixie_ambiguous(identifier)
actor = None if _amb else _pixie_target(identifier)
_rel_amb = _pixie_ambiguous(relative_to) if relative_to else []
_target = None if _rel_amb else (_pixie_target(relative_to) if relative_to else None)
if _amb:
    _output(_pixie_ambiguous_error(identifier, _amb))
elif _rel_amb:
    _err = _pixie_ambiguous_error(relative_to, _rel_amb)
    _err["error"] += " Nothing was moved."
    _output(_err)
elif not actor:
    _output(_pixie_not_found(identifier))
elif relative_to and _target is None:
    _err = _pixie_not_found(relative_to, "Reference actor")
    _err["error"] += " Nothing was moved."
    _output(_err)
elif _target is not None and _target == actor:
    _output({"error": "The actor cannot be placed relative to itself: name the other actor."})
else:
    loc = _pixie_vec3(location) if location else None
    rot = _pixie_vec3(rotation, "rotator") if rotation else None
    result = {"actor": actor.get_name(), "identifier": identifier}
    # set_actor_location does not mark the actor for the undo history by itself: without modify() the move cannot be undone.
    actor.modify()
    if actor.root_component:
        actor.root_component.modify()
    if rot:
        # Rotation first: lying a log on its side changes its bounds, and the floor check below must see the new shape
        # (it ran before the rotation, so a log turned after the snap sank half into the floor).
        new_rot = unreal.Rotator(pitch=rot[0], yaw=rot[1], roll=rot[2])
        try:
            actor.set_actor_rotation(new_rot, False)
            result["rotation"] = [new_rot.pitch, new_rot.yaw, new_rot.roll]
        except Exception as exc:
            result["rotation_error"] = str(exc)
        if not loc and _target is None:
            # Only turned: keep it standing on what it stood on (and out of any block it now pokes into).
            _cur0 = actor.get_actor_location()
            loc = [_cur0.x, _cur0.y, _cur0.z]
    if _target is not None:
        _placed = _pixie_placed_location(actor, _target, placement, float(gap))
        _placed, _z_note = _pixie_explicit_z(_placed, placement, loc)
        if _z_note:
            result["z_note"] = _z_note
        if _placed is None:
            result["location_error"] = "placement must be above, below, left, right, front or behind"
        else:
            actor.set_actor_location(_placed, False, True)
            result["location"] = [round(_placed.x, 2), round(_placed.y, 2), round(_placed.z, 2)]
            result["placed"] = f"{placement or 'above'} {_safe_label(_target)} (by its bounds)"
    elif loc:
        new_loc = unreal.Vector(loc[0], loc[1], loc[2])
        try:
            actor.set_actor_location(new_loc, False, True)
            _snap_loc, _snap_info = _pixie_snap_to_surface(actor)
            if _snap_loc is not None:
                actor.set_actor_location(_snap_loc, False, True)
                new_loc = _snap_loc
                result["snapped_to_surface"] = _snap_info
                if _snap_info.get("was_inside"):
                    result["floor_note"] = (f"that spot was INSIDE the solid «{_snap_info['was_inside']}» (invisible "
                                            f"there), so the actor was put ON its top at z={_snap_info['surface_z']:g}. "
                                            "Tell the user; for the open floor pick another spot.")
                else:
                    result["floor_note"] = (f"location is the actor CENTRE: it straddled a surface, so it was lifted by "
                                            f"{_snap_info['lifted_by']:g} cm to stand on z={_snap_info['surface_z']:g}")
            elif _snap_info:
                result["snap_skipped"] = _snap_info
                result["warning"] = ("Floor check skipped: " + _snap_info.get("refused", "no surface found") +
                                     ". The actor was left at the given location.")
            result["location"] = [new_loc.x, new_loc.y, new_loc.z]
        except Exception as exc:
            result["location_error"] = str(exc)
    if rot or "location" in result:
        _orient = _pixie_orientation(actor)
        if _orient:
            result["orientation"] = _orient
    if "location" in result:
        _bottom = _pixie_bottom_z(actor)
        if _bottom is not None:
            result["bottom_z"] = _bottom
    _bad = []
    if location and not loc and _target is None:
        _bad.append(f"location={location!r} is not [x, y, z]")
    if rotation and not rot:
        _bad.append(f"rotation={rotation!r} is not [pitch, yaw, roll]")
    if _bad or result.get("location_error") or result.get("rotation_error"):
        _problems = "; ".join(_bad + [str(result.get(k)) for k in ("location_error", "rotation_error") if result.get(k)])
        if "location" in result or "rotation" in result:
            # Part of it was applied (it is in the undo history): a warning, not a failure.
            result["warning"] = "ONLY PARTLY DONE: " + _problems + ". Tell the user what was not applied."
        else:
            result["error"] = _problems + ". Nothing was changed."
    elif "location" not in result and "rotation" not in result:
        result["error"] = "Nothing to do: give location [x, y, z], rotation [pitch, yaw, roll] or relative_to."
    _output(result)
"""


@licensing.requires_pro("UE tools")
def ue_load_level(level_path: str, create: bool = False, template: str = "basic", if_unsaved: str = "stop") -> str:
    if not level_path.strip():
        return "❌ Give level_path, e.g. /Game/Variant_Combat/Lvl_Combat"
    return _run(LOAD_LEVEL_SCRIPT, level_path=level_path.strip(), create=truthy(create), template=template or "basic",
                if_unsaved=str(if_unsaved or "stop"))


_ON_TOP_WORDS = ("", "above", "on_top", "on", "top", "над", "сверху")


def _placement_plan(relative_to: str, placement: str, location: str, verb: str) -> tuple[str, str, str]:
    """(relative_to, placement, note) after the checks below; note starting with ❌ = refuse.
    UE 5.9 run F1.1: placement left/right/front/behind WITHOUT relative_to was silently ignored — four columns spawned
    in one spot. C1.9: relative_to WITHOUT placement but with a location became «above» and the location was dropped —
    a cube «next to the sphere» landed on top of it."""
    rel = (relative_to or "").strip()
    place = (placement or "").strip()
    has_loc = bool(str(location or "").strip())
    if place.lower() not in _ON_TOP_WORDS and not rel:
        if has_loc:
            return "", "", (f"Note: placement={place!r} needs relative_to (the actor to place it beside), so it was "
                            "ignored and the given location was used.")
        return "", "", (f"❌ placement={place!r} needs relative_to: the name of the actor to place it beside (or give "
                        f"location [x, y, z]). Nothing was {verb}.")
    if rel and not place and has_loc:
        return "", "", ("Note: relative_to without placement — the given location was used (to put it beside or on "
                        "the other actor, pass placement left/right/front/behind/above).")
    return rel, place or "above", ""


def _with_note(result: str, note: str) -> str:
    return f"{result}\n{note}" if note and str(result).lstrip().startswith(("✅", "⚠️")) else result


@licensing.requires_pro("UE actor tools")
def ue_teleport_actor(identifier: str, location: str = "", rotation: str = "", relative_to: str = "",
                      placement: str = "", gap: float | None = None) -> str:

    if not identifier.strip():
        return "❌ Give the actor identifier."
    relative_to, placement, note = _placement_plan(relative_to, placement, location, "moved")
    if note.startswith("❌"):
        return note
    if relative_to.strip():
        return _with_note(_run(pie_guarded(PLACE_HELPER + TELEPORT_ACTOR_SCRIPT), identifier=identifier.strip(), location="",
                    rotation=rotation or "", relative_to=relative_to.strip(), placement=placement or "above",
                    gap=_default_gap(placement, gap)), note)
    return _with_note(_run(pie_guarded(PLACE_HELPER + TELEPORT_ACTOR_SCRIPT), identifier=identifier.strip(), location=location or "",
                rotation=rotation or "", relative_to="", placement="above", gap=0.0), note)


def _default_gap(placement: str, gap) -> float:
    """Touching when stacked on top; a small gap beside or below."""
    if gap not in (None, ""):
        try:
            return float(gap)
        except (TypeError, ValueError):
            pass
    return 0.0 if str(placement or "above").lower() in ("above", "on_top", "on", "top", "над", "сверху") else 10.0


@licensing.requires_pro("UE actor tools")
def ue_spawn_actor(class_path: str, location: str = "", rotation: str = "", label: str = "",
                   relative_to: str = "", placement: str = "", gap: float | None = None) -> str:
    if not class_path.strip():
        return "❌ Give class_path, e.g. StaticMeshActor, PointLight or /Game/Blueprints/BP_Enemy."
    relative_to, placement, note = _placement_plan(relative_to, placement, location, "spawned")
    if note.startswith("❌"):
        return note
    return _with_note(_run(
        pie_guarded(PLACE_HELPER + SPAWN_ACTOR_SCRIPT),
        class_path=class_path.strip(),
        location=location or "",
        rotation=rotation or "",
        label=label.strip(),
        relative_to=(relative_to or "").strip(),
        placement=placement or "above",
        gap=_default_gap(placement, gap),
    ), note)


@licensing.requires_pro("UE actor tools")
def ue_delete_actor(identifier: str, all_created_by_pixie=False) -> str:
    if truthy(all_created_by_pixie):
        return _run(pie_guarded(DELETE_ACTOR_SCRIPT), identifier="", all_created=True)
    if not identifier.strip():
        return "❌ Give the identifier of the actor to delete."
    return _run(pie_guarded(DELETE_ACTOR_SCRIPT), identifier=identifier.strip(), all_created=False)


@licensing.requires_pro("UE actor tools")
def ue_duplicate_actor(identifier: str, offset: str = "", label: str = "", count=1, rotation: str = "",
                       rotate_by: str = "", visual_only=False) -> str:
    if not str(identifier or "").strip():
        return "❌ Give the identifier of the actor to duplicate ('selection' = what is selected in the editor)."
    try:
        n = int(float(count or 1))
    except (TypeError, ValueError):
        return f"❌ count must be a number, got {count!r}."
    return _run(pie_guarded(DUPLICATE_ACTOR_SCRIPT), identifier=str(identifier).strip(), offset=offset or "",
                label=str(label or "").strip(), count=max(1, min(50, n)), rotation=rotation or "",
                rotate_by=rotate_by or "", visual_only=truthy(visual_only))


@licensing.requires_pro("UE asset tools")
def ue_delete_asset(paths: str, force=False) -> str:
    """Deletes project assets (/Game/...) in the editor, refusing ones other assets use unless force."""
    paths = ",".join(split_asset_paths(paths))
    if not paths:
        return "❌ Give paths: one or more /Game/... asset paths (comma-separated)."
    return _run(pie_guarded(DELETE_ASSET_SCRIPT), paths=str(paths).strip(), force=truthy(force))


@licensing.requires_pro("UE tools")
def ue_save_level(save_all: bool = False) -> str:
    return _run(pie_guarded(SAVE_LEVEL_SCRIPT), save_all=truthy(save_all))


@licensing.requires_pro("UE tools")
def ue_play_in_editor() -> str:
    return _run(PLAY_IN_EDITOR_SCRIPT)


@licensing.requires_pro("UE tools")
def ue_stop_play_in_editor() -> str:
    return _run(STOP_PLAY_SCRIPT)


@licensing.requires_pro("UE actor tools")
def ue_set_actor_label(identifier: str, new_label: str) -> str:
    if not identifier.strip() or not new_label.strip():
        return "❌ identifier and new_label are required."
    return _run(pie_guarded(SET_ACTOR_LABEL_SCRIPT), identifier=identifier.strip(), new_label=new_label.strip())


@licensing.requires_pro("UE actor tools")
def ue_attach_actor(child_identifier: str, parent_identifier: str, socket_name: str = "") -> str:
    if not child_identifier.strip() or not parent_identifier.strip():
        return "❌ child_identifier and parent_identifier are required."
    return _run(
        pie_guarded(ATTACH_ACTOR_SCRIPT),
        child_identifier=child_identifier.strip(),
        parent_identifier=parent_identifier.strip(),
        socket_name=socket_name.strip(),
    )




ADD_BRUSH_SCRIPT = r"""
lib = getattr(unreal, "PixieBlueprintLibrary", None)
if lib is None:
    _output({"error": "BSP geometry needs the PixieBridge plugin, and this project does not have it. Pixie installs it "
                      "automatically (ue_bp_manage action=install_plugin does it now); then restart the editor. Without the plugin I can place "
                      "an ordinary mesh shape (ue_spawn_actor class_path=cube/sphere/cylinder/cone/plane)."})
else:
    req = {"cmd": "brush_add", "shape": shape, "brush_type": brush_type}
    loc = _parse_value(location) if location else None
    rot = _parse_value(rotation) if rotation else None
    if isinstance(loc, (list, tuple)) and len(loc) == 3:
        req["location"] = [float(v) for v in loc]
    if isinstance(rot, (list, tuple)) and len(rot) == 3:
        req["rotation"] = [float(v) for v in rot]
    prm = _parse_value(params) if params else None
    if isinstance(prm, dict):
        req["params"] = prm
    if label:
        req["label"] = label
    res = json.loads(lib.execute(json.dumps(req)))
    if not res.get("ok"):
        _output({"error": res.get("error", "brush_add failed"), "hints": res.get("hints", [])})
    else:
        res.pop("ok", None)
        _brush = None
        for _key in ("name", "actor", "label"):
            _brush = _find_actor(str(res.get(_key) or "")) if res.get(_key) else None
            if _brush is not None:
                _pixie_mark_created(_brush)
                break
        if str(brush_type or "").strip().lower() == "subtractive":
            # Say what it really cuts (UE 5.6 run B2.2: the generic warning was given for a correct cut of a BSP wall,
            # so neither the model nor the user knew whether the opening existed).
            _cuts, _meshes = [], []
            try:
                _o, _e = _brush.get_actor_bounds(False)
                for _a in _eas().get_all_level_actors():
                    if _a == _brush:
                        continue
                    try:
                        _ao, _ae = _a.get_actor_bounds(False)
                    except Exception:
                        continue
                    if not (abs(_ao.x - _o.x) <= _ae.x + _e.x and abs(_ao.y - _o.y) <= _ae.y + _e.y
                            and abs(_ao.z - _o.z) <= _ae.z + _e.z) or max(_ae.x, _ae.y, _ae.z) <= 0:
                        continue
                    if isinstance(_a, unreal.Brush) and not isinstance(_a, unreal.Volume):
                        try:
                            if _a.get_editor_property("brush_type") == unreal.BrushType.BRUSH_ADD:
                                _cuts.append(_safe_label(_a) or _a.get_name())
                        except Exception:
                            pass
                    elif isinstance(_a, unreal.StaticMeshActor):
                        _meshes.append(_safe_label(_a) or _a.get_name())
            except Exception:
                _cuts, _meshes = None, None
            if _cuts:
                res["cuts"] = _cuts[:6]
                res["note"] = ("It cuts the BSP brush(es) " + ", ".join(_cuts[:6]) + ": the opening exists in them.")
                if _meshes:
                    res["warning"] = ("It does NOT cut the mesh actor(s) " + ", ".join(_meshes[:6]) + " that overlap it "
                                      "(a subtractive brush cuts only BSP brushes).")
            elif _cuts is not None and _brush is not None:
                # Nothing to cut: the invisible brush was left on the level and reported as created, so the model
                # told the user about a doorway that did not exist (UE 5.5 run C1.2). Remove it and say why.
                try:
                    _eas().destroy_actor(_brush)
                    _gone = True
                except Exception:
                    _gone = False
                if _meshes:
                    _why = ("a subtractive BSP brush only cuts BSP brushes, and the actor(s) " + ", ".join(_meshes[:6])
                            + " here are meshes: no opening would appear in them")
                    _fix = ("Build the wall from parts (two columns + a lintel above the doorway), or build it as a BSP "
                            "brush (ue_add_brush additive) and cut that.")
                else:
                    _why = "no BSP brush overlaps this place, so there is nothing to cut"
                    _fix = ("A doorway needs a wall first: add the wall as a BSP brush (ue_add_brush brush_type=additive), "
                            "then cut it with a subtractive brush inside it.")
                res = {"error": ("Nothing created: " + _why + ". " + ("The subtractive brush was removed again. " if _gone
                                 else "") + _fix)}
            else:
                res["warning"] = ("A subtractive BSP brush only cuts BSP brushes, and no BSP brush overlaps it here: it "
                                  "cuts nothing yet. Move it into a BSP wall (ue_add_brush additive) to make the opening.")
        _output(res)
"""

BRUSH_SHAPES = ["box", "cone", "cylinder", "sphere", "linear_stairs", "curved_stairs", "spiral_stairs", "sheet"]


@licensing.requires_pro("UE actor tools")
def ue_add_brush(shape: str = "box", location: str = "", rotation: str = "", brush_type: str = "additive",
                 params: str = "", label: str = "") -> str:
    shape = (shape or "box").strip().lower()
    if shape == "cube":
        shape = "box"
    if shape not in BRUSH_SHAPES:
        return f"❌ Unknown shape «{shape}». Available: {', '.join(BRUSH_SHAPES)}."
    if isinstance(params, dict):
        params = json.dumps(params)
    return _run(pie_guarded(ADD_BRUSH_SCRIPT), shape=shape, location=location or "", rotation=rotation or "",
                brush_type=brush_type or "additive", params=params or "", label=(label or "").strip())
