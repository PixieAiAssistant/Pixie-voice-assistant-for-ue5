"""Claude as Pixie's second, "heavy" agent — through the user's own Claude Code CLI.

Why the Claude Code CLI and not the Anthropic API:
* The CLI logged in with a Claude Pro/Max subscription (`claude auth login`) spends the SUBSCRIPTION
  limits, not per-token API money. That is the whole point of the mode for most users.
* The CLI already is a strong coding agent (reads/edits files, runs builds, keeps context), so Pixie only
  has to package the task well and watch it.

Billing safety: in print mode (-p) the CLI ALWAYS prefers ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN over the
subscription login when they are in the environment. In "subscription" mode Pixie removes them from the
child environment, so a key left in the system can never silently turn the subscription into API billing.
"api_key" mode (opt-in in config.json) passes them through.

The running Unreal editor is shared with Claude through Pixie's own MCP endpoint (pixie_mcp_http.py):
Claude calls Pixie's ue_* tools, and Pixie checks every call against the task's resource locks.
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

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
INSTALL_PS = "irm https://claude.ai/install.ps1 | iex"  # the official installer (used by INSTALL_SCRIPT)
SUBSCRIPTION_METHODS = {"claude.ai", "oauth_token"}
_STRIP_IN_SUBSCRIPTION = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
# Pixie's own secrets never reach child processes (Claude runs shell commands on its own).
SECRET_ENV = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENAI_API_KEY", "PIXIE_LICENSE_KEY")


def scrub_env(env: dict | None = None) -> dict[str, str]:
    """A copy of the environment without Pixie's secrets: for every process Pixie starts."""
    out = dict(os.environ if env is None else env)
    for key in SECRET_ENV:
        out.pop(key, None)
    return out


# ---------------------------------------------------------------------------
# Finding the CLI and its login state
# ---------------------------------------------------------------------------

def _candidates() -> list[Path]:
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    appdata = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    return [
        home / ".local" / "bin" / "claude.exe",
        home / ".local" / "bin" / "claude",
        appdata / "npm" / "claude.cmd",
        local / "Programs" / "claude" / "claude.exe",
        local / "Microsoft" / "WinGet" / "Links" / "claude.exe",
        home / ".claude" / "local" / "claude.exe",
    ]


def find_cli(config: dict | None = None) -> str | None:
    """Path to the claude executable: config "claude_cli_path" → PATH → the usual install folders."""
    custom = str((config or {}).get("claude_cli_path") or "").strip().strip('"')
    if custom and Path(custom).is_file():
        return custom
    found = shutil.which("claude")
    if found:
        return found
    for path in _candidates():
        if path.is_file():
            return str(path)
    return None


def child_env(config: dict | None = None, extra: dict | None = None) -> dict[str, str]:
    """Environment for the claude process. Subscription mode strips API keys (see the module docstring)."""
    env = scrub_env()
    if auth_mode(config) == "subscription":
        for key in _STRIP_IN_SUBSCRIPTION:
            env.pop(key, None)
    env.setdefault("CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT", "0")
    if extra:
        env.update({k: str(v) for k, v in extra.items()})
    return env


def auth_mode(config: dict | None) -> str:
    mode = str((config or {}).get("claude_auth", "subscription") or "subscription").strip().lower()
    return "api_key" if mode in ("api_key", "api", "key") else "subscription"


def _run_quick(cmd: list[str], env: dict, timeout: float) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              env=env, timeout=timeout, creationflags=CREATE_NO_WINDOW, stdin=subprocess.DEVNULL)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired:
        return -1, "timeout"
    except OSError as exc:
        return -2, str(exc)


def parse_auth_status(rc: int, text: str) -> tuple[bool, str]:
    """`claude auth status` → (logged_in, authMethod). Exit 0 = logged in, JSON has authMethod."""
    method = ""
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            data = json.loads(text[start:end + 1])
            method = str(data.get("authMethod") or data.get("auth_method") or "")
            if "loggedIn" in data:
                return bool(data["loggedIn"]) and method != "none", method
            return rc == 0 and bool(method) and method != "none", method
        except (json.JSONDecodeError, AttributeError):
            pass
    # No JSON (an older CLI or an unexpected message): trust only an explicit "logged in".
    low = text.lower()
    if rc != 0 or "not logged" in low or "logged out" in low or "not authenticated" in low:
        return False, ""
    return ("logged in" in low or "authenticated" in low), ""


