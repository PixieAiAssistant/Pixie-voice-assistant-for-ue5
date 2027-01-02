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
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import brain_settings

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
INSTALL_PS = "irm https://claude.ai/install.ps1 | iex"  # the official installer (used by INSTALL_SCRIPT)
SUBSCRIPTION_METHODS = {"claude.ai", "oauth_token"}
_STRIP_IN_SUBSCRIPTION = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
# Pixie's own secrets never reach child processes (Claude runs shell commands on its own).
SECRET_ENV = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENAI_API_KEY", "PIXIE_LICENSE_KEY",
              "OPENROUTER_API_KEY")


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
    # The environment outranks --effort in Claude Code. An explicit Pixie choice
    # must reach the provider, while blank keeps the user's existing default.
    if brain_settings.claude_effort(config):
        env.pop("CLAUDE_CODE_EFFORT_LEVEL", None)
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
    with _catalog_lock:
        _catalog_cache.clear()
    brain_settings.clear_catalog_attempts()


# The Agent SDK's initialization response exposes the installed CLI's available models
# and supported effort levels without submitting a user message or running inference.
_CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")


@dataclass(frozen=True)
class ClaudeModelInfo:
    value: str
    resolved_model: str
    display_name: str
    efforts: tuple[str, ...]
    supports_effort: bool
    supports_thinking_off: bool | None


@dataclass(frozen=True)
class ClaudeModelCatalog:
    models: tuple[ClaudeModelInfo, ...]
    version: str = ""
    checked: float = field(default_factory=time.monotonic)

    def find(self, value: str) -> ClaudeModelInfo | None:
        raw = str(value or "default").strip()
        return next((m for m in self.models if m.value == raw), None) or next(
            (m for m in self.models if m.value != "default" and m.resolved_model == raw), None) or next(
            (m for m in self.models if m.resolved_model == raw), None)

    def model_options(self) -> list[tuple[str, str | None, str]]:
        options = []
        for model in self.models:
            if model.value == "default":
                options.append(("", "brain_model_default", "Default (account)"))
            else:
                # Include the actual model version, never infer it from an alias.
                name = model.resolved_model.removeprefix("claude-") if model.resolved_model.startswith("claude-") else model.resolved_model
                parts = name.split("-")
                if len(parts) >= 3 and parts[0] in ("opus", "sonnet", "haiku", "fable") and all(x.isdigit() for x in parts[1:3]):
                    label = f"Claude {model.display_name} {parts[1]}.{parts[2]}"
                else:
                    label = model.display_name + (f" ({model.resolved_model})" if model.resolved_model and model.resolved_model != model.value else "")
                options.append((model.value, None, label))
        return options

    def reasoning_options(self, model: str) -> tuple[str, ...]:
        info = self.find(model)
        return ("", *info.efforts) if info is not None else ("",)


_catalog_lock = threading.Lock()
_catalog_cache: dict[tuple[str, str], ClaudeModelCatalog] = {}


def _catalog_key(cli: str, config: dict | None) -> tuple[str, str]:
    return (os.path.normcase(os.path.abspath(cli)), auth_mode(config))


def cached_model_catalog(config: dict | None = None, cli: str | None = None,
                         max_age: float = 300.0) -> ClaudeModelCatalog | None:
    cli = cli or find_cli(config)
    if not cli:
        return None
    with _catalog_lock:
        catalog = _catalog_cache.get(_catalog_key(cli, config))
    return catalog if catalog and time.monotonic() - catalog.checked <= max_age else None


def parse_model_catalog(output: str) -> ClaudeModelCatalog | None:
    for line in output.splitlines():
        try:
            data = json.loads(line)
            if data.get("type") != "control_response":
                continue
            envelope = data.get("response") or {}
            if envelope.get("request_id") != "pixie-model-catalog" or envelope.get("subtype") != "success":
                continue
            body = envelope.get("response") or {}
            models = []
            seen = set()
            for raw in body.get("models") or []:
                if not isinstance(raw, dict):
                    continue
                value, resolved, name = (raw.get("value"), raw.get("resolvedModel"), raw.get("displayName"))
                if not all(isinstance(v, str) and v for v in (value, resolved, name)) or value in seen:
                    continue
                seen.add(value)
                effort_list = raw.get("supportedEffortLevels")
                supports = raw.get("supportsEffort") is True
                efforts = tuple(e for e in _CLAUDE_EFFORTS if supports and isinstance(effort_list, list) and e in effort_list)
                off = raw.get("supportsThinkingOff")
                models.append(ClaudeModelInfo(value, resolved, name, efforts, supports, off if isinstance(off, bool) else None))
            if models and "default" in seen:
                return ClaudeModelCatalog(tuple(models), str(body.get("claude_code_version") or ""))
        except (ValueError, AttributeError, TypeError):
            continue
    return None


def refresh_model_catalog(config: dict | None = None, cli: str | None = None,
                          runner: Callable[..., Any] | None = None, timeout: float = 20.0) -> ClaudeModelCatalog | None:
    """Native metadata only; no user prompt, no tools, no session on disk. Run off the UI thread."""
    cli = cli or find_cli(config)
    if not cli:
        return None
    command = [cli, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               "--no-session-persistence", "--safe-mode", "--strict-mcp-config", "--tools", "",
               "--permission-mode", "dontAsk"]
    request = json.dumps({"type": "control_request", "request_id": "pixie-model-catalog",
                          "request": {"subtype": "initialize", "hooks": {}}}) + "\n"
    try:
        proc = (runner or subprocess.run)(command, input=request, capture_output=True, text=True, encoding="utf-8",
                                         errors="replace", timeout=timeout, env=child_env(config),
                                         creationflags=CREATE_NO_WINDOW)
        catalog = parse_model_catalog(proc.stdout or "") if proc.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        catalog = None
    key = _catalog_key(cli, config)
    with _catalog_lock:
        if catalog is not None:
            _catalog_cache[key] = catalog
        else:
            _catalog_cache.pop(key, None)
    return catalog


