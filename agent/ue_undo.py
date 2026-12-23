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
from ue_selection_titles import SELECTION_TITLES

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
        # Steps that only changed the selection (the user clicked an actor: "Clicking on Elements" /
        # "Щелчок по элементам") are stepped over when one of Pixie's steps lies right under them: undoing them
        # only restores the previous selection. Any other edit still stops the undo (the user's own work).
        skippable = set(globals().get("selection_titles") or [])
        done = []
        stepped = []
        top = stack[0] if stack else ""

        def _wanted_below(rest):
            for t in rest:
                if t in wanted and t not in done:
                    return True
                if t not in skippable:
                    return False
            return False

        for i, title in enumerate(stack):
            if title in wanted:
                r = _cmd({"cmd": mode, "expect_title": title, "all": True})
                if not r.get("ok"):
                    break
                done.extend(r.get("undone") or r.get("redone") or [title])
                continue
            if mode == "undo" and title in skippable and _wanted_below(stack[i + 1:]):
                r = _cmd({"cmd": mode, "expect_title": title, "all": True})
                if not r.get("ok"):
                    break
                stepped.append(title)
                continue
            break
        # The step that really blocks the undo: the first one that is neither Pixie's nor a selection click.
        blocker = next((t for t in stack if t not in wanted and t not in skippable), "")
        _output({"done": done, "top": top, "blocker": blocker, "stepped_over_selection": stepped})
'''

_HISTORY_SCRIPT = r'''
lib = getattr(unreal, "PixieBlueprintLibrary", None)
if lib is None:
    _output({"error": "no_plugin"})
else:
    _output(json.loads(lib.execute(json.dumps({"cmd": "history", "limit": 10}))))