@dataclass
class ClaudeStatus:
    code: str                 # disabled | not_installed | not_logged_in | ready | api_billing
    cli: str | None = None
    method: str = ""
    detail: str = ""
    checked: float = field(default_factory=time.time)

    @property
    def ready(self) -> bool:
        return self.code in ("ready", "api_billing")


_status_cache: dict[str, ClaudeStatus] = {}
_status_lock = threading.Lock()


def check_status(config: dict | None, use_cache: bool = True, max_age: float = 120.0,
                 runner: Callable[[list[str], dict, float], tuple[int, str]] | None = None) -> ClaudeStatus:
    """Is the Claude mode usable right now? Cheap when cached (the CLI call takes ~1 s)."""
    cfg = config or {}
    if not cfg.get("claude_enabled", True):
        return ClaudeStatus("disabled")
    cli = find_cli(cfg)
    if not cli:
        return ClaudeStatus("not_installed")
    key = f"{cli}|{auth_mode(cfg)}"
    with _status_lock:
        cached = _status_cache.get(key)
        if use_cache and cached and time.time() - cached.checked < max_age:
            return cached
    rc, text = (runner or _run_quick)([cli, "auth", "status"], child_env(cfg), 25.0)
    logged_in, method = parse_auth_status(rc, text)
    if not logged_in and ("unknown command" in text.lower() or (rc == 0 and "{" not in text)):
        # An older CLI without `auth status`: fall back to the stored subscription credentials.
        creds = Path(os.environ.get("USERPROFILE") or Path.home()) / ".claude" / ".credentials.json"
        logged_in, method = creds.is_file(), ("claude.ai" if creds.is_file() else "")
    if logged_in:
        code = "ready" if method in SUBSCRIPTION_METHODS or not method else "api_billing"
    else:
        code = "not_logged_in"
    status = ClaudeStatus(code, cli, method, text.strip()[:300])
    with _status_lock:
        _status_cache[key] = status
    return status


def forget_status() -> None:
    with _status_lock:
        _status_cache.clear()


# Shown in a visible window. The official installer prints nothing while it downloads (~1-3 min), which looked
# like an empty, frozen PowerShell window: say what is happening first, report failures, keep the window open.
INSTALL_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}
try { $Host.UI.RawUI.WindowTitle = 'Pixie: installing Claude Code' } catch {}
Write-Host 'Pixie: installing Claude Code with the official installer from claude.ai.' -ForegroundColor Cyan
Write-Host 'Downloading... this takes 1-3 minutes, the window may stay quiet meanwhile.' -ForegroundColor Cyan
Write-Host ''
$ok = $true
try { irm https://claude.ai/install.ps1 | iex } catch {
    $ok = $false
    Write-Host ('Install failed: ' + $_) -ForegroundColor Red
    Write-Host 'Check the internet connection and press the button in Pixie again.' -ForegroundColor Yellow
    Write-Host 'Alternative: install Node.js 18+, then run:  npm install -g @anthropic-ai/claude-code' -ForegroundColor Yellow
}
if ($ok) {
    $c = Join-Path $env:USERPROFILE '.local\bin\claude.exe'
    if (-not (Test-Path $c)) { $c = (Get-Command claude -ErrorAction SilentlyContinue).Source }
    if ($c) {
        Write-Host ''
        Write-Host 'Claude Code is installed. Sign in with your Claude Pro/Max account in the browser:' -ForegroundColor Green
        $ErrorActionPreference = 'Continue'
        & $c auth login
        Write-Host ''
        Write-Host 'Done: Pixie picks it up by itself in a few seconds.' -ForegroundColor Green
    } else {
        Write-Host 'The installer finished but claude.exe was not found. Restart Pixie and try again.' -ForegroundColor Yellow
    }
}
Write-Host ''
Read-Host 'Press Enter to close this window'
"""


def encoded_powershell(script: str) -> list[str]:
    """PowerShell -EncodedCommand: no quoting problems whatever the script contains."""
    import base64
    return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand",
            base64.b64encode(script.encode("utf-16-le")).decode("ascii")]


def open_install_console() -> bool:
    """Opens a visible PowerShell window with the official Claude Code installer (the user watches it)."""
    return _open_console(encoded_powershell(INSTALL_SCRIPT))


def open_login_console(cli: str) -> bool:
    """Opens a visible console where the user signs in to their Claude subscription in the browser."""
    safe = str(cli).replace("'", "''")
    script = ("try { $Host.UI.RawUI.WindowTitle = 'Pixie: Claude sign-in' } catch {}\n"
              "Write-Host 'Sign in with your Claude Pro/Max account in the browser that opens...' -ForegroundColor Cyan\n"
              f"& '{safe}' auth login\n"
              "Write-Host ''\nRead-Host 'Done. Press Enter to close'\n")
    return _open_console(encoded_powershell(script))


def _open_console(cmd: list[str]) -> bool:
    try:
        env = child_env({"claude_auth": "subscription"})
        subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0), env=env)
        forget_status()
        return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Packaging a task
# ---------------------------------------------------------------------------

SYSTEM_APPEND = """You are the heavy-lifting partner of Pixie, a voice assistant for Unreal Engine game developers.
Pixie (a real-time voice model) handles simple requests herself and delegated THIS task to you because it needs
deep work: C++, complex logic, debugging, refactoring, builds or checks. The user talks to Pixie, not to you,
and does not watch your console. Work autonomously; never wait for input.

