"""Undo and redo of Pixie's actions in Unreal (by voice: the ue_undo tool; by button: the panel).

The user's last command is undone as a whole: all undoable actions of one model turn.
Safety: undo goes through the PixieBridge plugin and removes an entry from the editor's edit history only
if it is on top of the history and its title matches the title in Pixie's journal. If the
user changed something themselves after Pixie, undo refuses and leaves their work alone.
"""

from __future__ import annotations

import json

from action_journal import journal
from ue_bridge import _payload_error_from_text, get_bridge

_UNDO_SCRIPT = r'''
lib = getattr(unreal, "PixieBlueprintLibrary", None)
if lib is None:
    # Without the plugin the edit history cannot be read, but a step can still be undone: the editor console command
    # TRANSACTION UNDO/REDO, the same as Ctrl+Z / Ctrl+Y. Every Pixie action is exactly one step.
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    for _ in range(int(steps)):
        unreal.SystemLibrary.execute_console_command(world, "TRANSACTION REDO" if mode == "redo" else "TRANSACTION UNDO")
    _output({"fallback": True, "done": int(steps)})
else:
    def _cmd(req):
        return json.loads(lib.execute(json.dumps(req)))
    hist = _cmd({"cmd": "history", "limit": 60})
    if not hist.get("ok"):
        _output({"error": hist.get("error", "history unavailable")})
    else:
        stack = hist["redo"] if mode == "redo" else hist["undo"]
        wanted = set(titles)
        done = []
        top = stack[0] if stack else ""
        for title in stack:
            if title not in wanted:
                break
            r = _cmd({"cmd": mode, "expect_title": title, "all": True})
            if not r.get("ok"):
                break
            done.extend(r.get("undone") or r.get("redone") or [title])
        _output({"done": done, "top": top})
'''

_HISTORY_SCRIPT = r'''
lib = getattr(unreal, "PixieBlueprintLibrary", None)
if lib is None:
    _output({"error": "no_plugin"})
else:
    _output(json.loads(lib.execute(json.dumps({"cmd": "history", "limit": 10}))))
'''

NO_PLUGIN = ("Отмена голосом и кнопкой работает через плагин PixieBridge, а он в этом проекте не установлен. "
             "Нажми Ctrl+Z в редакторе Unreal: каждое действие Pixie — один шаг отмены.")


def _run(script: str, **bindings) -> dict:
    header = "\n".join(f"{k} = {v!r}" for k, v in bindings.items())
    try:
        data = get_bridge().run(f"{header}\n{script}", transact=False)
    except Exception as exc:
        return {"error": f"Unreal недоступен: {exc}"}
    if not data.get("success", True):
        return {"error": str(data.get("result") or "ошибка скрипта")[:400]}
    out = data.get("output")
    if isinstance(out, list):
        out = "\n".join(str(i.get("output", i)) if isinstance(i, dict) else str(i) for i in out)
    text = str(out or "").strip()
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    err = _payload_error_from_text(text)
    return {"error": err or "Unreal не вернул ответ"}


def undo_last(redo: bool = False) -> str:
    """Undoes (or redoes) Pixie's last command. Returns text for the user/model."""
    group = journal.redo_group() if redo else journal.undo_group()
    if not group:
        return ("❌ Нечего возвращать: Pixie ничего не отменяла." if redo
                else "❌ Отменять нечего: в этой сессии Pixie ещё ничего не меняла в Unreal.")
    titles = [e.title for e in group if e.title]
    if not titles:
        return "❌ В последней команде не было действий, которые отменяются через историю правок Unreal."
    data = _run(_UNDO_SCRIPT, mode="redo" if redo else "undo", titles=titles, steps=len(titles))
    if data.get("fallback"):
        if redo:
            journal.mark_redone(group)
        else:
            journal.mark_undone(group)
        labels = ", ".join(e.model_label for e in group)
        verb = "Вернула" if redo else "Отменила"
        return (f"✅ {verb}: {labels} ({len(titles)} шаг. истории правок). Плагин PixieBridge не установлен, поэтому "
                "я не могу проверить, менял ли пользователь что-то после меня — скажи ему: если откатилось лишнее, "
                "Ctrl+Y в редакторе вернёт. С плагином (кнопка на главном экране Pixie) отмена проверяет историю сама.")
    if data.get("error"):
        return f"❌ Не получилось: {data['error']}"
    done = set(data.get("done") or [])
    if not done:
        top = data.get("top") or ""
        if top and top not in titles:
            return (f"❌ Не отменяю: после действия Pixie в редакторе была другая правка («{top}»). "
                    "Чтобы не задеть твою работу, отмени вручную через Ctrl+Z или Edit → Undo History.")
        # Unreal does not keep transactions without changes: so there was nothing to undo.
    if redo:
        journal.mark_redone(group)
    else:
        journal.mark_undone(group)
    labels = ", ".join(e.model_label for e in group)
    verb = "Вернула" if redo else "Отменила"
    return f"✅ {verb}: {labels} ({len(group)} действ.)"


def history_text() -> str:
    data = _run(_HISTORY_SCRIPT)
    if data.get("error") == "no_plugin":
        return "❌ " + NO_PLUGIN
    if data.get("error"):
        return f"❌ {data['error']}"
    return "✅ История правок редактора (новые сверху): " + json.dumps(
        {"undo": data.get("undo", []), "redo": data.get("redo", [])}, ensure_ascii=False)


def ue_undo_tool(action: str = "undo") -> str:
    action = (action or "undo").strip().lower()
    if action == "redo":
        return undo_last(redo=True)
    if action == "history":
        return history_text()
    return undo_last()
