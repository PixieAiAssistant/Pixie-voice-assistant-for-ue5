"""Pixie end-to-end tests in a FULL headless Unreal Editor (run_tests.ps1 -Live).

Unlike pixie_bridge_tests.py (PythonScript commandlet), the full editor has an undo buffer, so here we test
what depends on it, plus the rest of the tool layer that Gemini calls:
  * old actor/level tools (main.py wrappers + ue_tools.py) through the same dispatcher logic as main.py
    (action journal -> undo title -> one editor transaction per tool call);
  * undo / redo / refusal when the user edited after Pixie (ue_undo), rollback of failed scripts;
  * the execute_unreal_python API guard and ue_api_lookup;
  * material graph tools, Enhanced Input tools, the enhanced_input Blueprint node;
  * every recipe in ue_versions/<version>/recipes (runnable ones are executed, fragments are API-checked).

Environment: PIXIE_AGENT_DIR, PIXIE_TEST_RESULTS, PIXIE_TEST_FILTER (same as the commandlet suite).
"""

import contextlib
import glob
import io
import json
import os
import re
import sys
import time
import traceback
import types

import unreal

AGENT_DIR = os.environ["PIXIE_AGENT_DIR"]
RESULTS = os.environ["PIXIE_TEST_RESULTS"]
FILTER = os.environ.get("PIXIE_TEST_FILTER", "").lower()
ROOT = "/Game/PixieLive"

sys.path.insert(0, AGENT_DIR)
_lic = types.ModuleType("licensing")
_lic.requires_pro = lambda msg="": (lambda f: f)
_lic.is_pro_active = lambda: True
_lic.PRO_PURCHASE_URL = "https://example.invalid"
sys.modules["licensing"] = _lic

import ue_bridge  # noqa: E402
import ue_blueprint_tools as bt  # noqa: E402
import ue_tools  # noqa: E402
import ue_undo  # noqa: E402
import ue_python_guard as guard  # noqa: E402
import ue_material_tools as mt  # noqa: E402
import ue_input_tools as it  # noqa: E402
import ue_versions  # noqa: E402
from action_journal import journal  # noqa: E402


class LocalBridge:
    """ue_bridge.UEBridge with Remote Execution replaced by in-process exec of the very same text."""

    def __init__(self):
        self.times = []

    def run(self, script_body, exec_mode=None, transact=None):
        wrapped = ue_bridge.build_remote_script(script_body, transact)
        buf = io.StringIO()
        t0 = time.perf_counter()
        try:
            with contextlib.redirect_stdout(buf):
                exec(compile(wrapped, "<pixie-remote>", "exec"), {"__name__": "__pixie_remote__"})
        except Exception:
            return {"success": False, "result": traceback.format_exc(limit=3), "output": buf.getvalue()}
        finally:
            self.times.append(time.perf_counter() - t0)
        return {"success": True, "output": buf.getvalue()}

    def run_and_format(self, script_body, exec_mode=None, transact=None):
        return ue_bridge.UEBridge.run_and_format(self, script_body, exec_mode, transact)


_bridge = LocalBridge()
ue_bridge._bridge = _bridge
for _mod in (ue_bridge, bt, ue_tools, ue_undo, guard):
    _mod.get_bridge = lambda: _bridge

EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
EAL = unreal.EditorAssetLibrary
PLUGIN = getattr(unreal, "PixieBlueprintLibrary", None)

TESTS, RESULTS_LIST = [], []


def test(fn):
    TESTS.append(fn)
    return fn


class Fail(Exception):
    pass


def check(cond, msg, *ctx):
    if not cond:
        raise Fail(msg + (" :: " + " | ".join(str(c)[:1500] for c in ctx) if ctx else ""))


def ok(text):
    check(str(text).startswith("✅"), "tool did not succeed", text)
    return text


def err(text, *needles):
    check(str(text).startswith("❌"), "tool was expected to fail", text)
    for n in needles:
        check(n.lower() in str(text).lower(), "error text lacks '%s'" % n, text)
    return text


def data_of(text):
    for line in reversed(str(text).splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                pass
    return {}


def call(tool_name, fn, *args, **kwargs):
    """Exactly what main.py's dispatcher does around every tool call."""
    margs = kwargs.pop("_args", None) or {}
    entry = journal.begin(tool_name, margs)
    token = ue_bridge.UNDO_TITLE.set(entry.title if entry is not None else None)
    try:
        result = fn(*args, **kwargs)
    finally:
        ue_bridge.UNDO_TITLE.reset(token)
    journal.finish(entry, str(result))
    journal.end_turn()      # one tool per "user command" in these tests
    return result


def actor(label):
    for a in EAS.get_all_level_actors():
        if a.get_actor_label() == label:
            return a
    return None


def history():
    return json.loads(PLUGIN.execute(json.dumps({"cmd": "history", "limit": 10})))


def spawn(label, cls="PointLight", loc="[0,0,100]"):
    return call("ue_spawn_actor", ue_tools.ue_spawn_actor, cls, loc, "", label, _args={"label": label})


# ---------------------------------------------------------------------------
# Old actor / level tools
# ---------------------------------------------------------------------------

@test
def regress_spawn_above_selection_by_bounds():
    ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "cube", "[0,2000,50]", "", "RG_Base", _args={"label": "RG_Base"}))
    base = actor("RG_Base")
    base.set_actor_scale3d(unreal.Vector(2.0, 2.0, 3.0))
    EAS.set_selected_level_actors([base])
    text = ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "sphere", "", "", "RG_Top", "selection", "above",
                   _args={"label": "RG_Top"}))
    check("placed" in text, "placement reported", text)
    top = actor("RG_Top")
    b_o, b_e = base.get_actor_bounds(False)
    t_o, t_e = top.get_actor_bounds(False)
    check(abs((t_o.z - t_e.z) - (b_o.z + b_e.z)) < 1.0, "sits exactly on top", b_o, b_e, t_o, t_e)
    check(abs(t_o.x - b_o.x) < 1.0 and abs(t_o.y - b_o.y) < 1.0, "centered over the base", b_o, t_o)
    text = ok(call("ue_teleport_actor", ue_tools.ue_teleport_actor, "RG_Top", "", "", "RG_Base", "right",
                   _args={"identifier": "RG_Top"}))
    t_o, t_e = top.get_actor_bounds(False)
    gap = ((t_o.x - b_o.x) ** 2 + (t_o.y - b_o.y) ** 2) ** 0.5
    check(gap > b_e.x and gap > t_e.x, "moved beside the base, not into it", gap, b_e, t_e)
    err(ue_tools.ue_spawn_actor("cube", "", "", "RG_X", "NoSuchActor_123", "above"), "Reference actor not found")


@test
def regress_floor_snap_scale_and_actor_info():
    """1.7.6 floor contact: snap on spawn, geometry in ue_get_actor_info, scale keeps the bottom on the surface."""
    ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "cube", "[4000,4000,-50]", "", "FS_Floor",
            _args={"label": "FS_Floor"}))                       # top of this 100 cm cube is z=0
    text = ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "cube", "[4000,4000,0]", "", "FS_Block",
                   _args={"label": "FS_Block"}))
    data = data_of(text)
    check(data.get("snapped_to_surface") or data.get("bottom_z") == 0.0, "snap not reported", text)
    block = actor("FS_Block")
    o, e = block.get_actor_bounds(False)
    check(abs(o.z - e.z) < 1.0, "block not standing on the floor top z=0", o, e)
    info = data_of(ok(ue_bridge.run_with_args(ue_bridge.GET_ACTOR_INFO_SCRIPT, identifier="FS_Block",
                                              properties=["RelativeScale3D"], transform_wanted=[])))
    check(abs(info.get("bottom_z", 99.0)) < 1.0, "bottom_z wrong", info)
    check(abs(info.get("gap_to_surface", 99.0)) <= 5.0, "gap_to_surface wrong", info)
    check("floating_above_surface" not in info and "sunk_into_surface" not in info, "false off-surface flag", info)
    check(info.get("properties", {}).get("RelativeScale3D") == [1.0, 1.0, 1.0], "scale property", info)
    text = ok(ue_bridge.run_with_args(ue_bridge.SET_PROPERTY_SCRIPT, identifier="FS_Block",
                                      property_name="RelativeScale3D", value="[1,1,0.2]", component_class=""))
    data = data_of(text)
    check(data.get("kept_on_surface") or data.get("floor_note"), "scale did not keep the floor contact", text)
    o, e = block.get_actor_bounds(False)
    check(abs(o.z - e.z) < 1.0, "block bottom left the floor after scaling", o, e)



