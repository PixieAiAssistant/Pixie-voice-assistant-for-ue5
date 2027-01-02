"""Voice editing of Blueprints: creation, components, variables, functions, graph logic.

Architecture (why it works this way instead of through execute_unreal_python):

* Asset structure (creating a BP, components, reparent) is done with UE's standard Python API:
  it works without the plugin, on any UE5 version.
* Everything standard Python cannot do (Event Graph nodes and links, deleting/renaming
  variables, function parameters, dispatchers, interfaces, a detailed compile log) is done
  by the PixieBridge editor plugin (the ue_plugin/ folder). It has ONE stable entry point:
  unreal.PixieBlueprintLibrary.execute(json) -> json. Differences between engine versions are hidden
  in C++ behind #if, and the JSON protocol is the same for all versions.
* Hallucination protection: the plugin checks EVERY name (class, function, event, pin,
  variable, macro) against the engine's real reflection and on error returns the list of options that
  actually exist. Graph edits are one transaction: if even one operation in the batch
  fails, the whole batch is rolled back and no "half-logic" is left in the Blueprint.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

import licensing
from resource_locks import truthy
from ue_bridge import UNDO_TITLE, _needs_plain_run, _normalize_ue_output, _payload_error_from_text, _payload_warning_from_text, format_failure, get_bridge
from ue_tools import _prepare_script

_OUTPUT_LIMIT = 20000
PLUGIN_NAME = "PixieBridge"

PLUGIN_MISSING = (
    "The PixieBridge plugin is not loaded in this UE project. Without it only "
    "creating Blueprints, components and properties are available. Graph logic, variables and functions need the plugin: "
    "Pixie installs it automatically for the selected UE version; the editor must be restarted once to load it."
)
_auto_install_tried = False


def plugin_cannot(result: str) -> bool:
    """The loaded PixieBridge cannot run this command: no plugin at all, or an older DLL still loaded in the open
    editor (an update is installed when the editor closes) that answers "unknown cmd 'components'" for commands
    added later. Either way the Python fallback must run instead of returning the error."""
    text = str(result or "")
    return PLUGIN_MISSING[:40] in text or "unknown cmd '" in text

# ---------------------------------------------------------------------------
# Scripts that run INSIDE Unreal (on top of PIXIE_COMMON_HELPERS from ue58_core)
# ---------------------------------------------------------------------------

_BP_HELPERS = r'''
_PIXIE_MISSING = PLUGIN_MISSING_TEXT

def _pixie_lib():
    return getattr(unreal, "PixieBlueprintLibrary", None)

def _pixie_exec(req):
    lib = _pixie_lib()
    if lib is None:
        return {"ok": False, "error": _PIXIE_MISSING, "plugin_missing": True}
    raw = lib.execute(json.dumps(req, ensure_ascii=False))
    try:
        return json.loads(raw)
    except Exception:
        return {"ok": False, "error": "PixieBridge returned invalid JSON: " + str(raw)[:300]}

def _pixie_save(path):
    pkg = _normalize_game_path(path).split(".")[0]
    return bool(unreal.EditorAssetLibrary.save_asset(pkg, only_if_is_dirty=False))

def _pixie_emit(data):
    data = dict(data)
    if not data.get("ok", True):
        msg = str(data.get("error") or "unknown error")
        hints = data.get("hints") or []
        if hints:
            msg += " | real options: " + "; ".join(str(h) for h in hints[:15])
        data["error"] = msg
    _output(data)

def _pixie_norm(text):
    return re.sub(r"[\s_\-]", "", str(text or "")).lower()

def _pixie_class(name, base=None):
    name = (name or "").strip()
    if not name:
        return None
    cls = None
    if name.startswith("/"):
        pkg = name.split(".")[0]
        if name.startswith("/Script/"):
            try:
                cls = unreal.load_class(None, name)
            except Exception:
                cls = None
        elif unreal.EditorAssetLibrary.does_asset_exist(pkg):
            asset = unreal.EditorAssetLibrary.load_asset(pkg)
            if isinstance(asset, unreal.Blueprint):
                cls = asset.generated_class()
    else:
        variants = [name]
        if len(name) > 1 and name[0] in "AU" and name[1].isupper():
            variants.append(name[1:])
        for cand in variants:
            obj = getattr(unreal, cand, None)
            if isinstance(obj, type) and issubclass(obj, unreal.Object):
                try:
                    cls = obj.static_class()
                    break
                except Exception:
                    pass
        if cls is None:
            for module in ("Engine", "CoreUObject", "UMG", "AIModule", "NavigationSystem", "EnhancedInput",
                           "Niagara", "PhysicsCore", "GameplayAbilities", "CinematicCamera"):
                for cand in variants:
                    try:
                        cls = unreal.load_class(None, "/Script/%s.%s" % (module, cand))
                    except Exception:
                        cls = None
                    if cls:
                        break
                if cls:
                    break
    if cls is not None and base is not None:
        try:
            if not unreal.MathLibrary.class_is_child_of(cls, base):
                return None
        except Exception:
            pass
    return cls
'''


def _helpers() -> str:
    return _BP_HELPERS.replace("PLUGIN_MISSING_TEXT", json.dumps(PLUGIN_MISSING, ensure_ascii=False))


# Generic plugin call: request_json -> plugin -> (optional) save the asset.
PLUGIN_CALL_SCRIPT = r'''
request = json.loads(request_json)
data = _pixie_exec(request)
if data.get("ok") and save_after and request.get("blueprint"):
    try:
        data["saved"] = _pixie_save(request["blueprint"])
    except Exception as exc:
        data["save_warning"] = str(exc)
_pixie_emit(data)
'''

# A Blueprint variable's default value, set on the class default object INSIDE the caller's undo transaction (the
# bridge wraps this script), so «отмени» really brings the old value back (see ue_bp_variables).
SET_VAR_DEFAULT_SCRIPT = r'''
_bp = _load_blueprint(blueprint_path)
_val = json.loads(value_json)
if _bp is None:
    _output({"error": "Blueprint not found: " + _normalize_game_path(blueprint_path)})
else:
    _gen = _bp.generated_class()
    _cdo = unreal.get_default_object(_gen) if _gen else None
    _cur = None
    _err = ""
    try:
        _cur = _cdo.get_editor_property(var_name) if _cdo is not None else None
    except Exception as exc:
        _err = str(exc)
    if _cdo is None or _err:
        _output({"error": "variable '%s' is not on the compiled Blueprint (%s)" % (var_name, _err or "no class")})
    else:
        try:
            if isinstance(_cur, bool):
                _new = _val if isinstance(_val, bool) else str(_val).strip().lower() in ("1", "true", "yes", "да")
            elif isinstance(_cur, float):
                _new = float(_val)
            elif isinstance(_cur, int):
                _new = int(float(_val))
            elif isinstance(_cur, unreal.Name):
                _new = unreal.Name(str(_val))
            elif isinstance(_cur, unreal.Text):
                _new = unreal.Text(str(_val))
            elif isinstance(_cur, str):
                _new = str(_val)
            else:
                raise TypeError("type %s is set through the plugin" % type(_cur).__name__)
            _bp.modify()
            _cdo.modify()
            _cdo.set_editor_property(var_name, _new)
            _saved = False
            try:
                _saved = _pixie_save(blueprint_path)
            except Exception:
                _saved = False
            _output({"ok": True, "variable": {"name": var_name, "value": str(_cdo.get_editor_property(var_name)),
                                              "was": str(_cur)}, "undoable": True, "saved": _saved})
        except Exception as exc:
            _output({"error": "could not set %s: %s" % (var_name, exc)})
'''


# Properties of engine classes matching the query words. find_nodes lists only functions/events/this Blueprint's own
# members, so «max walk speed» found nothing and sprint took 28-30 calls of guessing (UE 5.5 run and UE 5.9 run D1.4).
FIND_MEMBER_PROPS_SCRIPT = r'''
_words = [w for w in re.split(r"[^a-z0-9]+", query.lower()) if len(w) > 2 and w not in ("set", "get", "the")]
_classes = [target_class] if target_class else ["CharacterMovementComponent", "Character", "Pawn", "Actor",
                                                "SpringArmComponent", "CameraComponent", "PointLightComponent",
                                                "LightComponent", "PrimitiveComponent", "SceneComponent"]
_found = []
for _cn in _classes:
    _cls = getattr(unreal, _cn.replace("U", "", 1) if _cn.startswith("U") and _cn[1:2].isupper() else _cn, None)
    if _cls is None or not _words:
        continue
    try:
        _cdo = unreal.get_default_object(_cls)
    except Exception:
        _cdo = None
    if _cdo is None:
        continue
    for _n in dir(_cls):
        if _n.startswith("_") or not all(w in _n.replace("_", "") for w in _words):
            continue
        try:
            _v = _cdo.get_editor_property(_n)
        except Exception:
            continue
        if callable(_v):
            continue
        _found.append({"name": "".join(p[:1].upper() + p[1:] for p in _n.split("_")), "target_class": _cn,
                       "type": type(_v).__name__, "default": str(_v)[:40]})
        if len(_found) >= 12:
            break
    if len(_found) >= 12:
        break
_output({"member_properties": _found} if _found else {"none": True})
'''


def _failed_text(text: str) -> bool:
    return str(text or "").lstrip().startswith("❌")


PLUGIN_STATUS_SCRIPT = r'''
lib = _pixie_lib()
info = {}
if lib is not None:
    try:
        info = json.loads(lib.get_api_info())
    except Exception as exc:
        info = {"error_reading_info": str(exc)}
try:
    engine = unreal.SystemLibrary.get_engine_version()
except Exception:
    engine = "unknown"
_output({
    "plugin_installed": lib is not None,
    "plugin": info,
    "engine_version": engine,
    "project_dir": unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()),
    "project_file": unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path()),
})
'''

CREATE_BLUEPRINT_SCRIPT = r'''
path = _normalize_game_path(asset_path)
if "/" not in path.strip("/"):
    _output({"error": "Give a path like /Game/Folder/BP_Name"})
elif unreal.EditorAssetLibrary.does_asset_exist(path):
    _output({"error": "Asset already exists: " + path + ". Pick another name or edit the existing one."})
else:
    cls = _pixie_class(parent_class or "Actor")
    if cls is None:
        _output({"error": "Parent class not found: %s. Examples: Actor, Pawn, Character, PlayerController, GameModeBase, ActorComponent, SceneComponent or a path /Game/.../BP_Base" % parent_class})
    else:
        folder, name = path.rsplit("/", 1)
        factory = unreal.BlueprintFactory()
        factory.set_editor_property("parent_class", cls)
        bp = unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, folder, unreal.Blueprint, factory)
        if bp is None:
            _output({"error": "UE could not create the Blueprint " + path})
        else:
            _result = {"created": path, "parent": cls.get_name(), "plugin_installed": _pixie_lib() is not None}
            _low_path = path.lower()
            if any(tag in _low_path for tag in ("/thirdperson/", "/firstperson/", "/variant_")):
                _result["folder_note"] = ("created inside the template's folder; project Blueprints usually live in "
                                          "/Game/Blueprints/BP_Name (the template folder is reset with the template)")
            _compile_and_save_blueprint(bp)
            try:
                _char_cls = getattr(unreal, "Character", None)
                _is_char = False
                if _char_cls is not None:
                    try:
                        _is_char = bool(unreal.MathLibrary.class_is_child_of(cls, _char_cls.static_class()))
                    except Exception:
                        _is_char = "character" in str(cls.get_name()).lower()
                if _is_char:
                    _cdo = _get_blueprint_cdo(bp)
                    _comps = list(_cdo.get_components_by_class(unreal.SkeletalMeshComponent)) if _cdo is not None else []
                    _mc = _comps[0] if _comps else None
                    if _mc is not None and _pixie_skel_mesh(_mc) is None:
                        _mesh, _anim = _pixie_template_character_mesh()
                        if _mesh is not None:
                            _mc.modify()
                            _pixie_set_skel_mesh(_mc, _mesh)
                            if _anim is not None:
                                try:
                                    _mc.set_editor_property("anim_class", _anim)
                                except Exception:
                                    pass
                            _compile_and_save_blueprint(bp)
                            _result["mesh_assigned"] = _serialize(_mesh)
                            _result["anim_class_assigned"] = _serialize(_anim) if _anim is not None else None
                            _result["note"] = ("Character Blueprint got the project's default character mesh, so the "
                                               "hero is visible in the level and ready for ue_set_material.")
                        else:
                            _result["warning"] = ("Character Blueprint has NO skeletal mesh: the actor will be INVISIBLE "
                                                  "in the level until CharacterMesh0 gets a mesh and an animation blueprint.")
            except Exception as _mesh_exc:
                _result["mesh_warning"] = f"Could not assign the default character mesh automatically: {_mesh_exc}"
            if open_editor:
                try:
                    unreal.get_editor_subsystem(unreal.AssetEditorSubsystem).open_editor_for_assets([bp])
                except Exception:
                    pass
            _output(_result)
'''

DESCRIBE_FALLBACK_SCRIPT = r'''
bp = _load_blueprint(blueprint_path)
if not bp:
    _output({"error": "Blueprint not found: " + _normalize_game_path(blueprint_path) + " (find the exact path with ue_find_assets)"})
else:
    comps = []
    for comp, display in _list_components(_get_blueprint_cdo(bp), blueprint=bp):
        comps.append({"name": display or comp.get_name(), "class": comp.get_class().get_name()})
    parent = None
    try:
        parent = bp.get_editor_property("parent_class").get_name()
    except Exception:
        pass
    _output({
        "blueprint": _normalize_game_path(blueprint_path),
        "parent": parent,
        "components": comps,
        "plugin_installed": False,
        "note": _PIXIE_MISSING,
    })
'''

COMPONENTS_SCRIPT = r'''
bp = _load_blueprint(blueprint_path)
SDL = unreal.SubobjectDataBlueprintFunctionLibrary

def _call(fn_name, *args, default=None):
    fn = getattr(SDL, fn_name, None)
    if fn is None:
        return default
    try:
        return fn(*args)
    except Exception:
        return default

def _info(handle):
    data = SDL.get_data(handle)
    obj = _call("get_object", data) or _call("get_associated_object", data)
    var = _call("get_variable_name", data)
    disp = _call("get_display_name", data)
    name = str(var) if var and str(var) != "None" else str(disp or (obj.get_name() if obj else "?"))
    return {
        "handle": handle,
        "name": name,
        "class": obj.get_class().get_name() if obj else "?",
        "is_actor": bool(_call("is_actor", data, default=False)),
        "root": bool(_call("is_root_component", data, default=False)),
        "inherited": bool(_call("is_inherited_component", data, default=False)),
        "scene": bool(_call("is_scene_component", data, default=False)),
    }

def _find(items, name):
    key = _pixie_norm(name)
    for it in items:
        if not it["is_actor"] and _pixie_norm(it["name"]) == key:
            return it
    return None

if not bp:
    _output({"error": "Blueprint not found: " + _normalize_game_path(blueprint_path) + " (find the exact path with ue_find_assets)"})
else:
    sds = _sds()
    handles = list(sds.k2_gather_subobject_data_for_blueprint(bp))
    items = [_info(h) for h in handles]
    names = [it["name"] for it in items if not it["is_actor"]]
    act = (action or "list").strip().lower()
    result = None
    changed = False

    if act == "list":
        result = {"components": [{k: v for k, v in it.items() if k not in ("handle", "is_actor", "scene") and v not in (False, None)}
                                 for it in items if not it["is_actor"]]}
    elif act == "add":
        comp_cls = _pixie_class(component_class, unreal.ActorComponent.static_class())
        if comp_cls is None:
            result = {"error": "Component class not found: %s. Examples: StaticMeshComponent, SkeletalMeshComponent, BoxComponent, SphereComponent, CapsuleComponent, PointLightComponent, SpotLightComponent, AudioComponent, SpringArmComponent, CameraComponent, ArrowComponent, WidgetComponent, NiagaraComponent" % component_class}
        else:
            parent = None
            if parent_name:
                parent = _find(items, parent_name)
                if parent is None:
                    result = {"error": "Parent component not found: %s. Available: %s" % (parent_name, ", ".join(names))}
            if result is None:
                if parent is None:
                    parent = next((it for it in items if it["root"]), None) or items[0]
                _dup = next((it for it in items if not it["is_actor"] and it["class"].lower() == str(comp_cls.get_name()).lower()), None)
                params = unreal.AddNewSubobjectParams(parent_handle=parent["handle"], new_class=comp_cls, blueprint_context=bp)
                res = sds.add_new_subobject(params)
                new_handle, fail = (res if isinstance(res, tuple) else (res, None))
                if not SDL.is_handle_valid(new_handle):
                    result = {"error": "Could not add the component: " + str(fail or "")}
                else:
                    if component_name:
                        sds.rename_subobject(new_handle, unreal.Text(component_name))
                    info = _info(new_handle)
                    result = {"added": info["name"], "class": info["class"], "parent": parent["name"]}
                    if str(info["class"]).lower() == "staticmeshcomponent":
                        # A mesh component with no mesh is invisible (B14/A9): say how to make it visible.
                        result["hint"] = ("A StaticMeshComponent without a StaticMesh is INVISIBLE: set its mesh with "
                                          "ue_set_blueprint_property(blueprint_path='/Game/.../BP_Name', "
                                          "component_name='%s', property_name='StaticMesh', "
                                          "value='/Engine/BasicShapes/Cube.Cube')" % info["name"])
                    if _dup is not None:
                        # B14: a second PointLightComponent was added next to an existing one (the template then
                        # used the first). Tell the model instead of silently stacking duplicates.
                        result["existing_same_class"] = {"name": _dup["name"], "class": _dup["class"]}
                        result["warning"] = ("The Blueprint already has %s '%s': a second %s was added. If the logic or a "
                                             "template was meant for the existing component, use '%s' as component_name "
                                             "(or remove the duplicate with ue_bp_components action=remove)."
                                             % (_dup["class"], _dup["name"], info["class"], _dup["name"]))
                    changed = True
    elif act in ("remove", "rename", "attach"):
        target = _find(items, component_name)
        if target is None:
            result = {"error": "Component not found: %s. Available: %s" % (component_name, ", ".join(names))}
        elif target["inherited"]:
            result = {"error": "Component %s is inherited from the parent class: it cannot be removed/renamed here" % target["name"]}
        elif act == "remove":
            sds.delete_subobject(handles[0], target["handle"], bp)
            result = {"removed": target["name"]}
            changed = True
        elif act == "rename":
            if not new_name:
                result = {"error": "new_name is required"}
            else:
                ok = sds.rename_subobject(target["handle"], unreal.Text(new_name))
                result = {"renamed": target["name"], "to": new_name} if ok else {"error": "UE refused the rename (name taken?)"}
                changed = bool(ok)
        else:
            parent = _find(items, parent_name)
            if parent is None:
                result = {"error": "New parent not found: %s. Available: %s" % (parent_name, ", ".join(names))}
            else:
                ok = sds.attach_subobject(parent["handle"], target["handle"])
                result = {"attached": target["name"], "to": parent["name"]} if ok else {"error": "UE refused to attach (the parent must be a SceneComponent)"}
                changed = bool(ok)
    else:
        result = {"error": "action: list | add | remove | rename | attach"}

    if changed:
        _compile_and_save_blueprint(bp)
        items = [_info(h) for h in sds.k2_gather_subobject_data_for_blueprint(bp)]
        result["components_now"] = [it["name"] for it in items if not it["is_actor"]]
    _output(result)
'''

# Without the plugin: only what the standard BlueprintEditorLibrary can do.
VARIABLES_FALLBACK_SCRIPT = r'''
bp = _load_blueprint(blueprint_path)
BEL = unreal.BlueprintEditorLibrary
if not bp:
    _output({"error": "Blueprint not found: " + _normalize_game_path(blueprint_path)})
elif (action or "").lower() != "add" or not hasattr(BEL, "add_member_variable") or not hasattr(BEL, "get_basic_type_by_name"):
    _output({"error": _PIXIE_MISSING})
else:
    t = (var_type or "").strip().lower()
    basic = {"bool": "bool", "boolean": "bool", "int": "int", "integer": "int", "int64": "int64", "float": "real",
             "double": "real", "real": "real", "byte": "byte", "name": "name", "string": "string", "text": "text"}
    structs = {"vector": unreal.Vector, "rotator": unreal.Rotator, "transform": unreal.Transform,
               "linearcolor": unreal.LinearColor, "vector2d": unreal.Vector2D}
    pin = None
    if t in basic:
        pin = BEL.get_basic_type_by_name(basic[t])
    elif t in structs and hasattr(BEL, "get_struct_type"):
        pin = BEL.get_struct_type(structs[t].static_struct())
    if pin is None:
        _output({"error": "Without PixieBridge only simple types can be added (bool, int, float, string, name, text, vector, rotator, transform). " + _PIXIE_MISSING})
    else:
        ok = BEL.add_member_variable(bp, unreal.Name(name), pin)
        _compile_and_save_blueprint(bp)
        _output({"added": name, "type": t} if ok else {"error": "UE refused the variable (name taken?)"})
'''

FUNCTIONS_FALLBACK_SCRIPT = r'''
bp = _load_blueprint(blueprint_path)
BEL = unreal.BlueprintEditorLibrary
act = (action or "").lower()
if not bp:
    _output({"error": "Blueprint not found: " + _normalize_game_path(blueprint_path)})
elif act == "add" and hasattr(BEL, "add_function_graph"):
    g = BEL.add_function_graph(bp, name)
    _compile_and_save_blueprint(bp)
    _output({"added_function": g.get_name() if g else name, "note": "function parameters and logic can only be set with PixieBridge"})
elif act == "remove" and hasattr(BEL, "remove_function_graph"):
    BEL.remove_function_graph(bp, unreal.Name(name))
    _compile_and_save_blueprint(bp)
    _output({"removed_function": name})
elif act == "rename" and hasattr(BEL, "find_graph") and hasattr(BEL, "rename_graph"):
    g = BEL.find_graph(bp, name)
    if g is None:
        _output({"error": "Function not found: " + name})
    else:
        BEL.rename_graph(g, new_name)
        _compile_and_save_blueprint(bp)
        _output({"renamed": name, "to": new_name})
else:
    _output({"error": _PIXIE_MISSING})
'''

MANAGE_SCRIPT = r'''
bp = _load_blueprint(blueprint_path)
act = (action or "").lower()
if not bp:
    _output({"error": "Blueprint not found: " + _normalize_game_path(blueprint_path)})
elif act == "reparent":
    cls = _pixie_class(parent_class)
    if cls is None:
        _output({"error": "New parent class not found: " + str(parent_class)})
    else:
        unreal.BlueprintEditorLibrary.reparent_blueprint(bp, cls)
        _compile_and_save_blueprint(bp)
        _output({"reparented": _normalize_game_path(blueprint_path), "parent": cls.get_name()})
elif act == "duplicate":
    dst = _normalize_game_path(new_path)
    if not new_path or unreal.EditorAssetLibrary.does_asset_exist(dst):
        _output({"error": "Give a free new_path like /Game/Folder/BP_Copy"})
    else:
        copy = unreal.EditorAssetLibrary.duplicate_asset(_normalize_game_path(blueprint_path), dst)
        if copy:
            unreal.EditorAssetLibrary.save_asset(dst, only_if_is_dirty=False)
        _output({"duplicated_to": dst} if copy else {"error": "UE could not duplicate the asset"})
elif act == "open":
    unreal.get_editor_subsystem(unreal.AssetEditorSubsystem).open_editor_for_assets([bp])
    _output({"opened": _normalize_game_path(blueprint_path)})
elif act in ("add_interface", "remove_interface", "list_interfaces"):
    data = _pixie_exec({"cmd": "interfaces", "blueprint": blueprint_path,
                        "action": {"add_interface": "add", "remove_interface": "remove"}.get(act, "list"),
                        "interface": interface or ""})
    if data.get("ok") and act != "list_interfaces":
        _compile_and_save_blueprint(bp)
    _pixie_emit(data)
else:
    _output({"error": "action: reparent | duplicate | open | add_interface | remove_interface | list_interfaces | plugin_status | install_plugin"})
'''

# ---------------------------------------------------------------------------
# Host side
# ---------------------------------------------------------------------------


def _run(script: str, _transact: bool = True, _max_output: int | None = _OUTPUT_LIMIT, **kwargs: Any) -> str:
    """Runs a script in UE and formats the reply (with a higher limit than the general tools).

    _transact=False is for plugin calls: the plugin opens its own undoable transaction
    titled undo_title and does not need an outer wrapper.
    """
    prepared = _prepare_script(_helpers() + "\n" + script, kwargs)
    # Decide by the script itself: the shared helpers contain save_asset, but they are not always called.
    transact = _transact and not _needs_plain_run(script)
    try:
        data = get_bridge().run(prepared, transact=transact)
    except Exception as exc:
        return f"❌ UE5 error: {exc}"
    if not data.get("success", True):
        return format_failure(data, _OUTPUT_LIMIT)

    text = _normalize_ue_output(data.get("output") if data.get("output") is not None else data.get("result", ""))
    if not text:
        return "OK (no output)"
    payload_error = _payload_error_from_text(text)
    if payload_error:
        return f"❌ UE5: {payload_error[:_OUTPUT_LIMIT]}"

    prefix = "✅ UE5:\n"
    compile_errors = _compile_errors(text)
    if compile_errors:
        prefix = (
            "⚠️ UE5: the changes were applied, but the Blueprint does NOT compile. Fix the errors "
            "(with the next ue_bp_graph_edit) and do not tell the user it worked until they are gone:\n"
        )
    else:
        payload_warning = _payload_warning_from_text(text)
        if payload_warning:
            prefix = ("⚠️ UE5: the Blueprint action ran, but read this warning and tell the user what is not as "
                      f"expected: {payload_warning[:400]}\n")
    if _max_output is not None and len(text) > _max_output:
        text = text[:_max_output] + "\n… (output truncated: use offset/limit or node)"
    return prefix + text


def _compile_errors(text: str) -> list[str]:
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            continue
        comp = obj.get("compile") if isinstance(obj, dict) else None
        if isinstance(comp, dict):
            return list(comp.get("errors") or [])
    return []


def _plugin(request: dict[str, Any], save_after: bool = False) -> str:
    title = UNDO_TITLE.get()
    if title and "undo_title" not in request:
        request = {**request, "undo_title": title}
    result = _run(PLUGIN_CALL_SCRIPT, _transact=False, request_json=json.dumps(request, ensure_ascii=False),
                  save_after=save_after)
    if request.get("cmd") in ("components", "describe"):
        result = _dedupe_component_lists(result)
    return _with_auto_install(result)


def _dedupe_component_lists(text: str) -> str:
    """The SubobjectData walk right after a structural change returns every component twice (the Blueprint's node and
    its freshly compiled template): components_now read «LampLight, LampLight, TriggerBox, TriggerBox» and the model
    added/removed «duplicates» that did not exist (UE 5.5 run B2.1/B2.5, reproduced on 5.8). Same name = one row."""
    lines = str(text or "").splitlines()
    for i in range(len(lines) - 1, -1, -1):
        line = lines[i].strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(obj, dict):
            return text
        changed = False
        names = obj.get("components_now")
        if isinstance(names, list):
            unique = list(dict.fromkeys(str(n) for n in names))
            changed = changed or len(unique) != len(names)
            obj["components_now"] = unique
        rows = obj.get("components")
        if isinstance(rows, list) and all(isinstance(r, dict) for r in rows):
            seen, unique_rows = set(), []
            for row in rows:
                key = (str(row.get("name", "")), str(row.get("class", "")))
                if key in seen:
                    continue
                seen.add(key)
                unique_rows.append(row)
            changed = changed or len(unique_rows) != len(rows)
            obj["components"] = unique_rows
        if changed:
            lines[i] = json.dumps(obj, ensure_ascii=False)
            return "\n".join(lines)
        return text
    return text


def _with_auto_install(result: str) -> str:
    """The plugin is missing: install it for the running editor's version right away (once per session)
    and tell the model what happened, instead of sending the user to press a button."""
    global _auto_install_tried
    if PLUGIN_MISSING[:40] not in result or _auto_install_tried:
        return result
    _auto_install_tried = True
    try:
        outcome = _install_plugin()
    except Exception as exc:  # never break the original reply
        outcome = f"❌ automatic install failed: {exc}"
    return f"{result}\n[Pixie auto-install of PixieBridge: {outcome}]"


def set_component_default(blueprint_path: str, component_name: str, property_name: str, value: Any) -> str:
    """Default value of a component property in a Blueprint (used by templates)."""
    from ue_tools import ue_set_blueprint_property
    text = value if isinstance(value, str) else json.dumps(value)
    return ue_set_blueprint_property(blueprint_path, property_name, text, component_name)


# Exec outputs of nodes that already exist in the graph (reused events) keep their old wire:
# a K2 exec output holds ONE link, and connecting a new one silently cuts the user's logic.
_EXEC_ALIASES = {"then", "out", "execout", "next"}
_REUSED_KINDS = {"event", "componentevent", "enhancedinput", "enhancedinputaction", "inputaction"}


def _norm(text: Any) -> str:
    return "".join(ch for ch in str(text or "").lower() if ch not in " _-")


def _graph_nodes(blueprint: str, graph: str) -> list[dict] | None:
    """Complete machine-readable graph for either link protection or template verification."""
    nodes: list[dict] = []
    seen: set[str] = set()
    offset = 0
    expected_total = None
    # The plugin limits each page to 150 nodes. Machine consumers must not use the
    # UI/model output cap; otherwise large JSON is silently truncated.
    for _ in range(200):
        text = _run(PLUGIN_CALL_SCRIPT, _transact=False, _max_output=None, save_after=False,
                    request_json=json.dumps({"cmd": "read_graph", "blueprint": blueprint,
                     "graph": graph, "limit": 150, "offset": offset}, ensure_ascii=False))
        if text.lstrip().startswith("\u274c"):
            return None
        data = None
        for line in reversed(text.splitlines()):
            if line.strip().startswith("{"):
                try:
                    data = json.loads(line)
                    break
                except (ValueError, TypeError):
                    continue
        if not isinstance(data, dict) or data.get("ok") is False:
            return None
        page = data.get("nodes")
        total = data.get("total_nodes")
        if (not isinstance(page, list) or not isinstance(total, int) or total < 0
                or (expected_total is not None and total != expected_total)):
            return None
        expected_total = total
        for node in page:
            if not isinstance(node, dict) or not isinstance(node.get("pins"), list):
                return None
            nid = str(node.get("id") or "").lower()
            if not nid or nid in seen:
                return None
            seen.add(nid)
            nodes.append(node)
        nxt = data.get("next_offset")
        if nxt is None:
            return nodes if len(nodes) == total else None
        if not page or nxt != offset + len(page) or nxt >= total:
            return None
        offset = nxt
    return None


def _event_matches(node: dict, op: dict) -> bool:
    kind = _norm(op.get("kind"))
    if kind == "componentevent":
        return bool(node.get("component")) and _norm(node.get("component")) == _norm(op.get("component")) \
            and _norm(node.get("event")) == _norm(op.get("event"))
    if node.get("component") or not node.get("event"):
        return False
    have = _norm(node["event"])
    want = _norm(str(op.get("event") or "").replace("Event ", "", 1))
    return bool(want) and have in (want, "receive" + want, "k2" + want, "k2on" + want)


def _exec_out_links(node: dict, pin: str) -> tuple[str, list[str]] | None:
    """(pin name, its links) of an exec output of an existing node that already has a wire."""
    want = _norm(pin)
    outs = [p for p in node.get("pins") or [] if p.get("d") == "out" and "exec" in str(p.get("t", "")).lower()]
    for p in outs:
        if _norm(p.get("n")) == want or _norm(p.get("label")) == want or (want in _EXEC_ALIASES and p is outs[0]):
            return (str(p.get("n")), list(p.get("to") or [])) if p.get("to") else None
    return None


def protect_existing_links(ops: list[dict], nodes_loader) -> tuple[list[dict], list[str]]:
    """Rewrites connect ops that start at an already-wired exec output of an EXISTING node so the old wire
    survives: ev.then → Sequence(then_0 → old target, then_1 → new target). Returns (ops, notes).
    nodes_loader() returns the graph's nodes (called at most once, only when needed)."""
    new_refs: dict[str, dict] = {}
    for op in ops:
        if isinstance(op, dict) and _norm(op.get("op")) in ("addnode", "add") and op.get("ref"):
            new_refs[str(op["ref"]).lower()] = op
    disconnected = {str(op.get("pin") or op.get("from") or "").lower() for op in ops
                    if isinstance(op, dict) and _norm(op.get("op")) in ("disconnect", "unlink", "breaklinks")}
    # Nodes this same batch removes: an old wire into one of them is not «logic to keep». UE 5.9 run G1.6: replacing
    # Print String with a new node got a Sequence whose then_0 still pointed at the removed node, and the batch failed.
    removed = {str(op.get("node") or op.get("id") or op.get("ref") or "").lower() for op in ops
               if isinstance(op, dict) and _norm(op.get("op")) in ("removenode", "deletenode", "remove", "delete")}
    removed.discard("")
    candidates = []
    for index, op in enumerate(ops):
        if not isinstance(op, dict) or _norm(op.get("op")) not in ("connect", "link"):
            continue
        src = str(op.get("from") or "")
        node_part, _, pin_part = src.partition(".")
        if not pin_part or src.lower() in disconnected:
            continue
        added = new_refs.get(node_part.lower())
        if added is not None and _norm(added.get("kind")) not in _REUSED_KINDS:
            continue  # a brand-new node: nothing to protect
        candidates.append((index, node_part, pin_part, added))
    if not candidates:
        return ops, []
    nodes = nodes_loader()
    if nodes is None:
        raise ValueError("could not read the complete graph; existing connections cannot be verified")
    if not nodes:
        return ops, []
    by_id = {str(n.get("id", "")).lower(): n for n in nodes}
    out, notes = list(ops), []
    inserts: list[tuple[int, list[dict]]] = []
    # Group the connects by the wired exec output they start from: one output may feed several new nodes.
    groups: dict[tuple[str, str], dict] = {}
    for index, node_part, pin_part, added in candidates:
        if added is None:
            exact = by_id.get(node_part.lower())
            matches = ([exact] if exact else [n for nid, n in by_id.items()
                        if len(node_part) >= 4 and nid.startswith(node_part.lower())])
            if len(matches) != 1:
                raise ValueError(f"source node {node_part} not found or ambiguous; read the graph and use its exact id")
            node = matches[0]
        elif _norm(added.get("kind")) in ("enhancedinput", "enhancedinputaction", "inputaction"):
            action = str(added.get("action") or "").split(".")[0].lower()
            enhanced = [n for n in nodes if _norm(n.get("kind")) in ("enhancedinput", "enhancedinputaction", "inputaction")]
            # Current bundled plugins do not serialize the InputAction asset path.
            # If a potentially reused output is wired, never guess from its localized title.
            # Connecting from an explicitly identified node ID remains supported.
            ambiguous = [n for n in enhanced if not n.get("action") and _exec_out_links(n, pin_part)]
            if ambiguous:
                raise ValueError("an existing Enhanced Input output is wired and its action path cannot be verified; use ue_bp_graph_read and connect from the exact existing node ID")
            matches = [n for n in enhanced if n.get("action") and str(n["action"]).split(".")[0].lower() == action]
            if len(matches) > 1:
                raise ValueError("more than one Enhanced Input node matched the action")
            node = matches[0] if matches else None
        else:
            matches = [n for n in nodes if _event_matches(n, added)]
            if len(matches) > 1:
                raise ValueError("existing event identity is ambiguous; use its exact graph node ID")
            node = matches[0] if matches else None
        if node is None:
            continue
        wired = _exec_out_links(node, pin_part)
        if wired and removed:
            kept = [t for t in wired[1] if str(t).partition(".")[0].lower() not in removed]
            wired = (wired[0], kept) if kept else None
        if not wired:
            continue
        if len(wired[1]) != 1:
            raise ValueError("existing execution output has multiple links; explicitly read its wiring before editing")
        key = (str(node.get("id")), _norm(pin_part))
        group = groups.setdefault(key, {"node": node, "node_part": node_part, "wired": wired, "indexes": []})
        group["indexes"].append(index)
    for number, group in enumerate(groups.values(), start=1):
        node, node_part = group["node"], group["node_part"]
        pin_name, links = group["wired"]
        indexes = group["indexes"]
        # Outputs needed: the old wire + every new connect. A chain of Sequences gives as many as needed:
        # seq0.then_0 = old, seq0.then_1 -> seq1 ... the last Sequence's then_1 = the last new connect.
        count = len(indexes) + 1
        seqs = [f"pxseq{number}_{i}_{node_part}".lower() for i in range(count - 1)]
        pos = node.get("pos") or [0, 0]
        pre = []
        for i, seq in enumerate(seqs):
            pre.append({"op": "add_node", "ref": seq, "kind": "sequence", "pos": [pos[0] + 240 + 220 * i, pos[1] + 120]})
        pre.append({"op": "connect", "from": f"{node_part}.{pin_name}", "to": f"{seqs[0]}.execute"})
        for i in range(len(seqs) - 1):
            pre.append({"op": "connect", "from": f"{seqs[i]}.then_1", "to": f"{seqs[i + 1]}.execute"})
        pre += [{"op": "connect", "from": f"{seqs[0]}.then_0", "to": target} for target in links[:1]]
        for j, index in enumerate(indexes, start=1):
            slot = f"{seqs[j]}.then_0" if j < len(seqs) else f"{seqs[-1]}.then_1"
            out[index] = {**out[index], "from": slot}
        inserts.append((indexes[0], pre))
        notes.append(f"{node.get('title') or node_part}.{pin_name} was already wired: kept the old logic "
                     f"(Sequence: then_0 = old, the next outputs = new)")
    for index, pre in sorted(inserts, reverse=True):
        out[index:index] = pre
    if inserts:
        first = min(i for i, _ in inserts)
        added = sum(len(p) for _, p in inserts)
        notes[-1] += (f"; {added} helper op(s) were inserted before your op #{first}, so an error about «op #N» "
                      f"with N ≥ {first} means your op #(N-{added}) or an inserted Sequence op")
    return out, notes


