"""Regression tests for the UE 5.8 live test (Pixie 1.7.4 on the user's PC) and the UE 5.7 stress run of 1.8.2.

Covered: the reply tracker that replaced the turn_complete counter (two/three ue_undo calls in one reply, undo
groups, failed-step reminders), undo stepping over editor selection clicks ("Щелчок по элементам" blocked Pixie's
undo), collision / two-sided pseudo-properties and component lookup in the Unreal helpers, 'selection' as an actor
identifier, the multi-copy duplicate tool, asset deletion in the editor, manage_file guards (Unreal asset paths,
misheard folders), opening Unreal with a version suffix, launcher-protocol launches, the Gemini overload backoff,
and the retry of graph edits with stale node ids.
"""

import _boot  # noqa: F401

import json
import types
import unittest
from unittest import mock

import config_loader
import turn_state
import ue58_core
import ue_selection_titles
import ue_undo


class ReplyTrackerTest(unittest.TestCase):
    def setUp(self):
        self.t = turn_state.ReplyTracker(clock=lambda: 0.0)

    def test_second_undo_in_one_reply_is_blocked_across_turn_complete(self):
        t = self.t
        self.assertFalse(t.undo_blocked(now=0.0))
        t.undo_done(now=10.0)
        t.turn_complete(now=11.0)          # Gemini ends a turn between tool cycles of ONE reply
        self.assertTrue(t.undo_blocked(now=12.0))

    def test_new_spoken_request_unblocks_undo(self):
        t = self.t
        t.undo_done(now=10.0)
        t.voice(now=14.0)
        t.transcript("и ещё раз", now=14.3)
        self.assertFalse(t.undo_blocked(now=15.0))

    def test_noise_without_transcript_does_not_unblock_when_transcripts_work(self):
        t = self.t
        t.transcript("отмени", now=5.0)    # transcription works in this session
        t.undo_done(now=10.0)
        t.voice(now=11.0)                  # a cough between two calls of one reply
        self.assertTrue(t.undo_blocked(now=11.5))

    def test_late_transcript_chunk_of_the_same_phrase_is_not_a_new_request(self):
        t = self.t
        t.undo_done(now=10.0)
        t.transcript("последнее", now=10.5)
        self.assertTrue(t.undo_blocked(now=10.6))
        t.transcript("отмени ещё", now=13.0)
        self.assertFalse(t.undo_blocked(now=13.1))

    def test_long_gap_after_turn_complete_is_a_new_request_without_audio_signals(self):
        t = self.t
        t.undo_done(now=10.0)
        t.turn_complete(now=12.0)
        self.assertFalse(t.undo_blocked(now=25.0))

    def test_tool_starts_marks_new_groups_and_forgets_old_failures(self):
        t = self.t
        self.assertTrue(t.tool_starts(now=1.0), "the first call answers a new request")
        t.tool_finished("ue_set_property", "❌ no property", now=2.0)
        self.assertFalse(t.tool_starts(now=2.5), "the next call of the same reply")
        self.assertIn("ue_set_property", t.failure_reminder("ue_spawn_actor"))
        t.voice(now=5.0)
        self.assertTrue(t.tool_starts(now=6.0))
        self.assertEqual(t.failure_reminder("ue_spawn_actor"), "")

    def test_failure_reminder_ignores_duplicates_read_only_and_fixed_steps(self):
        t = self.t
        t.tool_finished("ue_get_actor_info", "❌ Actor not found", now=1.0)
        t.tool_finished("open_app", "⚠️ DUPLICATE SKIPPED, NOTHING WAS CHANGED", now=1.1)
        self.assertEqual(t.failure_reminder("x"), "")
        t.tool_finished("ue_set_property", "[Note: x]\n⚠️ applied with a warning", now=1.2)
        self.assertIn("NOT done", t.failure_reminder("x"))
        self.assertEqual(t.failure_reminder("ue_set_property"), "", "not reminded on its own retry")
        t.tool_finished("ue_set_property", "✅ done", now=1.3)
        self.assertEqual(t.failure_reminder("x"), "")


