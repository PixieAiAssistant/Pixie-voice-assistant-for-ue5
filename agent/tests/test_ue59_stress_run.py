"""Fixes from the UE 5.9 live stress run (Pixie 1.9.2): placement inside solids, honest undo, material and
variable-default undo, /Engine paths, Notepad tabs, cross-batch material refs, promises without action."""

from __future__ import annotations

import ast
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import action_journal  # noqa: E402
import asset_ledger  # noqa: E402
import promise_watch  # noqa: E402
import ue58_core  # noqa: E402
import ue_blueprint_tools as bt  # noqa: E402
import ue_material_tools as mt  # noqa: E402
import ue_tools  # noqa: E402
import ue_undo  # noqa: E402
import win_apps  # noqa: E402

AGENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _Vec:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class HelpersCompileTests(unittest.TestCase):
    def test_helpers_and_scripts_parse(self):
        ast.parse(ue58_core.PIXIE_COMMON_HELPERS)
        for script in (bt.SET_VAR_DEFAULT_SCRIPT, bt.FIND_MEMBER_PROPS_SCRIPT, ue_tools.SPAWN_ACTOR_SCRIPT,
                       ue_tools.TELEPORT_ACTOR_SCRIPT):
            ast.parse(script)

    def test_new_helpers_present(self):
        h = ue58_core.PIXIE_COMMON_HELPERS
        for name in ("def _pixie_buried_in(", "def _pixie_trace_support(", "def _pixie_orientation(",
                     "def _pixie_is_mount_root(", "_PIXIE_MAX_BURIED_LIFT"):
            self.assertIn(name, h)

    def test_teleport_rotates_before_snapping(self):
        s = ue_tools.TELEPORT_ACTOR_SCRIPT
        self.assertIn("_pixie_orientation(actor)", s)
        self.assertLess(s.find("set_actor_rotation"), s.find("_pixie_snap_to_surface"))


class _FakeUnreal:
    """Just enough of `unreal` to run the orientation / mount-root helpers."""

    class Vector(_Vec):
        pass

    class EditorAssetLibrary:
        dirs = {"/Niagara"}

        @classmethod
        def does_directory_exist(cls, path):
            return path in cls.dirs


def _helpers_ns():
    ns = {"unreal": _FakeUnreal}
    exec(compile(ue58_core.PIXIE_COMMON_HELPERS, "<helpers>", "exec"), ns)
    return ns


class PathTests(unittest.TestCase):
    def test_engine_and_plugin_roots_are_kept(self):
        ns = _helpers_ns()
        norm = ns["_normalize_game_path"]
        self.assertEqual(norm("/Engine/BasicShapes/BasicShapeMaterial"), "/Engine/BasicShapes/BasicShapeMaterial")
        self.assertEqual(norm("/Niagara/X"), "/Niagara/X")
        self.assertEqual(norm("Materials/M_Wood"), "/Game/Materials/M_Wood")
        self.assertEqual(norm("/Materials/M_Wood"), "/Game/Materials/M_Wood")
        self.assertEqual(norm("Game/A"), "/Game/A")


class OrientationTests(unittest.TestCase):
    def _actor(self, up):
        class A:
            def get_actor_up_vector(self_inner):
                return _Vec(*up)
        return A()

    def test_words(self):
        orient = _helpers_ns()["_pixie_orientation"]
        self.assertTrue(orient(self._actor((0, 0, 1))).startswith("upright"))
        self.assertTrue(orient(self._actor((0, 0, -1))).startswith("upside down"))
        self.assertIn("lying on its side", orient(self._actor((1, 0, 0))))


