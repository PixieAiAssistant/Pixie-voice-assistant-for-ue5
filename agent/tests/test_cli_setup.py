"""Tests for the console-free Codex / Gemini CLI set-up: hidden installer, sign-in session, texts."""

import _boot

import json
import os
import re
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import cli_brains
import localization as loc

FAKE_LOGIN = str(Path(__file__).with_name("fake_cli_login.py"))


def fake_cli_popen(cmd, **kw):
    """Runs fake_cli_login.py with the arguments the session built (cmd[0] is the CLI path)."""
    return subprocess.Popen([sys.executable, FAKE_LOGIN, *cmd[1:]], **kw)


class FakeProc:
    """A stand-in for subprocess.Popen: yields the given output lines; kill() ends the stream."""

    def __init__(self, lines, rc=0, hold=False):
        self._lines = list(lines)
        self._rc = rc
        self._hold = hold
        self._killed = threading.Event()
        self.returncode = None
        self.pid = 0
        self.stdout = self._stream()

    def _stream(self):
        for line in self._lines:
            yield line + "\n"
        if self._hold:
            self._killed.wait(15)
            self.returncode = 1
        else:
            self.returncode = self._rc

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = self._rc
        return self.returncode

    def poll(self):
        return self.returncode

    def kill(self):
        self._killed.set()
        self.returncode = 1


