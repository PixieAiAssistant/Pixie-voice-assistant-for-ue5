"""One entry point for every tool call — from Pixie (Gemini Live) and from Claude (MCP).

What it adds around a tool handler:
* conflict protection: a MODIFYING call that touches a zone locked by a background task is not run;
  Pixie gets a ready-to-say explanation ("Claude is working on this, wait until it finishes");
  while Pixie's own modifying call runs, its zone is briefly locked so Claude cannot edit the same thing;
* protection against the Live model's duplicate calls (same side-effect call within a few seconds);
* the action journal (undo groups, panel status) and the undo transaction title;
* notes from outside the dialog (panel undo, finished background commands) ride along with results.

Handlers are registered by main.py (they need the Gemini/Unreal runtime); this module itself only
depends on the journal, the lock manager and the job manager, so it is unit-testable.
"""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import json
import threading
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import resource_locks
from resource_locks import Conflict, LockManager

PIXIE = "pixie"
PIXIE_BUSY = "pixie:active"   # prefix of the transient lock owners while Pixie's modifying calls run
# Tools (Blender, long imports…) can read this inside a worker thread to stop at once when the background task
# that called them was cancelled; Pixie's own calls and unit tests get None.
current_owner = contextvars.ContextVar("tool_owner", default=PIXIE)
current_cancel: contextvars.ContextVar[Callable[[], bool] | None] = contextvars.ContextVar(
    "pixie_tool_cancel", default=None)

DEDUP_TOOLS = {
    "open_app", "open_url", "type_text", "execute_terminal_command", "manage_file", "window_control",
    "ue_spawn_actor", "ue_add_brush", "ue_duplicate_actor", "ue_delete_actor", "ue_set_property",
    "ue_teleport_actor", "ue_attach_actor", "ue_bp_graph_edit", "ue_material_edit", "ue_input", "ue_bp_template",
    "claude_delegate", "ue_load_level", "ue_play", "ue_save_level", "ue_delete_asset", "ue_asset_manage",
}
# The background-task owners (resource_locks owners are "kind:id") and how Pixie names them.
_AGENT_LABELS = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini CLI", "opencode": "OpenCode",
                 "openrouter": "OpenRouter"}
# Stateful tools: the same arguments twice in a row are two real actions ("undo" + "undo again" = two steps back),
# so they are never skipped by the time window. Only a re-send of a call that is STILL running is merged.
INFLIGHT_ONLY_TOOLS = {"ue_undo", "click_target"}
DEDUP_WINDOW = 6.0
UE_DOWN_WINDOW = 12.0   # after "Unreal is not reachable", further UE calls answer at once instead of retrying
_UE_DOWN_MARKERS = ("ue5 not found", "unreal editor is not running", "connection refused", "connection reset",
                    "forcibly closed", "timed out waiting for", "no reply from unreal")


@dataclass
class _Handler:
    fn: Callable[[dict], Any]
    mode: str          # "async" (coroutine fn) | "thread" (blocking, run in a worker) | "inline" (quick, on the loop)


