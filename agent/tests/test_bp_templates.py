import _boot  # noqa: F401

import json
import unittest

import ue_blueprint_tools as bpt
import ue_bp_templates as T


class FakeTools:
    """Stands in for ue_blueprint_tools: records calls, answers like the plugin."""
    PLUGIN_MISSING = "plugin missing"

    def __init__(self, variables=(), components=(), fail_graph=False, fail_var=None, plugin=True):
        self.variables = [{"name": v} for v in variables]
        self.components = [{"name": c} for c in components]
        self.fail_graph = fail_graph
        self.fail_var = fail_var
        self.plugin = plugin
        self.calls = []

    def ue_bp_describe(self, args):
        self.calls.append(("describe", args))
        return "✅ UE5:\n" + json.dumps({"plugin_installed": self.plugin, "variables": self.variables,
                                        "components": self.components})

    def ue_bp_variables(self, args):
        self.calls.append(("var_" + args["action"], args.get("name")))
        if args["action"] == "add" and args.get("name") == self.fail_var:
            return "❌ bad type"
        return "✅ ok"

    def ue_bp_components(self, args):
        self.calls.append(("comp_" + args["action"], args.get("component_name")))
        return "✅ ok"

    def set_component_default(self, bp, comp, prop, value):
        self.calls.append(("comp_prop", comp, prop, value))
        return "✅"

    def ue_bp_graph_edit(self, args):
        self.calls.append(("graph", json.loads(args["ops"])))
        return "❌ pin not found" if self.fail_graph else "✅ UE5:\n{\"ok\": true}"

    def kinds(self):
        return [c[0] for c in self.calls]


def _check_refs(testcase, plan):
    refs = {op["ref"] for op in plan.ops if op["op"] == "add_node"}
    testcase.assertEqual(len(refs), len([op for op in plan.ops if op["op"] == "add_node"]), "duplicate refs")
    for op in plan.ops:
        if op["op"] == "connect":
            for end in (op["from"], op["to"]):
                node, _, pin = end.partition(".")
                testcase.assertIn(node, refs, f"{end}: unknown node ref")
                testcase.assertTrue(pin, f"{end}: no pin")
    var_names = {v["name"] for v in plan.variables}
    for op in plan.ops:
        if op.get("kind") in ("variable_get", "variable_set") and op["variable"] not in ("CharacterMovement", "{component}"):
            testcase.assertIn(op["variable"], var_names | {"Health"}, f"variable {op['variable']} not declared")


class TemplatePlansTest(unittest.TestCase):
    def test_all_plans_are_consistent(self):
        for name, (fn, _desc) in T.TEMPLATES.items():
            with self.subTest(name):
                plan = fn({})
                self.assertTrue(plan.ops)
                _check_refs(self, plan)
                json.dumps(plan.ops)

    def test_fall_damage_math(self):
        plan = T.fall_damage({"min_height_m": 5, "damage_per_meter": 2})
        values = {v["name"]: v.get("default") for v in plan.variables}
        self.assertEqual(values["MinFallHeight"], 500.0, "metres → centimetres")
        self.assertEqual(values["FallDamagePerMeter"], 2.0)
        self.assertEqual(values["Health"], 100.0)
        divide = next(op for op in plan.ops if op.get("ref") == "meters")
        self.assertEqual(divide["pins"], {"B": 100})
        self.assertIn("5 m", plan.title)

    def test_fall_damage_modes(self):
        plan = T.fall_damage({"damage_mode": "apply_damage", "print_debug": False})
        funcs = [op.get("function") for op in plan.ops]
        self.assertIn("GameplayStatics.ApplyDamage", funcs)
        self.assertNotIn("KismetSystemLibrary.PrintString", funcs)
        self.assertNotIn("Health", {v["name"] for v in plan.variables})
        _check_refs(self, plan)
        plan = T.fall_damage({"health_variable": "HP", "min_height_m": "bad", "damage_per_meter": -3})
        self.assertIn("HP", {v["name"] for v in plan.variables})
        values = {v["name"]: v.get("default") for v in plan.variables}
        self.assertEqual(values["MinFallHeight"], 300.0, "invalid number → default")
        self.assertEqual(values["FallDamagePerMeter"], 0.0, "negative clamped")

    def test_rotator_axis_and_zone_extent(self):
        self.assertTrue(any(op.get("to") == "mr.Pitch" for op in T.rotator({"axis": "pitch"}).ops))
        self.assertTrue(any(op.get("to") == "mr.Yaw" for op in T.rotator({"axis": "weird"}).ops))
        plan = T.damage_zone({"box_extent": "[10, 20, 30]", "component_name": "Lava"})
        self.assertEqual(plan.components[0]["properties"]["BoxExtent"], [10, 20, 30])
        self.assertEqual(plan.ops[0]["component"], "Lava")


