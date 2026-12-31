"""OpenCode as a second brain: the CLI registration, sign-in state, command and MCP config, the JSON event
parser, model/reasoning settings, delegation and the home-card / setup-page wiring."""

import _boot  # noqa: F401

import io
import json
import os
import re
import subprocess
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import brain_console
import brain_settings
import cli_brains
import claude_tools
import config_loader as cl
import job_manager
import localization as loc
import resource_locks

AGENT = Path(__file__).resolve().parent.parent
LANGS = ("en", "ru", "uk", "es", "zh", "hi", "fr", "de")


class RegistrationTest(unittest.TestCase):
    def test_every_provider_list_knows_opencode(self):
        self.assertIn("opencode", cli_brains.CLI_PROVIDERS)
        self.assertEqual(cli_brains.LABELS["opencode"], "OpenCode")
        self.assertEqual(cli_brains.NPM_PACKAGES["opencode"], "@opencode/cli")
        self.assertIn("opencode", brain_settings.PROVIDERS)
        self.assertIn("opencode", claude_tools.PROVIDERS)
        self.assertIn("opencode", claude_tools.CLI_PROVIDERS)
        self.assertIn("opencode", claude_tools.SESSION_PROVIDERS)
        self.assertEqual(job_manager.HEAVY_JOB_LABELS["opencode"], "OpenCode")
        jm = job_manager.JobManager(resource_locks.LockManager())
        try:
            self.assertIn("opencode", jm.max_parallel)
        finally:
            jm.shutdown()

    def test_config_has_opencode_keys_with_safe_defaults(self):
        for key, value in (("opencode_enabled", True), ("opencode_auth", "subscription"),
                           ("opencode_cli_path", ""), ("opencode_model", ""), ("opencode_reasoning", "")):
            self.assertIn(key, cl.DEFAULTS)
            self.assertEqual(cl.DEFAULTS[key], value)

    def test_opencode_candidates_include_the_curl_install_folder(self):
        home = _boot.tmpdir("oc_cand")
        with mock.patch.object(cli_brains, "_home", return_value=home):
            paths = [str(p) for p in cli_brains._candidates("opencode")]
        self.assertTrue(any(p.endswith(os.path.join(".opencode", "bin", "opencode.exe")) for p in paths), paths)
        self.assertTrue(any(p.endswith("opencode.cmd") for p in paths), "npm's global opencode.cmd is found too")


class OpencodeCliPathTest(unittest.TestCase):
    """The app runs the native opencode.exe; the npm .cmd/.ps1 shims are used only as a last resort."""

    def build_pc(self, native: bool = True, shim: bool = True):
        root = _boot.tmpdir("oc_pc")
        home, local, appdata = root / "home", root / "local", root / "roaming"
        node_dir = local / "Programs" / "nodejs"
        node_dir.mkdir(parents=True)
        exe = node_dir / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe"
        if native:
            exe.parent.mkdir(parents=True)
            exe.write_text("exe", encoding="utf-8")
        shim_path = node_dir / "opencode.cmd"
        if shim:
            shim_path.write_text("shim", encoding="utf-8")
        env = {"USERPROFILE": str(home), "LOCALAPPDATA": str(local), "APPDATA": str(appdata)}
        return env, home, exe, shim_path

    def test_the_native_exe_wins_over_the_npm_shim(self):
        env, home, exe, shim = self.build_pc()
        with mock.patch.dict(os.environ, env), mock.patch.object(cli_brains, "_home", return_value=home):
            with mock.patch.object(cli_brains.shutil, "which", return_value=str(shim)):
                self.assertEqual(cli_brains.find_cli("opencode", {}), str(exe),
                                 "PATH returns the shim: the real exe of the same prefix is used")
            with mock.patch.object(cli_brains.shutil, "which", return_value=None):
                self.assertEqual(cli_brains.find_cli("opencode", {}), str(exe))
            with mock.patch.object(cli_brains.shutil, "which", return_value=str(exe)):
                self.assertEqual(cli_brains.find_cli("opencode", {}), str(exe))

    def test_shim_is_used_only_when_no_native_exe_exists(self):
        env, home, _exe, shim = self.build_pc(native=False)
        with mock.patch.dict(os.environ, env), mock.patch.object(cli_brains, "_home", return_value=home):
            with mock.patch.object(cli_brains.shutil, "which", return_value=str(shim)):
                self.assertEqual(cli_brains.find_cli("opencode", {}), str(shim))
            with mock.patch.object(cli_brains.shutil, "which", return_value=None):
                self.assertEqual(cli_brains.find_cli("opencode", {}), str(shim))

    def test_candidates_put_the_native_exe_first(self):
        home = _boot.tmpdir("oc_cand2")
        with mock.patch.object(cli_brains, "_home", return_value=home):
            paths = [str(p) for p in cli_brains._candidates("opencode")]
        self.assertTrue(paths[0].endswith(os.path.join("node_modules", "@opencode", "cli", "bin", "opencode.exe")),
                        paths[0])
        self.assertLess(paths.index(next(p for p in paths if p.endswith("cli\\bin\\opencode.exe"))),
                        paths.index(next(p for p in paths if p.endswith("opencode.cmd"))))


