"""Regression tests for the live field test of 1.3.6 (solo Gemini Live + real UE 5.8)."""

import _boot  # noqa: F401

import asyncio
import types
import unittest
from unittest import mock

import ue58_core
import ue_bridge
import ue_tools
import ue_undo
from tool_router import ToolRouter
from resource_locks import LockManager


def run(coro):
    return asyncio.run(coro)


def _fake_unreal():
    mod = types.ModuleType("unreal")

    class Vector:
        def __init__(self, x=0.0, y=0.0, z=0.0):
            self.x, self.y, self.z = x, y, z

    class Rotator:
        def __init__(self, roll=0.0, pitch=0.0, yaw=0.0):
            self.roll, self.pitch, self.yaw = roll, pitch, yaw

    mod.Vector, mod.Rotator = Vector, Rotator
    mod.Text = str
    return mod


def _helpers():
    import json
    ns = {"unreal": _fake_unreal(), "json": json}
    exec(compile(ue58_core.PIXIE_COMMON_HELPERS, "<helpers>", "exec"), ns)
    return ns


class Vec3ParsingTest(unittest.TestCase):
    def test_formats(self):
        v = _helpers()["_pixie_vec3"]
        self.assertEqual(v("[0, 0, 200]"), [0.0, 0.0, 200.0])
        self.assertEqual(v("1, 2, 3"), [1.0, 2.0, 3.0])
        self.assertEqual(v("(X=1,Y=2.5,Z=-3)"), [1.0, 2.5, -3.0])
        self.assertEqual(v("(Pitch=0,Yaw=90,Roll=0)", "rotator"), [0.0, 90.0, 0.0])
        self.assertEqual(v('{"yaw": 90}', "rotator"), [0.0, 90.0, 0.0])
        self.assertEqual(v([1, 2, 3]), [1.0, 2.0, 3.0])
        self.assertIsNone(v("up a bit"))
        self.assertIsNone(v("[1, 2]"))
        self.assertIsNone(v('{"yaw": 90}'), "a rotator dict is not a location")


class ScriptsCompileTest(unittest.TestCase):
    SCRIPTS = [
        ue_tools.PLACE_HELPER + ue_tools.SPAWN_ACTOR_SCRIPT, ue_tools.PLACE_HELPER + ue_tools.TELEPORT_ACTOR_SCRIPT,
        ue_tools.DELETE_ACTOR_SCRIPT, ue_tools.DUPLICATE_ACTOR_SCRIPT, ue_tools.SET_ACTOR_LABEL_SCRIPT,
        ue_tools.SAVE_LEVEL_SCRIPT, ue_tools.LOAD_LEVEL_SCRIPT, ue_tools.LIST_ASSETS_SCRIPT, ue_tools.FIND_ASSETS_SCRIPT,
        ue_bridge.LIST_ACTORS_SCRIPT, ue_bridge.FIND_ACTORS_SCRIPT, ue_bridge.GET_ACTOR_INFO_SCRIPT,
        ue_bridge.SET_PROPERTY_SCRIPT,
    ]

    def test_compile_plain_guarded_and_transacted(self):
        for script in self.SCRIPTS:
            for body in (script, ue_bridge.pie_guarded(script)):
                compile(ue58_core.PIXIE_COMMON_HELPERS + "\n" + body, "<pixie>", "exec")
                token = ue_bridge.UNDO_TITLE.set("Pixie #1: test")
                try:
                    compile(ue_bridge.build_remote_script(body), "<remote>", "exec")
                finally:
                    ue_bridge.UNDO_TITLE.reset(token)

    def test_pie_guard_short_circuits(self):
        ns = _helpers()
        out = []
        ns["_output"] = out.append
        ns["_pixie_in_pie"] = lambda: True
        exec(compile(ue_bridge.pie_guarded("raise RuntimeError('must not run')"), "<g>", "exec"), ns)
        self.assertTrue(out and out[0]["pie"])
        self.assertIn("Play In Editor", out[0]["error"])
        ns["_pixie_in_pie"] = lambda: False
        exec(compile(ue_bridge.pie_guarded("_output({'ran': x})"), "<g>", "exec"), dict(ns, x=5))
        self.assertEqual(out[-1], {"ran": 5})


class UndoStepsTest(unittest.TestCase):
    def test_steps_stop_at_first_refusal(self):
        answers = iter(["✅ Undid: spawned actor B (1 action(s))", "❌ Nothing to undo: Pixie has not changed anything"])
        with mock.patch.object(ue_undo, "undo_last", lambda redo=False: next(answers)):
            text = ue_undo.ue_undo_tool("undo", 3)
        self.assertTrue(text.startswith("⚠️ 1 of 3"), text)
        self.assertIn("NOT undone", text)

    def test_two_steps(self):
        with mock.patch.object(ue_undo, "undo_last", lambda redo=False: "✅ Undid: x"):
            self.assertTrue(ue_undo.ue_undo_tool("undo", "2").startswith("✅ 2 of 2"))
        with mock.patch.object(ue_undo, "undo_last", lambda redo=False: "✅ Undid: x") as _:
            self.assertEqual(ue_undo.ue_undo_tool("undo", "junk"), "✅ Undid: x")


class DedupWordingTest(unittest.TestCase):
    def test_skipped_duplicate_is_not_a_success(self):
        r = ToolRouter(lock_manager=LockManager())
        r.register("ue_spawn_actor", lambda a: "✅ spawned", mode="inline")
        run(r.dispatch("ue_spawn_actor", {"class_path": "cube"}))
        again = run(r.dispatch("ue_spawn_actor", {"class_path": "cube"}))
        self.assertTrue(again.startswith("⚠️ DUPLICATE SKIPPED"), again)
        self.assertIn("NOTHING WAS CHANGED", again)


if __name__ == "__main__":
    unittest.main()
