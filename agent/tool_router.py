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
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import resource_locks
from resource_locks import Conflict, LockManager

PIXIE = "pixie"
PIXIE_BUSY = "pixie:active"   # prefix of the transient lock owners while Pixie's modifying calls run

DEDUP_TOOLS = {
    "open_app", "open_url", "type_text", "execute_terminal_command", "manage_file", "window_control",
    "ue_spawn_actor", "ue_add_brush", "ue_duplicate_actor", "ue_delete_actor", "ue_undo", "ue_set_property",
    "ue_teleport_actor", "ue_attach_actor", "ue_bp_graph_edit", "ue_material_edit", "ue_input", "ue_bp_template",
    "claude_delegate",
}
DEDUP_WINDOW = 6.0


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

    def _duplicate(self, owner: str, name: str, args: dict) -> str | None:
        if name not in DEDUP_TOOLS:
            return None
        hit = self._recent.get(self._key(owner, name, args))
        if hit and time.monotonic() - hit[0] < DEDUP_WINDOW and hit[1].lstrip().startswith("✅"):
            return ("✅ Already done a second ago: repeated call skipped, nothing was run a second time. "
                    "Do not repeat the action and do not say the answer again. Previous result: " + hit[1][:300])
        return None

    def _remember(self, owner: str, name: str, args: dict, result: str) -> None:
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
        return self.locks.acquire(owner, resources) if resources else None

    def blocked_text(self, owner: str, name: str, conflict: Conflict) -> str:
        holder = conflict.owner
        if owner == PIXIE:
            title = conflict.label
            task = holder.split(":", 1)[-1]
            who = "Claude" if holder.startswith("claude:") else "a background task"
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
    async def dispatch(self, name: str, args: dict | None, owner: str = PIXIE) -> str:
        args = dict(args or {})
        handler = self._handlers.get(name)
        if handler is None:
            return f"Unknown tool: {name}"
        dup = self._duplicate(owner, name, args)
        if dup is not None:
            return dup

        resources = resource_locks.tool_resources(name, args)
        transient = None
        if owner == PIXIE and resources:
            self._seq += 1
            transient = f"{PIXIE_BUSY}:{self._seq}"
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
            title = f"Claude task #{owner.split(':', 1)[-1]}: {name}"
        token = self.undo_title.set(title) if self.undo_title is not None else None
        try:
            result = await self._call(handler, args)
        except Exception as exc:  # a tool must never crash the session
            result = f"❌ {name}: Pixie internal error: {exc}"
        finally:
            if token is not None:
                try:
                    self.undo_title.reset(token)
                except ValueError:  # the task was cancelled and is being closed in another context
                    pass
            if transient:
                self.locks.release(transient)
                if self.jobs is not None:
                    self.jobs._schedule()
        result = str(result)
        self._remember(owner, name, args, result)
        if entry is not None or (owner == PIXIE and self.journal is not None):
            self.journal.finish(entry, result)
        if owner == PIXIE:
            notes = []
            if self.journal is not None:
                notes += self.journal.take_notes()
            if self.jobs is not None:
                notes += self.jobs.take_notes()
            if notes:
                result = "\n".join(notes) + "\n" + result
        return result

    async def _call(self, handler: _Handler, args: dict) -> Any:
        if handler.mode == "async":
            return await handler.fn(args)
        if handler.mode == "inline":
            value = handler.fn(args)
            return await value if isinstance(value, Awaitable) else value
        return await asyncio.to_thread(handler.fn, args)

    def call_from_thread(self, loop: asyncio.AbstractEventLoop, name: str, args: dict, owner: str,
                         timeout: float = 900.0) -> str:
        """For the MCP server threads: run a dispatch on the agent's event loop and wait for it."""
        future = asyncio.run_coroutine_threadsafe(self.dispatch(name, args, owner), loop)
        try:
            return future.result(timeout)
        except TimeoutError:
            future.cancel()
            return f"❌ {name}: no reply from Unreal within {int(timeout)} s."