def _s(args: dict, key: str, default: str = "") -> str:
    value = args.get(key, default)
    return default if value is None else str(value).strip()


def _flag(args: dict, key: str) -> bool | None:
    if key not in args or args[key] is None or args[key] == "":
        return None
    return truthy(args[key])


def _json_value(raw: Any) -> Any:
    """Turns a string from the model into a JSON value: '5' -> 5, '[1,2,3]' -> list, 'true' -> True."""
    if not isinstance(raw, str):
        return raw
    text = raw.strip()
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return raw


def _split_top_level(text: str, sep: str = ",") -> list[str]:
    parts, depth, cur = [], 0, []
    for ch in text:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return [p.strip() for p in parts if p.strip()]


def _params(raw: Any) -> list[dict[str, str]] | None:
    """'Damage:float, Target:object:Actor' or JSON [{"name","type"}] -> [{"name","type"}]."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, list):
        return raw
    text = str(raw).strip()
    if text.startswith("["):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
    out = []
    for part in _split_top_level(text):
        name, _, typ = part.partition(":")
        out.append({"name": name.strip(), "type": typ.strip() or "float"})
    return out


def _require_bp(args: dict) -> str | None:
    if not _s(args, "blueprint_path"):
        return "❌ Give blueprint_path (/Game/.../BP_Name). Do not know the path? Use ue_find_assets first."
    return None


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


def _keep_install_note(plugin_result: str, fallback: str) -> str:
    """The fallback answer replaces the plugin's, but the auto-install note must reach the model."""
    marker = "[Pixie auto-install of PixieBridge:"
    idx = plugin_result.find(marker)
    return fallback if idx == -1 else f"{fallback}\n{plugin_result[idx:]}"