class ToolRouter:
    def __init__(self, journal=None, lock_manager: LockManager | None = None, job_manager=None,
                 undo_title: contextvars.ContextVar | None = None) -> None:
        self.journal = journal
        self.locks = lock_manager or resource_locks.locks
        self.jobs = job_manager
        self.undo_title = undo_title
        self._handlers: dict[str, _Handler] = {}
        self._recent: dict[str, tuple[float, str]] = {}
        self._inflight: dict[str, asyncio.Future] = {}
        self._ue_down: tuple[float, str] | None = None
        self._seq = 0
        self.on_blocked: Callable[[str, Conflict], None] | None = None

    # ------------------------------------------------------------------ registry
    def register(self, name: str, fn: Callable[[dict], Any], mode: str | None = None) -> None:
        if mode is None:
            mode = "async" if inspect.iscoroutinefunction(fn) else "thread"
        self._handlers[name] = _Handler(fn, mode)

    def names(self) -> set[str]:
        return set(self._handlers)

    def has(self, name: str) -> bool:
        return name in self._handlers

    # ------------------------------------------------------------------ dedup
    def _key(self, owner: str, name: str, args: dict) -> str:
        try:
            return owner + "|" + name + json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
        except Exception:
            return owner + "|" + name + repr(sorted(args.items()))

    def new_request(self) -> None:
        """The user said something new: «ещё одну вкладку» right after the first is a second real action, so Pixie's
        finished calls no longer count as duplicates (calls still running are merged as before)."""
        for key in [k for k in self._recent if k.startswith(PIXIE + "|")]:
            self._recent.pop(key, None)

    def _duplicate(self, owner: str, name: str, args: dict) -> str | None:
        if name not in DEDUP_TOOLS:
            return None
        hit = self._recent.get(self._key(owner, name, args))
        if not hit or time.monotonic() - hit[0] >= DEDUP_WINDOW:
            return None
        if hit[1].lstrip().startswith("✅"):
            # Not a ✅: the model must not count a skipped duplicate as one more done step.
            # But not «nothing was changed» either: the model read that as a failure and tried again.
            return ("☑️ DUPLICATE SKIPPED: this step is ALREADY DONE. The identical call ran a moment ago, worked, and counts "
                    "once. Do not call it again: go on with the next step, or finish if nothing is left. If you already told the user the result, SAY NOTHING now (the same "
                    "phrase three times in a row was heard in the 5.8 live test). Earlier result: " + hit[1][:300])
        if hit[1].lstrip().startswith(("❌", "⛔")):
            return ("❌ This exact call failed a few seconds ago, so it was NOT run again. Do not retry it unchanged: "
                    "tell the user once what went wrong, or change the arguments. Previous result: " + hit[1][:300])
        return None

    @staticmethod
    def _is_ue_tool(name: str) -> bool:
        return name.startswith("ue_") or name == "execute_unreal_python"

    def _ue_unreachable(self, name: str) -> str | None:
        if not self._is_ue_tool(name) or self._ue_down is None:
            return None
        since, text = self._ue_down
        if time.monotonic() - since >= UE_DOWN_WINDOW:
            self._ue_down = None
            return None
        return ("❌ Unreal Editor is not reachable right now (the reason is in Details), so nothing was run. "
                "Tell the user ONCE, in one short sentence, and do not retry or repeat your previous answer until they "
                "say the editor is open again. Details: " + text[:200])

    def _note_ue_health(self, name: str, result: str) -> None:
        if not self._is_ue_tool(name):
            return
        low = result.lower()
        if result.lstrip().startswith("❌") and any(m in low for m in _UE_DOWN_MARKERS):
            self._ue_down = (time.monotonic(), result)
        elif result.lstrip().startswith("✅"):
            self._ue_down = None

    # Tools that can change something in the outside world even though resource_locks does not track them.
    _STATEFUL_TOOLS = {"open_app", "open_url", "type_text", "window_control",
                       "execute_terminal_command", "claude_delegate", "click_target"}

    def _state_changed(self, name: str, args: dict) -> bool:
        """A call that can move the world on (so an identical earlier call is no longer the same action)."""
        return bool(resource_locks.tool_resources(name, args)) or name in self._STATEFUL_TOOLS

    def _remember(self, owner: str, name: str, args: dict, result: str) -> None:
        success = not result.lstrip().startswith(("❌", "⛔"))
        if success and self._state_changed(name, args):
            # The state moved on (play start -> stop -> start, save -> edit -> save, spawn -> undo -> spawn):
            # older duplicate records describe a different world now; only an identical call in a row is a duplicate.
            current = self._key(owner, name, args) if name in DEDUP_TOOLS else None
            for key in [k for k in self._recent if k != current]:
                self._recent.pop(key, None)
        if name not in DEDUP_TOOLS:
            return
        now = time.monotonic()
        self._recent[self._key(owner, name, args)] = (now, result)
        for key in [k for k, v in self._recent.items() if now - v[0] > 60]:
            self._recent.pop(key, None)

    # ------------------------------------------------------------------ conflicts
    def _conflict(self, owner: str, name: str, args: dict, resources: list[str],
                  transient: str | None = None) -> Conflict | None:
        if owner == PIXIE:
            with self.locks.mutex:  # check + transient hold in one step (job threads acquire concurrently)
                if name == "execute_terminal_command":
                    conflict = resource_locks.terminal_conflict(str(args.get("command") or ""), owner=PIXIE,
                                                                manager=self.locks)
                    if conflict is not None:
                        return conflict
                conflict = self.locks.conflict_for(resources, owner=PIXIE) if resources else None
                if conflict is None and transient and resources:
                    self.locks.hold(transient, resources, "Pixie")
                return conflict
        # A background task: it may extend its own zone to anything nobody else holds.
        with self.locks.mutex:
            conflict = self.locks.acquire(owner, resources) if resources else None
            if conflict is None and transient and resources:
                # The provider may stop waiting before this thread exits.
                # A child hold outlives the provider's own resource lock.
                self.locks.hold(transient,resources,"Finishing "+name)
            return conflict

    def blocked_text(self, owner: str, name: str, conflict: Conflict) -> str:
        holder = conflict.owner
        if owner == PIXIE:
            title = conflict.label
            task = holder.split(":")[1].split("@", 1)[0] if ":" in holder else holder
            who = _AGENT_LABELS.get(holder.split(":", 1)[0], "a background task")
            return (f"⛔ BLOCKED, nothing was changed: {who} is working on {resource_locks._pretty(conflict.held)} right now "
                    f"(background task #{task} \"{title}\"). Tell the user in ONE short sentence that {who} is working "
                    f"on this part and they should wait until the task is finished — you will announce it — or ask "
                    f"you to cancel it (background_tasks action=cancel task_id={task}). Do not retry this action and "
                    f"do not look for a workaround. Other, unrelated work is fine.")
        if holder.startswith(PIXIE_BUSY):
            return (f"❌ Refused: Pixie is editing {resource_locks._pretty(conflict.held)} at this moment. "
                    "Wait a few seconds and try again.")
        return (f"❌ Refused: {resource_locks._pretty(conflict.held)} is locked by another task ({conflict.label}). "
                "Do not touch it; finish the rest of your task and mention this in your summary.")

    # ------------------------------------------------------------------ dispatch
    def _owner_gone(self, owner: str) -> bool:
        """A background task's call that arrives after the task ended (a late MCP request)."""
        if owner == PIXIE or self.jobs is None or not hasattr(self.jobs, "is_active_owner"):
            return False
        return not self.jobs.is_active_owner(owner)

    def _owner_cancelled(self, owner: str) -> bool:
        if owner == PIXIE or self.jobs is None:
            return False
        if self._owner_gone(owner):
            return True
        check = getattr(self.jobs, "is_cancelled_owner", None)
        return bool(check(owner)) if callable(check) else False

    def _release_transient(self, transient: str) -> None:
        self.locks.release(transient)
        if self.jobs is not None:
            self.jobs._schedule()

    async def dispatch(self, name: str, args: dict | None, owner: str = PIXIE) -> str:
        args = dict(args or {})
        handler = self._handlers.get(name)
        if handler is None:
            if owner != PIXIE:
                return f"Unknown tool: {name}"
            return (f"Unknown tool: {name}. You have no such tool: use another one, or hand the wish to the second brain with "
                    "claude_delegate.")
        if self._owner_gone(owner):
            return f"❌ Refused: background task {owner} has already finished; this late call was not run."
        if self._owner_cancelled(owner):
            return f"❌ Refused: background task {owner} was cancelled; this call was not run."
        dup = self._duplicate(owner, name, args)
        if dup is not None:
            return dup
        key = self._key(owner, name, args) if (name in DEDUP_TOOLS or name in INFLIGHT_ONLY_TOOLS or owner != PIXIE or self._state_changed(name, args)) else None
        running = self._inflight.get(key) if key else None
        if running is not None:
            # The Live model re-sent a call that is still running (typical after a reconnect): wait for it.
            previous = await asyncio.shield(running)
            if str(previous).lstrip().startswith(("❌", "⛔", "Error:")):
                return "❌ DUPLICATE FAILED: identical tool was not run twice. Original failure: " + str(previous)[:300]
            return ("⚠️ DUPLICATE MERGED: this exact call was already running and was not started twice (nothing extra "
                    "was changed). Do not repeat the action or the answer; if you already said the result, say nothing "
                    "now. The single run's result: " + str(previous)[:300])
        down = self._ue_unreachable(name)
        if down is not None:
            return down
        future = asyncio.get_running_loop().create_future() if key else None
        if key:
            self._inflight[key] = future
        try:
            result = await self._dispatch(handler, name, args, owner)
        except BaseException:
            if future is not None and not future.done():
                future.set_result("❌ interrupted")
            raise
        finally:
            if key and self._inflight.get(key) is future:
                self._inflight.pop(key, None)
        if future is not None and not future.done():
            future.set_result(result)
        return result

    async def _dispatch(self, handler: "_Handler", name: str, args: dict, owner: str) -> str:

        resources = resource_locks.tool_resources(name, args)
        transient = None
        if resources and (owner == PIXIE or handler.mode=="thread"):
            self._seq += 1
            transient = (f"{PIXIE_BUSY}:{self._seq}" if owner == PIXIE
                         else f"{owner}:call:{self._seq}")
        conflict = self._conflict(owner, name, args, resources, transient)
        if conflict is not None:
            text = self.blocked_text(owner, name, conflict)
            if self.on_blocked is not None:
                try:
                    self.on_blocked(owner, conflict)
                except Exception:
                    pass
            return text

        entry = None
        title = None
        if owner == PIXIE and self.journal is not None:
            entry = self.journal.begin(name, args)
            title = entry.title if entry is not None else None
        elif owner != PIXIE and resources:
            label = _AGENT_LABELS.get(owner.split(":", 1)[0], "Background")
            title = f"{label} task #{owner.split(':', 1)[-1].split('@', 1)[0]}: {name}"
        token = self.undo_title.set(title) if self.undo_title is not None else None
        owner_token = current_owner.set(owner)
        cancel_token = current_cancel.set(
            (lambda: self._owner_cancelled(owner)) if owner != PIXIE else None)
        # A worker thread cannot be cancelled: it releases Pixie's transient lock itself when the edit really ends,
        # so a cancelled call (reconnect, stop) does not open its zone to Claude while Unreal is still being changed.
        thread_owned = bool(transient) and handler.mode == "thread"
        try:
            result = await self._call(handler, args, transient if thread_owned else None)
        except Exception as exc:  # a tool must never crash the session
            result = f"❌ {name}: Pixie internal error: {exc}"
        finally:
            try:
                current_owner.reset(owner_token)
                current_cancel.reset(cancel_token)
            except ValueError:
                pass
            if token is not None:
                try:
                    self.undo_title.reset(token)
                except ValueError:  # the task was cancelled and is being closed in another context
                    pass
            if transient and not thread_owned:
                self._release_transient(transient)
            if owner != PIXIE and resources and self._owner_gone(owner):
                self.locks.release(owner)  # the task ended while this call ran: no orphan locks
        result = str(result)
        self._note_ue_health(name, result)
        self._remember(owner, name, args, result)
        if entry is not None or (owner == PIXIE and self.journal is not None):
            self.journal.finish(entry, result)
        if owner == PIXIE:
            try:
                import asset_ledger
                asset_ledger.note(name, args, result, getattr(entry, "id", None))
            except Exception:
                pass
            notes = []
            if self.journal is not None:
                notes += self.journal.take_notes()
            if self.jobs is not None:
                notes += self.jobs.take_notes()
            if notes:
                result = result + "\n" + "\n".join(notes)
        return result

    async def _call(self, handler: _Handler, args: dict, release: str | None = None) -> Any:
        if handler.mode == "async":
            return await handler.fn(args)
        if handler.mode == "inline":
            value = handler.fn(args)
            return await value if isinstance(value, Awaitable) else value

        abandoned=threading.Event()
        def work():
            try:
                cancel=current_cancel.get()
                if abandoned.is_set() or (cancel is not None and cancel()):
                    return "❌ Cancelled before tool execution."
                return handler.fn(args)
            finally:
                if release:
                    self._release_transient(release)
        task=asyncio.create_task(asyncio.to_thread(work))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            # The executor cannot interrupt a running call. If queued, skip
            # its handler; in both cases its finally releases the child hold.
            abandoned.set()
            task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
            raise

    def call_from_thread(self, loop: asyncio.AbstractEventLoop, name: str, args: dict, owner: str,
                         timeout: float = 900.0) -> str:
        """For the MCP server threads: run a dispatch on the agent's event loop and wait for it."""
        future = asyncio.run_coroutine_threadsafe(self.dispatch(name, args, owner), loop)
        try:
            return future.result(timeout)
        except TimeoutError:
            # The caller timed out, not necessarily the actual tool. Retain
            # its in-flight identity and lock until it completes so a retry
            # merges instead of performing the same edit a second time.
            return f"❌ {name}: no reply from Unreal within {int(timeout)} s. The operation may still be running; do not repeat it blindly."
