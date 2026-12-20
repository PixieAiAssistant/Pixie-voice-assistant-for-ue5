"""The second-brain window (1.4): job transcripts and inboxes, talking to a running or finished task,
Claude's stream-json follow-ups and interactive window, OpenRouter's inbox/history/new tools, config migration."""

import _boot

import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import audio_control
import claude_agent as ca
import claude_tools as ct
import config_loader as cl
import hotkeys
import openrouter_agent as orr
from job_manager import Job, JobManager
from resource_locks import LockManager

FAKE = str(Path(__file__).with_name("fake_claude.py"))


def fake_popen(cmd, **kw):
    return subprocess.Popen([sys.executable, FAKE, *cmd[1:]], **kw)


def wait_until(predicate, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class _Status:
    ready = True
    model = "deepseek/deepseek-chat"
    cli = "claude"


# ---------------------------------------------------------------------------
# Job transcript, inbox, resume
# ---------------------------------------------------------------------------

class JobTranscriptTest(unittest.TestCase):
    def test_events_and_version(self):
        job = Job(1, "openrouter", "t", [])
        v0 = job.version
        job.add_event("tool", "read_file Source/A.cpp", name="read_file")
        self.assertEqual(job.events[-1]["kind"], "tool")
        self.assertEqual(job.events[-1]["name"], "read_file")
        self.assertGreater(job.version, v0)

    def test_events_are_capped(self):
        job = Job(1, "claude", "t", [])
        for i in range(job.MAX_EVENTS + 50):
            job.add_event("assistant", str(i))
        self.assertEqual(len(job.events), job.MAX_EVENTS)
        self.assertEqual(job.events[-1]["text"], str(job.MAX_EVENTS + 49), "the newest entries survive")

    def test_inbox(self):
        job = Job(1, "claude", "t", [])
        job.push_message("  ")
        self.assertEqual(job.take_messages(), [], "blank messages are ignored")
        job.push_message("use the new input system")
        job.push_message("and add a test")
        self.assertEqual([e["kind"] for e in job.events], ["user", "user"])
        self.assertEqual(job.take_messages(), ["use the new input system", "and add a test"])
        self.assertEqual(job.take_messages(), [])


class ResumeTest(unittest.TestCase):
    def setUp(self):
        self.jm = JobManager(LockManager())

    def tearDown(self):
        self.jm.shutdown()

    def test_resume_finished_job_keeps_id_and_transcript(self):
        job = self.jm.submit("openrouter", "t", lambda j: (True, "first"))
        self.assertTrue(wait_until(lambda: job.state == "done"))
        self.assertEqual(job.events[-1]["kind"], "result")
        again = self.jm.resume(job.id, lambda j: (True, "second"), announce=False)
        self.assertIs(again, job)
        self.assertTrue(wait_until(lambda: job.state == "done" and job.result == "second"))
        self.assertFalse(job.announce)
        results = [e["text"] for e in job.events if e["kind"] == "result"]
        self.assertEqual(results, ["first", "second"], "one transcript across both runs")

    def test_resume_refuses_active_or_unknown(self):
        gate = {"go": False}
        job = self.jm.submit("openrouter", "t", lambda j: (wait_until(lambda: gate["go"]), "x"))
        self.assertTrue(wait_until(lambda: job.state == "running"))
        self.assertIn("still", self.jm.resume(job.id, lambda j: (True, "")))
        gate["go"] = True
        self.assertIn("No background task", self.jm.resume(999, lambda j: (True, "")))


# ---------------------------------------------------------------------------
# Claude: stream-json follow-ups, events, the interactive window
# ---------------------------------------------------------------------------

class ClaudeStreamTest(unittest.TestCase):
    def setUp(self):
        self.log = _boot.tmpdir("claude") / "log.json"
        self._env = mock.patch.dict(os.environ, {"FAKE_CLAUDE_LOG": str(self.log), "ANTHROPIC_API_KEY": "sk-x"})
        self._env.start()
        self.cwd = str(_boot.tmpdir("proj"))

    def tearDown(self):
        self._env.stop()

    def run_job(self, job, **kw):
        config = {"claude_model": "ok", "claude_reply_language": "English"}
        return ca.run_task(job, "claude", "TASK: do it\n", config, self.cwd,
                           {"url": "http://127.0.0.1:1/mcp", "token": "tok"}, [], popen=fake_popen, **kw)

    def seen(self):
        return json.loads(self.log.read_text(encoding="utf-8"))

    def test_console_message_reaches_the_running_session(self):
        job = Job(8, "claude", "t", [])
        job.push_message("also play a sound on landing")
        ok, text = self.run_job(job)
        self.assertTrue(ok, text)
        seen = self.seen()
        self.assertTrue(seen["stream"], "the prompt goes as stream-json so more messages can follow")
        self.assertEqual(seen["prompt"], "TASK: do it\n")
        self.assertEqual(len(seen.get("followups") or []), 1)
        self.assertIn("also play a sound on landing", seen["followups"][0])
        self.assertIn("Follow-up done", text)

    def test_transcript_events(self):
        job = Job(9, "claude", "t", [])
        ok, _ = self.run_job(job)
        self.assertTrue(ok)
        kinds = [e["kind"] for e in job.events]
        self.assertIn("assistant", kinds)
        tools = [e for e in job.events if e["kind"] == "tool"]
        self.assertEqual([t["name"] for t in tools], ["Edit", "mcp__pixie__ue_bp_graph_edit"])
        self.assertIn("Source/A.cpp", tools[0]["args"])

    def test_resume_flag(self):
        self.run_job(Job(10, "claude", "t", []), resume="s-0")
        argv = self.seen()["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], "s-0")

    def test_stream_parser_tool_results(self):
        p = ca.StreamParser()
        p.feed(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "thinking", "thinking": "plan first"},
            {"type": "tool_use", "name": "Read", "input": {"file_path": "A.h"}}]}}))
        p.feed(json.dumps({"type": "user", "message": {"content": [
            {"type": "tool_result", "is_error": True, "content": [{"type": "text", "text": "no such file"}]}]}}))
        self.assertEqual([e[0] for e in p.events], ["thinking", "tool", "tool_result"])
        self.assertEqual(p.events[2][1], "no such file")
        self.assertTrue(p.events[2][2]["error"])

    def test_user_message_line(self):
        line = ca.user_message_line("привет")
        self.assertTrue(line.endswith("\n"))
        data = json.loads(line)
        self.assertEqual(data["type"], "user")
        self.assertEqual(data["message"]["content"][0]["text"], "привет")

    def test_full_tool_reach(self):
        for tool in ("Read", "Edit", "Write", "WebFetch", "WebSearch", "Task", "mcp__pixie__*"):
            self.assertIn(tool, ca.ALLOWED_TOOLS)
        self.assertIn("Bash", ca.SHELL_TOOLS)
        self.assertIn("DIRECTLY", ca.system_text("English", 3, direct=True))
        self.assertNotIn("DIRECTLY", ca.system_text("English", 3, direct=False))


