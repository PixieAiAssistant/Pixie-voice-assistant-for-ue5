import _boot  # noqa: F401

import asyncio
import contextvars
import threading
import time
import unittest

from job_manager import JobManager
from resource_locks import LockManager
from tool_router import ToolRouter


class FakeEntry:
    def __init__(self, name):
        self.title = f"Pixie: {name}"


class FakeJournal:
    def __init__(self):
        self.begun, self.finished, self.notes = [], [], []

    def begin(self, name, args):
        self.begun.append(name)
        return FakeEntry(name)

    def finish(self, entry, result):
        self.finished.append((entry.title if entry else None, result))

    def take_notes(self):
        out, self.notes = self.notes, []
        return out


def run(coro):
    return asyncio.run(coro)


class RouterTest(unittest.TestCase):
    def setUp(self):
        self.locks = LockManager()
        self.jobs = JobManager(self.locks)
        self.journal = FakeJournal()
        self.title = contextvars.ContextVar("t", default=None)
        self.r = ToolRouter(self.journal, self.locks, self.jobs, self.title)
        self.jobs.is_active_owner = lambda owner: True  # "claude:N" calls below come from running tasks
        self.calls = []

        def spawn(args):
            self.calls.append(("spawn", args, self.title.get()))
            return "✅ spawned"

        self.r.register("ue_spawn_actor", spawn)
        self.r.register("open_app", lambda a: "✅ opened", mode="inline")

    def tearDown(self):
        self.jobs.shutdown()

    def test_unknown_tool(self):
        self.assertIn("claude_delegate", run(self.r.dispatch("nope", {})))
        self.assertEqual(run(self.r.dispatch("nope", {}, owner="claude:1")), "Unknown tool: nope")

    def test_runs_and_journals(self):
        res = run(self.r.dispatch("ue_spawn_actor", {"x": 1}))
        self.assertEqual(res, "✅ spawned")
        self.assertEqual(self.journal.begun, ["ue_spawn_actor"])
        self.assertEqual(self.calls[0][2], "Pixie: ue_spawn_actor", "undo title set during the call")
        self.assertIsNone(self.title.get())
        self.assertFalse(self.locks.any_held(), "transient lock released")

    def test_dedup(self):
        run(self.r.dispatch("open_app", {"name": "a"}))
        res = run(self.r.dispatch("open_app", {"name": "a"}))
        self.assertIn("DUPLICATE SKIPPED", res)
        self.assertFalse(res.startswith("✅"), "a skipped duplicate is not reported as a new success")
        self.assertIn("✅", run(self.r.dispatch("open_app", {"name": "b"})))
        # A failed call repeated unchanged is not run again (the Live model loops on errors), but says why.
        attempts = []
        self.r.register("ue_delete_actor", lambda a: attempts.append(1) or "❌ nope")
        run(self.r.dispatch("ue_delete_actor", {"n": 1}))
        again = run(self.r.dispatch("ue_delete_actor", {"n": 1}))
        self.assertIn("NOT run again", again)
        self.assertIn("❌ nope", again)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(run(self.r.dispatch("ue_delete_actor", {"n": 2})), "❌ nope", "other arguments do run")
        # Dedup is per owner: Claude may repeat what Pixie just did.
        self.assertEqual(run(self.r.dispatch("open_app", {"name": "a"}, owner="claude:1")), "✅ opened")

    def test_undo_twice_runs_twice(self):  # field test BUG-F1: "undo" + "undo again" within 6 s
        undos = []
        self.r.register("ue_undo", lambda a: undos.append(1) or f"✅ Undid step {len(undos)}")
        first = run(self.r.dispatch("ue_undo", {"action": "undo"}))
        second = run(self.r.dispatch("ue_undo", {"action": "undo"}))
        self.assertEqual(len(undos), 2)
        self.assertEqual((first, second), ("✅ Undid step 1", "✅ Undid step 2"))

    def test_blocked_for_pixie(self):
        self.locks.acquire("claude:7", ["ue:level"], "Fix the doors")
        blocked = []
        self.r.on_blocked = lambda owner, c: blocked.append((owner, c.owner))
        res = run(self.r.dispatch("ue_spawn_actor", {}))
        self.assertTrue(res.startswith("⛔ BLOCKED"))
        self.assertIn("Claude", res)
        self.assertIn("#7", res)
        self.assertIn("Fix the doors", res)
        self.assertEqual(self.calls, [], "handler must not run")
        self.assertEqual(blocked, [("pixie", "claude:7")])
        # Reading is still fine.
        self.r.register("ue_list_actors", lambda a: "✅ list")
        self.assertEqual(run(self.r.dispatch("ue_list_actors", {})), "✅ list")

    def test_terminal_blocked(self):
        self.r.register("execute_terminal_command", lambda a: "✅ ran")
        self.locks.acquire("claude:2", ["file:d:/proj/source", "ue:build"], "cpp")
        self.assertTrue(run(self.r.dispatch("execute_terminal_command", {"command": "del D:\\Proj\\Source\\a.cpp"}))
                        .startswith("⛔"))
        self.assertTrue(run(self.r.dispatch("execute_terminal_command", {"command": "msbuild Game.sln"})).startswith("⛔"))
        self.assertEqual(run(self.r.dispatch("execute_terminal_command", {"command": "dir C:\\"})), "✅ ran")

    def test_claude_extends_zone_and_refuses_foreign(self):
        self.locks.acquire("claude:1", ["/Game/A"], "one")
        self.locks.acquire("claude:2", ["/Game/B"], "two")
        self.r.register("ue_bp_graph_edit", lambda a: "✅ edited")
        self.assertEqual(run(self.r.dispatch("ue_bp_graph_edit", {"blueprint_path": "/Game/C/BP"}, owner="claude:1")),
                         "✅ edited")
        self.assertIn("asset:/game/c/bp", self.locks.held_by("claude:1"), "zone extended")
        res = run(self.r.dispatch("ue_bp_graph_edit", {"blueprint_path": "/Game/B/BP"}, owner="claude:1"))
        self.assertTrue(res.startswith("❌ Refused"))
        self.assertIn("two", res)
        self.assertEqual(self.journal.begun, [], "Claude's calls are not in Pixie's journal")

    def test_claude_undo_title(self):
        seen = []
        self.r.register("ue_bp_graph_edit", lambda a: seen.append(self.title.get()) or "✅")
        run(self.r.dispatch("ue_bp_graph_edit", {"blueprint_path": "/Game/C"}, owner="claude:4"))
        self.assertEqual(seen, ["Claude task #4: ue_bp_graph_edit"])

    def test_exception_becomes_error(self):
        self.r.register("ue_add_brush", lambda a: 1 / 0)
        res = run(self.r.dispatch("ue_add_brush", {}))
        self.assertTrue(res.startswith("❌ ue_add_brush: Pixie internal error"))
        self.assertFalse(self.locks.any_held())

    def test_notes_prepended(self):
        self.journal.notes.append("[note from panel]")
        self.jobs._notes.append("[shell done]")
        res = run(self.r.dispatch("open_app", {"name": "z"}))
        self.assertEqual(res.splitlines(), ["[note from panel]", "[shell done]", "✅ opened"])

    def test_async_handler(self):
        async def h(args):
            await asyncio.sleep(0)
            return "✅ async"

        self.r.register("ue_teleport_actor", h)
        self.assertEqual(run(self.r.dispatch("ue_teleport_actor", {})), "✅ async")

    def test_pixie_parallel_calls_do_not_block_each_other(self):
        """Two of Pixie's calls on the same zone at once: neither may be refused by her own transient lock."""
        gate = threading.Event()

        def slow(args):
            gate.wait(5)
            return "✅ slow"

        self.r.register("ue_set_property", slow)

        async def scenario():
            t1 = asyncio.create_task(self.r.dispatch("ue_set_property", {"a": 1}))
            await asyncio.sleep(0.05)
            self.assertTrue(self.locks.any_held(), "transient lock held while running")
            # Claude is refused while Pixie edits the level.
            res_claude = await self.r.dispatch("ue_spawn_actor", {}, owner="claude:9")
            t2 = asyncio.create_task(self.r.dispatch("ue_set_property", {"a": 2}))
            await asyncio.sleep(0.05)
            gate.set()
            return res_claude, await t1, await t2

        res_claude, r1, r2 = run(scenario())
        self.assertTrue(res_claude.startswith("❌ Refused: Pixie is editing"))
        self.assertEqual((r1, r2), ("✅ slow", "✅ slow"))
        self.assertFalse(self.locks.held_by("claude:9"))
        self.assertEqual([s for s in self.locks.snapshot() if s["owner"].startswith("pixie")], [])

    def test_transient_release_starts_waiting_job(self):
        gate = threading.Event()
        self.r.register("ue_set_property", lambda a: gate.wait(5) and "✅")

        async def scenario():
            task = asyncio.create_task(self.r.dispatch("ue_set_property", {}))
            await asyncio.sleep(0.05)
            job = self.jobs.submit("claude", "lvl", lambda j: (True, "ok"), resources=["ue:level"])
            await asyncio.sleep(0.05)
            state_during = job.state
            gate.set()
            await task
            return job, state_during

        job, state_during = run(scenario())
        self.assertEqual(state_during, "queued")
        self.jobs.wait(job.id, 5)
        self.assertEqual(job.state, "done")

    def test_call_from_thread(self):
        loop = asyncio.new_event_loop()
        t = threading.Thread(target=loop.run_forever, daemon=True)
        t.start()
        try:
            self.assertEqual(self.r.call_from_thread(loop, "open_app", {"name": "q"}, "claude:1"), "✅ opened")
            self.r.register("ue_load_level", lambda a: time.sleep(0.5) or "✅")
            res = self.r.call_from_thread(loop, "ue_load_level", {}, "claude:1", timeout=0.2)
            self.assertIn("no reply", res)
            time.sleep(0.8)  # let the cancelled call unwind before the loop stops
        finally:
            loop.call_soon_threadsafe(loop.stop)
            t.join(5)
            loop.close()


if __name__ == "__main__":
    unittest.main()
