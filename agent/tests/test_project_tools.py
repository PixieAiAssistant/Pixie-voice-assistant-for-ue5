"""ue_project_tools: the version-independent project tools (log and project files read from disk; viewport and
asset housekeeping through editor APIs stable since UE 5.0) and how they are wired into Pixie."""

import _boot  # noqa: F401

import json
import pathlib
import tempfile
import unittest
from unittest import mock

import action_journal
import licensing
import resource_locks
import turn_state
import ue_project_tools as upt

AGENT = pathlib.Path(upt.__file__).parent


def _project(tmp: pathlib.Path) -> pathlib.Path:
    (tmp / "Saved" / "Logs").mkdir(parents=True)
    (tmp / "Config").mkdir()
    (tmp / "Plugins" / "MyTool").mkdir(parents=True)
    (tmp / "Plugins" / "MyTool" / "MyTool.uplugin").write_text("{}", encoding="utf-8")
    up = tmp / "Shooter.uproject"
    up.write_text(json.dumps({
        "EngineAssociation": "5.6",
        "Modules": [{"Name": "Shooter", "Type": "Runtime", "LoadingPhase": "Default"}],
        "Plugins": [{"Name": "EnhancedInput", "Enabled": True}, {"Name": "Bridge", "Enabled": False}],
    }), encoding="utf-8")
    (tmp / "Config" / "DefaultEngine.ini").write_text(
        "; comment\n[/Script/EngineSettings.GameMapsSettings]\nEditorStartupMap=/Game/Maps/Lobby.Lobby\n"
        "GlobalDefaultGameMode=/Game/BP_GM.BP_GM_C\n+ActiveGameNameRedirects=(OldGameName=\"A\")\n"
        "+ActiveGameNameRedirects=(OldGameName=\"B\")\n\n[/Script/Engine.RendererSettings]\nr.Lumen=True\n",
        encoding="utf-8")
    (tmp / "Saved" / "Logs" / "Shooter.log").write_text(
        "LogInit: Display: Engine started\n"
        "LogBlueprint: Warning: BP_Door: unused variable\n"
        "LogBlueprintUserMessages: Error: Accessed None trying to read property Door\n"
        "LogTemp: hello\n", encoding="utf-8")
    return up


class ProjectToolsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="pixie_proj_"))
        self.up = _project(self.tmp)
        patcher = mock.patch.object(licensing, "is_pro_active", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_log_errors_and_warnings_from_disk(self):
        out = upt.ue_output_log({"project_path": str(self.tmp), "level": "error"})
        self.assertTrue(out.startswith("✅ Shooter.log"), out)
        self.assertIn("1 errors, 1 warnings", out)
        self.assertIn("Accessed None", out)
        self.assertNotIn("unused variable", out)
        warn = upt.ue_output_log({"project_path": str(self.tmp)})
        self.assertIn("unused variable", warn)
        self.assertNotIn("Engine started", warn)
        found = upt.ue_output_log({"project_path": str(self.tmp), "level": "all", "contains": "hello"})
        self.assertIn("LogTemp: hello", found)

    def test_log_tail_of_a_huge_file_skips_the_cut_line(self):
        log = self.tmp / "Saved" / "Logs" / "Shooter.log"
        log.write_text("x" * 50 + "\n" + "LogTemp: Error: last\n", encoding="utf-8")
        lines = upt._tail_lines(log, max_bytes=30)
        self.assertEqual(lines, ["LogTemp: Error: last"])

    def test_project_summary_reads_uproject_and_ini(self):
        out = upt.ue_project_files({"project_path": str(self.up), "action": "summary"})
        data = json.loads(out[2:])
        self.assertEqual(data["engine"], "5.6")
        self.assertEqual(data["plugins_enabled"], ["EnhancedInput"])
        self.assertEqual(data["plugins_disabled"], ["Bridge"])
        self.assertEqual(data["project_plugins"], ["MyTool"])
        self.assertEqual(data["EditorStartupMap"], "/Game/Maps/Lobby.Lobby")
        self.assertEqual(data["modules"][0]["name"], "Shooter")

    def test_config_section_and_key_filters_tolerate_repeated_keys(self):
        out = upt.ue_project_files({"project_path": str(self.tmp), "action": "config", "file": "DefaultEngine",
                                    "section": "Renderer", "key": "lumen"})
        data = json.loads(out[2:])
        self.assertEqual(data["sections"], {"/Script/Engine.RendererSettings": {"r.Lumen": "True"}})
        missing = upt.ue_project_files({"project_path": str(self.tmp), "action": "config", "file": "DefaultGame"})
        self.assertTrue(missing.startswith("❌ No DefaultGame.ini"), missing)

    def test_no_project_folder_is_a_clear_error(self):
        with mock.patch("config_loader.load_config", return_value={}):
            self.assertTrue(upt.ue_output_log({}).startswith("❌ The Unreal project folder is not known"))

    def test_pro_only(self):
        with mock.patch.object(licensing, "is_pro_active", return_value=False):
            self.assertIn("Pixie Pro", upt.ue_project_files({"project_path": str(self.tmp), "action": "summary"}))

    def test_editor_scripts_use_only_long_stable_apis(self):
        # The same script must run on 5.0 - 5.9: only APIs present since 5.0 with unchanged signatures.
        for api in ("get_level_viewport_camera_info", "set_level_viewport_camera_info", "find_look_at_rotation",
                    "HighResShot"):
            self.assertIn(api, upt.VIEWPORT_SCRIPT)
        for api in ("rename_asset", "duplicate_asset", "make_directory", "save_directory",
                    "find_package_referencers_for_asset"):
            self.assertIn(api, upt.ASSET_SCRIPT)
        compile(upt.VIEWPORT_SCRIPT, "viewport", "exec")
        compile(upt.ASSET_SCRIPT, "asset", "exec")


class WiringTest(unittest.TestCase):
    def test_registered_declared_and_prompted(self):
        src = (AGENT / "main.py").read_text(encoding="utf-8")
        self.assertIn("ue_project_tools.build_declarations(types)", src)
        self.assertIn("ue_project_tools.run_tool(n, a)", src)
        self.assertIn("ue_project_tools.PROJECT_TOOLS_PROMPT", src)

    def test_declarations_match_handlers(self):
        class _T:
            @staticmethod
            def Schema(**kw):
                return kw

            @staticmethod
            def FunctionDeclaration(**kw):
                return kw
        names = [d["name"] for d in upt.build_declarations(_T)]
        self.assertEqual(sorted(names), sorted(upt.HANDLERS))

    def test_locks_journal_and_read_only_rules(self):
        self.assertEqual(resource_locks.tool_resources("ue_asset_manage", {"action": "references",
                                                                           "asset_path": "/Game/A"}), [])
        self.assertTrue(resource_locks.tool_resources("ue_asset_manage", {"action": "rename", "asset_path": "/Game/A",
                                                                          "new_path": "/Game/B"}))
        self.assertEqual(action_journal.journal.classify("ue_asset_manage", {"action": "rename"}), "journal")
        self.assertIsNone(action_journal.journal.classify("ue_asset_manage", {"action": "references"}))
        self.assertIsNone(action_journal.journal.classify("ue_viewport", {"action": "set"}))
        for name in ("ue_output_log", "ue_project_files", "ue_viewport"):
            self.assertIn(name, turn_state.READ_ONLY_TOOLS)


if __name__ == "__main__":
    unittest.main()