class UndoSelectionStepTest(unittest.TestCase):
    """_UNDO_SCRIPT runs inside Unreal; here it runs against a fake PixieBlueprintLibrary."""

    def _run(self, stack, titles, mode="undo"):
        calls = []
        state = {"stack": list(stack)}

        class Lib:
            @staticmethod
            def execute(req_json):
                req = json.loads(req_json)
                if req["cmd"] == "history":
                    return json.dumps({"ok": True, "undo": state["stack"], "redo": []})
                calls.append(req["expect_title"])
                if state["stack"] and state["stack"][0] == req["expect_title"]:
                    state["stack"].pop(0)
                    return json.dumps({"ok": True, "undone": [req["expect_title"]]})
                return json.dumps({"ok": False})

        out = {}
        ns = {"unreal": types.SimpleNamespace(PixieBlueprintLibrary=Lib), "json": json,
              "_output": out.update, "mode": mode, "titles": titles, "steps": len(titles),
              "selection_titles": sorted(ue_selection_titles.SELECTION_TITLES)}
        exec(ue_undo._UNDO_SCRIPT, ns)
        return out, calls

    def test_selection_click_above_pixie_step_is_stepped_over(self):
        out, calls = self._run(["Щелчок по элементам", "Pixie: Spawn"], ["Pixie: Spawn"])
        self.assertEqual(out["done"], ["Pixie: Spawn"])
        self.assertEqual(out["stepped_over_selection"], ["Щелчок по элементам"])
        self.assertEqual(calls, ["Щелчок по элементам", "Pixie: Spawn"])

    def test_english_and_marquee_selection_titles_are_known(self):
        for title in ("Clicking on Elements", "Clicking Background", "Select Actors"):
            self.assertTrue(ue_selection_titles.is_selection_title(title), title)
        self.assertFalse(ue_selection_titles.is_selection_title("Move Actors"))

    def test_user_edit_still_blocks_and_is_named(self):
        out, calls = self._run(["Щелчок по элементам", "Move Actors", "Pixie: Spawn"], ["Pixie: Spawn"])
        self.assertEqual(out["done"], [])
        self.assertEqual(out["blocker"], "Move Actors")
        self.assertEqual(calls, [], "the selection step is not undone when no Pixie step lies right under it")

    def test_selection_without_pixie_step_below_is_left_alone(self):
        out, calls = self._run(["Щелчок по элементам"], ["Pixie: Spawn"])
        self.assertEqual(out["done"], [])
        self.assertEqual(calls, [])


def _fake_unreal():
    """Just enough of the unreal module for the collision / component helpers."""
    class EnumBase:
        pass

    def make_enum(name, members):
        cls = type(name, (EnumBase,), {})
        for i, m in enumerate(members):
            obj = cls()
            obj.name = m
            obj.value = i
            obj.__int__ = lambda self, v=i: v
            setattr(cls, m, obj)
        return cls

    CollisionEnabled = make_enum("CollisionEnabled", ["NO_COLLISION", "QUERY_ONLY", "PHYSICS_ONLY",
                                                      "QUERY_AND_PHYSICS", "PROBE_ONLY", "QUERY_AND_PROBE"])
    CollisionChannel = make_enum("CollisionChannel", ["ECC_WORLD_STATIC", "ECC_WORLD_DYNAMIC", "ECC_PAWN"])

    class Obj:
        def get_class(self):
            return types.SimpleNamespace(get_name=lambda: type(self).__name__)

        def get_name(self):
            return getattr(self, "_name", type(self).__name__)

        def modify(self):
            pass

        def get_editor_property(self, name):
            raise Exception(f"Failed to find property '{name}'")

    class ActorComponent(Obj):
        pass

    class PrimitiveComponent(ActorComponent):
        def __init__(self, name="Comp"):
            self._name = name
            self._enabled = CollisionEnabled.QUERY_AND_PHYSICS
            self._profile = "BlockAll"
            self._otype = CollisionChannel.ECC_WORLD_STATIC

        def set_collision_enabled(self, v):
            self._enabled = v

        def get_collision_enabled(self):
            return self._enabled

        def set_collision_profile_name(self, v):
            self._profile = str(v)

        def get_collision_profile_name(self):
            return self._profile

        def set_collision_object_type(self, v):
            self._otype = v

        def get_collision_object_type(self):
            return self._otype

    class BoxComponent(PrimitiveComponent):
        pass

    class BillboardComponent(ActorComponent):
        def __init__(self, name):
            self._name = name

    class Actor(Obj):
        def __init__(self, comps):
            self._comps = comps
            self.root_component = comps[0]

        def get_components_by_class(self, cls):
            return [c for c in self._comps if isinstance(c, cls)]

    mod = types.SimpleNamespace(EnumBase=EnumBase, CollisionEnabled=CollisionEnabled,
                                CollisionChannel=CollisionChannel, PrimitiveComponent=PrimitiveComponent,
                                ActorComponent=ActorComponent, BoxComponent=BoxComponent, Actor=Actor,
                                BillboardComponent=BillboardComponent, Name=str,
                                Blueprint=type("Blueprint", (), {}), MaterialInterface=type("MaterialInterface", (), {}),
                                Text=type("Text", (), {}), Vector=type("Vector", (), {}),
                                Rotator=type("Rotator", (), {}), Color=type("Color", (), {}),
                                LinearColor=type("LinearColor", (), {}))
    return mod


