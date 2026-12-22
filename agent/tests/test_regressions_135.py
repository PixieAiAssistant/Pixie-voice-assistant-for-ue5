"""Regression tests for the QA report on 1.3.4 and the live-test notes (fixed in 1.3.5)."""

import _boot  # noqa: F401

import asyncio
import base64
import json
import os
import sys
import threading
import time
import unittest
from unittest import mock

import claude_agent as ca
import claude_tools
import config_loader
import resource_locks as rl
import ue_blueprint_tools as bpt
import ue_bridge
from job_manager import JobManager
from resource_locks import LockManager
from tool_router import ToolRouter


def run(coro):
    return asyncio.run(coro)


class LockMappingTest(unittest.TestCase):
    def test_template_list_is_read_only(self):  # BUG-09
        self.assertEqual(rl.tool_resources("ue_bp_template", {"template": "list"}), [])
        self.assertEqual(rl.tool_resources("ue_bp_template", {}), [])
        self.assertEqual(rl.tool_resources("ue_bp_template", {"template": "rotator", "blueprint_path": "/Game/A"}),
                         ["asset:/game/a"])

    def test_input_asset_path_and_save_all_and_play(self):  # BUG-20
        self.assertEqual(rl.tool_resources("ue_input", {"action": "create_action", "asset_path": "/Game/In/IA_Jump"}),
                         ["asset:/game/in/ia_jump"])
        self.assertEqual(rl.tool_resources("ue_save_level", {"save_all": True}), [rl.EDITOR])
        self.assertEqual(rl.tool_resources("ue_save_level", {"save_all": "false"}), [rl.LEVEL])
        self.assertEqual(rl.tool_resources("ue_play", {"action": "start"}), [rl.LEVEL])


class RouterRegressionTest(unittest.TestCase):
    def setUp(self):
        self.locks = LockManager()
        self.jobs = JobManager(self.locks)
        self.r = ToolRouter(None, self.locks, self.jobs)

    def tearDown(self):
        self.jobs.shutdown()

    def test_late_call_of_finished_task_is_refused(self):  # BUG-07
        calls = []
        self.r.register("ue_bp_graph_edit", lambda a: calls.append(a) or "✅ ok")
        res = run(self.r.dispatch("ue_bp_graph_edit", {"blueprint_path": "/Game/A"}, owner="claude:1"))
        self.assertIn("already finished", res)
        self.assertEqual(calls, [])
        self.assertFalse(self.locks.any_held(), "no orphan lock")

    def test_live_task_call_still_works(self):
        gate = threading.Event()
        job = self.jobs.submit("claude", "t", lambda j: (gate.wait(5), (True, "done"))[1], resources=["asset:/game/a"])
        self.r.register("ue_bp_graph_edit", lambda a: "✅ ok")
        try:
            res = run(self.r.dispatch("ue_bp_graph_edit", {"blueprint_path": "/Game/A"}, owner=job.owner))
            self.assertEqual(res, "✅ ok")
        finally:
            gate.set()
        self.jobs.wait(job.id, 5)
        self.assertFalse(self.locks.any_held())

    def test_cancelled_pixie_call_keeps_lock_until_worker_ends(self):  # BUG-06
        started, finish = threading.Event(), threading.Event()

        def slow(args):
            started.set()
            finish.wait(5)
            return "✅ done"

        self.r.register("ue_spawn_actor", slow)

        async def scenario():
            task = asyncio.ensure_future(self.r.dispatch("ue_spawn_actor", {"x": 1}))
            await asyncio.to_thread(started.wait, 5)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            held_after_cancel = self.locks.any_held()
            finish.set()
            for _ in range(100):
                if not self.locks.any_held():
                    break
                await asyncio.sleep(0.02)
            return held_after_cancel, self.locks.any_held()

        held_after_cancel, held_at_end = run(scenario())
        self.assertTrue(held_after_cancel, "Unreal is still being edited: Claude must not get the zone yet")
        self.assertFalse(held_at_end, "released when the edit really ended")

    def test_same_call_while_running_is_not_started_twice(self):
        count, gate = [], threading.Event()

        def slow(args):
            count.append(1)
            gate.wait(5)
            return "✅ spawned"

        self.r.register("ue_spawn_actor", slow)

        async def scenario():
            first = asyncio.ensure_future(self.r.dispatch("ue_spawn_actor", {"x": 1}))
            await asyncio.sleep(0.1)
            second = asyncio.ensure_future(self.r.dispatch("ue_spawn_actor", {"x": 1}))
            await asyncio.sleep(0.1)
            gate.set()
            return await first, await second

        first, second = run(scenario())
        self.assertEqual(first, "✅ spawned")
        self.assertIn("already running", second)
        self.assertEqual(len(count), 1)

    def test_unreal_down_answers_at_once(self):  # live note 2: Pixie repeated herself after the UE crash
        attempts = []
        self.r.register("ue_load_level", lambda a: attempts.append(1) or "❌ UE5 error: UE5 not found: Unreal Editor is not running")
        self.r.register("ue_list_actors", lambda a: attempts.append(2) or "✅ []")
        run(self.r.dispatch("ue_load_level", {"level_path": "/Game/A"}))
        res = run(self.r.dispatch("ue_list_actors", {}))
        self.assertIn("not reachable", res)
        self.assertIn("ONCE", res)
        self.assertEqual(attempts, [1])
        self.r._ue_down = (time.monotonic() - 60, "old")
        self.assertEqual(run(self.r.dispatch("ue_list_actors", {})), "✅ []", "recovers after the window")