class ApplyTemplateTest(unittest.TestCase):
    def test_list_and_unknown_and_missing_path(self):
        self.assertIn("fall_damage", T.ue_bp_template({"template": "list"}, FakeTools()))
        self.assertIn("fall_damage", T.ue_bp_template({"action": "list_templates"}, FakeTools()))
        self.assertTrue(T.ue_bp_template({"template": "nope", "blueprint_path": "/Game/X"}, FakeTools()).startswith("❌ Unknown"))
        self.assertIn("blueprint_path", T.ue_bp_template({"template": "rotator"}, FakeTools()))
        self.assertIn("JSON", T.ue_bp_template({"template": "rotator", "blueprint_path": "/Game/X", "params": "{bad"},
                                               FakeTools()))

    def test_success_creates_vars_and_graph(self):
        tools = FakeTools()
        res = T.ue_bp_template({"template": "fall_damage", "blueprint_path": "/Game/BP_Hero",
                                "params": "{\"min_height_m\": 4}"}, tools)
        self.assertTrue(res.startswith("✅ Template 'fall_damage' applied"), res)
        self.assertIn("FallStartZ", res)
        self.assertEqual(tools.kinds().count("graph"), 1)
        self.assertEqual(tools.kinds().count("var_add"), 5)  # Health, MinFallHeight, PerMeter, Flat, FallStartZ

    def test_existing_variables_kept(self):
        # (an existing FallStartZ means the template is already applied: test_ue55_stress_run covers that update path)
        tools = FakeTools(variables=["health", "MinFallHeight"])
        T.ue_bp_template({"template": "fall_damage", "blueprint_path": "/Game/BP_Hero"}, tools)
        added = [c[1] for c in tools.calls if c[0] == "var_add"]
        self.assertNotIn("Health", added)
        self.assertNotIn("MinFallHeight", added)
        self.assertIn("FallStartZ", added)

    def test_graph_failure_rolls_back(self):
        tools = FakeTools(fail_graph=True)
        res = T.ue_bp_template({"template": "damage_zone", "blueprint_path": "/Game/Lava"}, tools)
        self.assertTrue(res.startswith("❌"), res)
        self.assertIn("rolled back", res)
        self.assertIn(("comp_remove", "DamageZone"), tools.calls)
        self.assertIn(("comp_prop", "DamageZone", "BoxExtent", [100, 100, 50]), tools.calls)

    def test_variable_failure_rolls_back_earlier_ones(self):
        tools = FakeTools(fail_var="FallDamagePerMeter")
        res = T.ue_bp_template({"template": "fall_damage", "blueprint_path": "/Game/BP_Hero"}, tools)
        self.assertTrue(res.startswith("❌"))
        removed = [c[1] for c in tools.calls if c[0] == "var_remove"]
        self.assertEqual(removed, ["MinFallHeight", "FallStartZ"], "reverse order, only what was created")
        self.assertNotIn("graph", tools.kinds())

    def test_needs_component(self):
        res = T.ue_bp_template({"template": "key_toggle_visibility", "blueprint_path": "/Game/Lamp"},
                               FakeTools(components=["DefaultSceneRoot"]))
        self.assertIn("needs a component", res)
        tools = FakeTools(components=["DefaultSceneRoot", "PointLight1"])
        res = T.ue_bp_template({"template": "key_toggle_visibility", "blueprint_path": "/Game/Lamp",
                                "params": {"key": "F"}}, tools)
        self.assertTrue(res.startswith("✅"), res)
        ops = next(c[1] for c in tools.calls if c[0] == "graph")
        self.assertIn("PointLight1", json.dumps(ops))
        self.assertNotIn("{component}", json.dumps(ops))
        self.assertIn("PointLight1", res)

    def test_plugin_missing(self):
        res = T.ue_bp_template({"template": "rotator", "blueprint_path": "/Game/X"}, FakeTools(plugin=False))
        self.assertEqual(res, "❌ plugin missing")


