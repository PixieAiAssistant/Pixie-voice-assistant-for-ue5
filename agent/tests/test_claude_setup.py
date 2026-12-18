"""Tests for the console-free Claude set-up: hidden installer stages, the sign-in session, the page texts."""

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

import claude_agent as ca
import localization as loc

FAKE_LOGIN = str(Path(__file__).with_name("fake_claude_login.py"))


def fake_login_popen(cmd, **kw):
    """Runs fake_claude_login.py with the arguments the session built (cmd[0] is the CLI path)."""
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


class ParseInstallLineTest(unittest.TestCase):
    def test_stages(self):
        self.assertEqual(ca.parse_install_line("PIXIE:check\n"), ("checking", ""))
        self.assertEqual(ca.parse_install_line("PIXIE:version:2.1.348"), ("downloading", "2.1.348"))
        self.assertEqual(ca.parse_install_line("Setting up Claude Code..."), ("installing", ""))
        self.assertEqual(ca.parse_install_line("PIXIE:done:C:\\Users\\u\\.local\\bin\\claude.exe"),
                         ("done", "C:\\Users\\u\\.local\\bin\\claude.exe"))
        self.assertEqual(ca.parse_install_line("PIXIE:error:region"), ("error", "region|"))
        self.assertEqual(ca.parse_install_line("PIXIE:error:network:The remote name could not be resolved"),
                         ("error", "network|The remote name could not be resolved"))
        self.assertEqual(ca.parse_install_line("PIXIE:error:"), ("error", "install|"))
        self.assertEqual(ca.parse_install_line(""), ("", ""))
        stage, detail = ca.parse_install_line("other output " + "x" * 400)
        self.assertEqual((stage, len(detail)), ("log", 200))


class InstallCliTest(unittest.TestCase):
    def setUp(self):
        self.cli = _boot.tmpdir("cli") / "claude.exe"
        self.cli.write_bytes(b"")
        self.config = {"claude_cli_path": str(self.cli)}
        self.calls = []

    def run_install(self, lines, rc=0, hold=False, **kw):
        proc = FakeProc(lines, rc=rc, hold=hold)

        def popen(cmd, **kwargs):
            self.calls.append((cmd, kwargs))
            return proc

        events = []
        state = ca.install_cli(on_event=lambda stage, detail: events.append((stage, detail)),
                               config=self.config, popen=popen, **kw)
        return state, events, proc

    def test_hidden_success_reports_every_stage(self):
        state, events, _proc = self.run_install(
            ["PIXIE:check", "PIXIE:version:2.1.348", "Setting up Claude Code...", "",
             "PIXIE:done:C:\\Users\\u\\.local\\bin\\claude.exe"])
        self.assertTrue(state.ok)
        self.assertEqual((state.version, state.cli), ("2.1.348", str(self.cli)))
        self.assertEqual(events, [("checking", ""), ("downloading", "2.1.348"), ("installing", ""),
                                  ("done", str(self.cli))])
        _cmd, kwargs = self.calls[0]
        self.assertEqual(kwargs.get("creationflags"), ca.CREATE_NO_WINDOW, "no console window may open")
        self.assertEqual(kwargs.get("stderr"), subprocess.STDOUT)
        self.assertEqual(kwargs.get("stdin"), subprocess.DEVNULL)

    def test_download_progress_is_reported_in_bytes(self):
        download = Path(_boot.TMP_ROOT) / "claude-2.1.348-win32-x64.exe"
        download.write_bytes(b"x" * 1000)
        state, events, _proc = self.run_install(
            ["PIXIE:check", "PIXIE:size:1000", f"PIXIE:file:{download}", "PIXIE:version:2.1.348",
             "Setting up Claude Code...", "PIXIE:done:C:\\Users\\u\\.local\\bin\\claude.exe"])
        self.assertTrue(state.ok)
        self.assertEqual(ca.parse_install_line("PIXIE:size:316988064"), ("size", "316988064"))
        progress = [detail for stage, detail in events if stage == "progress"]
        self.assertTrue(progress, events)
        self.assertEqual(progress[-1], "1000|1000")
        self.assertNotIn(("log", ""), events)

    def test_install_script_reports_the_download_size(self):
        self.assertIn("PIXIE:size:", ca.INSTALL_SCRIPT)
        self.assertIn("PIXIE:file:", ca.INSTALL_SCRIPT)
        self.assertLess(ca.INSTALL_SCRIPT.index("PIXIE:file:"), ca.INSTALL_SCRIPT.index("'PIXIE:version:'"),
                        "the size and the file must be known before the download starts")

    def test_region_and_network_errors_are_told_apart(self):
        state, events, _proc = self.run_install(["PIXIE:check", "PIXIE:error:region"], rc=1)
        self.assertFalse(state.ok)
        self.assertEqual(state.code, "region")
        self.assertEqual(events[-1], ("error", "region"))
        state, events, _proc = self.run_install(["PIXIE:check", "PIXIE:error:network:DNS failed"], rc=1)
        self.assertEqual((state.code, state.detail), ("network", "DNS failed"))
        self.assertEqual(events[-1], ("error", "network"))

    def test_silent_failure_keeps_the_log_tail(self):
        state, events, _proc = self.run_install(["Claude Code does not support 32-bit Windows.", "exit"], rc=1)
        self.assertFalse(state.ok)
        self.assertEqual(state.code, "install")
        self.assertIn("32-bit Windows", state.detail)
        self.assertEqual(events[-1], ("error", "install"))

    def test_timeout_stops_the_installer(self):
        started = time.time()
        with mock.patch("job_manager.kill_tree", side_effect=lambda proc: proc.kill()):
            state, events, _proc = self.run_install(["PIXIE:check"], hold=True, timeout=0.4)
        self.assertEqual(state.code, "timeout")
        self.assertLess(time.time() - started, 10)
        self.assertEqual(events[-1], ("error", "timeout"))

    def test_cancel_stops_the_installer(self):
        cancel = threading.Event()
        proc = FakeProc(["PIXIE:check"], hold=True)

        def popen(cmd, **kwargs):
            threading.Timer(0.3, cancel.set).start()
            return proc

        events = []
        with mock.patch("job_manager.kill_tree", side_effect=lambda p: p.kill()):
            state = ca.install_cli(on_event=lambda s, d: events.append((s, d)), config=self.config,
                                   cancel=cancel, popen=popen)
        self.assertEqual(state.code, "cancelled")
        self.assertEqual(events, [("checking", "")])

    def test_start_failure(self):
        def broken(cmd, **kwargs):
            raise FileNotFoundError("no powershell")

        events = []
        state = ca.install_cli(on_event=lambda s, d: events.append((s, d)), config=self.config, popen=broken)
        self.assertEqual(state.code, "start")
        self.assertEqual(events, [("error", "start")])


