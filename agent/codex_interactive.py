"""Interactive Codex app-server client. No noninteractive or full-access fallback.

Protocol: https://developers.openai.com/codex/app-server (JSON-RPC over stdio).
Approval IDs are server-owned, never inferred from model text or console messages.
"""
from __future__ import annotations

import collections
import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path

import claude_agent

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_DECISIONS = {"accept": "allow_once", "acceptForSession": "allow_session",
              "decline": "deny", "cancel": "cancel"}
_APPROVALS = {"item/commandExecution/requestApproval", "item/fileChange/requestApproval"}
_LEGACY = {"execCommandApproval", "applyPatchApproval"}


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _summary(value, maxlen=12000):
    return (value if isinstance(value, str) else _json(value))[:maxlen]


def _native_cli(cli):
    path = Path(cli)
    if path.suffix.lower() not in {".cmd", ".bat", ".ps1"}:
        return str(cli)
    base = path.parent / "node_modules" / "@openai"
    # npm versions use either nested optional native packages or a bundled vendor directory.
    candidates = [*base.glob("codex-*/vendor/*/bin/codex.exe"),
                  *base.glob("codex/node_modules/@openai/codex-*/vendor/*/bin/codex.exe"),
                  *base.glob("codex/vendor/*/bin/codex.exe"),
                  *base.glob("codex/vendor/*/codex/codex.exe")]
    for native in candidates:
        if native.is_file():
            return str(native)
    raise OSError("Native Codex CLI executable not found beside its npm shim; reinstall or select codex.exe")


def command(cli, config, mcp, add_dirs=None):
    # CLI options precede the app-server subcommand, to match the global config syntax.
    from cli_brains import auth_mode
    mode = "workspace-write" if bool(config.get("claude_allow_shell", True)) else "read-only"
    cmd = [_native_cli(cli), "-c", 'approval_policy="on-request"', "-c", 'approvals_reviewer="user"',
           "-c", 'sandbox_mode=' + _json(mode)]
    if mcp:
        cmd += ["-c", "mcp_servers.pixie.url=" + _json(mcp["url"]),
                "-c", 'mcp_servers.pixie.bearer_token_env_var="PIXIE_MCP_TOKEN"',
                "-c", "mcp_servers.pixie.tool_timeout_sec=900",
                "-c", "mcp_servers.pixie.startup_timeout_sec=30",
                "-c", "mcp_servers.pixie.required=true"]
    if auth_mode("codex", config) == "subscription":
        cmd += ["-c", 'forced_login_method="chatgpt"']
    return cmd + ["app-server"]


def _approval_options(params, legacy=False):
    options = ({"approved": "allow_once", "approved_for_session": "allow_session",
                "denied": "deny", "abort": "cancel"} if legacy else dict(_DECISIONS))
    available = params.get("availableDecisions")
    if isinstance(available, list):
        # Never offer persistent exec-policy amendments or unknown values.
        options = {k: v for k, v in options.items() if k in available}
    if params.get("kind") == "humanCommand":
        options.pop("acceptForSession", None)
    return options


def _approval_details(method, params, item):
    context = params.get("networkApprovalContext")
    if isinstance(context, dict) and context.get("host"):
        title = "Codex: network access"
        details = {"network": context, "reason": params.get("reason")}
    elif "fileChange" in method or method == "applyPatchApproval":
        title = "Codex: file changes"
        changes = item.get("changes") or params.get("fileChanges") or params.get("changes")
        details = {"changes": changes, "grantRoot": params.get("grantRoot"), "reason": params.get("reason")}
    else:
        title = "Codex: command execution"
        details = {"command": params.get("command") or item.get("command"), "kind": params.get("kind"),
                   "cwd": params.get("cwd") or item.get("cwd"),
                   "reason": params.get("reason"), "additionalPermissions": params.get("additionalPermissions")}
    return title, _json({k: v for k, v in details.items() if v is not None})