@test
def regress_scripts_leave_no_python_globals():
    import __main__
    ok(ue_tools.ue_get_project_context())
    leaked = [k for k in ("actor", "loaded", "les", "result", "data") if k in vars(__main__)]
    check(not leaked, "tool scripts must not leave variables in __main__", leaked)


@test
def old_actor_tools_full_cycle():
    ok(spawn("PL_A"))
    ok(spawn("PL_B", "cube", "[300,0,0]"))
    check(actor("PL_A") is not None and actor("PL_B") is not None, "spawn did not create actors")
    text = ok(ue_bridge.run_with_args(ue_bridge.LIST_ACTORS_SCRIPT, query="PL_", class_filter="", limit=20))
    check("PL_A" in text and "PL_B" in text, "list_actors misses spawned actors", text)
    ok(ue_bridge.run_with_args(ue_bridge.GET_ACTOR_INFO_SCRIPT, identifier="PL_A", properties=["bHidden"]))
    ok(ue_bridge.run_with_args(ue_bridge.SELECT_ACTORS_SCRIPT, identifiers=["PL_A", "PL_B"]))
    sel = ok(ue_bridge.run_with_args(ue_bridge.GET_SELECTION_SCRIPT))
    check("PL_A" in sel, "selection not reported", sel)
    ok(call("ue_teleport_actor", ue_tools.ue_teleport_actor, "PL_A", "[100,200,300]", "[10,90,0]",
            _args={"identifier": "PL_A"}))
    loc, rot = actor("PL_A").get_actor_location(), actor("PL_A").get_actor_rotation()
    check(abs(loc.x - 100) < 0.1 and abs(loc.z - 300) < 0.1, "teleport did not move", loc)
    check(abs(rot.pitch - 10) < 0.1 and abs(rot.yaw - 90) < 0.1 and abs(rot.roll) < 0.1,
          "rotation [pitch,yaw,roll] applied to wrong axes", rot)
    check("PL_A" in history()["undo"][0], "teleport is not an undo step", history())
    ok(call("ue_set_actor_label", ue_tools.ue_set_actor_label, "PL_B", "PL_B2", _args={"identifier": "PL_B"}))
    check(actor("PL_B2") is not None, "label not changed")
    ok(call("ue_set_component_property", ue_tools.ue_set_component_property, "PL_A", "intensity", "1234",
            "LightComponent", "", _args={"identifier": "PL_A"}))
    check(abs(actor("PL_A").light_component.intensity - 1234) < 0.1, "component property not set")
    ok(call("ue_attach_actor", ue_tools.ue_attach_actor, "PL_A", "PL_B2", "", _args={"child_identifier": "PL_A"}))
    check(actor("PL_A").get_attach_parent_actor() == actor("PL_B2"), "attach failed")
    check(history()["undo"][0].startswith("Pixie #"), "attach is not an undo step", history())
    ok(call("ue_duplicate_actor", ue_tools.ue_duplicate_actor, "PL_B2", "[0,300,0]", "PL_C",
            _args={"identifier": "PL_B2"}))
    check(actor("PL_C") is not None, "duplicate failed")
    ok(call("ue_delete_actor", ue_tools.ue_delete_actor, "PL_C", _args={"identifier": "PL_C"}))
    check(actor("PL_C") is None, "delete failed")
    comps = ok(ue_tools.ue_list_actor_components("PL_A"))
    check("LightComponent" in comps or "PointLightComponent" in comps, "components missing", comps)
    ctx = data_of(ok(ue_tools.ue_get_project_context()))
    check(ctx.get("engine_version", "").startswith(("5.", "6.")) and "engine" not in ctx, "project context", ctx)


@test
def remove_everything_we_added_finds_the_first_objects_too():
    """'Убери всё, что мы добавили': every actor Pixie created this session is tagged, so one call removes all of
    them (the model used to forget the first ones and the actor list stopped at 40), nothing of the level's own."""
    saved = ue_bridge.PIXIE_SESSION_TAG
    ue_bridge.PIXIE_SESSION_TAG = "PixieSession_test_cleanup"
    try:
        before = set(a.get_name() for a in EAS.get_all_level_actors())
        ok(spawn("CL_First", "cube", "[6000,6000,50]"))
        ok(spawn("CL_Second", "sphere", "[6300,6000,50]"))
        ok(call("ue_duplicate_actor", ue_tools.ue_duplicate_actor, "CL_First", "[0,300,0]", "CL_Copy",
                _args={"identifier": "CL_First"}))
        foreign = EAS.spawn_actor_from_class(unreal.PointLight, unreal.Vector(6000, 6600, 200))
        foreign.set_actor_label("CL_UserOwn")
        listed = data_of(ok(ue_bridge.run_with_args(ue_bridge.LIST_ACTORS_SCRIPT, query="", class_filter="",
                                                    limit=100, created_only=True)))
        labels = sorted(r["label"] for r in listed.get("actors", []))
        check(labels == ["CL_Copy", "CL_First", "CL_Second"], "created_by_pixie lists exactly ours", labels)
        res = data_of(ok(call("ue_delete_actor", ue_tools.ue_delete_actor, "", True,
                              _args={"all_created_by_pixie": True})))
        check(res.get("deleted_count") == 3 and not res.get("left_created_by_pixie"), "all ours deleted", res)
        check(actor("CL_UserOwn") is not None, "the user's own actor is untouched")
        after = set(a.get_name() for a in EAS.get_all_level_actors())
        check(before <= after, "no actor of the level itself was deleted", before - after)
        EAS.destroy_actor(foreign)
    finally:
        ue_bridge.PIXIE_SESSION_TAG = saved


@test
def teleport_can_be_undone():
    spawn("UN_T")
    call("ue_teleport_actor", ue_tools.ue_teleport_actor, "UN_T", "[777,0,0]", "", _args={"identifier": "UN_T"})
    ok(ue_undo.ue_undo_tool("undo"))
    check(abs(actor("UN_T").get_actor_location().x - 777) > 1, "teleport was not undone")


@test
def rotator_property_uses_pitch_yaw_roll():
    spawn("PL_R")
    ok(ue_tools.ue_set_component_property("PL_R", "RelativeRotation", "[15,45,0]", "LightComponent", ""))
    rot = actor("PL_R").root_component.get_editor_property("relative_rotation")
    check(abs(rot.pitch - 15) < 0.1 and abs(rot.yaw - 45) < 0.1, "set_property rotation axes", rot)


@test
def set_property_reports_unknown_property():
    spawn("PL_P")
    text = ue_bridge.run_with_args(ue_bridge.SET_PROPERTY_SCRIPT, identifier="PL_P",
                                   property_name="definitely_not_a_property", value="1", component_class="")
    check(text.startswith("❌") or "error" in text.lower(), "bad property not reported", text)


