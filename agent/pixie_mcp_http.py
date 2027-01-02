"""Pixie's MCP endpoint for Claude Code (Streamable HTTP transport, JSON responses, no SSE).

Claude Code connects to http://127.0.0.1:<port>/mcp with a per-task bearer token (written into a temporary
--mcp-config file). Every tools/call goes to Pixie's tool router with owner "claude:<task id>", so the call
is checked against resource locks and runs through the same Unreal bridge as Pixie's own calls.

Security: binds to 127.0.0.1 only; every request needs a valid token (one per running task, revoked when
the task ends); requests with a non-local Origin header are refused (DNS-rebinding protection).
Standard library only.
"""

from __future__ import annotations

import hmac
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import urlparse

SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_BODY = 4 * 1024 * 1024


def schema_to_json(schema: Any) -> dict:
    """google.genai types.Schema (or a look-alike) → JSON Schema dict."""
    if schema is None:
        return {"type": "object", "properties": {}}
    if isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    stype = getattr(schema, "type", None)
    if stype is not None:
        out["type"] = str(getattr(stype, "value", stype)).split(".")[-1].lower()
    desc = getattr(schema, "description", None)
    if desc:
        out["description"] = str(desc)
    enum = getattr(schema, "enum", None)
    if enum:
        out["enum"] = [str(e) for e in enum]
    props = getattr(schema, "properties", None)
    if props:
        out["properties"] = {name: schema_to_json(sub) for name, sub in props.items()}
    elif out.get("type") == "object":
        out["properties"] = {}
    required = getattr(schema, "required", None)
    if required:
        out["required"] = list(required)
    items = getattr(schema, "items", None)
    if items is not None:
        out["items"] = schema_to_json(items)
    return out


def declaration_to_tool(decl: Any) -> dict:
    return {
        "name": str(getattr(decl, "name", "")),
        "description": str(getattr(decl, "description", "") or "")[:4000],
        "inputSchema": schema_to_json(getattr(decl, "parameters", None)),
    }


class McpServer:
    def __init__(self, call_tool: Callable[[str, dict, str], str], tools: Callable[[], list[dict]],
                 version: str = "1.0") -> None:
        self._call_tool = call_tool
        self._tools = tools
        self._version = version
        self._tokens: dict[str, str] = {}
        self._lock = threading.Lock()
        self._httpd: ThreadingHTTPServer | None = None
        self.port = 0

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> str:
        if self._httpd is not None:
            return self.url
        server = self

        class Handler(_Handler):
            mcp = server

        class LocalServer(ThreadingHTTPServer):
            # Windows defaults to five pending connections during bursts of tool calls.
            request_queue_size = 32

        self._httpd = LocalServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]
        threading.Thread(target=self._httpd.serve_forever, name="pixie-mcp", daemon=True).start()
        return self.url

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp"

    # ------------------------------------------------------------------ tokens
    def issue_token(self, owner: str) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._tokens[token] = owner
        return token

    def revoke(self, token: str) -> None:
        with self._lock:
            self._tokens.pop(token, None)

    def owner_for(self, header: str | None) -> str | None:
        if not header or not header.lower().startswith("bearer "):
            return None
        given = header[7:].strip()
        if not given.isascii():
            return None
        with self._lock:
            for token, owner in self._tokens.items():
                if hmac.compare_digest(token, given):
                    return owner
        return None

    # ------------------------------------------------------------------ JSON-RPC
    def handle(self, message: Any, owner: str) -> dict | None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, -32600, "Invalid Request")
        mid = message.get("id")
        method = message.get("method")
        params = message.get("params", {})
        if mid is None:
            return None  # a notification (notifications/initialized, cancelled…): nothing to answer
        if not isinstance(method,str):
            return _error(mid,-32600,"Invalid method")
        if not isinstance(params,dict):
            return _error(mid,-32602,"Params must be an object")
        if method == "initialize":
            asked = str(params.get("protocolVersion") or "")
            version = asked if asked in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]
            return _result(mid, {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "pixie", "version": self._version},
                "instructions": "Tools of the running Unreal Editor, provided by the Pixie voice assistant.",
            })
        if method == "ping":
            return _result(mid, {})
        if method == "tools/list":
            return _result(mid, {"tools": self._tools()})
        if method == "tools/call":
            name = params.get("name")
            args = params.get("arguments", {})
            if not isinstance(name,str) or not isinstance(args,dict):
                return _error(mid,-32602,"Tool name and arguments must be a string and object")
            if name not in {t["name"] for t in self._tools()}:
                return _result(mid, {"content": [{"type": "text", "text": f"Unknown tool: {name}"}], "isError": True})
            try:
                text = str(self._call_tool(name, dict(args), owner))
            except Exception as exc:
                text = f"❌ {name}: {exc}"
            failed = text.lstrip().startswith(("❌", "⛔"))
            return _result(mid, {"content": [{"type": "text", "text": text}], "isError": failed})
        return _error(mid, -32601, f"Method not found: {method}")


def _result(mid, result) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _error(mid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


class _Handler(BaseHTTPRequestHandler):
    mcp: McpServer
    protocol_version = "HTTP/1.1"

    def log_message(self, *args) -> None:  # keep the agent console clean
        pass

    def _send(self, code: int, body: Any = None) -> None:
        data = b"" if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        if body is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        try:
            host = (urlparse(origin).hostname or "").lower()
        except ValueError:
            return False
        return host in ("127.0.0.1", "localhost", "::1")

    def do_GET(self) -> None:  # no server-initiated SSE stream
        self._send(405)

    def do_DELETE(self) -> None:
        self._send(405)

    def do_POST(self) -> None:
        if urlparse(self.path).path.rstrip("/") != "/mcp":
            self._send(404)
            return
        if not self._origin_ok():
            self._send(403, _error(None, -32000, "Forbidden origin"))
            return
        owner = self.mcp.owner_for(self.headers.get("Authorization"))
        if owner is None:
            self._send(401, _error(None, -32001, "Unauthorized"))
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self._send(413, _error(None, -32600, "Body too large"))
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "null")
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send(400, _error(None, -32700, "Parse error"))
            return
        if isinstance(payload, list):
            replies = [r for r in (self.mcp.handle(m, owner) for m in payload) if r is not None]
            self._send(200, replies) if replies else self._send(202)
            return
        reply = self.mcp.handle(payload, owner)
        self._send(200, reply) if reply is not None else self._send(202)
