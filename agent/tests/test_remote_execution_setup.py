"""UE 5.9 first request answered "UE5 not found": Python Remote Execution is off in every new project and Pixie never
switched it on; and the project folder set one level ABOVE the .uproject gave "no project", so the automatic setup
(PixieBridge, Unreal MCP) silently did nothing. Covers find_uproject one level down, ensure_remote_execution,
ensure_plugin carrying it, and the "UE5 not found" message telling the user what is left to do."""

import _boot  # noqa: F401

import json
import unittest
from unittest import mock

import ue_bridge
import ue_versions as uv


def _project(root, name="Game", plugins=None, engine_ini=None, association="5.9"):
    proj = root / name
    (proj / "Config").mkdir(parents=True)
    data = {"FileVersion": 3, "EngineAssociation": association}
    if plugins is not None:
        data["Plugins"] = plugins
    (proj / f"{name}.uproject").write_text(json.dumps(data, indent="\t"), encoding="utf-8")
    if engine_ini is not None:
        (proj / "Config" / "DefaultEngine.ini").write_text(engine_ini, encoding="utf-8")
    return proj


class FindUprojectTests(unittest.TestCase):
    def test_folder_above_the_project(self):
        root = _boot.tmpdir("above")
        proj = _project(root, "Test")
        self.assertEqual(uv.find_uproject(root), proj / "Test.uproject")
        self.assertEqual(uv.find_uproject(str(proj)), proj / "Test.uproject")

    def test_several_projects_below_is_not_a_guess(self):
        root = _boot.tmpdir("several")
        _project(root, "A")
        _project(root, "B")
        self.assertIsNone(uv.find_uproject(root))

    def test_ensure_plugin_works_from_the_parent_folder(self):
        root = _boot.tmpdir("parent_ensure")
        _project(root, "Test")
        res = uv.ensure_plugin(root, "5.9", install=lambda *a, **k: (False, "no_package", ""))
        self.assertNotEqual(res.code, "no_project")
        self.assertEqual(res.remote_exec, "enabled_now")


class EnsureRemoteExecutionTests(unittest.TestCase):
    def test_fresh_project_gets_python_and_remote_execution(self):
        proj = _project(_boot.tmpdir("fresh"), plugins=[{"Name": "ControlRig", "Enabled": True}],
                        engine_ini="[/Script/Engine.Engine]\n+ActiveGameNameRedirects=(OldName=\"A\",NewName=\"B\")\n")
        code, detail = uv.ensure_remote_execution(proj)
        self.assertEqual(code, "enabled_now", detail)
        data = json.loads((proj / "Game.uproject").read_text(encoding="utf-8"))
        self.assertIn({"Name": "ControlRig", "Enabled": True}, data["Plugins"])
        self.assertIn({"Name": "PythonScriptPlugin", "Enabled": True}, data["Plugins"])
        ini = (proj / "Config" / "DefaultEngine.ini").read_text(encoding="utf-8")
        self.assertIn('+ActiveGameNameRedirects=(OldName="A",NewName="B")', ini, "other settings stay")
        self.assertIn("[/Script/PythonScriptPlugin.PythonScriptPluginSettings]\nbRemoteExecution=True", ini)
        self.assertEqual(uv.ensure_remote_execution(proj), ("on", ""), "nothing to change the second time")

    def test_explicit_off_is_turned_on(self):
        proj = _project(_boot.tmpdir("off"), plugins=[{"Name": "PythonScriptPlugin", "Enabled": False}],
                        engine_ini="[/Script/PythonScriptPlugin.PythonScriptPluginSettings]\nbRemoteExecution=False\n"
                                   "RemoteExecutionMulticastTtl=1\n")
        self.assertEqual(uv.ensure_remote_execution(proj)[0], "enabled_now")
        data = json.loads((proj / "Game.uproject").read_text(encoding="utf-8"))
        self.assertEqual(data["Plugins"], [{"Name": "PythonScriptPlugin", "Enabled": True}])
        ini = (proj / "Config" / "DefaultEngine.ini").read_text(encoding="utf-8")
        self.assertNotIn("bRemoteExecution=False", ini)
        self.assertIn("bRemoteExecution=True", ini)
        self.assertIn("RemoteExecutionMulticastTtl=1", ini)

    def test_already_on_changes_nothing(self):
        ini_text = "[/Script/PythonScriptPlugin.PythonScriptPluginSettings]\r\nbRemoteExecution=True\r\n"
        proj = _project(_boot.tmpdir("on"), plugins=[{"Name": "PythonScriptPlugin", "Enabled": True}],
                        engine_ini=ini_text)
        before = (proj / "Game.uproject").read_bytes()
        self.assertEqual(uv.ensure_remote_execution(proj), ("on", ""))
        self.assertEqual((proj / "Game.uproject").read_bytes(), before)

    def test_user_override_that_turns_it_off_is_fixed(self):
        proj = _project(_boot.tmpdir("override"), plugins=[{"Name": "PythonScriptPlugin", "Enabled": True}],
                        engine_ini="[/Script/PythonScriptPlugin.PythonScriptPluginSettings]\nbRemoteExecution=True\n")
        over = proj / "Saved" / "Config" / "WindowsEditor" / "Engine.ini"
        over.parent.mkdir(parents=True)
        over.write_text("[/Script/PythonScriptPlugin.PythonScriptPluginSettings]\nbRemoteExecution=False\n",
                        encoding="utf-8")
        self.assertEqual(uv.ensure_remote_execution(proj)[0], "enabled_now")
        self.assertIn("bRemoteExecution=True", over.read_text(encoding="utf-8"))

    def test_no_project_and_broken_uproject(self):
        self.assertEqual(uv.ensure_remote_execution(""), ("no_project", ""))
        proj = _project(_boot.tmpdir("broken"))
        (proj / "Game.uproject").write_text("{not json", encoding="utf-8")
        self.assertEqual(uv.ensure_remote_execution(proj)[0], "error")


class NotFoundMessageTests(unittest.TestCase):
    def _message(self, project):
        with mock.patch("config_loader.load_config", return_value={"ue_project_path": str(project)}):
            return ue_bridge.not_found_message()

    def test_says_restart_after_turning_it_on(self):
        proj = _project(_boot.tmpdir("msg"), "Test")
        first = self._message(proj.parent)
        self.assertTrue(first.startswith("UE5 not found"), "tool_router's UE-down marker")
        self.assertIn("restart Unreal Editor ONCE", first)
        self.assertIn("«Test»", first)
        second = self._message(proj.parent)
        self.assertIn("Remote Execution is on", second)

    def test_no_project_keeps_the_manual_hint(self):
        msg = self._message(_boot.tmpdir("empty"))
        self.assertTrue(msg.startswith("UE5 not found"))
        self.assertIn("Enable Remote Execution", msg)


if __name__ == "__main__":
    unittest.main()