_LEVEL_NAME = re.compile(r"/(lvl|l|map|level)_[^/]*$", re.IGNORECASE)
_LEVEL_DIRS = ("/maps/", "/levels/", "/level/")
_LEVEL_PARENTS = ("world", "level", "map", "umap", "worldsettings")


def _level_path_reason(path: str, parent: str) -> str:
    """Why this ue_bp_create call is really a level ('' when it is an ordinary Blueprint path)."""
    if parent in _LEVEL_PARENTS:
        return f"parent_class={parent}"
    low = (path or "").replace("\\", "/").strip().lower()
    if low.endswith(".umap"):
        return ".umap"
    for folder in _LEVEL_DIRS:
        if folder in low:
            return folder.strip("/")
    if _LEVEL_NAME.search(low):
        return "level name"
    return ""


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_create(args: dict) -> str:
    if not _s(args, "asset_path"):
        return "❌ Give asset_path, e.g. /Game/Blueprints/BP_Door."
    parent = _s(args, "parent_class", "Actor").strip().lower()
    path = _s(args, "asset_path")
    reason = _level_path_reason(path, parent)
    if reason:
        return ("❌ This is a level, not a Blueprint: nothing was created "
                f"(looks like a level: {reason}). Put Blueprints outside Maps/Levels folders "
                "(e.g. /Game/Blueprints/BP_Name), or make a new level with "
                f"ue_load_level level_path={path} create=true (template basic, empty or open_world).")
    return _run(
        CREATE_BLUEPRINT_SCRIPT,
        asset_path=_s(args, "asset_path"),
        parent_class=_s(args, "parent_class", "Actor"),
        open_editor=bool(_flag(args, "open_editor")),
    )


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_describe(args: dict) -> str:
    if err := _require_bp(args):
        return err
    path = _s(args, "blueprint_path")
    result = _plugin({"cmd": "describe", "blueprint": path})
    if PLUGIN_MISSING[:40] in result:
        return _keep_install_note(result, _run(DESCRIBE_FALLBACK_SCRIPT, blueprint_path=path))
    return result


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_components(args: dict) -> str:
    if err := _require_bp(args):
        return err
    action = _s(args, "action", "list").lower()
    req: dict[str, Any] = {"cmd": "components", "blueprint": _s(args, "blueprint_path"), "action": action}
    for key, field in (("component_name", "name"), ("component_class", "class"), ("parent", "parent"),
                       ("new_name", "new_name")):
        if _s(args, key):
            req[field] = _s(args, key)
    result = _plugin(req, save_after=action != "list")
    if plugin_cannot(result):
        # No plugin: UE's Python SubobjectData API can still add components on 5.1+ (UE 5.0 loses the native
        # handle pointer in Python, which is why the plugin has a C++ components command).
        return _keep_install_note(result, _run(
            COMPONENTS_SCRIPT,
            blueprint_path=_s(args, "blueprint_path"),
            action=action,
            component_name=_s(args, "component_name"),
            component_class=_s(args, "component_class"),
            parent_name=_s(args, "parent"),
            new_name=_s(args, "new_name"),
        ))
    return result


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_variables(args: dict) -> str:
    if err := _require_bp(args):
        return err
    action = _s(args, "action", "list").lower()
    req: dict[str, Any] = {"cmd": "variables", "blueprint": _s(args, "blueprint_path"), "action": action}
    for key in ("name", "type", "new_name", "category", "tooltip"):
        if _s(args, key):
            req[key] = _s(args, key)
    for key in ("instance_editable", "expose_on_spawn", "read_only", "replicated"):
        flag = _flag(args, key)
        if flag is not None:
            req[key] = flag
    if "default" in args and args["default"] not in (None, ""):
        req["default"] = _json_value(args["default"])
    if action != "list" and not req.get("name"):
        return "❌ Give the variable name."
    if (action.replace("-", "_") in ("update", "set_default", "setdefault") and "default" in req
            and isinstance(req["default"], (int, float, bool, str)) and UNDO_TITLE.get()):
        # PixieBridge writes the new default AFTER closing its undo step, so «верни как было» undid nothing and the
        # value stayed (UE 5.9 run G1.3, reproduced: update 360 → undo ok → still 360). The value goes in through
        # Python inside Pixie's own transaction instead; flags/category/etc. still go through the plugin.
        value = req.pop("default")
        others = {k for k in req if k not in ("cmd", "blueprint", "action", "name")}
        if others:
            flags = _plugin(req, save_after=True)
            if _failed_text(flags):
                return flags
        set_res = _run(SET_VAR_DEFAULT_SCRIPT, blueprint_path=req["blueprint"], var_name=req["name"],
                       value_json=json.dumps(value, ensure_ascii=False))
        if not _failed_text(set_res):
            return set_res
        req["default"] = value   # the property could not be set from Python: the plugin path as before
    result = _plugin(req, save_after=action != "list")
    if PLUGIN_MISSING[:40] in result:
        return _keep_install_note(result, _run(VARIABLES_FALLBACK_SCRIPT, blueprint_path=req["blueprint"], action=action,
                                               name=req.get("name", ""), var_type=req.get("type", "")))
    return result


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_functions(args: dict) -> str:
    if err := _require_bp(args):
        return err
    action = _s(args, "action", "list").lower()
    req: dict[str, Any] = {"cmd": "functions", "blueprint": _s(args, "blueprint_path"), "action": action}
    for key in ("name", "new_name", "param", "type", "direction", "category", "description"):
        if _s(args, key):
            req[key] = _s(args, key)
    for key in ("inputs", "outputs"):
        parsed = _params(args.get(key))
        if parsed:
            req[key] = parsed
    pure = _flag(args, "pure")
    if pure is not None:
        req["pure"] = pure
    if action != "list" and not req.get("name"):
        return "❌ Give the name of the function/dispatcher/graph."
    result = _plugin(req, save_after=action != "list")
    if PLUGIN_MISSING[:40] in result:
        return _keep_install_note(result, _run(FUNCTIONS_FALLBACK_SCRIPT, blueprint_path=req["blueprint"], action=action,
                                               name=req.get("name", ""), new_name=req.get("new_name", "")))
    return result


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_find_nodes(args: dict) -> str:
    query = _s(args, "query")
    if not query:
        return "❌ Give the query in English: 'print string', 'set timer', 'line trace', 'overlap', 'delay'."
    req: dict[str, Any] = {"cmd": "find_nodes", "query": query, "limit": int(args.get("limit") or 15)}
    for src, dst in (("blueprint_path", "blueprint"), ("kind", "kind"), ("target_class", "target_class")):
        if _s(args, src):
            req[dst] = _s(args, src)
    result = _plugin(req)
    if _failed_text(result) or PLUGIN_MISSING[:40] in result:
        return result
    try:
        extra = _run(FIND_MEMBER_PROPS_SCRIPT, query=query, target_class=_s(args, "target_class"))
    except Exception:
        return result
    if "member_properties" in str(extra) and not _failed_text(extra):
        result += ("\nProperties of OTHER classes (add them with {\"op\": \"add_node\", \"kind\": \"variable_set\"|\"variable_get\", "
                   "\"variable\": <property>, \"target_class\": <class>} and wire the component/actor into the Target "
                   "pin, e.g. Get CharacterMovement → Set MaxWalkSpeed):\n" + str(extra).split("\n", 1)[-1])
    return result


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_graph_read(args: dict) -> str:
    if err := _require_bp(args):
        return err
    req: dict[str, Any] = {
        "cmd": "read_graph",
        "blueprint": _s(args, "blueprint_path"),
        "graph": _s(args, "graph", "EventGraph"),
        "offset": int(args.get("offset") or 0),
        "limit": int(args.get("limit") or 40),
    }
    if _s(args, "node"):
        req["node"] = _s(args, "node")
    return _plugin(req)