class InteractiveWindowTest(unittest.TestCase):
    def test_command(self):
        self.assertEqual(ca.interactive_command("claude"), ["claude"])
        cmd = ca.interactive_command("claude", "C:/x/mcp.json", "s-5")
        self.assertEqual(cmd[cmd.index("--mcp-config") + 1], "C:/x/mcp.json")
        self.assertEqual(cmd[cmd.index("--allowedTools") + 1], "mcp__pixie")
        self.assertEqual(cmd[cmd.index("--resume") + 1], "s-5")
        self.assertIn("--append-system-prompt", cmd)

    def test_publish_and_open_uses_shared_mcp(self):
        path = _boot.tmpdir("console") / ca.CONSOLE_MCP_FILE
        calls = []
        with mock.patch.object(ca, "console_mcp_path", return_value=path), \
                mock.patch.object(ca, "find_cli", return_value="claude"):
            self.assertEqual(ca.publish_console_mcp("http://127.0.0.1:5/mcp", "tok-p"), str(path))
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["mcpServers"]["pixie"]["headers"]["Authorization"], "Bearer tok-p")
            self.assertTrue(ca.open_claude_window({}, cwd="D:/P", popen=lambda cmd, **kw: calls.append(cmd)))
            self.assertIn(str(path), calls[-1])
            ca.remove_console_mcp()
            self.assertFalse(path.exists())
            self.assertTrue(ca.open_claude_window({}, cwd="D:/P", popen=lambda cmd, **kw: calls.append(cmd)))
            self.assertEqual(calls[-1], ["claude"], "without a running Pixie the window has no MCP config")


# ---------------------------------------------------------------------------
# OpenRouter: inbox, history, direct mode, new tools
# ---------------------------------------------------------------------------

def chat_reply(content=None, tool_calls=None, usage=None):
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {"choices": [{"message": message, "finish_reason": "stop"}], "usage": usage or {"cost": 0.001}}


