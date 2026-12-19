"""Unreal Engine 5.9+: the engine's own MCP server ("Unreal MCP"), reached through Pixie.

UE 5.9 ships an experimental MCP server inside the editor with ~45 toolsets Pixie does not have natively: UMG /
CommonUI widgets, Niagara, Sequencer, PCG, MetaSound, StateTree, AnimBlueprint, MetaHuman, profiling, automation
tests, scene capture, movie render… Instead of giving every brain a second, unauthenticated MCP server, Pixie proxies
it as ONE tool, `unreal_mcp`, on its own MCP endpoint. That keeps everything Pixie guarantees:

* every brain (Claude Code, Codex CLI, Gemini CLI, OpenRouter) gets it with no extra configuration;
* the per-task bearer token and resource locks still apply (a `call` locks the editor zone like execute_unreal_python);
* toolsets that would bypass Pixie's own safety settings are refused: Shell / FileSystem (a shell and file access
  outside the brain's permissions), MCPClient (chaining to other servers), plugin management.

The server is off by default in the engine. Pixie turns it on by itself: `enable_autostart()` writes the setting
into the project (done when PixieBridge is installed into a 5.9+ project) and, if the editor is already open,
`ensure_running()` starts it with the console command `ModelContextProtocol.StartServer` through Remote Execution.
"""

from __future__ import annotations

import configparser
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

DEFAULT_PORT = 8000
DEFAULT_PATH = "/mcp"
SETTINGS_SECTION = "/Script/ModelContextProtocol.ModelContextProtocolSettings"
MIN_VERSION = (5, 9)
PROTOCOL_VERSION = "2025-06-18"
CALL_TIMEOUT = 120
BLOCKED_TOOLSETS = re.compile(r"shell|file\s*_?system|mcp\s*_?client|agent\s*_?plugin|plugin\s*_?toolset", re.IGNORECASE)

MCP_TOOL = {
    "name": "unreal_mcp",
    "description": (
        "Unreal Engine 5.9+ only: the engine's own toolsets (Epic's Unreal MCP) for what Pixie's ue_* tools do not "
        "cover — UMG/CommonUI widgets and menus, Niagara effects, Sequencer cinematics, PCG, MetaSound, StateTree, "
        "AnimBlueprint, MetaHuman, profiling (Insights/stat), automation tests, scene capture, movie render. "
        "Workflow: action=list_toolsets → action=describe (toolsets=[names]) to see tools → action=describe_tools "
        "(tools=['Toolset.Tool']) for input schemas → action=call (toolset, tool, arguments). Prefer Pixie's ue_* tools "
        "for actors, Blueprints, materials and input (they go into Pixie's undo journal). On 5.5-5.8 this tool "
        "answers that the engine has no such server."),
    "inputSchema": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["status", "list_toolsets", "describe", "describe_tools", "call"]},
        "toolsets": {"type": "array", "items": {"type": "string"}, "description": "For describe: toolset names"},
        "tools": {"type": "array", "items": {"type": "string"}, "description": "For describe_tools: Toolset.Tool names"},
        "toolset": {"type": "string", "description": "For call: the toolset name"},
        "tool": {"type": "string", "description": "For call: the tool name (or Toolset.Tool)"},
        "arguments": {"type": "object", "description": "For call: the tool's arguments (see describe_tools)"},
        "include_schemas": {"type": "boolean", "description": "For describe: include input schemas"},
    }, "required": ["action"]},
}


# ================================================================================================ settings / version
def _version_tuple(text: str) -> tuple[int, int]:
    m = re.match(r"(\d+)\.(\d+)", str(text or ""))
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def supported(version: str) -> bool:
    return _version_tuple(version) >= MIN_VERSION


def _selected_version() -> str:
    try:
        from config_loader import load_config
        import ue_versions
        return ue_versions.selected_version(load_config())
    except Exception:
        return ""


def _project_dir() -> Path | None:
    try:
        from config_loader import load_config
        import ue_versions
        up = ue_versions.find_uproject(load_config().get("ue_project_path"))
        return up.parent if up else None
    except Exception:
        return None


