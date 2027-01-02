"""
Bridge to Unreal Engine through Python Remote Execution.
Reuses the connection and provides ready-made operations for finding objects and editing properties.
"""

from __future__ import annotations

import contextvars
import json
import os
import select
import socket
import threading
import time
from typing import Any

import remote_execution
import ue_versions

try:
    # Helpers for the version selected on the main screen (ue_versions.HELPER_MODULES).
    PIXIE_COMMON_HELPERS = ue_versions.common_helpers()
except Exception:  # config unavailable (tests, first run): use the default version
    from ue58_core import PIXIE_COMMON_HELPERS

_DISCOVERY_WAIT = 0.8
_OUTPUT_LIMIT = 8000

# Undoable transaction title for Pixie's current action ("Pixie #12: new actor").
# Set by the tool dispatcher in main.py; asyncio.to_thread copies the context, so the
# title is visible in the tool's thread and not visible to other threads (panel, undo).
UNDO_TITLE: contextvars.ContextVar[str | None] = contextvars.ContextVar("pixie_undo_title", default=None)

# These calls cannot run inside an editor transaction (loading/saving a map, PIE):
# a script with them runs as is, without the wrapper.
_NO_TRANSACTION_MARKERS = (
    "load_level", "load_map", "new_level", "save_current_level", "save_all_dirty",
    "save_dirty_packages", "save_map",
    "editor_request_play_session", "request_play_session", "editor_play_simulate",
    "quit_editor", "end_play_map",
)

# Wrapper: the whole script is one editor transaction (one Ctrl+Z step). If the script fails midway,
# the PixieBridge plugin rolls back everything it had changed, and the transaction is cancelled: the scene
# is not left half-changed, and the Undo/Redo history gets no entry for the failed step.
# Without the plugin there is nothing to roll back with: the changes stay and are undone with a normal Ctrl+Z.
_TRANSACTION_WRAPPER = r'''
__pixie_tx_failed = None
__pixie_tx = unreal.ScopedEditorTransaction(__pixie_tx_title)
with __pixie_tx:
    try:
        exec(compile(__pixie_tx_src, "<pixie>", "exec"), globals())
    except Exception as __pixie_exc:
        __pixie_tx_failed = __pixie_exc
        __pixie_tx_note = "Pixie: changes of this step were NOT rolled back (PixieBridge plugin missing) - check the scene"
        __pixie_tx_lib = getattr(unreal, "PixieBlueprintLibrary", None)
        if __pixie_tx_lib is not None:
            try:
                __pixie_tx_r = json.loads(__pixie_tx_lib.execute(json.dumps(
                    {"cmd": "revert_open", "expect_title": __pixie_tx_title})))
                if __pixie_tx_r.get("ok"):
                    __pixie_tx.cancel()
                    __pixie_tx_note = ("Pixie: the script failed; everything it changed was rolled back, nothing changed"
                                       if __pixie_tx_r.get("reverted_records") else
                                       "Pixie: the script failed before changing anything")
            except Exception:
                pass
        print(__pixie_tx_note)
if __pixie_tx_failed is not None:
    raise __pixie_tx_failed
'''


# Every script runs in its OWN namespace that is emptied afterwards. Remote Execution runs code in the editor's
# shared __main__, so variables like `actor = ...` used to stay there between calls: Python then held actors of
# the current world, and loading another level crashed the editor with "World Memory Leaks" (EditorServer.cpp).
_ISOLATED_RUNNER = """
def __pixie_isolated(__pixie_src):
    __pixie_ns = {"__name__": "__pixie__", "__builtins__": __builtins__}
    try:
        exec(compile(__pixie_src, "<pixie>", "exec"), __pixie_ns)
    finally:
        __pixie_ns.clear()
"""


# One tag per agent run: "what we added" = actors Pixie spawned since this Pixie was started.
PIXIE_SESSION_TAG = "PixieSession_" + __import__("time").strftime("%Y%m%d_%H%M%S")


def build_remote_script(script_body: str, transact: bool | None = None) -> str:
    """The full text sent to Unreal: helpers + (if needed) an undoable transaction, run in an isolated namespace.
    The tests run this same text inside the editor, so the logic is shared."""
    title = UNDO_TITLE.get() if transact is not False else None
    if title and (transact or not _needs_plain_run(script_body)):
        script_body = _wrap_in_transaction(script_body, title)
    inner = (
        "import unreal\n"
        "import json\n"
        "import warnings\n"
        "warnings.filterwarnings('ignore')\n"
        f"_PIXIE_SESSION_TAG = {PIXIE_SESSION_TAG!r}\n"
        f"{PIXIE_COMMON_HELPERS}\n"
        f"{script_body}\n"
    )
    return (
        f"{_ISOLATED_RUNNER}\n"
        "try:\n"
        f"    __pixie_isolated({inner!r})\n"
        "finally:\n"
        "    del __pixie_isolated\n"
    )


def _wrap_in_transaction(script_body: str, title: str) -> str:
    return (
        f"__pixie_tx_src = {script_body!r}\n"
        f"__pixie_tx_title = {title!r}\n"
        f"{_TRANSACTION_WRAPPER}"
    )