def tool_call(name, args, call_id="c1"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class _Resp:
    def __init__(self, payload, ctype="application/json"):
        self._data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.headers = {"Content-Type": ctype}

    def read(self, *a):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class ScriptedHttp:
    def __init__(self, *replies, on_call=None):
        self.replies, self.bodies, self.on_call = list(replies), [], on_call

    def __call__(self, request, timeout):
        self.bodies.append(json.loads(request.data.decode("utf-8")))
        if self.on_call:
            self.on_call(len(self.bodies))
        return _Resp(self.replies.pop(0))


class OpenRouterConsoleTest(unittest.TestCase):
    def setUp(self):
        orr.forget_status()
        os.environ.pop("OPENROUTER_API_KEY", None)
        self.root = _boot.tmpdir("ortask")
        self.cfg = {"openrouter_api_key": "sk-or-test-key", "openrouter_max_cost_usd": 1.0, "openrouter_timeout_min": 5}

    @staticmethod
    def texts(body):
        return [str(m.get("content") or "") for m in body["messages"]]

    def test_inbox_before_first_request(self):
        job = Job(3, "openrouter", "t", [])
        job.push_message("only touch the Hero class")
        http = ScriptedHttp(chat_reply("Done."))
        with mock.patch.object(orr, "_urlopen", http):
            ok, text = orr.run_task(job, "m/x", "TASK: fix", self.cfg, str(self.root), None)
        self.assertTrue(ok)
        self.assertTrue(any("only touch the Hero class" in t for t in self.texts(http.bodies[0])))
        self.assertTrue(job.meta.get("_messages"), "the conversation is kept for a follow-up")

    def test_message_arriving_at_final_answer_continues(self):
        job = Job(4, "openrouter", "t", [])
        http = ScriptedHttp(chat_reply("First answer."), chat_reply("Second answer."),
                            on_call=lambda n: job.push_message("one more thing") if n == 1 else None)
        with mock.patch.object(orr, "_urlopen", http):
            ok, text = orr.run_task(job, "m/x", "TASK", self.cfg, str(self.root), None)
        self.assertTrue(ok)
        self.assertEqual(text, "Second answer.")
        self.assertEqual(len(http.bodies), 2)
        self.assertTrue(any("one more thing" in t for t in self.texts(http.bodies[1])))

    def test_history_continues_a_conversation(self):
        history = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "old task"},
                   {"role": "assistant", "content": "old answer"}]
        job = Job(5, "openrouter", "t", [])
        http = ScriptedHttp(chat_reply("New answer."))
        with mock.patch.object(orr, "_urlopen", http):
            ok, _ = orr.run_task(job, "m/x", "and now the tests", self.cfg, str(self.root), None, history=history)
        self.assertTrue(ok)
        sent = self.texts(http.bodies[0])
        self.assertIn("old answer", sent)
        self.assertTrue(any("and now the tests" in t for t in sent))

    def test_events_and_direct_mode(self):
        job = Job(6, "openrouter", "t", [])
        http = ScriptedHttp(chat_reply(None, tool_calls=[tool_call("list_dir", {})]), chat_reply("Here you go."))
        with mock.patch.object(orr, "_urlopen", http):
            ok, _ = orr.run_task(job, "m/x", "TASK", dict(self.cfg, _direct=True), str(self.root), None)
        self.assertTrue(ok)
        kinds = [e["kind"] for e in job.events]
        self.assertIn("tool", kinds)
        self.assertIn("tool_result", kinds)
        self.assertNotIn("assistant", kinds, "the final answer is shown once, as the job's result entry")
        self.assertIn("DIRECTLY", http.bodies[0]["messages"][0]["content"])

    def test_compact_history(self):
        messages = [{"role": "system", "content": "s"}]
        for i in range(12):
            messages.append({"role": "tool", "content": "x" * 5000, "tool_call_id": str(i)})
        self.assertEqual(orr.compact_history(messages, budget=10 ** 9), 0)
        trimmed = orr.compact_history(messages, budget=40000, keep_recent=3)
        self.assertGreater(trimmed, 0)
        self.assertTrue(messages[1]["content"].endswith("[trimmed to save context]"))
        self.assertEqual(len(messages[-1]["content"]), 5000, "recent tool results stay whole")

    def test_find_files(self):
        (self.root / "Source" / "Hero").mkdir(parents=True)
        (self.root / "Source" / "Hero" / "Hero.cpp").write_text("x", encoding="utf-8")
        (self.root / "Intermediate").mkdir()
        (self.root / "Intermediate" / "Gen.cpp").write_text("x", encoding="utf-8")
        box = orr.Toolbox(str(self.root), config={})
        found = box.call("find_files", {"pattern": "**/*.cpp"})
        self.assertIn("Hero.cpp", found)
        self.assertNotIn("Gen.cpp", found, "build folders are skipped")
        self.assertEqual(box.call("find_files", {"pattern": "*.nothing"}), "No files match.")
        self.assertTrue(box.call("find_files", {}).startswith("❌"))

    def test_fetch_url(self):
        box = orr.Toolbox(str(self.root), config={})
        page = b"<html><head><style>x{}</style></head><body><h1>Docs</h1><script>bad()</script><p>A &amp; B</p></body></html>"
        with mock.patch.object(orr, "_urlopen", lambda req, timeout: _Resp(page, "text/html")):
            text = box.call("fetch_url", {"url": "https://dev.epicgames.com/x"})
        self.assertIn("Docs", text)
        self.assertIn("A & B", text)
        self.assertNotIn("bad()", text)
        self.assertTrue(box.call("fetch_url", {"url": "file:///C:/secret.txt"}).startswith("❌"))

    def test_html_to_text(self):
        self.assertEqual(orr.html_to_text("<p>one</p><p>two&nbsp;three</p>"), "one\n two\xa0three")