class PlacementPlanTests(unittest.TestCase):
    def test_side_placement_without_target_is_refused(self):
        rel, place, note = ue_tools._placement_plan("", "left", "", "spawned")
        self.assertTrue(note.startswith("❌"))

    def test_side_placement_without_target_uses_location(self):
        rel, place, note = ue_tools._placement_plan("", "right", "100,0,0", "spawned")
        self.assertEqual((rel, place), ("", ""))
        self.assertIn("ignored", note)

    def test_relative_without_placement_keeps_location(self):
        rel, place, note = ue_tools._placement_plan("Sphere", "", "300,0,0", "spawned")
        self.assertEqual(rel, "")
        self.assertIn("location was used", note)

    def test_relative_defaults_to_above(self):
        self.assertEqual(ue_tools._placement_plan("Table", "", "", "moved")[:2], ("Table", "above"))

    def test_spawn_refuses_before_touching_ue(self):
        with mock.patch.object(ue_tools, "_run", side_effect=AssertionError("must not run")), \
                mock.patch("licensing.is_pro", return_value=True, create=True):
            res = ue_tools._placement_plan("", "behind", "", "spawned")
        self.assertTrue(res[2].startswith("❌"))


class JournalTests(unittest.TestCase):
    def test_set_material_is_undoable(self):
        self.assertEqual(action_journal.UNDOABLE_TOOLS.get("ue_set_material"), "act_set_material")
        self.assertIn("generate_texture", action_journal.CREATES_ASSET_TOOLS)

    def test_localized_labels_exist(self):
        import localization
        src = open(localization.__file__, encoding="utf-8").read()
        self.assertEqual(src.count('"act_set_material":'), 8)
        self.assertEqual(src.count('"act_new_texture":'), 8)


class UndoWordingTests(unittest.TestCase):
    def _entry(self, category, target, label="spawned actor X"):
        e = mock.Mock()
        e.category, e.target, e.model_label = category, target, label
        return e

    def test_result_state_words(self):
        self.assertIn("gone again", ue_undo._result_label(self._entry("act_new_actor", "Lamp"), False))
        self.assertIn("is back", ue_undo._result_label(self._entry("act_delete", "BP_SmartLamp"), False))
        self.assertIn("done again", ue_undo._result_label(self._entry("act_delete", "B"), True))


class LedgerTests(unittest.TestCase):
    def test_imported_texture_is_created(self):
        asset_ledger.reset() if hasattr(asset_ledger, "reset") else None
        asset_ledger.note("generate_texture", {}, '✅ {"asset": "/Game/Pixie/T_Wood", "material": "/Game/Pixie/M_Wood"}')
        created = asset_ledger.created() if hasattr(asset_ledger, "created") else asset_ledger._created
        self.assertTrue(any("T_Wood" in str(c) for c in created))
        self.assertTrue(any("M_Wood" in str(c) for c in created))


class MaterialRefTests(unittest.TestCase):
    def setUp(self):
        mt._REFS.clear()

    def test_refs_survive_between_batches(self):
        mt._remember_refs("/Game/M_Glass", '✅ UE5:\n{"new_nodes": {"tint": {"id": "MaterialExpressionVectorParameter_3"}}}')
        ops = mt._resolve_old_refs("/Game/M_Glass.M_Glass", [{"op": "connect", "from": "tint.RGB", "to": "material.BaseColor"}])
        self.assertEqual(ops[0]["from"], "MaterialExpressionVectorParameter_3.RGB")

    def test_a_new_ref_of_the_same_name_wins(self):
        mt._remember_refs("/Game/M", '{"new_nodes": {"r": {"id": "Old_1"}}}')
        ops = [{"op": "add_node", "ref": "r", "kind": "Constant"}, {"op": "connect", "from": "r", "to": "material.Roughness"}]
        self.assertEqual(mt._resolve_old_refs("/Game/M", ops)[1]["from"], "r")

    def test_single_output_alias_in_script(self):
        self.assertIn("len(outs) == 1", mt.EDIT_SCRIPT)


class LinkProtectionTests(unittest.TestCase):
    def test_wire_into_removed_node_is_not_kept(self):
        nodes = [{"id": "K2Node_Event_0", "title": "BeginPlay", "event": "ReceiveBeginPlay",
                  "pins": [{"n": "then", "d": "out", "t": "exec", "to": ["K2Node_CallFunction_1.execute"]}]}]
        ops = [{"op": "remove_node", "node": "K2Node_CallFunction_1"},
               {"op": "add_node", "ref": "p", "kind": "call", "function": "PrintString"},
               {"op": "connect", "from": "K2Node_Event_0.then", "to": "p.execute"}]
        out, notes = bt.protect_existing_links(ops, lambda: nodes)
        self.assertEqual(notes, [])
        self.assertEqual(out, ops)