class OpencodeAuthTest(unittest.TestCase):
    def test_auth_json_states(self):
        home = _boot.tmpdir("oc_auth")
        data = home / ".local" / "share" / "opencode"
        data.mkdir(parents=True)
        env = {"XDG_DATA_HOME": "", "OPENCODE_AUTH_CONTENT": ""}
        with mock.patch.dict(os.environ, env), mock.patch.object(cli_brains, "_home", return_value=home):
            self.assertEqual(cli_brains.opencode_login_state(), (False, ""))
            (data / "auth.json").write_text(json.dumps({"openai": {"type": "oauth", "access": "a"}}),
                                            encoding="utf-8")
            self.assertEqual(cli_brains.opencode_login_state(), (True, "account"))
            (data / "auth.json").write_text(json.dumps({"openai": {"type": "api", "key": "sk-x"}}),
                                            encoding="utf-8")
            self.assertEqual(cli_brains.opencode_login_state(), (True, "api_key"))

    def test_auth_env_content_is_respected(self):
        payload = json.dumps({"anthropic": {"type": "api", "key": "k"}})
        with mock.patch.dict(os.environ, {"OPENCODE_AUTH_CONTENT": payload}):
            self.assertEqual(cli_brains.opencode_login_state(), (True, "api_key"))

    def test_parse_v2_auth_list(self):
        payload = json.dumps([{"id": "openai", "name": "OpenAI",
                               "connections": [{"type": "credential", "label": "me"}]}])
        self.assertEqual(cli_brains.parse_opencode_auth_list(0, payload), (True, "account"))
        self.assertEqual(cli_brains.parse_opencode_auth_list(0, "[]"), (False, ""))
        self.assertEqual(cli_brains.parse_opencode_auth_list(0, "No authenticated integrations\n"), (False, ""))
        self.assertEqual(cli_brains.parse_opencode_auth_list(1, payload), (False, ""))

    def test_account_label_from_auth_list(self):
        payload = json.dumps([
            {"id": "openai", "name": "OpenAI", "connections": [{"type": "credential", "label": "other"}]},
            {"id": "opencode", "name": "OpenCode",
             "connections": [{"type": "credential", "id": "cred_1", "label": "me@example.com"}]},
        ])
        self.assertEqual(cli_brains.parse_opencode_account(payload), "me@example.com",
                         "the OpenCode account wins over other integrations")
        self.assertEqual(cli_brains.parse_opencode_account("[]"), "")
        self.assertEqual(cli_brains.parse_opencode_account("nope"), "")

    def test_credentials_fingerprint(self):
        payload = json.dumps([
            {"id": "opencode", "connections": [{"type": "credential", "id": "cred_1", "label": "a@x"},
                                                {"type": "environment", "name": "OPENAI_API_KEY"}]},
            {"id": "openai", "connections": [{"type": "credential", "id": "cred_2", "label": "b@x"}]},
        ])
        self.assertEqual(cli_brains.parse_opencode_credentials(payload), ["openai:cred_2", "opencode:cred_1"])
        self.assertEqual(cli_brains.parse_opencode_credentials("[]"), [])
        fp = cli_brains.opencode_account_fingerprint("opencode.exe", {}, runner=lambda c, e, t: (0, payload))
        self.assertEqual(fp, "openai:cred_2|opencode:cred_1")
        self.assertEqual(cli_brains.opencode_account_fingerprint("", {}, runner=lambda c, e, t: (0, payload)), "")


class OpencodeStatusTest(unittest.TestCase):
    def setUp(self):
        cli_brains.forget_status()

    def tearDown(self):
        cli_brains.forget_status()

    def test_disabled_and_not_installed(self):
        self.assertEqual(cli_brains.check_status("opencode", {"opencode_enabled": False}).code, "disabled")
        with mock.patch.object(cli_brains, "find_cli", return_value=None):
            self.assertEqual(cli_brains.check_status("opencode", {}).code, "not_installed")

    def test_ready_codes(self):
        with mock.patch.object(cli_brains, "find_cli", return_value="opencode.cmd"), \
                mock.patch.object(cli_brains, "opencode_login_state", return_value=(True, "account")):
            st = cli_brains.check_status("opencode", {}, use_cache=False)
        self.assertTrue(st.ready)
        self.assertEqual(st.code, "ready")
        cli_brains.forget_status()
        with mock.patch.object(cli_brains, "find_cli", return_value="opencode.cmd"), \
                mock.patch.object(cli_brains, "opencode_login_state", return_value=(True, "api_key")):
            st = cli_brains.check_status("opencode", {}, use_cache=False)
        self.assertEqual(st.code, "api_billing")
        self.assertTrue(st.ready)

    def test_status_falls_back_to_auth_list(self):
        payload = json.dumps([{"id": "opencode", "name": "OpenCode",
                               "connections": [{"type": "credential", "label": "me@example.com"}]}])
        with mock.patch.object(cli_brains, "find_cli", return_value="opencode.exe"), \
                mock.patch.object(cli_brains, "opencode_login_state", return_value=(False, "")):
            st = cli_brains.check_status("opencode", {}, use_cache=False,
                                         runner=lambda c, e, t: (0, payload))
        self.assertTrue(st.ready)
        self.assertEqual(st.code, "ready")
        self.assertEqual(st.detail, "me@example.com", "the settings page shows the connected account")


class OpencodeCommandTest(unittest.TestCase):
    def setUp(self):
        cli_brains._opencode_major_cache.clear()

    def tearDown(self):
        cli_brains._opencode_major_cache.clear()

    def test_v2_carries_variant_in_the_model_reference(self):
        cmd = cli_brains.build_command("opencode", "C:/v2/opencode.exe",
                                       {"opencode_model": "anthropic/claude-sonnet-4-5", "opencode_reasoning": "high"},
                                       "D:/P", None, resume="ses_1")
        self.assertEqual(cmd[1:5], ["run", "--format", "json", "--thinking"])
        self.assertIn("--auto", cmd)
        self.assertEqual(cmd[cmd.index("--model") + 1], "anthropic/claude-sonnet-4-5#high")
        self.assertEqual(cmd[cmd.index("--session") + 1], "ses_1")
        self.assertNotIn("--variant", cmd)

    def test_v2_ignores_a_variant_without_a_model(self):
        cmd = cli_brains.build_command("opencode", "C:/v3/opencode.exe", {"opencode_reasoning": "high"}, "D:/P", None)
        self.assertNotIn("--model", cmd)
        self.assertNotIn("--variant", cmd)

    def test_v1_uses_variant_flag(self):
        cli_brains._opencode_major_cache["C:/v1/opencode.exe"] = 1
        cmd = cli_brains.build_command("opencode", "C:/v1/opencode.exe",
                                       {"opencode_model": "openai/gpt-6.2-sol", "opencode_reasoning": "minimal"},
                                       "D:/P", None)
        self.assertEqual(cmd[cmd.index("--model") + 1], "openai/gpt-6.2-sol")
        self.assertEqual(cmd[cmd.index("--variant") + 1], "minimal")
        default = cli_brains.build_command("opencode", "C:/v1/opencode.exe", {}, "D:/P", None)
        self.assertNotIn("--model", default)
        self.assertNotIn("--variant", default)
        self.assertIn("--auto", default)
        safe = cli_brains.build_command("opencode", "C:/v1/opencode.exe", {"claude_allow_shell": False}, "D:/P", None)
        self.assertNotIn("--auto", safe)

    def test_mcp_config_shapes(self):
        mcp = {"url": "http://127.0.0.1:9/mcp", "token": "tok"}
        server = cli_brains.opencode_mcp_config(mcp, 2)["mcp"]["servers"]["pixie"]
        self.assertEqual(server["type"], "remote")
        self.assertEqual(server["url"], mcp["url"])
        self.assertEqual(server["headers"]["Authorization"], "Bearer tok")
        self.assertIs(server["oauth"], False)
        self.assertIs(server["codemode"], False)
        legacy = cli_brains.opencode_mcp_config(mcp, 1)["mcp"]["pixie"]
        self.assertEqual(legacy["type"], "remote")
        self.assertIs(legacy["enabled"], True)
        self.assertEqual(cli_brains.opencode_mcp_config(None, 2), {})
        self.assertEqual(cli_brains.opencode_mcp_config({}, 2), {})
        content = json.loads(cli_brains.opencode_config_content("C:/v4/opencode.exe", mcp, major=2))
        self.assertIn("servers", content["mcp"])

    def test_login_and_install_commands(self):
        cmd = cli_brains.login_command("opencode", "opencode.cmd")
        self.assertIn("auth login", cmd[-1])
        installed = []
        with mock.patch.object(cli_brains, "find_npm", return_value="C:/node/npm.cmd"):
            self.assertEqual(cli_brains.install("opencode", popen=lambda c, **k: installed.append(c)), "")
        self.assertIn("@opencode/cli", str(installed[0]))