class LoginSessionTest(unittest.TestCase):
    """The sign-in runs without a console: the link and the code go through the page (fake CLI here)."""

    def setUp(self):
        self.state = _boot.tmpdir("login") / "state.json"
        self.state.write_text(json.dumps({"loggedIn": False, "authMethod": "none"}), encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {"FAKE_CLAUDE_STATE": str(self.state)})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def session(self, events, **kw):
        def verify():
            data = json.loads(self.state.read_text(encoding="utf-8"))
            return ca.ClaudeStatus("ready" if data.get("loggedIn") else "not_logged_in")

        return ca.LoginSession("claude", config={}, on_event=lambda k, t: events.append((k, t)),
                               popen=fake_login_popen, verify=verify, **kw)

    def wait_for(self, events, kind, timeout=25):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if any(k == kind for k, _ in events):
                return True
            time.sleep(0.05)
        return False

    def test_link_code_and_success(self):
        events = []
        session = self.session(events)
        self.assertTrue(session.start())
        self.assertTrue(self.wait_for(events, "code"))
        self.assertEqual(session.link, "https://claude.ai/oauth/authorize?z-FAKE-LINK-TOKEN")
        self.assertEqual([k for k, _ in events[:2]], ["link", "code"])
        self.assertTrue(session.submit_code("GOOD-CODE"))
        self.assertTrue(self.wait_for(events, "done"))
        self.assertEqual(events[-1], ("done", "ready"))

    def test_bad_code_is_classified(self):
        events = []
        session = self.session(events)
        session.start()
        self.assertTrue(self.wait_for(events, "code"))
        self.assertTrue(session.submit_code("WRONG"))
        self.assertTrue(self.wait_for(events, "failed"))
        text = [t for k, t in events if k == "failed"][-1]
        self.assertIn("code wasn't accepted", text)
        self.assertEqual(ca.classify_login_error(text), "bad_code")
        self.assertTrue(ca.clean_login_message(text).startswith("That code wasn't accepted"))
        self.assertFalse(session.running)

    def test_waits_for_the_code_and_can_be_cancelled(self):
        events = []
        session = self.session(events)
        session.start()
        self.assertTrue(self.wait_for(events, "code"))
        self.assertTrue(session.running)
        session.cancel()
        self.assertTrue(self.wait_for(events, "closed"))
        self.assertFalse(session.running)

    def test_timeout(self):
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_MODE": "hang"}):
            events = []
            session = self.session(events, timeout=0.8)
            session.start()
            self.assertTrue(self.wait_for(events, "failed"))
            self.assertEqual(events[-1], ("failed", "timeout"))

    def test_region_refusal(self):
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_MODE": "region"}):
            events = []
            session = self.session(events)
            session.start()
            self.assertTrue(self.wait_for(events, "failed"))
            self.assertEqual(events[-1], ("failed", "Claude Code is not available in your country."))
            self.assertEqual(ca.classify_login_error(events[-1][1]), "region")

    def test_start_failure(self):
        def broken(cmd, **kwargs):
            raise FileNotFoundError("no claude")

        events = []
        session = ca.LoginSession("claude", config={}, on_event=lambda k, t: events.append((k, t)), popen=broken)
        self.assertFalse(session.start())
        self.assertEqual(events, [("failed", "start")])

    def test_submit_needs_a_running_session_and_a_code(self):
        events = []
        session = self.session(events)
        self.assertFalse(session.submit_code("ANY-CODE"))
        session.start()
        self.assertTrue(self.wait_for(events, "code"))
        self.assertFalse(session.submit_code("   "))
        session.cancel()
        self.assertTrue(self.wait_for(events, "closed"))