class InstallCliTest(unittest.TestCase):
    def run_install(self, lines, rc=0, hold=False, provider="codex", **kw):
        proc = FakeProc(lines, rc=rc, hold=hold)
        calls = []

        def popen(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return proc

        events = []
        with mock.patch.object(cli_brains, "find_cli", side_effect=[None, f"C:/npm/{provider}.cmd"]), \
                mock.patch.object(cli_brains, "find_npm", return_value="C:/node/npm.cmd"):
            state = cli_brains.install_cli(provider, on_event=lambda s, d: events.append((s, d)),
                                           popen=popen, **kw)
        return state, events, proc, calls

    def test_hidden_npm_install_reports_stages(self):
        state, events, _proc, calls = self.run_install(["added 3 packages in 2s"])
        self.assertTrue(state.ok)
        self.assertEqual(state.cli, "C:/npm/codex.cmd")
        self.assertEqual(events[0], ("checking", ""))
        self.assertEqual(events[1], ("installing", "@openai/codex"))
        self.assertEqual(events[-1], ("done", "C:/npm/codex.cmd"))
        cmd, kwargs = calls[0]
        self.assertIn("C:/node/npm.cmd", cmd)
        self.assertIn("@openai/codex", cmd)
        self.assertEqual(kwargs.get("creationflags"), cli_brains.CREATE_NO_WINDOW, "no console window may open")
        self.assertEqual(kwargs.get("stdin"), subprocess.DEVNULL)
        self.assertEqual(kwargs.get("stderr"), subprocess.STDOUT)

    def test_gemini_package(self):
        _state, _events, _proc, calls = self.run_install([], provider="gemini")
        self.assertIn("@google/gemini-cli", calls[0][0])

    def test_missing_npm_installs_node_first(self):
        events = []
        node_calls = []

        def fake_node(on_event, cancel, deadline):
            node_calls.append(True)
            on_event("downloading_node", "22.1.0")
            on_event("extracting_node")
            return "C:/user/Programs/nodejs/npm.cmd"

        proc = FakeProc(["added 1 package"])
        calls = []

        def popen(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return proc

        with mock.patch.object(cli_brains, "find_cli", side_effect=[None, "C:/npm/codex.cmd"]), \
                mock.patch.object(cli_brains, "find_npm", return_value=None), \
                mock.patch.object(cli_brains, "install_node", side_effect=fake_node):
            state = cli_brains.install_cli("codex", on_event=lambda s, d: events.append((s, d)), popen=popen)
        self.assertTrue(state.ok)
        self.assertEqual(node_calls, [True])
        self.assertIn(("downloading_node", "22.1.0"), events)
        self.assertIn(("extracting_node", ""), events)
        self.assertEqual(calls[0][0][0], "C:/user/Programs/nodejs/npm.cmd")

    def test_node_failure_is_reported(self):
        events = []
        with mock.patch.object(cli_brains, "find_cli", return_value=None), \
                mock.patch.object(cli_brains, "find_npm", return_value=None), \
                mock.patch.object(cli_brains, "install_node",
                                  side_effect=cli_brains._InstallError("network", "offline")):
            state = cli_brains.install_cli("codex", on_event=lambda s, d: events.append((s, d)))
        self.assertEqual(state.code, "network")
        self.assertEqual(events[-1], ("error", "network"))

    def test_existing_cli_needs_no_install(self):
        events = []
        with mock.patch.object(cli_brains, "find_cli", return_value="C:/npm/codex.cmd"):
            state = cli_brains.install_cli("codex", on_event=lambda s, d: events.append((s, d)),
                                           popen=lambda *a, **k: self.fail("must not spawn"))
        self.assertTrue(state.ok)
        self.assertEqual(events, [("checking", ""), ("done", "C:/npm/codex.cmd")])

    def test_network_error_is_classified(self):
        state, events, _proc, _calls = self.run_install(["npm ERR! code ENOTFOUND"], rc=1)
        self.assertEqual(state.code, "network")
        self.assertIn("ENOTFOUND", state.detail)
        self.assertEqual(events[-1], ("error", "network"))

    def test_cancel_stops_the_install(self):
        cancel = threading.Event()
        proc = FakeProc(["adding packages"], hold=True)

        def popen(cmd, **kwargs):
            threading.Timer(0.3, cancel.set).start()
            return proc

        with mock.patch.object(cli_brains, "find_cli", side_effect=[None, None]), \
                mock.patch.object(cli_brains, "find_npm", return_value="C:/node/npm.cmd"), \
                mock.patch("claude_agent._kill", side_effect=lambda p: p.kill()):
            state = cli_brains.install_cli("codex", cancel=cancel, popen=popen)
        self.assertEqual(state.code, "cancelled")

    def test_timeout_stops_the_install(self):
        proc = FakeProc(["adding packages"], hold=True)
        with mock.patch.object(cli_brains, "find_cli", side_effect=[None, None]), \
                mock.patch.object(cli_brains, "find_npm", return_value="C:/node/npm.cmd"), \
                mock.patch("claude_agent._kill", side_effect=lambda p: p.kill()):
            state = cli_brains.install_cli("codex", timeout=0.5, popen=lambda cmd, **k: proc)
        self.assertEqual(state.code, "timeout")

    def test_start_failure(self):
        def broken(cmd, **kwargs):
            raise FileNotFoundError("no npm")

        with mock.patch.object(cli_brains, "find_cli", return_value=None), \
                mock.patch.object(cli_brains, "find_npm", return_value="C:/node/npm.cmd"):
            state = cli_brains.install_cli("codex", popen=broken)
        self.assertEqual(state.code, "start")


class CliLoginSessionTest(unittest.TestCase):
    """The sign-in runs without a console: the link (and Gemini's code) go through the setup page."""

    def setUp(self):
        self.state = _boot.tmpdir("cli_login") / "state.json"
        self.state.write_text(json.dumps({"loggedIn": False, "method": ""}), encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {"FAKE_CLI_STATE": str(self.state)})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def status(self, provider):
        data = json.loads(self.state.read_text(encoding="utf-8"))
        if data.get("loggedIn"):
            code = "ready" if data.get("method") in ("chatgpt", "google") else "api_billing"
            return cli_brains.CliStatus(code, provider=provider)
        return cli_brains.CliStatus("not_logged_in", provider=provider)

    def session(self, provider, events, **kw):
        return cli_brains.CliLoginSession(provider, provider + ".cmd", config={},
                                          on_event=lambda k, t: events.append((k, t)),
                                          popen=fake_cli_popen, verify=lambda: self.status(provider),
                                          poll_interval=0.1, **kw)

    def wait_for(self, events, kind, timeout=25):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if any(k == kind for k, _ in events):
                return True
            time.sleep(0.05)
        return False

    def test_codex_link_and_success(self):
        events = []
        session = self.session("codex", events, timeout=15)
        self.assertTrue(session.start())
        self.assertTrue(self.wait_for(events, "done"))
        self.assertEqual(session.link, "https://auth.openai.com/fake-link")
        self.assertEqual([k for k, _ in events if k in ("link", "done")], ["link", "done"])

    def test_gemini_code_and_success(self):
        events = []
        session = self.session("gemini", events, timeout=15)
        self.assertTrue(session.start())
        self.assertTrue(self.wait_for(events, "code"))
        self.assertEqual(session.link, "https://accounts.google.com/o/oauth2/v2/auth?x-FAKE-TOKEN")
        self.assertTrue(session.submit_code("GOOD-CODE"))
        self.assertTrue(self.wait_for(events, "done"))
        self.assertEqual(events[-1], ("done", "ready"))

    def test_gemini_bad_code_is_reported_and_can_be_cancelled(self):
        events = []
        session = self.session("gemini", events, timeout=15)
        session.start()
        self.assertTrue(self.wait_for(events, "code"))
        self.assertTrue(session.submit_code("WRONG"))
        self.assertTrue(self.wait_for(events, "code_failed"))
        self.assertTrue(self.wait_for(events, "code", timeout=5), "the CLI asks again after a bad code")
        session.cancel()
        self.assertTrue(self.wait_for(events, "closed"))

    def test_timeout(self):
        with mock.patch.dict(os.environ, {"FAKE_CLI_MODE": "hang"}):
            events = []
            session = self.session("gemini", events, timeout=0.6)
            session.start()
            self.assertTrue(self.wait_for(events, "failed"))
            self.assertEqual(events[-1], ("failed", "timeout"))

    def test_start_failure(self):
        def broken(cmd, **kwargs):
            raise FileNotFoundError("no cli")

        events = []
        session = cli_brains.CliLoginSession("codex", "codex.cmd", config={},
                                             on_event=lambda k, t: events.append((k, t)), popen=broken)
        self.assertFalse(session.start())
        self.assertEqual(events, [("failed", "start")])

    def test_prepare_gemini_settings_keeps_other_keys(self):
        home = _boot.tmpdir("gemini_home")
        gdir = home / ".gemini"
        gdir.mkdir()
        (gdir / "settings.json").write_text(
            json.dumps({"theme": "dark", "security": {"folderTrust": {"enabled": False}}}), encoding="utf-8")
        with mock.patch.object(cli_brains, "_home", return_value=home):
            cli_brains.prepare_gemini_login_settings()
            data = json.loads((gdir / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(data["theme"], "dark")
            self.assertFalse(data["security"]["folderTrust"]["enabled"])
            self.assertEqual(data["security"]["auth"]["selectedType"], "oauth-personal")
            (gdir / "oauth_creds.json").write_text("{}", encoding="utf-8")
            self.assertEqual(cli_brains.gemini_login_state(), (True, "google"))

    def test_classify_login_error(self):
        self.assertEqual(cli_brains.classify_login_error(
            "Failed to authenticate with authorization code: invalid"), "bad_code")
        self.assertEqual(cli_brains.classify_login_error("getaddrinfo ENOTFOUND"), "network")
        self.assertEqual(cli_brains.classify_login_error("odd"), "unknown")


class SetupTextsTest(unittest.TestCase):
    """Every text of the page exists in all UI languages and keeps the format fields of the English one."""

    LANGS = ("en", "ru", "uk", "es", "zh", "hi", "fr", "de")

    def test_all_languages(self):
        en = loc._CLI_SETUP["en"]
        self.assertTrue(en)
        self.assertIn("cli_setup_step2_desc_codex", en)
        self.assertIn("cli_setup_step2_desc_gemini", en)
        for lang in self.LANGS:
            texts = loc._CLI_SETUP.get(lang) or {}
            self.assertTrue(texts, f"no cli_setup texts for {lang}")
            self.assertEqual(set(texts), set(en), f"{lang}: missing or extra setup texts")
            for key, english in en.items():
                self.assertTrue(str(texts.get(key, "")).strip(), f"{lang}.{key} is missing")
                self.assertEqual(set(re.findall(r"\{(\w+)\}", english)),
                                 set(re.findall(r"\{(\w+)\}", texts[key])),
                                 f"{lang}.{key}: format fields differ from English")
                self.assertEqual(loc.UI_LOCALIZATION[lang][key], texts[key], f"{lang}.{key} is not merged")

    def test_page_keys_exist_and_page_has_no_scroll(self):
        source = (Path(__file__).resolve().parent.parent / "cli_setup.py").read_text(encoding="utf-8")
        keys = set(re.findall(r'"(cli_setup_[\w]+)"', source))
        self.assertTrue(keys)
        self.assertEqual(sorted(k for k in keys if k not in loc._CLI_SETUP["en"]), [])
        self.assertNotIn("CTkScrollableFrame", source, "the setup page must fit the window without scrolling")

    def test_home_card_opens_the_setup_page(self):
        shell = (Path(__file__).resolve().parent.parent / "app_shell.py").read_text(encoding="utf-8")
        self.assertIn("cli_setup.CliSetupPage", shell)
        self.assertIn("_open_cli_setup", shell)
        self.assertNotIn("nodejs.org/en/download", shell, "the install must not send the user to a download page")
        self.assertNotIn("cli_brains.install(", shell)


if __name__ == "__main__":
    unittest.main()


