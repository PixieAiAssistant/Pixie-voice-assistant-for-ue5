"""Pixie's action journal in Unreal: what she changed, what can be undone, what she is doing right now.

Why:
* "Undo the last one" by voice, by the panel button and by a hotkey. Every modifying action goes
  to Unreal as one transaction with a unique title "Pixie #N: …". Undo removes it only if it is
  on top of the editor's edit history (the PixieBridge plugin checks this). If the user changed
  something themselves after Pixie, undo refuses and leaves their work alone.
* Status on the panel: what Pixie is doing now and what she did last.
* A summary for the model after reconnecting to Gemini without a saved context.

The module does not depend on Gemini or Tk: it is used by main.py (tool dispatcher), ue_bridge
(transaction title), hotkeys and control_pill (panel). Everything is thread-safe.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

# Tool -> category (act_* translation key in localization.py) for modifying tools.
# Undoable ones go to Unreal as a single editor transaction.
UNDOABLE_TOOLS: dict[str, str] = {
    "ue_set_property": "act_actor",
    "ue_set_component_property": "act_actor",
    "ue_teleport_actor": "act_actor",
    "ue_set_actor_label": "act_actor",
    "ue_attach_actor": "act_actor",
    "ue_spawn_actor": "act_new_actor",
    "ue_add_brush": "act_new_actor",
    "ue_delete_actor": "act_delete",
    "ue_duplicate_actor": "act_copy",
    "ue_set_blueprint_property": "act_blueprint",
    "ue_configure_camera": "act_camera",
    "execute_unreal_python": "act_script",
    "ue_bp_components": "act_blueprint",
    "ue_bp_variables": "act_blueprint",
    "ue_bp_functions": "act_blueprint",
    "ue_bp_graph_edit": "act_blueprint",
    "ue_bp_manage": "act_blueprint",
    "ue_material_edit": "act_material",
    # Assigning a material is its own undo step: without it «отмени» after «сделай стену стеклянной» undid the material
    # graph and left the wall with the empty material (UE 5.9 run C2.6, F1.8).
    "ue_set_material": "act_set_material",
    "ue_input": "act_input",
    "ue_bp_template": "act_blueprint",
}

# These change the project but cannot be undone through the editor's Undo (new files, saving, loading a map).
# They go into the journal for an honest history; undo skips them.
NOT_UNDOABLE_TOOLS: dict[str, str] = {
    "ue_bp_create": "act_new_blueprint",
    "ue_material_create": "act_new_material",
    "ue_save_level": "act_save",
    "ue_load_level": "act_load",
    "ue_compile_blueprint": "act_compile",
    "ue_delete_asset": "act_delete_asset",
    "ue_asset_manage": "act_asset_file",
    "generate_texture": "act_new_texture",
}

# Not-undoable steps that leave NEW asset files behind: ue_undo names them, so «убери всё» does not end with
# «убрала» while IA_Sprint / T_Wood stay in the project (UE 5.9 run D1.8, D2.5, F2.5).
CREATES_ASSET_TOOLS = {"ue_bp_create", "ue_material_create", "generate_texture"}

# Actions that only read (for tools with an action parameter).
READ_ONLY_ACTIONS = {"list", "list_interfaces", "plugin_status", "open", "read", "find", "describe", "status",
                     "list_mappings", "find_nodes", "references"}

# Actions that create new assets (files): the editor's Undo does not remove them.
CREATES_FILES_ACTIONS = {"create_action", "create_context", "duplicate"}

# Where to take the object name for the label from: the first non-empty argument.
_TARGET_ARGS = ("label", "identifier", "child_identifier", "blueprint_path", "asset_path", "material_path",
                "action_path", "context_path", "target", "level_path", "class_path", "name", "shape", "paths")

# Tools/actions that delete asset FILES: the editor's undo cannot bring those back (ue_undo must know).
_DELETES_ASSETS = {"ue_delete_asset": None, "ue_asset_manage": "delete", "ue_bp_manage": "delete"}


def _asset_names(args: dict | None) -> list[str]:
    """Short names of every asset path in the args ('paths' may be a list or comma-separated)."""
    raw = (args or {}).get("paths") or (args or {}).get("asset_path") or (args or {}).get("blueprint_path") or ""
    items = raw if isinstance(raw, (list, tuple)) else str(raw).replace(";", ",").split(",")
    names = []
    for item in items:
        text = str(item or "").strip().replace("\\", "/").rstrip("/")
        if text:
            names.append(text.rsplit("/", 1)[-1].split(".")[0])
    return names

# Short English names for the summary the model sees.
_MODEL_NAMES = {
    "act_actor": "actor change", "act_new_actor": "spawned actor", "act_delete": "deleted actor", "act_delete_asset": "deleted asset",
    "act_copy": "duplicated actor", "act_blueprint": "Blueprint change", "act_new_blueprint": "new Blueprint",
    "act_camera": "camera change", "act_script": "Python script", "act_material": "material graph change",
    "act_set_material": "material assignment on", "act_new_texture": "generated texture",
    "act_new_material": "new material", "act_input": "Enhanced Input change", "act_save": "saved",
    "act_load": "loaded level", "act_compile": "compiled Blueprint",
}


def _target(args: dict | None) -> str:
    for key in _TARGET_ARGS:
        value = str((args or {}).get(key) or "").strip()
        if value:
            value = value.replace("\\", "/").rstrip("/")
            value = value.rsplit("/", 1)[-1].split(".")[0]
            return value[:40]
    return ""


@dataclass
class Entry:
    id: int
    turn: int
    tool: str
    category: str              # act_* key (the panel translates it into the UI language)
    target: str                # object name: BP_Door, Lamp…
    title: str | None          # transaction title in Unreal (None: not undoable)
    started: float = field(default_factory=time.time)
    finished: float = 0.0
    state: str = "running"     # running | done | failed | undone
    detail: str = ""
    deleted_assets: list = field(default_factory=list)   # names of asset files this step deletes (not undoable)

    @property
    def undoable(self) -> bool:
        return self.title is not None and self.state == "done"

    @property
    def model_label(self) -> str:
        name = _MODEL_NAMES.get(self.category, self.tool)
        return f"{name} {self.target}".strip()


class Journal:
    def __init__(self, maxlen: int = 60) -> None:
        self._lock = threading.RLock()
        self._entries: deque[Entry] = deque(maxlen=maxlen)
        self._next_id = 1
        self._project = None
        self._turn = 1
        self._listeners: list[Callable[[], None]] = []
        self._notes: list[str] = []
        self._redo: list[list[Entry]] = []
        self._undo_busy = False
        self._activity: str | None = None
        self._version = 0
        # Last message for the panel: (kind, text, time). Kind: busy | ok | error.
        self.flash: tuple[str, str, float] | None = None
        self.undo_handler: Callable[[], str] | None = None  # main.py sets the undo function

    # ---------- subscription (panel) ----------
    def subscribe(self, callback: Callable[[], None]) -> None:
        with self._lock:
            self._listeners.append(callback)

    def _notify(self) -> None:
        with self._lock:
            self._version += 1
        for cb in list(self._listeners):
            try:
                cb()
            except Exception:
                pass

    @property
    def version(self) -> int:
        """Grows on every change: the panel redraws only when it does."""
        return self._version

    # ---------- recording ----------
    def classify(self, tool: str, args: dict | None = None) -> str | None:
        """'undoable' | 'journal' | None (read-only)."""
        action = str((args or {}).get("action", "")).strip().lower()
        if tool == "ue_bp_template" and str((args or {}).get("template", "")).strip().lower() in ("", "list", "help"):
            return None
        if action and action in READ_ONLY_ACTIONS:
            return None
        if action in CREATES_FILES_ACTIONS:
            return "journal"
        if tool in UNDOABLE_TOOLS:
            return "undoable"
        if tool in NOT_UNDOABLE_TOOLS:
            return "journal"
        return None

    def check_project(self):
        from config_loader import CONFIG_PATH
        import json
        # Windows can report identical mtimes for two rapid same-size writes.
        # Read only the project identity, not the decrypted credentials or a
        # cached full configuration. No Undo/Redo is exposed while unreadable.
        with self._lock:
            try:
                data=json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
                if not isinstance(data,dict):return False
            except FileNotFoundError:
                data={}
            except (OSError,ValueError):
                return False
            project=str(data.get("ue_project_path") or "").casefold()
            if self._project is not None and project != self._project:
                self._entries.clear()
                self._redo.clear()
                self.flash = None
                self._version += 1
            self._project = project
            return True

    def begin(self, tool: str, args: dict | None = None) -> Entry | None:
        if not self.check_project():return None
        kind = self.classify(tool, args)
        with self._lock:
            self._activity = tool
        if kind is None:
            self._notify()
            return None
        with self._lock:
            entry_id = self._next_id
            self._next_id += 1
            category = UNDOABLE_TOOLS.get(tool) or NOT_UNDOABLE_TOOLS.get(tool) or "act_script"
            target = _target(args)
            if tool == "ue_set_material":
                # The actor/Blueprint that gets the material, not the material itself.
                target = _target({"target": (args or {}).get("target") or (args or {}).get("identifier")}) or target
            entry = Entry(entry_id, self._turn, tool, category, target, None)
            if tool in _DELETES_ASSETS and (_DELETES_ASSETS[tool] is None
                                            or str((args or {}).get("action", "")).strip().lower() == _DELETES_ASSETS[tool]):
                entry.deleted_assets = _asset_names(args)
            if kind == "undoable":
                entry.title = f"Pixie #{entry_id}: {entry.model_label}"[:120]
            self._entries.append(entry)
        self._notify()
        return entry

    def finish(self, entry: Entry | None, result: str) -> None:
        with self._lock:
            self._activity = None
            if entry is not None:
                ok = not str(result).lstrip().startswith("❌")
                entry.state = "done" if ok else "failed"
                entry.finished = time.time()
                entry.detail = _short(result)
                if ok and entry.title:
                    self._redo.clear()  # a successful new undoable edit invalidates redo
        self._notify()

    def end_turn(self) -> None:
        """The model's turn is over: the user's next command is a new group for "undo the last one"."""
        with self._lock:
            self._activity = None
            if self._entries and self._entries[-1].turn == self._turn:
                self._turn += 1
        self._notify()

    # ---------- reading ----------
    def activity(self) -> str | None:
        """Name of the tool running right now (or None)."""
        return self._activity

    def running(self) -> Entry | None:
        with self._lock:
            for entry in reversed(self._entries):
                if entry.state == "running":
                    return entry
        return None

    def last(self, n: int = 5) -> list[Entry]:
        with self._lock:
            return list(self._entries)[-n:]

    def undo_group(self) -> list[Entry]:
        """Undoable actions of the last command that has any (newest first)."""
        if not self.check_project():return []
        with self._lock:
            done = [e for e in self._entries if e.undoable]
            if not done:
                return []
            turn = done[-1].turn
            return [e for e in reversed(done) if e.turn == turn]

    def turn_entries(self, turn: int) -> list[Entry]:
        """Every journal entry of one command (undoable or not), oldest first."""
        with self._lock:
            return [e for e in self._entries if e.turn == turn]

    def failed_titles(self) -> list[str]:
        """Editor step titles of Pixie's own FAILED steps (a failed script may still have left a transaction)."""
        with self._lock:
            return [e.title for e in self._entries if e.title and e.state == "failed"]

    def title_ids(self) -> dict[str, int]:
        """title -> journal id of every undoable step Pixie made in this session."""
        with self._lock:
            return {e.title: e.id for e in self._entries if e.title}

    def mark_undone(self, entries: list[Entry]) -> None:
        with self._lock:
            for entry in entries:
                entry.state = "undone"
            if entries:
                self._redo.append(list(reversed(entries)))  # each group, oldest to newest; LIFO across commands
        _ledger_undone(entries, True)
        self._notify()

    def redo_group(self) -> list[Entry]:
        if not self.check_project():return []
        with self._lock:
            while self._redo:
                group = [e for e in self._redo[-1] if e.state == "undone"]
                if group:
                    return group
                self._redo.pop()
            return []

    def mark_redone(self, entries: list[Entry]) -> None:
        with self._lock:
            for entry in entries:
                entry.state = "done"
            completed = {e.id for e in entries}
            self._redo = [[e for e in group if e.id not in completed and e.state == "undone"]
                          for group in self._redo]
            self._redo = [group for group in self._redo if group]
        _ledger_undone(entries, False)
        self._notify()

    def summary(self, limit: int = 12) -> str:
        """Short history for the model after reconnecting without a saved context."""
        with self._lock:
            rows = [e for e in self._entries if e.state in ("done", "undone", "failed")][-limit:]
        if not rows:
            return ""
        state_text = {"done": "done", "undone": "UNDONE by the user", "failed": "failed"}
        return "\n".join(f"- #{e.id} {e.tool} ({e.model_label}): {state_text[e.state]}. {e.detail}" for e in rows)

    # ---------- undo from the panel / hotkey ----------
    def request_undo(self, source: str = "panel") -> bool:
        """Starts undoing the last command in the background (the panel and the hotkey do not wait for Unreal).
        False: an undo is already running or there is nothing to run it."""
        with self._lock:
            if self._undo_busy or self.undo_handler is None:
                return False
            self._undo_busy = True
            self.flash = ("busy", "", time.time())
        self._notify()

        def work() -> None:
            try:
                text = self.undo_handler() if self.undo_handler else "❌"
            except Exception as exc:  # undo must not crash the panel
                text = f"❌ {exc}"
            ok = text.lstrip().startswith("✅")
            with self._lock:
                self._undo_busy = False
                self.flash = ("ok" if ok else "error", text.lstrip("✅❌ ").strip(), time.time())
            if ok:
                where = "the Pixie panel" if source == "panel" else "the undo hotkey"
                self.add_note(f"[Note: the user pressed Undo via {where}. Result: {text.strip()} "
                              "Those changes are no longer in the project — do not redo them unless asked.]")
            self._notify()

        threading.Thread(target=work, name="pixie-undo", daemon=True).start()
        return True

    @property
    def undo_busy(self) -> bool:
        return self._undo_busy

    def show_flash(self, kind: str, text: str) -> None:
        """A short message on the panel island (kind: ok | error | busy)."""
        with self._lock:
            self.flash = (kind, str(text)[:160], time.time())
        self._notify()

    # ---------- notes for the model ----------
    def add_note(self, text: str) -> None:
        """An event outside the voice dialog (for example, undo by the panel button).
        Passed to the model together with the next tool result."""
        with self._lock:
            self._notes.append(text)

    def take_notes(self) -> list[str]:
        with self._lock:
            notes, self._notes = self._notes, []
        return notes


def _ledger_undone(entries, undone: bool) -> None:
    """Undone/redone asset changes stop/start counting as 'changed by Pixie' (asset_ledger)."""
    try:
        import asset_ledger
        asset_ledger.set_undone([getattr(e, "id", None) for e in entries], undone)
    except Exception:
        pass


def _short(result: str, limit: int = 140) -> str:
    text = " ".join(str(result).replace("✅ UE5:", "").split())
    return text[:limit] + ("…" if len(text) > limit else "")


journal = Journal()