_OPS_EXAMPLE = (
    '[{"op":"add_node","ref":"ev","kind":"event","event":"BeginPlay"},'
    '{"op":"add_node","ref":"p","kind":"call_function","function":"KismetSystemLibrary.PrintString","pins":{"InString":"Hello"}},'
    '{"op":"connect","from":"ev.then","to":"p.execute"}]'
)


# Where models put the Input Action of an enhanced_input node instead of "action" (UE 5.6 stress run D1.1: twice
# "Input Action '' not found", the path sat in a nested "params" object / an "input_action" key).
_ENHANCED_INPUT_KINDS = ("enhancedinput", "enhancedinputaction", "inputaction")
_ACTION_KEY_ALIASES = ("input_action", "action_path", "inputaction", "input_action_path", "ia", "asset", "asset_path",
                       "path")


def normalize_ops(ops: list) -> list:
    """Flatten an op's nested params OBJECT into the op (a custom_event's params LIST stays) and move the Input
    Action of an enhanced_input node to its real key. The plugin reads only top-level keys."""
    out = []
    for op in ops:
        if isinstance(op, dict):
            op = dict(op)
            nested = op.get("params")
            if isinstance(nested, dict):
                op.pop("params")
                for key, value in nested.items():
                    op.setdefault(key, value)
            if _norm(op.get("kind")) in _ENHANCED_INPUT_KINDS and not str(op.get("action") or "").strip():
                for key in _ACTION_KEY_ALIASES:
                    value = op.get(key)
                    if isinstance(value, str) and value.strip():
                        op["action"] = value.strip()
                        break
            if _norm(op.get("kind")) in ("variableget", "variableset", "get", "set") and not op.get("variable"):
                # {"name": "MaxWalkSpeed"} / {"property": ...}: the plugin reads «variable» only and failed with
                # «variable '' not found» (live check of the sprint recipe on UE 5.9).
                for key in ("name", "property", "var", "variable_name", "property_name"):
                    value = op.get(key)
                    if isinstance(value, str) and value.strip():
                        op["variable"] = value.strip()
                        break
        out.append(op)
    return out