def approval_response(job, method, params, item, ask, timeout=300.0):
    """Return a native JSON-RPC result. Unknown or invalid decisions are denied."""
    if method in _APPROVALS or method in _LEGACY:
        legacy = method in _LEGACY
        options = _approval_options(params, legacy)
        default = ({"denied": {"rejection": "Denied in Pixie"}} if legacy else
                   "cancel" if "decline" not in options and "cancel" in options else "decline")
        if not (set(options.values()) & {"allow_once", "allow_session"}):
            return {"decision": default}
        title, details = _approval_details(method, params, item)
        # No opaque request may gain a grant; there must be a command, file list or host.
        network = params.get("networkApprovalContext")
        if "fileChange" in method or method == "applyPatchApproval":
            inspectable = params.get("fileChanges") or params.get("changes") or item.get("changes")
        elif network:
            inspectable = isinstance(network, dict) and network.get("host")
        elif params.get("kind") == "writeStdin":
            inspectable = params.get("command")  # actual submitted input, not parent command
        else:
            inspectable = params.get("command") or item.get("command")
        if not inspectable or len(details) > 12000 or details == "{}":
            return {"decision": default}
        selected = ask(job, title, details, options, timeout=timeout)
        return {"decision": selected if selected in options and selected != "denied" else default}
    if method == "item/permissions/requestApproval":
        permissions = params.get("permissions")
        if not isinstance(permissions, dict) or not permissions:
            return {"permissions": {}, "scope": "turn"}
        details = _json({"permissions": permissions, "cwd": params.get("cwd"), "reason": params.get("reason")})
        if len(details) > 12000:
            return {"permissions": {}, "scope": "turn"}
        selected = ask(job, "Codex: extra permissions", details,
                       {"turn": "allow_once", "session": "allow_session", "deny": "deny"}, timeout=timeout)
        return {"permissions": {k: v for k, v in permissions.items() if k in {"network", "fileSystem"} and v is not None} if selected in {"turn", "session"} else {},
                "scope": "session" if selected == "session" else "turn"}
    # App elicitation may ask for explicit permission. For unknown field schemas, decline rather
    # than inventing form data. URL flow is not performed automatically.
    if method == "mcpServer/elicitation/request":
        return {"action": "decline", "content": None, "_meta": None}
    # Connectors send requestUserInput for side-effect confirmation. Match only a single
    # question with native, explicit decision labels; no free-form answers or implicit grants.
    if method in {"item/tool/requestUserInput", "tool/requestUserInput"}:
        questions = params.get("questions") or []
        if len(questions) == 1 and isinstance(questions[0], dict):
            q = questions[0]
            options = {}
            for choice in q.get("options") or []:
                if not isinstance(choice, dict):
                    continue
                label = choice.get("label")
                semantic = {"accept": "allow_once", "allow": "allow_once", "approve": "allow_once",
                            "decline": "deny", "deny": "deny", "cancel": "cancel"}.get(str(label).lower())
                if semantic:
                    options[label] = semantic
            if q.get("id") and "allow_once" in options.values() and "deny" in options.values():
                details = _json(q)
                selected = ask(job, "Codex: tool confirmation", details, options, timeout=timeout) if len(details) <= 12000 else None
                if selected not in options:
                    selected = next(k for k, v in options.items() if v == "deny")
                return {"answers": {q["id"]: {"answers": [selected]}}}
        return {"answers": {}}
    return None


class ProtocolError(RuntimeError):
    pass


