"""Which project assets Pixie created, and which EXISTING ones (not created by her) she changed in this session.

Why (UE 5.6 stress run D-03/D-04): asked for "the light turns on when you walk up to the door", Pixie added a light
component and graph nodes to the TEMPLATE door Blueprint /Game/.../BP_DoorFrame; the fall-damage request changed the
template BP_ThirdPersonCharacter. "Убери всё, что мы добавили" then deleted the actors only and Pixie said "всё
убрала / вернула к исходному" while both template assets stayed changed. Actors carry a PixieCreated tag, assets had
nothing. This ledger gives ue_list_actors(created_by_pixie) and ue_delete_actor(all_created_by_pixie) the facts to
say honestly what is still changed, and lets the model ask before it edits someone else's asset.
"""

from __future__ import annotations

import re
import threading

# tool -> argument names that hold the asset the tool CHANGES.
_MODIFIERS: dict[str, tuple[str, ...]] = {
    "ue_bp_components": ("blueprint_path",),
    "ue_bp_graph_edit": ("blueprint_path",),
    "ue_bp_variables": ("blueprint_path",),
    "ue_bp_functions": ("blueprint_path",),
    "ue_bp_template": ("blueprint_path",),
    "ue_set_blueprint_property": ("blueprint_path",),
    "ue_material_edit": ("material_path",),
    "ue_configure_camera": ("target",),
}
# Read-only actions of the modifying tools.
_READ_ACTIONS = {"list", "get", "read", "describe", "list_templates", "list_interfaces", "plugin_status", "open",
                 "list_mappings"}

_lock = threading.Lock()
_created: set[str] = set()
# One mark per changing tool call: (journal entry id or None, asset path, what). Marks of undone entries are skipped.
_marks: list[tuple[int | None, str, str]] = []
_undone: set[int] = set()


def _pkg(path) -> str:
    text = str(path or "").strip().strip('"').strip("'")
    if not text.startswith("/"):
        return ""
    return text.split(".", 1)[0] if "." in text.rsplit("/", 1)[-1] else text


def _applied(result: str) -> bool:
    text = str(result or "").lstrip()
    while text.startswith("[Note:") and "\n" in text:
        text = text.split("\n", 1)[1].lstrip()
    if text.startswith("❌") or text.startswith("⛔"):
        return False
    return not text.startswith("⚠️ DUPLICATE")


def note(tool: str, args: dict | None, result: str, entry_id: int | None = None) -> None:
    """Called after every tool call of Pixie (entry_id: its action-journal entry, so ue_undo can take it back)."""
    args = dict(args or {})
    if not _applied(result):
        return
    action = str(args.get("action") or "").strip().lower()
    with _lock:
        if tool == "ue_bp_create" or tool == "ue_material_create":
            path = _pkg(args.get("asset_path") or args.get("blueprint_path"))
            if path:
                _created.add(path)
            return
        if tool == "ue_input":
            if action in ("create_action", "create_context"):
                path = _pkg(args.get("asset_path"))
                if path:
                    _created.add(path)
            elif action in ("map_key", "unmap_key"):
                _mark(_pkg(args.get("context_path")), f"{action} {args.get('key', '')}".strip(), entry_id)
            return
        if tool == "ue_bp_manage":
            if action == "duplicate":
                path = _pkg(args.get("new_path"))
                if path:
                    _created.add(path)
            elif action in ("reparent", "add_interface", "remove_interface"):
                _mark(_pkg(args.get("blueprint_path")), action, entry_id)
            elif action == "delete":
                _forget(_pkg(args.get("blueprint_path")))
            return
        if tool in ("generate_texture", "ue_import", "generate_mesh", "generate_sound", "blender_run"):
            # Imported files are new assets too: «убери всё» left T_Wood behind because the list did not name it
            # (UE 5.9 run F2.5/F2.6).
            for path in re.findall(r'"(?:asset|material)":\s*"(/Game/[^"]+)"', str(result or "")):
                pkg = _pkg(path)
                if pkg:
                    _created.add(pkg)
            return
        if tool == "ue_delete_asset":
            raw = args.get("paths")
            items = raw if isinstance(raw, (list, tuple)) else str(raw or "").replace(";", ",").split(",")
            for item in items:
                _forget(_pkg(item))
            return
        keys = _MODIFIERS.get(tool)
        if not keys or action in _READ_ACTIONS:
            return
        for key in keys:
            path = _pkg(args.get(key))
            if path:
                _mark(path, tool.replace("ue_", "") + (f" {action}" if action else ""), entry_id)


def _mark(path: str, what: str, entry_id: int | None = None) -> None:
    if path and path not in _created:
        _marks.append((entry_id, path, what))


def _forget(path: str) -> None:
    if path:
        _created.discard(path)
        _marks[:] = [m for m in _marks if m[1] != path]


def set_undone(entry_ids, undone: bool) -> None:
    """ue_undo / redo of journal entries: their asset changes are taken back / done again."""
    with _lock:
        for entry_id in entry_ids:
            if entry_id is None:
                continue
            if undone:
                _undone.add(int(entry_id))
            else:
                _undone.discard(int(entry_id))


def modified_existing() -> dict[str, list[str]]:
    with _lock:
        out: dict[str, list[str]] = {}
        for entry_id, path, what in _marks:
            if entry_id is not None and entry_id in _undone:
                continue
            items = out.setdefault(path, [])
            if what and what not in items:
                items.append(what)
        return out


def created_assets() -> list[str]:
    with _lock:
        return sorted(_created)


def summary_note() -> str:
    """'' or a note for 'what did we add / remove everything we added' results."""
    changed = modified_existing()
    created = created_assets()
    parts = []
    if created:
        parts.append("Assets YOU created in this conversation (delete them with ue_delete_asset if the user wants "
                     "everything removed): " + ", ".join(created[:12]) + ".")
    if changed:
        listed = "; ".join(f"{path} ({', '.join(what[:4])})" for path, what in list(changed.items())[:8])
        parts.append("EXISTING assets you CHANGED (not created by you, deleting actors does not restore them): "
                     + listed + ". Undo those changes with ue_undo (one step per request) or tell the user plainly "
                     "that these assets stay changed — never say everything is back to how it was while one is listed.")
    return ("\n[Pixie assets: " + " ".join(parts) + "]") if parts else ""


def reset() -> None:
    with _lock:
        _created.clear()
        _marks.clear()
        _undone.clear()