def validate_model_selection(config: dict | None, catalog: ClaudeModelCatalog | None) -> str:
    """Reject choices not present in the CLI's actual catalog rather than silently downgraded."""
    if catalog is None:
        return ""
    cfg = config or {}
    model, effort = str(cfg.get("claude_model") or "").strip(), brain_settings.claude_effort(cfg)
    raw_effort = str(cfg.get("claude_reasoning") or "").strip().lower()
    if raw_effort and not effort:
        return f"Claude Code does not recognize effort {raw_effort!r}. Choose a supported level."
    info = catalog.find(model)
    if info is None and model:
        return f"Claude Code does not list the selected model {model!r}. Refresh models and choose an available model."
    if effort and (info is None or effort not in info.efforts):
        return f"Claude Code does not offer effort {effort!r} for {model or 'the default model'}. Choose a supported level."
    return ""


# ---------------------------------------------------------------------------
# Setup without a console: the installer and the sign-in run hidden, the app window explains each step
# ---------------------------------------------------------------------------

INSTALL_TIMEOUT_SEC = 25 * 60      # ~300 MB download plus unpacking
LOGIN_TIMEOUT_SEC = 15 * 60        # time to sign in on the claude.ai page and paste the code
PROGRESS_POLL_SEC = 0.5           # how often the size of the Claude Code download is read for the progress bar