Rules:
- Stay inside the task's zone (the files, folders and assets listed in the task). Pixie has locked that zone for you
  and keeps the user away from it. If you must touch something outside the zone, the Pixie tools will refuse:
  then finish what you can and explain what is left.
- The running Unreal Editor is reachable through the `pixie` MCP tools (ue_*, execute_unreal_python, ue_bp_*):
  Blueprint graphs, variables, assets, Python in the editor, compile. Prefer them over guessing; read before you edit.
  Every edit you make there is one undoable step in the editor ("Claude task #N").
- C++ changes: keep them compiling. If you build, use the project's own engine (path in the task). If the editor is
  open, prefer Live Coding (ue_run_console "LiveCoding.Compile") or explain that the editor must be closed to build.
- The engine folder is READ-ONLY reference (headers, sources): never edit, write or delete files there.
- Do not commit, push, delete user data or touch anything outside the project unless the task explicitly says so.
- FINAL MESSAGE: Pixie reads it out loud. Write it in {language}, plain spoken words, at most 6 short sentences:
  what you changed (file / asset names), whether it compiles/works, and what the user must do next (if anything).
  No code blocks, no markdown tables, no long lists."""


def build_prompt(task: str, context: dict[str, Any]) -> str:
    """The user's task as Pixie understood it + everything Claude needs to start without asking."""
    lines = ["TASK (from the user, via Pixie):", task.strip(), ""]
    if context.get("acceptance"):
        lines += ["DONE WHEN:", str(context["acceptance"]).strip(), ""]
    lines.append("PROJECT CONTEXT:")
    for label, key in (("Unreal project", "project_file"), ("Project folder", "project_dir"),
                       ("Unreal Engine version", "ue_version"), ("Engine folder", "engine_dir"),
                       ("Open level", "level"), ("Selected in the editor", "selection"),
                       ("PixieBridge plugin", "plugin")):
        value = context.get(key)
        if value:
            lines.append(f"- {label}: {value}")
    zone = context.get("zone") or []
    if zone:
        lines.append("- Your locked zone: " + ", ".join(zone))
    if context.get("notes"):
        lines += ["", "NOTES FROM PIXIE:", str(context["notes"]).strip()]
    return "\n".join(lines).strip() + "\n"


def default_zone(kind: str, project_dir: str) -> list[str]:
    """Resources to lock when Pixie gives no explicit zone."""
    import resource_locks as rl
    kind = (kind or "").lower()
    base = project_dir.rstrip("\\/") if project_dir else ""
    if kind in ("cpp", "code", "build", "refactor", "debug"):
        zone = [rl.BUILD]
        if base:
            zone += [rl.file_key(os.path.join(base, "Source")), rl.file_key(os.path.join(base, "Config")),
                     rl.file_key(os.path.join(base, "Plugins"))]
        return zone
    if kind in ("blueprint", "logic", "assets"):
        return [rl.EDITOR]
    if kind in ("analysis", "review", "read"):
        return []
    return [rl.EDITOR] + ([rl.file_key(base)] if base else [])