@test
def spawn_basic_shapes_blueprint_paths_and_class_names():
    for word, mesh in (("cone", "Cone"), ("sphere", "Sphere"), ("plane", "Plane")):
        text = ok(spawn("SH_" + word, word, "[0,0,300]"))
        a = actor("SH_" + word)
        check(a is not None and isinstance(a, unreal.StaticMeshActor), "shape not spawned", word, text)
        sm = a.static_mesh_component.get_editor_property("static_mesh")
        check(sm is not None and sm.get_name() == mesh, "wrong mesh", word, sm)
    ok(spawn("SH_path", "/Engine/BasicShapes/Cone.Cone"))
    check(actor("SH_path") is not None, "mesh path not spawned")
    bp = "/Engine/EngineSky/BP_Sky_Sphere"
    if EAL.does_asset_exist(bp):
        # a sky sphere's bounds are ~16 km: the floor check refuses the absurd lift (snap_skipped warning) and leaves
        # it where it was — the spawn itself succeeded.
        text = spawn("SH_bp_c", bp + ".BP_Sky_Sphere_C")
        check(text.startswith("✅") or ("snap_skipped" in text and '"spawned": true' in text),
              "Blueprint _C path not spawned", text)
        check(actor("SH_bp_c") is not None, "Blueprint _C path not spawned")
    ok(spawn("SH_script", "/Script/Engine.PointLight"))
    ok(spawn("SH_dotted", "Engine.PointLight"))
    check(isinstance(actor("SH_dotted"), unreal.PointLight), "Engine.PointLight not resolved")
    err(spawn("SH_bad", "/Game/Nope/BP_Nothing.BP_Nothing_C"), "ue_find_assets")


@test
def details_panel_property_names_resolve():
    ok(spawn("PL_sun", "DirectionalLight"))
    ok(ue_tools.ue_set_component_property("PL_sun", "AtmosphereSunLight", "false", "", "DirectionalLightComponent"))
    comp = actor("PL_sun").get_component_by_class(unreal.DirectionalLightComponent)
    check(comp.get_editor_property("atmosphere_sun_light") is False, "AtmosphereSunLight not set")
    text = ue_tools.ue_set_component_property("PL_sun", "AtmosphereSunLite", "false", "", "DirectionalLightComponent")
    check(text.startswith("❌") and "atmosphere_sun_light" in text, "typo hint missing", text)


@test
def asset_search_sees_classes_and_engine_shapes():
    found = data_of(ok(ue_tools.ue_find_assets("cone", "StaticMesh")))
    check(any(r["path"].startswith("/Engine/BasicShapes/Cone") for r in found["assets"]), "Cone not found", found)
    sky = data_of(ok(ue_tools.ue_list_assets("/Engine/BasicShapes", "", "StaticMesh", True, 20)))
    check(sky["folder"] == "/Engine/BasicShapes" and sky["count"] >= 4, "engine folder rewritten", sky)


@test
def bsp_brushes_are_built_and_undoable():
    for shape, params in (("box", '{"X":400,"Y":300,"Z":200}'), ("cone", '{"Z":300,"OuterRadius":150,"Sides":12}'),
                          ("sphere", ""), ("linear_stairs", '{"NumSteps":6}'), ("spiral_stairs", "")):
        label = "BR_" + shape
        text = ok(call("ue_add_brush", ue_tools.ue_add_brush, shape, "[0,0,500]", "", "additive", params, label,
                       _args={"shape": shape, "label": label}))
        a = actor(label)
        check(a is not None and isinstance(a, unreal.Brush), "brush not created", shape, text)
        box = a.get_actor_bounds(False)[1]
        check(box.x > 10 and box.z > 10, "brush has no geometry", shape, box)
    err(ue_tools.ue_add_brush("box", "", "", "additive", '{"Nonsense":1}', "BR_bad"), "has no setting")
    check(actor("BR_bad") is None, "bad brush was created")
    ok(ue_undo.ue_undo_tool("undo"))
    check(actor("BR_spiral_stairs") is None, "brush undo failed")


@test
def undo_without_plugin_uses_editor_history():
    spawn("UN_np")
    saved = unreal.PixieBlueprintLibrary
    try:
        delattr(unreal, "PixieBlueprintLibrary")
        text = ok(ue_undo.ue_undo_tool("undo"))
        check("PixieBridge" in text, "fallback note missing", text)
        check(actor("UN_np") is None, "fallback undo did not remove the actor")
        ok(ue_undo.ue_undo_tool("redo"))
        check(actor("UN_np") is not None, "fallback redo failed")
    finally:
        unreal.PixieBlueprintLibrary = saved


# ---------------------------------------------------------------------------
# Undo / redo / rollback
# ---------------------------------------------------------------------------

@test
def each_tool_call_is_one_named_undo_step():
    spawn("UN_A")
    top = history()["undo"][0]
    check(top.startswith("Pixie #") and "UN_A" in top, "undo title wrong", top)


@test
def undo_and_redo_last_command():
    spawn("UN_B")
    check(actor("UN_B") is not None, "spawn failed")
    ok(ue_undo.ue_undo_tool("undo"))
    check(actor("UN_B") is None, "undo did not remove the actor")
    ok(ue_undo.ue_undo_tool("redo"))
    check(actor("UN_B") is not None, "redo did not restore the actor")


@test
def undo_refuses_when_user_edited_after_pixie():
    spawn("UN_C")
    with unreal.ScopedEditorTransaction("User edit"):
        a = actor("UN_C")
        a.modify()
        a.set_actor_location(unreal.Vector(55, 0, 0), False, False)
    text = err(ue_undo.ue_undo_tool("undo"), "Ctrl+Z")
    check(actor("UN_C") is not None, "refused undo still removed the actor", text)
    check(abs(actor("UN_C").get_actor_location().x - 55) < 0.1, "user edit was lost")
    unreal.SystemLibrary.execute_console_command(None, "TRANSACTION UNDO")   # clean the user's step


@test
def failed_script_is_rolled_back_and_leaves_no_history():
    before = history()
    text = call("execute_unreal_python", guard.run_guarded,
                "a = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).spawn_actor_from_class("
                "unreal.PointLight, unreal.Vector(0, 0, 0))\na.set_actor_label('RB_X')\nraise ValueError('boom')")
    err(text, "boom", "Pixie:")
    check(actor("RB_X") is None, "failed script left its actor behind", text)
    after = history()
    check(after["undo"][:1] == before["undo"][:1], "failed step left an undo entry", before, after)
    check(after["redo"] == before["redo"], "failed step left a redo entry", before, after)


@test
def map_load_scripts_are_not_wrapped():
    check(ue_bridge._needs_plain_run("unreal.EditorLoadingAndSavingUtils.load_map('/Game/X')"), "load_map wrapped")
    check(not ue_bridge._needs_plain_run("unreal.EditorAssetLibrary.save_asset('/Game/X')"), "save_asset not wrapped")


# ---------------------------------------------------------------------------
# execute_unreal_python guard + API lookup
# ---------------------------------------------------------------------------

@test
def guard_blocks_hallucinated_api_and_changes_nothing():
    text = call("execute_unreal_python", guard.run_guarded,
                "eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)\n"
                "eas.spawn_actor_from_class(unreal.PointLight, unreal.Vector(0,0,0)).set_actor_label('GD_X')\n"
                "eas.spawn_actor_magic(unreal.PointLight)\n"
                "unreal.EditorLevelLibary.save_current_level()")
    err(text, "NOT executed", "spawn_actor_magic", "EditorLevelLibrary")
    check(actor("GD_X") is None, "blocked script was executed")


@test
def guard_runs_valid_code_and_flags_old_api():
    text = ok(call("execute_unreal_python", guard.run_guarded,
                   "eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)\n"
                   "a = eas.spawn_actor_from_class(unreal.PointLight, unreal.Vector(0,0,0))\n"
                   "a.set_actor_label('GD_OK')\nfor x in eas.get_all_level_actors():\n    x.get_name()\nprint('done')"))
    check("done" in text and actor("GD_OK") is not None, "valid script did not run", text)
    text = guard.run_guarded("print(len(unreal.EditorLevelLibrary.get_all_level_actors()))")
    check(text.startswith("✅"), "deprecated-but-existing API must still run", text)


@test
def guard_syntax_error_is_reported_before_running():
    err(guard.run_guarded("print('x'\n"), "SyntaxError")


