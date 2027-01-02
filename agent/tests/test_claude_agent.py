import _boot

import json
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import claude_agent as ca
import resource_locks as rl
from job_manager import Job, JobManager, kill_tree
from resource_locks import LockManager

FAKE = str(Path(__file__).with_name("fake_claude.py"))


def fake_popen(cmd, **kw):
    """Runs fake_claude.py with the arguments Pixie built (cmd[0] is the claude path)."""
    return subprocess.Popen([sys.executable, FAKE, *cmd[1:]], **kw)


class AuthStatusTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(ca.parse_auth_status(0, '{"loggedIn": true, "authMethod": "claude.ai"}'), (True, "claude.ai"))
        self.assertEqual(ca.parse_auth_status(1, '{"loggedIn": false, "authMethod": "none"}'), (False, "none"))
        self.assertEqual(ca.parse_auth_status(0, 'noise {"authMethod": "api_key"} tail'), (True, "api_key"))
        self.assertEqual(ca.parse_auth_status(0, '{"authMethod": "none"}'), (False, "none"))
        self.assertEqual(ca.parse_auth_status(0, "Logged in"), (True, ""))
        self.assertEqual(ca.parse_auth_status(1, "not logged in"), (False, ""))
        # No usable JSON and no explicit "logged in": not trusted (an unknown CLI answer is not a sign-in).
        self.assertEqual(ca.parse_auth_status(0, "{broken json"), (False, ""))
        self.assertEqual(ca.parse_auth_status(0, ""), (False, ""))
        self.assertEqual(ca.parse_auth_status(0, "You are logged out"), (False, ""))
        self.assertEqual(ca.parse_auth_status(0, '{"something": 1}'), (False, ""))

    def test_check_status_codes(self):
        cli = sys.executable  # any existing file
        cfg = {"claude_cli_path": cli}
        self.assertEqual(ca.check_status({"claude_enabled": False}).code, "disabled")
        with mock.patch.object(ca, "find_cli", return_value=None):
            self.assertEqual(ca.check_status({}).code, "not_installed")
        ca.forget_status()
        st = ca.check_status(cfg, runner=lambda c, e, t: (0, '{"loggedIn":true,"authMethod":"claude.ai"}'))
        self.assertEqual((st.code, st.ready, st.cli), ("ready", True, cli))
        # Cached: the runner is not called again.
        st2 = ca.check_status(cfg, runner=lambda c, e, t: self.fail("must use cache"))
        self.assertIs(st2, st)
        ca.forget_status()
        self.assertEqual(ca.check_status(cfg, runner=lambda c, e, t: (0, '{"loggedIn":true,"authMethod":"api_key"}')).code,
                         "api_billing")
        ca.forget_status()
        self.assertEqual(ca.check_status(cfg, runner=lambda c, e, t: (1, '{"loggedIn":false}')).code, "not_logged_in")
        ca.forget_status()
        self.assertEqual(ca.check_status(cfg, runner=lambda c, e, t: (-1, "timeout")).code, "not_logged_in")
        ca.forget_status()

    def test_old_cli_falls_back_to_credentials(self):
        home = _boot.tmpdir("home")
        cfg = {"claude_cli_path": sys.executable}
        with mock.patch.dict(os.environ, {"USERPROFILE": str(home)}):
            ca.forget_status()
            st = ca.check_status(cfg, runner=lambda c, e, t: (1, "error: unknown command 'auth'"))
            self.assertEqual(st.code, "not_logged_in")
            (home / ".claude").mkdir()
            (home / ".claude" / ".credentials.json").write_text("{}")
            ca.forget_status()
            st = ca.check_status(cfg, runner=lambda c, e, t: (1, "error: unknown command 'auth'"))
            self.assertEqual(st.code, "ready")
        ca.forget_status()