def pie_guarded(script_body: str) -> str:
    """A level-editing script: while Play In Editor runs it answers at once with a clear error instead of failing with a
    misleading one (in PIE EditorAssetLibrary finds no assets and spawn_actor_from_class returns None)."""
    return (
        f"__pixie_pie_src = {script_body!r}\n"
        "if _pixie_in_pie():\n"
        "    _output({'error': PIXIE_PIE_ERROR, 'pie': True})\n"
        "else:\n"
        "    exec(compile(__pixie_pie_src, '<pixie>', 'exec'), globals())\n"
    )


def _needs_plain_run(script_body: str) -> bool:
    lowered = script_body.lower()
    return any(marker in lowered for marker in _NO_TRANSACTION_MARKERS)


def _norm_path(path: Any) -> str:
    return os.path.normcase(os.path.normpath(str(path or "").strip().strip('"'))).rstrip("\\/")


def _pick_node(nodes: list[dict[str, Any]]) -> dict[str, Any]:
    """Never use discovery order to select a project."""
    from config_loader import load_config
    import ue_versions
    cfg=load_config()
    up=ue_versions.find_uproject(cfg.get("ue_project_path"))
    matches=[n for n in nodes if up and _norm_path(n.get("project_root"))==_norm_path(up.parent)]
    if cfg.get("ue_project_manual"):
        if up is None or len(matches) != 1:
            raise RuntimeError("The manually selected Unreal project is unavailable or not the only matching editor. No changes were made.")
        return matches[0]
    if len(nodes)==1:
        return nodes[0]
    if len(matches)==1:
        return matches[0]
    raise RuntimeError("Choose one active Unreal project in Pixie before editing.")


def follow_editor(data):
    """Use the verified editor context, never a project path from a model call."""
    from config_loader import load_config,update_config
    from pathlib import Path
    import ue_versions
    up=Path(data.get("project_file") or "")
    if not up.is_absolute() or up.suffix.lower()!=".uproject" or not up.is_file():
        return None
    up=up.resolve()
    cfg=load_config()
    current=ue_versions.find_uproject(cfg.get("ue_project_path"))
    if cfg.get("ue_project_manual") and (current is None or current.resolve()!=up):
        raise ValueError("Active Unreal project differs from manual selection")
    changes={}
    if not current or current.resolve()!=up:
        changes["ue_project_path"]=str(up)
    version=ue_versions.major_minor(str(data.get("engine_version","")))
    if version in ue_versions.available_versions() and not cfg.get("ue_version_user_set") and version!=cfg.get("ue_version"):
        changes["ue_version"]=version
    if changes:
        update_config(**changes)
    return up


_NOT_FOUND = ("UE5 not found: Unreal Editor is not running (closed or crashed), or Python Remote Execution is off "
              "(Edit → Project Settings → Plugins → Python → Enable Remote Execution).")


def not_found_message() -> str:
    """No editor answered discovery. Remote Execution is off in every new project (UE 5.9 included), and that used to
    be the whole answer the user got on the first request. Now Pixie switches it on in the project from its settings
    and says exactly what is left to do. Every variant starts with "UE5 not found" (tool_router's UE-down marker)."""
    try:
        from config_loader import load_config
        project = load_config().get("ue_project_path")
        code, detail = ue_versions.ensure_remote_execution(project)
        up = ue_versions.find_uproject(project)
    except Exception:
        return _NOT_FOUND
    name = up.stem if up else ""
    if code == "enabled_now":
        return (f"UE5 not found: Python Remote Execution was OFF in the project «{name}», so Unreal could not answer. "
                f"Pixie has just turned it on ({detail}). The user must restart Unreal Editor ONCE (close it and open "
                "the project again), then repeat the request. Tell the user exactly this.")
    if code == "on":
        return (f"UE5 not found: Unreal Editor with the project «{name}» did not answer. Remote Execution is on in the "
                "project settings. Either the editor is closed or still loading, or it was opened before Remote "
                "Execution was turned on: then the user must restart the editor once.")
    if code == "error":
        return (f"UE5 not found, and Pixie could not turn Python Remote Execution on in the project «{name}» ({detail}). "
                "Ask the user to enable it: Edit → Project Settings → Plugins → Python → Enable Remote Execution, "
                "then restart the editor.")
    return (_NOT_FOUND + " The UE project folder is not set in Pixie's settings (or has no .uproject), so Pixie "
            "could not turn Remote Execution on by itself.")