@test
def api_lookup_returns_real_names():
    text = ok(guard.api_lookup("spawn actor"))
    check("spawn_actor_from_class" in text, "lookup misses spawn_actor_from_class", text[:800])
    text = ok(guard.api_lookup("EditorAssetLibrary.load"))
    check("load_asset" in text, "member lookup failed", text[:800])
    text = guard.api_lookup("NoSuchClassXYZ.foo")
    check("not found" in text, "unknown class not reported", text[:400])


# ---------------------------------------------------------------------------
# Materials
# ---------------------------------------------------------------------------

M = ROOT + "/M_Live"


def mat_nodes():
    mel = unreal.MaterialEditingLibrary
    mat = EAL.load_asset(M)
    fn = getattr(mel, "get_material_expressions", None)   # UE 5.8+
    if fn is not None:
        try:
            return len(fn(mat))
        except Exception:
            pass
    num = getattr(mel, "get_num_material_expressions", None)  # every UE 5 version
    if num is not None:
        return int(num(mat))
    return len(mat.get_editor_property("expressions"))


@test
def material_create_build_read():
    ok(call("ue_material_create", mt.run_tool, "ue_material_create", {"asset_path": M}, _args={"asset_path": M}))
    text = ok(mt.run_tool("ue_material_find_nodes", {"query": "vector parameter"}))
    check("VectorParameter" in text, "find_nodes", text[:500])
    ops = [{"op": "add_node", "ref": "tint", "kind": "VectorParameter",
            "props": {"parameter_name": "Tint", "default_value": [1, 0.2, 0.2, 1]}},
           {"op": "add_node", "ref": "rough", "kind": "ScalarParameter",
            "props": {"parameter_name": "Rough", "default_value": 0.4}},
           {"op": "add_node", "ref": "mul", "kind": "Multiply"},
           {"op": "connect", "from": "tint", "to": "mul.A"},
           {"op": "connect", "from": "rough", "to": "mul.B"},
           {"op": "connect", "from": "mul", "to": "material.BaseColor"},
           {"op": "connect", "from": "rough", "to": "material.Roughness"}]
    text = ok(call("ue_material_edit", mt.run_tool, "ue_material_edit", {"material_path": M, "ops": json.dumps(ops)},
                   _args={"material_path": M}))
    data = data_of(text)
    check(data.get("outputs", {}).get("BaseColor", "").startswith("Multiply"), "BaseColor not wired", text)
    check(mat_nodes() == 3, "node count", mat_nodes())
    read = data_of(ok(mt.run_tool("ue_material_read", {"material_path": M})))
    check(read.get("node_count") == 3 and "Roughness" in read.get("outputs", {}), "read", read)


@test
def material_bad_ops_change_nothing():
    n = mat_nodes()
    err(mt.run_tool("ue_material_edit", {"material_path": M, "ops": json.dumps(
        [{"op": "add_node", "ref": "x", "kind": "Multiplyy"}])}), "Multiply")
    err(mt.run_tool("ue_material_edit", {"material_path": M, "ops": json.dumps(
        [{"op": "add_node", "ref": "x", "kind": "Constant"}, {"op": "connect", "from": "x", "to": "material.BaseColour"}])}),
        "BaseColor")
    # passes validation, fails while applying (wrong input pin) -> created nodes are removed
    text = mt.run_tool("ue_material_edit", {"material_path": M, "ops": json.dumps(
        [{"op": "add_node", "ref": "c", "kind": "Constant"}, {"op": "add_node", "ref": "l", "kind": "LinearInterpolate"},
         {"op": "connect", "from": "c", "to": "l.Blend"}])})
    err(text, "Alpha")
    check(mat_nodes() == n, "failed edit left nodes behind", n, mat_nodes())


@test
def ue55_material_glass_settings():
    """C2.2: «как стекло» could not be made: no blend mode / two sided op, Opacity on Opaque silently did nothing."""
    mg = ROOT + "/M_U55Glass"
    ok(call("ue_material_create", mt.run_tool, "ue_material_create", {"asset_path": mg}, _args={"asset_path": mg}))
    ops = [{"op": "add_node", "ref": "o", "kind": "Constant", "props": {"r": 0.3}},
           {"op": "connect", "from": "o", "to": "material.Opacity"}]
    text = call("ue_material_edit", mt.run_tool, "ue_material_edit", {"material_path": mg, "ops": json.dumps(ops)},
                _args={"material_path": mg})
    check("Opaque" in str(data_of(text).get("warning", "")), "Opacity on an Opaque material must be warned about", text)
    err(mt.run_tool("ue_material_edit", {"material_path": mg, "ops": json.dumps(
        [{"op": "set_material", "props": {"blend_mode": "glassy"}}])}), "translucent")
    data = data_of(ok(call("ue_material_edit", mt.run_tool, "ue_material_edit", {"material_path": mg, "ops": json.dumps(
        [{"op": "set_material", "props": {"blend_mode": "translucent", "two_sided": True}}])},
        _args={"material_path": mg})))
    mat = unreal.EditorAssetLibrary.load_asset(mg)
    check(mat.get_editor_property("blend_mode") == unreal.BlendMode.BLEND_TRANSLUCENT, "blend mode not set", data)
    check(mat.get_editor_property("two_sided") is True, "two sided not set", data)
    check("warning" not in data and "translucent" in str(data.get("settings")), "settings must be reported", data)
    read = data_of(ok(mt.run_tool("ue_material_read", {"material_path": mg})))
    check("translucent" in str(read.get("settings")), "read must show the blend mode", read)


@test
def ue55_spawn_in_the_same_spot_warns():
    """A2.1: two identical actors spawned into one spot were reported as one."""
    ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "PointLight", "[12000,3500,200]", "", "U55_TwinA",
            _args={"label": "U55_TwinA"}))
    text = ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "PointLight", "[12000,3500,200]", "", "U55_TwinB",
                   _args={"label": "U55_TwinB"}))
    check("U55_TwinA" in text and "EXACTLY here" in text, "same-spot twin must be named", text)


@test
def material_edit_can_be_undone():
    n = mat_nodes()
    ok(call("ue_material_edit", mt.run_tool, "ue_material_edit", {"material_path": M, "ops": json.dumps(
        [{"op": "add_node", "ref": "k", "kind": "Constant", "props": {"r": 0.5}}])}, _args={"material_path": M}))
    check(mat_nodes() == n + 1, "node not added")
    ok(ue_undo.ue_undo_tool("undo"))
    check(mat_nodes() == n, "undo did not remove the material node", mat_nodes())


@test
def material_instance_parameters():
    mi = ROOT + "/MI_Live"
    trace("mi: create")
    ok(call("ue_material_create", mt.run_tool, "ue_material_create", {"asset_path": mi, "parent_path": M},
            _args={"asset_path": mi}))
    gc_check("after create")
    trace("mi: read")
    read = data_of(ok(mt.run_tool("ue_material_read", {"material_path": mi})))
    trace("mi: read done")
    gc_check("after read")
    check("Tint" in read.get("parameters", {}) and "Rough" in read.get("parameters", {}), "instance params", read)
    trace("mi: edit")
    ok(mt.run_tool("ue_material_edit", {"material_path": mi, "ops": json.dumps(
        [{"op": "set_param", "name": "Rough", "value": 0.9}, {"op": "set_param", "name": "Tint", "value": [0, 1, 0, 1]}])}))
    trace("mi: verify")
    val = unreal.MaterialEditingLibrary.get_material_instance_scalar_parameter_value(EAL.load_asset(mi), "Rough")
    trace("mi: bad name")
    check(abs(val - 0.9) < 1e-4, "scalar param not set", val)
    err(mt.run_tool("ue_material_edit", {"material_path": mi, "ops": json.dumps(
        [{"op": "set_param", "name": "Roughnes", "value": 1}])}), "Rough")
    # One value of the wrong kind: nothing of the batch is written (it used to stop half-way).
    err(mt.run_tool("ue_material_edit", {"material_path": mi, "ops": json.dumps(
        [{"op": "set_param", "name": "Rough", "value": 0.1}, {"op": "set_param", "name": "Tint", "value": "green"}])}), "Tint")
    val = unreal.MaterialEditingLibrary.get_material_instance_scalar_parameter_value(EAL.load_asset(mi), "Rough")
    check(abs(val - 0.9) < 1e-4, "a refused batch changed the instance", val)