class OpencodeParserTest(unittest.TestCase):
    def parse(self, lines):
        parser = cli_brains.OpenCodeParser()
        steps = []
        for line in lines:
            step = parser.feed(line)
            if step:
                steps.append(step)
        events, parser.events = list(parser.events), []
        parser.finish()
        events += parser.events
        return parser, steps, events

    def test_v2_event_stream(self):
        lines = [
            '{"type":"step_start","timestamp":1,"sessionID":"ses_42","part":{"id":"p1","type":"step-start"}}',
            '{"type":"reasoning","timestamp":2,"sessionID":"ses_42",'
            '"part":{"id":"r1","type":"reasoning","text":"Thinking about it"}}',
            '{"type":"text","timestamp":3,"sessionID":"ses_42","part":{"id":"t1","type":"text","text":"Hello "}}',
            '{"type":"text","timestamp":4,"sessionID":"ses_42","part":{"id":"t1","type":"text","text":"world"}}',
            '{"type":"tool_use","timestamp":5,"sessionID":"ses_42","part":{"id":"call1","type":"tool",'
            '"tool":"pixie_ue_get_actors","state":{"status":"completed","input":{"path":"/Game/Maps/Main"},'
            '"output":"3 actors"}}}',
            '{"type":"step_finish","timestamp":6,"sessionID":"ses_42","part":{"id":"p2","type":"step-finish"}}',
            '{"type":"text","timestamp":7,"sessionID":"ses_42","part":{"id":"t2","type":"text","text":"All done."}}',
            '{"type":"step_finish","timestamp":8,"sessionID":"ses_42","part":{"id":"p3","type":"step-finish"}}',
        ]
        parser, _steps, events = self.parse(lines)
        self.assertEqual(parser.session_id, "ses_42")
        self.assertEqual(parser.result, "All done.")
        self.assertEqual(parser.turns, 2)
        self.assertFalse(parser.is_error)
        assistant = [text for kind, text, _extra in events if kind == "assistant"]
        self.assertEqual(assistant, ["Hello world", "All done."])
        thinking = [text for kind, text, _extra in events if kind == "thinking"]
        self.assertEqual(thinking, ["Thinking about it"])
        tool = next((text, extra) for kind, text, extra in events if kind == "tool")
        self.assertIn("ue_get_actors", tool[0])
        self.assertEqual(tool[1]["name"], "pixie_ue_get_actors")
        result = next(extra for kind, _text, extra in events if kind == "tool_result")
        self.assertIs(result.get("error"), False)

    def test_error_event(self):
        parser, _steps, events = self.parse([
            '{"type":"error","sessionID":"s","error":{"name":"ProviderAuthError",'
            '"data":{"message":"Invalid API key"}}}',
        ])
        self.assertTrue(parser.is_error)
        self.assertIn("Invalid API key", parser.error)
        self.assertIn("error", [kind for kind, _text, _extra in events])

    def test_tool_error_is_marked(self):
        _parser, _steps, events = self.parse([
            '{"type":"tool_use","sessionID":"s","part":{"id":"c1","type":"tool","tool":"bash",'
            '"state":{"status":"error","input":{"command":"dir"},"error":"denied"}}}',
        ])
        result = next(extra for kind, _text, extra in events if kind == "tool_result")
        self.assertIs(result.get("error"), True)


class KeepStdin(io.StringIO):
    def close(self):
        self.kept = self.getvalue()


class FakeProc:
    def __init__(self, lines, rc=0):
        self.stdin = KeepStdin()
        self.stdout = iter([line + "\n" for line in lines])
        self.stderr = iter([])
        self.returncode = rc

    def wait(self):
        return self.returncode

    def poll(self):
        return self.returncode


class FakeJob:
    id = 7
    cancel_requested = False

    def __init__(self):
        self.meta, self.progress, self.events = {}, [], []

    def add_progress(self, text):
        self.progress.append(text)

    def add_event(self, kind, text="", **extra):
        self.events.append((kind, text))


class OpencodeRunTaskTest(unittest.TestCase):
    def setUp(self):
        cli_brains._opencode_major_cache.clear()

    def tearDown(self):
        cli_brains._opencode_major_cache.clear()

    def test_run_task_streams_events_and_passes_mcp(self):
        seen = {}

        def popen(cmd, **kw):
            seen.update(cmd=cmd, env=kw["env"])
            seen["proc"] = FakeProc([
                '{"type":"text","sessionID":"ses_42","part":{"id":"t1","type":"text","text":"All "}}',
                '{"type":"text","sessionID":"ses_42","part":{"id":"t1","type":"text","text":"done."}}',
                '{"type":"tool_use","sessionID":"ses_42","part":{"id":"c1","type":"tool","tool":"bash",'
                '"state":{"status":"completed","input":{"command":"dir"},"output":"a.txt"}}}',
                '{"type":"step_finish","sessionID":"ses_42","part":{"id":"p1","type":"step-finish"}}',
            ])
            return seen["proc"]

        job = FakeJob()
        mcp = {"url": "http://127.0.0.1:5/mcp", "token": "tok"}
        ok, text = cli_brains.run_task(job, "opencode", "C:/v2/opencode.exe", "TASK BODY",
                                       {"opencode_model": "openai/gpt-6.2-sol"}, "D:/proj", mcp, popen=popen)
        self.assertTrue(ok, text)
        self.assertEqual(text, "All done.")
        self.assertEqual(job.meta["session_id"], "ses_42")
        self.assertEqual(seen["cmd"][:5], ["C:/v2/opencode.exe", "run", "--format", "json", "--thinking"])
        config = json.loads(seen["env"]["OPENCODE_CONFIG_CONTENT"])
        self.assertEqual(config["mcp"]["servers"]["pixie"]["headers"]["Authorization"], "Bearer tok")
        self.assertIn("<pixie_instructions>", seen["proc"].stdin.kept)
        self.assertIn("TASK BODY", seen["proc"].stdin.kept)
        kinds = [kind for kind, _text in job.events]
        self.assertIn("assistant", kinds)
        self.assertIn("tool", kinds)
        self.assertIn("tool_result", kinds)
        self.assertIn("bash dir", job.progress)

    def test_error_exit_is_reported(self):
        def popen(cmd, **kw):
            return FakeProc(['{"type":"error","sessionID":"s","error":{"name":"AuthError",'
                             '"data":{"message":"401 Unauthorized: not logged in"}}}'], rc=1)

        job = FakeJob()
        ok, text = cli_brains.run_task(job, "opencode", "C:/v2/opencode.exe", "TASK", {}, "", None, popen=popen)
        self.assertFalse(ok)
        self.assertIn("401", text)