class VariableDefaultTests(unittest.TestCase):
    def test_default_goes_through_python_transaction(self):
        calls = []

        def fake_run(script, _transact=True, **kw):
            calls.append((script, kw))
            return '✅ UE5:\n{"ok": true}'
        token = bt.UNDO_TITLE.set("Pixie #4: variable")
        try:
            with mock.patch.object(bt, "_run", fake_run), \
                    mock.patch.object(bt, "_plugin", side_effect=AssertionError("plugin must not set the value")):
                res = bt.ue_bp_variables.__wrapped__({"blueprint_path": "/Game/BP_Door", "action": "update",
                                                      "name": "OpenAngle", "default": "90"}) \
                    if hasattr(bt.ue_bp_variables, "__wrapped__") else None
        finally:
            bt.UNDO_TITLE.reset(token)
        if res is None:
            self.skipTest("licensing wrapper has no __wrapped__")
        self.assertTrue(res.startswith("✅"))
        self.assertIs(calls[0][0], bt.SET_VAR_DEFAULT_SCRIPT)
        self.assertEqual(json.loads(calls[0][1]["value_json"]), 90)


class NotepadTabTests(unittest.TestCase):
    def test_untitled_detection(self):
        self.assertTrue(win_apps._is_untitled("*Без имени — Блокнот"))
        self.assertTrue(win_apps._is_untitled("Untitled - Notepad"))
        self.assertFalse(win_apps._is_untitled("*UE5 not found — Блокнот"))

    def test_renamed_tab_title_names_the_document(self):
        # Notepad names an untitled tab after its first line: «закрой привет» finds the tab by that name.
        self.assertTrue(win_apps._names_document("привет", "*Привет — Блокнот"))
        self.assertFalse(win_apps._names_document("блокнот", "*Привет — Блокнот"))

    def test_ctrl_n_key_known(self):
        self.assertEqual(win_apps._VK["n"], 0x4E)


class PromiseWatchTests(unittest.TestCase):
    def test_promise_without_tool_is_nudged_once(self):
        w = promise_watch.PromiseWatch()
        w.user_spoke()
        w.pixie_said("Отличная идея! Сейчас добавлю бег на шифт.")
        nudge = w.turn_complete()
        self.assertIsNotNone(nudge)
        self.assertIn("добавлю", nudge)
        w.pixie_said("Сейчас сделаю.")
        self.assertIsNone(w.turn_complete())

    def test_tool_or_question_means_no_nudge(self):
        w = promise_watch.PromiseWatch()
        w.user_spoke()
        w.tool_called()
        w.pixie_said("Сейчас добавлю.")
        self.assertIsNone(w.turn_complete())
        w.user_spoke()
        w.pixie_said("Могу сделать бег. Добавить?")
        self.assertIsNone(w.turn_complete())

    def test_plain_answer_and_english(self):
        w = promise_watch.PromiseWatch()
        w.user_spoke()
        w.pixie_said("Готово, куб стоит на полу.")
        self.assertIsNone(w.turn_complete())
        w.user_spoke()
        w.pixie_said("Sure, I'll add the light now.")
        self.assertIsNotNone(w.turn_complete())

    def test_background_announcement_is_not_a_promise(self):
        w = promise_watch.PromiseWatch()
        w.system_turn()
        w.pixie_said("Текстура готова, сейчас назначу её.")
        self.assertIsNone(w.turn_complete())


class SourceWiringTests(unittest.TestCase):
    def test_main_wires_watch_and_tab_tracking(self):
        src = open(os.path.join(AGENT, "main.py"), encoding="utf-8").read()
        self.assertIn("PROMISE_WATCH.turn_complete()", src)
        self.assertIn("win_apps.close_notepad_tab(", src)
        self.assertIn('str(a.get("placement") or "")', src)

    def test_import_rebuilds_material_in_place(self):
        import content_tools
        self.assertIn("delete_all_material_expressions", content_tools.IMPORT_SCRIPT)
        self.assertNotIn("eal.delete_asset(mpath)", content_tools.IMPORT_SCRIPT)


if __name__ == "__main__":
    unittest.main()