def _spawn_transform_pins(op: dict) -> dict:
    """Move location/rotation/scale given on a spawn_actor op (top-level or pins) into a MakeTransform pin set.

    Live UE 5.8 run: the model asked for pins {"SpawnTransform.Location": [x,y,z]} and the plugin refused
    (there is no SpawnTransform.Location pin: SpawnTransform is a Transform struct). Turning those values into
    KismetMathLibrary.MakeTransform right here makes the common SpawnActor request work on the first try.
    """
    pins = dict(op.get("pins") or {}) if isinstance(op.get("pins"), dict) else {}
    tf: dict[str, Any] = {}
    for key in list(pins):
        low = str(key).strip().lower().replace(" ", "").replace("_", "")
        value = pins[key]
        if low in ("spawntransform.location", "spawnlocation", "location", "spawntransformlocation"):
            tf["Location"] = value
            pins.pop(key)
        elif low in ("spawntransform.rotation", "spawnrotation", "rotation", "rotator", "spawntransformrotation"):
            tf["Rotation"] = value
            pins.pop(key)
        elif low in ("spawntransform.scale", "spawnscale", "scale", "transformscale", "spawntransformscale"):
            tf["Scale"] = value
            pins.pop(key)
        elif low == "spawntransform":
            if isinstance(value, dict):
                for sub_key, sub_val in value.items():
                    sub = str(sub_key).strip().lower()
                    if sub in ("location", "rotation", "scale"):
                        tf[sub.capitalize()] = sub_val
                pins.pop(key)
            elif isinstance(value, (list, tuple)) or (isinstance(value, str) and value.strip()):
                tf["Location"] = value
                pins.pop(key)
    for src, dst in (("location", "Location"), ("spawn_location", "Location"), ("spawnlocation", "Location"),
                     ("rotation", "Rotation"), ("rotator", "Rotation"), ("spawn_rotation", "Rotation"),
                     ("scale", "Scale"), ("spawn_scale", "Scale")):
        if src in op:
            tf[dst] = op.pop(src)
    if pins:
        op["pins"] = pins
    else:
        op.pop("pins", None)
    return tf


