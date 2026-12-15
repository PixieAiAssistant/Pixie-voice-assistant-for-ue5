import _boot  # noqa: F401

import subprocess
import sys
import threading
import time
import unittest

from job_manager import Job, JobManager
from resource_locks import Conflict, LockManager


def blocker():
    """A runner that waits for an event; returns (runner, event)."""
    ev = threading.Event()

    def run(job):
        ev.wait(10)
        return True, f"done {job.id}"

    return run, ev


class JobManagerTest(unittest.TestCase):
    def setUp(self):
        self.locks = LockManager()
        self.jm = JobManager(self.locks)

    def tearDown(self):
        self.jm.shutdown()

    def test_run_and_announce(self):
        job = self.jm.submit("claude", "t", lambda j: (True, "all good"), resources=["/Game/A"])
        self.assertIsInstance(job, Job)
        self.jm.wait(job.id, 5)
        self.assertEqual(job.state, "done")
        self.assertFalse(self.locks.any_held(), "locks released after the job")
        ann = self.jm.take_announcements()
        self.assertEqual(len(ann), 1)
        self.assertIn("all good", ann[0])
        self.assertEqual(self.jm.take_announcements(), [])

    def test_failed_and_exception(self):
        j1 = self.jm.submit("shell", "a", lambda j: (False, "bad"), announce=False)
        j2 = self.jm.submit("shell", "b", lambda j: 1 / 0, announce=False)
        self.jm.wait(j1.id, 5)
        self.jm.wait(j2.id, 5)
        self.assertEqual(j1.state, "failed")
        self.assertEqual(j2.state, "failed")
        self.assertIn("internal error", j2.result)
        notes = self.jm.take_notes()
        self.assertEqual(len(notes), 2)
        self.assertTrue(all("FAILED" in n for n in notes))

    def test_parallel_limit_queues(self):
        run, ev = blocker()
        a = self.jm.submit("claude", "a", run)
        b = self.jm.submit("claude", "b", run)
        time.sleep(0.1)
        self.assertEqual(a.state, "running")
        self.assertEqual(b.state, "queued", "only one claude task at a time by default")
        ev.set()
        self.jm.wait(a.id, 5)
        self.jm.wait(b.id, 5)
        self.assertEqual(b.state, "done")

    def test_zone_conflict_queues_then_starts(self):
        self.jm.max_parallel["claude"] = 4
        run, ev = blocker()
        a = self.jm.submit("claude", "a", run, resources=["/Game/BP"])
        b = self.jm.submit("claude", "b", run, resources=["/Game/BP/BP_Hero"])
        c = self.jm.submit("claude", "c", run, resources=["/Game/Other"])
        time.sleep(0.1)
        self.assertEqual((a.state, b.state, c.state), ("running", "queued", "running"))
        self.assertIn("waiting", b.progress[-1])
        ev.set()
        for j in (a, b, c):
            self.jm.wait(j.id, 5)
        self.assertEqual(b.state, "done")

    def test_no_queue_returns_conflict(self):
        run, ev = blocker()
        self.jm.submit("claude", "a", run, resources=["ue:level"])
        time.sleep(0.05)
        res = self.jm.submit("claude", "b", run, resources=["ue:level"], queue_if_busy=False)
        self.assertIsInstance(res, Conflict)
        ev.set()

    def test_external_lock_blocks_until_released(self):
        self.locks.hold("pixie:active:1", ["/Game/X"])
        job = self.jm.submit("claude", "a", lambda j: (True, "ok"), resources=["/Game/X"])
        time.sleep(0.05)
        self.assertEqual(job.state, "queued")
        self.locks.release("pixie:active:1")
        self.jm._schedule()
        self.jm.wait(job.id, 5)
        self.assertEqual(job.state, "done")

    def test_cancel_queued(self):
        run, ev = blocker()
        a = self.jm.submit("claude", "a", run)
        b = self.jm.submit("claude", "b", run)
        self.assertIn("cancelled", self.jm.cancel(b.id))
        self.assertEqual(b.state, "cancelled")
        ev.set()
        self.jm.wait(a.id, 5)
        self.assertIn("already", self.jm.cancel(b.id))
        self.assertIn("No background task", self.jm.cancel(999))

    def test_cancel_running_kills_process(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])

        def waiter(job):
            proc.wait()
            return False, "killed"

        job = self.jm.adopt("shell", "sleep", proc, waiter, resources=["file:c:/tmp/x"])
        self.assertTrue(self.locks.any_held())
        self.jm.cancel(job.id)
        self.jm.wait(job.id, 15)
        self.assertEqual(job.state, "cancelled")
        self.assertIsNotNone(proc.poll())
        self.assertFalse(self.locks.any_held())
        self.assertEqual(self.jm.take_announcements(), [], "a cancelled job is not announced")
        self.assertEqual(len(self.jm.take_notes()), 1)

    def test_requeue_announcements_order(self):
        self.jm.requeue_announcements(["x"])
        self.jm.requeue_announcements(["y"])
        self.assertEqual(self.jm.take_announcements(), ["y", "x"])

    def test_listeners_and_short(self):
        events = []
        self.jm.subscribe(lambda j: events.append(j.state))
        self.jm.subscribe(lambda j: 1 / 0)  # a broken listener must not break anything

        def run(job):
            job.add_progress("  step   one ")
            return True, "r"

        job = self.jm.submit("claude", "t", run)
        self.jm.wait(job.id, 5)
        time.sleep(0.05)
        self.assertIn("done", events)
        short = job.short()
        self.assertEqual(short["result"], "r")
        self.assertEqual(list(job.progress), ["step one"])

    def test_many_concurrent_submits(self):
        self.jm.max_parallel["shell"] = 8
        jobs = []
        lock = threading.Lock()

        def submit(i):
            j = self.jm.submit("shell", f"s{i}", lambda job: (True, "ok"), announce=False)
            with lock:
                jobs.append(j)

        threads = [threading.Thread(target=submit, args=(i,)) for i in range(40)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        for j in jobs:
            self.jm.wait(j.id, 10)
        self.assertEqual(len({j.id for j in jobs}), 40)
        self.assertTrue(all(j.state == "done" for j in jobs))
        self.assertEqual(len(self.jm.take_notes()), 40)


if __name__ == "__main__":
    unittest.main()