class OpencodeSettingsTest(unittest.TestCase):
    def test_model_and_reasoning_options(self):
        self.assertEqual(brain_settings.MODEL_OPTIONS["opencode"][0][0], "")
        self.assertEqual([value for value, _key, _fallback in brain_settings.REASONING_OPTIONS["opencode"]],
                         ["", "minimal", "low", "medium", "high", "max"])
        self.assertEqual(brain_settings.normalize_reasoning("opencode", "max"), "max")
        self.assertEqual(brain_settings.normalize_reasoning("opencode", "xhigh"), "")
        self.assertEqual(brain_settings.opencode_variant({"opencode_reasoning": "low"}), "low")
        self.assertEqual(brain_settings.opencode_variant({}), "")
        for entry in brain_settings.MODEL_OPTIONS["opencode"] + brain_settings.REASONING_OPTIONS["opencode"]:
            for lang in LANGS:
                self.assertTrue(brain_settings.choice_label(entry, lang).strip(), f"{entry} {lang}")


class OpencodeLocalizationTest(unittest.TestCase):
    KEYS = ("cli_setup_step2_desc_opencode", "cli_setup_step2_device_code_label",
            "cli_setup_change_account_btn", "cli_setup_step2_account", "sub_opencode", "cli_settings_btn",
            "brain_model_opencode_default",
            "opencode_model_search", "opencode_model_count", "opencode_model_more", "opencode_model_empty",
            "opencode_model_loading", "opencode_model_failed", "opencode_model_refresh", "opencode_model_updated",
            "opencode_model_available_hint")

    def test_texts_exist_in_eight_languages(self):
        self.assertEqual(set(loc._OPENCODE_MODEL), set(LANGS))
        for key in self.KEYS:
            for lang in LANGS:
                text = loc._(key, lang)
                self.assertTrue(text.strip() and text != key, f"{lang}.{key}")
        english_keys = set(loc._OPENCODE_MODEL["en"])
        for lang in LANGS:
            self.assertEqual(set(loc._OPENCODE_MODEL[lang]), english_keys, f"{lang}: picker texts")
            self.assertEqual(set(loc._CLI_BRAINS[lang]), set(loc._CLI_BRAINS["en"]), f"{lang}: CLI card texts")

    def test_setup_texts_keep_the_english_format_fields(self):
        self.assertEqual(set(loc._CLI_SETUP["en"]), set(loc._CLI_SETUP["ru"]))
        for lang in LANGS:
            self.assertEqual(set(loc._CLI_SETUP[lang]), set(loc._CLI_SETUP["en"]), lang)
        for key in ("cli_setup_step2_desc_opencode", "cli_setup_step2_device_code_label"):
            english = set(re.findall(r"\{(\w+)\}", loc._CLI_SETUP["en"][key]))
            for lang in LANGS:
                self.assertEqual(english, set(re.findall(r"\{(\w+)\}", loc._CLI_SETUP[lang][key])), f"{lang}.{key}")
        self.assertEqual(set(re.findall(r"\{(\w+)\}", loc._CLI_SETUP["en"]["cli_setup_step2_desc_opencode"])),
                         set(), "the OpenCode step text describes the link/code flow without placeholders")
        for key in ("opencode_model_count", "opencode_model_more", "opencode_model_updated"):
            english = set(re.findall(r"\{(\w+)\}", loc._OPENCODE_MODEL["en"][key]))
            self.assertTrue(english, key)
            for lang in LANGS:
                self.assertEqual(english, set(re.findall(r"\{(\w+)\}", loc._OPENCODE_MODEL[lang][key])),
                                 f"{lang}.{key}")

    def test_picker_source_uses_only_known_keys(self):
        source = (AGENT / "opencode_setup.py").read_text(encoding="utf-8")
        keys = set(re.findall(r'"(opencode_model_[\w]+)"', source)) | {"brain_model_opencode_default"}
        self.assertTrue(keys)
        for lang in LANGS:
            missing = sorted(k for k in keys if not str(loc._(k, lang) or "").strip() or loc._(k, lang) == k)
            self.assertEqual(missing, [], f"{lang}: unknown keys in opencode_setup.py")


