"""Enhanced Input by voice: actions (Input Action), contexts (Input Mapping Context) and keys.

A typical UE 5.x task like "jump on Space / dash on Shift" has three parts:
  1. Input Action (IA_Dash): the action asset;
  2. a key binding in an Input Mapping Context (usually the template IMC_Default is already hooked up in the character);
  3. an event in the character Blueprint: an EnhancedInputAction IA_Dash node (ue_bp_graph_edit kind=enhanced_input).
This module does 1 and 2 with the engine's standard Python API; 3 is done by the PixieBridge plugin.
Key names and paths are checked against the engine; an invalid value is an error listing the real options.
"""

from __future__ import annotations

from typing import Any

import licensing
from ue_blueprint_tools import PLUGIN_MISSING, _plugin, _run, _s, plugin_cannot

INPUT_SCRIPT = r'''
VALUE_TYPES = {"bool": "BOOLEAN", "digital": "BOOLEAN", "axis1d": "AXIS1D", "float": "AXIS1D",
               "axis2d": "AXIS2D", "vector2d": "AXIS2D", "axis3d": "AXIS3D", "vector": "AXIS3D"}


def _key(name):
    key = unreal.Key()
    try:
        key.set_editor_property("key_name", unreal.Name(str(name)))
    except Exception:
        raise ValueError("this UE version cannot create an input key from Python (FKey.KeyName is not editable "
                         "before 5.3); PixieBridge is required for input mappings - install it and restart the editor")
    ok = True
    try:
        ok = unreal.InputLibrary.key_is_valid(key)
    except Exception:
        pass
    if not ok:
        common = ["SpaceBar", "LeftShift", "LeftControl", "E", "F", "Q", "R", "W", "A", "S", "D", "One", "Two",
                  "Tab", "Escape", "Enter", "LeftMouseButton", "RightMouseButton", "Gamepad_FaceButton_Bottom",
                  "Gamepad_LeftTrigger", "Gamepad_RightShoulder", "MouseX", "MouseY", "Mouse2D"]
        raise ValueError("unknown key '%s'. Real key names look like: %s" % (name, ", ".join(common)))
    return key


def _load(path, cls, what):
    p = _normalize_game_path(path)
    asset = unreal.EditorAssetLibrary.load_asset(p) if unreal.EditorAssetLibrary.does_asset_exist(p) else None
    if asset is None or not isinstance(asset, cls):
        raise ValueError("%s not found: %s (find it with ue_find_assets class_filter=%s)" % (what, p, cls.__name__))
    return asset


def _mapping_list(ctx):
    # UE 5.6+: bindings live in default_key_mappings.mappings (the old mappings field is empty).
    try:
        return list(ctx.get_editor_property("default_key_mappings").get_editor_property("mappings"))
    except Exception:
        return list(ctx.get_editor_property("mappings"))


def _mappings(ctx):
    rows = []
    for m in _mapping_list(ctx):
        action = m.get_editor_property("action")
        rows.append({"action": action.get_path_name().split(".")[0] if action else None,
                     "key": str(m.get_editor_property("key").get_editor_property("key_name"))})
    return rows


def _create(path, cls, factory):
    p = _normalize_game_path(path)
    if unreal.EditorAssetLibrary.does_asset_exist(p):
        raise ValueError("asset already exists: " + p)
    folder, name = p.rsplit("/", 1)
    asset = unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, folder, cls, factory)
    if asset is None:
        raise ValueError("UE could not create " + p)
    return p, asset


act = (action or "").strip().lower()
try:
    if act == "create_action":
        vt = VALUE_TYPES.get((value_type or "bool").strip().lower())
        if vt is None:
            raise ValueError("value_type must be one of: bool, axis1d, axis2d, axis3d")
        p, ia = _create(asset_path, unreal.InputAction, unreal.InputAction_Factory())
        ia.set_editor_property("value_type", getattr(unreal.InputActionValueType, vt))
        unreal.EditorAssetLibrary.save_asset(p, only_if_is_dirty=False)
        _output({"created_action": p, "value_type": vt})
    elif act == "create_context":
        p, ctx = _create(asset_path, unreal.InputMappingContext, unreal.InputMappingContext_Factory())
        unreal.EditorAssetLibrary.save_asset(p, only_if_is_dirty=False)
        _output({"created_context": p})
    elif act == "map_key":
        ctx = _load(context_path, unreal.InputMappingContext, "Input Mapping Context")
        ia = _load(action_path, unreal.InputAction, "Input Action")
        key = _key(key_name)
        for row in _mappings(ctx):
            if row["action"] == ia.get_path_name().split(".")[0] and row["key"] == str(key_name):
                raise ValueError("this key is already mapped to this action")
        ctx.modify()
        ctx.map_key(ia, key)
        unreal.EditorAssetLibrary.save_asset(ctx.get_path_name().split(".")[0], only_if_is_dirty=False)
        _output({"context": ctx.get_path_name().split(".")[0], "mapped": str(key_name),
                 "action": ia.get_path_name().split(".")[0], "mappings": _mappings(ctx)})
    elif act == "unmap_key":
        ctx = _load(context_path, unreal.InputMappingContext, "Input Mapping Context")
        ia = _load(action_path, unreal.InputAction, "Input Action")
        ctx.modify()
        ctx.unmap_key(ia, _key(key_name))
        unreal.EditorAssetLibrary.save_asset(ctx.get_path_name().split(".")[0], only_if_is_dirty=False)
        _output({"context": ctx.get_path_name().split(".")[0], "mappings": _mappings(ctx)})
    elif act == "list_mappings":
        ctx = _load(context_path, unreal.InputMappingContext, "Input Mapping Context")
        _output({"context": ctx.get_path_name().split(".")[0], "mappings": _mappings(ctx)})
    else:
        _output({"error": "action: create_action | create_context | map_key | unmap_key | list_mappings"})
except ValueError as exc:
    _output({"error": str(exc)})
'''


