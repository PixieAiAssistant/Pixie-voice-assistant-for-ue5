"""Synthetic regression tests for shared second-brain session lifecycle."""
import threading
from types import SimpleNamespace
from unittest import mock

import pytest
from job_manager import Job, JobManager
from resource_locks import LockManager
import claude_tools as ct


@pytest.mark.parametrize("provider", ["claude", "codex", "gemini", "opencode", "openrouter"])
def test_failed_provider_does_not_restart_for_queued_input(provider):
    calls = []
    job = Job(1, provider, "test", [])

    def runner(job, cli, prompt, cfg, cwd, endpoint, dirs, **extra):
        calls.append(prompt)
        job.meta["session_id"] = "session"
        job.meta["_messages"] = [{"role": "user", "content": prompt}]
        job.push_message("correct the next step")
        return False, "limit reached"

    status = SimpleNamespace(model="fake", cli="fake")
    work = ct._make_work(provider, status, {}, {}, None, runner, "first")
    assert work(job) == (False, "limit reached")
    assert calls == ["first"]
    assert not job.accepting_input and not job.inbox
    assert any(e.get("undelivered") and "correct the next step" in e["text"] for e in job.events)


def test_event_sequences_survive_cap_and_result_elapsed_is_frozen():
    job = Job(1, "codex", "test", [])
    for i in range(job.MAX_EVENTS + 2):
        job.add_event("tool", str(i))
    assert len(job.events) == job.MAX_EVENTS
    assert [e["seq"] for e in job.events] == list(range(3, job.MAX_EVENTS + 3))

    manager = JobManager(LockManager())
    job = manager.submit("codex", "first", lambda j: (True, "done"), user_message="start")
    manager.wait(job.id)
    first_result = job.events[-1]
    assert first_result["run_number"] == 1 and first_result["elapsed_sec"] >= 0
    job.meta.update(_shown_start=True, _shown_end=True, timed_out=True, run_cfg={"model": "old"})
    job.add_progress("stale step")
    checked = []

    def second(j):
        checked.append((list(j.progress), dict(j.meta), list(j.events)))
        return True, "second"

    assert manager.resume(job.id, second, user_message="followup", expected_run=1, clear_run_cfg=True) is job
    manager.wait(job.id)
    progress, meta, events = checked[0]
    assert progress == [] and meta["run_cfg"] == {}
    assert not any(key in meta for key in ("_shown_start", "_shown_end", "timed_out"))
    assert events[-1]["kind"] == "user" and events[-1]["text"] == "followup"
    assert events[-1]["run_number"] == 2
    assert job.events[-1]["run_number"] == 2
    assert job.events[1] == first_result
    assert isinstance(manager.resume(job.id, second, user_message="stale", expected_run=1), str)
    assert not any(e["text"] == "stale" for e in job.events)


def test_console_rejects_stale_session_and_no_new_provider_called():
    manager = JobManager(LockManager())
    with mock.patch.dict(ct._console, clear=True):
        ct.configure_console(config=lambda: {}, jobs=manager, context=lambda: {}, mcp=lambda: None)
        with mock.patch.object(ct, "start_task") as start:
            ok, _, job = ct.console_send("mistargeted command", job_id=999)
        assert not ok and job is None
        start.assert_not_called()


def test_initial_message_exists_when_runner_starts_and_delegated_source_persists():
    manager = JobManager(LockManager())
    status = SimpleNamespace(model="fake", cli="fake")
    for direct in (True, False):
        seen = []
        def runner(job, cli, prompt, cfg, cwd, endpoint, dirs):
            seen.extend(job.events)
            job.add_event("assistant", "answered")
            return True, "done"
        job, _ = ct.start_task("claude", "create something", {"kind": "analysis"}, config={}, jobs=manager,
                               context=lambda: {}, runner=runner, status_check=lambda cfg: SimpleNamespace(ready=True, cli="fake"),
                               direct=direct)
        manager.wait(job.id)
        assert seen[0]["kind"] == "user" and seen[0]["text"] == "create something"
        assert seen[0]["source"] == ("" if direct else "pixie")


def test_cancelled_queued_job_keeps_unsent_message_and_result():
    manager = JobManager(LockManager(), max_parallel={"codex": 0})
    job = manager.submit("codex", "test", lambda j: (True, "never run"), user_message="start")
    assert job.state == "queued" and job.push_message("extra correction")
    manager.cancel(job.id)
    assert job.state == "cancelled" and not job.inbox
    assert job.events[-2]["undelivered"] and "extra correction" in job.events[-2]["text"]
    assert job.events[-1]["kind"] == "result" and job.events[-1]["state"] == "cancelled"