class UEBridge:
    """Thread-safe Remote Execution client that reuses the session."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._remote: remote_execution.RemoteExecution | None = None
        self._node_id: str | None = None

    def _ensure_connected(self) -> tuple[remote_execution.RemoteExecution, str]:
        if self._remote and self._node_id and self._remote.has_command_connection():
            nodes = [] if self._peer_gone(self._remote) else self._remote.remote_nodes
            if nodes and _pick_node(nodes)["node_id"] == self._node_id:
                return self._remote, self._node_id

        self.disconnect()

        remote = remote_execution.RemoteExecution()
        remote.start()
        deadline = time.time() + 5.0
        nodes: list[dict[str, Any]] = []
        while time.time() < deadline:
            nodes = remote.remote_nodes
            if nodes:
                break
            time.sleep(_DISCOVERY_WAIT)

        if not nodes:
            remote.stop()
            raise RuntimeError(not_found_message())

        try:
            node_id = _pick_node(nodes)["node_id"]
        except Exception:
            remote.stop()
            raise
        last_error: Exception | None = None
        for attempt in range(2):
            try:
                remote.open_command_connection(node_id)
                self._remote = remote
                self._node_id = node_id
                return remote, node_id
            except Exception as exc:
                last_error = exc
                # A cold/wedged command socket sometimes refuses the handshake once (seen in a live run:
                # "Remote party failed to attempt the command socket connection!"). Drop that session, wait
                # briefly, rediscover the editor and try once more instead of failing the tool call.
                try:
                    remote.stop()
                except Exception:
                    pass
                if attempt == 1:
                    break
                time.sleep(0.8)
                remote = remote_execution.RemoteExecution()
                remote.start()
                deadline = time.time() + 5.0
                nodes = []
                while time.time() < deadline:
                    nodes = remote.remote_nodes
                    if nodes:
                        break
                    time.sleep(_DISCOVERY_WAIT)
                if not nodes:
                    break
                node_id = _pick_node(nodes)["node_id"]
        try:
            remote.stop()
        except Exception:
            pass
        raise RuntimeError(str(last_error) or "UE remote execution handshake failed")

    @staticmethod
    def _peer_gone(remote) -> bool:
        """The editor on the other end was closed since the last command (its TCP side is shut)."""
        sock = getattr(getattr(remote, "_command_connection", None), "_command_channel_socket", None)
        if sock is None:
            return False
        try:
            ready, _w, _x = select.select([sock], [], [], 0)
            return bool(ready) and sock.recv(1, socket.MSG_PEEK) == b""
        except (OSError, ValueError, TypeError):
            return True

    def disconnect(self) -> None:
        if not self._remote:
            return
        try:
            self._remote.close_command_connection()
            self._remote.stop()
        except Exception:
            pass
        finally:
            self._remote = None
            self._node_id = None

    def run(self, script_body: str, exec_mode: str | None = None, transact: bool | None = None) -> dict[str, Any]:
        """transact: None wraps in a transaction if the action has an undo title and the script
        does not load/save a map; True wraps whenever there is a title; False never wraps."""
        with self._lock:
            remote, _ = self._ensure_connected()
            # Discovery identifies a project directory, not necessarily its exact .uproject.
            # A folder may contain several projects, or a stale node may have been reused.
            from config_loader import load_config
            cfg = load_config()
            if cfg.get("ue_project_manual"):
                expected = ue_versions.find_uproject(cfg.get("ue_project_path"))
                if expected is None:
                    raise RuntimeError("The manually selected Unreal project is unavailable. No changes were made.")
                script_body = (
                    "import os as _pixie_path_os\n"
                    "_pixie_active_file = unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path())\n"
                    f"if _pixie_path_os.path.normcase(_pixie_path_os.path.realpath(_pixie_active_file)) != _pixie_path_os.path.normcase(_pixie_path_os.path.realpath({str(expected.resolve())!r})):\n"
                    "    _output({'error': 'Active Unreal project differs from manual selection. No changes were made.'})\n"
                    "else:\n"
                    f"    exec(compile({script_body!r}, '<pixie-manual-project>', 'exec'), globals())\n"
                )
            wrapped = build_remote_script(script_body, transact)
            mode = exec_mode or remote_execution.MODE_EXEC_FILE
            try:
                data = remote.run_command(wrapped, unattended=True, exec_mode=mode)
            except Exception as exc:
                # A REAL transport error (socket/protocol): here we really
                # need to drop and reopen the TCP connection.
                self.disconnect()
                if "send failed" not in str(exc):
                    # The editor had already received the script: it may have run. Sending it again made a second
                    # actor / a second import, so the model is told to look first.
                    raise RuntimeError("the connection to Unreal broke while this step was running (the editor crashed, was "
                                       "closed or is busy). The step may or may not have been done: check the state before "
                                       f"repeating it ({exc})") from exc
                remote, _ = self._ensure_connected()
                data = remote.run_command(wrapped, unattended=True, exec_mode=mode)

            # FIXED: this used to be `if not data.get("success", False): self.disconnect()`.
            # That was the MAIN cause of the symptom "after a texturing error the agent loses
            # the ability to work with UE, only a restart helps":
            # ANY ordinary Python script error inside UE (for example an AttributeError in
            # execute_unreal_python) is returned by the server as success=False, while the TCP channel
            # is perfectly fine. Dropping the connection in that case forced
            # every following call to start over: kill the old listen socket on 127.0.0.1:6776,
            # bind it again and wait (up to 5 s) for UDP discovery of the UE node. Because of Windows
            # timings (TIME_WAIT/rebind), new attempts could fail to connect
            # before the next tool call, the connection got "stuck" in a bad state,
            # and only a full process restart helped (which frees the socket through the OS).
            # Now the connection is dropped ONLY on a real transport error
            # (see the except above), and ordinary script errors in UE are simply returned as error
            # text without breaking a working connection.
            return data

    def run_and_format(self, script_body: str, exec_mode: str | None = None, transact: bool | None = None) -> str:
        try:
            data = self.run(script_body, exec_mode=exec_mode, transact=transact)
        except Exception as exc:
            return f"❌ UE5 error: {exc}"

        if not data.get("success", True):
            return format_failure(data)

        text = _normalize_ue_output(data.get("output") if data.get("output") is not None else data.get("result", "OK"))
        if not text:
            text = "done without errors (the script printed nothing)"

        payload_error = _payload_error_from_text(text)
        if payload_error:
            return f"❌ UE5: {payload_error[:_OUTPUT_LIMIT]}"

        prefix = "✅ UE5:\n"
        warning = _payload_warning_from_text(text)
        if warning:
            prefix = ("⚠️ UE5: the action ran, but read this warning and tell the user what is not as expected: "
                      f"{warning[:400]}\n")
        if len(text) > _OUTPUT_LIMIT:
            text = text[:_OUTPUT_LIMIT] + "\n… (output truncated)"
        return prefix + text


_bridge = UEBridge()


def format_failure(data: dict[str, Any], limit: int = _OUTPUT_LIMIT) -> str:
    """Script error text: traceback + Pixie's output lines (for example, a rollback message)."""
    err = str(data.get("result") or "").strip()
    out = _normalize_ue_output(data.get("output"))
    notes = [line for line in out.splitlines() if line.startswith("Pixie:")]
    if not err:
        err = out or "unknown error"
    text = err[:limit]
    if notes:
        text += "\n" + "\n".join(notes)
    return f"❌ The script in UE5 failed:\n{text}"