class Client:
    def __init__(self, job, proc, deadline, ask):
        self.job, self.proc, self.deadline, self.ask = job, proc, deadline, ask
        self.incoming = queue.Queue()
        self.stderr = collections.deque(maxlen=15)
        self.pending = {}
        self.resolved = set()
        self.items = {}
        self.responses = {}
        self.thread = ""
        self.turn = ""
        self.next_id = 1
        self.completed = None
        self.text = self.error = ""
        self.turns = 0
        self.closed = False
        self.allow_shell = False
        self.ended = threading.Event()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.err_reader = threading.Thread(target=self._read_stderr, daemon=True)
        self.reader.start()
        self.err_reader.start()

    def _read(self):
        try:
            for line in self.proc.stdout:
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        self.incoming.put(("rpc", obj))
                except ValueError:
                    continue
        except (OSError, ValueError):
            pass
        finally:
            self.ended.set()
            self.incoming.put(("eof", None))

    def _read_stderr(self):
        try:
            for line in self.proc.stderr:
                self.stderr.append(line.rstrip())
        except (OSError, ValueError):
            pass

    def send(self, value):
        if self.closed:
            raise ProtocolError("Codex connection closed")
        try:
            self.proc.stdin.write(_json(value) + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError, AttributeError) as exc:
            raise ProtocolError("Codex app-server input closed") from exc

    def request(self, method, params, wait=True):
        ident = self.next_id
        self.next_id += 1
        self.send({"id": ident, "method": method, "params": params})
        if not wait:
            return ident
        while ident not in self.responses:
            self.step()
        reply = self.responses.pop(ident)
        if reply.get("error"):
            raise ProtocolError(method + ": " + _summary(reply["error"], 1000))
        result = reply.get("result")
        if not isinstance(result, dict):
            raise ProtocolError(method + ": missing response result")
        return result

    def _event(self, kind, value, **extra):
        claude_agent._event(self.job, kind, _summary(value), **extra)

    def _begin_approval(self, message):
        rid, method = message["id"], message["method"]
        params = message.get("params") or {}
        if rid in self.pending or rid in self.resolved:
            return
        request_thread = params.get("threadId") or params.get("conversationId")
        if (request_thread and request_thread != self.thread or
                self.turn and params.get("turnId") and params["turnId"] != self.turn):
            self.send({"id": rid, "error": {"code": -32000, "message": "Request belongs to a different task or turn"}})
            self.resolved.add(rid)
            return
        if self.completed is not None:
            self.send({"id": rid, "error": {"code": -32000, "message": "Turn already completed"}})
            self.resolved.add(rid)
            return
        item = self.items.get(params.get("itemId"), {})
        self.pending[rid] = params
        def resolve():
            try:
                # Time spent waiting for a real user decision is bounded by the job timeout.
                timeout = max(0.0, min(300.0, self.deadline - time.monotonic()))
                def ask(job, title, details, options, timeout):
                    if not self.allow_shell and method in (_APPROVALS | _LEGACY | {"item/permissions/requestApproval"}):
                        return None  # disabled local shell/FS cannot be bypassed via approvals
                    return self.ask(job, title, details, options, timeout=timeout, cancel=lambda: (
                        self.closed or self.ended.is_set() or rid not in self.pending or self.completed is not None))
                result = approval_response(self.job, method, params, item, ask, timeout=timeout)
            except Exception:
                result = None
            self.incoming.put(("approval", (rid, result)))
        threading.Thread(target=resolve, daemon=True).start()

    def _notification(self, method, params):
        if params.get("threadId") and self.thread and params["threadId"] != self.thread:
            return
        if params.get("turnId") and self.turn and params["turnId"] != self.turn:
            return
        if method == "turn/started":
            self.turn = (params.get("turn") or {}).get("id", self.turn)
        elif method == "turn/completed":
            turn = params.get("turn") or {}
            if self.turn and turn.get("id") != self.turn:
                return
            self.completed = turn
        elif method == "serverRequest/resolved":
            rid = params.get("requestId")
            self.pending.pop(rid, None)
            self.resolved.add(rid)
        elif method in {"item/started", "item/completed"}:
            item = params.get("item") or {}
            typ = item.get("type")
            if item.get("id"):
                self.items[item["id"]] = item
            if typ == "agentMessage" and method == "item/completed":
                self.text = item.get("text") or self.text
                self._event("assistant", self.text)
            elif typ == "reasoning" and method == "item/completed":
                self._event("thinking", "\n".join(item.get("summary") or []))
            elif typ in {"commandExecution", "fileChange", "mcpToolCall", "dynamicToolCall", "webSearch"}:
                name = item.get("tool") or item.get("command") or typ
                if method == "item/started":
                    self._event("tool", name, tool=typ, tool_id=item.get("id"), arguments=item.get("arguments") or item.get("changes"))
                    self.job.add_progress(str(name)[:200])
                else:
                    output = item.get("aggregatedOutput") or item.get("result") or item.get("error") or item.get("status") or ""
                    self._event("tool_result", output, tool=typ, tool_id=item.get("id"), error=item.get("status") in {"failed", "declined"})
        elif method == "turn/plan/updated":
            self._event("thinking", params.get("plan") or params.get("explanation") or "")
        elif method == "error":
            self.error = _summary(params.get("error") or "Codex error", 1000)
            self._event("error", self.error)
        elif method in {"warning", "configWarning"}:
            self._event("system", params.get("message") or params.get("summary") or method)

    def step(self):
        if getattr(self.job, "cancel_requested", False):
            raise ProtocolError("cancelled by the user")
        if time.monotonic() >= self.deadline:
            raise TimeoutError("Codex task timed out")
        try:
            kind, message = self.incoming.get(timeout=0.15)
        except queue.Empty:
            return
        if kind == "eof":
            raise ProtocolError("Codex app-server exited before the turn completed")
        if kind == "approval":
            rid, result = message
            if rid not in self.pending or self.completed is not None or getattr(self.job, "cancel_requested", False):
                return  # late approvals never execute
            self.pending.pop(rid, None)
            self.resolved.add(rid)
            if result is None:
                self.send({"id": rid, "error": {"code": -32601, "message": "Request unavailable or denied by Pixie"}})
            else:
                self.send({"id": rid, "result": result})
        elif "method" in message and "id" in message:
            self._begin_approval(message)
        elif "method" in message:
            self._notification(message["method"], message.get("params") or {})
        elif "id" in message:
            self.responses[message["id"]] = message

    def run(self, prompt, config, cwd, resume, add_dirs):
        try:
            from config_loader import VERSION
            version = str(VERSION)
        except ImportError:
            version = "2.3.8"
        self.request("initialize", {"clientInfo": {"name": "pixie_ai_assistant", "title": "Pixie", "version": version},
                                    "capabilities": {"experimentalApi": True, "requiredHumanApproval": True, "requestAttestation": False}})
        self.send({"method": "initialized"})
        self.allow_shell = bool(config.get("claude_allow_shell", True))
        mode = "workspace-write" if self.allow_shell else "read-only"
        common = {"approvalPolicy": "on-request", "approvalsReviewer": "user", "sandbox": mode}
        if cwd:
            common["cwd"] = os.path.abspath(cwd)
        model = str(config.get("codex_model") or "").strip()
        effort = str(config.get("codex_reasoning") or "").strip().lower()
        capability = None
        if model or effort:
            import codex_model_catalog
            try:
                capability = codex_model_catalog.read(self, include_hidden=bool(resume))
                if model:
                    capability.validate(model, effort)
            except (ValueError, ProtocolError) as exc:
                raise ProtocolError(f"Cannot use selected Codex model/reasoning: {exc}") from exc
        if model:
            common["model"] = model
        if resume:
            common["threadId"] = resume
            common["excludeTurns"] = True
        result = self.request("thread/resume" if resume else "thread/start", common)
        if result.get("approvalPolicy", "on-request") != "on-request" or result.get("approvalsReviewer", "user") != "user":
            raise ProtocolError("Codex did not accept the requested manual approval policy")
        if result.get("sandbox") == "danger-full-access" or (isinstance(result.get("sandbox"), dict) and result["sandbox"].get("type") == "dangerFullAccess"):
            raise ProtocolError("Codex reported an unsafe sandbox policy")
        self.thread = (result.get("thread") or {}).get("id", "")
        if not self.thread or (resume and self.thread != resume):
            raise ProtocolError("Codex returned an invalid session ID")
        self.job.meta["session_id"] = self.thread
        effective_model = str(result.get("model") or model or "")
        if effective_model:
            self.job.meta["model"]=effective_model
        if model and effective_model != model:
            raise ProtocolError(f"Codex selected {effective_model!r} instead of requested {model!r}")
        if effort:
            if not effective_model:
                raise ProtocolError("Codex did not report its effective model; requested reasoning cannot be verified")
            try:
                capability.validate(effective_model, effort)
            except ValueError as exc:
                raise ProtocolError(str(exc)) from exc
        # External engine directories are supplied for reading only; never grant writes to them.
        roots = [os.path.abspath(cwd)] if cwd and os.path.isdir(cwd) else []
        sandbox = ({"type": "workspaceWrite", "writableRoots": roots, "networkAccess": False, "excludeTmpdirEnvVar": False, "excludeSlashTmp": False}
                   if mode == "workspace-write" else {"type": "readOnly", "networkAccess": False})
        turn_param = {"threadId": self.thread, "approvalPolicy": "on-request", "approvalsReviewer": "user", "sandboxPolicy": sandbox}
        if cwd:
            turn_param["cwd"] = os.path.abspath(cwd)
        if model:
            turn_param["model"] = model
        if effort:
            turn_param["effort"] = effort
        while prompt:
            self.completed = None
            self.text = self.error = ""
            self.turn = ""
            self.pending.clear()
            self.items.clear()
            result = self.request("turn/start", {**turn_param, "input": [{"type": "text", "text": prompt, "text_elements": []}]})
            self.turn = (result.get("turn") or {}).get("id", "")
            if not self.turn:
                raise ProtocolError("Codex did not start a turn")
            self.turns += 1
            while self.completed is None:
                self.step()
                # Steer active turn if the user sends a normal follow-up. Approval controls
                # are carried exclusively by the separate native approval broker.
                if self.completed is None and not self.pending and getattr(self.job, "inbox", None):
                    messages = self.job.take_messages()
                    if messages:
                        try:
                            self.request("turn/steer", {"threadId": self.thread, "expectedTurnId": self.turn,
                                         "input": [{"type": "text", "text": "\n".join(messages), "text_elements": []}]})
                        except ProtocolError:
                            self.job.requeue_messages(messages, self.job.run_number)
                            if self.completed is None:
                                raise
            status = self.completed.get("status")
            if status != "completed":
                return False, _summary(self.completed.get("error") or self.error or ("Codex turn " + str(status)))
            final_messages = getattr(self.job, "final_messages", None)
            queued = final_messages(True) if callable(final_messages) else []
            if not queued:
                return (bool(self.text.strip()), self.text.strip() or "Codex completed without a final answer")
            prompt = "\n".join(queued)
        return False, "Codex prompt was empty"

    def close(self):
        self.closed = True
        try:
            self.proc.stdin.close()
        except (OSError, ValueError, AttributeError):
            pass
        try:
            self.proc.wait(timeout=3)
        except (subprocess.TimeoutExpired, OSError):
            from job_manager import kill_tree
            kill_tree(self.proc)
        for reader in (self.reader, self.err_reader):
            reader.join(1)