# ---------------------------------------------------------------------------
# Enhanced Input
# ---------------------------------------------------------------------------

IA = ROOT + "/IA_Dash"
IMC = ROOT + "/IMC_Live"


@test
def input_action_context_and_keys():
    ok(it.run_tool("ue_input", {"action": "create_action", "asset_path": IA, "value_type": "bool"}))
    ok(it.run_tool("ue_input", {"action": "create_context", "asset_path": IMC}))
    text = ok(call("ue_input", it.run_tool, "ue_input", {"action": "map_key", "context_path": IMC, "action_path": IA,
                                                          "key": "LeftShift"}, _args={"action": "map_key"}))
    check("LeftShift" in text, "mapping missing", text)
    err(it.run_tool("ue_input", {"action": "map_key", "context_path": IMC, "action_path": IA, "key": "Shiftt"}),
        "LeftShift")
    err(it.run_tool("ue_input", {"action": "map_key", "context_path": IMC, "action_path": ROOT + "/IA_None",
                                 "key": "E"}), "not found")
    maps = data_of(ok(it.run_tool("ue_input", {"action": "list_mappings", "context_path": IMC})))
    check(len(maps.get("mappings", [])) == 1, "mapping count", maps)


def imc_rows():
    return data_of(it.run_tool("ue_input", {"action": "list_mappings", "context_path": IMC})).get("mappings", [])


@test
def input_key_mapping_can_be_undone():
    ok(call("ue_input", it.run_tool, "ue_input", {"action": "map_key", "context_path": IMC, "action_path": IA,
                                                  "key": "E"}, _args={"action": "map_key"}))
    count = len(imc_rows())
    ok(ue_undo.ue_undo_tool("undo"))
    after = len(imc_rows())
    check(after == count - 1, "undo did not remove the key mapping", count, after)


@test
def enhanced_input_blueprint_node():
    bp = ROOT + "/BP_InputUser"
    text = bt.run_tool("ue_bp_create", {"asset_path": bp, "parent_class": "Character"})
    # the empty test project has no template character: the "NO skeletal mesh" warning is expected, the asset is made
    check(text.startswith("✅") or ("NO skeletal mesh" in text and '"created"' in text), "tool did not succeed", text)
    ops = [{"op": "add_node", "ref": "ia", "kind": "enhanced_input", "action": IA},
           {"op": "add_node", "ref": "jump", "kind": "call_function", "function": "Jump"},
           {"op": "connect", "from": "ia.Started", "to": "jump.execute"}]
    text = ok(bt.run_tool("ue_bp_graph_edit", {"blueprint_path": bp, "ops": json.dumps(ops)}))
    data = data_of(text)
    check(data.get("applied") == 3 and (data.get("compile") or {}).get("status") == "ok", "applied + compiled", text[:1500])
    text = bt.run_tool("ue_bp_graph_edit", {"blueprint_path": bp, "ops": json.dumps(
        [{"op": "add_node", "ref": "x", "kind": "enhanced_input", "action": ROOT + "/IA_Missing"}])})
    err(text, "ue_input")
    # same action again -> reuses the existing node instead of a compile error
    data = data_of(ok(bt.run_tool("ue_bp_graph_edit", {"blueprint_path": bp, "ops": json.dumps(
        [{"op": "add_node", "ref": "ia2", "kind": "enhanced_input", "action": IA}])})))
    check((data.get("compile") or {}).get("status") == "ok", "second node for the same action broke compile", data)


# ---------------------------------------------------------------------------
# Recipes (knowledge base must be accurate)
# ---------------------------------------------------------------------------

def _recipe_blocks():
    folder = ue_versions.recipes_dir(unreal.SystemLibrary.get_engine_version())
    for path in sorted(glob.glob(os.path.join(str(folder), "*.md"))):
        text = open(path, encoding="utf-8").read()
        for block in re.findall(r"```python\n(.*?)```", text, re.S):
            yield os.path.basename(path), text, block


@test
def recipes_runnable_ones_execute():
    ran = 0
    for name, text, block in _recipe_blocks():
        if "Verified by test" not in text:
            continue
        result = call("execute_unreal_python", guard.run_guarded, block)
        check(result.startswith("✅"), "recipe %s failed" % name, result)
        ran += 1
    check(ran >= 5, "too few runnable recipes", ran)


@test
def recipes_fragments_use_real_api():
    for name, text, block in _recipe_blocks():
        if "Verified by test" in text:
            continue
        result = guard.get_bridge().run_and_format(guard.guarded_script(block, check_only=True))
        check(result.startswith("✅"), "recipe %s uses API that does not exist" % name, result)


@test
def helper_prefix_cost_is_small():
    """Helpers are sent with every script: measure their exec cost (decides whether caching is worth it)."""
    _bridge.times.clear()
    for _ in range(20):
        _bridge.run("pass", transact=False)
    avg = sum(_bridge.times) / len(_bridge.times)
    RESULTS_EXTRA["helper_exec_ms"] = round(avg * 1000, 2)
    RESULTS_EXTRA["helper_chars"] = len(ue_bridge.PIXIE_COMMON_HELPERS)
    check(avg < 0.25, "helper prefix is slow", avg)


RESULTS_EXTRA = {}


def gc_check(where):
    import gc
    trace("gc " + where)
    gc.collect()
    trace("gc ok " + where)


def trace(msg):
    """Crash hunting: survives a hard editor crash (flushed to disk immediately)."""
    with open(RESULTS + ".trace", "a", encoding="utf-8") as f:
        f.write(msg + "\n")
        f.flush()
        os.fsync(f.fileno())


def _dump(started, running=None):
    tests = list(RESULTS_LIST)
    if running:
        tests.append({"name": running, "ok": False, "error": "editor crashed or hung during this test"})
    with open(RESULTS, "w", encoding="utf-8") as f:
        json.dump({"engine": unreal.SystemLibrary.get_engine_version(), "mode": "live",
                   "seconds": round(time.time() - started, 1), "extra": RESULTS_EXTRA, "tests": tests},
                  f, ensure_ascii=False, indent=2)


def _clean():
    for a in EAS.get_all_level_actors():
        if a.get_actor_label().startswith(("PL_", "UN_", "RB_", "GD_", "Pixie_", "SH_", "BR_", "FS_", "U55_")):
            EAS.destroy_actor(a)
    if EAL.does_directory_exist(ROOT):
        EAL.delete_directory(ROOT)
    # delete_directory silently keeps assets that are still referenced (left from an earlier run):
    # remove them one by one, so tests that create IA_Dash etc. never see "already exists".
    for path in EAL.list_assets(ROOT, True) if EAL.does_directory_exist(ROOT) else []:
        EAL.delete_asset(path)
    EAL.make_directory(ROOT)



# ---------------------------------------------------------------------------
# 1.8.3: UE 5.8 live test / UE 5.7 stress run fixes
# ---------------------------------------------------------------------------

