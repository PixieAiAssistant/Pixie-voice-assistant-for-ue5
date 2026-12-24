"""Tests for the solo-mode polish fixes: state-aware dedupe, ambiguity, PIE warnings, prompt hints."""

import _boot  # noqa: F401

import asyncio
import json
import types
import unittest

import ue58_core
import ue_bridge
import ue_tools
from resource_locks import LockManager
from tool_router import ToolRouter


def run(coro):
    return asyncio.run(coro)


class _Recorder:
    def __init__(self):
        self.calls = []

    def make(self, name, result="✅ ok"):
        def fn(args):
            self.calls.append(name)
            return result
        return fn


class StateAwareDedupeTest(unittest.TestCase):
    def setUp(self):
        self.r = ToolRouter(lock_manager=LockManager())
        self.rec = _Recorder()
        for name in ("ue_spawn_actor", "ue_delete_actor", "ue_list_actors", "ue_play", "ue_save_level",
                     "ue_set_property", "ue_undo"):
            self.r.register(name, self.rec.make(name), mode="inline")

    def test_identical_call_in_a_row_is_still_skipped(self):
        run(self.r.dispatch("ue_spawn_actor", {"class_path": "cube"}))
        again = run(self.r.dispatch("ue_spawn_actor", {"class_path": "cube"}))
        self.assertTrue(again.startswith("☑️ DUPLICATE SKIPPED"), again)
        self.assertEqual(self.rec.calls.count("ue_spawn_actor"), 1)

    def test_read_in_between_does_not_clear_dedupe(self):
        run(self.r.dispatch("ue_spawn_actor", {"class_path": "cube"}))
        run(self.r.dispatch("ue_list_actors", {}))
        again = run(self.r.dispatch("ue_spawn_actor", {"class_path": "cube"}))
        self.assertTrue(again.startswith("☑️ DUPLICATE SKIPPED"), again)
        self.assertEqual(self.rec.calls.count("ue_spawn_actor"), 1)

    def test_mutation_in_between_allows_the_same_call_again(self):
        run(self.r.dispatch("ue_spawn_actor", {"class_path": "cube"}))
        run(self.r.dispatch("ue_delete_actor", {"identifier": "cube"}))
        res = run(self.r.dispatch("ue_spawn_actor", {"class_path": "cube"}))
        self.assertEqual(res, "✅ ok")
        self.assertEqual(self.rec.calls.count("ue_spawn_actor"), 2)

    def test_play_start_stop_start_all_run(self):
        self.assertEqual(run(self.r.dispatch("ue_play", {"action": "start"})), "✅ ok")
        self.assertEqual(run(self.r.dispatch("ue_play", {"action": "stop"})), "✅ ok")
        self.assertEqual(run(self.r.dispatch("ue_play", {"action": "start"})), "✅ ok")
        self.assertEqual(self.rec.calls.count("ue_play"), 3)

    def test_play_start_twice_is_still_deduped(self):
        run(self.r.dispatch("ue_play", {"action": "start"}))
        again = run(self.r.dispatch("ue_play", {"action": "start"}))
        self.assertTrue(again.startswith("☑️ DUPLICATE SKIPPED"), again)
        self.assertEqual(self.rec.calls.count("ue_play"), 1)

    def test_save_edit_save_runs_twice(self):
        run(self.r.dispatch("ue_save_level", {"save_all": False}))
        run(self.r.dispatch("ue_set_property", {"identifier": "cube", "property_name": "X", "value": "1"}))
        self.assertEqual(run(self.r.dispatch("ue_save_level", {"save_all": False})), "✅ ok")
        self.assertEqual(self.rec.calls.count("ue_save_level"), 2)

    def test_undo_clears_older_duplicate_records(self):
        run(self.r.dispatch("ue_spawn_actor", {"class_path": "cube"}))
        run(self.r.dispatch("ue_undo", {"action": "undo"}))
        self.assertEqual(run(self.r.dispatch("ue_spawn_actor", {"class_path": "cube"})), "✅ ok")
        self.assertEqual(self.rec.calls.count("ue_spawn_actor"), 2)


