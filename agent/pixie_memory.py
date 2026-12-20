"""Pixie's memory: automatic long-term history and short notes for the current session.

Long-term memory is an append-only JSONL file written by a background thread (no model calls, no waiting in the
voice loop): every phrase the user says, Pixie's replies and the tool calls/results are copied there. The file has
a hard size limit (default 8 MB); when it is reached the oldest records are dropped first (keeps the newest ~70 %).
Pixie never receives the whole file: she calls `memory_search` / `memory_recent` only when the user refers to an
earlier conversation, so the Live context, speed and session limits stay the same.

Short-term memory is a tiny in-process list of notes (`memory_remember` / `memory_recall` / `memory_forget`) for
exact wording the user asked to keep for later in this session (rephrase, write down, forward…).
"""

from __future__ import annotations

import atexit
import json
import os
import queue
import re
import threading
import time
from pathlib import Path
from typing import Any

MAX_LONG_MB = 8.0             # default long-term memory limit
HARD_MAX_LONG_MB = 64.0
PRUNE_KEEP = 0.7              # on reaching the limit keep the newest 70 % (the oldest goes first)
MAX_RECORD_CHARS = 2000       # one record
MAX_TOOL_CHARS = 700          # tool call + result line
SEARCH_SNIPPET = 450
SEARCH_LIMIT_MAX = 10
MAX_SHORT_NOTES = 30          # short-term notes of one session
MAX_SHORT_CHARS = 500

_state: dict[str, Any] = {"enabled": True, "long_term": True, "short_term": True, "max_mb": MAX_LONG_MB}
_short_notes: list[dict[str, Any]] = []
_short_lock = threading.RLock()
_queue: "queue.Queue[dict[str, Any] | None]" = queue.Queue()
_writer: threading.Thread | None = None
_writer_lock = threading.Lock()


# ================================================================================================ settings / paths
def configure(config: dict[str, Any] | None) -> None:
    """Reads the memory settings from config.json (called once when the agent starts)."""
    cfg = config or {}
    enabled = bool(cfg.get("memory_enabled", True))
    _state["enabled"] = enabled
    _state["long_term"] = enabled and bool(cfg.get("memory_long_term", True))
    _state["short_term"] = enabled and bool(cfg.get("memory_short_term", True))
    try:
        max_mb = float(cfg.get("memory_max_mb", MAX_LONG_MB))
    except (TypeError, ValueError):
        max_mb = MAX_LONG_MB
    _state["max_mb"] = min(HARD_MAX_LONG_MB, max(0.5, max_mb))


def memory_dir() -> Path:
    """Folder with the memory files (PIXIE_MEMORY_DIR overrides it for tests and in-editor runs)."""
    env = str(os.environ.get("PIXIE_MEMORY_DIR") or "").strip()
    if env:
        return Path(env)
    try:
        from config_loader import BASE_DIR
        return Path(BASE_DIR) / "memory"
    except Exception:
        return Path(__file__).resolve().parent / "memory"


def long_term_path() -> Path:
    return memory_dir() / "long_term.jsonl"


def _clean(text: Any, limit: int = MAX_RECORD_CHARS) -> str:
    value = " ".join(str(text or "").split())
    return value if len(value) <= limit else value[: limit - 1] + "…"


# ================================================================================================ long-term memory
def _ensure_writer() -> None:
    global _writer
    with _writer_lock:
        if _writer is not None and _writer.is_alive():
            return
        _writer = threading.Thread(target=_writer_loop, name="pixie-memory-writer", daemon=True)
        _writer.start()


def _writer_loop() -> None:
    while True:
        item = _queue.get()
        try:
            if item is None:
                return
            _append([item])
        except Exception:
            pass    # memory is a helper: never break the session over a disk error
        finally:
            _queue.task_done()


def record(kind: str, text: Any, limit: int | None = None) -> None:
    """Queues one long-term memory record (instant: the disk write happens on a background thread)."""
    if not _state["long_term"]:
        return
    value = _clean(text, limit or MAX_RECORD_CHARS)
    if not value:
        return
    _ensure_writer()
    _queue.put({"ts": round(time.time(), 3), "kind": str(kind or "note")[:24], "text": value})