class JobManagerRegressionTest(unittest.TestCase):
    def test_cancel_with_bad_id(self):  # BUG-12
        jobs = JobManager(LockManager())
        self.assertIn("No background task", jobs.cancel("abc"))
        self.assertIn("No such background task", claude_tools.background_tasks(
            {"action": "status", "task_id": "abc"}, jobs=jobs))
        self.assertIn("No background task", claude_tools.background_tasks(
            {"action": "cancel", "task_id": "abc"}, jobs=jobs))

    def test_cancel_before_process_is_registered_kills_it(self):  # BUG-08
        jobs = JobManager(LockManager())
        gate = threading.Event()
        job = jobs.submit("claude", "t", lambda j: (gate.wait(5), (True, ""))[1])
        jobs.cancel(job.id)
        proc = mock.MagicMock()
        with mock.patch("job_manager.kill_tree") as kill:
            self.assertFalse(jobs.attach_process(job, proc))
            kill.assert_called_once_with(proc)
        gate.set()
        jobs.wait(job.id, 5)
        self.assertEqual(job.state, "cancelled")

    def test_run_task_respects_early_cancel(self):  # BUG-08, claude_agent side
        job = mock.MagicMock(id=1, cancel_requested=True, progress=[], meta={})
        popen = mock.MagicMock()
        ok, text = ca.run_task(job, "claude", "task", {}, "", None, popen=popen)
        self.assertFalse(ok)
        self.assertIn("cancelled", text)
        popen.assert_not_called()

    def test_finished_jobs_are_pruned(self):  # BUG-21
        jobs = JobManager(LockManager(), max_parallel={"shell": 50})
        for i in range(130):
            job = jobs.submit("shell", f"j{i}", lambda j: (True, "ok"), announce=False)
            jobs.wait(job.id, 5)
        jobs.submit("shell", "last", lambda j: (True, "ok"), announce=False)
        self.assertLessEqual(len(jobs.list()), 102)

    def test_is_active_owner(self):
        jobs = JobManager(LockManager())
        gate = threading.Event()
        job = jobs.submit("claude", "t", lambda j: (gate.wait(5), (True, ""))[1])
        self.assertTrue(jobs.is_active_owner(job.owner))
        self.assertFalse(jobs.is_active_owner("claude:999"))
        self.assertFalse(jobs.is_active_owner("shell:" + str(job.id)))
        self.assertFalse(jobs.is_active_owner("pixie"))
        gate.set()
        jobs.wait(job.id, 5)
        self.assertFalse(jobs.is_active_owner(job.owner))


