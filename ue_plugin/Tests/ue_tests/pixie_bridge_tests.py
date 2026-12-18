"""PixieBridge integration tests. Run INSIDE Unreal Editor (see ../run_tests.ps1).

Two layers are tested against a real engine:
  * plugin: unreal.PixieBlueprintLibrary.execute(json) directly;
  * tools:  the real Pixie tools from agent/ue_blueprint_tools.py (what Gemini calls),
            with Remote Execution replaced by in-process exec of the very same script text.

Environment (set by run_tests.ps1):
  PIXIE_AGENT_DIR           path to the repo's agent/ folder
  PIXIE_TEST_RESULTS        where to write results.json
  PIXIE_TEST_FILTER         optional substring: run only matching tests
  PIXIE_TEST_EXPECT_PLUGIN  "1" (default) or "0" for the no-plugin fallback run
"""

import contextlib
import io
import json
import os
import sys
import time
import traceback
import types

import unreal

AGENT_DIR = os.environ["PIXIE_AGENT_DIR"]
RESULTS = os.environ["PIXIE_TEST_RESULTS"]
FILTER = os.environ.get("PIXIE_TEST_FILTER", "").lower()
EXPECT_PLUGIN = os.environ.get("PIXIE_TEST_EXPECT_PLUGIN", "1") == "1"
ROOT = "/Game/PixieTests"

# ---------------------------------------------------------------------------
# Load the real Pixie tool layer with a local "bridge"
# ---------------------------------------------------------------------------
sys.path.insert(0, AGENT_DIR)
_lic = types.ModuleType("licensing")           # Pro check is not what we test here
_lic.requires_pro = lambda msg="": (lambda f: f)
_lic.is_pro_active = lambda: True
_lic.PRO_PURCHASE_URL = "https://example.invalid"
sys.modules["licensing"] = _lic

import ue58_core  # noqa: E402
import ue_blueprint_tools as bt  # noqa: E402
import ue_tools  # noqa: E402


class LocalBridge:
    """Same wrapping as ue_bridge.UEBridge.run, executed in this editor instead of over the network."""

    def run(self, script_body, exec_mode=None, transact=None):
        import ue_bridge
        wrapped = ue_bridge.build_remote_script(script_body, transact)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                exec(compile(wrapped, "<pixie-remote>", "exec"), {"__name__": "__pixie_remote__"})
        except Exception:
            return {"success": False, "result": traceback.format_exc(), "output": buf.getvalue()}
        return {"success": True, "output": buf.getvalue()}

    def run_and_format(self, script_body, exec_mode=None, transact=None):
        import ue_bridge
        real = ue_bridge.UEBridge.run_and_format
        return real(self, script_body, exec_mode, transact)


_bridge = LocalBridge()
bt.get_bridge = lambda: _bridge
ue_tools.get_bridge = lambda: _bridge


def tool(_tool_name, **args):
    """Calls a Pixie tool exactly like main.py does. Returns (text, last JSON object or {})."""
    text = bt.run_tool(_tool_name, args)
    data = {}
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
                break
            except ValueError:
                pass
    return text, data


def plugin(req):
    raw = unreal.PixieBlueprintLibrary.execute(json.dumps(req))
    return json.loads(raw)


# ---------------------------------------------------------------------------
# Tiny test framework
# ---------------------------------------------------------------------------
TESTS = []
RESULTS_LIST = []


def test(fn):
    TESTS.append(fn)
    return fn


class Fail(Exception):
    pass


def check(cond, msg, *ctx):
    if not cond:
        extra = " | ".join(str(c)[:1500] for c in ctx)
        raise Fail(msg + (" :: " + extra if extra else ""))


def ok_text(text):
    check(text.startswith("✅"), "tool did not succeed", text)


def err_text(text, *needles):
    check(text.startswith("❌"), "tool was expected to fail", text)
    for needle in needles:
        check(needle.lower() in text.lower(), "error text lacks '%s'" % needle, text)


def bp_path(name):
    return "%s/%s" % (ROOT, name)


def fresh_bp(name, parent="Actor"):
    path = bp_path(name)
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        unreal.EditorAssetLibrary.delete_asset(path)
    text, data = tool("ue_bp_create", asset_path=path, parent_class=parent)
    # This throw-away test project has no template character, so a Character Blueprint gets the (correct) warning
    # "NO skeletal mesh": the tool ran and created the asset — not a failure.
    if parent == "Character" and "NO skeletal mesh" in text and data.get("created"):
        pass
    else:
        ok_text(text)
    return path


def graph(path, graph_name="EventGraph", **extra):
    req = {"cmd": "read_graph", "blueprint": path, "graph": graph_name, "limit": 150}
    req.update(extra)
    data = plugin(req)
    check(data.get("ok"), "read_graph failed", data)
    return data


def find_node(g, **fields):
    """Finds a node by language-neutral fields (function=..., event=..., kind=...): titles are localized."""
    for n in g["nodes"]:
        if all(str(n.get(k, "")).lower() == str(v).lower() for k, v in fields.items()):
            return n
    raise Fail("node %s not in graph: %s" % (fields, [(n["kind"], n.get("function") or n.get("event") or n.get("variable")) for n in g["nodes"]]))