def user_settings_file(project_dir: Path) -> Path:
    return Path(project_dir) / "Saved" / "Config" / "WindowsEditor" / "EditorPerProjectUserSettings.ini"


def _read_ini(path: Path) -> configparser.RawConfigParser:
    cp = configparser.RawConfigParser(strict=False, interpolation=None)
    cp.optionxform = str  # keep the key case Unreal writes
    if path.is_file():
        try:
            cp.read(path, encoding="utf-8-sig")
        except (configparser.Error, UnicodeDecodeError):
            pass
    return cp


def endpoint(project_dir: Path | None = None) -> str:
    """The server URL from the project's settings (port / path can be changed by the user), else the default."""
    port, path = DEFAULT_PORT, DEFAULT_PATH
    project_dir = project_dir or _project_dir()
    if project_dir:
        cp = _read_ini(user_settings_file(project_dir))
        if cp.has_section(SETTINGS_SECTION):
            try:
                port = int(cp.get(SETTINGS_SECTION, "ServerPortNumber", fallback=str(port)))
            except ValueError:
                pass
            path = cp.get(SETTINGS_SECTION, "ServerUrlPath", fallback=path) or path
    if not path.startswith("/"):
        path = "/" + path
    return f"http://127.0.0.1:{port}{path}"


def enable_autostart(project_dir: Path | str, version: str) -> str:
    """Turns the engine's MCP server on for this project (UE 5.9+), keeping every other setting in the file.

    Unreal writes this file itself when the user changes Editor Preferences; we only add/replace one key in one
    section and leave the rest byte-for-byte, so nothing the user set is lost. Returns '' or a short note."""
    if not supported(version):
        return ""
    path = user_settings_file(Path(project_dir))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
    except OSError as exc:
        return f"could not prepare Unreal MCP settings: {exc}"
    header = f"[{SETTINGS_SECTION}]"
    lines = text.splitlines()
    out, in_section, found_section, written = [], False, False, False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if in_section and not written:
                out.append("bAutoStartServer=True")
                written = True
            in_section = stripped == header
            found_section = found_section or in_section
            out.append(line)
            continue
        if in_section and stripped.split("=", 1)[0].strip() == "bAutoStartServer":
            if not written:
                out.append("bAutoStartServer=True")
                written = True
            continue
        out.append(line)
    if in_section and not written:
        out.append("bAutoStartServer=True")
        written = True
    if not found_section:
        if out and out[-1].strip():
            out.append("")
        out += [header, "bAutoStartServer=True"]
    new = "\n".join(out) + "\n"
    if new == text:
        return ""
    try:
        path.write_text(new, encoding="utf-8")
    except OSError as exc:
        return f"could not write Unreal MCP settings: {exc}"
    return "Unreal MCP server enabled for this project (starts with the editor)"


# ================================================================================================ HTTP client
class UnrealMcpError(RuntimeError):
    pass


