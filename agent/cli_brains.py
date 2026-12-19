"""Codex CLI and Gemini CLI as second brains — the same idea as Claude Code (claude_agent.py).

Why CLIs and not APIs: the user works on their OWN subscription limits instead of paying per token.
  * Codex CLI (OpenAI): "Sign in with ChatGPT" — ChatGPT Plus / Pro / Business limits.
  * Gemini CLI (Google): "Login with Google" — a personal Google account has a free daily quota; Google AI Pro /
    Ultra subscriptions raise it.

Both get Pixie's MCP tools (Unreal, desktop, content generation, the UE 5.9 toolsets) with a per-task token, the same
system prompt, the same locked zones and the same live transcript in the second-brain console. Pixie's own secrets
(Gemini key, OpenRouter key, licence) never reach them; in subscription mode the OpenAI / Gemini API keys from the
environment are removed too, so the CLI cannot silently switch to per-token billing.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import claude_agent

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CREATE_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
CLI_PROVIDERS = ("codex", "gemini")
LABELS = {"codex": "Codex", "gemini": "Gemini CLI"}
NPM_PACKAGES = {"codex": "@openai/codex", "gemini": "@google/gemini-cli"}
DOCS = {"codex": "https://developers.openai.com/codex/cli", "gemini": "https://github.com/google-gemini/gemini-cli"}
_API_KEYS = {"codex": ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL"),
             "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_CLOUD_PROJECT")}


# ================================================================================================ finding the CLI
def _home() -> Path:
    return Path(os.environ.get("USERPROFILE") or Path.home())


def _candidates(provider: str) -> list[Path]:
    home = _home()
    appdata = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    name = provider
    return [appdata / "npm" / f"{name}.cmd", appdata / "npm" / f"{name}.exe",
            local / "Microsoft" / "WinGet" / "Links" / f"{name}.exe", home / ".local" / "bin" / f"{name}.exe",
            local / "Programs" / name / f"{name}.exe", home / "scoop" / "shims" / f"{name}.exe"]


def find_cli(provider: str, config: dict | None = None) -> str | None:
    custom = str((config or {}).get(f"{provider}_cli_path") or "").strip().strip('"')
    if custom and Path(custom).is_file():
        return custom
    found = shutil.which(provider)
    if found:
        return found
    for path in _candidates(provider):
        if path.is_file():
            return str(path)
    return None


def find_npm() -> str | None:
    found = shutil.which("npm")
    if found:
        return found
    for root in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")):
        if root and (Path(root) / "nodejs" / "npm.cmd").is_file():
            return str(Path(root) / "nodejs" / "npm.cmd")
    return None


def auth_mode(provider: str, config: dict | None) -> str:
    mode = str((config or {}).get(f"{provider}_auth", "subscription") or "subscription").strip().lower()
    return "api_key" if mode in ("api_key", "api", "key") else "subscription"


def child_env(provider: str, config: dict | None = None, extra: dict | None = None) -> dict[str, str]:
    env = claude_agent.scrub_env()
    if auth_mode(provider, config) == "subscription":
        for key in _API_KEYS[provider]:
            env.pop(key, None)
    if extra:
        env.update({k: str(v) for k, v in extra.items()})
    return env


# ================================================================================================ status
@dataclass
class CliStatus:
    code: str                 # disabled | not_installed | not_logged_in | ready | api_billing
    cli: str | None = None
    method: str = ""
    detail: str = ""
    provider: str = ""
    checked: float = field(default_factory=time.time)
    model: str = ""

    @property
    def ready(self) -> bool:
        return self.code in ("ready", "api_billing")


_cache: dict[str, CliStatus] = {}
_cache_lock = threading.Lock()


def parse_codex_login(rc: int, text: str) -> tuple[bool, str]:
    """`codex login status`: 'Logged in using ChatGPT' / 'Logged in using an API key - sk-…' / 'Not logged in'."""
    low = text.lower()
    if "not logged in" in low or rc != 0:
        return False, ""
    if "chatgpt" in low:
        return True, "chatgpt"
    if "api key" in low or "api_key" in low:
        return True, "api_key"
    return ("logged in" in low), ""


def gemini_login_state() -> tuple[bool, str]:
    """Gemini CLI keeps a Google sign-in in ~/.gemini/oauth_creds.json; settings.json says which method is chosen."""
    gdir = _home() / ".gemini"
    method = ""
    try:
        data = json.loads((gdir / "settings.json").read_text(encoding="utf-8"))
        sec = data.get("security") if isinstance(data.get("security"), dict) else {}
        auth = sec.get("auth") if isinstance(sec.get("auth"), dict) else {}
        method = str(auth.get("selectedType") or data.get("selectedAuthType") or "")
    except (OSError, ValueError):
        pass
    if (gdir / "oauth_creds.json").is_file() and method in ("", "oauth-personal", "login-with-google"):
        return True, "google"
    if method in ("gemini-api-key", "vertex-ai"):
        return True, "api_key"
    return False, ""


def check_status(provider: str, config: dict | None, use_cache: bool = True, max_age: float = 120.0,
                 runner: Callable[[list[str], dict, float], tuple[int, str]] | None = None) -> CliStatus:
    cfg = config or {}
    model = str(cfg.get(f"{provider}_model") or "")
    if not cfg.get(f"{provider}_enabled", True):
        return CliStatus("disabled", provider=provider)
    cli = find_cli(provider, cfg)
    if not cli:
        return CliStatus("not_installed", provider=provider)
    key = f"{provider}|{cli}|{auth_mode(provider, cfg)}"
    with _cache_lock:
        cached = _cache.get(key)
        if use_cache and cached and time.time() - cached.checked < max_age:
            return cached
    if provider == "codex":
        rc, text = (runner or claude_agent._run_quick)([cli, "login", "status"], child_env(provider, cfg), 25.0)
        logged, method = parse_codex_login(rc, text)
        subscription = method in ("chatgpt", "")
    else:
        text = ""
        logged, method = gemini_login_state()
        subscription = method == "google"
    if not logged:
        code = "not_logged_in"
    else:
        code = "ready" if subscription else "api_billing"
    status = CliStatus(code, cli, method, text.strip()[:300], provider, model=model)
    with _cache_lock:
        _cache[key] = status
    return status


def forget_status() -> None:
    with _cache_lock:
        _cache.clear()


# ================================================================================================ install / sign in / window
def open_console(cmd: list[str], cwd: str | None = None, env: dict | None = None,
                 popen=subprocess.Popen) -> bool:
    try:
        popen(cmd, cwd=cwd or None, env=env, creationflags=CREATE_NEW_CONSOLE)
        return True
    except OSError:
        return False


def install_command(provider: str) -> list[str] | None:
    """npm install in a visible console (the user sees progress and errors). None: Node.js is not installed."""
    npm = find_npm()
    if not npm:
        return None
    script = (f'echo Installing {LABELS[provider]}... & "{npm}" install -g {NPM_PACKAGES[provider]} & echo. & '
              'echo Done. You can close this window and press "Check again" in Pixie. & pause')
    return ["cmd.exe", "/c", script]


def install(provider: str, popen=subprocess.Popen) -> str:
    """'' when the install console was opened, else a reason ('no_node')."""
    cmd = install_command(provider)
    if cmd is None:
        return "no_node"
    return "" if open_console(cmd, env=claude_agent.scrub_env(), popen=popen) else "failed"


def login_command(provider: str, cli: str) -> list[str]:
    if provider == "codex":
        return ["cmd.exe", "/c", f'"{cli}" login & pause']
    # Gemini CLI asks for the sign-in method on its first interactive start; "Login with Google" opens the browser.
    return ["cmd.exe", "/k", f'echo Choose "Login with Google" and sign in in the browser, then type /quit. & "{cli}"']


def login(provider: str, config: dict | None = None, popen=subprocess.Popen) -> bool:
    cli = find_cli(provider, config)
    if not cli:
        return False
    forget_status()
    return open_console(login_command(provider, cli), env=child_env(provider, config), popen=popen)


def open_window(provider: str, config: dict | None = None, cwd: str | None = None, popen=subprocess.Popen) -> bool:
    """The interactive CLI in its own console (the user's own session)."""
    cli = find_cli(provider, config)
    if not cli:
        return False
    folder = cwd or claude_agent.project_dir(config) or os.path.expanduser("~")
    return open_console(["cmd.exe", "/k", f'"{cli}"'], cwd=folder, env=child_env(provider, config), popen=popen)


# ================================================================================================ commands
def _gemini_settings(folder: str, url: str, token: str) -> str:
    path = os.path.join(folder, "pixie_gemini_settings.json")
    data = {"mcpServers": {"pixie": {"httpUrl": url, "headers": {"Authorization": f"Bearer {token}"},
                                     "timeout": 600000, "trust": True}}}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return path


def build_command(provider: str, cli: str, config: dict, cwd: str, mcp: dict | None,
                  add_dirs: list[str] | None = None, resume: str = "") -> list[str]:
    allow_shell = bool(config.get("claude_allow_shell", True))
    model = str(config.get(f"{provider}_model") or "").strip()
    dirs = [d for d in (add_dirs or []) if d and os.path.isdir(d)]
    if provider == "codex":
        cmd = [cli, "exec", "--json", "--skip-git-repo-check"]
        if cwd:
            cmd += ["--cd", cwd]
        if model:
            cmd += ["--model", model]
        if allow_shell:
            cmd.append("--dangerously-bypass-approvals-and-sandbox")
        else:
            cmd += ["--sandbox", "workspace-write", "-c", 'approval_policy="never"']
        for d in dirs:
            cmd += ["--add-dir", d]
        if auth_mode(provider, config) == "subscription":
            cmd += ["-c", 'preferred_auth_method="chatgpt"']
        if mcp:
            cmd += ["-c", f'mcp_servers.pixie.url="{mcp["url"]}"',
                    "-c", 'mcp_servers.pixie.bearer_token_env_var="PIXIE_MCP_TOKEN"',
                    "-c", "mcp_servers.pixie.tool_timeout_sec=900",
                    "-c", "mcp_servers.pixie.startup_timeout_sec=30"]
        if resume:
            cmd += ["resume", resume]
        cmd.append("-")             # the prompt comes on stdin (no command-line length limit)
        return cmd
    cmd = [cli, "--output-format", "stream-json", "--approval-mode", "yolo" if allow_shell else "auto_edit"]
    if model:
        cmd += ["--model", model]
    if dirs:
        cmd += ["--include-directories", ",".join(dirs)]
    if mcp:
        cmd += ["--allowed-mcp-server-names", "pixie"]
    if resume:
        cmd += ["--resume", resume]
    cmd += ["--prompt", "Do the task described above."]   # stdin carries the task; -p appends this line
    return cmd


# ================================================================================================ event parsing
def _short(value: Any, limit: int = 6000) -> str:
    if isinstance(value, str):
        return value[:limit]
    try:
        return json.dumps(value, ensure_ascii=False)[:limit]
    except (TypeError, ValueError):
        return str(value)[:limit]


class CodexParser:
    """`codex exec --json` JSONL (thread/turn/item events; the older `msg` events are understood too)."""

    def __init__(self) -> None:
        self.session_id = ""
        self.result: str | None = None
        self.is_error = False
        self.error = ""
        self.last_text = ""
        self.turns = 0
        self.events: list[tuple[str, str, dict]] = []

    def feed(self, line: str) -> str | None:
        line = line.strip()
        if not line.startswith("{"):
            return None
        try:
            ev = json.loads(line)
        except ValueError:
            return None
        if not isinstance(ev, dict):
            return None
        if "msg" in ev and isinstance(ev["msg"], dict):          # older Codex CLI
            ev = {"legacy": True, **ev["msg"]}
        et = str(ev.get("type") or "")
        if et == "thread.started" or et == "session_configured":
            self.session_id = str(ev.get("thread_id") or ev.get("session_id") or self.session_id)
            return "started"
        if et in ("item.started", "item.completed"):
            item = ev.get("item") if isinstance(ev.get("item"), dict) else {}
            it = str(item.get("type") or item.get("item_type") or "")
            done = et == "item.completed"
            if it in ("agent_message", "assistant_message") and done:
                text = str(item.get("text") or "")
                if text:
                    self.last_text = text
                    self.events.append(("assistant", text, {}))
                    return text.strip().splitlines()[0][:160]
            elif it == "reasoning" and done and item.get("text"):
                self.events.append(("thinking", str(item["text"])[:6000], {}))
            elif it == "command_execution":
                cmd = str(item.get("command") or "")
                if not done:
                    self.events.append(("tool", cmd[:160], {"name": "shell", "args": cmd[:6000]}))
                    return cmd[:160]
                self.events.append(("tool_result", _short(item.get("aggregated_output") or ""),
                                    {"error": item.get("exit_code") not in (0, None)}))
            elif it == "mcp_tool_call":
                tool = str(item.get("tool") or "")
                if not done:
                    args = _short(item.get("arguments") or {})
                    self.events.append(("tool", tool, {"name": f"mcp__{item.get('server', 'pixie')}__{tool}", "args": args}))
                    return tool
                res = item.get("result") or item.get("error") or ""
                self.events.append(("tool_result", _short(res), {"error": str(item.get("status")) == "failed"}))
            elif it == "file_change" and done:
                changes = item.get("changes") or []
                names = ", ".join(str(c.get("path")) for c in changes if isinstance(c, dict))[:300]
                self.events.append(("tool", "edit " + names, {"name": "edit", "args": _short(changes)}))
                return ("edit " + names)[:160]
            elif it == "web_search" and not done:
                q = str(item.get("query") or "")
                self.events.append(("tool", "web search " + q, {"name": "web_search", "args": q}))
            elif it == "error" and done:
                self.events.append(("error", str(item.get("message") or ""), {}))
            return None
        if et == "turn.completed":
            self.turns += 1
            self.result = self.last_text
            return "finished"
        if et in ("turn.failed", "error", "stream_error"):
            err = ev.get("error") if isinstance(ev.get("error"), dict) else {}
            self.error = str(err.get("message") or ev.get("message") or "Codex error")
            self.is_error = True
            self.events.append(("error", self.error, {}))
            if et == "turn.failed":
                self.result = self.last_text or self.error
                return "finished"
            return None
        # legacy events
        if ev.get("legacy"):
            if et == "agent_message" and ev.get("message"):
                self.last_text = str(ev["message"])
                self.events.append(("assistant", self.last_text, {}))
            elif et == "exec_command_begin":
                cmd = " ".join(ev.get("command") or [])
                self.events.append(("tool", cmd[:160], {"name": "shell", "args": cmd}))
                return cmd[:160]
            elif et == "task_complete":
                self.result = str(ev.get("last_agent_message") or self.last_text)
                return "finished"
        return None


class GeminiParser:
    """`gemini --output-format stream-json`: init / message / tool_use / tool_result / error / result."""

    def __init__(self) -> None:
        self.session_id = ""
        self.result: str | None = None
        self.is_error = False
        self.error = ""
        self.last_text = ""
        self._buf = ""
        self.turns = 0
        self.events: list[tuple[str, str, dict]] = []

    def _flush(self) -> None:
        text = self._buf.strip()
        if text:
            self.last_text = text
            self.events.append(("assistant", text, {}))
        self._buf = ""

    def feed(self, line: str) -> str | None:
        line = line.strip()
        if not line.startswith("{"):
            return None
        try:
            ev = json.loads(line)
        except ValueError:
            return None
        if not isinstance(ev, dict):
            return None
        et = str(ev.get("type") or "")
        if ev.get("session_id"):
            self.session_id = str(ev["session_id"])
        if et == "init":
            return "started"
        if et == "message" and ev.get("role") == "assistant":
            content = ev.get("content")
            if isinstance(content, list):
                content = "".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
            if ev.get("delta"):
                self._buf += str(content or "")
            else:
                self._buf = str(content or "")
            return None
        if et == "tool_use":
            self._flush()
            name = str(ev.get("tool_name") or "")
            args = ev.get("parameters") or {}
            shown = name.replace("mcp__pixie__", "")
            target = ""
            if isinstance(args, dict):
                target = str(args.get("file_path") or args.get("path") or args.get("command") or args.get("files")
                             or args.get("asset_path") or args.get("blueprint_path") or "")
            self.events.append(("tool", f"{shown} {target}".strip()[:160], {"name": name, "args": _short(args)}))
            return f"{shown} {target}".strip()[:160]
        if et == "tool_result":
            out = ev.get("output") if ev.get("output") is not None else ev.get("error")
            self.events.append(("tool_result", _short(out or ""), {"error": str(ev.get("status")) == "error"}))
            return None
        if et == "error":
            msg = str(ev.get("message") or "")
            if str(ev.get("severity") or "error") == "error":
                self.error = msg
            self.events.append(("error" if str(ev.get("severity")) != "warning" else "system", msg, {}))
            return None
        if et == "result":
            self._flush()
            self.turns += 1
            ok = str(ev.get("status") or "success") == "success"
            if not ok:
                self.is_error = True
                err = ev.get("error") if isinstance(ev.get("error"), dict) else {}
                self.error = str(err.get("message") or self.error or "Gemini CLI error")
            self.result = self.last_text if ok else (self.last_text or self.error)
            return "finished"
        return None


# ================================================================================================ running one task
def run_task(job, provider: str, cli: str, prompt: str, config: dict, cwd: str, mcp: dict | None,
             add_dirs: list[str] | None = None, popen=subprocess.Popen, resume: str = "") -> tuple[bool, str]:
    """One task on Codex / Gemini CLI. The system prompt rides at the top of the prompt (neither CLI has an
    'append to system prompt' flag that keeps its own tools prompt). Returns (ok, summary)."""
    label = LABELS[provider]
    language = str(config.get("claude_reply_language") or "English")
    timeout = max(0.05, float(config.get("claude_timeout_min") or 60)) * 60
    system = claude_agent.system_text(language, job.id, bool(config.get("_direct"))).replace(
        "Claude task #", f"{label} task #")
    body = prompt if resume else f"<pixie_instructions>\n{system}\n</pixie_instructions>\n\n{prompt}"
    with tempfile.TemporaryDirectory(prefix=f"pixie_{provider}_") as tmp:
        extra = {"PIXIE_TASK_ID": job.id}
        if mcp:
            extra["PIXIE_MCP_TOKEN"] = mcp["token"]
            if provider == "gemini":
                extra["GEMINI_CLI_SYSTEM_SETTINGS_PATH"] = _gemini_settings(tmp, mcp["url"], mcp["token"])
        cmd = build_command(provider, cli, config, cwd, mcp, add_dirs, resume=resume)
        env = child_env(provider, config, extra)
        if getattr(job, "cancel_requested", False):
            return False, "cancelled by the user"
        try:
            proc = popen(cmd, cwd=cwd if cwd and os.path.isdir(cwd) else None, env=env, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                         errors="replace", creationflags=CREATE_NO_WINDOW)
        except OSError as exc:
            return False, f"Could not start {label}: {exc}"
        job.proc = proc
        if getattr(job, "cancel_requested", False):
            from job_manager import kill_tree
            kill_tree(proc)
        model = config.get(f"{provider}_model")
        claude_agent._event(job, "system", label + (f" · {model}" if model else "") + (" · resumed session" if resume else "")
                            + (" · Unreal tools connected" if mcp else ""))
        stderr_tail: list[str] = []

        def pump_stderr():
            try:
                for err_line in proc.stderr:
                    stderr_tail.append(err_line.rstrip())
                    del stderr_tail[:-30]
            except (OSError, ValueError):
                pass

        pump = threading.Thread(target=pump_stderr, daemon=True)
        pump.start()
        killer = threading.Timer(timeout, lambda: claude_agent._timeout_kill(job, proc))
        killer.daemon = True
        killer.start()
        parser = CodexParser() if provider == "codex" else GeminiParser()
        try:
            try:
                proc.stdin.write(body)
                proc.stdin.close()
            except (OSError, ValueError):
                pass
            for line in proc.stdout:
                step = parser.feed(line)
                for kind, text, extra_ev in parser.events:
                    claude_agent._event(job, kind, text, **extra_ev)
                parser.events.clear()
                if step and step not in ("started", "finished"):
                    job.add_progress(step)
            proc.wait()
        finally:
            killer.cancel()
            pump.join(2)
            for stream in (proc.stdout, proc.stderr):
                try:
                    stream.close()
                except (OSError, ValueError, AttributeError):
                    pass
        job.meta.update(session_id=parser.session_id or job.meta.get("session_id", ""), turns=parser.turns)
        if job.meta.get("timed_out"):
            return False, f"{label} did not finish in {int(timeout // 60)} minutes and was stopped."
        if job.cancel_requested:
            return False, "cancelled by the user"
        tail = " ".join(stderr_tail[-6:])[:500]
        text = (parser.result or parser.last_text or "").strip()
        low = (text + " " + parser.error + " " + tail).lower()
        if any(w in low for w in ("usage limit", "rate limit", "quota", "resource_exhausted", "429")) and \
                (parser.is_error or proc.returncode != 0):
            return False, f"{label} subscription limit reached: " + (parser.error or tail or text)[:400]
        if any(w in low for w in ("not logged in", "login required", "please log in", "unauthorized", "401",
                                  "authentication")) and (parser.is_error or proc.returncode != 0):
            forget_status()
            return False, f"{label} is not signed in: " + (parser.error or tail)[:300]
        if not text:
            return False, f"{label} exited (code {proc.returncode}) without a result. {parser.error or tail}".strip()
        return (not parser.is_error and proc.returncode == 0), text


def not_ready_text(status: CliStatus, card_title: str = "Second brain") -> str:
    label = LABELS.get(status.provider, status.provider)
    reason = {"disabled": f"{label} is switched off on the Pixie home screen",
              "not_installed": f"{label} is not installed on this PC",
              "not_logged_in": f"{label} is installed but not signed in"}.get(status.code, status.code)
    return (f"❌ {label} is not ready ({reason}). Do the task yourself if you reasonably can. Otherwise tell the user in "
            f"one sentence: on the Pixie home screen, the card \"{card_title}\" → {label} has the button to "
            "install or sign in.")