def _normalize_ue_output(raw: Any) -> str:
    """Extracts text output from a Remote Execution response (list/dict/str)."""
    if raw is None:
        return ""
    if isinstance(raw, list):
        parts: list[str] = []
        for item in raw:
            if isinstance(item, dict):
                parts.append(str(item.get("output", item)))
            else:
                parts.append(str(item))
        return "\n".join(parts).strip()
    return str(raw).strip()


# Recovery details shown with an error. available_components was dropped before, so "component not found" reached
# the model without the real names (found by the 1.8.3 live scenario on a TriggerBox).
_ERROR_DETAIL_KEYS = ("hint", "similar", "available", "available_components", "note", "candidates_detail",
                      "candidates", "deleted", "not_deleted_in_use", "not_found", "refused")


def _payload_error_from_text(text: str) -> str | None:
    """Returns the error text if the script's JSON response has an error field — with the recovery details the
    script added (similar/available names, ambiguity candidates, hint) appended, so the model can act on them."""
    for candidate in (text, *text.splitlines()):
        candidate = candidate.strip()
        if not candidate.startswith("{"):
            continue
        try:
            obj = json.loads(candidate)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(obj, dict) and obj.get("error"):
            message = str(obj["error"])
            details = []
            for key in _ERROR_DETAIL_KEYS:
                value = obj.get(key)
                if value in (None, "", [], {}):
                    continue
                try:
                    text_value = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                except Exception:
                    text_value = str(value)
                details.append(f"{key}: {str(text_value)[:600]}")
            return message + ("\n" + "\n".join(details) if details else "")
    return None


def _payload_warning_from_text(text: str) -> str | None:
    """A 'warning' field in the script's JSON reply: the action ran, but something is not as expected
    (an invisible Blueprint, a subtractive brush that cuts nothing, Play In Editor running...)."""
    for candidate in (text, *text.splitlines()):
        candidate = candidate.strip()
        if not candidate.startswith("{"):
            continue
        try:
            obj = json.loads(candidate)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(obj, dict) and obj.get("warning"):
            return str(obj["warning"])
    return None


def get_bridge() -> UEBridge:
    return _bridge


# ---------- SAFE ARGUMENT SUBSTITUTION ----------
# Fix for the root bug: instead of script.format(...) in main.py (which
# fails with KeyError/SyntaxError on arguments with braces/quotes),
# we substitute values as valid Python literals via repr().
# This is immune to argument contents (mirrors the ue_tools._prepare_script approach).

def _py_literal(value: Any) -> str:
    """Converts a value into a valid Python literal for insertion into a UE script."""
    if value is None:
        return "None"
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, str):
        return repr(value)
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (list, tuple)):
        items = ", ".join(_py_literal(v) for v in value)
        return f"[{items}]"
    if isinstance(value, dict):
        items = ", ".join(f"{_py_literal(k)}: {_py_literal(v)}" for k, v in value.items())
        return f"{{{items}}}"
    return repr(value)


def run_with_args(template: str, **bindings: Any) -> str:
    """Substitutes named arguments into a template WITHOUT .format().

    Templates declare variables with the same names as the bindings keys
    (query, class_filter, identifiers, identifier, ...). Values are turned
    into correct Python literals, so any text from the model
    (with quotes/braces) cannot break the syntax.

    Counterpart of _prepare_script() in ue_tools.py, unifying the approach.
    """
    header_lines = []
    for name, value in bindings.items():
        header_lines.append(f"{name} = {_py_literal(value)}")
    header = "\n".join(header_lines)
    script = f"{header}\n{template}" if header else template
    return _bridge.run_and_format(script)


# ---------- Built-in scripts for common tasks ----------
# IMPORTANT: templates do NOT use .format() for substituting data.
# Variable values (query, class_filter, identifiers, identifier, ...)
# are set through run_with_args() as ordinary Python variables.
# The {{ / }} escaping and !r suffixes were removed: everything works through
# safe literals from _py_literal().

