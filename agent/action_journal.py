"""Журнал действий Pixie в Unreal: что она изменила, что можно отменить, что делает прямо сейчас.

Зачем:
* «Отмени последнее» голосом, кнопкой на панели и горячей клавишей. Каждое изменяющее действие идёт
  в Unreal одной транзакцией с уникальным заголовком «Pixie #N: …». Отмена снимает её, только если она
  лежит на вершине истории правок редактора (проверяет плагин PixieBridge). Если пользователь после
  Pixie менял что-то сам, отмена откажется и не тронет его работу.
* Статус на панели: что Pixie делает сейчас и что сделала последним.
* Сводка для модели после переподключения к Gemini без сохранённого контекста.

Модуль не зависит от Gemini и Tk: его используют main.py (диспетчер инструментов), ue_bridge
(заголовок транзакции), hotkeys и control_pill (панель). Всё потокобезопасно.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

# Инструмент -> категория (ключ перевода act_* в localization.py) для изменяющих инструментов.
# Отменяемые идут в Unreal одной транзакцией редактора.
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
    "ue_input": "act_input",
}

# Меняют проект, но через Undo редактора не отменяются (новые файлы, сохранение, загрузка карты).
# Попадают в журнал для честной истории; отмена их пропускает.
NOT_UNDOABLE_TOOLS: dict[str, str] = {
    "ue_bp_create": "act_new_blueprint",
    "ue_material_create": "act_new_material",
    "ue_save_level": "act_save",
    "ue_load_level": "act_load",
    "ue_compile_blueprint": "act_compile",
}

# Действия, которые только читают (у инструментов с параметром action).
READ_ONLY_ACTIONS = {"list", "list_interfaces", "plugin_status", "open", "read", "find", "describe", "status",
                     "list_mappings", "find_nodes"}

# Действия, которые создают новые ассеты (файлы): Undo редактора их не убирает.
CREATES_FILES_ACTIONS = {"create_action", "create_context", "duplicate"}

# Откуда брать имя объекта для подписи: первый непустой аргумент.
_TARGET_ARGS = ("label", "identifier", "child_identifier", "blueprint_path", "asset_path", "material_path",
                "action_path", "context_path", "target", "level_path", "class_path", "name", "shape")

# Короткие английские названия для сводки, которую видит модель.
_MODEL_NAMES = {
    "act_actor": "actor change", "act_new_actor": "spawned actor", "act_delete": "deleted actor",
    "act_copy": "duplicated actor", "act_blueprint": "Blueprint change", "act_new_blueprint": "new Blueprint",
    "act_camera": "camera change", "act_script": "Python script", "act_material": "material graph change",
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
    category: str              # ключ act_* (перевод на языке интерфейса делает панель)
    target: str                # имя объекта: BP_Door, Lamp…
    title: str | None          # заголовок транзакции в Unreal (None — не отменяется)
    started: float = field(default_factory=time.time)
    finished: float = 0.0
    state: str = "running"     # running | done | failed | undone
    detail: str = ""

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
        self._turn = 1
        self._listeners: list[Callable[[], None]] = []
        self._notes: list[str] = []
        self._redo: list[Entry] = []
        self._undo_busy = False
        self._activity: str | None = None
        self._version = 0
        # Последнее сообщение для панели: (вид, текст, время). Вид: busy | ok | error.
        self.flash: tuple[str, str, float] | None = None
        self.undo_handler: Callable[[], str] | None = None  # main.py ставит функцию отмены

    # ---------- подписка (панель) ----------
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
        """Растёт при каждом изменении — панель перерисовывается только по нему."""
        return self._version

    # ---------- запись ----------
    def classify(self, tool: str, args: dict | None = None) -> str | None:
        """'undoable' | 'journal' | None (только чтение)."""
        action = str((args or {}).get("action", "")).strip().lower()
        if action and action in READ_ONLY_ACTIONS:
            return None
        if action in CREATES_FILES_ACTIONS:
            return "journal"
        if tool in UNDOABLE_TOOLS:
            return "undoable"
        if tool in NOT_UNDOABLE_TOOLS:
            return "journal"
        return None

    def begin(self, tool: str, args: dict | None = None) -> Entry | None:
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
            entry = Entry(entry_id, self._turn, tool, category, target, None)
            if kind == "undoable":
                entry.title = f"Pixie #{entry_id}: {entry.model_label}"[:120]
                self._redo = []  # новая правка, как и в редакторе, делает «повтор» невозможным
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
        self._notify()

    def end_turn(self) -> None:
        """Ход модели закончен: следующая команда пользователя — новая группа для «отмени последнее»."""
        with self._lock:
            self._activity = None
            if self._entries and self._entries[-1].turn == self._turn:
                self._turn += 1
        self._notify()

    # ---------- чтение ----------
    def activity(self) -> str | None:
        """Имя инструмента, который выполняется прямо сейчас (или None)."""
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
        """Отменяемые действия последней команды, в которой они есть (новые — первыми)."""
        with self._lock:
            done = [e for e in self._entries if e.undoable]
            if not done:
                return []
            turn = done[-1].turn
            return [e for e in reversed(done) if e.turn == turn]

    def mark_undone(self, entries: list[Entry]) -> None:
        with self._lock:
            for entry in entries:
                entry.state = "undone"
            self._redo = list(reversed(entries))  # возвращать — от старого к новому
        self._notify()

    def redo_group(self) -> list[Entry]:
        with self._lock:
            return [e for e in self._redo if e.state == "undone"]

    def mark_redone(self, entries: list[Entry]) -> None:
        with self._lock:
            for entry in entries:
                entry.state = "done"
            self._redo = []
        self._notify()

    def summary(self, limit: int = 12) -> str:
        """Короткая история для модели после переподключения без сохранённого контекста."""
        with self._lock:
            rows = [e for e in self._entries if e.state in ("done", "undone", "failed")][-limit:]
        if not rows:
            return ""
        state_text = {"done": "done", "undone": "UNDONE by the user", "failed": "failed"}
        return "\n".join(f"- #{e.id} {e.tool} ({e.model_label}): {state_text[e.state]}. {e.detail}" for e in rows)

    # ---------- отмена с панели / горячей клавишей ----------
    def request_undo(self, source: str = "panel") -> bool:
        """Запускает отмену последней команды в фоне (панель и горячая клавиша не ждут Unreal).
        False — отмена уже идёт или её некому выполнить."""
        with self._lock:
            if self._undo_busy or self.undo_handler is None:
                return False
            self._undo_busy = True
            self.flash = ("busy", "", time.time())
        self._notify()

        def work() -> None:
            try:
                text = self.undo_handler() if self.undo_handler else "❌"
            except Exception as exc:  # отмена не должна ронять панель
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

    # ---------- заметки для модели ----------
    def add_note(self, text: str) -> None:
        """Событие вне голосового диалога (например, отмена кнопкой на панели).
        Отдаётся модели вместе со следующим ответом инструмента."""
        with self._lock:
            self._notes.append(text)

    def take_notes(self) -> list[str]:
        with self._lock:
            notes, self._notes = self._notes, []
        return notes


def _short(result: str, limit: int = 140) -> str:
    text = " ".join(str(result).replace("✅ UE5:", "").split())
    return text[:limit] + ("…" if len(text) > limit else "")


journal = Journal()