# Runs hidden (CREATE_NO_WINDOW). Every stage prints a `PIXIE:` line, so the window can say what is going on:
# the official installer itself stays silent for minutes while it downloads and reports nothing to Pixie.
INSTALL_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false) } catch {}
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}
Write-Output 'PIXIE:check'
try {
    $version = Invoke-RestMethod -Uri 'https://downloads.claude.ai/claude-code-releases/latest' -TimeoutSec 30
} catch {
    Write-Output ('PIXIE:error:network:' + $_.Exception.Message)
    exit 1
}
if ([string]$version -notmatch '^\d+\.\d+\.\d+') {
    Write-Output 'PIXIE:error:region'
    exit 1
}
$version = ([string]$version).Trim()
# For the "X of Y MB" progress: the official installer downloads into this very file (see install.ps1),
# the size comes from the release manifest. Best effort: without it the window shows the stage text only.
$platform = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'win32-arm64' } else { 'win32-x64' }
try {
    $manifest = Invoke-RestMethod -Uri ('https://downloads.claude.ai/claude-code-releases/' + $version + '/manifest.json') -TimeoutSec 30
    $size = [int64]$manifest.platforms.$platform.size
    if ($size -gt 0) { Write-Output ('PIXIE:size:' + $size) }
} catch {}
Write-Output ('PIXIE:file:' + (Join-Path $env:USERPROFILE ('.claude\downloads\claude-' + $version + '-' + $platform + '.exe')))
Write-Output ('PIXIE:version:' + $version)
try {
    irm https://claude.ai/install.ps1 | iex
} catch {
    Write-Output ('PIXIE:error:install:' + $_.Exception.Message)
    exit 1
}
$cli = Join-Path $env:USERPROFILE '.local\bin\claude.exe'
if (-not (Test-Path $cli)) {
    $found = Get-Command claude -ErrorAction SilentlyContinue
    if ($found) { $cli = $found.Source }
}
if ($cli -and (Test-Path $cli)) { Write-Output ('PIXIE:done:' + $cli); exit 0 }
Write-Output 'PIXIE:error:notfound'
exit 1
"""


def encoded_powershell(script: str) -> list[str]:
    """PowerShell -EncodedCommand: no quoting problems whatever the script contains."""
    import base64
    return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand",
            base64.b64encode(script.encode("utf-16-le")).decode("ascii")]


def _kill(proc) -> None:
    """Stops a helper process together with its children (the installer, the sign-in CLI)."""
    if proc is None:
        return
    try:
        from job_manager import kill_tree
        kill_tree(proc)
    except Exception:
        pass
    try:
        if proc.poll() is None:
            proc.kill()
    except Exception:
        pass


@dataclass
class InstallState:
    ok: bool = False
    cli: str = ""
    version: str = ""
    code: str = ""          # "" | network | region | install | notfound | timeout | cancelled | start
    detail: str = ""


def parse_install_line(line: str) -> tuple[str, str]:
    """One line of the hidden installer output → (stage, detail).

    stage: checking | downloading | installing | done | error | log
    For "error" the detail is "<code>|<message>"; code: network | region | install | notfound.
    """
    text = line.strip()
    if not text:
        return "", ""
    if text == "PIXIE:check":
        return "checking", ""
    if text.startswith("PIXIE:version:"):
        return "downloading", text.split(":", 2)[2].strip()
    if text.startswith("PIXIE:size:"):
        return "size", text.split(":", 2)[2].strip()
    if text.startswith("PIXIE:file:"):
        return "file", text.split(":", 2)[2].strip()
    if text.startswith("PIXIE:done:"):
        return "done", text.split(":", 2)[2].strip()
    if text.startswith("PIXIE:error:"):
        code, _, detail = text[len("PIXIE:error:"):].partition(":")
        return "error", f"{(code or 'install').strip()}|{detail.strip()}"
    if "setting up" in text.lower():
        return "installing", ""
    return "log", text[:200]


def install_cli(on_event: Callable[[str, str], None] | None = None, config: dict | None = None,
                timeout: float = INSTALL_TIMEOUT_SEC, cancel: threading.Event | None = None,
                popen=subprocess.Popen) -> InstallState:
    """Installs Claude Code with the official installer in a hidden window; every stage is reported.

    on_event(stage, detail) is called from the worker thread:
      checking | downloading (version) | installing | done (cli path) | error (code).
    The download takes minutes: the window shows the stage text meanwhile. cancel (optional) stops it.
    """
    def emit(stage: str, detail: str = "") -> None:
        if on_event:
            try:
                on_event(stage, detail)
            except Exception:
                pass

    try:
        proc = popen(encoded_powershell(INSTALL_SCRIPT), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                     stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                     creationflags=CREATE_NO_WINDOW, env=child_env(config))
    except OSError as exc:
        emit("error", "start")
        return InstallState(code="start", detail=str(exc))

    flags = {"timeout": False, "cancel": False}
    finished = threading.Event()

    def stop_install(flag: str = "") -> None:
        if flag:
            flags[flag] = True
        _kill(proc)

    timer = threading.Timer(timeout, stop_install, kwargs={"flag": "timeout"})
    timer.daemon = True
    timer.start()
    if cancel is not None:
        def watch_cancel() -> None:
            while not finished.is_set() and not cancel.is_set():
                time.sleep(0.2)
            if cancel.is_set() and not finished.is_set():
                stop_install("cancel")
        threading.Thread(target=watch_cancel, daemon=True).start()

    state = InstallState()
    logs: list[str] = []
    download = {"size": 0, "file": ""}
    download_over = threading.Event()
    watchers: list[threading.Thread] = []

    def watch_download() -> None:
        """Reports "<done>|<total>" bytes while the official installer fills the download file."""
        path, total, last = download["file"], download["size"], -1
        while True:     # reads at least once, so even a very fast download shows its size
            try:
                done = os.path.getsize(path)
            except OSError:
                done = 0
            done = min(done, total)
            if done != last:
                last = done
                emit("progress", f"{done}|{total}")
            if done >= total or download_over.is_set():
                return
            download_over.wait(PROGRESS_POLL_SEC)

    try:
        for line in proc.stdout:
            stage, detail = parse_install_line(line)
            if stage == "checking":
                emit("checking")
            elif stage == "size":
                download["size"] = int(detail) if detail.isdigit() else 0
            elif stage == "file":
                download["file"] = detail
            elif stage == "downloading":
                state.version = detail
                emit("downloading", detail)
                if download["size"] > 0 and download["file"]:
                    watcher = threading.Thread(target=watch_download, daemon=True)
                    watchers.append(watcher)
                    watcher.start()
            elif stage == "installing":
                download_over.set()
                emit("installing")
            elif stage == "done":
                state.cli = detail
            elif stage == "error":
                code, _, message = detail.partition("|")
                state.code, state.detail = code or "install", message
                emit("error", state.code)
            elif stage == "log" and detail:
                logs.append(detail)
                del logs[:-5]
        proc.wait()
    finally:
        download_over.set()
        for watcher in watchers:
            watcher.join(2.0)
        finished.set()
        timer.cancel()
        try:
            proc.stdout.close()
        except (OSError, ValueError, AttributeError):
            pass
    if flags["cancel"]:
        return InstallState(code="cancelled")
    if flags["timeout"]:
        emit("error", "timeout")
        return InstallState(code="timeout")
    if state.code:
        return state
    cli = find_cli(config) or state.cli
    if proc.returncode != 0 or not cli:
        state.code = "notfound" if (proc.returncode == 0 and not cli) else "install"
        state.detail = " ".join(logs[-3:])[:300]
        emit("error", state.code)
        return state
    forget_status()
    state.ok = True
    state.cli = cli
    emit("done", cli)
    return state


def classify_login_error(text: str) -> str:
    """A message from `claude auth login` → a short code the app window can explain in any language."""
    low = (text or "").lower()
    if any(w in low for w in ("code wasn't accepted", "code was not accepted", "invalid code", "expired",
                              "already used", "incomplete", "sign in again")):
        return "bad_code"
    if any(w in low for w in ("not available in your", "supported-countries", "supported_countries",
                              "unsupported", "region", "country")):
        return "region"
    if any(w in low for w in ("enotfound", "etimedout", "econnrefused", "econnreset", "network",
                              "fetch failed", "getaddrinfo", "timed out", "timeout")):
        return "network"
    return "unknown"


def clean_login_message(text: str) -> str:
    """The CLI's own error text without its "Couldn't log in:" prefix, short enough for the window."""
    message = (text or "").strip()
    for prefix in ("couldn't log in:", "could not log in:", "error:", "error "):
        if message.lower().startswith(prefix):
            return message[len(prefix):].strip()[:300]
    return message[:300]