class ClaudeSafetyTest(unittest.TestCase):
    def test_secrets_never_reach_children(self):  # BUG-14
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "AIzaSECRET", "GOOGLE_API_KEY": "x", "PATH": "p"}):
            env = ca.child_env({})
            self.assertNotIn("GEMINI_API_KEY", env)
            self.assertNotIn("GOOGLE_API_KEY", env)
            self.assertEqual(env.get("PATH"), "p")
            self.assertNotIn("GEMINI_API_KEY", ca.scrub_env())

    def test_engine_folder_is_read_only(self):  # BUG-15
        engine = _boot.tmpdir("UE_5.8")
        cmd = ca.build_command("claude", {}, None, "sys.md", [str(engine)])
        self.assertIn("--disallowedTools", cmd)
        denied = cmd[cmd.index("--disallowedTools") + 1:]
        rule = ca._rule_path(str(engine))
        self.assertTrue(rule.startswith("//"), rule)
        self.assertIn(f"Edit({rule}/**)", denied)
        self.assertIn(f"Write({rule}/**)", denied)
        self.assertNotIn("\\", rule)
        self.assertIn("--add-dir", cmd)
        self.assertEqual(ca._rule_path("D:\\UE_5.8\\"), "//d/UE_5.8") if os.name == "nt" else None
        self.assertIn("READ-ONLY", ca.SYSTEM_APPEND)

    def test_install_script_is_hidden_and_reports_stages(self):  # live note 3 (now without a console)
        cmd = ca.encoded_powershell(ca.INSTALL_SCRIPT)
        self.assertEqual(cmd[-2], "-EncodedCommand")
        text = base64.b64decode(cmd[-1]).decode("utf-16-le")
        self.assertIn("irm https://claude.ai/install.ps1", text)
        self.assertLess(text.index("'PIXIE:check'"), text.index("irm https://"), "reports the check stage first")
        self.assertIn("PIXIE:version:", text)
        self.assertIn("PIXIE:done:", text)
        self.assertIn("PIXIE:error:region", text)
        self.assertIn("UTF8Encoding", text, "powershell output must be UTF-8 whatever the system code page is")
        self.assertNotIn("Read-Host", text, "nothing waits for a key press: there is no window to close")

    def test_delegation_asks_first(self):
        self.assertIn("ASK FIRST", claude_tools.DELEGATION_PROMPT)

    def test_zone_without_project_dir_is_not_cwd(self):  # BUG-13
        zone = claude_tools.zone_for({"files": "Source\\A.cpp", "kind": "cpp"}, "")
        self.assertIn("file:source/a.cpp", zone)
        self.assertIn(rl.BUILD, zone)
        self.assertFalse(any(os.getcwd().replace("\\", "/").lower() in z for z in zone))

    def test_stale_not_ready_status_is_rechecked(self):  # BUG-17
        calls = []

        def fake(config, use_cache=True, **kw):
            calls.append(use_cache)
            return ca.ClaudeStatus("not_logged_in" if use_cache else "ready", "claude")

        jobs = JobManager(LockManager())
        with mock.patch.object(ca, "check_status", side_effect=fake):
            res = claude_tools.delegate({"task": "Write a C++ component that rotates the actor."},
                                        config={"heavy_provider": "claude"},
                                        jobs=jobs, context=lambda: {}, runner=lambda *a: (True, "ok"))
        self.assertEqual(calls, [True, False])
        self.assertTrue(res.startswith("✅"), res)
        jobs.shutdown()