@test
def live58_collision_pseudo_properties_on_actor_and_component():
    ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "cube", "[8000,0,50]", "", "C58_Cube",
            _args={"label": "C58_Cube"}))
    smc = actor("C58_Cube").static_mesh_component
    for name, value in (("CollisionEnabled", "QueryOnly"), ("CollisionProfiles", "Overlap All")):
        ok(ue_bridge.run_with_args(ue_bridge.SET_PROPERTY_SCRIPT, identifier="C58_Cube", property_name=name,
                                   value=value, component_class=""))
    check(smc.get_collision_profile_name() == "OverlapAll", "profile set through the actor",
          smc.get_collision_profile_name())
    ok(ue_bridge.run_with_args(ue_bridge.SET_PROPERTY_SCRIPT, identifier="C58_Cube",
                               property_name="CollisionEnabled", value="Collision Enabled (Query Only)",
                               component_class=""))
    check(smc.get_collision_enabled() == unreal.CollisionEnabled.QUERY_ONLY, "enabled mode",
          smc.get_collision_enabled())
    info = data_of(ok(ue_tools.ue_inspect_properties("C58_Cube", "CollisionEnabled,RelativeScale3D,StaticMesh")))
    props = info.get("properties", {})
    check(props.get("CollisionEnabled") == "QUERY_ONLY", "collision read back", info)
    check(props.get("RelativeScale3D") == [1.0, 1.0, 1.0], "scale read on the root component", info)
    check("Cube" in str(props.get("StaticMesh")), "mesh read on the component", info)
    text = ue_bridge.run_with_args(ue_bridge.SET_PROPERTY_SCRIPT, identifier="C58_Cube",
                                   property_name="bTwoSidedMaterial", value="true", component_class="")
    check("MATERIAL" in text, "two sided explained as a material setting", text)
    text = ue_bridge.run_with_args(ue_bridge.SET_PROPERTY_SCRIPT, identifier="C58_Cube",
                                   property_name="RelativeRotation", value="[0,45,0]", component_class="")
    check(text.startswith("✅") and "Camera property" not in text, "rotation of a mesh actor", text)


@test
def live58_trigger_box_component_by_guessed_name():
    tb = EAS.spawn_actor_from_class(unreal.TriggerBox, unreal.Vector(8000, 400, 100))
    tb.set_actor_label("C58_Trigger")
    ok(call("ue_set_component_property", ue_tools.ue_set_component_property, "C58_Trigger",
            "CollisionProfileName", "OverlapAllDynamic", "CollisionComponent", "", _args={"identifier": "C58_Trigger"}))
    box = tb.get_components_by_class(unreal.BoxComponent)[0]
    check(box.get_collision_profile_name() == "OverlapAllDynamic", "profile on CollisionComp",
          box.get_collision_profile_name())
    text = err(ue_tools.ue_set_component_property("C58_Trigger", "CollisionEnabled", "NoCollision", "FooBar", ""))
    check("available_components" in text and "CollisionComp" in text, "error lists the real component names", text)


@test
def live58_selection_copy_many_with_rotation_then_delete_selected():
    for i in range(2):
        ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "cylinder", "[9000,%d,50]" % (i * 300), "",
                "C58_Cyl%d" % i, _args={"label": "C58_Cyl%d" % i}))
    EAS.set_selected_level_actors([actor("C58_Cyl0"), actor("C58_Cyl1")])
    res = data_of(ok(call("ue_duplicate_actor", ue_tools.ue_duplicate_actor, "selection", "[200,0,0]", "C58_Copy",
                          2, "", "[0,90,0]", _args={"identifier": "selection"})))
    check(res.get("duplicated") == 4, "2 sources x 2 copies", res)
    copies = [actor("C58_Copy_%d" % i) for i in range(1, 5)]
    check(all(c is not None for c in copies), "numbered labels", res)
    check(all(abs(c.get_actor_rotation().yaw - 90) < 0.5 for c in copies), "rotate_by applied", res)
    xs = sorted(round(c.get_actor_location().x) for c in copies)
    check(xs == [9200, 9200, 9400, 9400], "copy k at k*offset", xs)
    EAS.set_selected_level_actors(copies)
    res = data_of(ok(call("ue_delete_actor", ue_tools.ue_delete_actor, "selection", _args={"identifier": "selection"})))
    check(res.get("deleted_count") == 4, "deleted exactly the selection", res)
    check(actor("C58_Cyl0") is not None and actor("C58_Cyl1") is not None, "sources kept")
    EAS.set_selected_level_actors([])
    err(ue_tools.ue_delete_actor("selection"), "Nothing is selected")


@test
def live58_visual_only_copy_has_the_look_not_the_class():
    ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "cone", "[9500,0,50]", "", "C58_Cone",
            _args={"label": "C58_Cone"}))
    res = data_of(ok(call("ue_duplicate_actor", ue_tools.ue_duplicate_actor, "C58_Cone", "[0,300,0]", "C58_Look",
                          1, "", "", True, _args={"identifier": "C58_Cone"})))
    look = actor("C58_Look")
    check(look is not None and look.get_class().get_name() == "StaticMeshActor", "plain mesh actor", res)
    check("Cone" in look.static_mesh_component.static_mesh.get_name(), "same mesh", res)
    check("visual_only" in res.get("note", ""), "the kind of copy is reported", res)


@test
def live58_undo_steps_over_a_selection_click():
    ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "cube", "[10000,0,50]", "", "C58_Undo",
            _args={"label": "C58_Undo"}))
    with unreal.ScopedEditorTransaction("Clicking on Elements"):
        EAS.set_selected_level_actors([actor("C58_Undo")])
    top = history()["undo"][0]
    check(top == "Clicking on Elements", "the click is a transaction on top of Pixie's step", history())
    text = ok(ue_undo.ue_undo_tool("undo"))
    check(actor("C58_Undo") is None, "Pixie's spawn undone through the selection step", text)


@test
def live58_delete_asset_checks_references():
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    unreal.EditorLoadingAndSavingUtils.save_dirty_packages(False, True)   # assets left unsaved by earlier tests
    mat = tools.create_asset("M_C58_Parent", ROOT, unreal.Material, unreal.MaterialFactoryNew())
    mi = tools.create_asset("MI_C58_Child", ROOT, unreal.MaterialInstanceConstant,
                            unreal.MaterialInstanceConstantFactoryNew())
    unreal.MaterialEditingLibrary.set_material_instance_parent(mi, mat)
    EAL.save_asset(mat.get_path_name())
    EAL.save_asset(mi.get_path_name())
    parent, child = ROOT + "/M_C58_Parent", ROOT + "/MI_C58_Child"
    err(ue_tools.ue_delete_asset(parent), "nothing was deleted", "MI_C58_Child")
    check(EAL.does_asset_exist(parent), "a used asset is not deleted")
    res = data_of(ok(ue_tools.ue_delete_asset(child)))
    check(not EAL.does_asset_exist(child) and res.get("deleted_count") == 1, "unused asset deleted", res)
    # an UNSAVED user of the asset is invisible to the registry: refused until saved
    mi2 = tools.create_asset("MI_C58_Unsaved", ROOT, unreal.MaterialInstanceConstant,
                             unreal.MaterialInstanceConstantFactoryNew())
    unreal.MaterialEditingLibrary.set_material_instance_parent(mi2, mat)
    err(ue_tools.ue_delete_asset(parent), "UNSAVED", "MI_C58_Unsaved")
    check(EAL.does_asset_exist(parent), "not deleted while an unsaved asset may use it")
    unreal.EditorLoadingAndSavingUtils.save_dirty_packages(False, True)
    ok(ue_tools.ue_delete_asset(ROOT + "/MI_C58_Unsaved"))
    # an actor of the open level that uses it
    ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "cube", "[11000,0,50]", "", "C58_MatUser",
            _args={"label": "C58_MatUser"}))
    actor("C58_MatUser").static_mesh_component.set_material(0, mat)
    err(ue_tools.ue_delete_asset(parent), "C58_MatUser")
    EAS.destroy_actor(actor("C58_MatUser"))
    res = data_of(ok(ue_tools.ue_delete_asset(parent)))
    check(not EAL.does_asset_exist(parent), "deleted once nothing uses it", res)
    text = err(ue_tools.ue_delete_asset("/Engine/BasicShapes/Cube"), "only project assets")
    check(EAL.does_asset_exist("/Engine/BasicShapes/Cube"), "engine content refused", text)