class LoginSession:
    """`claude auth login` driven from the Pixie window instead of a console.

    Without a TTY the CLI prints the sign-in link and waits for the code from the browser page.
    Both go through the window: on_event(kind, text) is called from the reader thread with
      kind "link"   — the URL to show (the CLI opens the browser itself; the link stays for a VPN browser)
      kind "code"   — the CLI is now waiting for the code (the window shows the code field)
      kind "done"   — the CLI exited cleanly and `auth status` confirms the sign-in; text is its code
      kind "failed" — the sign-in did not succeed; text is the CLI's message ("timeout" when it expired)
      kind "closed" — the session was cancelled from the window
    """

    LINK_RE = re.compile(r"https?://\S+")

    def __init__(self, cli: str, config: dict | None = None,
                 on_event: Callable[[str, str], None] | None = None, popen=subprocess.Popen,
                 verify: Callable[[], ClaudeStatus] | None = None, timeout: float = LOGIN_TIMEOUT_SEC) -> None:
        self.cli = cli
        self.config = config or {}
        self.on_event = on_event
        self.verify = verify or (lambda: check_status(self.config, use_cache=False))
        self._popen = popen
        self._timeout = timeout
        self._proc = None
        self._timer: threading.Timer | None = None
        self._cancelled = False
        self._expired = False
        self._prompted = False
        self._lines: list[str] = []
        self.link = ""

    @property
    def running(self) -> bool:
        try:
            return self._proc is not None and self._proc.poll() is None
        except Exception:
            return False

    def start(self) -> bool:
        if self._proc is not None:
            return True
        # COLUMNS: without it the CLI wraps the sign-in link at 80 columns and the link breaks.
        env = child_env(self.config, {"COLUMNS": "1000"})
        try:
            self._proc = self._popen([self.cli, "auth", "login"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                     creationflags=CREATE_NO_WINDOW, env=env)
        except OSError:
            self._emit("failed", "start")
            return False
        threading.Thread(target=self._reader, daemon=True).start()
        self._timer = threading.Timer(self._timeout, self._expire)
        self._timer.daemon = True
        self._timer.start()
        return True

    def submit_code(self, code: str) -> bool:
        """Sends the code from the browser page to the CLI that is waiting at its prompt."""
        text = "".join((code or "").split())   # a pasted code may carry spaces or line breaks
        if not text or not self.running or self._proc.stdin is None:
            return False
        try:
            self._proc.stdin.write(text + "\n")
            self._proc.stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    def cancel(self) -> None:
        self._cancelled = True
        if self._timer:
            self._timer.cancel()
        _kill(self._proc)

    def _expire(self) -> None:
        if not self.running:
            return
        self._expired = True
        _kill(self._proc)

    def _emit(self, kind: str, text: str = "") -> None:
        if self.on_event:
            try:
                self.on_event(kind, text)
            except Exception:
                pass


    def _reader(self) -> None:
        proc = self._proc
        buf = ""
        try:
            while True:
                char = proc.stdout.read(1)     # char by char: the prompt has no line break after it
                if not char:
                    break
                buf += char
                if char == "\n":
                    self._handle_line(buf)
                    buf = ""
                elif not self._prompted and "paste code" in buf.lower():
                    self._prompted = True
                    self._emit("code")
        except (OSError, ValueError, AttributeError):
            pass
        if buf.strip():
            self._handle_line(buf)
        try:
            rc = proc.wait()
        except Exception:
            rc = -1
        if self._timer:
            self._timer.cancel()
        for stream in (proc.stdout, proc.stdin):
            try:
                stream.close()
            except (OSError, ValueError, AttributeError):
                pass
        if self._cancelled:
            self._emit("closed")
            return
        if self._expired:
            self._emit("failed", "timeout")
            return
        if rc == 0:
            status = self.verify()     # a clean exit is not trusted on its own: ask `auth status`
            if status.ready:
                self._emit("done", status.code)
                return
        self._emit("failed", self._lines[-1] if self._lines else "")

    def _handle_line(self, line: str) -> None:
        text = line.strip()
        if not text:
            return
        if "paste code" in text.lower():
            # The CLI writes its answer right after the prompt: "Paste code here if prompted > Couldn't log in: ..."
            text = text.split(">", 1)[1].strip() if ">" in text else ""
            if not text:
                return
        match = self.LINK_RE.search(text)
        if match and not self.link:
            self.link = match.group(0).rstrip(".,)")
            self._emit("link", self.link)
            return
        self._lines.append(text)
        del self._lines[:-10]


# ---------------------------------------------------------------------------
# The interactive window: the user's own Claude Code session
# ---------------------------------------------------------------------------

def project_dir(config: dict | None = None) -> str:
    """The UE project folder to start Claude Code in: the .uproject itself or its folder; else ''."""
    raw = str((config or {}).get("ue_project_path") or "").strip().strip('"')
    if not raw:
        return ""
    path = Path(raw)
    try:
        if path.is_file():
            return str(path.parent)
        if path.is_dir():
            return str(path)
    except OSError:
        pass
    return ""


CONSOLE_MCP_FILE = "pixie_mcp_console.json"
INTERACTIVE_HINT = ("You are running inside Pixie, a voice assistant on Windows. Work across the whole PC like a "
                    "desktop IDE agent: files, PowerShell/cmd, installed apps, windows, processes and screenshots. "
                    "The running Unreal Editor is reachable through the `pixie` MCP tools (ue_*, ue_bp_*, "
                    "execute_unreal_python): actors, levels, Blueprints, materials, input, assets, editor Python. "
                    "Every edit there is one undoable step.")


def console_mcp_path() -> Path:
    from config_loader import BASE_DIR
    return Path(BASE_DIR) / CONSOLE_MCP_FILE


def publish_console_mcp(url: str, token: str) -> str:
    """The running agent shares its MCP endpoint with interactive Claude Code windows (the dashboard's and the
    console's "Open in Claude Code"). The token lives as long as the agent; the file is removed on exit."""
    path = console_mcp_path()
    data = {"mcpServers": {"pixie": {"type": "http", "url": url, "headers": {"Authorization": f"Bearer {token}"}}}}
    try:
        path.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        return ""
    return str(path)


def remove_console_mcp() -> None:
    try:
        console_mcp_path().unlink()
    except OSError:
        pass


def interactive_command(cli: str, mcp_path: str = "", resume: str = "", model: str = "",
                        effort: str = "") -> list[str]:
    cmd = [cli]
    if mcp_path:
        cmd += ["--mcp-config", mcp_path, "--allowedTools", "mcp__pixie", "--append-system-prompt", INTERACTIVE_HINT]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["--effort", effort]
    if resume:
        cmd += ["--resume", resume]
    return cmd


def open_claude_window(config: dict | None = None, cwd: str | None = None, popen=subprocess.Popen,
                       resume: str = "", mcp_path: str | None = None) -> bool:
    """Opens the interactive Claude Code CLI in its own console window.

    It is the user's own session: their saved sign-in, their commands, their edits — to watch what a
    delegated task is doing, continue it by hand (`resume` = the task's session id) or ask Claude something
    directly. While Pixie runs, the window gets Pixie's Unreal tools too (the shared MCP config). The
    environment is scrubbed like for every child process (Pixie's secrets and, in subscription mode, API keys
    stay out).
    """
    cli = find_cli(config)
    if not cli:
        return False
    if mcp_path is None:
        candidate = console_mcp_path()
        mcp_path = str(candidate) if candidate.is_file() else ""
    folder = cwd or project_dir(config) or os.path.expanduser("~")
    try:
        popen(interactive_command(cli, mcp_path, resume,
                                  model=str((config or {}).get("claude_model") or "").strip(),
                                  effort=brain_settings.claude_effort(config)),
              cwd=folder or None, env=child_env(config),
              creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    except OSError:
        return False
    return True


# ---------------------------------------------------------------------------
# Packaging a task
# ---------------------------------------------------------------------------

SYSTEM_APPEND = """You are the heavy-lifting partner of Pixie, a voice assistant on the user's Windows PC (and a buddy for
Unreal Engine 5 developers). Pixie (a real-time voice model) handles simple requests herself and delegated THIS task
to you because it needs deep work: C++ or other programming, complex logic, debugging, refactoring, builds, Windows
automation, scripts, installing/configuring software or long multi-step operations on the PC. Work autonomously within the current permissions. Native permission requests appear in the Pixie console; continue after the user approves, and never evade a denial by using an equivalent tool. The user can watch your work live in the Pixie console and may type messages to you there:
a message from the user in the middle of the task is a correction or an extra instruction, follow it.

You work across the WHOLE Windows PC like a desktop IDE agent — not only inside the Unreal project:
- Files: read, create and edit files anywhere the user can (absolute paths like D:\\Work\\notes.txt, ~, %USERPROFILE%,
  or relative to the working folder). The engine folder and Pixie's own folder are READ-ONLY reference.
- Shell: Bash/PowerShell tools run cmd/PowerShell commands (system info, processes, services, registry, installs,
  scripts, builds). Prefer them for command-line work; write text files with the file tools, not cmd echo.
- Desktop and system tools through the `pixie` MCP server: open_app, open_url, focus_window, type_text, press_key,
  window_control (open/focus/close real programs and windows), system_info, list_processes, kill_process,
  list_windows, screenshot (returns a PNG path you can read plus its pixel mapping), clipboard. Use them to see and
  drive the desktop the way a user would (open, focus, type, press keys, close); there is no mouse tool, so do not
  try to click at coordinates. If a tool result says a system folder or destructive command is blocked, stop trying to work
  around it and tell the user it must be done by hand.
- Never destroy user data: no disk formatting, no boot/registry-HKLM changes, no deleting system folders or whole
  drives. Do not commit or push to git unless the task explicitly says so.

Unreal Engine (when the task is about the project):
- The running Unreal Editor is reachable through the `pixie` MCP tools (ue_*, execute_unreal_python, ue_bp_*): actors,
  levels, Blueprint graphs, variables, materials, input, assets, Python in the editor, compile. They are the same tools
  Pixie herself uses: prefer them over guessing; read before you edit. execute_unreal_python can do anything the
  editor's Python API can. Every edit you make there is one undoable step in the editor ("Claude task #N").
- C++ changes: keep them compiling. If you build, use the project's own engine (path in the task). If the editor is
  open, prefer Live Coding (ue_run_console "LiveCoding.Compile") or explain that the editor must be closed to build.
- If the task lists a locked zone (files/folders/assets), Pixie locked it for this task and keeps the user away
  from it: stay inside it. If a tool refuses a path outside the zone, finish what you can and explain what is left.
- {final_rule}"""

FINAL_SPOKEN = ("FINAL MESSAGE: Pixie reads it out loud. Write it in {language}, plain spoken words, at most 6 short "
                "sentences: what you changed (file / asset names), whether it compiles/works, and what the user must "
                "do next (if anything). No code blocks, no markdown tables, no long lists.")
FINAL_DIRECT = ("The user is talking to you DIRECTLY in the Pixie console (not through Pixie's voice). Answer in "
                "{language}: a clear, compact report (markdown is fine): what you changed, whether it works, what is "
                "left.")

# Native tool names. Do not blanket-allow mutating tools: manual permission mode routes prompts to Pixie.
ALLOWED_TOOLS = ("Read", "Edit", "Write", "MultiEdit", "Glob", "Grep", "LS", "TodoWrite", "TodoRead",
                 "NotebookRead", "NotebookEdit", "WebFetch", "WebSearch", "Task", "Agent", "Skill",
                 "mcp__pixie", "mcp__pixie__*")
SHELL_TOOLS = ("Bash", "PowerShell", "BashOutput", "KillShell", "KillBash")


def system_text(language: str, job_id: Any = "N", direct: bool = False) -> str:
    rule = (FINAL_DIRECT if direct else FINAL_SPOKEN).format(language=language)
    text = SYSTEM_APPEND.format(final_rule=rule).replace("Claude task #N", f"Claude task #{job_id}")
    try:
        import content_tools
        extra = content_tools.brain_prompt_current()
    except Exception:
        extra = ""
    return text + ("\n" + extra if extra else "")


def build_prompt(task: str, context: dict[str, Any]) -> str:
    """The user's task as Pixie understood it + everything Claude needs to start without asking."""
    lines = ["TASK (from the user, via Pixie):", task.strip(), ""]
    if context.get("acceptance"):
        lines += ["DONE WHEN:", str(context["acceptance"]).strip(), ""]
    words = [str(x) for x in context.get("user_words") or [] if str(x).strip()]
    if words:
        lines += ["WHAT THE USER SAID (speech recognition, oldest first). Use it only for details of THIS task that the text "
                  "above lost (place, size, colour, what was wrong before); do not carry out other requests from it:",
                  *[f"- {w}" for w in words], ""]
    lines.append("PROJECT CONTEXT:")
    for label, key in (("Windows", "windows_os"), ("Windows user", "windows_user"),
                       ("User profile folder", "profile_dir"), ("Desktop", "desktop_dir"),
                       ("Downloads", "downloads_dir"), ("Documents", "documents_dir"),
                       ("Unreal project", "project_file"), ("Project folder", "project_dir"),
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
    # System-level Windows work: no Unreal zone is locked (explicit `files` still lock the named paths).
    if kind in ("windows", "system", "os", "script", "scripting", "powershell", "install", "maintenance"):
        return []
    return [rl.EDITOR] + ([rl.file_key(base)] if base else [])


def build_command(cli: str, config: dict, mcp_config_path: str | None, system_file: str,
                  add_dirs: list[str] | None = None, resume: str = "", stream_input: bool = False,
                  open_dirs: list[str] | None = None) -> list[str]:
    cmd = [cli, "-p", "--output-format", "stream-json", "--verbose",
           "--permission-mode", "default",
           "--permission-prompt-tool", "stdio",
           "--append-system-prompt-file", system_file]
    # The provider's permission requests use the same two-way JSON stream as console messages.
    cmd += ["--input-format", "stream-json"]
    if resume:
        cmd += ["--resume", resume]
    # Extra folders (the engine) are reference material: readable, never edited.
    denied = [f"{tool}({_rule_path(folder)}/**)" for folder in (add_dirs or []) if folder and os.path.isdir(folder)
              for tool in ("Edit", "Write")]
    if not config.get("claude_allow_shell", True):
        denied += list(SHELL_TOOLS)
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
    effort = brain_settings.claude_effort(config)
    if effort:
        cmd += ["--effort", effort]
    for folder in add_dirs or []:
        if folder and os.path.isdir(folder):
            cmd += ["--add-dir", folder]
    # Extra folders Claude may also EDIT (the whole PC: the user profile and the fixed drives), so system-level
    # tasks are not confined to the project folder.
    for folder in open_dirs or []:
        if folder and os.path.isdir(folder):
            cmd += ["--add-dir", folder]
    return cmd


def system_open_dirs(config: dict | None = None) -> list[str]:
    """Folders the heavy agent may work in outside the project: the user profile and the fixed drives.

    Config `claude_system_access` (default true) turns this off for users who want the second brain confined
    to the project folder."""
    raw = (config or {}).get("claude_system_access", True)
    if raw is False:
        return []
    if isinstance(raw, str) and raw.strip().lower() in ("0", "false", "no", "off"):
        return []
    dirs: list[str] = []
    home = os.path.expanduser("~")
    if home and os.path.isdir(home):
        dirs.append(home)
    try:
        import win_system
        for drive in win_system.fixed_drives():
            if os.path.isdir(drive) and drive not in dirs:
                dirs.append(drive)
    except Exception:
        pass
    return dirs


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
        self.resolved_model = ""
        self.result: str | None = None
        self.is_error = False
        self.cost: float | None = None
        self.turns: int | None = None
        self.denials: list[str] = []
        self.last_text = ""
        self.mcp_failed: list[str] = []
        self.results = 0
        # Transcript entries for the console: (kind, text, extra) — see Job.add_event.
        self.events: list[tuple[str, str, dict]] = []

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
            self.resolved_model = str(ev.get("model") or "")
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
                    self.events.append(("assistant", self.last_text.strip(), {}))
                elif block.get("type") == "thinking" and block.get("thinking"):
                    self.events.append(("thinking", str(block["thinking"])[:6000], {}))
                elif block.get("type") == "tool_use":
                    step = _describe_tool(block.get("name", ""), block.get("input") or {})
                    try:
                        args = json.dumps(block.get("input") or {}, ensure_ascii=False)[:6000]
                    except (TypeError, ValueError):
                        args = ""
                    self.events.append(("tool", step, {"name": str(block.get("name") or ""), "args": args,
                                                      "tool_id": str(block.get("id") or "")}))
            return step
        if etype == "user":
            msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
            content = msg.get("content")
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    self.events.append(("tool_result", _block_text(block.get("content"))[:6000],
                                        {"error": bool(block.get("is_error")),
                                         "tool_id": str(block.get("tool_use_id") or "")}))
            return None
        if etype == "result":
            self.results += 1
            self.result = str(ev.get("result") or "")
            self.is_error = bool(ev.get("is_error")) or ev.get("subtype") != "success"
            if isinstance(ev.get("total_cost_usd"), (int, float)):
                self.cost = float(ev["total_cost_usd"])
            if isinstance(ev.get("num_turns"), int):
                self.turns = ev["num_turns"]
            for denial in ev.get("permission_denials") or []:
                if isinstance(denial, dict):
                    self.denials.append(str(denial.get("tool_name") or denial.get("tool") or denial))
            return "finished"
        return None


def _block_text(content: Any) -> str:
    """tool_result content: a string or a list of {type: text, text} parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(p.get("text") or "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return "" if content is None else str(content)


def user_message_line(text: str) -> str:
    """One user message for `--input-format stream-json` (newline-delimited JSON on stdin)."""
    return json.dumps({"type": "user", "parent_tool_use_id": None, "session_id": "",
                       "message": {"role": "user", "content": [{"type": "text", "text": str(text)}]}},
                      ensure_ascii=False) + "\n"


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

def _event(job, kind: str, text: str = "", **extra) -> None:
    add = getattr(job, "add_event", None)
    if callable(add):
        try:
            add(kind, text, **extra)
        except Exception:
            pass


STREAM_IDLE_CLOSE = 15.0   # seconds of silence after a result before the input stream is closed


def run_task(job, cli: str, prompt: str, config: dict, cwd: str, mcp: dict | None,
             add_dirs: list[str] | None = None, popen=subprocess.Popen, resume: str = "") -> tuple[bool, str]:
    """Runs `claude -p` for one task. mcp = {"url":..., "token":...} or None. Returns (ok, spoken summary).

    The prompt goes in as a stream-json user message and stdin stays open for native permission replies: messages the user types in the Pixie console (job.inbox) are written to Claude while it works. After
    a result, stdin is closed once nothing more is queued, and Claude exits. `resume` continues an earlier
    session (a follow-up typed in the console after the task ended).
    """
    catalog = cached_model_catalog(config, cli)
    explicit = bool(str(config.get("claude_model") or "").strip() or str(config.get("claude_reasoning") or "").strip())
    # Installed adapters use native metadata even if the UI has not refreshed yet.
    # Test/fake executables use their own popen and need no provider connection.
    if catalog is None and explicit and os.path.isfile(cli) and popen is subprocess.Popen:
        catalog = refresh_model_catalog(config, cli)
        if catalog is None:
            return False, "Could not verify Claude Code's available models and reasoning levels. Refresh the model list or choose the account default."
    invalid = validate_model_selection(config, catalog)
    if invalid:
        return False, invalid
    language = str(config.get("claude_reply_language") or "English")
    timeout = max(0.05, float(config.get("claude_timeout_min") or 60)) * 60
    # Even legacy configs disabling conversation streaming must retain the permission channel.
    stream_input = True
    with tempfile.TemporaryDirectory(prefix="pixie_claude_") as tmp:
        system_file = os.path.join(tmp, "system.md")
        with open(system_file, "w", encoding="utf-8") as f:
            f.write(system_text(language, job.id, bool(config.get("_direct"))))
        mcp_path = write_mcp_config(tmp, mcp["url"], mcp["token"]) if mcp else None
        cmd = build_command(cli, config, mcp_path, system_file, add_dirs, resume=resume, stream_input=stream_input,
                            open_dirs=system_open_dirs(config))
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
        _event(job, "system", "Claude Code" + (f" · {config.get('claude_model')}" if config.get("claude_model") else "")
               + (" · resumed session" if resume else "") + (" · Unreal tools connected" if mcp else ""))
        stderr_tail: list[str] = []
        state = {"sent": 0, "closed": False, "last_out": time.monotonic(), "awaiting": False}
        io_lock = threading.Lock()
        control_lock = threading.Lock()
        pending_controls: dict[str, threading.Event] = {}
        seen_controls: set[str] = set()
        approval_threads: list[threading.Thread] = []

        def pump_stderr():
            try:
                for err_line in proc.stderr:
                    stderr_tail.append(err_line.rstrip())
                    del stderr_tail[:-20]
            except (OSError, ValueError):
                pass

        def send(text: str) -> bool:
            with io_lock:
                if state["closed"]:
                    return False
                try:
                    proc.stdin.write(user_message_line(text) if stream_input else text)
                    proc.stdin.flush()
                    state["sent"] += 1
                    return True
                except (OSError, ValueError):
                    return False

        def control_reply(request_id: str, response: dict) -> bool:
            # Never funnel provider replies through send(), which counts user turns.
            with io_lock:
                if state["closed"] or proc.poll() is not None:
                    return False
                try:
                    proc.stdin.write(json.dumps({"type": "control_response", "response": {
                        "request_id": request_id, **response}}, ensure_ascii=False) + "\n")
                    proc.stdin.flush()
                    return True
                except (OSError, ValueError):
                    return False

        def handle_control(ev: dict) -> bool:
            etype = ev.get("type")
            if etype not in ("control_request", "control_cancel_request"):
                return False
            rid = ev.get("request_id")
            if not isinstance(rid, str) or not rid:
                return True
            with control_lock:
                if etype == "control_cancel_request":
                    cancelled = pending_controls.get(rid)
                    if cancelled:
                        cancelled.set()
                    # Even a cancel preceding its request must not be approved later.
                    seen_controls.add(rid)
                    return True
                if rid in seen_controls:
                    return True
                seen_controls.add(rid)
                cancelled = threading.Event()
                pending_controls[rid] = cancelled
            req = ev.get("request")
            if not isinstance(req, dict):
                req = {}

            def stale() -> bool:
                return (cancelled.is_set() or state["closed"] or proc.poll() is not None
                        or getattr(job, "cancel_requested", False)
                        or getattr(job, "run_number", 0) != run_number)

            def respond() -> None:
                try:
                    name, inputs = req.get("tool_name"), req.get("input")
                    if req.get("subtype") != "can_use_tool" or not isinstance(name, str) or not name or not isinstance(inputs, dict):
                        response = {"subtype": "error", "error": "Unsupported or malformed permission request"}
                    else:
                        # Show the exact requested input, never a provider-suggested blanket permission rule.
                        details = json.dumps(inputs, ensure_ascii=False, indent=2)
                        reason = req.get("decision_reason")
                        if isinstance(reason, str) and reason:
                            details += "\n\n" + reason
                        decision = None
                        if not stale():
                            try:
                                import brain_approvals
                                decision = brain_approvals.request(job, "Claude Code: " + name, details,
                                                                  options={"allow": "allow_once", "deny": "deny"},
                                                                  cancel=stale)
                            except Exception:
                                # A missing UI, timeout, invalid answer or cancellation can never grant access.
                                decision = None
                        response = {"subtype": "success", "response": (
                            {"behavior": "allow", "updatedInput": inputs} if decision == "allow" and not stale()
                            else {"behavior": "deny", "message": "Permission not granted by the user"})}
                    with control_lock:
                        if not stale():
                            control_reply(rid, response)
                finally:
                    with control_lock:
                        pending_controls.pop(rid, None)

            thread = threading.Thread(target=respond, daemon=True)
            approval_threads.append(thread)
            thread.start()
            return True

        def close_input():
            with io_lock:
                if not state["closed"]:
                    state["closed"] = True
                    try:
                        proc.stdin.close()
                    except (OSError, ValueError):
                        pass

        run_number = getattr(job, "run_number", 0)

        def feeder():
            """Writes console messages into the running session; closes the stream when Claude is idle."""
            while proc.poll() is None and not state["closed"]:
                take = getattr(job, "take_messages", None)
                queued = take() if callable(take) else []
                for index, text in enumerate(queued):
                    if not send("Message from the user (typed in the Pixie console): " + text):
                        restore = getattr(job, "requeue_messages", None)
                        if callable(restore):
                            restore(queued[index:], run_number)
                        return
                    state["awaiting"] = False
                if state["awaiting"] and time.monotonic() - state["last_out"] > STREAM_IDLE_CLOSE:
                    close_input()
                    return
                time.sleep(0.2)

        pump = threading.Thread(target=pump_stderr, daemon=True)
        pump.start()
        timed_out = threading.Event()
        killer = threading.Timer(timeout, lambda: _timeout_kill(job, proc, timed_out))
        killer.daemon = True
        killer.start()
        feeder_thread = None
        try:
            send(prompt)
            if not stream_input:
                close_input()
            else:
                feeder_thread = threading.Thread(target=feeder, daemon=True)
                feeder_thread.start()
            parser = StreamParser()
            for line in proc.stdout:
                state["last_out"] = time.monotonic()
                try:
                    native = json.loads(line)
                except (ValueError, TypeError):
                    native = None
                if isinstance(native, dict) and handle_control(native):
                    continue
                step = parser.feed(line)
                if step == "started" and parser.resolved_model:
                    job.meta["model"] = parser.resolved_model
                for kind, text, extra in parser.events:
                    _event(job, kind, text, **extra)
                parser.events.clear()
                if step and step not in ("started", "finished"):
                    job.add_progress(step)
                if step == "finished" and stream_input:
                    # A turn is over. Nothing more from the user → end the session; otherwise the feeder
                    # writes the queued messages and Claude keeps going.
                    if not getattr(job, "inbox", None) and parser.results >= state["sent"]:
                        close_input()
                    else:
                        state["awaiting"] = True
            proc.wait()
        finally:
            killer.cancel()
            killer.join(2)
            close_input()
            with control_lock:
                for cancelled in pending_controls.values():
                    cancelled.set()
            for thread in approval_threads:
                thread.join(0.5)
            if feeder_thread is not None:
                feeder_thread.join(2)
            pump.join(2)
            for stream in (proc.stdout, proc.stderr):
                try:
                    stream.close()
                except (OSError, ValueError, AttributeError):
                    pass
        spent = parser.cost
        if isinstance(spent, (int, float)) and isinstance(job.meta.get("cost_usd"), (int, float)) and resume:
            spent = float(job.meta["cost_usd"]) + float(spent)
        job.meta.update(session_id=parser.session_id or job.meta.get("session_id", ""), cost_usd=spent,
                        turns=parser.turns)
        if parser.resolved_model:
            job.meta["model"] = parser.resolved_model
        job.meta["timed_out"] = timed_out.is_set()
        if timed_out.is_set():
            return False, f"Claude did not finish in {int(timeout // 60)} minutes and was stopped. Last step: " \
                          f"{job.progress[-1] if job.progress else 'none'}."
        if job.cancel_requested:
            return False, "cancelled by the user"
        if parser.result is None or parser.results < state["sent"]:
            tail = " ".join(stderr_tail[-5:])[:400]
            return False, f"Claude Code exited (code {proc.returncode}) without a result for the latest user message. {tail}".strip()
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


def _timeout_kill(job, proc, timed_out=None) -> None:
    if getattr(job, "proc", None) is not proc or proc.poll() is not None:
        return
    if timed_out is not None:
        timed_out.set()
    else:
        job.meta["timed_out"] = True
    from job_manager import kill_tree
    kill_tree(proc)