def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


LIST_ACTORS_SCRIPT = r"""
def _actor_row(actor):
    try:
        label = _safe_label(actor)
    except Exception:
        label = ""
    loc = actor.get_actor_location()
    return {
        "name": actor.get_name(),
        "label": label,
        "class": actor.get_class().get_name() if actor.get_class() else "",
        "location": [round(loc.x, 1), round(loc.y, 1), round(loc.z, 1)],
    }

subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
actors = subsystem.get_all_level_actors()
_query = (query or "").lower().strip()
_class_filter = (class_filter or "").lower().strip()
_limit = int(limit)
_created_only = bool(globals().get("created_only"))

rows = []
matched = 0
for actor in actors:
    try:
        cls = actor.get_class().get_name() if actor.get_class() else ""
    except Exception:
        cls = ""
    if _class_filter and _class_filter not in cls.lower():
        continue
    if _created_only and not _pixie_created_here(actor):
        continue
    if _query:
        try:
            lbl = _safe_label(actor)
        except Exception:
            lbl = ""
        hay = " ".join([actor.get_name(), lbl, cls]).lower()
        if _query not in hay:
            continue
    # Count EVERY match (the answer to "how many"), list only the first `limit`.
    matched += 1
    if len(rows) < _limit:
        rows.append(_actor_row(actor))

_result = {"count": matched, "shown": len(rows), "total_in_level": len(actors),
           "note": "count = actors matching the query/filter (answer 'how many' with it); "
                   "total_in_level = all actors on the level, not matches", "actors": rows}
if matched > len(rows):
    _result["note"] += "; only the first %d are listed" % len(rows)
if _created_only:
    _result["note"] += "; created_by_pixie: only actors Pixie created since it was started"
if _pixie_in_pie():
    _result["warning"] = ("Play In Editor is running: the editor level may read as empty or incomplete now. Do not "
                          "conclude actors are missing; stop the game first (ue_play action=stop).")
_output(_result)
"""

FIND_ACTORS_SCRIPT = r"""
def _match(actor, name_part, label_part, class_part):
    name = actor.get_name().lower()
    try:
        label = actor.get_actor_label().lower()
    except Exception:
        label = ""
    cls = actor.get_class().get_name().lower() if actor.get_class() else ""
    if name_part and name_part not in name and name_part not in label:
        return False
    if label_part and label_part not in label and label_part not in name:
        return False
    if class_part and class_part not in cls:
        return False
    return True

subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
matches = []
for actor in subsystem.get_all_level_actors():
    if _match(actor, (name_part or "").lower(), (label_part or "").lower(), (class_part or "").lower()):
        loc = actor.get_actor_location()
        matches.append({
            "name": actor.get_name(),
            "label": _safe_label(actor),
            "class": actor.get_class().get_name(),
            "location": [round(loc.x, 1), round(loc.y, 1), round(loc.z, 1)],
        })

_res = {"matches": matches, "count": len(matches)}
if _pixie_in_pie():
    _res["warning"] = "Play In Editor is running: the editor level may read as empty now; stop the game first."
_output(_res)
"""