# ---------------------------------------------------------------------------
# The console API used by brain_console.py
# ---------------------------------------------------------------------------

class ConsoleSendTest(unittest.TestCase):
    def setUp(self):
        self.jm = JobManager(LockManager())
        self.config = {"heavy_provider": "openrouter", "openrouter_model": "m/x"}
        ct._console.clear()

    def tearDown(self):
        ct._console.clear()
        self.jm.shutdown()

    def configure(self):
        ct.configure_console(config=lambda: self.config, jobs=self.jm,
                             context=lambda: {"project_dir": "", "reply_language": "English"}, mcp=lambda: None)

    def test_not_configured(self):
        ok, info, job = ct.console_send("hello")
        self.assertFalse(ok)
        self.assertIsNone(job)
        self.assertFalse(ct.console_ready())

    def test_openrouter_new_chat_then_follow_up(self):
        self.configure()
        calls = []

        def runner(job, model, prompt, cfg, cwd, endpoint, dirs, history=None):
            calls.append({"prompt": prompt, "history": history, "direct": cfg.get("_direct")})
            job.meta["_messages"] = (history or []) + [{"role": "user", "content": prompt}]
            return True, "answer " + str(len(calls))

        with mock.patch.object(ct, "_status", return_value=(_Status(), None)), \
                mock.patch.object(orr, "run_task", runner):
            ok, info, job = ct.console_send("explain the Hero class", provider="openrouter")
            self.assertTrue(ok, info)
            self.assertEqual(info, "started")
            self.assertTrue(wait_until(lambda: job.state == "done"))
            self.assertFalse(job.announce, "a console chat is not read out by Pixie")
            self.assertTrue(job.meta["direct"])
            self.assertEqual(job.events[0], dict(job.events[0], kind="user", text="explain the Hero class"))
            self.assertEqual(ct.heavy_jobs(), [job])
            self.assertEqual(ct.heavy_state(), "ready")

            ok, info, same = ct.console_send("now add comments", job_id=job.id)
            self.assertTrue(ok, info)
            self.assertEqual(info, "resumed")
            self.assertIs(same, job)
            self.assertTrue(wait_until(lambda: job.state == "done" and job.result == "answer 2"))
        self.assertTrue(calls[0]["direct"])
        self.assertIsNone(calls[0]["history"])
        self.assertEqual(calls[1]["prompt"], "now add comments")
        self.assertIn("explain the Hero class", calls[1]["history"][-1]["content"])

    def test_running_job_gets_the_message(self):
        self.configure()
        gate = {"go": False}
        job = self.jm.submit("openrouter", "t", lambda j: (wait_until(lambda: gate["go"]), "x"))
        self.assertTrue(wait_until(lambda: job.state == "running"))
        self.assertEqual(ct.heavy_state(), "working")
        ok, info, same = ct.console_send("stop touching the UI", job_id=job.id)
        self.assertEqual((ok, info, same), (True, "sent", job))
        self.assertEqual(list(job.inbox), ["stop touching the UI"])
        gate["go"] = True
        self.assertTrue(wait_until(lambda: job.state == "done"))

    def test_claude_follow_up_resumes_the_session(self):
        self.config = {"heavy_provider": "claude"}
        self.configure()
        calls = []

        def runner(job, cli, prompt, cfg, cwd, endpoint, dirs, resume=""):
            calls.append(resume)
            job.meta["session_id"] = "sess-42"
            return True, "ok"

        with mock.patch.object(ct, "_status", return_value=(_Status(), None)), \
                mock.patch.object(ca, "run_task", runner):
            ok, info, job = ct.console_send("look at the build errors", provider="claude")
            self.assertTrue(ok, info)
            self.assertTrue(wait_until(lambda: job.state == "done"))
            ok, info, _ = ct.console_send("fix the first one", job_id=job.id)
            self.assertEqual(info, "resumed")
            self.assertTrue(wait_until(lambda: job.state == "done" and len(calls) == 2))
        self.assertEqual(calls, ["", "sess-42"])

    def test_finished_job_without_session_cannot_continue(self):
        self.configure()
        job = self.jm.submit("claude", "t", lambda j: (False, "boom"))
        self.assertTrue(wait_until(lambda: job.state == "failed"))
        self.assertEqual(ct.heavy_state(), "failed")
        with mock.patch.object(ct, "_status", return_value=(_Status(), None)):
            ok, info, _ = ct.console_send("try again", job_id=job.id)
        self.assertFalse(ok)
        self.assertIn("new chat", info)

    def test_follow_up_messages_left_after_the_run_are_sent(self):
        prompts = []

        def runner(job, model, prompt, cfg, cwd, endpoint, dirs, history=None):
            prompts.append(prompt)
            if len(prompts) == 1:
                job.push_message("late message")
            job.meta["_messages"] = [{"role": "user", "content": prompt}]
            return True, "ok"

        work = ct._make_work("openrouter", _Status(), {}, {}, None, runner, "first")
        job = Job(1, "openrouter", "t", [])
        self.assertEqual(work(job), (True, "ok"))
        self.assertEqual(len(prompts), 2)
        self.assertIn("late message", prompts[1])