def expand_spawn_actor_ops(ops: list) -> list:
    """Inserts KismetMathLibrary.MakeTransform (wired to SpawnTransform) when a spawn_actor op carries location/rotation."""
    if not isinstance(ops, list):
        return ops
    refs = {str(op.get("ref") or "") for op in ops if isinstance(op, dict)}
    explicit = set()
    for op in ops:
        if isinstance(op, dict) and _norm(op.get("op")) in ("connect", "link", "wire"):
            target = str(op.get("to") or "")
            if target.lower().endswith(".spawntransform") and "." in target:
                explicit.add(target.rsplit(".", 1)[0].lower())
    out: list = []
    for op in ops:
        if not (isinstance(op, dict) and _norm(op.get("kind")) == "spawnactor"):
            out.append(op)
            continue
        spawn = dict(op)
        ref = str(spawn.get("ref") or "").strip()
        if not ref or ref.lower() in explicit:
            out.append(spawn)
            continue
        tf = _spawn_transform_pins(spawn)
        if not tf:
            out.append(spawn)
            continue
        tf_ref, n = f"pixie_tf_{ref}", 2
        while tf_ref in refs:
            tf_ref, n = f"pixie_tf_{ref}_{n}", n + 1
        refs.add(tf_ref)
        out.append(spawn)
        out.append({"op": "add_node", "ref": tf_ref, "kind": "call_function",
                    "function": "KismetMathLibrary.MakeTransform", "pins": tf})
        out.append({"op": "connect", "from": f"{tf_ref}.ReturnValue", "to": f"{ref}.SpawnTransform"})
    return out


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_graph_edit(args: dict) -> str:
    if err := _require_bp(args):
        return err
    raw = args.get("ops")
    ops = raw
    if isinstance(raw, str):
        try:
            ops = json.loads(raw)
        except json.JSONDecodeError as exc:
            return f"❌ ops is invalid JSON ({exc}). Example: {_OPS_EXAMPLE}"
    if isinstance(ops, dict):
        ops = [ops]
    if not isinstance(ops, list) or not ops:
        return f"❌ ops must be a JSON array of operations. Example: {_OPS_EXAMPLE}"
    ops = normalize_ops(ops)
    ops = expand_spawn_actor_ops(ops)
    for index, op in enumerate(ops):
        if isinstance(op, dict) and _norm(op.get("kind")) in _ENHANCED_INPUT_KINDS and not str(op.get("action") or "").strip():
            return (f"❌ op #{index}: an enhanced_input node needs \"action\" = the Input Action path, e.g. "
                    '{"op":"add_node","ref":"ia","kind":"enhanced_input","action":"/Game/Input/Actions/IA_Jump"} '
                    "(find it with ue_find_assets class_filter=InputAction). Nothing was changed.")
    blueprint, graph = _s(args, "blueprint_path"), _s(args, "graph", "EventGraph")
    notes: list[str] = []
    if _flag(args, "keep_existing_links") is not False:
        try:
            ops, notes = protect_existing_links(ops, lambda: _graph_nodes(blueprint, graph))
        except Exception as exc:
            return f"\u274c Blueprint graph edit was NOT STARTED: {exc}. Existing links were not changed."
    req = {
        "cmd": "edit_graph",
        "blueprint": blueprint,
        "graph": graph,
        "ops": ops,
        "atomic": bool(notes) or _flag(args, "atomic") is not False,
        "compile": _flag(args, "compile") is not False,
    }
    result = _plugin(req, save_after=True)
    missing = _missing_node_ids(result)
    if missing and req["atomic"]:
        # Node ids change when the graph is edited elsewhere (the second brain edited the BP in the 5.8 live test,
        # then "op #2 failed: node 'c8727227' not found"). Removing or unlinking a node that is already gone is a
        # no-op: retry once without those ops; anything else needs the current ids.
        kept = [op for op in ops if not (_is_removal_op(op) and _op_node_ids(op) & missing)]
        if kept and len(kept) < len(ops):
            req["ops"] = kept
            result = _plugin(req, save_after=True)
            notes.append(f"skipped {len(ops) - len(kept)} remove/unlink op(s) for node(s) already gone: "
                         + ", ".join(sorted(missing)))
        elif result.lstrip().startswith("❌"):
            result += ("\nThe graph changed since you read it (node ids are not stable across edits). Call "
                       "ue_bp_graph_read again and rebuild the ops with the CURRENT node ids — nothing was changed.")
    if notes and not result.lstrip().startswith("❌"):
        result += "\nNote: " + "; ".join(notes)
    return result


def _missing_node_ids(result: str) -> set[str]:
    import re
    return set(re.findall(r"node '([^']+)' not found in graph", str(result or "")))


def _is_removal_op(op) -> bool:
    return isinstance(op, dict) and _norm(op.get("op")) in ("removenode", "deletenode", "remove", "disconnect",
                                                            "unlink", "breaklinks")


def _op_node_ids(op) -> set[str]:
    ids = set()
    for key in ("node", "from", "to", "pin"):
        val = op.get(key) if isinstance(op, dict) else None
        if isinstance(val, str) and val:
            ids.add(val.split(".", 1)[0])
    return ids