GET_ACTOR_INFO_SCRIPT = r"""
try:
    _transform_wanted = list(transform_wanted or [])
except Exception:
    _transform_wanted = []
_amb = _pixie_ambiguous(identifier)
actor = None if _amb else _find_actor(identifier)
if _amb:
    _output(_pixie_ambiguous_error(identifier, _amb))
elif not actor:
    _output(_pixie_not_found(identifier))
else:
    props = {}
    for prop in (properties or []):
        _handled, _value = _pixie_special_prop(actor, prop)
        if _handled:
            props[prop] = _value
            continue
        try:
            props[prop] = _serialize(_pixie_read_prop(actor, prop))
        except Exception as exc:
            _msg = str(exc)
            if "no property" not in _msg and "Failed to find property" not in _msg:
                props[prop] = "<read failed: %s>" % _msg[:160]
            elif "Similar:" in _msg:
                # "Actor: no property 'Foo'. Similar: foo, bar" — a hint the model can act on, no <error: …> noise
                props[prop] = _msg[:240]
            else:
                props[prop] = ("not a property of this actor. location / rotation / scale are the TOP-LEVEL fields "
                               "of this reply; components: ue_list_actor_components; other values: ue_inspect_properties")

    loc = actor.get_actor_location()
    rot = actor.get_actor_rotation()
    scl = actor.get_actor_scale3d()
    _bottom = _pixie_bottom_z(actor)
    _support = None
    _gap = None
    try:
        if _bottom is not None and _pixie_has_solid_mesh(actor):
            _bo, _be = _pixie_actor_bounds(actor)
            # One scan of the level for all probes below: the support lookup and the 4 ring probes used to walk
            # every actor 5 times (seconds on a big level).
            _candidates = _pixie_surface_candidates(actor)
            # The surface at/below the actor's bottom: the one it stands on or floats above.
            _support = _pixie_support_surface(actor, _bo.x, _bo.y, _bottom + 1.0, _candidates)
            if _support is None:
                # Nothing under its bottom: it may be buried UNDER the surrounding ground. Look at the ring
                # around it for the local ground level.
                _ring = []
                _rx, _ry = _be.x + 100.0, _be.y + 100.0
                for _dx, _dy in ((_rx, 0.0), (-_rx, 0.0), (0.0, _ry), (0.0, -_ry)):
                    _s = _pixie_support_surface(actor, _bo.x + _dx, _bo.y + _dy, _bottom + 300.0, _candidates)
                    if _s is not None:
                        _ring.append(_s)
                if _ring:
                    _support = min(_ring)
            if _support is not None:
                _gap = round(_bottom - _support, 2)
    except Exception:
        _support = _gap = None
    info = {
        "name": actor.get_name(),
        "label": _safe_label(actor),
        "class": actor.get_class().get_name(),
        "location": [round(loc.x, 2), round(loc.y, 2), round(loc.z, 2)],
        "rotation": [round(rot.pitch, 2), round(rot.yaw, 2), round(rot.roll, 2)],
        "scale": [round(scl.x, 2), round(scl.y, 2), round(scl.z, 2)],
        "bottom_z": _bottom,
        "properties": props,
    }
    _buried = None
    try:
        # Meshes and lights: a lamp inside a block lights nothing (UE 5.9 run A2.1: the «campfire» light was in it).
        _is_light = False
        try:
            _is_light = bool(list(actor.get_components_by_class(unreal.LightComponent)))
        except Exception:
            _is_light = False
        if _bottom is not None and (_pixie_has_solid_mesh(actor) or _is_light):
            _buried = _pixie_buried_in(actor)
    except Exception:
        _buried = None
    if _buried is not None:
        # The floor under a solid block is not where the actor «stands»: it is hidden inside the block.
        info["inside_solid"] = {"actor": _buried[0], "its_top_z": round(_buried[1], 2)}
        info["visibility_warning"] = ("this actor is INSIDE the solid «%s» (its top is at z=%g): it is NOT visible "
                                      "and does not stand on the floor. Say so and move it to a free spot "
                                      "(ue_teleport_actor) or onto that object (z=%g)."
                                      % (_buried[0], round(_buried[1], 2), round(_buried[1], 2)))
    elif _support is not None:
        info["support_z"] = round(_support, 2)
        info["gap_to_surface"] = _gap
        if _gap is not None and _gap > 5.0:
            info["floating_above_surface"] = _gap
        elif _gap is not None and _gap < -5.0:
            info["sunk_into_surface"] = round(-_gap, 2)
    try:
        _orient = _pixie_orientation(actor)
        if _orient and _pixie_has_solid_mesh(actor):
            info["orientation"] = _orient
    except Exception:
        pass
    if _transform_wanted:
        info["note"] = ("location, rotation and scale are not actor properties: they are the top-level fields of "
                        "this reply (always returned). Asked as: "
                        + ", ".join(str(p) for p in _transform_wanted[:6]))
    _output(info)
"""

# Select / focus resolve names like every other actor tool: an exact name/label first, a partial one only when it is
# unique. The old private _find took the first substring hit in level order, so 'Cube,Sphere' selected the template's
# SM_ChamferCube2 and SkyAtmosphere (UE 5.5 run A1.4), and the reply showed internal names, hiding the swap.
_PICK_ACTORS = r"""
def _pixie_pick_actors(identifiers):
    targets, missing, ambiguous = [], [], {}
    for ident in (identifiers or []):
        _amb = _pixie_ambiguous(ident)
        if _amb:
            ambiguous[ident] = list(_amb)[:8]
            continue
        _a = _find_actor(ident)
        if _a is None:
            missing.append(ident)
        elif all(_a is not t for t in targets):
            targets.append(_a)
    return targets, missing, ambiguous

def _pixie_actor_rows(actors):
    return [{"label": _safe_label(a) or a.get_name(), "name": a.get_name(), "class": a.get_class().get_name()}
            for a in actors]

def _pixie_pick_report(res, missing, ambiguous):
    if missing:
        res["missing"] = missing
    if ambiguous:
        res["ambiguous"] = ambiguous
        res["warning"] = ("these names match several actors, so they were NOT selected: "
                          + "; ".join("'%s' -> %s" % (k, ", ".join(v)) for k, v in ambiguous.items())
                          + ". Use the exact label (ask the user which one if unsure).")
    elif missing:
        res["warning"] = "not found (nothing selected for them): " + ", ".join(missing)
    return res
"""

SELECT_ACTORS_SCRIPT = _PICK_ACTORS + r"""
targets, missing, ambiguous = _pixie_pick_actors(identifiers)
if not targets:
    _out = {"error": "No actor selected: " + ("the names are ambiguous" if ambiguous else "no actor with these names"),
            "requested": list(identifiers or [])}
    if ambiguous:
        _out["ambiguous"] = ambiguous
    if missing:
        _out["missing"] = missing
    _output(_out)
else:
    unreal.get_editor_subsystem(unreal.EditorActorSubsystem).set_selected_level_actors(targets)
    _output(_pixie_pick_report({"selected": _pixie_actor_rows(targets), "count": len(targets)}, missing, ambiguous))
"""