def pin(node, name):
    for p in node["pins"]:
        if p["n"].lower() == name.lower():
            return p
    raise Fail("pin '%s' not on %s: %s" % (name, node["title"], [p["n"] for p in node["pins"]]))


def edit(path, ops, graph_name="EventGraph", **extra):
    args = {"blueprint_path": path, "graph": graph_name, "ops": json.dumps(ops)}
    args.update(extra)
    return tool("ue_bp_graph_edit", **args)


def compile_status(data):
    return (data.get("compile") or {}).get("status")


# ===========================================================================
# Fallback run (plugin NOT installed)
# ===========================================================================
if not EXPECT_PLUGIN:

    @test
    def fallback_plugin_absent():
        check(getattr(unreal, "PixieBlueprintLibrary", None) is None, "plugin unexpectedly loaded")
        text, data = tool("ue_bp_manage", action="plugin_status")
        ok_text(text)
        check(data.get("plugin_installed") is False, "status must say not installed", text)

    @test
    def fallback_create_and_components_work():
        path = fresh_bp("BP_NoPlugin")
        text, data = tool("ue_bp_components", blueprint_path=path, action="add", component_class="BoxComponent", component_name="Trigger")
        ok_text(text)
        text, data = tool("ue_bp_describe", blueprint_path=path)
        ok_text(text)
        check("Trigger" in text and data.get("plugin_installed") is False, "fallback describe must list components", text)

    @test
    def fallback_graph_edit_explains_plugin():
        text, _ = edit(bp_path("BP_NoPlugin"), [{"op": "add_node", "kind": "branch"}])
        err_text(text, "PixieBridge", "installs it automatically", "restarted")

    @test
    def fallback_simple_variable_still_works():
        text, data = tool("ue_bp_variables", blueprint_path=bp_path("BP_NoPlugin"), action="add", name="Speed", type="float")
        ok_text(text)
        check(data.get("added") == "Speed", "fallback variable add", text)

    @test
    def fallback_complex_variable_refused():
        text, _ = tool("ue_bp_variables", blueprint_path=bp_path("BP_NoPlugin"), action="add", name="Targets", type="array<object:Actor>")
        err_text(text, "PixieBridge")