class AmbiguityTest(unittest.TestCase):
    def helpers(self):
        class Vector:
            def __init__(self, x=0.0, y=0.0, z=0.0):
                self.x, self.y, self.z = x, y, z

        class Rotator:
            def __init__(self, roll=0.0, pitch=0.0, yaw=0.0):
                self.roll, self.pitch, self.yaw = roll, pitch, yaw

        fake = types.ModuleType("unreal")
        fake.Vector, fake.Rotator, fake.Text = Vector, Rotator, str
        ns = {"unreal": fake, "json": json}
        exec(compile(ue58_core.PIXIE_COMMON_HELPERS, "<helpers>", "exec"), ns)

        class Actor:
            def __init__(self, name, label):
                self._name, self._label = name, label

            def get_name(self):
                return self._name

            def get_actor_label(self):
                return self._label

        actors = [Actor("SM_Cube", "Cube"), Actor("SM_Cube_1", "Cube"), Actor("SM_Sphere", "Sphere"),
                  Actor("Door_A", "Door1"), Actor("Door_B", "Door2")]

        class EAS:
            def get_all_level_actors(self):
                return list(actors)

        ns["_eas"] = lambda: EAS()
        ns["_safe_label"] = lambda a: a.get_actor_label()
        ns["_split_actor_identifier"] = lambda s: (s or "", "")
        return ns

    def test_duplicate_exact_labels_are_ambiguous(self):
        amb = self.helpers()["_pixie_ambiguous"]
        self.assertEqual(amb("Cube"), ["Cube", "Cube"])

    def test_partial_name_ambiguity_and_exact_single_match(self):
        amb = self.helpers()["_pixie_ambiguous"]
        self.assertEqual(amb("Door"), ["Door1", "Door2"])
        self.assertEqual(amb("Door1"), [])
        self.assertEqual(amb("Sphere"), [])
        self.assertEqual(amb("selection"), [])


class PatchedScriptsCompileTest(unittest.TestCase):
    def test_changed_scripts_compile(self):
        scripts = [
            ue_tools.LIST_ASSETS_SCRIPT, ue_tools.LIST_ACTOR_COMPONENTS_SCRIPT, ue_tools.INSPECT_OBJECT_SCRIPT,
            ue_tools.PLACE_HELPER + ue_tools.SPAWN_ACTOR_SCRIPT, ue_tools.TELEPORT_ACTOR_SCRIPT,
            ue_tools.ATTACH_ACTOR_SCRIPT, ue_bridge.GET_SELECTION_SCRIPT,
        ]
        for script in scripts:
            compile(ue58_core.PIXIE_COMMON_HELPERS + "\n" + script, "<pixie>", "exec")
            compile(ue_bridge.build_remote_script(ue_bridge.pie_guarded(script)), "<remote>", "exec")

    def test_prompt_and_schema_cover_unsaved_levels(self):
        from pathlib import Path
        src = (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")
        self.assertIn("UNSAVED changes", src)
        self.assertIn("if_unsaved=save", src)
        self.assertIn("if_unsaved=discard", src)
        self.assertIn("if_unsaved=save or discard.", src)

    def test_pie_warnings_present_in_read_scripts(self):
        self.assertIn("Play In Editor is running", ue_tools.LIST_ASSETS_SCRIPT)
        self.assertIn("Play In Editor is running", ue_bridge.GET_SELECTION_SCRIPT)
        self.assertIn("PIXIE_PIE_ERROR", ue_tools.INSPECT_OBJECT_SCRIPT)
        self.assertIn("PIXIE_PIE_ERROR", ue_tools.LIST_ACTOR_COMPONENTS_SCRIPT)


if __name__ == "__main__":
    unittest.main()

