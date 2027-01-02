"""Which user request the model is answering right now (the "reply" of the live conversation).

Why this exists (UE 5.7 stress run on Pixie 1.8.2, D-03/D-08): 'одна отмена на ответ' was tied to the server's
turn_complete / interrupted messages. Gemini Live sends those in the middle of one reply as well (between tool
cycles, and spontaneous `interrupted` with nobody speaking), so one 'отмени последнее' was answered with two or
three ue_undo calls that all passed the guard and ate the user's earlier work (a Blueprint variable, Input
Actions). The same counter grouped the action journal, so 'undo the last command' could also undo only a part of
a long command.

A new request is now recognised from what the USER did, not from the server's turn bookkeeping:
* the local microphone heard voice (the user is speaking — Pixie herself is muted out by the echo guard),
* the server's transcription of the user's speech (input_audio_transcription) arrived,
* as a fallback for a silent microphone path: the model finished its turn and the next call came much later.

A late transcription chunk of the phrase the model is already answering must not start a new request, so a
transcript right after the reference time counts only together with fresh voice from the microphone.

The tracker also remembers which steps FAILED in the current request, so later tool results can remind the model
that those steps are not done (false "готово" after ❌/⚠️ — D-01 of the same run).
"""

from __future__ import annotations

import re
import threading
import time
from typing import Callable

NEG_INF = float("-inf")

# A transcript that arrives this long after the reference moment is a new phrase even without local voice
# (a late chunk of the phrase being answered comes sooner).
LATE_TRANSCRIPT_SECONDS = 1.5
# Fallback when neither the microphone level nor transcripts are available: a call this long after the previous
# one, with a finished model turn in between, answers a new request.
TURN_GAP_SECONDS = 10.0

# Tools whose failure is only a failed lookup, not an undone part of the request.
READ_ONLY_TOOLS = frozenset({
    "ue_list_actors", "ue_find_actors", "ue_get_actor_info", "ue_get_selection", "ue_inspect_properties",
    "ue_list_assets", "ue_find_assets", "ue_list_actor_components", "ue_get_blueprint_info", "ue_get_project_context",
    "ue_bp_describe", "ue_bp_graph_read", "ue_bp_find_nodes", "ue_material_read", "ue_material_find_nodes",
    "ue_api_lookup", "ue_library_search", "ue_library_load_snippet", "ue_library_reindex", "current_time",
    "gdd_search", "background_tasks", "ue_compile_blueprint", "focus_window", "see_screen", "read_screen_text",
    "ue_output_log", "ue_project_files", "ue_viewport", "local_asset_status",
    "memory_search", "memory_recent", "memory_recall", "memory_remember", "memory_forget",
})
# Steps on the screen: each one counts on what the one before it has done.
SCREEN_STEPS = frozenset({"click_target", "type_text", "press_key", "focus_window", "open_app", "open_url", "window_control",
                          "minimize_current_window", "close_current_window", "close_window_by_name", "show_desktop"})
NOT_STARTED = ("⏸ NOT STARTED, nothing was changed: the step before it in this batch ({name}) did not get through, and this one "
               "counts on it. Settle that step first (its answer says how; a question to the user if it asks for one), then call "
               "this step once.")
_NOT_A_FAILURE = re.compile(r"^\s*(?:⚠️|☑️)\s*DUPLICATE (SKIPPED|MERGED)")


def is_ue_step(name: str) -> bool:
    return name.startswith("ue_") or name in {"execute_unreal_python","unreal_mcp","generate_asset",
                                             "generate_material","local_asset_status"}


def _is_failure(result: str) -> bool:
    text = str(result or "").lstrip()
    # Notes from outside the dialog ([Note: …]) may come before the result itself.
    while text.startswith("[Note:") and "\n" in text:
        text = text.split("\n", 1)[1].lstrip()
    if _NOT_A_FAILURE.match(text):
        return False
    return text.startswith(("❌","⚠️","⛔","⏸ NOT STARTED"))