class OpencodeWiringTest(unittest.TestCase):
    def test_console_composer_and_sidebar_know_opencode(self):
        brain_console._LANG = "en"
        d = object.__new__(brain_console.BrainConsole)
        who = brain_console.BrainConsole._composer_who(d, "opencode", {"opencode_model": "openai/gpt-6.2-sol"})
        self.assertEqual(who, "OpenCode · openai/gpt-6.2-sol")
        self.assertEqual(brain_console.BrainConsole._composer_who(d, "opencode", {}), "OpenCode")
        src = (AGENT / "brain_console.py").read_text(encoding="utf-8")
        self.assertIn('"opencode": "OpenCode"', src)
        self.assertIn('("codex", "gemini", "opencode")', src)

    def test_home_card_and_setup_page_wire_opencode(self):
        shell = (AGENT / "app_shell.py").read_text(encoding="utf-8")
        self.assertIn('"opencode": "OpenCode"', shell)
        self.assertIn("opencode_setup.OpenCodeModelPopup", shell)
        self.assertIn("_on_opencode_model_pick", shell)
        self.assertIn('action = ("cli_settings_btn", self._on_cli_action)', shell,
                      "a connected OpenCode opens its settings page like OpenRouter does")
        self.assertIn('cli = cli_brains.find_cli("opencode", self.data) or ""', shell,
                      "the picker loads the real OpenCode catalog")
        setup = (AGENT / "cli_setup.py").read_text(encoding="utf-8")
        self.assertIn("cli_brains.OpencodeLoginSession", setup)
        self.assertIn("cli_setup_step2_device_code_label", setup)
        self.assertIn('if self._login_prompt and not self._login_busy:', setup,
                      "the code field is shown for any CLI that asks for a code")
        self.assertIn('has_window = self._provider != "opencode"', setup,
                      "the OpenCode page has no console 'open window' button (like OpenRouter)")
        self.assertNotIn("cli_brains.login(", setup, "OpenCode must not open a console window")
        self.assertNotIn("CTkScrollableFrame", setup)

    def test_settings_page_has_change_account_for_opencode(self):
        setup = (AGENT / "cli_setup.py").read_text(encoding="utf-8")
        render = setup[setup.index("    def _render("):setup.index("    def _render_disabled(")]
        self.assertIn('signed_in = code in ("ready", "api_billing") and self._login is None', render,
                      "an active sign-in session replaces the finished card")
        done = setup[setup.index("    def _render_done("):setup.index("    def _open_window(")]
        self.assertIn('self._t("cli_setup_change_account_btn"), "secondary"', done)
        self.assertIn("command=self._start_login", done, "the same hidden sign-in runs again to switch accounts")
        self.assertIn("cli_setup_step2_account", setup, "the connected account is shown on the page")

    def test_opencode_is_the_default_brain(self):
        self.assertEqual(cl.DEFAULTS["heavy_provider"], "opencode")
        self.assertEqual(claude_tools.provider_for({}, {}), "opencode")
        self.assertEqual(claude_tools.provider_for({}, {"heavy_provider": "nonsense"}), "opencode")
        self.assertEqual(brain_console.ProviderStatus().provider, "opencode")
        d = object.__new__(brain_console.BrainConsole)
        d._job = lambda: None
        d._brain_config = lambda: {"heavy_provider": ""}
        self.assertEqual(brain_console.BrainConsole._current_provider(d), "opencode")
        try:
            import app_shell
        except Exception as exc:
            self.skipTest(f"app_shell needs the GUI dependencies: {exc}")
        dash = object.__new__(app_shell.Dashboard)
        dash.data = {}
        self.assertEqual(app_shell.Dashboard._heavy_provider(dash), "opencode")

    def test_ready_card_action_opens_settings_like_openrouter(self):
        try:
            import app_shell
        except Exception as exc:
            self.skipTest(f"app_shell needs the GUI dependencies: {exc}")
        dash = object.__new__(app_shell.Dashboard)
        dash.data = {"heavy_provider": "opencode"}
        dash._cli_states = {}
        dash._lang = "en"
        dash.winfo_exists = lambda: True
        dash.heavy_lamp = types.SimpleNamespace(set_state=lambda _s: None)
        dash._set_heavy_status = lambda *a, **k: None
        layout = []
        dash._layout_heavy_actions = lambda primary: layout.append(primary)
        app_shell.Dashboard._show_cli(dash, cli_brains.CliStatus("ready", cli="opencode.cmd",
                                                                 provider="opencode"))
        self.assertEqual(layout[-1][0], "OpenCode settings")
        self.assertEqual(getattr(layout[-1][1], "__name__", ""), "_on_cli_action")
        dash.data["heavy_provider"] = "codex"
        dash._cli_states = {}
        app_shell.Dashboard._show_cli(dash, cli_brains.CliStatus("ready", cli="codex.cmd", provider="codex"))
        self.assertEqual(getattr(layout[-1][1], "__name__", ""), "_on_cli_open_window",
                         "Codex keeps its console button")

    def test_delegation_uses_opencode(self):
        self.assertEqual(claude_tools.provider_for({}, {"heavy_provider": "opencode"}), "opencode")
        self.assertEqual(claude_tools.provider_for({"provider": "open_code"}, {}), "opencode")
        jm = job_manager.JobManager(resource_locks.LockManager())
        try:
            ready = cli_brains.CliStatus("ready", cli="opencode.cmd", provider="opencode")
            done = threading.Event()

            def runner(job, cli, prompt, cfg, cwd, endpoint, dirs, **kw):
                job.meta["session_id"] = "ses_9"
                done.set()
                return True, "ok"

            res = claude_tools.delegate(
                {"task": "Refactor the inventory component and report the result.", "provider": "opencode",
                 "kind": "analysis"},
                config={}, jobs=jm, context=lambda: {"project_dir": "", "reply_language": "English"},
                runner=runner, status_check=lambda c: ready)
            self.assertIn("OpenCode started background task", res)
            self.assertTrue(done.wait(5))
            res2 = claude_tools.delegate(
                {"task": "Refactor the inventory component and report the result.", "provider": "opencode"},
                config={}, jobs=jm, context=lambda: {"project_dir": ""},
                status_check=lambda c: cli_brains.CliStatus("not_installed", provider="opencode"))
            self.assertIn("OpenCode is not ready", res2)
        finally:
            jm.shutdown()

    def test_system_prompt_status_line_mentions_opencode(self):
        line = claude_tools.brain_status_line({"claude_enabled": False, "openrouter_enabled": False,
                                               "opencode_enabled": False, "codex_enabled": False, "gemini_enabled": False})
        self.assertIn("OpenCode", line)

    def test_console_launch_keeps_the_cmd_script_quoting_intact(self):
        # subprocess would turn ["cmd.exe", "/k", '"C:\\...\\opencode.cmd"'] into cmd.exe /k "\"C:\...\"" and cmd
        # answers '"C:\..."' is not recognized (the bug from the screenshot). open_console passes a raw cmd line.
        seen = []
        opened = cli_brains.open_console(["cmd.exe", "/k", '"C:\\Users\\me\\opencode.cmd"'],
                                         popen=lambda cmd, **kw: seen.append(cmd))
        self.assertTrue(opened)
        self.assertEqual(seen[0], 'cmd.exe /k "C:\\Users\\me\\opencode.cmd"')
        seen.clear()
        cli_brains.open_console(["cmd.exe", "/c", 'echo hi & "C:\\npm\\tool.cmd"'],
                                popen=lambda cmd, **kw: seen.append(cmd))
        self.assertEqual(seen[0], 'cmd.exe /c echo hi & "C:\\npm\\tool.cmd"')

    def test_model_picker_picks_models_and_the_default(self):
        try:
            import opencode_setup
        except Exception as exc:
            self.skipTest(f"needs the GUI dependencies: {exc}")
        picked = []
        popup = object.__new__(opencode_setup.OpenCodeModelPopup)
        popup._closed = True       # close() is a no-op here: the popup is not built
        popup.on_pick = picked.append
        popup.current = ""
        popup._pick("opencode/big-pickle")
        self.assertEqual(picked, ["opencode/big-pickle"])
        popup.current = "opencode/big-pickle"
        popup._pick("opencode/big-pickle")
        self.assertEqual(picked, ["opencode/big-pickle"], "the same model is not saved again")
        popup._pick("")
        self.assertEqual(picked[-1], "", "the default row clears the saved model")