# Last on purpose: it switches the editor to a new level.
@test
def regress_new_level_create_and_switch_does_not_crash():
    ok(spawn("RG_BeforeSwitch"))
    path = "/Game/PixieTests/Lvl_RegressNew"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        unreal.EditorAssetLibrary.delete_asset(path)
    # the level has unsaved changes (the actor spawned above): switching must be asked for explicitly
    err(ue_tools.ue_load_level(path, True, "basic"), "UNSAVED")
    text = ok(call("ue_load_level", ue_tools.ue_load_level, path, True, "basic", "discard",
                   _args={"level_path": path}))
    check(unreal.EditorAssetLibrary.does_asset_exist(path), "level asset created", text)
    err(ue_tools.ue_load_level(path, True), "already exists")
    err(ue_tools.ue_load_level("/Game/PixieTests/Lvl_NoSuchLevel"), "No level at this path")

# ---------------------------------------------------------------------------
# 1.8.6: UE 5.5 stress run (REPORT_pixie_ue55_stress_1.8.5) — reproductions of the tool defects
# ---------------------------------------------------------------------------

def call_in_turn(tool_name, fn, *args, **kwargs):
    """Like call(), but the model's turn goes on (several tools of ONE user request)."""
    margs = kwargs.pop("_args", None) or {}
    entry = journal.begin(tool_name, margs)
    token = ue_bridge.UNDO_TITLE.set(entry.title if entry is not None else None)
    try:
        result = fn(*args, **kwargs)
    finally:
        ue_bridge.UNDO_TITLE.reset(token)
    journal.finish(entry, str(result))
    return result


@test
def ue55_select_and_focus_prefer_exact_label():
    """A1.4: 'Cube,Sphere' selected SM_ChamferCube2 and SkyAtmosphere (first substring hit in the level)."""
    # spawned FIRST, so a level-order substring search meets them before the exact ones (as in the template level)
    ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "cube", "[12000,0,50]", "", "U55_SM_ChamferZqCube2",
            _args={"label": "U55_SM_ChamferZqCube2"}))
    ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "sphere", "[12000,300,50]", "", "U55_SkyAtmoZqSphere",
            _args={"label": "U55_SkyAtmoZqSphere"}))
    ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "cube", "[12000,600,50]", "", "ZqCube",
            _args={"label": "ZqCube"}))
    ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "sphere", "[12000,900,50]", "", "ZqSphere",
            _args={"label": "ZqSphere"}))
    text = ok(ue_bridge.run_with_args(ue_bridge.SELECT_ACTORS_SCRIPT, identifiers=["ZqCube", "ZqSphere"]))
    labels = sorted(a.get_actor_label() for a in EAS.get_selected_level_actors())
    check(labels == ["ZqCube", "ZqSphere"], "exact labels must win over substring hits", labels, text)
    check("ZqCube" in text and "label" in text, "the reply must show labels", text)
    text = ue_bridge.run_with_args(ue_bridge.FOCUS_ACTORS_SCRIPT, identifiers=["ZqCube"])
    labels = sorted(a.get_actor_label() for a in EAS.get_selected_level_actors())
    check(labels == ["ZqCube"], "focus picked another actor", labels, text)
    # an ambiguous partial name is reported, not silently replaced by the first hit
    text = ue_bridge.run_with_args(ue_bridge.SELECT_ACTORS_SCRIPT, identifiers=["Zq"])
    check("ambiguous" in text.lower(), "ambiguity not reported", text)
    for a in EAS.get_all_level_actors():
        if a.get_actor_label() in ("ZqCube", "ZqSphere"):
            EAS.destroy_actor(a)


@test
def ue55_light_color_on_light_actor_is_applied():
    """A1.3/A2.1/A2.5: LightColor on a PointLight ACTOR returned ✅ and the light stayed white."""
    ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "PointLight", "[12000,2000,200]", "", "U55_Lamp",
            _args={"label": "U55_Lamp"}))
    text = ue_bridge.run_with_args(ue_bridge.SET_PROPERTY_SCRIPT, identifier="U55_Lamp", property_name="LightColor",
                                   value="[255,200,100]", component_class="")
    col = actor("U55_Lamp").get_component_by_class(unreal.PointLightComponent).get_editor_property("light_color")
    check([col.r, col.g, col.b] == [255, 200, 100], "light colour not applied", [col.r, col.g, col.b], text)
    check(str(text).startswith("✅"), "tool must report success only when applied", text)


@test
def ue55_undo_after_a_command_that_changed_nothing():
    """B2.7: 'отмени последнее' after a no-op command refused with «another edit (Pixie #27 …)» — its own step."""
    ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "PointLight", "[12000,2500,200]", "", "U55_NoOp",
            _args={"label": "U55_NoOp"}))
    ok(call("ue_set_property", ue_bridge.run_with_args, ue_bridge.SET_PROPERTY_SCRIPT, identifier="U55_NoOp",
            property_name="Intensity", value="7000", component_class="", _args={"identifier": "U55_NoOp"}))
    # the same value again: Unreal keeps no transaction for an edit that changed nothing
    ok(call("ue_set_property", ue_bridge.run_with_args, ue_bridge.SET_PROPERTY_SCRIPT, identifier="U55_NoOp",
            property_name="Intensity", value="7000", component_class="", _args={"identifier": "U55_NoOp"}))
    text = ue_undo.ue_undo_tool("undo")
    check("another edit" not in text, "own earlier step taken for the user's edit", text, history())
    check(text.startswith("✅"), "undo of a no-op command must not fail", text)
    comp = actor("U55_NoOp").get_component_by_class(unreal.PointLightComponent)
    check(abs(comp.get_editor_property("intensity") - 7000) < 0.1, "earlier command must stay", text)


@test
def ue55_undo_does_not_restore_a_mapping_to_a_deleted_action():
    """D1.6/D2.3: undo of 'unmap Q + delete IA_Dash' brought back Q → IA_Dash that no longer exists."""
    ia = ROOT + "/IA_U55Dash"
    imc = ROOT + "/IMC_U55"
    ok(it.run_tool("ue_input", {"action": "create_action", "asset_path": ia, "value_type": "bool"}))
    ok(it.run_tool("ue_input", {"action": "create_context", "asset_path": imc}))
    ok(call("ue_input", it.run_tool, "ue_input", {"action": "map_key", "context_path": imc, "action_path": ia,
                                                  "key": "Q"}, _args={"action": "map_key"}))
    ok(call_in_turn("ue_input", it.run_tool, "ue_input", {"action": "unmap_key", "context_path": imc,
                                                          "action_path": ia, "key": "Q"}, _args={"action": "unmap_key"}))
    ok(call_in_turn("ue_delete_asset", ue_tools.ue_delete_asset, ia, True, _args={"paths": ia}))
    journal.end_turn()
    text = ue_undo.ue_undo_tool("undo")
    rows = data_of(it.run_tool("ue_input", {"action": "list_mappings", "context_path": imc})).get("mappings", [])
    check(not rows, "a mapping to the deleted action came back", rows, text)
    check("deleted" in text.lower(), "the reply must say why it was not undone", text)


@test
def ue55_bp_components_list_has_no_duplicates():
    """B2.1/B2.5: components_now printed every component twice."""
    bp = ROOT + "/BP_U55Comps"
    bt.run_tool("ue_bp_create", {"asset_path": bp, "parent_class": "Actor"})
    text = bt.run_tool("ue_bp_components", {"blueprint_path": bp, "action": "add", "component_class": "PointLightComponent",
                                             "component_name": "LampLight"})
    text = bt.run_tool("ue_bp_components", {"blueprint_path": bp, "action": "add", "component_class": "BoxComponent",
                                             "component_name": "TriggerBox"})
    now = data_of(text).get("components_now") or []
    check(len(now) == len(set(now)), "duplicate names in components_now", now, text)


