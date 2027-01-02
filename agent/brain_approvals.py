"""One-shot, run-bound permission requests from native provider worker threads.

The console only resolves explicit option IDs. No textual model/chat input, hidden
window, expiry, provider cancellation or job lifecycle transition can grant permission.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import threading
import time
import uuid
from typing import Callable, Mapping

_DEFAULT = {"allow": "allow_once", "deny": "deny"}
_LABELS = frozenset(("allow_once", "allow_session", "deny", "cancel"))
_lock = threading.RLock()
_pending: dict[str, _Request] = {}


@dataclass(frozen=True)
class Approval:
    id: str
    job_id: int
    run_number: int
    title: str
    details: str
    options: tuple[tuple[str, str], ...]
    expires: float


@dataclass
class _Request:
    view: Approval
    job: object
    cancel: Callable[[], bool] | None = None
    ready: threading.Event = field(default_factory=threading.Event)
    decision: str | None = None
    closed: bool = False


def _valid(req: _Request) -> bool:
    job = req.job
    if (getattr(job, 'id', None) != req.view.job_id
            or getattr(job, 'run_number', None) != req.view.run_number
            or getattr(job, 'state', None) != 'running'
            or getattr(job, 'cancel_requested', False)
            or getattr(job, 'meta', {}).get('_deleted')
            or time.monotonic() >= req.view.expires):
        return False
    try:
        return not (req.cancel and req.cancel())
    except Exception:
        return False


def _close(req: _Request, decision: str | None) -> None:
    req.decision = decision
    req.closed = True
    _pending.pop(req.view.id, None)
    req.ready.set()


def pending(job=None) -> tuple[Approval, ...]:
    """Immutable snapshots suitable for Tk polling; stale replies are never accepted."""
    with _lock:
        return tuple(req.view for req in _pending.values()
                     if (job is None or req.job is job) and _valid(req))


def resolve(request_id: str, job_id: int, run_number: int, option: str) -> bool:
    """Resolve exactly one matching, live provider request from its explicit UI button."""
    with _lock:
        req = _pending.get(request_id)
        if req is None or (req.view.job_id, req.view.run_number) != (job_id, run_number):
            return False
        if not _valid(req):
            _close(req, None)
            return False
        if option not in dict(req.view.options):
            return False
        _close(req, option)
        return True


def request(job, title: str, details: str, options: Mapping[str, str] | None = None,
            timeout: float = 300, cancel: Callable[[], bool] | None = None) -> str | None:
    """Worker-only blocking wait. Returns the chosen provider option ID or None.

    ``cancel`` is a fast nonblocking predicate tied to the native provider request.
    No user consent is stored globally, inferred from text, or reused by the broker.
    """
    choices = tuple((str(k), str(v)) for k, v in (_DEFAULT if options is None else options).items())
    if not choices or any(not k or not v for k, v in choices):
        return None
    if len({k for k, _ in choices}) != len(choices):
        return None
    view = Approval(uuid.uuid4().hex, job.id, job.run_number, str(title), str(details), choices,
                    time.monotonic() + max(0.0, float(timeout)))
    req = _Request(view, job, cancel)
    with _lock:
        if not _valid(req):
            return None
        _pending[view.id] = req
    job.add_event('approval_request', view.title, approval_id=view.id, details=view.details)
    try:
        from brain_console import request_show
        request_show(view.job_id, view.run_number, view.id)
    except Exception:
        pass
    while not req.ready.wait(0.1):
        with _lock:
            if not _valid(req):
                _close(req, None)
    with _lock:
        decision = req.decision if _valid(req) else None
    # Do not publish a previous run's result into a resumed session.
    if job.run_number == view.run_number and not getattr(job, 'meta', {}).get('_deleted'):
        label = dict(choices).get(decision) if decision is not None else None
        job.add_event('approval_result', label or '', approval_id=view.id,
                      decision_label=label or 'expired')
    return decision


# Stable UI descriptors; preserve exact commands, paths and provider payloads.
_ACTIONS = {
    "network access":"brain_action_network", "file changes":"brain_action_file_changes",
    "command execution":"brain_action_command", "extra permissions":"brain_action_extra",
    "tool confirmation":"brain_action_tool", "Tool permission":"brain_action_tool",
    "run_command":"brain_action_command", "Bash":"brain_action_command",
    "write_file":"brain_action_write", "Write":"brain_action_write",
    "edit_file":"brain_action_edit", "Edit":"brain_action_edit", "MultiEdit":"brain_action_edit",
    "delete_path":"brain_action_delete", "kill_process":"brain_action_process", "open_app":"brain_action_app",
    "open_url":"brain_action_url", "type_text":"brain_action_type", "press_key":"brain_action_key",
    "window_control":"brain_action_window", "clipboard":"brain_action_clipboard",
    "execute_unreal_python":"brain_action_unreal_python", "unreal_mcp":"brain_action_mcp",
}
_FIELDS = {
    "shell":"brain_field_shell", "cwd":"brain_field_cwd", "timeout":"brain_field_timeout",
    "command":"brain_field_command", "path":"brain_field_path", "content":"brain_field_content",
    "old_text":"brain_field_old", "new_text":"brain_field_new", "recursive":"brain_field_recursive",
    "reason":"brain_field_reason", "changes":"brain_field_changes", "network":"brain_field_network",
    "grantRoot":"brain_field_path", "permissions":"brain_field_permissions",
    "additionalPermissions":"brain_action_extra", "kind":"brain_field_kind", "rawInput":"brain_field_input",
    "locations":"brain_field_locations", "input":"brain_field_input", "tool":"brain_field_tool",
}


def display_title(raw: str, lang: str) -> str:
    from localization import _ as loc
    raw = str(raw or "")
    provider, sep, action = raw.partition(": ")
    key = _ACTIONS.get(action if sep and provider in {"Codex","Claude Code"} else raw)
    if not key:
        return raw  # provider-supplied descriptions are not Pixie UI labels
    label = loc(key,lang)
    return f"{provider}: {label}" if sep else label


def display_details(title: str, raw: str, lang: str) -> str:
    import json
    from localization import _ as loc
    raw = str(raw or "")
    try:
        fields=json.loads(raw)
    except (ValueError,TypeError):
        return raw
    if not isinstance(fields,dict) or not any(k in _FIELDS for k in fields):
        return raw
    lines=[]
    for key,value in fields.items():
        name=loc(_FIELDS[key],lang) if key in _FIELDS else key
        if isinstance(value,bool):
            value=loc("brain_field_yes" if value else "brain_field_no",lang)
        elif not isinstance(value,str):
            value=json.dumps(value,ensure_ascii=False,indent=2)
        # Put raw text on its own line. Never truncate or alter the requested action.
        lines.append(f"{name}:\n{value}")
    return "\n\n".join(lines)


def display_notice(raw: str, lang: str) -> str:
    from localization import _ as loc
    raw=str(raw or "")
    if raw == "This session no longer exists. Select a chat or start a new one.":
        return loc("brain_session_missing",lang)
    if "has already continued. Please send again." in raw:
        return loc("brain_session_changed",lang)
    prefix="Not delivered; please send again: "
    if raw.startswith(prefix):
        return loc("brain_undelivered",lang,text=raw[len(prefix):])
    return raw