def _install_plugin() -> str:
    """Voice version of the "Install plugin" button: the project and engine version come from the running UE."""
    import ue_versions

    status_text = _run(PLUGIN_STATUS_SCRIPT)
    try:
        status = json.loads(status_text.split("\n", 1)[1])
    except (IndexError, json.JSONDecodeError):
        return f"❌ Could not get the project data from UE: {status_text}"
    if status.get("plugin_installed"):
        return f"✅ PixieBridge is already running in this project: {json.dumps(status.get('plugin'), ensure_ascii=False)}"
    engine = ue_versions.major_minor(str(status.get("engine_version", "")))
    project = status.get("project_file") or status.get("project_dir") or ""
    ok, code, detail = ue_versions.install_plugin(project, engine)
    if ok:
        return (
            f"✅ PixieBridge copied to {detail}. Restart Unreal Editor (save your work!): after the restart "
            "graph logic, variables, functions and dispatchers become available."
        )
    if code == "no_package" and engine in ue_versions.available_versions() and ue_versions.plugin_source() is not None:
        import plugin_builder

        def done(ok_build, build_code, build_detail):
            if ok_build:
                ue_versions.install_plugin(project, engine)

        started = plugin_builder.start(engine, on_done=done)
        if started in ("started", "building"):
            return (
                f"⏳ PixieBridge for UE {engine} is being built on this PC (once, usually 2-5 minutes) and is installed into "
                "the project automatically when done. Tell the user: after that, restart Unreal Editor once; until then "
                "Blueprint graph edits are unavailable, everything else works."
            )
        reason = {"no_compiler": "Visual Studio with the 'Game development with C++' workload is needed to build it",
                  "no_engine": f"the UE {engine} engine folder was not found on this PC"}.get(started, "the build failed")
        return f"❌ PixieBridge for UE {engine} could not be built: {reason}. Details are on the Pixie home screen."
    if code == "no_package":
        return (
            f"❌ This Pixie build has no PixieBridge for UE {engine}. Supported versions: "
            f"{', '.join(ue_versions.available_versions())}. Tell the user the plugin for UE {engine} is not released yet."
        )
    if code == "locked":
        return (
            "❌ The plugin files are locked by a running Unreal Editor (an older PixieBridge is loaded). Ask the user to "
            "close the editor: Pixie's home screen installs the update by itself as soon as the files are free."
        )
    if code == "no_project":
        return f"❌ The project's .uproject was not found ({project})."
    return f"❌ Could not copy the plugin: {detail}"


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_manage(args: dict) -> str:
    action = _s(args, "action").lower()
    if action == "plugin_status":
        return _run(PLUGIN_STATUS_SCRIPT)
    if action == "install_plugin":
        return _install_plugin()
    if action in ("delete", "remove"):
        # 'удали блюпринт' (5.8 live test: action=remove was unsupported, so the model gave up or deleted files).
        import ue_tools
        target = _s(args, "blueprint_path")
        if not target:
            return "❌ Give blueprint_path: the /Game/... path of the Blueprint to delete."
        return ue_tools.ue_delete_asset(target, args.get("force", False))
    if err := _require_bp(args):
        return err
    return _run(
        MANAGE_SCRIPT,
        blueprint_path=_s(args, "blueprint_path"),
        action=action,
        parent_class=_s(args, "parent_class"),
        new_path=_s(args, "new_path"),
        interface=_s(args, "interface"),
    )


HANDLERS: dict[str, Callable[[dict], str]] = {
    "ue_bp_create": ue_bp_create,
    "ue_bp_describe": ue_bp_describe,
    "ue_bp_components": ue_bp_components,
    "ue_bp_variables": ue_bp_variables,
    "ue_bp_functions": ue_bp_functions,
    "ue_bp_find_nodes": ue_bp_find_nodes,
    "ue_bp_graph_read": ue_bp_graph_read,
    "ue_bp_graph_edit": ue_bp_graph_edit,
    "ue_bp_manage": ue_bp_manage,
}


def _template(args: dict) -> str:
    import ue_bp_templates
    return ue_bp_templates.ue_bp_template(args)


HANDLERS["ue_bp_template"] = _template


def run_tool(name: str, args: dict | None) -> str:
    handler = HANDLERS.get(name)
    if handler is None:
        return f"Unknown tool: {name}"
    try:
        return handler(dict(args or {}))
    except Exception as exc:  # a tool must not crash the Gemini session
        return f"❌ {name}: Pixie internal error: {exc}"


# ---------------------------------------------------------------------------
# Tool descriptions for Gemini (enums restrict the model to real actions)
# ---------------------------------------------------------------------------


def build_declarations(types: Any) -> list:
    S = types.Schema

    def string(desc: str = "", enum: list[str] | None = None):
        if enum:
            return S(type="STRING", format="enum", enum=enum, description=desc)
        return S(type="STRING", description=desc)

    def boolean(desc: str = ""):
        return S(type="BOOLEAN", description=desc)

    def integer(desc: str = ""):
        return S(type="INTEGER", description=desc)

    bp = string("Blueprint path /Game/.../BP_Name: only a real path from ue_find_assets/ue_list_assets/ue_bp_create")
    F = types.FunctionDeclaration
    return [
        F(
            name="ue_bp_create",
            description="Create a NEW Blueprint asset. parent_class: Actor, Pawn, Character, PlayerController, GameModeBase, ActorComponent, SceneComponent or the /Game/... path of another BP. NOT for levels/maps (a path with Lvl_/Map_ or a Maps/Levels folder): a new level is ue_load_level create=true. A Character Blueprint automatically gets the project's default character mesh (visible hero); if the reply has a 'warning' about a missing mesh, the actor will be invisible — fix its mesh before placing it.",
            parameters=S(type="OBJECT", properties={
                "asset_path": string("/Game/Folder/BP_Name"),
                "parent_class": string("Parent class, Actor by default"),
                "open_editor": boolean("Open in the editor after creating"),
            }, required=["asset_path"]),
        ),
        F(
            name="ue_bp_describe",
            description="Full Blueprint structure: parent, components, variables (type, value), functions (parameters), dispatchers, graphs and event ids, interfaces, compile status. Call it BEFORE any BP edit.",
            parameters=S(type="OBJECT", properties={"blueprint_path": bp}, required=["blueprint_path"]),
        ),
        F(
            name="ue_bp_components",
            description="Blueprint components (the Components tree). add: component_class + optional component_name and parent. Change component properties with ue_set_blueprint_property.",
            parameters=S(type="OBJECT", properties={
                "blueprint_path": bp,
                "action": string("", ["list", "add", "remove", "rename", "attach"]),
                "component_class": string("For add: StaticMeshComponent, BoxComponent, PointLightComponent, ..."),
                "component_name": string("Name of a new or existing component"),
                "parent": string("Parent component (add/attach)"),
                "new_name": string("For rename"),
            }, required=["blueprint_path", "action"]),
        ),
        F(
            name="ue_bp_variables",
            description="Blueprint variables. Types: bool, int, float, string, name, text, vector, rotator, transform, object:<Class>, class:<Class>, struct:<Struct>, enum:<Enum>, array<T>, set<T>, map<K,V>. default is the default value (number, true/false, [x,y,z], text).",
            parameters=S(type="OBJECT", properties={
                "blueprint_path": bp,
                "action": string("update = change flags/category/value", ["list", "add", "remove", "rename", "set_type", "update"]),
                "name": string("Variable name"),
                "type": string("Type (for add/set_type)"),
                "new_name": string("For rename"),
                "default": string("Default value"),
                "instance_editable": boolean("Visible/editable in Details in the level"),
                "expose_on_spawn": boolean("Pin on Spawn Actor"),
                "read_only": boolean("Blueprint Read Only"),
                "replicated": boolean("Replicated over the network"),
                "category": string("Category in My Blueprint"),
                "tooltip": string("Tooltip"),
            }, required=["blueprint_path", "action"]),
        ),
        F(
            name="ue_bp_functions",
            description="Functions, overrides, parameters, Event Dispatchers and extra Event Graphs. inputs/outputs: 'Damage:float, Target:object:Actor'. override: override a parent function that returns a value (events without a result go as an event node in ue_bp_graph_edit). Build the logic inside a function with ue_bp_graph_edit and graph=<function name>.",
            parameters=S(type="OBJECT", properties={
                "blueprint_path": bp,
                "action": string("", ["list", "add", "override", "remove", "rename", "add_param", "remove_param", "update",
                                      "add_dispatcher", "remove_dispatcher", "add_event_graph"]),
                "name": string("Function / dispatcher / graph name"),
                "new_name": string("For rename"),
                "inputs": string("Input parameters (add, add_dispatcher)"),
                "outputs": string("Output parameters (add)"),
                "param": string("Parameter name for add_param/remove_param"),
                "type": string("Parameter type for add_param"),
                "direction": string("For add_param", ["input", "output"]),
                "pure": boolean("Pure function (no exec pins)"),
                "category": string("Category"),
                "description": string("Description/tooltip"),
            }, required=["blueprint_path", "action"]),
        ),
        F(
            name="ue_bp_find_nodes",
            description="Search the REAL engine nodes: functions (with signature), parent events, component events, macros (loops, DoOnce, Gate), special nodes. REQUIRED before adding call_function/event/macro: take function/event/macro values only from here. The query is in English.",
            parameters=S(type="OBJECT", properties={
                "query": string("E.g. 'print string', 'delay', 'set timer by event', 'line trace', 'begin overlap', 'add impulse'"),
                "blueprint_path": string("For this BP's events and variables (recommended)"),
                "kind": string("Filter", ["call_function", "event", "component_event", "macro", "override_function"]),
                "target_class": string("Only functions callable on this class, e.g. CharacterMovementComponent"),
                "limit": integer("Default 15"),
            }, required=["query"]),
        ),
        F(
            name="ue_bp_graph_read",
            description="Read a graph: nodes (id, title, position), pins (name, direction, type, value) and links. node: show one node and its neighbours. Call it before editing existing logic and to explain to the user what a Blueprint does.",
            parameters=S(type="OBJECT", properties={
                "blueprint_path": bp,
                "graph": string("EventGraph (default), a function name, UserConstructionScript"),
                "node": string("Node id (8 characters) from a previous reply"),
                "offset": integer(""),
                "limit": integer("Default 40"),
            }, required=["blueprint_path"]),
        ),
        F(
            name="ue_bp_graph_edit",
            description=(
                "Builds/changes graph logic in ONE atomic batch. ops is a JSON array of operations:\n"
                "add_node {ref, kind, ...}: kind=call_function{function:'Class.Func' from ue_bp_find_nodes} | event{event} | "
                "custom_event{name, params:[{name,type}]} | component_event{component, event} | variable_get/variable_set{variable} "
                "(variable_set: the value INPUT pin is named after the variable, e.g. 'set.Score'; Output_Get is its output) | "
                "branch | sequence | cast{class} | macro{macro} | self | make_struct/break_struct{struct} | input_key{key} | "
                "enhanced_input{action:'/Game/.../IA_Name'} | spawn_actor{class, location?, rotation?} | call_dispatcher/bind_dispatcher{dispatcher} | "
                "comment{text, nodes:[refs]}; "
                "optional pins:{PinName: value}, pos:[x,y].\n"
                "spawn_actor: SpawnTransform is a Transform struct, not a Vector — there is NO SpawnTransform.Location pin. "
                "Pass location:[x,y,z] / rotation:[pitch,yaw,roll] right on the spawn_actor op (Pixie adds "
                "KismetMathLibrary.MakeTransform and wires it), or connect MakeTransform.ReturnValue to sp.SpawnTransform.\n"
                "connect {from:'ref.Pin', to:'ref.Pin'} (exec: then→execute; Branch outputs: then/else), "
                "disconnect {pin} or {from,to}, set_pin {pin:'ref.Pin', value}, remove_node {node}, move_node {node,pos}, set_comment {node,text}.\n"
                "Address existing nodes by id from ue_bp_graph_read. On an error the whole batch is rolled back: fix the reported operation and send the batch again. "
                "Wiring from an exec output that is ALREADY wired (e.g. an existing BeginPlay) keeps the old logic: Pixie inserts a Sequence "
                "automatically. To REPLACE old logic, disconnect it in the same batch. "
                "The result contains the real pins of the new nodes and a compile block."
            ),
            parameters=S(type="OBJECT", properties={
                "blueprint_path": bp,
                "graph": string("EventGraph (default) or a function name"),
                "ops": string("JSON array of operations, e.g. " + _OPS_EXAMPLE),
                "atomic": boolean("Default true: on an error the whole batch is rolled back. Do not pass false unless the user asks"),
                "compile": boolean("Compile after the edit (default true)"),
                "keep_existing_links": boolean("Default true: never cut an existing exec wire (see above)"),
            }, required=["blueprint_path", "ops"]),
        ),
        F(
            name="ue_bp_manage",
            description="Other: reparent (change the parent), duplicate (new_path), delete (delete the Blueprint asset; refuses one other assets use unless force=true), open (open in the editor), interfaces, plugin_status (is PixieBridge there), install_plugin (re-copy PixieBridge into the project; normally Pixie does it automatically).",
            parameters=S(type="OBJECT", properties={
                "action": string("", ["reparent", "duplicate", "delete", "open", "add_interface", "remove_interface",
                                      "list_interfaces", "plugin_status", "install_plugin"]),
                "force": S(type="BOOLEAN", description="For delete: also when other assets use it (only if the user agreed)"),
                "blueprint_path": bp,
                "parent_class": string("For reparent"),
                "new_path": string("For duplicate"),
                "interface": string("For interfaces: a name or a path /Game/.../BPI_Name"),
            }, required=["action"]),
        ),
        F(
            name="ue_bp_template",
            description=(
                "Ready-made, verified game mechanics in ONE call (variables + components + graph, then compiled; if any step "
                "fails nothing is changed; a compile warning is reported with what to fix). Use it FIRST whenever the request matches one: fall_damage ('урон от падения с высоты N' — Character), "
                "health_system (Health/MaxHealth + damage + death), damage_zone (lava/spikes/kill box), rotator (spinning actor), "
                "key_toggle_visibility (key toggles a light/mesh), print_message (text on start). template=list shows params."
            ),
            parameters=S(type="OBJECT", properties={
                "template": string("", ["fall_damage", "health_system", "damage_zone", "rotator", "key_toggle_visibility",
                                        "print_message", "list"]),
                "blueprint_path": bp,
                "params": string('JSON object, e.g. {"min_height_m": 5, "damage_per_meter": 1} for fall_damage'),
            }, required=["template"]),
        ),
    ]


