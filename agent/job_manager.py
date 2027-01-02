"""Background jobs: work that must not freeze the voice dialog.

Kinds today:
  claude      a heavy task delegated to Claude Code (claude_agent.py). Announced by voice when it ends.
  openrouter  a heavy task delegated to an OpenRouter model (openrouter_agent.py). Announced the same way.
  shell       a terminal command that did not finish within a few seconds. Its output is kept, and a short
              note goes to Pixie with her next tool result (no spoken interruption).

Each job holds resource locks (resource_locks.py) for its whole life, so Pixie cannot change what
the job is working on. Jobs whose zone is busy wait in the queue and start by themselves.
The manager is thread-safe and has no dependencies on Gemini/Tk/Unreal (fully unit-testable).
"""

from __future__ import annotations

import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from resource_locks import Conflict, LockManager, locks as _default_locks

ACTIVE_STATES = ("queued", "running")
FINAL_STATES = ("done", "failed", "cancelled")
# The second-brain job kinds and how they are named in reports and on the panel.
HEAVY_JOB_LABELS = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini CLI", "opencode": "OpenCode",
                    "openrouter": "OpenRouter"}


@dataclass
class Job:
    id: int
    kind: str
    title: str
    resources: list[str]
    runner: Callable[["Job"], tuple[bool, str]] | None = None
    announce: bool = True
    state: str = "queued"
    created: float = field(default_factory=time.time)
    started: float = 0.0
    finished: float = 0.0
    result: str = ""
    progress: deque = field(default_factory=lambda: deque(maxlen=40))
    meta: dict = field(default_factory=dict)
    proc: subprocess.Popen | None = None
    cancel_requested: bool = False
    cancel_reason: str = ""  # user or shutdown; only explicit cancellation may discard recovery data
    run_number: int = 1
    accepting_input: bool = True
    _inbox_lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    # The live transcript shown in the heavy-model console (brain_console.py): what the model said, which
    # tools it called and what came back, plus the user's own messages. Appends are atomic in CPython,
    # so the console thread reads it without a lock; `version` changes on every append.
    events: list = field(default_factory=list)
    inbox: deque = field(default_factory=deque)   # messages typed in the console while the job runs
    version: int = 0
    event_seq: int = 0

    MAX_EVENTS = 3000
    MAX_EVENT_CHARS = 12000   # one transcript line: keeps a huge model/tool output from freezing the console

    @property
    def owner(self) -> str:
        base = f"{self.kind}:{self.id}"
        return base if self.run_number == 1 else f"{base}@{self.run_number}"

    @property
    def active(self) -> bool:
        return self.state in ACTIVE_STATES

    def add_progress(self, line: str) -> None:
        line = " ".join(str(line or "").split())
        if line:
            self.progress.append(line[:300])

    def add_event(self, kind: str, text: str = "", **extra) -> None:
        """One transcript entry. kind: user | assistant | thinking | tool | tool_result | system | error | result."""
        value = str(text or "")
        if len(value) > self.MAX_EVENT_CHARS:
            value = value[: self.MAX_EVENT_CHARS - 1] + "…"
        with self._inbox_lock:
            self.event_seq += 1
            entry = {"kind": str(kind), "text": value, "ts": time.time()}
            entry.update(extra)
            entry.update(seq=self.event_seq, run_number=self.run_number)
            self.events.append(entry)
            if len(self.events) > self.MAX_EVENTS:
                del self.events[:len(self.events) - self.MAX_EVENTS]
            self.version += 1

    def push_message(self, text: str, expected_run: int | None = None) -> bool:
        """Accept only while this run can still receive input."""
        text = str(text or "").strip()
        with self._inbox_lock:
            if (not text or self.cancel_requested or not self.active or not self.accepting_input
                    or (expected_run is not None and self.run_number != expected_run)):
                return False
            self.inbox.append(text)
            self.add_event("user", text)
            return True

    def take_messages(self) -> list[str]:
        with self._inbox_lock:
            out = list(self.inbox)
            self.inbox.clear()
            return out

    def requeue_messages(self, messages: list[str], run_number: int) -> None:
        """Restore accepted but unsent messages; never cross into a resumed run."""
        with self._inbox_lock:
            if self.run_number == run_number and self.active:
                self.inbox.extendleft(reversed(messages))

    def final_messages(self, can_continue: bool) -> list[str]:
        """Atomically close the input gate if no follow-up can be started."""
        with self._inbox_lock:
            out = self.take_messages()
            if not out or not can_continue or self.cancel_requested:
                self.accepting_input = False
            return out

    def report_undelivered(self, messages: list[str]) -> None:
        """Keep the exact contents visible and distinguish unsent input from a delivered message."""
        for text in messages:
            self.add_event("system", "Not delivered; please send again: " + text, undelivered=True)

    def elapsed(self) -> float:
        if not self.started:
            return 0.0
        return (self.finished or time.time()) - self.started

    def short(self) -> dict:
        data = {"id": self.id, "kind": self.kind, "title": self.title, "state": self.state,
                "elapsed_sec": round(self.elapsed(), 1)}
        if self.progress and self.active:
            data["last_step"] = self.progress[-1]
        if self.state in FINAL_STATES and self.result:
            data["result"] = self.result[:600]
        return data