def record_tool(name: str, args: Any, result: Any) -> None:
    """Records one tool call and its (shortened) result."""
    if not _state["long_term"]:
        return
    try:
        if isinstance(args, str):
            args_text = args
        else:
            args_text = json.dumps(args or {}, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        args_text = str(args or "")
    args_text = _clean(args_text, 260)
    result_text = _clean(result, 420)
    record("tool", f"{str(name or 'tool')[:60]} {args_text} → {result_text}".strip(), MAX_TOOL_CHARS)

def _append(batch: list[dict[str, Any]]) -> None:
    path = long_term_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in batch)
    limit = int(float(_state["max_mb"]) * 1024 * 1024)
    try:
        size = path.stat().st_size if path.exists() else 0
    except OSError:
        size = 0
    if size + len(payload.encode("utf-8")) > limit:
        _prune(path, int(limit * PRUNE_KEEP))
    with open(path, "a", encoding="utf-8") as f:
        f.write(payload)


def _prune(path: Path, keep_bytes: int) -> None:
    """Drops the oldest records until the file fits keep_bytes (atomic replace)."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines(True)
    except OSError:
        return
    kept: list[str] = []
    size = 0
    for line in reversed(lines):
        line_bytes = len(line.encode("utf-8"))
        if kept and size + line_bytes > keep_bytes:
            break
        kept.append(line)
        size += line_bytes
    kept.reverse()
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text("".join(kept), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass


def flush(timeout: float = 2.0) -> bool:
    """Waits until every queued record is written (tests and clean shutdown)."""
    if _writer is None:
        return True
    deadline = time.monotonic() + max(0.05, timeout)
    while time.monotonic() < deadline:
        if getattr(_queue, "unfinished_tasks", 0) == 0:
            return True
        time.sleep(0.01)
    return getattr(_queue, "unfinished_tasks", 0) == 0


atexit.register(lambda: flush(1.0))


def _read_records(limit_tail: int = 40000) -> list[dict[str, Any]]:
    path = long_term_path()
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    records: list[dict[str, Any]] = []
    for line in lines[-limit_tail:]:
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and str(item.get("text") or "").strip():
            records.append(item)
    return records


def _stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"\w+", str(text or "").lower()) if len(w) > 2}


def _format_record(item: dict[str, Any], snippet: int = SEARCH_SNIPPET) -> str:
    try:
        when = time.strftime("%d.%m.%Y %H:%M", time.localtime(float(item.get("ts") or 0)))
    except (TypeError, ValueError, OSError):
        when = ""
    kind = str(item.get("kind") or "note").lower()
    who = {"user": "User", "pixie": "Pixie", "tool": "Tool", "session": "Session"}.get(kind, kind.title())
    text = _clean(item.get("text"), snippet)
    return f"[{when}] {who}: {text}" if when else f"{who}: {text}"


def search(query: str = "", limit: int = 5) -> str:
    """Searches long-term memory (newest entries when query is empty)."""
    try:
        n = max(1, min(int(limit or 5), SEARCH_LIMIT_MAX))
    except (TypeError, ValueError):
        n = 5
    records = _read_records()
    if not records:
        return "❌ Long-term memory is empty yet: past conversations and actions are recorded automatically."
    q = _stems(query)
    if not q:
        picked = list(reversed(records[-n:]))
        head = f"✅ Long-term memory — latest {len(picked)} of {len(records)} record(s):\n"
        return head + "\n".join("- " + _format_record(item) for item in picked)
    q_words = [w for w in re.findall(r"\w+", str(query or "").lower()) if len(w) > 2]
    phrase = str(query or "").strip().lower()
    scored: list[tuple[int, float, dict[str, Any]]] = []
    for item in records:
        text = str(item.get("text") or "")
        low = text.lower()
        score = 0
        words = _stems(low)
        for stem in q:
            if stem in words:
                score += 2
        for word in q_words:
            if word in low:
                score += 1
        if len(phrase) >= 4 and phrase in low:
            score += 3
        if score:
            try:
                ts = float(item.get("ts") or 0)
            except (TypeError, ValueError):
                ts = 0.0
            scored.append((score, ts, item))
    if not scored:
        return (f"❌ Nothing in long-term memory for «{query}». It has {len(records)} record(s); "
                "try other words or memory_recent.")
    scored.sort(key=lambda row: (row[0], row[1]), reverse=True)
    picked = [row[2] for row in scored[:n]]
    head = f"✅ Long-term memory — {len(picked)} match(es) for «{query}» (from {len(records)} record(s)):\n"
    return head + "\n".join("- " + _format_record(item) for item in picked)


def recent(limit: int = 10) -> str:
    return search("", limit)

# ================================================================================================ short-term memory
def remember(text: Any) -> str:
    """Saves a short note for this session (exact wording the user asked to remember)."""
    if not _state["short_term"]:
        return "❌ Short-term memory is switched off in the settings."
    value = _clean(text, MAX_SHORT_CHARS)
    if not value:
        return "❌ Give the text to remember."
    with _short_lock:
        if any(note["text"] == value for note in _short_notes):
            return f"✅ Already remembered: «{value}»"
        _short_notes.append({"ts": time.time(), "text": value})
        if len(_short_notes) > MAX_SHORT_NOTES:
            del _short_notes[:-MAX_SHORT_NOTES]
    return f"✅ Remembered for this session: «{value}»"


def recall() -> str:
    """All short-term notes of this session (oldest first)."""
    if not _state["short_term"]:
        return "❌ Short-term memory is switched off in the settings."
    with _short_lock:
        notes = list(_short_notes)
    if not notes:
        return "Short-term memory has no notes for this session."
    lines = [f"{i}. {note['text']}" for i, note in enumerate(notes, 1)]
    return "✅ Short-term memory (this session):\n" + "\n".join(lines)


def forget(text: Any = "") -> str:
    """Removes one matching note, or every short-term note when text is empty."""
    needle = _clean(text, MAX_SHORT_CHARS).lower()
    with _short_lock:
        before = len(_short_notes)
        if needle:
            _short_notes[:] = [n for n in _short_notes if needle not in n["text"].lower()]
        else:
            _short_notes.clear()
        removed = before - len(_short_notes)
    if not removed:
        return f"❌ No short-term note matches «{_clean(text, 80)}»." if needle else "Short-term memory is already empty."
    return f"✅ Forgot {removed} short-term note(s)."


def short_notes() -> list[dict[str, Any]]:
    with _short_lock:
        return [dict(note) for note in _short_notes]


def clear_all() -> None:
    """Test helper: empties the queues, files and session notes."""
    flush(1.0)
    with _short_lock:
        _short_notes.clear()
    while True:
        try:
            _queue.get_nowait()
            _queue.task_done()
        except queue.Empty:
            break
    try:
        long_term_path().unlink(missing_ok=True)
    except OSError:
        pass


MEMORY_PROMPT = """
🧠 MEMORY — LONG-TERM AND SHORT-TERM:
- Long-term memory records your conversations and actions automatically in the background (user speech and typed
  messages, your replies, tool calls and results). It survives restarts and covers earlier sessions; it is never put
  into the prompt as a whole. When the user asks about an earlier conversation/session ('в прошлый раз', 'как мы
  вчера делали', 'ты помнишь…', 'что мы решили про…'), first say one short phrase like «сейчас вспомню» (in the
  user's language), then call `memory_search` (or `memory_recent` for the latest records) and answer only from its
  result. Never invent a past conversation. Do not call these tools for ordinary current-session requests.
- Short-term notes (this session only): when the user explicitly asks to remember something for later ('запомни,
  что…', 'запомни это для…', 'keep in mind…'), call `memory_remember` with their exact wording, names and numbers
  instead of relying on the scrollback. Before rephrasing, rewriting, writing down, forwarding or acting on a
  remembered instruction, call `memory_recall` first and preserve EVERY fact, name, number and detail — change only
  the form, never the meaning. Use `memory_forget` when the user asks to forget something.
"""