@licensing.requires_pro("UE input tools")
def ue_input(args: dict) -> str:
    action = _s(args, "action").strip().lower()
    if action in ("map_key", "unmap_key", "list_mappings"):
        # Key mapping goes through PixieBridge: UE 5.0-5.2 Python cannot build FKey (KeyName is not editable).
        context_path = _s(args, "context_path")
        req: dict[str, Any] = {"cmd": "input", "action": action, "context": context_path, "key": _s(args, "key")}
        if _s(args, "action_path"):
            req["action_path"] = _s(args, "action_path")
        if action != "list_mappings":
            req["blueprint"] = context_path  # PLUGIN_CALL_SCRIPT saves the edited context asset after the command
        result = _plugin(req, save_after=action != "list_mappings")
        if not plugin_cannot(result):
            return result
    return _run(
        INPUT_SCRIPT,
        action=_s(args, "action"),
        asset_path=_s(args, "asset_path"),
        value_type=_s(args, "value_type", "bool"),
        context_path=_s(args, "context_path"),
        action_path=_s(args, "action_path"),
        key_name=_s(args, "key"),
    )


HANDLERS = {"ue_input": ue_input}


def run_tool(name: str, args: dict | None) -> str:
    try:
        return HANDLERS[name](dict(args or {}))
    except Exception as exc:
        return f"❌ {name}: Pixie internal error: {exc}"


def build_declarations(types: Any) -> list:
    S = types.Schema
    return [types.FunctionDeclaration(
        name="ue_input",
        description=(
            "Enhanced Input: create_action (Input Action, asset_path + value_type bool/axis1d/axis2d/axis3d), "
            "create_context (Input Mapping Context), map_key / unmap_key (context_path + action_path + key), "
            "list_mappings (context_path). Keys are UE names: SpaceBar, LeftShift, E, LeftMouseButton, "
            "Gamepad_FaceButton_Bottom… The action event in a Blueprint is ue_bp_graph_edit kind=enhanced_input."),
        parameters=S(type="OBJECT", properties={
            "action": S(type="STRING", format="enum",
                        enum=["create_action", "create_context", "map_key", "unmap_key", "list_mappings"]),
            "asset_path": S(type="STRING", description="For create_*: /Game/Input/IA_Dash or /Game/Input/IMC_Main"),
            "value_type": S(type="STRING", description="For create_action: bool (button), axis1d, axis2d (stick/mouse), axis3d"),
            "context_path": S(type="STRING", description="Input Mapping Context, e.g. /Game/Input/IMC_Default"),
            "action_path": S(type="STRING", description="Input Action, e.g. /Game/Input/Actions/IA_Jump"),
            "key": S(type="STRING", description="UE key name"),
        }, required=["action"]),
    )]


INPUT_PROMPT = """
🎮 INPUT (Enhanced Input, UE 5): "make Shift dash" / "jump on Space" =
1. Find existing input assets: `ue_find_assets` class_filter=InputMappingContext and InputAction (templates have
   IMC_Default with IA_Jump/IA_Move already applied by the character — reuse that context).
2. New action → `ue_input` create_action (bool for buttons). Bind a key → `ue_input` map_key in that context.
3. Logic → in the character Blueprint `ue_bp_graph_edit` add_node kind=enhanced_input {action:'/Game/.../IA_Dash'};
   its exec pins are Triggered / Started / Completed (use Started for a one-shot press), value pin ActionValue.
4. If the project has NO mapping context applied to the player, say so: the context must be added in BeginPlay
   (Add Mapping Context on the Enhanced Input Local Player Subsystem) — templates already do this.
"""