class EnvAndCommandTest(unittest.TestCase):
    def test_child_env_strips_keys_in_subscription_mode(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-test", "ANTHROPIC_AUTH_TOKEN": "t"}):
            env = ca.child_env({"claude_auth": "subscription"}, {"X": 1})
            self.assertNotIn("ANTHROPIC_API_KEY", env)
            self.assertNotIn("ANTHROPIC_AUTH_TOKEN", env)
            self.assertEqual(env["X"], "1")
            self.assertEqual(env["CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT"], "0")
            self.assertIn("ANTHROPIC_API_KEY", ca.child_env({"claude_auth": "api_key"}))
            self.assertNotIn("ANTHROPIC_API_KEY", ca.child_env(None), "default is subscription")

    def test_build_command(self):
        d = _boot.tmpdir("dirs")
        cmd = ca.build_command("claude", {"claude_model": "opus", "claude_max_turns": 30}, "m.json", "s.md",
                               [str(d), "Z:/does/not/exist"])
        self.assertEqual(cmd[:5], ["claude", "-p", "--output-format", "stream-json", "--verbose"])
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "default")
        self.assertEqual(cmd[cmd.index("--permission-prompt-tool") + 1], "stdio")
        self.assertNotIn("--allowedTools", cmd)
        self.assertNotIn("Bash", cmd)
        self.assertEqual(cmd[cmd.index("--mcp-config") + 1], "m.json")
        self.assertEqual(cmd[cmd.index("--max-turns") + 1], "30")
        self.assertEqual(cmd[cmd.index("--model") + 1], "opus")
        self.assertEqual(cmd.count("--add-dir"), 1, "missing folders are skipped")
        cmd = ca.build_command("claude", {"claude_allow_shell": False}, None, "s.md")
        self.assertIn("--disallowedTools", cmd)
        self.assertIn("Bash", cmd[cmd.index("--disallowedTools")+1:])
        self.assertNotIn("--mcp-config", cmd)
        self.assertNotIn("--max-turns", cmd)
        self.assertNotIn("--model", cmd)

    def test_prompt_and_zone(self):
        p = ca.build_prompt("Fix the crash in AHero::Tick", {"acceptance": "no crash", "project_dir": "D:/P",
                                                             "zone": ["d:/p/source"], "empty": ""})
        self.assertIn("TASK", p)
        self.assertIn("DONE WHEN:\nno crash", p)
        self.assertIn("- Project folder: D:/P", p)
        self.assertIn("Your locked zone: d:/p/source", p)
        zone = ca.default_zone("cpp", "D:/P")
        self.assertIn(rl.BUILD, zone)
        self.assertIn("file:d:/p/source", zone)
        self.assertEqual(ca.default_zone("blueprint", "D:/P"), [rl.EDITOR])
        self.assertEqual(ca.default_zone("analysis", "D:/P"), [])
        self.assertEqual(ca.default_zone("other", ""), [rl.EDITOR])


class StreamParserTest(unittest.TestCase):
    def test_events(self):
        p = ca.StreamParser()
        self.assertIsNone(p.feed("garbage"))
        self.assertIsNone(p.feed("{not json"))
        self.assertIsNone(p.feed("[1,2]"))
        self.assertEqual(p.feed(json.dumps({"type": "system", "subtype": "init", "session_id": "abc",
                                            "mcp_servers": [{"name": "pixie", "status": "failed"}]})), "started")
        self.assertEqual(p.mcp_failed, ["failed"])
        self.assertEqual(p.feed(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "mcp__pixie__ue_bp_describe", "input": {"blueprint_path": "/Game/A"}}]}})),
            "ue_bp_describe /Game/A")
        self.assertEqual(p.feed(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "text", "text": "Line one\nline two"}]}})), "Line one")
        self.assertEqual(p.feed(json.dumps({"type": "result", "subtype": "error_max_turns", "result": "",
                                            "num_turns": 3})), "finished")
        self.assertTrue(p.is_error)
        self.assertEqual((p.session_id, p.turns), ("abc", 3))