'''

NO_PLUGIN = ("Undo by voice and by button works through the PixieBridge plugin, and it is not installed in this project. "
             "Press Ctrl+Z in the Unreal editor: each Pixie action is one undo step.")


def _run(script: str, **bindings) -> dict:
    header = "\n".join(f"{k} = {v!r}" for k, v in bindings.items())
    try:
        data = get_bridge().run(f"{header}\n{script}", transact=False)
    except Exception as exc:
        return {"error": f"Unreal is unavailable: {exc}"}
    if not data.get("success", True):
        return {"error": str(data.get("result") or "script error")[:400]}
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
    return {"error": err or "Unreal returned no reply"}


def undo_last(redo: bool = False) -> str:
    """Undoes (or redoes) Pixie's last command. Returns text for the user/model."""
    group = journal.redo_group() if redo else journal.undo_group()
    if not group:
        return ("❌ Nothing to redo: Pixie has not undone anything." if redo
                else "❌ Nothing to undo: Pixie has not changed anything in Unreal in this session.")
    titles = [e.title for e in group if e.title]
    if not titles:
        return "❌ The last command had no actions that can be undone through Unreal's edit history."
    deleted = [] if redo else _deleted_in_turn(group[0].turn)
    if deleted:
        # The same command also deleted asset FILES, which the editor's undo cannot bring back. Undoing its key
        # unmapping restored «Q → IA_Dash» for an IA_Dash that no longer exists (UE 5.5 run D1.6/D2.3, reproduced).
        names = {n.lower() for n in deleted}
        dangling = [e for e in group if e.category == "act_input" and e.target.lower() in names]
        if dangling:
            return (f"❌ Not undone: the last command also DELETED the asset(s) {', '.join(deleted)}, and undo cannot "
                    "bring deleted assets back — undoing its Enhanced Input change would leave a key bound to an asset "
                    "that does not exist. Nothing was changed. Tell the user; to have it back, create the Input Action "
                    "again (ue_input create_action) and bind the key (map_key).")
    # Pixie's own FAILED steps may have left a step in the history (a script that reported an error after a change):
    # they are stepped over like selection clicks, never taken for the user's work.
    skippable = sorted(set(SELECTION_TITLES) | set(journal.failed_titles()))
    data = _run(_UNDO_SCRIPT, mode="redo" if redo else "undo", titles=titles, steps=len(titles),
                selection_titles=skippable)
    if data.get("fallback"):
        if redo:
            journal.mark_redone(group)
        else:
            journal.mark_undone(group)
        labels = ", ".join(e.model_label for e in group)
        verb = "Redid" if redo else "Undid"
        return (f"✅ {verb}: {labels} ({len(titles)} edit history step(s)). The PixieBridge plugin is not installed, so "
                "I cannot check whether the user changed something after me. Tell them: if too much was rolled back, "
                "Ctrl+Y in the editor brings it back. With the plugin (button on Pixie's main screen) undo checks the history itself.")
    if data.get("error"):
        return f"❌ Did not work: {data['error']}"
    done = set(data.get("done") or [])
    labels = ", ".join(_result_label(e, redo) for e in group)
    if not done:
        top = data.get("top") or ""
        blocker = data.get("blocker") or top
        own = journal.title_ids()
        first_id = min(e.id for e in group)
        if not redo and blocker in own and own[blocker] < first_id:
            # The newest step in the history is an EARLIER command of Pixie's: Unreal keeps no step for an edit that
            # changed nothing (a value that was already set), so this command left nothing to undo. It used to be
            # refused as «another edit in the editor (Pixie #27 …)» — Pixie's own step (UE 5.5 run B2.7, reproduced).
            journal.mark_undone(group)
            return (f"✅ Nothing to roll back: the last command ({labels}) changed nothing in the editor (the values were "
                    f"already like that), so there was no step to undo. The command before it («{blocker}») is still in "
                    "place: tell the user so; undo it only if they ask again ('отмени ещё раз').")
        if top and top not in titles:
            return (f"❌ Not undoing: after Pixie's action there was another edit in the editor («{blocker}»). "
                    "To avoid touching your work, undo by hand with Ctrl+Z or Edit → Undo History.")
        if top and top in titles:
            # Pixie's own step is on top but the plugin refused to take it back: nothing changed. It used to fall
            # through to «✅ Undid» (UE 5.9 run review of ue_undo.py).
            return (f"❌ Undo did not work: the editor refused to take back «{top}», nothing was changed. Tell the user "
                    "and do not say it is undone; Ctrl+Z in the editor is the manual way.")
        # Unreal keeps no step for an edit that changed nothing: there was nothing to take back.
        if redo:
            journal.mark_redone(group)
        else:
            journal.mark_undone(group)
        if deleted:
            # Deleting an asset clears the editor's undo history: the command did change something.
            return (f"❌ Not undone: the last command DELETED the asset(s) {', '.join(deleted)}. Unreal cannot bring "
                    "deleted assets back and drops the undo steps of that command. Nothing was changed now; say so "
                    "plainly and offer to make them again.")
        return (f"✅ Nothing to {'redo' if redo else 'undo'} in the editor: the last command ({labels}) left no step "
                "in the edit history (it changed nothing). Say so plainly; do not claim anything was rolled back.")
    if redo:
        journal.mark_redone(group)
    else:
        journal.mark_undone(group)
    verb = "Redid" if redo else "Undid"
    text = f"✅ {verb} the last command. Result now: {labels} ({len(group)} action(s))"
    if deleted:
        text += (f". The asset(s) {', '.join(deleted)} deleted by that command are NOT restored (undo cannot bring "
                 "deleted assets back): say so — what referenced them now shows a default/empty slot.")
    created = [] if redo else _created_in_turn(group[0].turn)
    if created:
        text += (f". NOT removed by undo: the new asset file(s) {', '.join(created)} made by that command stay in the "
                 "project (undo never deletes files) — say so, and delete them with ue_delete_asset if the user wants "
                 "everything gone.")
    return text


def _result_label(entry, redo: bool) -> str:
    """What the undo LEFT, in plain words: «Undid: spawned actor Table_Lamp, deleted actor BP_SmartLamp» was read
    as «spawned the lamp and deleted the smart lamp» — the opposite of what happened (UE 5.9 run B1.12)."""
    name = entry.target or "?"
    if redo:
        return f"{entry.model_label} done again"
    if entry.category in ("act_new_actor", "act_copy"):
        return f"«{name}» is gone again (its creation was undone)"
    if entry.category == "act_delete":
        return f"«{name}» is back (its deletion was undone)"
    if entry.category == "act_set_material":
        return f"«{name}» has its previous material again"
    return f"{entry.model_label} taken back"


def _created_in_turn(turn: int) -> list[str]:
    """Asset files created by the command `turn` (Input Actions, Blueprints, materials, textures) — undo keeps them."""
    from action_journal import CREATES_ASSET_TOOLS
    names: list[str] = []
    for entry in journal.turn_entries(turn):
        if entry.state not in ("done", "undone"):
            continue
        # ue_input entries without an undo title are create_action / create_context (new .uasset files).
        if entry.tool in CREATES_ASSET_TOOLS or (entry.tool == "ue_input" and entry.title is None):
            if entry.target and entry.target not in names:
                names.append(entry.target)
    return names


def _deleted_in_turn(turn: int) -> list[str]:
    """Names of asset files successfully deleted by the command `turn`."""
    names: list[str] = []
    for entry in journal.turn_entries(turn):
        if entry.state == "done" and entry.deleted_assets:
            names.extend(n for n in entry.deleted_assets if n not in names)
    return names


def history_text() -> str:
    data = _run(_HISTORY_SCRIPT)
    if data.get("error") == "no_plugin":
        return "❌ " + NO_PLUGIN
    if data.get("error"):
        return f"❌ {data['error']}"
    return "✅ Editor edit history (newest first): " + json.dumps(
        {"undo": data.get("undo", []), "redo": data.get("redo", [])}, ensure_ascii=False)


def _steps(value) -> int:
    try:
        return max(1, min(10, int(float(str(value).strip() or 1))))
    except (TypeError, ValueError):
        return 1


def ue_undo_tool(action: str = "undo", steps=1) -> str:
    """steps: how many of Pixie's last commands to undo/redo, one after another (stops at the first refusal)."""
    action = (action or "undo").strip().lower()
    if action == "history":
        return history_text()
    redo = action == "redo"
    count = _steps(steps)
    if count == 1:
        return undo_last(redo=redo)
    done, lines = 0, []
    for _ in range(count):
        text = undo_last(redo=redo)
        if not text.lstrip().startswith("✅"):
            lines.append(text)
            break
        done += 1
        lines.append(text)
    head = "✅" if done == count else ("⚠️" if done else "❌")
    verb = "redone" if redo else "undone"
    summary = f"{head} {done} of {count} command(s) {verb}."
    if done < count:
        summary += " The rest was NOT " + verb + ": say so honestly."
    return summary + "\n" + "\n".join(lines)