class OpencodeModelCatalogTest(unittest.TestCase):
    REAL_MODELS = ("opencode/big-pickle\r\nopencode/deepseek-v4.1-flash-free\r\n"
                   "openrouter/qwen/qwen3-coder\r\n")

    def setUp(self):
        cli_brains._opencode_models_cache.clear()

    def tearDown(self):
        cli_brains._opencode_models_cache.clear()

    def test_parse_real_cli_output(self):
        self.assertEqual(cli_brains.parse_opencode_models(self.REAL_MODELS),
                         ["opencode/big-pickle", "opencode/deepseek-v4.1-flash-free", "openrouter/qwen/qwen3-coder"])
        with_ansi = "\x1b[32mopencode/big-pickle\x1b[0m\n\nnot a model\n"
        self.assertEqual(cli_brains.parse_opencode_models(with_ansi), ["opencode/big-pickle"])
        self.assertEqual(cli_brains.parse_opencode_models(""), [])

    def test_filter_models(self):
        models = ["opencode/big-pickle", "openai/gpt-6.2-sol", "openrouter/qwen/qwen3-coder"]
        self.assertEqual(cli_brains.filter_opencode_models(models, ""), models)
        self.assertEqual(cli_brains.filter_opencode_models(models, "GPT"), ["openai/gpt-6.2-sol"])
        self.assertEqual(cli_brains.filter_opencode_models(models, "qwen coder"),
                         ["openrouter/qwen/qwen3-coder"])
        self.assertEqual(cli_brains.filter_opencode_models(models, "nothing"), [])

    def test_models_are_fetched_cached_and_refreshed(self):
        calls = []

        def runner(cmd, env, timeout):
            calls.append(cmd)
            return 0, self.REAL_MODELS

        models = cli_brains.opencode_models("opencode.exe", {}, runner=runner)
        self.assertEqual(models[0], "opencode/big-pickle")
        self.assertEqual(calls[0], ["opencode.exe", "models"])
        cli_brains.opencode_models("opencode.exe", {}, runner=runner)
        self.assertEqual(len(calls), 1, "the catalog is cached")
        cli_brains.opencode_models("opencode.exe", {}, use_cache=False, runner=runner)
        self.assertEqual(len(calls), 2, "Refresh list asks the CLI again")
        self.assertEqual(cli_brains.opencode_models("", {}, runner=runner), [])

    def test_failed_fetch_returns_no_models(self):
        self.assertEqual(cli_brains.opencode_models("opencode.exe", {}, runner=lambda c, e, t: (1, "boom")), [])

    def test_setup_page_uses_the_claude_like_session_for_opencode(self):
        try:
            import cli_setup  # noqa: F401
        except Exception as exc:
            self.skipTest(f"needs the GUI dependencies: {exc}")
        src = (AGENT / "cli_setup.py").read_text(encoding="utf-8")
        start = src[src.index("    def _start_login("):src.index("    def _login_event(")]
        self.assertIn("cli_brains.OpencodeLoginSession if self._provider == \"opencode\"", start)
        self.assertIn("cli_brains.CliLoginSession", start)
        render = src[src.index("    def _render_step2("):src.index("    def _render_done(")]
        for marker in ("cli_setup_step2_link_label", "cli_setup_step2_open_btn", "cli_setup_step2_copy_btn",
                       "cli_setup_step2_code_label", "cli_setup_step2_confirm_btn", "cli_setup_step2_waiting",
                       "cli_setup_step2_cancel_btn", "cli_setup_step2_device_code_label"):
            self.assertIn(marker, render, marker)


class OpencodeLoginCommandTest(unittest.TestCase):
    def setUp(self):
        cli_brains._opencode_methods_cache.clear()

    def tearDown(self):
        cli_brains._opencode_methods_cache.clear()

    def test_command_has_target_and_method(self):
        self.assertEqual(cli_brains.opencode_login_command("opencode.exe"),
                         ["opencode.exe", "auth", "login", "opencode"])
        self.assertEqual(cli_brains.opencode_login_command("opencode.exe", "openai", "chatgpt-browser"),
                         ["opencode.exe", "auth", "login", "openai", "--method", "chatgpt-browser"])

    def test_methods_are_read_from_the_real_error_message(self):
        real = ("\x1b[90m|\x1b[39m\n\x1b[31mx\x1b[39m  Authentication method not found: bogus. "
                "Available: device, key\n")
        self.assertEqual(cli_brains.parse_opencode_methods(1, real), ["device", "key"])
        self.assertEqual(cli_brains.parse_opencode_methods(0, "nothing"), [])

    def test_headless_friendly_method_wins(self):
        self.assertEqual(cli_brains.choose_opencode_method(["key", "device"]), "device")
        self.assertEqual(cli_brains.choose_opencode_method(["key", "chatgpt-browser"]), "chatgpt-browser")
        self.assertEqual(cli_brains.choose_opencode_method(["key"]), "key")
        self.assertEqual(cli_brains.choose_opencode_method([]), "")

    def test_discovery_probes_the_cli_and_caches(self):
        calls = []

        def runner(cmd, env, timeout):
            calls.append(cmd)
            return 1, "x  Authentication method not found: pixie-probe. Available: device, key"

        methods = cli_brains.discover_opencode_methods("opencode.exe", "opencode", runner=runner)
        self.assertEqual(methods, ["device", "key"])
        self.assertEqual(calls[0], ["opencode.exe", "auth", "login", "opencode", "--method", "pixie-probe"])
        self.assertEqual(cli_brains.discover_opencode_methods("opencode.exe", "opencode", runner=runner),
                         ["device", "key"])
        self.assertEqual(len(calls), 1, "the probe result is cached")