# ---------------------------------------------------------------------------
# Config migration and the hotkey
# ---------------------------------------------------------------------------

class ConfigAndHotkeyTest(unittest.TestCase):
    def test_old_step_limit_is_raised(self):
        data = {"config_version": 2, "openrouter_max_turns": 30}
        self.assertTrue(cl._migrate(data))
        self.assertEqual(data["openrouter_max_turns"], 100)
        self.assertEqual(data["config_version"], cl.CONFIG_VERSION)
        custom = {"config_version": 2, "openrouter_max_turns": 45}
        cl._migrate(custom)
        self.assertEqual(custom["openrouter_max_turns"], 45, "a value the user chose is kept")
        self.assertEqual(cl.DEFAULTS["openrouter_max_turns"], 100)

    def test_brain_hotkey(self):
        self.assertEqual(audio_control.DEFAULT_BRAIN_HOTKEY, "ctrl+alt+b")
        self.assertIn("brain", hotkeys._ACTIONS.values())
        with mock.patch.object(audio_control, "load_config", return_value={}):
            self.assertEqual(audio_control.hotkeys()["brain"], "ctrl+alt+b")


class BrainTextsTest(unittest.TestCase):
    def test_every_language_has_every_console_text(self):
        import localization as loc
        keys = set(loc._BRAIN["en"])
        self.assertIn("pill_brain_open", keys)
        for lang, texts in loc._BRAIN.items():
            self.assertEqual(set(texts), keys, f"{lang}: missing or extra second-brain texts")
            for key, value in texts.items():
                self.assertTrue(value.strip(), f"{lang}.{key} is empty")
        self.assertEqual(set(loc._BRAIN), {"en", "ru", "uk", "es", "zh", "hi", "fr", "de"})
        self.assertIn("Ctrl+Alt+B", loc._("brain_hotkey_hint", "en", hotkey="Ctrl+Alt+B"))

    def test_new_modules_compile(self):
        import py_compile
        here = Path(__file__).resolve().parent.parent
        for name in ("brain_console.py", "control_pill.py", "app_shell.py", "ui_theme.py", "onboarding.py",
                     "claude_setup.py", "openrouter_setup.py", "cli_setup.py", "hotkeys.py"):
            py_compile.compile(str(here / name), doraise=True, cfile=str(_boot.tmpdir("pyc") / (name + "c")))


if __name__ == "__main__":
    unittest.main()