def node(nid, event=None, outs=None, component=None, title=None):
    pins = [{"n": n, "d": "out", "t": "exec", "to": to} for n, to in (outs or [])]
    data = {"id": nid, "pins": pins, "pos": [0, 0], "title": title or nid}
    if event:
        data["event"] = event
    if component:
        data["component"] = component
    return data


class ProtectLinksTest(unittest.TestCase):
    def test_new_nodes_untouched(self):
        ops = [{"op": "add_node", "ref": "a", "kind": "call_function"}, {"op": "connect", "from": "a.then", "to": "b.execute"}]
        out, notes = bpt.protect_existing_links(ops, lambda: self.fail("must not load the graph"))
        self.assertEqual(out, ops)
        self.assertEqual(notes, [])

    def test_reused_event_with_wire_gets_sequence(self):
        nodes = [node("K2Node_Event_0", event="ReceiveBeginPlay", outs=[("then", ["K2Node_CallFunction_3.execute"])])]
        ops = [{"op": "add_node", "ref": "bp", "kind": "event", "event": "BeginPlay"},
               {"op": "add_node", "ref": "pr", "kind": "call_function"},
               {"op": "connect", "from": "bp.then", "to": "pr.execute"}]
        out, notes = bpt.protect_existing_links(ops, lambda: nodes)
        self.assertEqual(len(notes), 1)
        connects = [(o["from"], o["to"]) for o in out if o["op"] == "connect"]
        seq = next(o["ref"] for o in out if o.get("kind") == "sequence")
        self.assertIn(("bp.then", f"{seq}.execute"), connects)
        self.assertIn((f"{seq}.then_0", "K2Node_CallFunction_3.execute"), connects)
        self.assertIn((f"{seq}.then_1", "pr.execute"), connects)
        # The sequence is created before it is used.
        idx_seq = next(i for i, o in enumerate(out) if o.get("ref") == seq)
        idx_use = next(i for i, o in enumerate(out) if o.get("from") == f"{seq}.then_1")
        self.assertLess(idx_seq, idx_use)

    def test_unwired_event_untouched(self):
        nodes = [node("E", event="ReceiveTick", outs=[("then", [])])]
        ops = [{"op": "add_node", "ref": "tk", "kind": "event", "event": "Tick"},
               {"op": "connect", "from": "tk.then", "to": "x.execute"}]
        out, notes = bpt.protect_existing_links(ops, lambda: nodes)
        self.assertEqual(out, ops)

    def test_existing_node_id_and_explicit_disconnect(self):
        nodes = [node("N1", outs=[("then", ["N2.execute"])])]
        ops = [{"op": "connect", "from": "N1.then", "to": "X.execute"}]
        out, notes = bpt.protect_existing_links(ops, lambda: nodes)
        self.assertEqual(len(notes), 1)
        ops2 = [{"op": "disconnect", "pin": "N1.then"}, {"op": "connect", "from": "N1.then", "to": "X.execute"}]
        out2, notes2 = bpt.protect_existing_links(ops2, lambda: nodes)
        self.assertEqual(out2, ops2, "the model explicitly cut the wire: respect it")

    def test_component_event_and_k2_names(self):
        nodes = [node("C", event="OnComponentBeginOverlap", component="Box", outs=[("then", ["Y.execute"])]),
                 node("M", event="K2_OnMovementModeChanged", outs=[("then", ["Z.execute"])])]
        ops = [{"op": "add_node", "ref": "ov", "kind": "component_event", "component": "Box",
                "event": "OnComponentBeginOverlap"},
               {"op": "add_node", "ref": "mm", "kind": "event", "event": "OnMovementModeChanged"},
               {"op": "connect", "from": "ov.then", "to": "a.execute"},
               {"op": "connect", "from": "mm.then", "to": "b.execute"}]
        out, notes = bpt.protect_existing_links(ops, lambda: nodes)
        self.assertEqual(len(notes), 2)
        self.assertEqual(len([o for o in out if o.get("kind") == "sequence"]), 2)

    def test_graph_unreadable(self):
        ops = [{"op": "connect", "from": "N1.then", "to": "X.execute"}]
        with self.assertRaises(ValueError):
            bpt.protect_existing_links(ops, lambda: None)


if __name__ == "__main__":
    unittest.main()