class Client:
    """A small Streamable-HTTP MCP client: initialize once, then tools/call. Thread-safe."""

    def __init__(self, url: str, opener: Callable[..., Any] = urllib.request.urlopen) -> None:
        self.url = url
        self.opener = opener
        self.session: str | None = None
        self._id = 0
        self._lock = threading.Lock()

    def _post(self, payload: dict, timeout: float) -> dict | None:
        data = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": PROTOCOL_VERSION}
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        req = urllib.request.Request(self.url, data=data, headers=headers, method="POST")
        try:
            resp = self.opener(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:300] if hasattr(exc, "read") else ""
            if exc.code == 404 and self.session:
                self.session = None          # the editor restarted: the old session is gone
            raise UnrealMcpError(f"HTTP {exc.code}: {body}")
        except (urllib.error.URLError, OSError) as exc:
            raise UnrealMcpError(f"not reachable ({exc})")
        with resp:
            sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
            if sid:
                self.session = sid
            raw = resp.read().decode("utf-8", "replace")
            ctype = (resp.headers.get("Content-Type") or "").lower()
        if "id" not in payload:
            return None
        return _parse_body(raw, ctype, payload["id"])

    def _request(self, method: str, params: dict, timeout: float) -> Any:
        self._id += 1
        msg = self._post({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}, timeout)
        if msg is None:
            raise UnrealMcpError("empty reply")
        if msg.get("error"):
            err = msg["error"]
            raise UnrealMcpError(str(err.get("message") or err)[:500])
        return msg.get("result")

    def _ensure_session(self) -> None:
        if self.session:
            return
        self._request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                     "clientInfo": {"name": "pixie", "version": "1"}}, 15)
        try:
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, 10)
        except UnrealMcpError:
            pass

    def call(self, name: str, arguments: dict, timeout: float = CALL_TIMEOUT) -> Any:
        with self._lock:
            for attempt in (0, 1):
                self._ensure_session()
                try:
                    return self._request("tools/call", {"name": name, "arguments": arguments}, timeout)
                except UnrealMcpError as exc:
                    if attempt == 0 and not self.session and "HTTP 404" in str(exc):
                        continue
                    raise
        return None

    def ping(self) -> bool:
        with self._lock:
            try:
                self.session = None
                self._ensure_session()
                return True
            except UnrealMcpError:
                return False


def _parse_body(raw: str, ctype: str, want_id: Any) -> dict | None:
    if "text/event-stream" in ctype or raw.lstrip().startswith(("event:", "data:")):
        found = None
        for block in raw.split("\n\n"):
            data = "\n".join(ln[5:].lstrip() for ln in block.splitlines() if ln.startswith("data:"))
            if not data:
                continue
            try:
                msg = json.loads(data)
            except ValueError:
                continue
            if isinstance(msg, dict) and msg.get("id") == want_id:
                found = msg
        return found
    try:
        msg = json.loads(raw) if raw.strip() else None
    except ValueError:
        raise UnrealMcpError("invalid JSON reply: " + raw[:200])
    if isinstance(msg, list):
        msg = next((m for m in msg if isinstance(m, dict) and m.get("id") == want_id), None)
    return msg


# ================================================================================================ starting the server
def _start_in_editor() -> str:
    """Asks the open editor (Remote Execution) to start its MCP server now."""
    try:
        from ue_bridge import get_bridge
        data = get_bridge().run("import unreal\nunreal.SystemLibrary.execute_console_command(None, "
                                "'ModelContextProtocol.StartServer')\nprint('started')", transact=False)
        return "" if data.get("success", True) else str(data.get("output") or data)[:200]
    except Exception as exc:
        return str(exc)[:200]


_CLIENT: Client | None = None
_CLIENT_LOCK = threading.Lock()


def get_client(url: str | None = None) -> Client:
    global _CLIENT
    url = url or endpoint()
    with _CLIENT_LOCK:
        if _CLIENT is None or _CLIENT.url != url:
            _CLIENT = Client(url)
        return _CLIENT


def ensure_running(client: Client | None = None, starter: Callable[[], str] = _start_in_editor,
                   version: str | None = None) -> str:
    """'' when the server answers (starting it in the open editor if needed), else a ready explanation."""
    version = version if version is not None else _selected_version()
    if not supported(version):
        return (f"❌ Unreal MCP is part of Unreal Engine 5.9+, and this project uses {version or 'an unknown version'}. "
                "Use Pixie's ue_* tools and execute_unreal_python instead.")
    client = client or get_client()
    if client.session or client.ping():
        return ""
    proj = _project_dir()
    if proj:
        enable_autostart(proj, version)
    problem = starter()
    if client.ping():
        return ""
    return ("❌ The Unreal MCP server is not answering at " + client.url + ". Is the Unreal Editor open? Pixie turned "
            "the server on for this project; it starts with the editor (or now, if the editor is open and the "
            "'Unreal MCP' plugin is enabled)." + (f" Details: {problem}" if problem else ""))