# Real output of the official opencode 2.6.6 CLI in a pipe (captured from the downloaded binary; ANSI kept).
REAL_DEVICE_OUTPUT = (
    "\x1b[90mT\x1b[39m  Connect an integration\n\x1b[?25l\x1b[90m|\x1b[39m\n"
    "\x1b[35m•\x1b[39m  Starting authorization\x1b[999D\x1b[J"
    "\x1b[35mo\x1b[39m  Starting authorization\x1b[999D\x1b[J"
    "\x1b[35mO\x1b[39m  Starting authorization\x1b[999D\x1b[J"
    "\x1b[35m0\x1b[39m  Starting authorization\x1b[999D\x1b[J"
    "\x1b[32mo\x1b[39m  Authorization started\n\x1b[90m|\x1b[39m\n"
    "\x1b[34m•\x1b[39m  Enter code: BCRM-FZTR\n\x1b[90m|\x1b[39m\n"
    "\x1b[34m•\x1b[39m  https://opencode.ai/console/device?user_code=BCRM-FZTR&client_id=opencode-cli\n"
    "\x1b[90m|\x1b[39m\n\x1b[32mo\x1b[39m  Waiting for authorization...\n"
)
REAL_BROWSER_OUTPUT = (
    "\x1b[90mT\x1b[39m  Connect an integration\n\x1b[90m|\x1b[39m\n"
    "\x1b[32mo\x1b[39m  Authorization started\n\x1b[90m|\x1b[39m\n"
    "\x1b[34m•\x1b[39m  Complete authorization in your browser. This window will close automatically.\n"
    "\x1b[90m|\x1b[39m\n\x1b[34m•\x1b[39m  "
    "https://auth.openai.com/oauth/authorize?response_type=code&client_id=app_TEST&state=abc\n"
    "\x1b[90m|\x1b[39m\n\x1b[32mo\x1b[39m  Waiting for authorization...\n"
)
REAL_NO_METHOD_OUTPUT = (
    "\x1b[90mT\x1b[39m  Connect an integration\n\x1b[90m|\x1b[39m\n"
    "\x1b[31mx\x1b[39m  Pass --method when running without an interactive terminal\n"
    "\x1b[90m|\x1b[39m\n\x1b[90m—\x1b[39m  Failed\n"
)


class CharStream:
    def __init__(self, text):
        self._stream = io.StringIO(text)

    def read(self, n=1):
        return self._stream.read(n)

    def close(self):
        pass


class HangStream:
    def __init__(self, text, release):
        self._stream = io.StringIO(text)
        self._release = release

    def read(self, n=1):
        chunk = self._stream.read(n)
        if chunk:
            return chunk
        self._release.wait(10)
        return ""

    def close(self):
        pass


class FakeLoginProc:
    def __init__(self, text, rc=0, hold=None):
        self.stdin = KeepStdin()
        self.stdout = HangStream(text, hold) if hold is not None else CharStream(text)
        self.stderr = io.StringIO("")
        self.returncode = rc if hold is None else None
        self.pid = 0
        self._hold = hold
        self.killed = False

    def wait(self):
        if self._hold is not None:
            self._hold.wait(10)
            self.returncode = 1
        return self.returncode

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = 1
        if self._hold is not None:
            self._hold.set()