class CollisionPseudoPropertyTest(unittest.TestCase):
    def setUp(self):
        self.unreal = _fake_unreal()
        self.ns = {"unreal": self.unreal}
        exec(ue58_core.PIXIE_COMMON_HELPERS, self.ns)
        # the fake has no SubobjectData: list components from the actor itself
        self.ns["_list_components"] = lambda owner, component_class=None, blueprint=None: [
            (c, c.get_name()) for c in owner.get_components_by_class(component_class or self.unreal.ActorComponent)]

    def test_collision_names_from_the_live_test_are_applied(self):
        box = self.unreal.BoxComponent("CollisionComp")
        apply = self.ns["_apply_property"]
        self.assertEqual(apply(box, "CollisionEnabled", "QueryOnly"), "QUERY_ONLY")
        self.assertEqual(apply(box, "CollisionEnabled", "Collision Enabled (Query and Physics)"), "QUERY_AND_PHYSICS")
        self.assertEqual(apply(box, "CollisionEnabled", "false"), "NO_COLLISION")
        self.assertEqual(apply(box, "CollisionProfileName", "trigger"), "Trigger")
        self.assertEqual(apply(box, "CollisionProfiles", "Overlap All"), "OverlapAll")
        self.assertEqual(apply(box, "BodyInstance.ObjectType", "WorldDynamic"), "ECC_WORLD_DYNAMIC")

    def test_unknown_enum_value_lists_the_options(self):
        box = self.unreal.BoxComponent()
        with self.assertRaises(Exception) as ctx:
            self.ns["_apply_property"](box, "CollisionEnabled", "sometimes")
        self.assertIn("QUERY_ONLY", str(ctx.exception))

    def test_two_sided_on_a_component_explains_the_material(self):
        box = self.unreal.BoxComponent()
        with self.assertRaises(Exception) as ctx:
            self.ns["_apply_property"](box, "bTwoSidedMaterial", "true")
        self.assertIn("MATERIAL", str(ctx.exception))

    def test_actor_collision_goes_to_its_root_primitive(self):
        actor = self.unreal.Actor([self.unreal.BoxComponent("CollisionComp"), self.unreal.BillboardComponent("Sprite")])
        self.assertEqual(self.ns["_apply_property"](actor, "CollisionPreset", "NoCollision"), "NoCollision")
        self.assertEqual(self.ns["_pixie_read_prop"](actor, "CollisionProfileName"), "NoCollision")

    def test_component_lookup_is_forgiving_and_errors_list_names(self):
        actor = self.unreal.Actor([self.unreal.BoxComponent("CollisionComp"), self.unreal.BillboardComponent("Sprite")])
        find = self.ns["_find_component"]
        for query in ("CollisionComponent", "collision", "Box", "BoxComponent", "collision_comp"):
            self.assertEqual(find(actor, query)[0].get_name(), "CollisionComp", query)
        self.assertEqual(find(actor, "Sprite")[0].get_name(), "Sprite")
        self.assertIsNone(find(actor, "nothing")[0])
        err = self.ns["_pixie_component_error"](actor, "Foo")
        self.assertIn("CollisionComp (BoxComponent)", err["available_components"])

    def test_unknown_names_bypass_the_toolset_library(self):
        box = self.unreal.BoxComponent()
        self.assertTrue(self.ns["_pixie_needs_apply"](box, "CollisionEnabled"))
        self.assertTrue(self.ns["_pixie_needs_apply"](box, "Bananas"))