FOCUS_ACTORS_SCRIPT = _PICK_ACTORS + r"""
targets, missing, ambiguous = _pixie_pick_actors(identifiers)
if not targets:
    _out = {"error": "No actor found to focus: " + ("the names are ambiguous" if ambiguous else "no actor with these names"),
            "requested": list(identifiers or [])}
    if ambiguous:
        _out["ambiguous"] = ambiguous
    _output(_out)
else:
    unreal.get_editor_subsystem(unreal.EditorActorSubsystem).set_selected_level_actors(targets)
    world = _get_editor_world()
    if world:
        unreal.SystemLibrary.execute_console_command(world, "FOCUS SELECTED")
    _output(_pixie_pick_report({"focused": _pixie_actor_rows(targets), "count": len(targets)}, missing, ambiguous))
"""

SET_PROPERTY_SCRIPT = r"""
_COMPONENT_PROPS = {
    "relativelocation", "relativerotation", "fieldofview",
    "targetarmlength", "relativescale3d",
}
# Only real camera settings; a transform asked for the actor goes to its root (a StaticMeshActor got
# "Camera property not found on the Camera/SpringArm components" for RelativeRotation in the 5.8 live test).
_CAMERA_PROPS = {"fieldofview", "targetarmlength"}
_SCALE_PROPS = {"relativescale3d", "scale", "actorscale3d"}

def _prop_key(name):
    # 'RelativeScale3D' / 'relative_scale3d' / 'Relative Location' -> one key. The old check compared
    # 'relativescale3d' with 'relative_scale3d', so a transform prop never routed to the root component.
    return _normalize_prop_name(str(name or "").strip()).lower().replace("_", "").replace(" ", "")

def _pixie_real_prop(obj, prop):
    try:
        _resolve_prop_name(obj, _normalize_prop_name(prop))
        return True
    except Exception:
        return False

def _try_set(obj, obj_name, prop_name, val):
    try:
        norm_prop = _normalize_prop_name(prop_name)
        values_json = json.dumps({norm_prop: _parse_value(val)}, ensure_ascii=False)
        if _toolset_set_properties(obj, values_json):
            new_val = _pixie_read_prop(obj, norm_prop)
        else:
            new_val = _apply_property(obj, norm_prop, val)
        return {"ok": True, "target": obj_name, "value": _serialize(new_val)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

def _sort_components(comp_list, camera_only=False):
    def _priority(item):
        comp = item[0]
        if isinstance(comp, unreal.CameraComponent):
            return 0
        if isinstance(comp, unreal.SpringArmComponent):
            return 1
        if isinstance(comp, unreal.MeshComponent):
            return 2
        return 3

    items = comp_list
    if camera_only:
        items = [
            (comp, display)
            for comp, display in comp_list
            if isinstance(comp, (unreal.CameraComponent, unreal.SpringArmComponent))
        ]
    return sorted(items, key=_priority)

_actor_ident, _component_hint = _split_actor_identifier(identifier)

_amb = _pixie_ambiguous(_actor_ident)
actor = None if _amb else _find_actor(_actor_ident)
if _amb:
    _output(_pixie_ambiguous_error(_actor_ident, _amb))
elif not actor:
    _output(_pixie_not_found(identifier))
else:
    _component_class = (component_class or "").strip()
    prop = _normalize_prop_name((property_name or "").strip())
    target = actor
    target_display = actor.get_name()
    result = {"ok": False, "error": "not done"}
    _prop_k = _prop_key(prop)

    # A scale change moves the actor's bottom: remember the surface it was standing on so it can stay on it
    # (a floor scaled ×0.2 floated 40 cm, a chair scaled ×0.5 floated 25 cm — C1).
    _rest_surface = None
    if _prop_k in _SCALE_PROPS:
        try:
            _bo, _be = _pixie_actor_bounds(actor)
            _bb = _bo.z - _be.z
            _bs = _pixie_support_surface(actor, _bo.x, _bo.y, _bb + 1.0)
            if _bs is not None and abs(_bb - _bs) <= 1.0:
                _rest_surface = _bs
        except Exception:
            _rest_surface = None

    routed = False
    if _component_hint:
        comp, display = _find_component(actor, _component_hint)
        if comp:
            target = comp
            target_display = display or comp.get_name()
            routed = True
        else:
            _err = _pixie_component_error(actor, _component_hint)
            _err["identifier"] = identifier
            _output(_err)

    elif _component_class:
        cls = getattr(unreal, _component_class, None)
        comp, display = _find_component(actor, "", cls)
        if comp:
            target = comp
            target_display = display or comp.get_name()
            routed = True
        else:
            _output(_pixie_component_error(actor, _component_class))

    if routed or ((not _component_hint and not _component_class) or target != actor):
        prop_key = _prop_k
        camera_only = prop_key in _CAMERA_PROPS

        if target == actor and prop_key in _COMPONENT_PROPS:
            result = {"ok": False}
            _order = _sort_components(_list_components(actor), camera_only=camera_only)
            if prop_key in ("relativelocation", "relativerotation", "relativescale3d"):
                # A component transform asked for the ACTOR is the root component's transform; a child mesh
                # would scale/move only the mesh. Root first, the usual order otherwise.
                try:
                    _root = actor.root_component
                except Exception:
                    _root = None
                if _root is not None:
                    _order = [(_root, "root")] + list(_order)
            for comp, display in _order:
                result2 = _try_set(comp, display or comp.get_name(), prop, value)
                if result2["ok"]:
                    result = result2
                    result["auto_routed"] = True
                    break
                if "no property" not in str(result2.get("error", "")):
                    result = result2   # property exists but the value failed: keep that clear error
            if not result["ok"] and not camera_only and not result.get("error"):
                result = _try_set(target, target_display, prop, value)
            elif not result["ok"] and not camera_only and "no property" in str(result.get("error", "")):
                result = _try_set(target, target_display, prop, value)
            elif not result["ok"] and camera_only:
                result = {
                    "ok": False,
                    "error": f"{prop} is a camera setting and {actor.get_name()} has no Camera/SpringArm component"
                             " (for rotation/location of the object use ue_teleport_actor)",
                }
        else:
            result = {"ok": False, "error": "no property"}
            if target == actor and not _pixie_real_prop(actor, prop) and not _pixie_pseudo_kind(actor, prop):
                # The actor has no such UPROPERTY, a component does: LightColor of a PointLight lives on its
                # LightComponent, while the actor only has a set_light_color(FLinearColor) function that clamped
                # [255,200,100] to white and still reported ✅ (UE 5.5 run A1.3/A2.1/A2.5, reproduced on 5.8).
                for comp, display in _sort_components(_list_components(actor)):
                    if not _pixie_real_prop(comp, prop):
                        continue
                    result2 = _try_set(comp, display or comp.get_name(), prop, value)
                    if result2["ok"]:
                        result = result2
                        result["auto_routed"] = True
                        break
                    result = result2
            if not result["ok"] and "no property" in str(result.get("error", "")):
                result = _try_set(target, target_display, prop, value)
            if not result["ok"] and target == actor:
                for comp, display in _sort_components(_list_components(actor)):
                    result2 = _try_set(comp, display or comp.get_name(), prop, value)
                    if result2["ok"]:
                        result = result2
                        result["auto_routed"] = True
                        break
                    if "no property" not in str(result2.get("error", "")):
                        result = result2   # property exists on a component but the value failed: keep that error

        if result["ok"]:
            _out = {
                "actor": actor.get_name(),
                "target": result["target"],
                "property": prop,
                "value": result["value"],
                "auto_routed": result.get("auto_routed", False),
            }
            if _rest_surface is not None:
                try:
                    _no, _ne = _pixie_actor_bounds(actor)
                    _nb = _no.z - _ne.z
                    _delta = _rest_surface - _nb
                    if abs(_delta) > 0.5 and abs(_delta) <= 2000.0:
                        _cur = actor.get_actor_location()
                        actor.modify()
                        actor.set_actor_location(unreal.Vector(_cur.x, _cur.y, _cur.z + _delta), False, True)
                        _out["kept_on_surface"] = {"surface_z": round(_rest_surface, 2),
                                                   "bottom_after_scale": round(_nb, 2), "moved_z_by": round(_delta, 2)}
                        _out["floor_note"] = ("the scale changed the actor's height, so it was moved by %g cm in Z "
                                              "to keep standing on z=%g (its bottom is on that surface again)"
                                              % (round(_delta, 2), round(_rest_surface, 2)))
                except Exception:
                    pass
            _output(_out)
        else:
            _output({
                "error": f"Could not set {prop} on {actor.get_name()}: {result.get('error')}",
            })
"""