class _JobReport(str):
    """String-compatible report retaining origin while waiting for delivery."""
    def __new__(cls, text, job_id):
        value = super().__new__(cls, text)
        value.job_id = job_id
        return value


class JobManager:
    def __init__(self, lock_manager: LockManager | None = None, max_parallel: dict[str, int] | None = None) -> None:
        self.locks = lock_manager or _default_locks
        self.max_parallel = {"claude": 1, "codex": 1, "gemini": 1, "opencode": 1, "openrouter": 1, "shell": 16}
        self.max_parallel.update(max_parallel or {})
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._jobs: dict[int, Job] = {}
        # Lock-free snapshot for UI polling (brain_console._refresh runs on the Tk thread every 180 ms):
        # reading it can never wait for a job thread holding `_lock` during cancel/kill.
        self._snapshot: tuple[Job, ...] = ()
        self._next_id = 1
        self._announcements: list[str] = []
        self._notes: list[str] = []
        self._listeners: list[Callable[[Job], None]] = []
        self._deleted_ids: set[int] = set()
        self._closing = False

    # ------------------------------------------------------------------ events
    def subscribe(self, callback: Callable[[Job], None]) -> None:
        self._listeners.append(callback)

    def _emit(self, job: Job) -> None:
        for cb in list(self._listeners):
            try:
                cb(job)
            except Exception:
                pass

    def take_announcements(self) -> list[str]:
        """Finished announced jobs, as text for the model (spoken proactively)."""
        with self._lock:
            out, self._announcements = self._announcements, []
        return out

    def filter_reports(self, items: list[str]) -> list[str]:
        """Reject reports for sessions deleted after the queue was drained."""
        with self._lock:
            return [item for item in items if getattr(item, "job_id", None) not in self._deleted_ids]

    def requeue_announcements(self, items: list[str]) -> None:
        with self._lock:
            self._announcements = [item for item in items if getattr(item, "job_id", None) not in self._deleted_ids] + self._announcements

    def take_notes(self) -> list[str]:
        """Silent notes (finished shell jobs) that ride along with the next tool result."""
        with self._lock:
            out, self._notes = self._notes, []
        return out

    # ------------------------------------------------------------------ submit / run
    def submit(self, kind: str, title: str, runner: Callable[[Job], tuple[bool, str]], resources=None,
               announce: bool = True, queue_if_busy: bool = True, meta: dict | None = None,
               user_message: str = "", user_source: str = "") -> Job | Conflict:
        """Creates a job. If its zone is locked by another job it waits in the queue (queue_if_busy)
        or the Conflict is returned and nothing is created."""
        resources = [r for r in (resources or []) if r]
        with self._lock:
            conflict = self.locks.conflict_for(resources)
            if conflict is not None and not queue_if_busy:
                return conflict
            job = Job(self._next_id, kind, title or kind, resources, runner, announce, meta=dict(meta or {}))
            self._next_id += 1
            self._jobs[job.id] = job
            if user_message:
                job.add_event("user", user_message, source=user_source)
            if conflict is not None:
                job.add_progress(f"waiting: {conflict.describe()}")
            self._prune()
            self._sync_snapshot()
        self._emit(job)
        self._schedule()
        return job

    def adopt(self, kind: str, title: str, proc: subprocess.Popen, waiter: Callable[["Job"], tuple[bool, str]],
              announce: bool = False, resources=None) -> Job:
        """Takes an already running process (a shell command past its quick timeout) under management."""
        with self._lock:
            job = Job(self._next_id, kind, title, [r for r in (resources or []) if r], waiter, announce)
            self._next_id += 1
            job.proc = proc
            self._jobs[job.id] = job
            # The process is already running, so it cannot wait in the queue: a busy zone is only noted.
            conflict = self.locks.acquire(job.owner, job.resources, title)
            if conflict is not None:
                job.add_progress(f"started without its lock: {conflict.describe()}")
            self._start(job)
            self._prune()
            self._sync_snapshot()
        self._emit(job)
        return job

    def _sync_snapshot(self) -> None:
        """Call under `_lock`: publishes an immutable, id-ordered job list for lock-free UI reads."""
        self._snapshot = tuple(sorted((j for j in self._jobs.values() if not j.meta.get("_deleted")),
                                      key=lambda j: j.id))

    def _prune(self, keep: int = 100) -> None:
        """Forgets the oldest finished jobs so a long session does not grow without limit."""
        done = sorted((j for j in self._jobs.values() if j.state in FINAL_STATES), key=lambda j: j.id)
        for job in done[:max(0, len(done) - keep)]:
            self._jobs.pop(job.id, None)

    def attach_process(self, job: Job, proc: subprocess.Popen) -> bool:
        """Registers the job's process. False (and the process is killed) if the job was cancelled meanwhile."""
        with self._lock:
            job.proc = proc
            cancelled = job.cancel_requested
        if cancelled:
            kill_tree(proc)
        return not cancelled

    def _owner_job(self, owner: str) -> Job | None:
        kind, _, raw = str(owner or "").partition(":")
        try:
            job = self._jobs.get(int(raw.split("@", 1)[0]))
        except ValueError:
            return None
        return job if job is not None and job.owner == owner else None

    def is_active_owner(self, owner: str) -> bool:
        job = self._owner_job(owner)
        return job is not None and job.active

    def is_cancelled_owner(self, owner: str) -> bool:
        job = self._owner_job(owner)
        # A previous run is never allowed to regain permission on resume.
        return job is not None and bool(job.cancel_requested)

    def _running(self, kind: str) -> int:
        return sum(1 for j in self._jobs.values() if j.kind == kind and j.state == "running")

    def _schedule(self) -> None:
        started: list[Job] = []
        with self._lock:
            if self._closing:
                return
            for job in sorted(self._jobs.values(), key=lambda j: j.id):
                if job.state != "queued":
                    continue
                if self._running(job.kind) >= self.max_parallel.get(job.kind, 1):
                    continue
                if self.locks.acquire(job.owner, job.resources, job.title) is not None:
                    continue
                self._start(job)
                started.append(job)
        for job in started:
            self._emit(job)

    def _start(self, job: Job) -> None:
        job.state = "running"
        job.started = time.time()
        threading.Thread(target=self._run, args=(job,), name=f"pixie-job-{job.id}", daemon=True).start()

    def _run(self, job: Job) -> None:
        ok, text = False, ""
        try:
            ok, text = job.runner(job) if job.runner else (False, "no runner")
        except Exception as exc:  # a job must never take the agent down
            ok, text = False, f"internal error: {exc}"
        with self._lock:
            if job.cancel_requested:
                job.state = "failed" if job.cancel_reason == "shutdown" else "cancelled"
                if job.cancel_reason == "shutdown" and str(text).strip().lower() in {"", "cancelled by the user", "cancelled by user"}:
                    text = "interrupted by application shutdown"
                else:
                    text = text or "cancelled by the user"
            else:
                job.state = "done" if ok else "failed"
            with job._inbox_lock:
                job.accepting_input = False
                left = job.take_messages()
                job.report_undelivered(left)
            job.result = str(text or "").strip()
            job.finished = time.time()
            job.proc = None
            job.runner = None  # completed history must not retain credential-bearing closures
            job.add_event("result", job.result, state=job.state, elapsed_sec=job.elapsed())
            self.locks.release(job.owner)
            deleted=bool(job.meta.get("_deleted"))
            if not deleted:
                self._queue_report(job)
            else:
                self._jobs.pop(job.id,None)
                self._sync_snapshot()
            self._cond.notify_all()
        if not deleted:
            self._emit(job)
        self._schedule()

    def _queue_report(self, job: Job) -> None:
        if job.meta.get("direct"):
            return  # console-only conversations do not feed unrelated Live requests
        verdict = {"done": "finished", "failed": "FAILED", "cancelled": "was cancelled"}[job.state]
        body = job.result[:1500] if job.result else "(no output)"
        label = HEAVY_JOB_LABELS.get(job.kind)
        if label:
            text = (f"[Background task #{job.id} for {label} \"{job.title}\" {verdict} after "
                    f"{int(job.elapsed())} s. Result: {body}]")
        else:
            text = f"[Background command #{job.id} \"{job.title[:80]}\" {verdict}. Output: {body[:600]}]"
        report = _JobReport(text, job.id)
        if job.announce and job.state != "cancelled":
            self._announcements.append(report)
        else:
            self._notes.append(report)

    # ------------------------------------------------------------------ control / queries
    def cancel(self, job_id: int, *, reason: str = "user") -> str:
        try:
            job_id = int(str(job_id).strip().lstrip("#"))
        except (TypeError, ValueError):
            return f"❌ No background task #{job_id}: task_id is the number from background_tasks action=list."
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return f"❌ No background task #{job_id}."
            if job.state in FINAL_STATES:
                return f"Task #{job.id} has already {job.state}."
            if not job.cancel_requested:
                job.cancel_reason = reason
            job.cancel_requested = True
            if job.state == "queued":
                job.state = "failed" if job.cancel_reason == "shutdown" else "cancelled"
                job.finished = time.time()
                job.runner = None
                job.result = "interrupted before start" if job.cancel_reason == "shutdown" else "cancelled before it started"
                with job._inbox_lock:
                    job.accepting_input = False
                    job.report_undelivered(job.take_messages())
                job.add_event("result", job.result, state=job.state, elapsed_sec=job.elapsed())
                self._cond.notify_all()
                proc = None
            else:
                proc = job.proc
        if proc is not None:
            kill_tree(proc)
        self._emit(job)
        self._schedule()
        return f"✅ Task #{job.id} cancelled."

    def resume(self, job_id, runner: Callable[[Job], tuple[bool, str]], announce: bool | None = None, *,
               direct: bool | None = None, user_message: str = "", expected_run: int | None = None,
               clear_run_cfg: bool = False) -> Job | str:
        """Runs a FINISHED job again with a new runner: a follow-up from the console continues the same
        conversation (same id, same transcript, same zone). Returns the job or an error text."""
        with self._lock:
            job = self.get(job_id)
            if job is None:
                return f"❌ No background task #{job_id}."
            if job.active:
                return f"❌ Task #{job.id} is still {job.state}."
            if expected_run is not None and job.run_number != expected_run:
                return f"Task #{job.id} has already continued. Please send again."
            with job._inbox_lock:
                job.runner = runner
                job.state = "queued"
                job.run_number += 1
                job.cancel_requested = False
                job.cancel_reason = ""
                job.accepting_input = True
                job.inbox.clear()
                job.meta.pop("timed_out", None)
                job.meta.pop("_shown_start", None)
                job.meta.pop("_shown_end", None)
                job.progress.clear()
                if clear_run_cfg:
                    job.meta["run_cfg"] = {}
                job.result = ""
                job.finished = 0.0
                job.started = 0.0
                if announce is not None:
                    job.announce = announce
                if direct is not None:
                    job.meta["direct"] = direct
                if user_message:
                    job.add_event("user", user_message)
                job.version += 1
        self._emit(job)
        self._schedule()
        return job

    def delete(self, job_id) -> str:
        """Hide a session immediately, but retain running resource ownership
        until its worker actually exits. An in-flight API/editor call may not
        respond instantly to cancellation.
        """
        try:
            jid = int(str(job_id).strip().lstrip("#"))
        except (TypeError, ValueError):
            return f"❌ No background task #{job_id}."
        with self._lock:
            job = self._jobs.get(jid)
            if job is None or job.meta.get("_deleted"):
                return f"❌ No background task #{jid}."
            job.meta["_deleted"] = True
            self._deleted_ids.add(jid)
            self._announcements = [item for item in self._announcements if getattr(item, "job_id", None) != jid]
            self._notes = [item for item in self._notes if getattr(item, "job_id", None) != jid]
            job.cancel_reason = "user"
            job.cancel_requested = True
            proc = job.proc if job.state == "running" else None
            if job.state != "running":
                if job.state == "queued":
                    job.state = "cancelled"
                    job.finished = time.time()
                self._jobs.pop(jid,None)
                self.locks.release(job.owner)
            # Running jobs remain in _jobs for scheduling/owner checks, but
            # never in the UI snapshot. _run releases ownership at completion.
            self._sync_snapshot()
            self._cond.notify_all()
        if proc is not None:
            kill_tree(proc)
        self._schedule()
        return f"✅ Session #{jid} deleted."

    def get(self, job_id) -> Job | None:
        try:
            job=self._jobs.get(int(job_id))
            return job if job is not None and not job.meta.get("_deleted") else None
        except (TypeError, ValueError):
            return None

    def list(self, active_only: bool = False, kind: str | None = None) -> list[Job]:
        # Lock-free: the Tk thread polls this every 180 ms, so it must never wait for a job thread.
        jobs = self._snapshot
        return [j for j in jobs if (not active_only or j.active) and (kind is None or j.kind == kind)]

    def active(self, kind: str | None = None) -> list[Job]:
        return self.list(active_only=True, kind=kind)

    def wait(self, job_id: int, timeout: float = 10.0) -> Job | None:
        deadline = time.time() + timeout
        with self._lock:
            job = self._jobs.get(job_id)
            while job is not None and job.active:
                left = deadline - time.time()
                if left <= 0:
                    break
                self._cond.wait(left)
            return job

    def shutdown(self, timeout: float = 15.0) -> None:
        with self._lock:
            self._closing = True
            active = [job for job in self._jobs.values() if job.active]
        for job in active:
            self.cancel(job.id, reason="shutdown")
        deadline = time.monotonic() + timeout
        for job in active:
            self.wait(job.id, timeout=max(0.0, deadline - time.monotonic()))


def kill_tree(proc: subprocess.Popen) -> None:
    """Kills a process with all its children (Windows: taskkill /T; elsewhere: kill)."""
    try:
        if proc.poll() is not None:
            return
    except Exception:
        return
    killed = False
    try:
        import os
        if os.name == "nt":
            done = subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=10)
            killed = done.returncode == 0
        else:
            proc.kill()
            killed = True
    except Exception:
        killed = False
    if not killed:
        # taskkill refused or timed out: at least end the process we started ourselves
        try:
            proc.kill()
        except Exception:
            pass


jobs = JobManager()
