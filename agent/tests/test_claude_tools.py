import _boot  # noqa: F401

import threading
import time
import unittest

import claude_agent as ca
import claude_tools as ct
import resource_locks as rl
from job_manager import JobManager
from resource_locks import LockManager

READY = ca.ClaudeStatus("ready", cli="claude", method="claude.ai")
TASK = "Add a C++ health component to the Hero and expose it to Blueprints."


class FakeMcp:
    url = "http://127.0.0.1:9/mcp"

    def __init__(self):
        self.issued, self.revoked = [], []

    def issue_token(self, owner):
        self.issued.append(owner)
        return f"tok-{owner}"

    def revoke(self, token):
        self.revoked.append(token)


class DelegateTest(unittest.TestCase):
    def setUp(self):
        self.jm = JobManager(LockManager())
        self.ctx = lambda: {"project_dir": "D:/Proj", "engine_dir": "", "reply_language": "Russian"}

    def tearDown(self):
        self.jm.shutdown()

    def test_short_task_rejected(self):
        self.assertIn("complete brief", ct.delegate({"task": "fix"}, config={}, jobs=self.jm, context=self.ctx,
                                                    status_check=lambda c: READY))

    def test_not_ready(self):
        for code in ("disabled", "not_installed", "not_logged_in"):
            res = ct.delegate({"task": TASK, "provider": "claude"}, config={}, jobs=self.jm, context=self.ctx,
                              status_check=lambda c, code=code: ca.ClaudeStatus(code))
            self.assertTrue(res.startswith("❌ Claude is not connected"), res)
            self.assertIn("Second brain for heavy tasks", res)
        self.assertEqual(self.jm.list(), [])

    def test_start_runs_with_token_and_revokes(self):
        mcp = FakeMcp()
        seen = {}

        def runner(job, cli, prompt, cfg, cwd, endpoint, add_dirs):
            seen.update(cli=cli, prompt=prompt, cfg=cfg, cwd=cwd, endpoint=endpoint, held=self.jm.locks.held_by(job.owner))
            return True, "Done: HealthComponent added."

        res = ct.delegate({"task": TASK, "files": "Source/Game", "kind": "cpp", "done_when": "compiles",
                           "provider": "claude"},
                          config={"claude_max_parallel": 2}, jobs=self.jm, context=self.ctx, mcp=mcp,
                          runner=runner, status_check=lambda c: READY)
        self.assertTrue(res.startswith("✅ Claude started background task #1"), res)
        self.assertIn("d:/proj/source/game", res)
        self.jm.wait(1, 5)
        self.assertEqual(seen["endpoint"], {"url": mcp.url, "token": "tok-claude:1"})
        self.assertEqual(mcp.revoked, ["tok-claude:1"], "token revoked when the task ends")
        self.assertIn("DONE WHEN:\ncompiles", seen["prompt"])
        self.assertIn(rl.BUILD, seen["held"])
        self.assertEqual(seen["cfg"]["claude_reply_language"], "Russian")
        self.assertEqual(self.jm.max_parallel["claude"], 2)
        ann = self.jm.take_announcements()
        self.assertIn("HealthComponent added", ann[0])

    def test_token_revoked_on_crash(self):
        mcp = FakeMcp()

        def runner(*a):
            raise RuntimeError("boom")

        ct.delegate({"task": TASK, "provider": "claude"}, config={}, jobs=self.jm, context=self.ctx, mcp=mcp,
                    runner=runner, status_check=lambda c: READY)
        job = self.jm.wait(1, 5)
        self.assertEqual(job.state, "failed")
        self.assertEqual(len(mcp.revoked), 1)

    def test_second_task_queued(self):
        gate = threading.Event()
        runner = lambda *a: (gate.wait(5), "ok")[::-1] and (True, "ok")
        ct.delegate({"task": TASK, "title": "One", "provider": "claude"}, config={}, jobs=self.jm, context=self.ctx,
                    runner=runner, status_check=lambda c: READY)
        res = ct.delegate({"task": TASK + " Second.", "title": "Two", "provider": "claude"}, config={},
                          jobs=self.jm, context=self.ctx, runner=runner, status_check=lambda c: READY)
        self.assertTrue(res.startswith("✅ Queued for Claude as background task #2"), res)
        gate.set()
        self.jm.wait(2, 5)
        self.assertEqual(self.jm.get(2).state, "done")

    def test_api_billing_mentioned(self):
        res = ct.delegate({"task": TASK, "kind": "analysis", "provider": "claude"}, config={}, jobs=self.jm,
                          context=self.ctx, runner=lambda *a: (True, "ok"),
                          status_check=lambda c: ca.ClaudeStatus("api_billing", cli="c"))
        self.assertIn("billed per token", res)
        self.assertIn("read-only analysis", res)


class ZoneTest(unittest.TestCase):
    def test_zone_for(self):
        z = ct.zone_for({"files": "Source/Game; Config\\DefaultGame.ini", "assets": "/Game/BP", "kind": "cpp"}, "D:/P")
        self.assertIn("file:d:/p/source/game", z)
        self.assertIn("file:d:/p/config/defaultgame.ini", z)
        self.assertIn("asset:/game/bp", z)
        self.assertIn(rl.BUILD, z)
        z = ct.zone_for({"assets": ["/Game/A"], "kind": "blueprint"}, "D:/P")
        self.assertEqual(z, ["asset:/game/a"])
        self.assertEqual(ct.zone_for({"kind": "blueprint"}, "D:/P"), [rl.EDITOR])
        abs_zone = ct.zone_for({"files": r"C:\Other\x.cpp", "kind": "analysis"}, "D:/P")
        self.assertEqual(abs_zone, ["file:c:/other/x.cpp"])

    def test_title(self):
        self.assertEqual(ct._title("Fix the crash. Then more."), "Fix the crash.")
        self.assertTrue(ct._title("x" * 100).endswith("…"))


class BackgroundTasksTest(unittest.TestCase):
    def test_actions(self):
        jm = JobManager(LockManager())
        self.assertEqual(ct.background_tasks({"action": "list"}, jobs=jm), "✅ No background tasks.")
        self.assertIn("no running tasks", ct.background_tasks({"action": "cancel"}, jobs=jm))
        gate = threading.Event()

        def run(job):
            job.add_progress("editing A.cpp")
            gate.wait(5)
            return True, "finished well"

        job = jm.submit("claude", "Health", run)
        time.sleep(0.1)
        self.assertIn("#1 [claude] Health: running", ct.background_tasks({"action": "list"}, jobs=jm))
        status = ct.background_tasks({"action": "status"}, jobs=jm)
        self.assertIn("editing A.cpp", status)
        gate.set()
        jm.wait(job.id, 5)
        self.assertIn("finished well", ct.background_tasks({"action": "result", "task_id": 1}, jobs=jm))
        self.assertIn("No such", ct.background_tasks({"action": "status", "task_id": 42}, jobs=jm))
        gate2 = threading.Event()
        jm.submit("claude", "Other", lambda j: (gate2.wait(5), (True, ""))[1])
        time.sleep(0.05)
        self.assertIn("cancelled", ct.background_tasks({"action": "cancel"}, jobs=jm))
        gate2.set()


if __name__ == "__main__":
    unittest.main()