GET_SELECTION_SCRIPT = r"""
subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
selected = subsystem.get_selected_level_actors() or []
rows = []
for actor in selected:
    loc = actor.get_actor_location()
    rot = actor.get_actor_rotation()
    scl = actor.get_actor_scale3d()
    row = {
        "name": actor.get_name(),
        "label": _safe_label(actor),
        "class": actor.get_class().get_name(),
        "location": [round(loc.x, 1), round(loc.y, 1), round(loc.z, 1)],
        "rotation": [round(rot.pitch, 1), round(rot.yaw, 1), round(rot.roll, 1)],
        "scale": [round(scl.x, 3), round(scl.y, 3), round(scl.z, 3)],
    }
    # What it looks like: 'поставь такой же' needs the mesh, not a guess (5.8 live test spawned cube, sphere...).
    try:
        _meshes = []
        for _c in actor.get_components_by_class(unreal.StaticMeshComponent):
            _m = _c.get_editor_property("static_mesh")
            if _m is not None and _m.get_path_name() not in _meshes:
                _meshes.append(_m.get_path_name())
        if _meshes:
            row["meshes"] = _meshes[:4]
    except Exception:
        pass
    try:
        _bp = _resolve_blueprint_path(actor)
        if _bp and _bp.startswith("/Game"):
            row["blueprint"] = _bp
    except Exception:
        pass
    rows.append(row)
_res = {"selected": rows, "count": len(rows)}
if _pixie_in_pie():
    _res["warning"] = ("Play In Editor is running: the editor selection may read as empty now; "
                       "stop the game first (ue_play action=stop).")
_output(_res)
"""

COMMON_ACTOR_PROPERTIES = [
    "bHidden",
    "bIsEditorOnlyActor",
    "ActorLabel",
    "FolderPath",
    "Tags",
]