class OpenWindowTest(unittest.TestCase):
    """The interactive Claude Code window for the user: new console, project folder, scrubbed environment."""

    def setUp(self):
        self.cli = _boot.tmpdir("cli") / "claude.exe"
        self.cli.write_bytes(b"")

    def test_project_dir(self):
        folder = _boot.tmpdir("proj")
        self.assertEqual(ca.project_dir({"ue_project_path": str(folder)}), str(folder))
        uproject = folder / "MyGame.uproject"
        uproject.write_text("{}", encoding="utf-8")
        self.assertEqual(ca.project_dir({"ue_project_path": str(uproject)}), str(folder))
        self.assertEqual(ca.project_dir({"ue_project_path": ""}), "")
        self.assertEqual(ca.project_dir({"ue_project_path": "Z:/no/such/path/anywhere"}), "")

    def test_opens_a_new_console_in_the_project(self):
        folder = _boot.tmpdir("proj2")
        calls = []

        def popen(cmd, **kwargs):
            calls.append((cmd, kwargs))

        # Hermetic: a developer's real pixie_mcp_console.json next to the agent must not leak into the command.
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "AIzaSECRET", "ANTHROPIC_API_KEY": "sk-live"}), \
                mock.patch.object(ca, "console_mcp_path", return_value=folder / "no_console_mcp.json"):
            ok = ca.open_claude_window({"claude_cli_path": str(self.cli), "ue_project_path": str(folder)},
                                       popen=popen)
        self.assertTrue(ok)
        cmd, kwargs = calls[0]
        self.assertEqual(cmd, [str(self.cli)], "the plain interactive CLI, no print mode")
        self.assertEqual(kwargs.get("cwd"), str(folder))
        self.assertNotIn("GEMINI_API_KEY", kwargs["env"])
        self.assertNotIn("ANTHROPIC_API_KEY", kwargs["env"], "subscription mode: the window must not bill per token")
        if os.name == "nt":
            self.assertTrue(kwargs.get("creationflags") & subprocess.CREATE_NEW_CONSOLE, "a visible window is requested")

    def test_without_cli_or_with_broken_popen(self):
        with mock.patch.object(ca, "find_cli", return_value=None):
            self.assertFalse(ca.open_claude_window({}, popen=lambda *a, **k: self.fail("must not spawn")))

        def broken(cmd, **kwargs):
            raise OSError("no window")

        self.assertFalse(ca.open_claude_window({"claude_cli_path": str(self.cli)}, popen=broken))


class LoginErrorTextTest(unittest.TestCase):
    def test_classify(self):
        real = ("Couldn't log in: That code wasn't accepted. It may be incomplete, expired, already used, "
                "or from an earlier sign-in attempt. Sign in again to get a new code.")
        self.assertEqual(ca.classify_login_error(real), "bad_code")
        self.assertEqual(ca.classify_login_error("Claude Code is not available in your country"), "region")
        self.assertEqual(ca.classify_login_error("getaddrinfo ENOTFOUND claude.ai"), "network")
        self.assertEqual(ca.classify_login_error("something odd happened"), "unknown")
        self.assertEqual(ca.classify_login_error(""), "unknown")

    def test_clean_message(self):
        self.assertEqual(ca.clean_login_message("Couldn't log in: That code wasn't accepted. Sign in again."),
                         "That code wasn't accepted. Sign in again.")
        self.assertEqual(ca.clean_login_message("Error: boom"), "boom")
        self.assertEqual(ca.clean_login_message("plain text"), "plain text")
        self.assertEqual(len(ca.clean_login_message("x" * 500)), 300)