class ScriptContractTest(unittest.TestCase):
    def test_selection_identifier_everywhere(self):
        import ue_tools
        helpers = ue58_core.PIXIE_COMMON_HELPERS
        self.assertIn("if _pixie_is_selection_word(identifier):", helpers)
        self.assertIn("Nothing is selected in the editor", helpers)
        self.assertIn("_pixie_selected_actors()", ue_tools.DELETE_ACTOR_SCRIPT)
        self.assertIn("_pixie_selected_actors()", ue_tools.DUPLICATE_ACTOR_SCRIPT)

    def test_duplicate_tool_copies_many_with_rotation(self):
        import ue_tools
        script = ue_tools.DUPLICATE_ACTOR_SCRIPT
        for piece in ("_count", "_rot_by", "_visual_copy", "visual_only", "full copies"):
            self.assertIn(piece, script)
        captured = {}
        with mock.patch.object(ue_tools, "_run", lambda script, **kw: captured.update(kw) or "✅"):
            ue_tools.ue_duplicate_actor("selection", "[0,200,0]", "", "3", "", "[0,90,0]", "true")
        self.assertEqual(captured["count"], 3)
        self.assertTrue(captured["visual_only"])
        self.assertEqual(captured["rotate_by"], "[0,90,0]")

    def test_delete_asset_checks_references_and_refuses_engine_content(self):
        import ue_tools
        script = ue_tools.DELETE_ASSET_SCRIPT
        self.assertIn("find_package_referencers_for_asset", script)
        self.assertIn("close_all_editors_for_asset", script)
        self.assertIn('startswith("/Game/")', script)
        self.assertTrue(ue_tools.ue_delete_asset("").startswith("❌"))

    def test_delete_asset_rescans_and_sees_unsaved_and_level_users(self):
        # Found in the UE 5.8 live run: right after saving, the registry had no referencers and a used parent
        # material was deleted; /Engine paths were rewritten to /Game/Engine and reported "not found".
        import ue_tools
        script = ue_tools.DELETE_ASSET_SCRIPT
        for piece in ("scan_paths_synchronous", "wait_for_completion", "get_dirty_content_packages",
                      "_level_users(pkg)", "UNSAVED", "nothing was deleted: "):
            self.assertIn(piece, script)
        ns = {}
        start = script.index("def _pkg(path):")
        exec(script[start:script.index("\n\n", start)], {"_normalize_game_path": lambda p: p if p.startswith("/Game/") else "/Game/" + p.lstrip("/")}, ns)
        self.assertEqual(ns["_pkg"]("/Engine/BasicShapes/Cube.Cube"), "/Engine/BasicShapes/Cube")
        self.assertEqual(ns["_pkg"]("Materials/M_X"), "/Game/Materials/M_X")
        self.assertEqual(ns["_pkg"]("/Game/M_X.M_X"), "/Game/M_X")

    def test_component_error_reaches_the_model_with_real_names(self):
        import ue_bridge
        text = json.dumps({"error": "Component 'FooBar' not found on TriggerBox",
                           "available_components": ["CollisionComp (BoxComponent)"]})
        self.assertIn("CollisionComp", ue_bridge._payload_error_from_text(text))
        text = json.dumps({"error": "nothing was deleted: in use", "not_deleted_in_use": [{"path": "/Game/M"}]})
        self.assertIn("/Game/M", ue_bridge._payload_error_from_text(text))

    def test_bp_manage_delete_routes_to_asset_deletion(self):
        import ue_blueprint_tools as bt
        import ue_tools
        with mock.patch.object(ue_tools, "ue_delete_asset", lambda p, f=False: f"deleted {p} {f}"):
            self.assertEqual(bt.ue_bp_manage({"action": "delete", "blueprint_path": "/Game/BP/BP_X"}),
                             "deleted /Game/BP/BP_X False")

    def test_all_scripts_compile(self):
        import ue_bridge
        import ue_tools
        compile(ue58_core.PIXIE_COMMON_HELPERS, "helpers", "exec")
        for module in (ue_tools, ue_bridge):
            for name, value in vars(module).items():
                if name.endswith("_SCRIPT") and isinstance(value, str):
                    compile(value, name, "exec")

    def test_camera_error_only_for_camera_settings(self):
        import ue_bridge
        self.assertIn('_CAMERA_PROPS = {"fieldofview", "targetarmlength"}', ue_bridge.SET_PROPERTY_SCRIPT)
        self.assertNotIn('"error": "Camera property not found', ue_bridge.SET_PROPERTY_SCRIPT)
        self.assertIn('use ue_teleport_actor', ue_bridge.SET_PROPERTY_SCRIPT)