class RunTaskTest(unittest.TestCase):
    def setUp(self):
        self.log = _boot.tmpdir("claude") / "log.json"
        self._env = mock.patch.dict(os.environ, {"FAKE_CLAUDE_LOG": str(self.log), "ANTHROPIC_API_KEY": "sk-x"})
        self._env.start()
        self.cwd = str(_boot.tmpdir("proj"))

    def tearDown(self):
        self._env.stop()

    def run_mode(self, mode, **cfg):
        job = Job(5, "claude", "t", [])
        config = {"claude_model": mode, "claude_reply_language": "Russian", **cfg}
        ok, text = ca.run_task(job, "claude", "TASK: do it\n", config, self.cwd,
                               {"url": "http://127.0.0.1:1/mcp", "token": "tok"}, [], popen=fake_popen)
        return job, ok, text

    def seen(self):
        return json.loads(self.log.read_text(encoding="utf-8"))

    def test_success(self):
        job, ok, text = self.run_mode("ok")
        self.assertTrue(ok, text)
        self.assertEqual(text, "Added fall damage to BP_Hero. It compiles.")
        self.assertEqual(job.meta["session_id"], "s-1")
        self.assertEqual(job.meta["cost_usd"], 0.12)
        self.assertEqual(list(job.progress), ["Looking at the code", "Edit Source/A.cpp", "ue_bp_graph_edit /Game/BP"])
        seen = self.seen()
        self.assertEqual(seen["prompt"], "TASK: do it\n", "the prompt goes through stdin")
        self.assertFalse(seen["has_api_key"], "subscription mode never leaks the API key")
        self.assertEqual(seen["task_id"], "5")
        self.assertEqual(seen["idle_timeout"], "0")
        self.assertEqual(seen["mcp"]["mcpServers"]["pixie"]["headers"]["Authorization"], "Bearer tok")
        self.assertIn("Russian", seen["system"])
        self.assertIn("Claude task #5", seen["system"])

    def test_temp_files_removed(self):
        self.run_mode("ok")
        mcp_path = self.seen()["argv"][self.seen()["argv"].index("--mcp-config") + 1]
        self.assertFalse(os.path.exists(mcp_path), "the token file must not outlive the task")

    def test_denied_and_mcp_failed(self):
        _job, ok, text = self.run_mode("denied")
        self.assertTrue(ok)
        self.assertIn("not allowed to use: Bash", text)
        _job, ok, text = self.run_mode("mcp_fail")
        self.assertIn("Unreal tools were not available", text)

    def test_limit_and_auth(self):
        _job, ok, text = self.run_mode("limit")
        self.assertFalse(ok)
        self.assertTrue(text.startswith("Claude subscription limit reached"), text)
        _job, ok, text = self.run_mode("auth")
        self.assertFalse(ok)
        self.assertTrue(text.startswith("Claude is not signed in"), text)

    def test_no_result(self):
        _job, ok, text = self.run_mode("no_result")
        self.assertFalse(ok)
        self.assertIn("code 3", text)
        self.assertIn("something broke", text)

    def test_timeout(self):
        t0 = time.time()
        job, ok, text = self.run_mode("sleep", claude_timeout_min=0.05)
        self.assertFalse(ok)
        self.assertIn("did not finish", text)
        self.assertLess(time.time() - t0, 30)
        self.assertTrue(job.meta.get("timed_out"))

    def test_cancel_through_job_manager(self):
        jm = JobManager(LockManager())
        config = {"claude_model": "sleep"}

        def work(job):
            return ca.run_task(job, "claude", "x", config, self.cwd, None, [], popen=fake_popen)

        job = jm.submit("claude", "long", work, resources=["/Game/A"])
        deadline = time.time() + 15
        while job.proc is None and time.time() < deadline:
            time.sleep(0.05)
        while len(job.progress) < 3 and time.time() < deadline:
            time.sleep(0.05)
        jm.cancel(job.id)
        jm.wait(job.id, 20)
        self.assertEqual(job.state, "cancelled")
        self.assertEqual(job.result, "cancelled by the user")
        self.assertFalse(jm.locks.any_held())

    def test_start_failure(self):
        def broken(cmd, **kw):
            raise FileNotFoundError("no claude")

        job = Job(1, "claude", "t", [])
        ok, text = ca.run_task(job, "claude", "x", {}, "", None, [], popen=broken)
        self.assertFalse(ok)
        self.assertIn("Could not start Claude Code", text)


if __name__ == "__main__":
    unittest.main()