def _short(result: str, limit: int = 160) -> str:
    text = " ".join(str(result or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class ReplyTracker:
    """Thread-safe: the microphone loop, the receive loop and worker threads all report to it."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.RLock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.voice_at = NEG_INF          # last microphone frame with the user's voice (or a barge-in)
            self.transcript_at = NEG_INF     # last chunk of the server's transcription of the user's speech
            self.typed_at = NEG_INF          # last typed message from the user (if a text channel exists)
            self.turn_complete_at = NEG_INF  # last turn_complete from the server
            self.voice_seen = False
            self.transcripts_seen = False
            self.last_tool_end = NEG_INF
            self.undo_at: float | None = None
            self.failures: dict[str, str] = {}
            self.done: list[str] = []        # what worked in this request, in order: facts for the model

    # ------------------------------------------------------------------ signals
    def voice(self, now: float | None = None) -> None:
        with self._lock:
            self.voice_at = self._clock() if now is None else float(now)
            self.voice_seen = True

    def transcript(self, text: str, now: float | None = None) -> None:
        if not str(text or "").strip():
            return
        with self._lock:
            self.transcript_at = self._clock() if now is None else float(now)
            self.transcripts_seen = True

    def typed(self, now: float | None = None) -> None:
        with self._lock:
            self.typed_at = self._clock() if now is None else float(now)

    def turn_complete(self, now: float | None = None) -> None:
        with self._lock:
            self.turn_complete_at = self._clock() if now is None else float(now)

    def activity_times(self) -> tuple[float,float]:
        """Latest user/tool activity and the last completed model turn."""
        with self._lock:
            return max(self.voice_at,self.transcript_at,self.typed_at,self.last_tool_end),self.turn_complete_at

    # ------------------------------------------------------------------ decisions
    def new_request_since(self, moment: float, strict: bool = False, now: float | None = None) -> bool:
        """Did the user start a new request after `moment`?

        strict=True (the undo guard): microphone voice alone is not enough when transcripts work — a noise
        between two calls of one reply must not unlock a second undo; it needs a transcript of that voice."""
        with self._lock:
            now = self._clock() if now is None else float(now)
            if moment == NEG_INF:
                return True
            if self.typed_at > moment:
                return True
            if self.transcript_at > moment + LATE_TRANSCRIPT_SECONDS:
                return True
            if self.voice_at > moment:
                if not strict or not self.transcripts_seen:
                    return True
                if self.transcript_at >= self.voice_at - 0.5:
                    return True
            if self.turn_complete_at > moment and now - moment >= TURN_GAP_SECONDS:
                return True
            return False

    def tool_starts(self, now: float | None = None) -> bool:
        """Called before every tool call of Pixie. True = this call answers a NEW request (the journal starts a
        new undo group and the failures of the previous request are forgotten)."""
        with self._lock:
            fresh = self.new_request_since(self.last_tool_end, now=now)
            if fresh:
                self.failures, self.done = {}, []
            return fresh

    def tool_finished(self, name: str, result: str, now: float | None = None) -> None:
        with self._lock:
            self.last_tool_end = self._clock() if now is None else float(now)
            if name in READ_ONLY_TOOLS:
                return
            if _is_failure(result):
                self.failures[name] = _short(result)
            else:
                self.failures.pop(name, None)
                fact = _short(str(result or "").strip().split("\n", 1)[0], 90).lstrip("✅ ")
                if str(result or "").lstrip().startswith("✅"):
                    self.done.append(f"{name}: {fact}")

    def failure_reminder(self, current_tool: str) -> str:
        """Text appended to a later tool result while earlier steps of this request are still failed."""
        with self._lock:
            items = [(n, r) for n, r in self.failures.items() if n != current_tool][:3]
            done = list(self.done)
        # A model that comes back to a failed step goes through its whole plan again: it must see what is behind it.
        facts = "; ".join(f"{i + 1}) {d}" for i, d in enumerate(done)) if len(done) <= 8 else (
            f"{len(done) - 8} earlier steps; " + "; ".join(done[-8:]))
        behind = (f"\n[Done in this request, never repeat these: {facts}.]"
                  if done and (items or (len(done) > 1 and current_tool in SCREEN_STEPS)) else "")
        if not items:
            return behind
        listed = "; ".join(f"{n} → {r}" for n, r in items)
        return ("\n[Pixie check: in THIS request these steps FAILED and are NOT done: " + listed +
                ". Do not say they are done or working: fix only them, or tell the user honestly what did not work.]" + behind)

    def step_blocked(self, name: str, result: str) -> bool:
        """After this result the later screen steps of the same batch must not run: they were planned for a screen that is
        not there (a message was not sent, but the browser was minimised and Notepad opened three times, 2.2.0)."""
        text = str(result or "").lstrip()
        if is_ue_step(name) and (name not in READ_ONLY_TOOLS or name=="ue_compile_blueprint"):
            return _is_failure(text)
        return name in SCREEN_STEPS and name != "window_control" and (
            text.startswith(("❌", "⛔")) or (text.startswith("⚠️") and "NOT PRESSED" in text) or "⚠️ PAUSED" in text)

    def editor_context_blocker(self, name: str) -> str:
        # A failed map switch remains a safety barrier across separate Live
        # tool batches of the same request. Read-only inspection and retrying
        # the failed switch are still permitted; a fresh user request resets it.
        if not is_ue_step(name) or name in READ_ONLY_TOOLS:
            return ""
        with self._lock:
            for step in ("ue_load_level","ue_create_level"):
                if step!=name and step in self.failures:
                    return step
        return ""

    # ------------------------------------------------------------------ undo guard
    def undo_blocked(self, now: float | None = None) -> bool:
        with self._lock:
            if self.undo_at is None:
                return False
            return not self.new_request_since(self.undo_at, strict=True, now=now)

    def undo_done(self, now: float | None = None) -> None:
        with self._lock:
            self.undo_at = self._clock() if now is None else float(now)


REPLY = ReplyTracker()