class ConfigRegressionTest(unittest.TestCase):
    def test_bad_config_version_does_not_crash(self):  # BUG-11
        for raw in ("v2", "abc", None, 2, "2"):
            data = {"config_version": raw, "live_model": "x"}
            config_loader._migrate(data)
            self.assertEqual(data["config_version"], config_loader.CONFIG_VERSION)


class BlueprintToolRegressionTest(unittest.TestCase):
    def test_two_new_links_from_one_wired_event(self):  # BUG-10
        nodes = [{"id": "E", "event": "ReceiveBeginPlay", "pos": [0, 0], "title": "BeginPlay",
                  "pins": [{"n": "then", "d": "out", "t": "exec", "to": ["OLD.execute"]}]}]
        ops = [{"op": "add_node", "ref": "ev", "kind": "event", "event": "BeginPlay"},
               {"op": "add_node", "ref": "p1", "kind": "call_function"},
               {"op": "add_node", "ref": "p2", "kind": "call_function"},
               {"op": "connect", "from": "ev.then", "to": "p1.execute"},
               {"op": "connect", "from": "ev.then", "to": "p2.execute"}]
        out, notes = bpt.protect_existing_links(ops, lambda: nodes)
        connects = [(o["from"], o["to"]) for o in out if o["op"] == "connect"]
        froms = [f for f, _ in connects]
        self.assertEqual(froms.count("ev.then"), 1, "the event output is wired exactly once")
        targets = {t for _, t in connects}
        self.assertTrue({"OLD.execute", "p1.execute", "p2.execute"} <= targets)
        self.assertEqual(len(froms), len(set(froms)), "every exec output holds one link")
        refs = {o.get("ref") for o in out if o.get("op") == "add_node"}
        for f, _ in connects:
            self.assertIn(f.split(".")[0], refs | {"ev"})

    def test_level_is_not_a_blueprint(self):  # live note 1
        res = bpt.ue_bp_create({"asset_path": "/Game/FirstPerson/Maps/Lvl_NewArena"})
        self.assertIn("ue_load_level", res)
        self.assertIn("create=true", res)
        res = bpt.ue_bp_create({"asset_path": "/Game/X/Arena", "parent_class": "World"})
        self.assertTrue(res.startswith("❌"))

    def test_auto_install_note_survives_fallback(self):  # BUG-16
        note = "❌ plugin missing\n[Pixie auto-install of PixieBridge: copied, restart the editor]"
        self.assertTrue(bpt._keep_install_note(note, "✅ fallback").endswith("restart the editor]"))
        self.assertEqual(bpt._keep_install_note("❌ plugin missing", "✅ fallback"), "✅ fallback")


class IsolatedScriptTest(unittest.TestCase):
    def test_script_variables_do_not_stay_in_main(self):  # live note 2: "World Memory Leaks"
        fake_unreal = mock.MagicMock()
        script = ue_bridge.build_remote_script("leaked_actor = 42\nprint('ran', leaked_actor)", transact=False)
        shared = {"__name__": "__main__", "__builtins__": __builtins__}
        with mock.patch.dict(sys.modules, {"unreal": fake_unreal}):
            exec(compile(script, "<test>", "exec"), shared)
        self.assertNotIn("leaked_actor", shared)
        self.assertFalse([k for k in shared if k.startswith("__pixie")], "the runner removes itself")

    def test_errors_still_propagate(self):
        script = ue_bridge.build_remote_script("raise ValueError('boom')", transact=False)
        with mock.patch.dict(sys.modules, {"unreal": mock.MagicMock()}):
            with self.assertRaises(ValueError):
                exec(compile(script, "<test>", "exec"), {"__name__": "__main__"})

    def test_load_level_script_supports_create(self):
        import ue_tools
        self.assertIn("new_level_from_template", ue_tools.LOAD_LEVEL_SCRIPT)
        self.assertIn("_gc.collect()", ue_tools.LOAD_LEVEL_SCRIPT)


if __name__ == "__main__":
    unittest.main()