# ================================================================================================ the tool
def _text_of(result: Any, limit: int = 20000) -> str:
    """MCP tool result → compact text (structuredContent wins; images are summarised)."""
    if not isinstance(result, dict):
        return json.dumps(result, ensure_ascii=False)[:20000]
    if result.get("structuredContent") is not None:
        body = json.dumps(result["structuredContent"], ensure_ascii=False)
    else:
        parts = []
        for item in result.get("content") or []:
            if item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            elif item.get("type") == "image":
                parts.append(f"[image {item.get('mimeType', '')}, {len(str(item.get('data', '')))} base64 chars]")
            elif item.get("type") == "resource":
                parts.append(json.dumps(item.get("resource"), ensure_ascii=False)[:2000])
        body = "\n".join(parts)
    if limit and len(body) > limit:
        body = body[:limit] + " …(truncated)"
    return body


def _blocked(name: str) -> bool:
    return bool(name) and bool(BLOCKED_TOOLSETS.search(name))


def _filter_listing(text: str) -> str:
    """Drops refused toolsets from list/describe output so the model does not plan with them."""
    try:
        data = json.loads(text)
    except ValueError:
        return text

    def walk(obj):
        if isinstance(obj, dict):
            return {k: walk(v) for k, v in obj.items() if not _blocked(str(k))}
        if isinstance(obj, list):
            out = []
            for v in obj:
                label = v if isinstance(v, str) else (v.get("name") if isinstance(v, dict) else "")
                if label and _blocked(str(label)):
                    continue
                out.append(walk(v))
            return out
        return obj
    return json.dumps(walk(data), ensure_ascii=False)


SLOW_TASK_WAIT = 120.0     # seconds to wait while the editor is busy (loading, compiling shaders)
_SLOW_TASK = re.compile(r"running a slow task", re.IGNORECASE)
_sleep = time.sleep


def _busy_call(client: Client, name: str, arguments: dict, limit: int = 20000) -> tuple[Any, str, bool]:
    """client.call that waits out the editor's "slow task" refusal. Returns (result, text, still_busy)."""
    deadline = time.monotonic() + SLOW_TASK_WAIT
    while True:
        res = client.call(name, arguments)
        text = _text_of(res, limit)
        if not _SLOW_TASK.search(text[:400]):
            return res, text, False
        if time.monotonic() >= deadline:
            return res, text, True
        _sleep(3.0)


def _busy_reply() -> str:
    return ("⏳ The Unreal Editor is busy with a long task (loading, compiling shaders or building) and its MCP tools "
            "wait for it. Nothing was changed. Do other work and call unreal_mcp again later.")


_ENTRY = re.compile(r"^- ([A-Za-z0-9_]+\.[A-Za-z0-9_.]+):\s*(.*)$")


def _compact_listing(text: str) -> str:
    """UE 5.9 lists toolsets as markdown ("- Module.Toolset: description…" plus continuation lines), about 20k+
    characters. Keeps one short line per toolset and drops refused ones; JSON listings go through _filter_listing."""
    if text.lstrip().startswith(("{", "[")):
        return _filter_listing(text)
    entries, current = [], None
    for line in text.splitlines():
        m = _ENTRY.match(line.strip())
        if m:
            current = [m.group(1), m.group(2).strip()]
            entries.append(current)
        elif current is not None and not current[1] and line.strip():
            current[1] = line.strip()
    if not entries:
        return text
    kept = [(n, d) for n, d in entries if not _blocked(n)]
    lines = [f"- {n}: {d[:160] + ('…' if len(d) > 160 else '')}" for n, d in kept]
    return (f"{len(kept)} toolsets (one line each; action=describe with toolsets=[names] gives the tools and full "
            "descriptions):\n" + "\n".join(lines))