# ===========================================================================
# Plugin run
# ===========================================================================
else:

    # ---------------- protocol / status ----------------

    @test
    def info_and_status():
        info = json.loads(unreal.PixieBlueprintLibrary.get_api_info())
        check(info.get("ok") and info.get("api") >= 1, "api info", info)
        check(unreal.SystemLibrary.get_engine_version().startswith(info["engine"].rsplit(".", 1)[0]), "engine version matches", info)
        for cmd in ("describe", "read_graph", "edit_graph", "variables", "functions", "find_nodes", "compile", "interfaces"):
            check(cmd in info["commands"], "command missing: " + cmd, info)
        text, data = tool("ue_bp_manage", action="plugin_status")
        ok_text(text)
        check(data.get("plugin_installed") is True, "status must say installed", text)

    @test
    def protocol_rejects_garbage():
        raw = unreal.PixieBlueprintLibrary.execute("not json")
        check(json.loads(raw)["ok"] is False, "invalid json must fail", raw)
        data = plugin({"cmd": "explode"})
        check(not data["ok"] and "edit_graph" in data.get("hints", []), "unknown cmd lists real cmds", data)
        data = plugin({"cmd": "describe", "blueprint": "/Game/Nope/BP_Missing"})
        check(not data["ok"] and "not found" in data["error"], "missing BP", data)

    # ---------------- create / describe ----------------

    @test
    def create_describe():
        path = fresh_bp("BP_Door")
        text, data = tool("ue_bp_describe", blueprint_path=path)
        ok_text(text)
        check(data.get("parent") == "Actor" and data.get("status") in ("ok", "warnings"), "describe", data)
        check(any(g["name"] == "EventGraph" for g in data["event_graphs"]), "event graph listed", data)
        text, _ = tool("ue_bp_create", asset_path=path)
        err_text(text, "already exists")
        text, _ = tool("ue_bp_create", asset_path=bp_path("BP_Bad"), parent_class="NoSuchClassXYZ")
        err_text(text, "not found")

    # ---------------- variables ----------------

    @test
    def variables_add_types_defaults():
        path = fresh_bp("BP_Vars")
        cases = [("Health", "float", "100", "100"), ("IsOpen", "bool", "true", "True"), ("Score", "int", "7", "7"),
                 ("Title", "string", "Hello door", "Hello door"), ("Spawn", "vector", "[1,2,3]", "X=1"),
                 ("Turn", "rotator", "[0,90,0]", "Yaw=90"), ("Labels", "array<name>", '["a","b"]', "a"),
                 ("Target", "object:Actor", None, None), ("Lookup", "map<name,int>", None, None)]
        for name, typ, default, expect in cases:
            args = dict(blueprint_path=path, action="add", name=name, type=typ)
            if default is not None:
                args["default"] = default
            text, data = tool("ue_bp_variables", **args)
            ok_text(text)
            var = data.get("variable") or {}
            check(var.get("name") == name, "variable %s returned" % name, text)
            if expect:
                check(expect in str(var.get("value")), "default of %s" % name, var)
        text, data = tool("ue_bp_variables", blueprint_path=path, action="list")
        names = [v["name"] for v in data.get("variables", [])]
        check(set(n for n, *_ in cases) <= set(names), "list has all", names)

    @test
    def variables_reject_bad_input():
        path = bp_path("BP_Vars")
        text, _ = tool("ue_bp_variables", blueprint_path=path, action="add", name="Broken", type="flaot")
        err_text(text, "Unknown type 'flaot'")
        text, _ = tool("ue_bp_variables", blueprint_path=path, action="add", name="Health", type="float")
        err_text(text, "already exists")
        text, _ = tool("ue_bp_variables", blueprint_path=path, action="rename", name="Helth", new_name="HP")
        err_text(text, "not found", "Health")
        text, _ = tool("ue_bp_variables", blueprint_path=path, action="update", name="Score", default="lots")
        err_text(text, "default value failed")
        text, _ = tool("ue_bp_variables", blueprint_path=path, action="add", name="Who", type="object:NoSuchClassQQ")
        err_text(text, "not found")
        text, _ = tool("ue_bp_variables", blueprint_path=path, action="add", name="Lives", type="int", default="many")
        err_text(text, "NOT added")
        text, data = tool("ue_bp_variables", blueprint_path=path, action="list")
        check("Lives" not in [v["name"] for v in data["variables"]], "failed add left nothing behind", data)

    @test
    def variables_rename_flags_remove():
        path = bp_path("BP_Vars")
        text, data = tool("ue_bp_variables", blueprint_path=path, action="update", name="Health",
                          instance_editable="true", category="Stats", tooltip="Hit points")
        ok_text(text)
        var = data["variable"]
        check(var.get("instance_editable") and var.get("category") == "Stats", "flags", var)
        text, data = tool("ue_bp_variables", blueprint_path=path, action="rename", name="Score", new_name="Points")
        ok_text(text)
        check(data["variable"]["name"] == "Points", "renamed", data)
        text, _ = tool("ue_bp_variables", blueprint_path=path, action="remove", name="Points")
        ok_text(text)
        text, data = tool("ue_bp_variables", blueprint_path=path, action="list")
        check("Points" not in [v["name"] for v in data["variables"]], "removed", data)

    # ---------------- find_nodes: what the model searches ----------------

    @test
    def find_nodes_core_queries():
        path = bp_path("BP_Door")
        expectations = [("print string", "KismetSystemLibrary.PrintString"), ("delay", "KismetSystemLibrary.Delay"),
                        ("branch", "branch"), ("begin play", "ReceiveBeginPlay"),
                        ("set timer by event", "K2_SetTimerDelegate"), ("line trace by channel", "LineTraceSingle"),
                        ("get player character", "GetPlayerCharacter"), ("for each loop", "ForEachLoop")]
        for query, expected in expectations:
            text, data = tool("ue_bp_find_nodes", query=query, blueprint_path=path, limit=8)
            ok_text(text)
            hay = json.dumps(data.get("results", [])[:8])
            check(expected.lower() in hay.lower(), "'%s' should find %s" % (query, expected), hay[:600])
        text, data = tool("ue_bp_find_nodes", query="zzqqxx nothing")
        ok_text(text)
        check(data.get("results") == [] and data.get("note"), "empty search explains", data)

    # ---------------- edit_graph: the main path ----------------

    @test
    def graph_beginplay_print():
        path = bp_path("BP_Door")
        text, data = edit(path, [
            {"op": "add_node", "ref": "ev", "kind": "event", "event": "BeginPlay"},
            {"op": "add_node", "ref": "p", "kind": "call_function", "function": "KismetSystemLibrary.PrintString",
             "pins": {"InString": "Hello from Pixie", "Duration": 3}},
            {"op": "connect", "from": "ev.then", "to": "p.execute"},
        ])
        ok_text(text)
        check(data.get("applied") == 3 and compile_status(data) == "ok", "applied + compiled", data)
        check(data.get("saved") is True, "asset saved", data)
        g = graph(path)
        p = find_node(g, function="KismetSystemLibrary.PrintString")
        check(pin(p, "InString").get("v") == "Hello from Pixie", "pin default", p)
        check(pin(p, "execute").get("to"), "exec linked", p)
        ev = find_node(g, event="ReceiveBeginPlay")
        check(not ev.get("disabled"), "ghost BeginPlay enabled", ev)

    @test
    def graph_existing_event_is_reused():
        path = bp_path("BP_Door")
        before = graph(path)["total_nodes"]
        text, data = edit(path, [{"op": "add_node", "ref": "ev", "kind": "event", "event": "Event BeginPlay"}])
        ok_text(text)
        check(data["nodes"][0].get("existing") is True, "existing event reused", data)
        check(graph(path)["total_nodes"] == before, "no duplicate event node")

    @test
    def graph_atomic_rollback():
        path = bp_path("BP_Door")
        before = graph(path)
        text, data = edit(path, [
            {"op": "add_node", "ref": "b", "kind": "branch"},
            {"op": "add_node", "ref": "s", "kind": "sequence"},
            {"op": "connect", "from": "b.then", "to": "s.NoSuchPin"},
        ])
        err_text(text, "op #2", "rolled back", "NoSuchPin")
        check("then_0" in text or "in execute" in text, "hints list real pins", text)
        after = graph(path)
        check(after["total_nodes"] == before["total_nodes"], "node count restored", before["total_nodes"], after["total_nodes"])
        kinds = [n["kind"] for n in after["nodes"]]
        check("IfThenElse" not in kinds and "ExecutionSequence" not in kinds, "branch/sequence removed by rollback", kinds)

    @test
    def graph_rejects_hallucinated_names():
        path = bp_path("BP_Door")
        text, _ = edit(path, [{"op": "add_node", "kind": "call_function", "function": "PrintStrng"}])
        err_text(text, "no blueprint-callable function")
        text, _ = edit(path, [{"op": "add_node", "kind": "call_function", "function": "KismetSystemLibrary.PrintStrng"}])
        err_text(text, "not found on KismetSystemLibrary", "PrintString")
        text, _ = edit(path, [{"op": "add_node", "kind": "event", "event": "OnSpawned"}])
        err_text(text, "event 'OnSpawned' not found")
        text, _ = edit(path, [{"op": "add_node", "kind": "k2node_magic"}])
        err_text(text, "unknown node kind", "call_function")
        text, _ = edit(path, [{"op": "add_node", "kind": "variable_get", "variable": "Helth"}])
        err_text(text, "variable 'Helth' not found")
        text, _ = edit(path, [{"op": "explode"}])
        err_text(text, "unknown op", "add_node")
        text, _ = edit(path, [{"op": "add_node", "kind": "call_function", "function": "KismetSystemLibrary.PrintString",
                               "pins": {"Duration": "abc"}}])
        err_text(text, "invalid value 'abc'")
        text, _ = edit(path, [{"op": "add_node", "kind": "input_key", "key": "SpaceBarr"}])
        err_text(text, "unknown key")
        text, _ = edit(path, [{"op": "connect", "from": "deadbeef.then", "to": "cafebabe.execute"}])
        err_text(text, "not found")
        text, _ = tool("ue_bp_graph_edit", blueprint_path=path, ops="[{bad json")
        err_text(text, "invalid JSON")
        text, _ = edit(path, [{"op": "add_node", "kind": "branch"}], graph_name="NoSuchGraph")
        err_text(text, "graph 'NoSuchGraph' not found", "EventGraph")

    @test
    def typo_hints_point_to_real_names():
        path = bp_path("BP_Door")
        # Gemini mishears or misspells: the error must offer the real engine name, not just "not found".
        text, _ = edit(path, [{"op": "add_node", "kind": "call_function", "function": "PrintStrng"}])
        err_text(text, "KismetSystemLibrary.PrintString")
        text, _ = edit(path, [{"op": "add_node", "kind": "call_function", "function": "SetActorLocaton"}])
        err_text(text, "SetActorLocation")
        text, _ = edit(path, [{"op": "add_node", "kind": "event", "event": "BeginPaly"}])
        err_text(text, "BeginPlay")

    @test
    def graph_non_atomic_keeps_good_ops_only():
        path = fresh_bp("BP_NonAtomic")
        before = graph(path)["total_nodes"]
        text, data = edit(path, [
            {"op": "add_node", "ref": "b", "kind": "branch"},
            {"op": "add_node", "ref": "x", "kind": "call_function", "function": "KismetSystemLibrary.NoSuchFunction"},
        ], atomic=False)
        err_text(text, "op #1", "atomic=false")
        nodes = graph(path)["nodes"]
        check(len(nodes) == before + 1, "only the good op stays", before, [n["kind"] for n in nodes])
        check(any(n["kind"] == "IfThenElse" for n in nodes), "branch kept", [n["kind"] for n in nodes])

    @test
    def node_identity_is_language_neutral():
        path = fresh_bp("BP_Ids")
        ok_text(tool("ue_bp_variables", blueprint_path=path, action="add", name="Speed", type="float")[0])
        ok_text(edit(path, [
            {"op": "add_node", "ref": "ev", "kind": "event", "event": "BeginPlay"},
            {"op": "add_node", "ref": "g", "kind": "variable_get", "variable": "Speed"},
            {"op": "add_node", "ref": "ce", "kind": "custom_event", "name": "Boom"},
            {"op": "add_node", "ref": "d", "kind": "call_function", "function": "KismetSystemLibrary.Delay"},
        ])[0])
        g = graph(path)
        find_node(g, event="ReceiveBeginPlay")
        find_node(g, variable="Speed")
        find_node(g, event="Boom")
        find_node(g, function="KismetSystemLibrary.Delay")

    @test
    def functions_failed_request_changes_nothing():
        path = fresh_bp("BP_FnRollback")
        text, _ = tool("ue_bp_functions", blueprint_path=path, action="add", name="Broken",
                       inputs="Amount:floaty")
        check(text.startswith("❌"), "bad param type refused", text)
        text, data = tool("ue_bp_functions", blueprint_path=path, action="list")
        names = [f["name"] for f in data["functions"]]
        check("Broken" not in names, "half-made function left behind", names)

    @test
    def graph_type_mismatch_is_refused():
        path = fresh_bp("BP_Types")
        ok_text(tool("ue_bp_variables", blueprint_path=path, action="add", name="Speed", type="float")[0])
        text, _ = edit(path, [
            {"op": "add_node", "ref": "b", "kind": "branch"},
            {"op": "add_node", "ref": "g", "kind": "variable_get", "variable": "Speed"},
            {"op": "connect", "from": "g.Speed", "to": "b.Condition"},
        ])
        err_text(text, "cannot connect", "rolled back")

    @test
    def graph_branch_with_bool_variable_and_set():
        path = bp_path("BP_Types")
        ok_text(tool("ue_bp_variables", blueprint_path=path, action="add", name="IsOpen", type="bool")[0])
        text, data = edit(path, [
            {"op": "add_node", "ref": "ev", "kind": "event", "event": "BeginPlay"},
            {"op": "add_node", "ref": "g", "kind": "variable_get", "variable": "IsOpen"},
            {"op": "add_node", "ref": "b", "kind": "branch"},
            {"op": "add_node", "ref": "s", "kind": "variable_set", "variable": "Speed", "pins": {"Speed": 600}},
            {"op": "connect", "from": "ev.then", "to": "b.execute"},
            {"op": "connect", "from": "g.IsOpen", "to": "b.Condition"},
            {"op": "connect", "from": "b.then", "to": "s.execute"},
        ])
        ok_text(text)
        check(compile_status(data) == "ok", "compiles", data)

    @test
    def graph_disconnect_setpin_move_comment_remove():
        path = bp_path("BP_Door")
        g = graph(path)
        p = find_node(g, function="KismetSystemLibrary.PrintString")
        pid = p["id"]
        text, data = edit(path, [
            {"op": "set_pin", "pin": pid + ".InString", "value": "Changed"},
            {"op": "move_node", "node": pid, "pos": [900, 40]},
            {"op": "set_comment", "node": pid, "text": "Pixie test"},
        ])
        ok_text(text)
        p = find_node(graph(path), function="KismetSystemLibrary.PrintString")
        check(pin(p, "InString")["v"] == "Changed" and p["pos"] == [900, 40] and p.get("comment") == "Pixie test", "set/move/comment", p)
        text, data = edit(path, [{"op": "disconnect", "pin": pid + ".execute"}])
        ok_text(text)
        check(not pin(find_node(graph(path), function="KismetSystemLibrary.PrintString"), "execute").get("to"), "disconnected")
        text, data = edit(path, [{"op": "remove_node", "node": pid}])
        ok_text(text)
        fns = [n.get("function") for n in graph(path)["nodes"]]
        check("KismetSystemLibrary.PrintString" not in fns, "removed", fns)

    @test
    def graph_flow_control_nodes():
        path = fresh_bp("BP_Flow", "Character")
        text, data = edit(path, [
            {"op": "add_node", "ref": "key", "kind": "input_key", "key": "SpaceBar"},
            {"op": "add_node", "ref": "once", "kind": "macro", "macro": "DoOnce"},
            {"op": "add_node", "ref": "seq", "kind": "sequence"},
            {"op": "add_node", "ref": "jump", "kind": "call_function", "function": "Character.Jump"},
            {"op": "add_node", "ref": "delay", "kind": "call_function", "function": "Delay", "pins": {"Duration": 0.5}},
            {"op": "connect", "from": "key.Pressed", "to": "once.Execute"},
            {"op": "connect", "from": "once.Completed", "to": "seq.execute"},
            {"op": "connect", "from": "seq.then_0", "to": "jump.execute"},
            {"op": "connect", "from": "seq.then_1", "to": "delay.execute"},
            {"op": "add_node", "kind": "comment", "text": "Jump once", "nodes": ["key", "once", "seq", "jump"]},
        ])
        ok_text(text)
        check(compile_status(data) == "ok", "flow graph compiles", data)

    @test
    def graph_cast_spawn_struct():
        path = fresh_bp("BP_Spawner")
        text, data = edit(path, [
            {"op": "add_node", "ref": "ev", "kind": "event", "event": "BeginPlay"},
            {"op": "add_node", "ref": "pc", "kind": "call_function", "function": "GameplayStatics.GetPlayerCharacter", "pins": {"PlayerIndex": 0}},
            {"op": "add_node", "ref": "cast", "kind": "cast", "class": "Character"},
            {"op": "add_node", "ref": "loc", "kind": "make_struct", "struct": "Vector", "pins": {"X": 0, "Y": 0, "Z": 200}},
            {"op": "add_node", "ref": "tf", "kind": "call_function", "function": "KismetMathLibrary.MakeTransform"},
            {"op": "add_node", "ref": "spawn", "kind": "spawn_actor", "class": "Actor"},
            {"op": "connect", "from": "ev.then", "to": "cast.execute"},
            {"op": "connect", "from": "pc.ReturnValue", "to": "cast.Object"},
            {"op": "connect", "from": "cast.then", "to": "spawn.execute"},
            {"op": "connect", "from": "loc.ReturnValue", "to": "tf.Location"},
            {"op": "connect", "from": "tf.ReturnValue", "to": "spawn.SpawnTransform"},
        ])
        ok_text(text)
        check(compile_status(data) == "ok", "cast/spawn compiles", data)

    @test
    def graph_compile_errors_are_reported():
        path = fresh_bp("BP_Broken")
        text, data = edit(path, [
            {"op": "add_node", "ref": "ev", "kind": "event", "event": "BeginPlay"},
            {"op": "add_node", "ref": "jump", "kind": "call_function", "function": "Character.Jump"},
            {"op": "connect", "from": "ev.then", "to": "jump.execute"},
        ])
        # self is an Actor, Jump needs a Character target -> the compiler must complain
        check(text.startswith("⚠️"), "compile failure must be flagged to the model", text)
        check(compile_status(data) == "error" and data["compile"]["errors"], "errors listed", data)
        text = ue_tools.ue_compile_blueprint(path)
        check("error" in text.lower(), "ue_compile_blueprint reports the error too", text)

    # ---------------- functions / custom events / dispatchers ----------------

    @test
    def functions_full_cycle():
        path = fresh_bp("BP_Health")
        ok_text(tool("ue_bp_variables", blueprint_path=path, action="add", name="Health", type="float", default="100")[0])
        text, data = tool("ue_bp_functions", blueprint_path=path, action="add", name="Heal",
                          inputs="Amount:float", outputs="NewHealth:float", description="Adds health")
        ok_text(text)
        fn = data["function"]
        check(fn["inputs"][0]["name"] == "Amount" and fn["outputs"][0]["name"] == "NewHealth", "signature", fn)
        entry = next(n for n in data["nodes"] if n["kind"] == "FunctionEntry")
        result = next(n for n in data["nodes"] if n["kind"] == "FunctionResult")
        text, data = edit(path, [
            {"op": "add_node", "ref": "get", "kind": "variable_get", "variable": "Health"},
            {"op": "add_node", "ref": "add", "kind": "call_function", "function": "KismetMathLibrary.Add_DoubleDouble"},
            {"op": "add_node", "ref": "set", "kind": "variable_set", "variable": "Health"},
            {"op": "disconnect", "pin": entry["id"] + ".then"},
            {"op": "connect", "from": entry["id"] + ".then", "to": "set.execute"},
            {"op": "connect", "from": "set.then", "to": result["id"] + ".execute"},
            {"op": "connect", "from": "get.Health", "to": "add.A"},
            {"op": "connect", "from": entry["id"] + ".Amount", "to": "add.B"},
            {"op": "connect", "from": "add.ReturnValue", "to": "set.Health"},
            {"op": "connect", "from": "set.Output_Get", "to": result["id"] + ".NewHealth"},
        ], graph_name="Heal")
        ok_text(text)
        check(compile_status(data) == "ok", "function body compiles", data)
        # call it from the event graph
        text, data = edit(path, [
            {"op": "add_node", "ref": "ev", "kind": "event", "event": "BeginPlay"},
            {"op": "add_node", "ref": "call", "kind": "call_function", "function": "Heal", "pins": {"Amount": 5}},
            {"op": "connect", "from": "ev.then", "to": "call.execute"},
        ])
        ok_text(text)
        check(compile_status(data) == "ok", "call own function", data)
        text, data = tool("ue_bp_functions", blueprint_path=path, action="add_param", name="Heal", param="Bonus", type="int")
        ok_text(text)
        check(any(p["name"] == "Bonus" for p in data["function"]["inputs"]), "param added", data)
        text, data = tool("ue_bp_functions", blueprint_path=path, action="rename", name="Heal", new_name="Restore")
        ok_text(text)
        text, _ = tool("ue_bp_functions", blueprint_path=path, action="add", name="Restore")
        err_text(text, "already exists")
        text, data = tool("ue_bp_functions", blueprint_path=path, action="list")
        check([f["name"] for f in data["functions"] if f["name"] != "UserConstructionScript"] == ["Restore"], "renamed function listed", data)

    @test
    def custom_event_and_dispatcher():
        path = fresh_bp("BP_Events")
        text, data = tool("ue_bp_functions", blueprint_path=path, action="add_dispatcher", name="OnOpened", inputs="By:object:Actor")
        ok_text(text)
        text, data = edit(path, [
            {"op": "add_node", "ref": "ce", "kind": "custom_event", "name": "OpenDoor", "params": [{"name": "Speed", "type": "float"}]},
            {"op": "add_node", "ref": "self", "kind": "self"},
            {"op": "add_node", "ref": "call", "kind": "call_dispatcher", "dispatcher": "OnOpened"},
            {"op": "connect", "from": "ce.then", "to": "call.execute"},
            {"op": "connect", "from": "self.self", "to": "call.By"},
            {"op": "add_node", "ref": "ev", "kind": "event", "event": "BeginPlay"},
            {"op": "add_node", "ref": "invoke", "kind": "call_function", "function": "self.OpenDoor", "pins": {"Speed": 2}},
            {"op": "connect", "from": "ev.then", "to": "invoke.execute"},
        ])
        ok_text(text)
        check(compile_status(data) == "ok", "custom event + dispatcher compile", data)
        text, data = tool("ue_bp_describe", blueprint_path=path)
        check(data["dispatchers"][0]["name"] == "OnOpened", "dispatcher described", data)

    @test
    def override_and_event_graph_pages():
        path = bp_path("BP_Events")
        text, data = tool("ue_bp_functions", blueprint_path=path, action="add_event_graph", name="DoorLogic")
        ok_text(text)
        text, data = edit(path, [{"op": "add_node", "kind": "event", "event": "Tick"}], graph_name="DoorLogic")
        ok_text(text)
        text, _ = tool("ue_bp_functions", blueprint_path=path, action="override", name="NoSuchOverride")
        err_text(text, "not an overridable function")

    # ---------------- components + component events ----------------

    @test
    def components_and_overlap_event():
        path = fresh_bp("BP_Trigger")
        text, data = tool("ue_bp_components", blueprint_path=path, action="add", component_class="BoxComponent", component_name="Trigger")
        ok_text(text)
        text, data = tool("ue_bp_components", blueprint_path=path, action="add", component_class="NoSuchComponentQQ")
        err_text(text, "not found")
        text, data = tool("ue_bp_find_nodes", query="begin overlap", blueprint_path=path)
        check("OnComponentBeginOverlap" in text, "component event found", text)
        text, data = edit(path, [
            {"op": "add_node", "ref": "ov", "kind": "component_event", "component": "Trigger", "event": "OnComponentBeginOverlap"},
            {"op": "add_node", "ref": "p", "kind": "call_function", "function": "PrintString", "pins": {"InString": "Entered"}},
            {"op": "connect", "from": "ov.then", "to": "p.execute"},
        ])
        ok_text(text)
        check(compile_status(data) == "ok", "overlap compiles", data)
        text, _ = edit(path, [{"op": "add_node", "kind": "component_event", "component": "Trigger", "event": "OnExploded"}])
        err_text(text, "not an event of component", "OnComponentBeginOverlap")

    # ---------------- interfaces / manage ----------------

    @test
    def manage_duplicate_reparent():
        path = bp_path("BP_Door")
        dst = bp_path("BP_Door_Copy")
        if unreal.EditorAssetLibrary.does_asset_exist(dst):
            unreal.EditorAssetLibrary.delete_asset(dst)
        text, data = tool("ue_bp_manage", blueprint_path=path, action="duplicate", new_path=dst)
        ok_text(text)
        text, data = tool("ue_bp_manage", blueprint_path=dst, action="reparent", parent_class="Pawn")
        ok_text(text)
        text, data = tool("ue_bp_describe", blueprint_path=dst)
        check(data["parent"] == "Pawn", "reparented", data)
        text, data = tool("ue_bp_manage", blueprint_path=dst, action="list_interfaces")
        ok_text(text)
        text, _ = tool("ue_bp_manage", blueprint_path=dst, action="add_interface", interface="NoSuchInterfaceQQ")
        err_text(text, "interface")

    # --- 1.3.5 regressions (QA report on 1.3.4 + live tests) ---------------------------------------
    @test
    def regress_onlanded_is_an_event():
        path = fresh_bp("BP_Lander", "Character")
        text, data = edit(path, [{"op": "add_node", "ref": "ld", "kind": "event", "event": "OnLanded"}])
        ok_text(text)
        find_node(graph(path), event="OnLanded")
        res = plugin({"cmd": "find_nodes", "query": "OnLanded", "blueprint": path})
        kinds = [r.get("kind") for r in res.get("results", []) if "OnLanded" in (r.get("event"), r.get("function"))]
        check(kinds and all(k == "event" for k in kinds), "OnLanded is offered as an event", res)

    @test
    def regress_fall_damage_template_on_character():
        path = fresh_bp("BP_FallChar", "Character")
        text, data = tool("ue_bp_template", template="fall_damage", blueprint_path=path)
        check(text.startswith("\u2705"), "fall_damage applies and compiles", text)
        find_node(graph(path), event="OnLanded")

    @test
    def regress_component_event_asked_as_plain_event():
        path = fresh_bp("BP_Zone")
        ok_text(tool("ue_bp_components", blueprint_path=path, action="add", component_class="BoxComponent",
                     component_name="Trigger")[0])
        text, data = edit(path, [{"op": "add_node", "ref": "ov", "kind": "event", "event": "OnComponentBeginOverlap"},
                                 {"op": "add_node", "ref": "pr", "kind": "call_function", "function": "PrintString"},
                                 {"op": "connect", "from": "ov.then", "to": "pr.execute"}])
        ok_text(text)
        find_node(graph(path), event="OnComponentBeginOverlap")
        check(compile_status(data) in (None, "ok", "warnings"), "compiles", data)

    @test
    def regress_vector_pin_from_string():
        path = fresh_bp("BP_Launch", "Character")
        text, data = edit(path, [
            {"op": "add_node", "ref": "lc", "kind": "call_function", "function": "Character.LaunchCharacter"},
            {"op": "set_pin", "pin": "lc.LaunchVelocity", "value": "[0,0,1800]"},
            {"op": "add_node", "ref": "lc2", "kind": "call_function", "function": "Character.LaunchCharacter"},
            {"op": "set_pin", "pin": "lc2.LaunchVelocity", "value": "X=10 Y=-5 Z=1800.5"},
        ])
        ok_text(text)
        values = sorted(str(pin(n, "LaunchVelocity").get("v")) for n in graph(path)["nodes"]
                        if str(n.get("function", "")).lower().endswith(".launchcharacter"))
        check(len(values) == 2 and all("1800" in v for v in values), "vector defaults stored", values)
        check(any(v.startswith("10") and "-5" in v for v in values), "named components parsed", values)

    @test
    def regress_private_rollback_of_linked_nodes_does_not_crash():
        path = fresh_bp("BP_RollLinked", "Character")
        ok_text(tool("ue_bp_variables", blueprint_path=path, action="add", name="X", type="float")[0])
        ok_text(edit(path, [{"op": "add_node", "ref": "ev", "kind": "event", "event": "BeginPlay"},
                            {"op": "add_node", "ref": "pr", "kind": "call_function", "function": "PrintString"},
                            {"op": "connect", "from": "ev.then", "to": "pr.execute"}])[0])
        before = graph(path)
        res = plugin({"cmd": "edit_graph", "blueprint": path, "graph": "EventGraph", "debug_private_undo": True, "ops": [
            {"op": "add_node", "ref": "cm", "kind": "variable_get", "variable": "CharacterMovement"},
            {"op": "add_node", "ref": "isf", "kind": "call_function", "function": "CharacterMovementComponent.IsFalling"},
            {"op": "connect", "from": "cm.CharacterMovement", "to": "isf.self"},
            {"op": "add_node", "ref": "x", "kind": "variable_get", "variable": "X"},
            {"op": "add_node", "ref": "mul", "kind": "call_function", "function": "KismetMathLibrary.Multiply_DoubleDouble"},
            {"op": "connect", "from": "x.X", "to": "mul.A"},
            {"op": "add_node", "ref": "bp", "kind": "event", "event": "BeginPlay"},
            {"op": "add_node", "ref": "b", "kind": "branch"},
            {"op": "disconnect", "pin": "bp.then"},
            {"op": "connect", "from": "bp.then", "to": "b.execute"},
            {"op": "connect", "from": "b.then", "to": "b.NoSuchPin"},
        ]})
        check(not res.get("ok"), "the batch fails", res)
        after = graph(path)
        check(after["total_nodes"] == before["total_nodes"], "new nodes removed", before["total_nodes"], after["total_nodes"])
        ev = find_node(after, event="ReceiveBeginPlay")
        check(pin(ev, "then").get("to"), "the old BeginPlay wire is back", ev)

    @test
    def saved_to_disk():
        for name in ("BP_Door", "BP_Health", "BP_Events"):
            path = bp_path(name)
            check(unreal.EditorAssetLibrary.does_asset_exist(path), "asset exists " + name)
        files = []
        content = unreal.Paths.project_content_dir()
        for root, _, names in os.walk(os.path.join(content, "PixieTests")):
            files += names
        for name in ("BP_Door.uasset", "BP_Health.uasset", "BP_Events.uasset"):
            check(name in files, name + " written to disk", files)


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------
def _dump(started, running=None):
    tests = list(RESULTS_LIST)
    if running:
        # Written BEFORE the test runs: if the editor crashes, results.json names the culprit.
        tests.append({"name": running, "ok": False, "error": "editor crashed or hung during this test (see editor.log)"})
    payload = {"engine": unreal.SystemLibrary.get_engine_version(), "plugin_expected": EXPECT_PLUGIN,
               "seconds": round(time.time() - started, 1), "tests": tests}
    with open(RESULTS, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def main():
    started = time.time()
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
        RESULTS_LIST.append(entry)
        unreal.log("[PixieTest] %s %s" % ("PASS" if entry["ok"] else "FAIL", fn.__name__))
    _dump(started)


main()
