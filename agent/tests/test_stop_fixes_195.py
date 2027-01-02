"""Stop the second brain reliably (1.9.5): the console never freezes on a big transcript, and Stop really
interrupts an OpenRouter request / MCP call / retry wait instead of letting the task run to the end."""

import _boot  # noqa: F401

import json
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import brain_console
import claude_tools
import content_tools
import localization as loc
import openrouter_agent as orr
import tool_router
from job_manager import Job, JobManager, kill_tree
from resource_locks import LockManager

AGENT = Path(__file__).resolve().parent.parent


class _Response:
    def __init__(self, payload):
        self._data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")

    def read(self):
        return self._data

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def chat_reply(content=None, tool_calls=None, usage=None):
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {"choices": [{"message": message, "finish_reason": "stop"}], "usage": usage or {"cost": 0.001}}


def tool_call(name, args, call_id="c1"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class SlowHttp:
    """Blocks inside the network call until released; records whether the request was made."""

    def __init__(self, response=None, error=None, started=None, gate=None):
        self.response = response
        self.error = error
        self.started = started or threading.Event()
        self.gate = gate or threading.Event()
        self.calls = 0

    def __call__(self, request, timeout):
        self.calls += 1
        self.started.set()
        self.gate.wait(5)
        if self.error is not None:
            raise self.error
        return _Response(self.response)


class ConsoleRenderBudgetTest(unittest.TestCase):
    class FakeText:
        def __init__(self):
            self.inserted = []
            self.pending = False

        def delete(self, *args):
            if args and args[0] == "pending_line.first":
                self.pending = False

        def tag_ranges(self, tag):
            return ("x", "y") if tag == "pending_line" and self.pending else ()

        def insert(self, index, text, tags=None):
            self.inserted.append((text, tags))
            if isinstance(tags, tuple) and "pending_line" in tags:
                self.pending = True

        def see(self, index):
            pass

    def test_a_big_hidden_transcript_is_drawn_in_slices(self):
        job = Job(3, "openrouter", "long task", [])
        for i in range(200):
            job.add_event("system", f"line {i}")
        drawn = []
        console = object.__new__(brain_console.BrainConsole)
        console.text = self.FakeText()
        console.scroll = SimpleNamespace(last=0.0)
        console.rendered = 0
        console.rendered_version = -1
        console._last_assistant = ""
        console._put_event = lambda _job, ev: drawn.append(ev)
        brain_console.BrainConsole._render_events(console, job)
        self.assertGreater(len(drawn), 0)
        self.assertLessEqual(len(drawn), brain_console.RENDER_MAX_EVENTS)
        self.assertLess(len(drawn), 200, "the first tick must not draw the whole transcript")
        self.assertNotEqual(console.rendered_version, job.version, "not caught up yet")
        for _ in range(50):
            if console.rendered_version == job.version:
                break
            brain_console.BrainConsole._render_events(console, job)
        self.assertEqual(console.rendered, 200)
        self.assertEqual(console.rendered_version, job.version)
        self.assertEqual([e["text"] for e in drawn], [f"line {i}" for i in range(200)])

    def test_event_text_is_capped_and_stopping_state_is_visible(self):
        job = Job(4, "openrouter", "t", [])
        job.add_event("assistant", "x" * (Job.MAX_EVENT_CHARS + 500))
        self.assertEqual(len(job.events[-1]["text"]), Job.MAX_EVENT_CHARS)
        self.assertTrue(job.events[-1]["text"].endswith("…"))
        job.state = "running"
        job.cancel_requested = True
        self.assertEqual(brain_console.BrainConsole._job_state_key(job), "stopping")
        self.assertIn("stopping", brain_console.STATE_COLORS)

    def test_console_localization_has_stopping_keys(self):
        for lang, texts in loc._BRAIN.items():
            self.assertTrue(texts.get("brain_stopping", "").strip(), lang)
            self.assertTrue(texts.get("brain_state_stopping", "").strip(), lang)


class OpenRouterStopTest(unittest.TestCase):
    def setUp(self):
        orr.forget_status()
        self.root = _boot.tmpdir("stop195")
        self.cfg = {"openrouter_api_key": "sk-or-test-key", "openrouter_model": "m/x",
                    "openrouter_max_turns": 10, "openrouter_max_cost_usd": 1.0, "openrouter_timeout_min": 5}

    def job(self):
        return Job(7, "openrouter", "task", [])

    def test_stop_during_a_silent_request_returns_at_once(self):
        started, gate = threading.Event(), threading.Event()
        http = SlowHttp(chat_reply("finished after all"), started=started, gate=gate)
        job = self.job()
        result = {}

        def run():
            result["ok"], result["text"] = orr.run_task(job, "m/x", "TASK", self.cfg, str(self.root), None)

        with mock.patch.object(orr, "_urlopen", http):
            worker = threading.Thread(target=run, daemon=True)
            worker.start()
            self.assertTrue(started.wait(2), "the request did not start")
            job.cancel_requested = True
            stopped_at = time.monotonic()
            worker.join(2.0)
            elapsed = time.monotonic() - stopped_at
            gate.set()
        self.assertFalse(worker.is_alive(), "Stop must not wait for the OpenRouter answer")
        self.assertLess(elapsed, 1.0)
        self.assertEqual((result.get("ok"), result.get("text")), (False, "cancelled by the user"))
        self.assertEqual(http.calls, 1, "no further turns after Stop")

    def test_stop_after_the_answer_does_not_run_its_tool_calls(self):
        started, gate = threading.Event(), threading.Event()
        target = self.root / "barrel.txt"
        answer = chat_reply(None, tool_calls=[tool_call("write_file",
                                                        {"path": str(target), "content": "barrel"})])
        http = SlowHttp(answer, started=started, gate=gate)
        job = self.job()
        result = {}

        def run():
            result["ok"], result["text"] = orr.run_task(job, "m/x", "TASK", self.cfg, str(self.root), None)

        with mock.patch.object(orr, "_urlopen", http):
            worker = threading.Thread(target=run, daemon=True)
            worker.start()
            self.assertTrue(started.wait(2))
            job.cancel_requested = True
            gate.set()
            worker.join(2.0)
        self.assertFalse(worker.is_alive())
        self.assertEqual((result.get("ok"), result.get("text")), (False, "cancelled by the user"))
        self.assertFalse(target.exists(), "a tool call from an answer that arrived after Stop must not run")

    def test_stop_interrupts_a_retry_wait(self):
        started = threading.Event()
        http = SlowHttp(error=urllib.error.URLError("network down"), started=started)
        http.gate.set()   # the failure itself returns immediately; the 1 s retry wait must be interrupted
        job = self.job()
        result = {}

        def run():
            result["ok"], result["text"] = orr.run_task(job, "m/x", "TASK", self.cfg, str(self.root), None)

        with mock.patch.object(orr, "_urlopen", http):
            worker = threading.Thread(target=run, daemon=True)
            worker.start()
            self.assertTrue(started.wait(2))
            job.cancel_requested = True
            stopped_at = time.monotonic()
            worker.join(1.0)
            elapsed = time.monotonic() - stopped_at
        self.assertFalse(worker.is_alive(), "Stop must wake the retry sleep")
        self.assertLess(elapsed, 0.6)
        self.assertEqual((result.get("ok"), result.get("text")), (False, "cancelled by the user"))
        self.assertEqual(http.calls, 1, "no retry after Stop")

    def test_stop_during_mcp_handshake_is_reported_as_cancelled(self):
        started, gate = threading.Event(), threading.Event()
        http = SlowHttp({"jsonrpc": "2.0", "id": 1, "result": {}}, started=started, gate=gate)
        job = self.job()
        result = {}
        mcp = {"url": "http://127.0.0.1:9/mcp", "token": "tok"}

        def run():
            result["ok"], result["text"] = orr.run_task(job, "m/x", "TASK", self.cfg, str(self.root), mcp)

        with mock.patch.object(orr, "_urlopen", http):
            worker = threading.Thread(target=run, daemon=True)
            worker.start()
            self.assertTrue(started.wait(2))
            job.cancel_requested = True
            stopped_at = time.monotonic()
            worker.join(2.0)
            elapsed = time.monotonic() - stopped_at
            gate.set()
        self.assertFalse(worker.is_alive())
        self.assertLess(elapsed, 1.0)
        self.assertEqual((result.get("ok"), result.get("text")), (False, "cancelled by the user"))

    def test_job_manager_cancel_releases_a_slow_openrouter_job(self):
        started, gate = threading.Event(), threading.Event()
        http = SlowHttp(chat_reply("done"), started=started, gate=gate)
        jm = JobManager(LockManager())
        result = {}

        def run(job):
            ok, text = orr.run_task(job, "m/x", "TASK", self.cfg, str(self.root), None)
            result["value"] = (ok, text)
            return ok, text

        with mock.patch.object(orr, "_urlopen", http):
            job = jm.submit("openrouter", "barrel task", run)
            self.assertTrue(started.wait(2))
            stopped_at = time.monotonic()
            message = jm.cancel(job.id)
            cancel_elapsed = time.monotonic() - stopped_at
            gate.set()
            finished = jm.wait(job.id, 2.0)
        self.assertLess(cancel_elapsed, 0.5, "the Stop handler itself must not block")
        self.assertIn("cancelled", message)
        self.assertIsNotNone(finished)
        self.assertEqual(job.state, "cancelled")
        self.assertEqual(result.get("value"), (False, "cancelled by the user"))

    def test_toolbox_runs_nothing_after_stop(self):
        job = self.job()
        job.cancel_requested = True
        target = self.root / "late.txt"
        box = orr.Toolbox(str(self.root), config={}, job=job)
        result = box.call("write_file", {"path": str(target), "content": "late"})
        self.assertTrue(result.startswith("❌ cancelled"), result)
        self.assertFalse(target.exists())


class KillAndUninstallTest(unittest.TestCase):
    def test_taskkill_refusal_falls_back_to_proc_kill(self):
        proc = mock.MagicMock()
        proc.poll.return_value = None
        with mock.patch("job_manager.subprocess.run",
                        return_value=SimpleNamespace(returncode=1)):
            kill_tree(proc)
        proc.kill.assert_called_once()

    def test_dashboard_stop_is_bounded_and_off_the_tk_thread(self):
        src = (AGENT / "app_shell.py").read_text(encoding="utf-8")
        body = src[src.index("def _kill_agent_tree"):src.index("class Dashboard")]
        self.assertIn("timeout=10", body)
        self.assertIn("proc.kill()", body)
        self.assertNotIn("os.kill(", body)
        self.assertNotIn("def _kill_all_pixie_agents", src)
        stop = src[src.index("def _stop_agent"):src.index("def _poll_agent")]
        self.assertIn("threading.Thread(target=_kill_agent_tree", stop)

    def test_voice_cancel_tool_does_not_block_the_event_loop(self):
        src = (AGENT / "main.py").read_text(encoding="utf-8")
        line = next(ln for ln in src.splitlines() if 'r.register("background_tasks"' in ln)
        self.assertNotIn("inline", line, "cancelling from voice runs taskkill and must be in a worker thread")

    def test_uninstall_removes_memory_but_updates_keep_it(self):
        iss = (AGENT.parent / "installer" / "installer.iss").read_text(encoding="utf-8")
        uninstall = iss.split("[UninstallDelete]", 1)[1].split("[Code]", 1)[0]
        install_delete = iss.split("[InstallDelete]", 1)[1].split("[Files]", 1)[0]
        self.assertIn('Type: filesandordirs; Name: "{app}\\memory"', uninstall)
        self.assertNotIn("memory", install_delete, "an update must not wipe Pixie's memory")

    def test_prompt_does_not_turn_a_bare_word_into_a_task_and_demands_a_real_cancel(self):
        prompt = claude_tools.DELEGATION_PROMPT
        self.assertIn("bare noun", prompt)
        self.assertIn("NOT a task", prompt)
        self.assertIn("background_tasks", prompt)
        self.assertIn("action=cancel", prompt)
        self.assertIn("EXACTLY what task", prompt)


class StopHoverAndLockTest(unittest.TestCase):
    def test_stop_hover_updates_the_item_without_redrawing(self):
        calls = []

        class Composer:
            cursor = ""

            def configure(self, **kw):
                if "cursor" in kw:
                    Composer.cursor = kw["cursor"]

            def itemconfigure(self, item, **kw):
                calls.append((item, kw))

        d = object.__new__(brain_console.BrainConsole)
        d.stop_hover = False
        d.composer = Composer()
        d._stop_item = 7
        d._stop_d = 30
        d._photo = lambda key, make: object()
        brain_console.BrainConsole._stop_hover(d, True)
        brain_console.BrainConsole._stop_hover(d, True)   # repeated Enter from Tk must be a no-op
        self.assertEqual(len(calls), 1, "hover must not rebuild the composer (it used to loop forever)")
        self.assertEqual(calls[0][0], 7)
        self.assertEqual(Composer.cursor, "hand2")
        brain_console.BrainConsole._stop_hover(d, False)
        self.assertEqual(len(calls), 2)
        self.assertEqual(Composer.cursor, "")

    def test_reason_hover_updates_only_the_text_colour(self):
        calls = []

        class Composer:
            def itemconfigure(self, item, **kw):
                calls.append((item, kw))

        d = object.__new__(brain_console.BrainConsole)
        d.reason_hover = False
        d.composer = Composer()
        d._reason_item = 9
        brain_console.BrainConsole._reason_hover(d, True)
        brain_console.BrainConsole._reason_hover(d, True)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]["fill"], brain_console.ACCENT_HI)
        brain_console.BrainConsole._reason_hover(d, False)
        self.assertEqual(calls[1][1]["fill"], brain_console.TEXT_DIM)

    def test_poll_keeps_running_after_a_transient_tcl_error(self):
        scheduled = []

        class Win:
            @staticmethod
            def winfo_viewable():
                raise brain_console.tk.TclError("transient")

            @staticmethod
            def after(ms, fn):
                scheduled.append((ms, fn))

        d = object.__new__(brain_console.BrainConsole)
        d.win = Win()
        d._run_pending = lambda: None
        brain_console.BrainConsole._poll(d)
        self.assertEqual(len(scheduled), 1, "a TclError must not stop the poll loop (the window would freeze)")

    def test_job_list_is_lock_free_for_the_ui_thread(self):
        import threading

        jm = JobManager(LockManager())
        acquired, release = threading.Event(), threading.Event()

        def hold():
            with jm._lock:
                acquired.set()
                release.wait(2)

        t = threading.Thread(target=hold, daemon=True)
        t.start()
        self.assertTrue(acquired.wait(1))
        started = time.monotonic()
        self.assertEqual(jm.list(), [])
        self.assertLess(time.monotonic() - started, 0.2, "list() must not wait for a job thread's lock")
        release.set()
        t.join(1)


class ToolCancelTest(unittest.TestCase):
    def test_router_exposes_owner_cancel_to_worker_tools(self):
        class Jobs:
            @staticmethod
            def is_active_owner(owner):
                return True

            @staticmethod
            def is_cancelled_owner(owner):
                return owner == "openrouter:5"

        r = tool_router.ToolRouter(job_manager=Jobs())
        self.assertTrue(r._owner_cancelled("openrouter:5"))
        self.assertFalse(r._owner_cancelled("openrouter:6"))
        self.assertFalse(r._owner_cancelled(tool_router.PIXIE))

    def test_blender_does_not_start_when_its_task_was_stopped(self):
        token = tool_router.current_cancel.set(lambda: True)
        try:
            with mock.patch.object(content_tools, "find_blender", return_value="C:/Blender/blender.exe"):
                with self.assertRaises(RuntimeError) as ctx:
                    content_tools.run_blender("bpy.ops.mesh.primitive_cube_add()",
                                              output=str(_boot.tmpdir("blcancel") / "x.fbx"), config={})
        finally:
            tool_router.current_cancel.reset(token)
        self.assertIn("cancelled", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