class OpencodeLoginSessionTest(unittest.TestCase):
    def setUp(self):
        cli_brains._opencode_methods_cache.clear()
        cli_brains._opencode_models_cache.clear()

    def tearDown(self):
        cli_brains._opencode_methods_cache.clear()
        cli_brains._opencode_models_cache.clear()

    @staticmethod
    def wait_until(cond, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.02)
        return False

    def session(self, proc, events, verify=None, **kw):
        calls = []
        verify = verify or (lambda: cli_brains.CliStatus("not_logged_in", provider="opencode"))

        def popen(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return proc

        method = kw.pop("method", "device")
        session = cli_brains.OpencodeLoginSession(
            "opencode", "opencode.exe", config={}, on_event=lambda k, t: events.append((k, t)),
            popen=popen, verify=verify, method=method, **kw)
        session.calls = calls
        return session

    def test_device_flow_gives_link_and_code_and_done(self):
        events = []
        proc = FakeLoginProc(REAL_DEVICE_OUTPUT, rc=0)
        ready = cli_brains.CliStatus("ready", cli="opencode.exe", provider="opencode")
        session = self.session(proc, events, verify=lambda: ready, poll_interval=10)
        with mock.patch.object(cli_brains.claude_agent, "_kill", side_effect=lambda p: p.kill()):
            self.assertTrue(session.start())
            self.assertTrue(self.wait_until(lambda: any(k == "done" for k, _ in events)))
        kinds = [k for k, _ in events]
        self.assertIn("link", kinds)
        self.assertEqual(session.link,
                         "https://opencode.ai/console/device?user_code=BCRM-FZTR&client_id=opencode-cli")
        self.assertEqual(session.device_code, "BCRM-FZTR")
        self.assertIn(("device_code", "BCRM-FZTR"), events)
        self.assertNotIn("code", kinds, "the device flow never reads a code from stdin")
        cmd, kwargs = session.calls[0]
        self.assertEqual(cmd, ["opencode.exe", "auth", "login", "opencode", "--method", "device"])
        self.assertEqual(kwargs["creationflags"], cli_brains.CREATE_NO_WINDOW, "no console window opens")
        self.assertEqual(kwargs["stderr"], subprocess.STDOUT)
        self.assertEqual(kwargs["env"].get("COLUMNS"), "1000")

    def test_resign_in_waits_for_a_new_credential(self):
        events = []
        release = threading.Event()
        proc = FakeLoginProc(REAL_DEVICE_OUTPUT, hold=release)
        ready = cli_brains.CliStatus("ready", provider="opencode")
        state = {"fp": "opencode:cred_old"}

        def fingerprint(cli, cfg=None, runner=None):
            return state["fp"]

        with mock.patch.object(cli_brains, "opencode_account_fingerprint", side_effect=fingerprint), \
                mock.patch.object(cli_brains.claude_agent, "_kill", side_effect=lambda p: p.kill()):
            session = cli_brains.OpencodeLoginSession(
                "opencode", "opencode.exe", config={}, on_event=lambda k, t: events.append((k, t)),
                popen=lambda cmd, **kw: proc, verify=lambda: ready, poll_interval=0.05, method="device",
                re_signin=True)
            session.start()
            self.assertTrue(self.wait_until(lambda: any(k == "link" for k, _ in events)))
            time.sleep(0.2)
            self.assertFalse(any(k == "done" for k, _ in events),
                             "the old account still answers ready: the new sign-in must keep waiting")
            state["fp"] = "opencode:cred_new|opencode:cred_old"
            self.assertTrue(self.wait_until(lambda: any(k == "done" for k, _ in events)))
        self.assertEqual(session._baseline, "opencode:cred_old")

    def test_resign_in_accepts_the_cli_success_line_for_the_same_label(self):
        events = []
        ready = cli_brains.CliStatus("ready", provider="opencode")
        proc = FakeLoginProc(REAL_DEVICE_OUTPUT + "\x1b[32mo\x1b[39m  Connected to OpenCode\n", rc=0)
        with mock.patch.object(cli_brains, "opencode_account_fingerprint", return_value="opencode:cred_old"):
            session = cli_brains.OpencodeLoginSession(
                "opencode", "opencode.exe", config={}, on_event=lambda k, t: events.append((k, t)),
                popen=lambda cmd, **kw: proc, verify=lambda: ready, poll_interval=10, method="device",
                re_signin=True)
            with mock.patch.object(cli_brains.claude_agent, "_kill", side_effect=lambda p: p.kill()):
                session.start()
                self.assertTrue(self.wait_until(lambda: any(k == "done" for k, _ in events)))
        self.assertIn("done", [k for k, _ in events])

    def test_sign_in_drops_the_cached_model_catalog(self):
        events = []
        proc = FakeLoginProc(REAL_DEVICE_OUTPUT, rc=0)
        ready = cli_brains.CliStatus("ready", provider="opencode")
        cli_brains._opencode_models_cache["opencode.exe"] = (time.time(), ["opencode/free"])
        session = self.session(proc, events, verify=lambda: ready, poll_interval=10)
        with mock.patch.object(cli_brains.claude_agent, "_kill", side_effect=lambda p: p.kill()):
            session.start()
            self.assertTrue(self.wait_until(lambda: any(k == "done" for k, _ in events)))
        self.assertEqual(cli_brains._opencode_models_cache, {},
                         "another account may expose other models: the picker fetches them again")

    def test_browser_oauth_flow_gives_link_without_a_device_code(self):
        events = []
        proc = FakeLoginProc(REAL_BROWSER_OUTPUT, rc=0)
        ready = cli_brains.CliStatus("ready", provider="opencode")
        session = self.session(proc, events, verify=lambda: ready, poll_interval=10, method="chatgpt-browser")
        with mock.patch.object(cli_brains.claude_agent, "_kill", side_effect=lambda p: p.kill()):
            session.start()
            self.assertTrue(self.wait_until(lambda: any(k == "done" for k, _ in events)))
        self.assertTrue(session.link.startswith("https://auth.openai.com/oauth/authorize?"))
        self.assertEqual(session.device_code, "")
        self.assertNotIn("device_code", [k for k, _ in events])

    def test_poller_confirms_and_stops_the_cli(self):
        events = []
        release = threading.Event()
        proc = FakeLoginProc(REAL_DEVICE_OUTPUT, hold=release)
        state = {"ready": False}
        session = self.session(proc, events, poll_interval=0.05,
                               verify=lambda: cli_brains.CliStatus("ready" if state["ready"] else "not_logged_in",
                                                                   provider="opencode"))
        with mock.patch.object(cli_brains.claude_agent, "_kill", side_effect=lambda p: p.kill()):
            session.start()
            self.assertTrue(self.wait_until(lambda: any(k == "link" for k, _ in events)))
            state["ready"] = True
            self.assertTrue(self.wait_until(lambda: any(k == "done" for k, _ in events)))
        self.assertTrue(proc.killed, "the waiting CLI is stopped once OpenCode confirms the sign-in")

    def test_failure_reports_the_cli_message(self):
        events = []
        proc = FakeLoginProc(REAL_NO_METHOD_OUTPUT, rc=1)
        session = self.session(proc, events, poll_interval=10, method="")
        with mock.patch.object(cli_brains, "discover_opencode_methods", return_value=[]):
            session.start()
            self.assertTrue(self.wait_until(lambda: any(k == "failed" for k, _ in events)))
        text = [t for k, t in events if k == "failed"][-1]
        self.assertIn("Pass --method when running without an interactive terminal", text)
        self.assertEqual(cli_brains.classify_login_error(text), "unknown")

    def test_code_prompt_accepts_a_pasted_code(self):
        events = []
        release = threading.Event()
        text = ("\x1b[34m•\x1b[39m  Complete authorization in your browser.\n"
                "\x1b[34m•\x1b[39m  If the browser can't reach this machine, "
                "paste the URL it was redirected to\n")
        proc = FakeLoginProc(text, hold=release)
        session = self.session(proc, events, poll_interval=10)
        with mock.patch.object(cli_brains.claude_agent, "_kill", side_effect=lambda p: p.kill()):
            session.start()
            self.assertTrue(self.wait_until(lambda: any(k == "code" for k, _ in events)))
            self.assertTrue(session.submit_code("http://localhost:1455/auth/callback?code=abc"))
            self.assertIn("code=abc", proc.stdin.getvalue())
            session.cancel()
            self.assertTrue(self.wait_until(lambda: any(k == "closed" for k, _ in events)))

    def test_timeout(self):
        events = []
        release = threading.Event()
        proc = FakeLoginProc(REAL_DEVICE_OUTPUT, hold=release)
        session = self.session(proc, events, poll_interval=10, timeout=0.3)
        with mock.patch.object(cli_brains.claude_agent, "_kill", side_effect=lambda p: p.kill()):
            session.start()
            self.assertTrue(self.wait_until(lambda: any(k == "failed" for k, _ in events)))
        self.assertIn(("failed", "timeout"), events)

    def test_start_failure(self):
        events = []

        def broken(cmd, **kwargs):
            raise OSError("no exe")

        session = cli_brains.OpencodeLoginSession(
            "opencode", "x.exe", config={}, on_event=lambda k, t: events.append((k, t)),
            popen=broken, verify=lambda: None, method="device")
        self.assertTrue(session.start())
        self.assertTrue(self.wait_until(lambda: ("failed", "start") in events))

    def test_session_picks_the_method_by_itself(self):
        events = []
        seen = {}

        def popen(cmd, **kwargs):
            seen["cmd"] = cmd
            return FakeLoginProc(REAL_DEVICE_OUTPUT, rc=0)

        ready = cli_brains.CliStatus("ready", provider="opencode")
        with mock.patch.object(cli_brains, "discover_opencode_methods", return_value=["key", "device"]), \
                mock.patch.object(cli_brains.claude_agent, "_kill", side_effect=lambda p: p.kill()):
            session = cli_brains.OpencodeLoginSession(
                "opencode", "opencode.exe", config={}, on_event=lambda k, t: events.append((k, t)),
                popen=popen, verify=lambda: ready, poll_interval=10, method="")
            session.start()
            self.assertTrue(self.wait_until(lambda: any(k == "done" for k, _ in events)))
        self.assertEqual(seen["cmd"], ["opencode.exe", "auth", "login", "opencode", "--method", "device"])


if __name__ == "__main__":
    unittest.main()