class GraphEditStaleIdsTest(unittest.TestCase):
    def test_removal_of_a_node_already_gone_is_retried_without_it(self):
        import ue_blueprint_tools as bt
        sent = []

        def fake_plugin(req, save_after=False):
            sent.append([op.get("op") for op in req["ops"]])
            if len(sent) == 1:
                return "❌ op #2 failed: node 'c8727227' not found in graph 'EventGraph'"
            return "✅ edited"

        ops = [{"op": "add_node", "ref": "p", "kind": "print"}, {"op": "remove_node", "node": "c8727227"}]
        with mock.patch.object(bt, "_plugin", fake_plugin), mock.patch.object(bt, "_require_bp", lambda a: ""):
            result = bt.ue_bp_graph_edit({"blueprint_path": "/Game/BP", "ops": ops, "keep_existing_links": False})
        self.assertEqual(sent, [["add_node", "remove_node"], ["add_node"]])
        self.assertIn("already gone", result)

    def test_stale_id_in_a_connect_asks_to_read_the_graph_again(self):
        import ue_blueprint_tools as bt
        with mock.patch.object(bt, "_plugin", lambda req, save_after=False:
                               "❌ op #1 failed: node 'abc' not found in graph 'EventGraph'"), \
                mock.patch.object(bt, "_require_bp", lambda a: ""):
            result = bt.ue_bp_graph_edit({"blueprint_path": "/Game/BP", "keep_existing_links": False,
                                          "ops": [{"op": "connect", "from": "abc.then", "to": "x.exec"}]})
        self.assertIn("ue_bp_graph_read again", result)


class AppsAndFilesTest(unittest.TestCase):
    def test_unreal_with_a_version_is_still_unreal(self):
        import win_apps
        for q, v in (("Unreal Engine 5.7", "5.7"), ("UE 5.8", "5.8"), ("анрил 5 7", "5.7"), ("unreal", "")):
            self.assertTrue(win_apps._is_unreal_query(q), q)
            self.assertEqual(win_apps._unreal_query_version(q), v)
        self.assertFalse(win_apps._is_unreal_query("Steam"))

    def test_misheard_relative_folder_is_not_created_in_the_profile(self):
        import win_apps
        bad = "прожекты_" + "x" * 6 + "/plan.txt"
        self.assertIn("no folder", win_apps.new_profile_folder_reason(bad, win_apps.resolve_file_path(bad)))
        self.assertEqual(win_apps.new_profile_folder_reason("plan.txt", win_apps.resolve_file_path("plan.txt")), "")
        self.assertEqual(win_apps.new_profile_folder_reason("~/new/a.txt", win_apps.resolve_file_path("~/new/a.txt")), "")

    def test_launcher_windows_do_not_count_as_the_game(self):
        import win_apps
        self.assertIn("steam", win_apps._LAUNCHER_EXES)
        self.assertIn("steamwebhelper", win_apps._LAUNCHER_EXES)


class OverloadTest(unittest.TestCase):
    def test_high_demand_is_a_temporary_overload(self):
        f = config_loader.is_overload_error
        self.assertTrue(f("1011 None. This model is currently experiencing high demand. Please try again later."))
        self.assertTrue(f("503 UNAVAILABLE"))
        self.assertFalse(f("1007 User location is not supported"))
        self.assertFalse(f("429 RESOURCE_EXHAUSTED"))


if __name__ == "__main__":
    unittest.main()


class LoadingCardTest(unittest.TestCase):
    def test_card_is_measured_with_the_longest_step_text(self):
        # Screenshots of the 5.8 live test: «…ружаю инструменты и прое…» / «…одключаюсь к Gemini Live.» — the card
        # was sized for step 1 and the later, longer steps were cut off on both sides.
        from pathlib import Path
        src = Path(__file__).resolve().parent.parent.joinpath("app_shell.py").read_text(encoding="utf-8")
        body = src[src.index("def _show_loading(self):"):src.index("def _hide_loading(self")]
        measure = body.index("w, h = pop.winfo_reqwidth(), pop.winfo_reqheight()")
        self.assertIn("max(steps, key=len)", body[:measure])
        self.assertIn('"loading_step3"', body[:measure])
