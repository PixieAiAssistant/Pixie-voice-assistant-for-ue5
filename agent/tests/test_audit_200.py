"""Bugs found in the audit of the Unreal, content and second-brain modules (each one was reproduced first)."""

from __future__ import annotations

import _boot  # noqa: F401  (first)

import json
import socket
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import content_tools
import remote_execution
import tool_router
import ue_bridge
import ue_python_guard
import ue_versions


class Blender(unittest.TestCase):
    """Runs a stand-in for Blender: Python itself, started exactly like Blender by a background task."""

    def run_as_brain(self, body: str, out: Path):
        fake = _boot.tmpdir("fakebl") / "blender.py"
        fake.write_text(body, encoding="utf-8")
        real = subprocess.Popen
        with mock.patch.object(content_tools, "find_blender", lambda config=None: "blender.exe"), \
                mock.patch.object(content_tools.subprocess, "Popen",
                                  lambda cmd, **kw: real([sys.executable, str(fake)], **kw)):
            token = tool_router.current_cancel.set(lambda: False)
            try:
                return content_tools.run_blender("pixie_export()", output=str(out), config={}, timeout=20)
            finally:
                tool_router.current_cancel.reset(token)

    EXPORT = ("import os; p = os.environ['PIXIE_BLENDER_OUT']\n"
              "for _ in range(4000): print('x' * 60)\n"           # more than a pipe holds
              "open(p, 'w').write('mesh'); print('PIXIE_EXPORTED ' + p)\n")

    def test_a_talkative_blender_of_a_background_task_finishes(self):
        out = _boot.tmpdir("blout") / "a.fbx"
        self.assertEqual(self.run_as_brain(self.EXPORT, out)["file"], str(out))

    def test_an_old_file_is_not_a_result(self):
        out = _boot.tmpdir("blold") / "a.fbx"
        out.write_text("old", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "did not export"):
            self.run_as_brain("print('nothing')", out)


class Textures(unittest.TestCase):
    def rows(self, pattern, scale, size=128):
        return content_tools._texture(pattern, size, (255, 255, 255), (0, 0, 0), scale, 1)[0]

    def test_patterns_continue_over_the_edges(self):
        for pattern, scale in (("bricks", .9), ("stripes", .8), ("hexagons", .8), ("checker", 1.0)):
            rows = self.rows(pattern, scale)
            jump = lambda a, b: sum(abs(x - y) for x, y in zip(a, b)) / len(a)          # noqa: E731
            inside = max(jump(rows[i], rows[i + 1]) for i in range(len(rows) - 1))
            self.assertLessEqual(jump(rows[-1], rows[0]), inside + 1, pattern)
            columns = [bytes(r[x * 3] for r in rows) for x in range(len(rows))]
            inside = max(jump(columns[i], columns[i + 1]) for i in range(len(columns) - 1))
            self.assertLessEqual(jump(columns[-1], columns[0]), inside + 1, pattern)

    def test_normal_map_is_directx(self):
        # A bump in the middle: its lower side faces down the image, and green grows down in Unreal's convention.
        height = [[max(0.0, 1 - ((x - 8) ** 2 + (y - 8) ** 2) / 36) for x in range(17)] for y in range(17)]
        rows = content_tools._normal_rows(height, 1.0)
        self.assertGreater(rows[11][8 * 3 + 1], 140)
        self.assertLess(rows[5][8 * 3 + 1], 115)


class Bridge(unittest.TestCase):
    def test_a_long_reply_in_pieces_is_read_to_the_end(self):
        ours, theirs = socket.socketpair()
        self.addCleanup(ours.close)
        self.addCleanup(theirs.close)
        connection = remote_execution._RemoteExecutionCommandConnection(None, "me", "ue")
        connection._command_channel_socket.close()
        connection._command_channel_socket = ours
        reply = remote_execution._RemoteExecutionMessage("command_result", "ue", "me", {"output": "я" * 9000}).to_json_bytes()

        def send():
            for start in range(0, len(reply), 5000):
                theirs.sendall(reply[start:start + 5000])
                time.sleep(0.02)

        threading.Thread(target=send, daemon=True).start()
        self.assertEqual(len(connection._receive_message("command_result").data["output"]), 9000)

    def bridge(self, error):
        bridge, runs = ue_bridge.UEBridge(), []

        class Remote:
            def run_command(self, script, **_kw):
                runs.append(script)
                if len(runs) == 1:
                    raise RuntimeError(error)
                return {"success": True, "output": "ok"}

        bridge._ensure_connected = lambda: (Remote(), "node")
        return bridge, runs

    def test_a_step_the_editor_received_is_not_sent_twice(self):
        bridge, runs = self.bridge("Remote connection closed by peer during receive!")
        answer = bridge.run_and_format("print(1)")
        self.assertEqual(len(runs), 1)
        self.assertIn("may or may not have been done", answer)

    def test_a_step_that_never_left_is_sent_again(self):
        bridge, runs = self.bridge("Remote socket send failed: reset")
        self.assertIn("ok", bridge.run_and_format("print(1)"))
        self.assertEqual(len(runs), 2)

    def test_a_closed_editor_is_noticed_before_the_next_step(self):
        ours, theirs = socket.socketpair()
        self.addCleanup(ours.close)
        remote = mock.Mock()
        remote._command_connection._command_channel_socket = ours
        self.assertFalse(ue_bridge.UEBridge._peer_gone(remote))
        theirs.close()
        time.sleep(0.05)
        self.assertTrue(ue_bridge.UEBridge._peer_gone(remote))


class Guard(unittest.TestCase):
    def problems(self, code):
        unreal = type("unreal", (), {"Vector": type("Vector", (), {})})
        printed = []
        names = {"unreal": unreal, "json": json, "print": printed.append}
        exec(compile(ue_python_guard.guarded_script(code, check_only=True), "g", "exec"), names)
        return printed[0]

    def test_a_script_may_probe_the_api_itself(self):
        self.assertIn("ok", self.problems("if hasattr(unreal, 'NewThing'):\n    unreal.NewThing()"))
        self.assertIn("does not exist", self.problems("unreal.NewThing()"))


class Undo(unittest.TestCase):
    def test_a_command_that_deleted_an_asset_is_not_called_empty(self):
        import ue_undo
        from action_journal import Journal
        journal = Journal()
        for tool, args in (("ue_input", {"action": "unmap_key"}), ("ue_delete_asset", {"paths": "/Game/IA_Dash"})):
            journal.finish(journal.begin(tool, args), "✅ UE5: {}")
        journal.end_turn()
        with mock.patch.object(ue_undo, "journal", journal), mock.patch.object(ue_undo, "_run", lambda *a, **k: {"done": []}):
            text = ue_undo.undo_last()
        self.assertTrue(text.startswith("❌"), text)
        self.assertIn("DELETED the asset(s) IA_Dash", text)


class Project(unittest.TestCase):
    def test_uproject_saved_as_utf16(self):
        folder = _boot.tmpdir("u16")
        path = folder / "Игра.uproject"
        path.write_bytes(json.dumps({"EngineAssociation": "5.8", "Description": "Игра"}, ensure_ascii=False).encode("utf-16"))
        self.assertEqual(ue_versions.project_engine_version(path), "5.8")
        self.assertTrue(ue_versions._enable_python_plugin(path))
        self.assertIn("PythonScriptPlugin", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