class SetupTextsTest(unittest.TestCase):
    """Every text of the page exists in all UI languages and keeps the format fields of the English one."""

    def test_all_languages(self):
        en = loc._CLAUDE_SETUP["en"]
        self.assertTrue(en)
        for lang in ("en", "ru", "uk", "es", "zh", "hi", "fr", "de"):
            texts = loc._CLAUDE_SETUP.get(lang) or {}
            self.assertTrue(texts, f"no claude_setup texts for {lang}")
            for key, english in en.items():
                self.assertTrue(str(texts.get(key, "")).strip(), f"{lang}.{key} is missing")
                self.assertEqual(set(re.findall(r"\{(\w+)\}", english)),
                                 set(re.findall(r"\{(\w+)\}", texts[key])),
                                 f"{lang}.{key}: format fields differ from English")
                self.assertEqual(loc.UI_LOCALIZATION[lang][key], texts[key], f"{lang}.{key} is not merged")
        self.assertNotIn("claude_waiting_console", loc.UI_LOCALIZATION["en"],
                         "the console hint is gone: nothing opens in PowerShell any more")

    def test_page_keys_exist(self):
        source = (Path(__file__).resolve().parent.parent / "claude_setup.py").read_text(encoding="utf-8")
        keys = set(re.findall(r'"(claude_setup_[\w]+)"', source))
        self.assertTrue(keys)
        self.assertEqual(sorted(k for k in keys if k not in loc._CLAUDE_SETUP["en"]), [])


class ClaudeCardTextsTest(unittest.TestCase):
    """The home card texts exist in all UI languages and do not tell the user that signing in spends limits."""

    LANGS = ("en", "ru", "uk", "es", "zh", "hi", "fr", "de")
    OLD_PHRASES = {
        "en": "to use its limits",
        "ru": "чтобы тратились",
        "uk": "щоб витрачалися",
        "es": "para usar sus límites",
        "zh": "以使用订阅额度",
        "hi": "उसकी सीमाएँ इस्तेमाल करने के लिए",
        "fr": "pour utiliser ses limites",
        "de": "um dessen Limits zu nutzen",
    }
    REASSURANCE = {
        "en": "Pixie takes the routine on herself and saves your subscription limits — Claude is called only for complex tasks",
        "ru": "Pixie берёт рутину на себя и бережёт лимиты подписки — Claude вызывается только для сложных задач",
        "uk": "Pixie бере рутину на себе й береже ліміти підписки — Claude викликається лише для складних задач",
        "es": "Pixie asume la rutina y cuida los límites de tu suscripción — Claude se usa solo para tareas complejas",
        "zh": "Pixie 自己处理日常琐事并节省订阅额度——只有复杂任务才会交给 Claude",
        "hi": "Pixie रूटीन काम खुद करती है और सदस्यता की सीमाएँ बचाती है — Claude सिर्फ़ जटिल कामों के लिए बुलाया जाता है",
        "fr": "Pixie prend la routine à son compte et ménage les limites de votre abonnement — Claude n'est appelé que pour les tâches complexes",
        "de": "Pixie übernimmt die Routine selbst und schont die Limits deines Abos — Claude wird nur für komplexe Aufgaben aufgerufen",
    }

    def test_all_languages(self):
        en = loc._AUTO_AND_CLAUDE["en"]
        for lang in self.LANGS:
            texts = loc._AUTO_AND_CLAUDE.get(lang) or {}
            self.assertTrue(texts, f"no Claude card texts for {lang}")
            for key, english in en.items():
                self.assertTrue(str(texts.get(key, "")).strip(), f"{lang}.{key} is missing")
                self.assertEqual(set(re.findall(r"\{(\w+)\}", english)),
                                 set(re.findall(r"\{(\w+)\}", texts[key])),
                                 f"{lang}.{key}: format fields differ from English")
                self.assertEqual(loc.UI_LOCALIZATION[lang][key], texts[key], f"{lang}.{key} is not merged")

    def test_no_spend_your_limits_wording(self):
        for lang in self.LANGS:
            text = loc._("claude_status_not_logged_in", lang)
            self.assertNotIn(self.OLD_PHRASES[lang], text, f"{lang}: the old wording is back")
            self.assertIn(self.REASSURANCE[lang], text, f"{lang}: the reassurance is missing")

    def test_reassurance_on_the_card(self):
        for lang in self.LANGS:
            for key in ("claude_status_ready", "claude_status_not_installed"):
                self.assertIn(self.REASSURANCE[lang], loc._(key, lang), f"{lang}.{key}")

