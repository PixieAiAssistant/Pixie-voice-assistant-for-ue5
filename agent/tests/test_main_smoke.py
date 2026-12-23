import _boot  # noqa: F401

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

HELPER = Path(__file__).with_name("main_smoke_helper.py")


class MainSmokeTest(unittest.TestCase):
    """main.py really imports (with stand-ins for audio/screen/Gemini) and its wiring is complete."""

    @classmethod
    def setUpClass(cls):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        env.pop("GEMINI_API_KEY", None)
        proc = subprocess.run([sys.executable, str(HELPER)], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=180, cwd=str(HELPER.parent), env=env)
        marker = "@@REPORT@@"
        if marker not in proc.stdout:
            raise AssertionError(f"no report from the helper:\n{proc.stdout[-3000:]}\n{proc.stderr[-3000:]}")
        cls.report = json.loads(proc.stdout.split(marker, 1)[1].strip().splitlines()[0])

    def test_imports(self):
        self.assertNotIn("error", self.report, self.report.get("error"))

    def test_every_declared_tool_has_a_handler(self):
        self.assertEqual(self.report["missing_handler"], [])
        self.assertEqual(self.report["duplicates"], [])
        for name in ("ue_bp_template", "claude_delegate", "background_tasks"):
            self.assertIn(name, self.report["declared"])

    def test_mcp_tools(self):
        mcp = set(self.report["mcp_tools"])
        self.assertIn("ue_bp_graph_edit", mcp)
        self.assertIn("execute_unreal_python", mcp)
        self.assertIn("ue_bp_template", mcp)
        # System-level Windows reach for the second brain: desktop control and whole-PC system tools.
        for expected in ("open_app", "open_url", "focus_window", "type_text", "press_key", "window_control",
                         "system_info", "list_processes", "kill_process", "list_windows",
                         "screenshot", "clipboard"):
            self.assertIn(expected, mcp, "the second brain works across the whole Windows PC")
        for forbidden in ("claude_delegate", "background_tasks", "execute_terminal_command", "ue_undo",
                          "manage_file", "mouse_control", "see_screen"):
            self.assertNotIn(forbidden, mcp, "undo, delegation, raw file/terminal control and the removed mouse/vision tools stay out")
        self.assertEqual(self.report["mcp_schema_types"], ["object"])

    def test_prompt_and_defaults(self):
        self.assertTrue(self.report["system_instruction_has_delegation"])
        self.assertTrue(self.report["system_instruction_has_templates"])
        self.assertTrue(self.report["system_instruction_has_stream"],
                        "the prompt describes the steady screen stream (1 frame every 3 s)")
        self.assertEqual(self.report["vision_tools_declared"], [],
                         "mouse_control and see_screen are removed from the tool list")
        self.assertFalse(self.report["system_instruction_has_mouse"])
        self.assertFalse(self.report["system_instruction_has_see_screen"])
        self.assertEqual(self.report["install_button_mentions"], 0)
        self.assertEqual(self.report["model"], "gemini-live-1")

    def test_dispatch_through_router(self):
        self.assertEqual(self.report["background_tasks_list"], "✅ No background tasks.")
        self.assertTrue(self.report["template_list_ok"])
        self.assertTrue(self.report["unknown"].startswith("Unknown tool: no_such_tool"), self.report["unknown"])
        self.assertIn("project_dir", self.report["claude_context_keys"])

    def test_router_parses_string_booleans(self):
        self.assertIs(self.report["router_create_false"], False, 'create="false" must not create a level')
        self.assertIs(self.report["router_save_all_false"], False, 'save_all="false" must not save everything')

    def test_pro_tools_refuse_without_a_license_in_main(self):
        for key in ("pro_guard_list_actors", "pro_guard_python", "pro_guard_spawn", "pro_guard_undo"):
            text = str(self.report.get(key, ""))
            self.assertTrue(text.startswith("❌"), f"{key}: {text}")
            self.assertIn("Pixie Pro", text, key)

    def test_actor_info_transform_properties_are_handled(self):
        aliases = self.report["transform_aliases"]
        self.assertEqual(aliases["Location"], "location")
        self.assertEqual(aliases["RelativeScale3D"], "scale")
        self.assertEqual(aliases["Rotation"], "rotation")
        self.assertEqual(self.report["info_props_sent"], ["bHidden"],
                         "transform names are dropped from the property list (no <error: …> noise)")
        self.assertEqual(self.report["info_transform_wanted"], ["Location", "RelativeScale3D"])


if __name__ == "__main__":
    unittest.main()