def build_command(cli: str, config: dict, mcp_config_path: str | None, system_file: str,
                  add_dirs: list[str] | None = None) -> list[str]:
    cmd = [cli, "-p", "--output-format", "stream-json", "--verbose",
           "--permission-mode", str(config.get("claude_permission_mode") or "acceptEdits"),
           "--append-system-prompt-file", system_file]
    allowed = ["Read", "Edit", "Write", "MultiEdit", "Glob", "Grep", "TodoWrite", "mcp__pixie", "mcp__pixie__*"]
    if config.get("claude_allow_shell", True):
        allowed += ["Bash", "PowerShell"]
    cmd += ["--allowedTools", *allowed]
    # Extra folders (the engine) are reference material: readable, never edited.
    denied = [f"{tool}({_rule_path(folder)}/**)" for folder in (add_dirs or []) if folder and os.path.isdir(folder)
              for tool in ("Edit", "Write")]
    if denied:
        cmd += ["--disallowedTools", *denied]
    if mcp_config_path:
        cmd += ["--mcp-config", mcp_config_path]
    turns = int(config.get("claude_max_turns") or 0)
    if turns > 0:
        cmd += ["--max-turns", str(turns)]
    model = str(config.get("claude_model") or "").strip()
    if model:
        cmd += ["--model", model]
    for folder in add_dirs or []:
        if folder and os.path.isdir(folder):
            cmd += ["--add-dir", folder]
    return cmd


def _rule_path(folder: str) -> str:
    """An absolute folder as a Claude Code permission-rule path: D:/UE_5.8 -> //d/UE_5.8 (POSIX form, '//' = root)."""
    path = os.path.abspath(folder).replace(os.sep, "/").replace("\\", "/").rstrip("/")
    if len(path) > 1 and path[1] == ":":
        path = "/" + path[0].lower() + path[2:]
    return "/" + path


def write_mcp_config(folder: str, url: str, token: str) -> str:
    path = os.path.join(folder, "mcp.json")
    data = {"mcpServers": {"pixie": {"type": "http", "url": url, "headers": {"Authorization": f"Bearer {token}"}}}}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return path


# ---------------------------------------------------------------------------
# Watching the stream-json output
# ---------------------------------------------------------------------------

class StreamParser:
    """Feeds stream-json lines; collects progress, the final result, session id, errors and denials."""

    def __init__(self) -> None:
        self.session_id = ""
        self.result: str | None = None
        self.is_error = False
        self.cost: float | None = None
        self.turns: int | None = None
        self.denials: list[str] = []
        self.last_text = ""
        self.mcp_failed: list[str] = []

    def feed(self, line: str) -> str | None:
        """Returns a short human progress line for this event (or None)."""
        line = line.strip()
        if not line.startswith("{"):
            return None
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            return None
        if not isinstance(ev, dict):
            return None
        etype = ev.get("type")
        if ev.get("session_id"):
            self.session_id = str(ev["session_id"])
        if etype == "system" and ev.get("subtype") == "init":
            for server in ev.get("mcp_servers") or []:
                if isinstance(server, dict) and server.get("name") == "pixie" and server.get("status") not in ("connected", None):
                    self.mcp_failed.append(str(server.get("status")))
            return "started"
        if etype == "assistant":
            msg = ev.get("message") or {}
            step = None
            for block in msg.get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and block.get("text"):
                    self.last_text = str(block["text"])
                    step = step or self.last_text.strip().splitlines()[0][:160]
                elif block.get("type") == "tool_use":
                    step = _describe_tool(block.get("name", ""), block.get("input") or {})
            return step
        if etype == "result":
            self.result = str(ev.get("result") or "")
            self.is_error = bool(ev.get("is_error")) or str(ev.get("subtype", "success")) not in ("success", "")
            if isinstance(ev.get("total_cost_usd"), (int, float)):
                self.cost = float(ev["total_cost_usd"])
            if isinstance(ev.get("num_turns"), int):
                self.turns = ev["num_turns"]
            for denial in ev.get("permission_denials") or []:
                if isinstance(denial, dict):
                    self.denials.append(str(denial.get("tool_name") or denial.get("tool") or denial))
            return "finished"
        return None