def run_task(job, cli, prompt, config, cwd, mcp, add_dirs=None, popen=subprocess.Popen, resume=""):
    """The provider task interface used by cli_brains, with actionable native approvals."""
    from cli_brains import child_env, forget_status
    import brain_approvals
    language = str(config.get("claude_reply_language") or "English")
    system = claude_agent.system_text(language, job.id, bool(config.get("_direct"))).replace("Claude task #", "Codex task #")
    body = prompt if resume else f"<pixie_instructions>\n{system}\n</pixie_instructions>\n\n{prompt}"
    timeout = max(0.05, float(config.get("claude_timeout_min") or 60)) * 60
    extra = {"PIXIE_TASK_ID": job.id}
    if mcp:
        extra["PIXIE_MCP_TOKEN"] = mcp["token"]
    if getattr(job, "cancel_requested", False):
        return False, "cancelled by the user"
    try:
        proc = popen(command(cli, config, mcp, add_dirs), cwd=cwd if cwd and os.path.isdir(cwd) else None,
                     env=child_env("codex", config, extra), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=_CREATE_NO_WINDOW)
    except OSError as exc:
        return False, f"Could not start Codex app-server: {exc}"
    job.proc = proc
    claude_agent._event(job, "system", "Codex (interactive approvals)" + (" - resumed session" if resume else "")
                        + (" - Unreal tools connected" if mcp else ""))
    client = Client(job, proc, time.monotonic() + timeout, brain_approvals.request)
    job.meta["timed_out"] = False
    try:
        ok, result = client.run(body, config, cwd, resume, add_dirs)
        return ok, result
    except TimeoutError:
        job.meta["timed_out"] = True
        return False, f"Codex did not finish in {int(timeout // 60)} minutes and was stopped."
    except ProtocolError as exc:
        if getattr(job, "cancel_requested", False):
            return False, "cancelled by the user"
        detail = str(exc)
        tail = " ".join(client.stderr)[-500:]
        if mcp and mcp.get("token"):
            detail, tail = detail.replace(mcp["token"], "[redacted]"), tail.replace(mcp["token"], "[redacted]")
        low = (detail + " " + tail).lower()
        if any(s in low for s in ("unauthorized", "not logged in", "login required", "authentication", "401")):
            forget_status()
        return False, "Codex app-server: " + detail + (" " + tail if tail else "")
    finally:
        job.meta["turns"] = client.turns
        if client.turn and client.completed is None:
            try:
                client.send({"id": client.next_id, "method": "turn/interrupt", "params": {"threadId": client.thread, "turnId": client.turn}})
            except ProtocolError:
                pass
        client.close()