@test
def ue55_subtractive_brush_with_nothing_to_cut_is_not_left_behind():
    """G1.5: a subtractive brush over mesh walls cuts nothing, but the useless Box Brush stayed in the level."""
    before = {a.get_name() for a in EAS.get_all_level_actors()}
    text = call("ue_add_brush", ue_tools.ue_add_brush, "box", "[13000,0,100]", "", "subtractive", "", "U55_Cut",
                _args={"label": "U55_Cut"})
    new = [a.get_actor_label() for a in EAS.get_all_level_actors() if a.get_name() not in before]
    check(not new, "a brush that cuts nothing must not be created", new, text)
    check(str(text).startswith("❌"), "the reply must say nothing was made", text)


@test
def ue55_beside_with_explicit_higher_z():
    """F2.2: 'второй куб рядом, чуть выше' — location.z was ignored with relative_to."""
    ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "cube", "[14000,0,-50]", "", "U55_Floor",
            _args={"label": "U55_Floor"}))
    actor("U55_Floor").set_actor_scale3d(unreal.Vector(10.0, 10.0, 1.0))
    ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "cube", "[14000,0,50]", "", "U55_First",
            _args={"label": "U55_First"}))
    text = ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "cube", "[14000,0,160]", "", "U55_Second",
                   "U55_First", "right", _args={"label": "U55_Second"}))
    o, e = actor("U55_Second").get_actor_bounds(False)
    check(abs(o.z - 160) < 1.0, "the asked height must be kept beside the target", o, text)


@test
def ue55_line_trace_works_in_the_editor_world():
    """Probe for the floor checks: does a downward line trace hit a mesh in the editor world (no PIE)?"""
    ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "cube", "[15000,0,-50]", "", "U55_TraceFloor",
            _args={"label": "U55_TraceFloor"}))
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    hit = unreal.SystemLibrary.line_trace_single(world, unreal.Vector(15000, 0, 500), unreal.Vector(15000, 0, -500),
                                                 unreal.TraceTypeQuery.TRACE_TYPE_QUERY1, False, [],
                                                 unreal.DrawDebugTrace.NONE, True)
    check(hit is not None, "line_trace_single returned None", hit)
    t = hit.to_tuple()
    RESULTS_EXTRA["line_trace_tuple"] = repr(t)[:600]
    blocking, impact = t[0], t[4]
    check(blocking and abs(impact.z) < 1.0, "trace must hit the floor top z=0", t)


@test
def ue55_function_setter_converts_and_verifies_colours():
    """A1.3 root cause: a function-backed setter got [255,200,100] as is; set_light_color clamped it to white."""
    ok(call("ue_spawn_actor", ue_tools.ue_spawn_actor, "PointLight", "[12000,3000,200]", "", "U55_SetterLamp",
            _args={"label": "U55_SetterLamp"}))
    script = ("_a = _find_actor('U55_SetterLamp')\n"
              "_c = _a.get_component_by_class(unreal.PointLightComponent)\n"
              "_v = _pixie_coerce_like(unreal.LinearColor(1, 1, 1, 1), _parse_value('[255,200,100]'), 'light_color')\n"
              "_c.set_light_color(_v)\n"
              "_k = _c.get_editor_property('light_color')\n"
              "_output({'linear': [_v.r, _v.g, _v.b], 'color': [_k.r, _k.g, _k.b]})\n")
    text = ue_bridge.run_with_args(script)
    raw = str(text)
    try:
        data = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])
    except ValueError:
        data = {}
    check(data.get("color") == [255, 200, 100], "sRGB 0-255 must survive the setter", text)
    lin = data.get("linear") or [9, 9, 9]
    check(all(0.0 <= v <= 1.0 for v in lin) and lin[0] > lin[1] > lin[2], "linear colour expected", text)


@test
def content_generate_and_import_texture_set_sound_and_material():
    """generate_texture / generate_sound (stdlib, no keys) + ue_import: textures with the right compression and sRGB,
    a SoundWave, and a material wired from the set — the second brain's asset path on every UE version."""
    import content_tools as cont
    out = os.path.join(os.path.dirname(RESULTS), "generated")
    tex = cont.make_texture("bricks", name="LiveWall", size=128, maps="all", seed=4, folder=out)
    snd = cont.make_sound("coin", name="LiveCoin", folder=out)
    dest = ROOT + "/Content"
    text = ok(cont.ue_import({"files": list(tex["files"].values()) + [snd["file"]], "destination": dest,
                              "make_material": True, "replace": True}))
    base = unreal.load_asset(dest + "/T_LiveWall_BaseColor")
    normal = unreal.load_asset(dest + "/T_LiveWall_Normal")
    rough = unreal.load_asset(dest + "/T_LiveWall_Roughness")
    wav = unreal.load_asset(dest + "/LiveCoin")
    check(isinstance(base, unreal.Texture2D) and isinstance(normal, unreal.Texture2D), "textures imported", text)
    check(isinstance(rough, unreal.Texture2D), "roughness imported", text)
    check(isinstance(wav, unreal.SoundWave), "sound imported as SoundWave", text)
    check(normal.get_editor_property("compression_settings") == unreal.TextureCompressionSettings.TC_NORMALMAP,
          "normal map compression", normal.get_editor_property("compression_settings"))
    check(not normal.get_editor_property("srgb") and not rough.get_editor_property("srgb"), "linear data maps")
    check(base.get_editor_property("srgb"), "base color stays sRGB")
    mats = [a for a in EAL.list_assets(dest, recursive=False) if "/M_" in a]
    check(mats, "a material was made from the set", text, EAL.list_assets(dest, recursive=False))
    mat = unreal.load_asset(mats[0].split(".")[0])
    check(isinstance(mat, unreal.Material), "material asset", mats)
    mel = unreal.MaterialEditingLibrary
    check(mel.get_material_property_input_node(mat, unreal.MaterialProperty.MP_BASE_COLOR) is not None,
          "BaseColor is wired", text)
    check(mel.get_material_property_input_node(mat, unreal.MaterialProperty.MP_NORMAL) is not None,
          "Normal is wired", text)
    again = ok(cont.ue_import({"files": [tex["files"]["basecolor"]], "destination": dest, "replace": True}))
    check("T_LiveWall_BaseColor" in again, "re-import replaces in place", again)
    err(cont.ue_import({"files": [os.path.join(out, "missing.png")], "destination": dest}), "not found")


@test
def unreal_mcp_proxy_answers_on_59_and_refuses_before():
    """UE 5.9+: the official ModelContextProtocol server (auto-start written by Pixie) is reachable through
    unreal_mcp; older engines get a clear "needs 5.9" answer without any network call."""
    import unreal_mcp as um
    version = ue_versions.major_minor(unreal.SystemLibrary.get_engine_version())
    if not um.supported(version):
        text = um.call_tool({"action": "list_toolsets"}, version=version, starter=lambda: "")
        check("5.9" in text, "older engine refused", text)
        return
    unreal.SystemLibrary.execute_console_command(None, "ModelContextProtocol.StartServer")
    RESULTS_EXTRA["mcp_note"] = "server started in-process; HTTP is served from the game thread, checked by the app"

def main():
    started = time.time()
    if PLUGIN is None:
        RESULTS_LIST.append({"name": "plugin_loaded", "ok": False, "error": "PixieBridge is not loaded"})
        _dump(started)
        return
    _clean()
    for fn in TESTS:
        if FILTER and FILTER not in fn.__name__.lower():
            continue
        _dump(started, running=fn.__name__)
        t0 = time.time()
        entry = {"name": fn.__name__, "ok": True}
        try:
            fn()
        except Fail as exc:
            entry.update(ok=False, error=str(exc))
        except Exception:
            entry.update(ok=False, error=traceback.format_exc()[-3000:])
        entry["seconds"] = round(time.time() - t0, 2)
        # Forced GC after every test: a broken Python wrapper crashes the editor here, next to its cause.
        gc_check("after test " + fn.__name__)
        RESULTS_LIST.append(entry)
        unreal.log("[PixieLive] %s %s" % ("PASS" if entry["ok"] else "FAIL", fn.__name__))
    _dump(started)


try:
    main()
finally:
    unreal.SystemLibrary.quit_editor()
