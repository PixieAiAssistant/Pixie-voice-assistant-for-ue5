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
    # The unverified TRANSACTION UNDO fallback could undo the user's manual edits.
    _output({"error": "no_plugin"})
else:
    def _cmd(req):
        return json.loads(lib.execute(json.dumps(req)))
    def _stack():
        hist = _cmd({"cmd": "history", "limit": 100})
        if not hist.get("ok"):
            raise RuntimeError(hist.get("error", "history unavailable"))
        return hist["redo" if mode == "redo" else "undo"]
    wanted = set(titles)
    skippable = set(globals().get("selection_titles") or [])
    done, stepped, partial = [], [], []
    blocker, top = "", ""
    try:
        stack = _stack()
        top = stack[0] if stack else ""
        # Re-read the stack after each command, so repeated selection titles and
        # all=true's multi-transaction results cannot desynchronise iteration.
        for _ in range(500):
            if not stack or wanted.issubset(done):
                break
            title = stack[0]
            if title in wanted and title not in done:
                target = done
            elif mode == "undo" and title in skippable:
                # Selection/failed Pixie actions may be stepped over only if an
                # unhandled requested transaction lies directly underneath them.
                below = next((t for t in stack[1:] if t not in skippable), "")
                if below not in wanted or below in done:
                    blocker = below or title
                    break
                target = stepped
            else:
                blocker = title
                break
            r = _cmd({"cmd": mode, "expect_title": title, "all": True})
            actual = r.get("redone" if mode == "redo" else "undone") or []
            if not r.get("ok") or not actual or any(t != title for t in actual):
                blocker = title
                break
            if title not in partial:
                partial.append(title)
            stack = _stack()
            # The plugin limits the number of matching transactions per call.
            # Only mark a journal action complete after its entire title run is gone.
            if (title in wanted and title in stack) or (stack and stack[0] == title):
                continue
            partial.remove(title)
            if title not in target:
                target.append(title)
        if not blocker and stack and not wanted.issubset(done):
            blocker = stack[0]
        _output({"done": done, "top": top, "blocker": blocker, "stepped_over_selection": stepped, "partial": partial})
    except Exception as exc:
        _output({"done": done, "top": top, "blocker": blocker, "partial": partial,
                 "history_error": str(exc), "stepped_over_selection": stepped})
'''

_HISTORY_SCRIPT = r'''
lib = getattr(unreal, "PixieBlueprintLibrary", None)
if lib is None:
    _output({"error": "no_plugin"})
else:
    _output(json.loads(lib.execute(json.dumps({"cmd": "history", "limit": 10}))))
'''

NO_PLUGIN = ("PixieBridge is required to verify the Unreal edit history before undo/redo. Nothing was changed. "
             "Review Edit > Undo History in Unreal and use Ctrl+Z/Ctrl+Y manually if appropriate.")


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
    if data.get("fallback") or data.get("error") == "no_plugin":
        return "\u274c " + NO_PLUGIN
    if data.get("error"):
        return f"\u274c Did not work: {data['error']}"
    if data.get("history_error") and not data.get("done") and not data.get("partial"):
        return f"\u274c Could not verify edit history: {data['history_error']}. Nothing was changed."
    done = set(data.get("done") or [])
    completed = [e for e in group if e.title in done]
    labels = ", ".join(_result_label(e, redo) for e in completed)
    if not completed and (data.get("partial") or data.get("history_error") or done):
        return "\u26a0\ufe0f Undo/redo was interrupted or not fully verified. Check Unreal history; journal entries were preserved."
    if not completed:
        labels = ", ".join(_result_label(e, redo) for e in group)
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
        journal.mark_redone(completed)
    else:
        journal.mark_undone(completed)
    verb = "Redid" if redo else "Undid"
    if len(completed) != len(group) or data.get("partial") or data.get("history_error"):
        return (f"\u26a0\ufe0f Partial {'redo' if redo else 'undo'}: {len(completed)} of {len(group)} actions verified. "
                f"{labels}. Remaining actions were not marked complete. Blocked by: "
                f"{data.get('blocker') or data.get('history_error') or 'unverified history'}. "
                "Do not repeat automatically; review Unreal edit history.")
    text = f"\u2705 {verb} the last command. Result now: {labels} ({len(completed)} action(s))"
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