def call_tool(args: dict | None, client: Client | None = None, version: str | None = None,
              starter: Callable[[], str] = _start_in_editor) -> str:
    args = dict(args or {})
    action = str(args.get("action") or "status").strip().lower()
    problem = ensure_running(client, starter, version)
    if problem:
        return problem
    client = client or get_client()
    try:
        if action == "status":
            return f"✅ Unreal MCP is running at {client.url}. Next: action=list_toolsets."
        if action == "list_toolsets":
            res, text, busy = _busy_call(client, "list_toolsets", {}, limit=0)
            return _busy_reply() if busy else "✅ " + _compact_listing(text)[:20000]
        if action == "describe":
            names = _names(args.get("toolsets") or args.get("toolset"))
            refused = [n for n in names if _blocked(n)]
            names = [n for n in names if not _blocked(n)]
            if not names:
                return "❌ give toolsets=[names from list_toolsets]" + (f" ({', '.join(refused)} are not available through Pixie)" if refused else "")
            res, text, busy = _busy_call(client, "describe_toolsets",
                                         {"toolset_names": names, "include_schemas": bool(args.get("include_schemas"))})
            return _busy_reply() if busy else "✅ " + _filter_listing(text)
        if action == "describe_tools":
            names = [n for n in _names(args.get("tools") or args.get("tool")) if not _blocked(n.split(".")[0])]
            if not names:
                return "❌ give tools=['Toolset.Tool', ...]"
            res, text, busy = _busy_call(client, "describe_tools", {"tool_names": names})
            return _busy_reply() if busy else "✅ " + text
        if action == "call":
            toolset = str(args.get("toolset") or "").strip()
            tool = str(args.get("tool") or "").strip()
            if not tool:
                return "❌ give tool (and toolset); see describe / describe_tools"
            if not toolset and tool.count(".") >= 2:     # "Engine.LogSubsystem.GetVerbosity" → toolset + tool
                toolset = tool.rsplit(".", 1)[0]
            if _blocked(toolset) or _blocked(tool.split(".")[0]):
                return ("⛔ This toolset is not available through Pixie (shell, file system, MCP client and plugin "
                        "management are refused: they would bypass the user's permission settings). Use your own "
                        "file/terminal tools for that.")
            arguments = args.get("arguments") or {}
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments) if arguments.strip() else {}
                except ValueError:
                    return "❌ arguments must be a JSON object"
            payload = {"tool_name": tool, "arguments": arguments}
            if toolset:
                payload["toolset_name"] = toolset
            res, text, busy = _busy_call(client, "call_tool", payload)
            if busy:
                return _busy_reply()
            failed = isinstance(res, dict) and res.get("isError")
            return ("❌ " if failed else "✅ ") + text
        return "❌ action: status | list_toolsets | describe | describe_tools | call"
    except UnrealMcpError as exc:
        return f"❌ Unreal MCP: {exc}"


def _names(raw: Any) -> list[str]:
    if isinstance(raw, (list, tuple)):
        return [str(x).strip() for x in raw if str(x).strip()]
    text = str(raw or "").strip()
    if text.startswith("["):
        try:
            return [str(x).strip() for x in json.loads(text)]
        except ValueError:
            pass
    return [p.strip() for p in re.split(r"[,;]", text) if p.strip()]


UNREAL_MCP_PROMPT = """
UNREAL MCP (UE 5.9+ only): Pixie's tool `unreal_mcp` reaches the engine's own toolsets — UMG/CommonUI menus and HUD,
Niagara effects, Sequencer cinematics, PCG, MetaSound, StateTree, AnimBlueprint, MetaHuman, profiling, automation
tests, scene capture, movie render. Discover first: list_toolsets → describe → describe_tools → call. Toolsets are
named "Module.Toolset" (e.g. "NiagaraToolsets.NiagaraToolset") and tools "Module.Toolset.Tool"; call takes
toolset + tool + arguments (a JSON object matching the tool's inputSchema). Use Pixie's
ue_* tools for actors, Blueprint graphs, materials and input (they are journaled and undoable by voice); use
unreal_mcp for what ue_* cannot do. On 5.5-5.8 it is not available: build those things with execute_unreal_python
or C++ instead.
"""