def _describe_tool(name: str, data: dict) -> str:
    target = data.get("file_path") or data.get("path") or data.get("pattern") or data.get("command") or ""
    if name.startswith("mcp__pixie__"):
        name = name[len("mcp__pixie__"):]
        target = data.get("blueprint_path") or data.get("asset_path") or data.get("query") or ""
    text = f"{name} {target}".strip()
    return text[:160]


# ---------------------------------------------------------------------------
# Running one task (called inside a job thread)
# ---------------------------------------------------------------------------

def run_task(job, cli: str, prompt: str, config: dict, cwd: str, mcp: dict | None,
             add_dirs: list[str] | None = None, popen=subprocess.Popen) -> tuple[bool, str]:
    """Runs `claude -p` for one task. mcp = {"url":..., "token":...} or None. Returns (ok, spoken summary)."""
    language = str(config.get("claude_reply_language") or "English")
    timeout = max(0.05, float(config.get("claude_timeout_min") or 60)) * 60
    with tempfile.TemporaryDirectory(prefix="pixie_claude_") as tmp:
        system_file = os.path.join(tmp, "system.md")
        with open(system_file, "w", encoding="utf-8") as f:
            f.write(SYSTEM_APPEND.format(language=language).replace("Claude task #N", f"Claude task #{job.id}"))
        mcp_path = write_mcp_config(tmp, mcp["url"], mcp["token"]) if mcp else None
        cmd = build_command(cli, config, mcp_path, system_file, add_dirs)
        env = child_env(config, {"PIXIE_TASK_ID": job.id})
        if getattr(job, "cancel_requested", False):
            return False, "cancelled by the user"
        try:
            proc = popen(cmd, cwd=cwd if cwd and os.path.isdir(cwd) else None, env=env,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW)
        except OSError as exc:
            return False, f"Could not start Claude Code: {exc}"
        job.proc = proc
        if getattr(job, "cancel_requested", False):  # cancel() came before the process was registered
            from job_manager import kill_tree
            kill_tree(proc)
        stderr_tail: list[str] = []

        def pump_stderr():
            try:
                for err_line in proc.stderr:
                    stderr_tail.append(err_line.rstrip())
                    del stderr_tail[:-20]
            except (OSError, ValueError):
                pass

        pump = threading.Thread(target=pump_stderr, daemon=True)
        pump.start()
        killer = threading.Timer(timeout, lambda: _timeout_kill(job, proc))
        killer.daemon = True
        killer.start()
        try:
            try:
                proc.stdin.write(prompt)
                proc.stdin.close()
            except (OSError, ValueError):
                pass
            parser = StreamParser()
            for line in proc.stdout:
                step = parser.feed(line)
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
        job.meta.update(session_id=parser.session_id, cost_usd=parser.cost, turns=parser.turns)
        if job.meta.get("timed_out"):
            return False, f"Claude did not finish in {int(timeout // 60)} minutes and was stopped. Last step: " \
                          f"{job.progress[-1] if job.progress else 'none'}."
        if job.cancel_requested:
            return False, "cancelled by the user"
        if parser.result is None:
            tail = " ".join(stderr_tail[-5:])[:400]
            return False, f"Claude Code exited (code {proc.returncode}) without a result. {tail}".strip()
        text = parser.result.strip() or parser.last_text.strip()
        if parser.denials:
            text += f" (Claude was not allowed to use: {', '.join(sorted(set(parser.denials)))[:200]})"
        if parser.mcp_failed:
            text += " (The Unreal tools were not available to Claude in this task.)"
        lowered = text.lower()
        if parser.is_error and any(w in lowered for w in ("usage limit", "rate limit", "limit reached", "quota")):
            return False, "Claude subscription limit reached: " + text[:400]
        if parser.is_error and any(w in lowered for w in ("login", "auth", "credential", "/login")):
            forget_status()
            return False, "Claude is not signed in: " + text[:300]
        return (not parser.is_error and proc.returncode == 0), text


def _timeout_kill(job, proc) -> None:
    job.meta["timed_out"] = True
    from job_manager import kill_tree
    kill_tree(proc)