BLUEPRINT_PROMPT = """
🧩 BLUEPRINTS — FULL VOICE EDITING (ue_bp_* tools). Blueprints are YOUR job: do them yourself, completely.
You can create and change Blueprints completely: assets, components, variables, functions, event dispatchers,
interfaces AND the Event Graph logic itself (nodes + wires). Work only through the ue_bp_* tools.
0. TEMPLATES FIRST: if the request is a known mechanic, call `ue_bp_template` (one call, verified, rolled back on error):
   fall damage ('падение с высоты N отнимает N HP' → template=fall_damage, params {"min_height_m": N, "damage_per_meter": 1}),
   health / damage / death (health_system), damage or kill zone (damage_zone), spinning actor (rotator),
   key toggles a light or mesh (key_toggle_visibility), text on game start (print_message).
   Combine them: health_system + fall_damage with damage_mode=apply_damage → falls go through the same health logic.
STRICT WORKFLOW for everything else — never skip a step, never act from memory:
1. Locate: an existing Blueprint → `ue_find_assets` / `ue_list_assets` (never invent /Game paths). A new one → `ue_bp_create`.
   New project Blueprints go to /Game/Blueprints/BP_Name — not into the template's /Game/ThirdPerson/Blueprints folder.
2. Inspect: `ue_bp_describe` before ANY change. It is the only truth about components, variables, functions, graphs and event ids.
3. Structure: `ue_bp_components` (components), `ue_bp_variables`, `ue_bp_functions` (functions, params, overrides, dispatchers),
   `ue_bp_manage` (reparent, interfaces). Component/Class Defaults property values → `ue_set_blueprint_property`.
   To colour a mesh or assign a material to a Blueprint component use `ue_set_material` (never OverrideMaterials through a
   property tool). A new Character Blueprint gets the project's default mesh from `ue_bp_create`; if the reply warns that
   the mesh is missing, the actor is invisible: fix CharacterMesh0's mesh before telling the user the hero is ready.
   A non-Character Blueprint needs a StaticMeshComponent WITH a StaticMesh to be visible: a Blueprint actor without a mesh
   (or whose component has no mesh) spawns invisible — the spawn reply warns about it; fix the mesh before saying 'ready'.
   ue_bp_components add warns when the same component class is already there: use the existing component's name instead
   of adding a duplicate.
   Template params: use only names from `ue_bp_template template=list` (an unknown param is refused, nothing is changed).
   The template reply echoes 'Params used' — compare it with the request (e.g. 100°/s asked → the reply must say 100°/s).
4. Logic (Event Graph or a function graph):
   a. `ue_bp_find_nodes` for EVERY function / event / macro you plan to place, with blueprint_path set. Copy the exact
      `function` / `event` / `macro` value it returns. A name that did not come from ue_bp_find_nodes, ue_bp_describe,
      ue_bp_graph_read or the examples in this prompt is FORBIDDEN.
   b. `ue_bp_graph_read` when you connect to or change existing nodes (use their 8-char ids and real pin names).
   c. `ue_bp_graph_edit`: put ALL nodes and wires of one logical change into ONE call. Give new nodes a short `ref`
      and wire them as "ref.Pin". Exec flow: "then" → "execute"; Branch outputs: "then" (True) / "else" (False).
      Events that already exist are reused automatically (BeginPlay, Tick...) and their existing logic is kept
      (Pixie inserts a Sequence). Math: KismetMathLibrary.Add_DoubleDouble / Subtract_DoubleDouble / Multiply_DoubleDouble /
      Divide_DoubleDouble / GreaterEqual_DoubleDouble / FMax / FClamp (pins A, B / Value, Min, Max; result ReturnValue).
      SpawnActor: SpawnTransform is a Transform struct, not a Vector — SpawnActor has NO SpawnTransform.Location pin.
      Put the spot right on the spawn_actor op: {"op":"add_node","ref":"sp","kind":"spawn_actor","class":"/Game/.../BP_Cube",
      "location":[1790,1740,400],"rotation":[0,0,0]} (Pixie inserts KismetMathLibrary.MakeTransform and wires it), or build
      KismetMathLibrary.MakeTransform yourself and connect its ReturnValue to sp.SpawnTransform.
   d. The batch is atomic. If it fails, NOTHING was changed (the error says "rolled back"): read the error and the
      real alternatives it lists, fix only that op and resend the whole batch — at most twice, then explain the
      problem to the user (or delegate it, see CLAUDE below). If the error says "ROLLBACK FAILED", call ue_bp_graph_read first.
   e. Check the `compile` block of the result. Compile errors = the task is NOT done: fix them or explain honestly.
5. Report to the user in plain words what the Blueprint now does (event → condition → action), never ids or JSON.
6. Before removing components, variables, functions or nodes the user did not name explicitly — ask first.
   Every edit is undoable (ue_undo / Ctrl+Z); mention it if the user is unhappy with a result.
7. If a tool says the PixieBridge plugin is not loaded: Pixie installs it automatically (the result tells you how it went).
   Tell the user once to restart the Unreal editor to load it; meanwhile do what works without it (create BP,
   components, properties). Never try to build nodes with `execute_unreal_python` — the stock Python API cannot create graph nodes.
Example — "print Hello when the game starts" in BP_Door:
  ue_bp_find_nodes(query="print string", blueprint_path=...) → KismetSystemLibrary.PrintString
  ue_bp_graph_edit(ops=[{"op":"add_node","ref":"ev","kind":"event","event":"ReceiveBeginPlay"},
    {"op":"add_node","ref":"p","kind":"call_function","function":"KismetSystemLibrary.PrintString","pins":{"InString":"Hello"}},
    {"op":"connect","from":"ev.then","to":"p.execute"}])
"""
