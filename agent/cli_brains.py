"""Codex CLI, Gemini CLI and OpenCode as second brains — the same idea as Claude Code (claude_agent.py).

Why CLIs and not APIs: the user works on their OWN subscription limits instead of paying per token.
  * Codex CLI (OpenAI): "Sign in with ChatGPT" — ChatGPT Plus / Pro / Business limits.
  * Gemini CLI (Google): "Login with Google" — a personal Google account has a free daily quota; Google AI Pro /
    Ultra subscriptions raise it.
  * OpenCode (opencode.ai): one open-source CLI that connects ANY model provider itself (ChatGPT / Claude / Google
    accounts, OpenCode Zen/Go, API keys, OpenRouter …). Its credentials live in OpenCode, Pixie only drives it.

All of them get Pixie's MCP tools (Unreal, desktop, content generation, the UE 5.9 toolsets) with a per-task token,
the same system prompt, the same locked zones and the same live transcript in the second-brain console. Pixie's own
secrets (Gemini key, OpenRouter key, licence) never reach them; in subscription mode the OpenAI / Gemini API keys
from the environment are removed too, so the CLI cannot silently switch to per-token billing.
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
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import brain_settings
import claude_agent

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CREATE_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
CLI_PROVIDERS = ("codex", "gemini", "opencode")
LABELS = {"codex": "Codex", "gemini": "Gemini CLI", "opencode": "OpenCode"}
NPM_PACKAGES = {"codex": "@openai/codex", "gemini": "@google/gemini-cli", "opencode": "@opencode/cli"}
DOCS = {"codex": "https://developers.openai.com/codex/cli", "gemini": "https://github.com/google-gemini/gemini-cli",
        "opencode": "https://opencode.ai/docs"}
_API_KEYS = {"codex": ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL"),
             "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_CLOUD_PROJECT"),
             # OpenCode connects providers through its own sign-in/keys; env keys would silently override it.
             "opencode": ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENCODE_API_KEY")}

# In-app setup (cli_setup.py): the install and the sign-in run hidden, the page shows every stage.
INSTALL_TIMEOUT_SEC = 20 * 60      # Node.js (~30 MB) + npm install
NODE_TIMEOUT_SEC = 10 * 60
LOGIN_TIMEOUT_SEC = 15 * 60
PROGRESS_STEP_SEC = 0.15           # how often the Node.js download reports its size
LOGIN_POLL_SEC = 2.0               # how often an active sign-in is confirmed from the CLI state
NODE_INDEX_URL = "https://nodejs.org/dist/index.json"
NODE_DIST_URL = "https://nodejs.org/dist"


# ================================================================================================ finding the CLI
def _home() -> Path:
    return Path(os.environ.get("USERPROFILE") or Path.home())


def _opencode_native_exes(prefix: Path) -> list[Path]:
    """The native opencode.exe npm installs under a global prefix: its `opencode.cmd` / `.ps1` files are shims."""
    cli = prefix / "node_modules" / "@opencode" / "cli"
    return [
        cli / "bin" / "opencode.exe",
        prefix / "node_modules" / "@opencode" / "cli-windows-x64" / "bin" / "opencode.exe",
        cli / "node_modules" / "@opencode" / "cli-windows-x64" / "bin" / "opencode.exe",
        cli / "node_modules" / "@opencode" / "cli-windows-x64-baseline" / "bin" / "opencode.exe",
        prefix / "node_modules" / "@opencode" / "cli-windows-x64-baseline" / "bin" / "opencode.exe",
    ]


def _opencode_native_for(found: str | None) -> str | None:
    """When PATH gives OpenCode's npm shim (`.cmd`/`.ps1`), find the real opencode.exe of the same prefix."""
    if not found:
        return None
    try:
        path = Path(found)
        if path.suffix.lower() == ".exe":
            return str(path) if path.is_file() else None
        for exe in _opencode_native_exes(path.parent):
            if exe.is_file():
                return str(exe)
    except OSError:
        pass
    return None


def _candidates(provider: str) -> list[Path]:
    home = _home()
    appdata = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    node_dir = local / "Programs" / "nodejs"          # the portable Node.js' own global bin folder
    name = provider
    if provider == "opencode":
        # The native exe comes first everywhere it may live: the npm .cmd/.ps1 files are only shims that wrap it
        # (a shim needs cmd.exe and trips over strict quoting; the exe runs directly, like every other CLI brain).
        native = [*_opencode_native_exes(node_dir), *_opencode_native_exes(appdata / "npm")]
        return [*native,
                home / ".opencode" / "bin" / "opencode.exe", home / ".opencode" / "bin" / "opencode",
                local / "Microsoft" / "WinGet" / "Links" / "opencode.exe",
                home / ".local" / "bin" / "opencode.exe", home / ".local" / "bin" / "opencode",
                local / "Programs" / "opencode" / "opencode.exe", home / "scoop" / "shims" / "opencode.exe",
                node_dir / "opencode.exe", appdata / "npm" / "opencode.exe",
                # shims last: only when no native executable exists anywhere on the PC
                node_dir / "opencode.cmd", appdata / "npm" / "opencode.cmd"]
    return [appdata / "npm" / f"{name}.cmd", appdata / "npm" / f"{name}.exe",
            node_dir / f"{name}.cmd", node_dir / f"{name}.exe",
            local / "Microsoft" / "WinGet" / "Links" / f"{name}.exe", home / ".local" / "bin" / f"{name}.exe",
            local / "Programs" / name / f"{name}.exe", home / "scoop" / "shims" / f"{name}.exe"]


def find_cli(provider: str, config: dict | None = None) -> str | None:
    custom = str((config or {}).get(f"{provider}_cli_path") or "").strip().strip('"')
    if custom and Path(custom).is_file():
        return custom
    found = shutil.which(provider)
    if provider == "opencode":
        native = _opencode_native_for(found)
        if native:
            return native
    elif found:
        return found
    for path in _candidates(provider):
        try:
            if path.is_file():
                return str(path)
        except OSError:
            pass
    return found if provider == "opencode" else None


def _npm_in_dir(folder: Path) -> str:
    """npm.cmd / npm.exe inside an unpacked Node.js folder ('' when there is none)."""
    for name in ("npm.cmd", "npm.exe"):
        try:
            path = folder / name
            if path.is_file():
                return str(path)
        except OSError:
            pass
    return ""


def find_npm() -> str | None:
    found = shutil.which("npm")
    if found:
        return found
    local = Path(os.environ.get("LOCALAPPDATA") or _home() / "AppData" / "Local")
    portable = _npm_in_dir(local / "Programs" / "nodejs")
    if portable:
        return portable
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


# ---- OpenCode's own sign-in state ----------------------------------------------------------------------------
# opencode-ai (v1) keeps provider connections in ~/.local/share/opencode/auth.json ({provider: {type: api|oauth, …}});
# @opencode/cli (v2) keeps them in its database, so the CLI itself is asked (`opencode auth list --format json`).
def opencode_data_dir() -> Path:
    """OpenCode's data folder: $XDG_DATA_HOME/opencode or ~/.local/share/opencode (xdg-basedir falls back the same way)."""
    raw = str(os.environ.get("XDG_DATA_HOME") or "").strip()
    base = Path(raw) if raw else _home() / ".local" / "share"
    return base / "opencode"


def opencode_auth_path() -> Path:
    return opencode_data_dir() / "auth.json"


def opencode_login_state() -> tuple[bool, str]:
    """(signed_in, method) from OpenCode's auth.json: an account/OAuth connection first, else an API key."""
    raw = str(os.environ.get("OPENCODE_AUTH_CONTENT") or "").strip()
    data: Any = None
    if raw:
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
    if data is None:
        try:
            data = json.loads(opencode_auth_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False, ""
    if not isinstance(data, dict):
        return False, ""
    entries = [v for v in data.values() if isinstance(v, dict)]
    if any(str(v.get("type") or "").lower() in ("oauth", "wellknown") for v in entries):
        return True, "account"
    if any(str(v.get("type") or "").lower() == "api" and v.get("key") for v in entries):
        return True, "api_key"
    return False, ""


def parse_opencode_auth_list(rc: int, text: str) -> tuple[bool, str]:
    """`opencode auth list [--format json]` (v2): a JSON list of integrations with their connections."""
    if rc != 0:
        return False, ""
    raw = str(text or "")
    low = raw.lower()
    start, end = raw.find("["), raw.rfind("]")
    if start != -1 and end > start:
        try:
            data = json.loads(raw[start:end + 1])
        except ValueError:
            data = None
        if isinstance(data, list):
            if any(isinstance(item, dict) and item.get("connections") for item in data):
                return True, "account"
            return False, ""
    if "no authenticated integrations" in low or "no credentials" in low or "0 credentials" in low:
        return False, ""
    for line in raw.splitlines():
        row = line.strip().strip("│●* ")
        if not row or row.startswith(("┌", "└", "─")) or "credentials" in row.lower():
            continue
        if " api" in row.lower() or " oauth" in row.lower() or len(row.split()) >= 2:
            return True, "account"
    return False, ""


def parse_opencode_account(text: str) -> str:
    """The signed-in account label from `opencode auth list --format json` ('' when there is none)."""
    raw = str(text or "")
    start, end = raw.find("["), raw.rfind("]")
    if start == -1 or end <= start:
        return ""
    try:
        data = json.loads(raw[start:end + 1])
    except ValueError:
        return ""
    if not isinstance(data, list):
        return ""
    ordered = sorted(data, key=lambda item: 0 if isinstance(item, dict)
                     and item.get("id") == OPENCODE_LOGIN_TARGET else 1)
    for item in ordered:
        if not isinstance(item, dict):
            continue
        for conn in item.get("connections") or []:
            if isinstance(conn, dict) and conn.get("type") == "credential":
                label = str(conn.get("label") or "").strip()
                if label:
                    return label[:80]
    return ""


def parse_opencode_credentials(text: str) -> list[str]:
    """Identifiers of the stored OpenCode credentials from `opencode auth list --format json` (stable, sorted)."""
    raw = str(text or "")
    start, end = raw.find("["), raw.rfind("]")
    if start == -1 or end <= start:
        return []
    try:
        data = json.loads(raw[start:end + 1])
    except ValueError:
        return []
    if not isinstance(data, list):
        return []
    out: list[str] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        integration = str(item.get("id") or "")
        for conn in item.get("connections") or []:
            if isinstance(conn, dict) and conn.get("type") == "credential":
                ident = str(conn.get("id") or conn.get("label") or "").strip()
                if ident:
                    out.append(f"{integration}:{ident}")
    return sorted(out)


def opencode_account_fingerprint(cli: str, config: dict | None = None,
                                 runner: Callable[[list[str], dict, float], tuple[int, str]] | None = None) -> str:
    """A snapshot of the connected OpenCode credentials: re-signing in adds/replaces one, so it changes."""
    if not cli:
        return ""
    rc, text = (runner or claude_agent._run_quick)([cli, "auth", "list", "--format", "json"],
                                                    child_env("opencode", config or {}, None), 25.0)
    if rc != 0:
        return ""
    return "|".join(parse_opencode_credentials(text))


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
    elif provider == "opencode":
        text = ""
        account = ""
        logged, method = opencode_login_state()
        if not logged:
            # v2 keeps credentials in its database: ask the CLI (auth.json covered only v1).
            rc, text = (runner or claude_agent._run_quick)([cli, "auth", "list", "--format", "json"],
                                                           child_env(provider, cfg), 25.0)
            logged, method = parse_opencode_auth_list(rc, text)
            account = parse_opencode_account(text)
        subscription = method != "api_key"
    else:
        text = ""
        logged, method = gemini_login_state()
        subscription = method == "google"
    if not logged:
        code = "not_logged_in"
    else:
        code = "ready" if subscription else "api_billing"
    # OpenCode's detail is the connected account (shown on the settings page next to "Change account").
    detail = account if provider == "opencode" else text.strip()[:300]
    status = CliStatus(code, cli, method, detail, provider, model=model)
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
        if isinstance(cmd, (list, tuple)) and len(cmd) >= 3 and str(cmd[0]).lower().endswith("cmd.exe"):
            # Popen would quote this whole script argument and escape its own quotes as \" — cmd.exe does not
            # understand that (`\"C:\...\opencode.cmd\"` is not recognized). The script already quotes its paths
            # for cmd itself, so the command line goes to cmd.exe as is.
            cmd = f"{cmd[0]} {cmd[1]} {cmd[2]}"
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
    if provider == "opencode":
        # OpenCode connects the model providers itself: the user picks ChatGPT / Claude / Google / a key in this window.
        return ["cmd.exe", "/k", f'echo Pick a provider (ChatGPT, Claude, Google, OpenCode or an API key) and finish the '
                                 f'sign-in here. & "{cli}" auth login']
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


# ================================================================================================ in-app install (no console)
@dataclass
class CliInstallState:
    ok: bool = False
    cli: str = ""
    code: str = ""            # "" | network | install | node | timeout | cancelled | start | notfound
    detail: str = ""


class _InstallError(Exception):
    """A failed stage with a short code the page translates in the UI language."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code
        self.detail = detail


class _InstallCancelled(Exception):
    pass


def node_install_dir() -> Path:
    """The user's own Node.js folder (no administrator rights needed: nothing goes to Program Files)."""
    local = Path(os.environ.get("LOCALAPPDATA") or _home() / "AppData" / "Local")
    return local / "Programs" / "nodejs"


def node_arch() -> str:
    return "arm64" if str(os.environ.get("PROCESSOR_ARCHITECTURE") or "").lower() == "arm64" else "x64"


def node_lts(timeout: float = 30.0) -> str:
    """The newest Node.js LTS version from the official dist index."""
    req = urllib.request.Request(NODE_INDEX_URL, headers={"User-Agent": "Pixie"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception as exc:
        raise _InstallError("network", str(exc)[:200]) from exc
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and item.get("lts"):
                return str(item.get("version") or "").lstrip("v")
        if data and isinstance(data[0], dict):
            return str(data[0].get("version") or "").lstrip("v")
    return ""


def download_to_file(url: str, dest: str, on_progress: Callable[[int, int], None],
                     cancel: threading.Event | None = None, deadline: float | None = None) -> None:
    """Downloads url into dest, reporting (done, total) bytes; raises _InstallCancelled / _InstallError."""
    req = urllib.request.Request(url, headers={"User-Agent": "Pixie"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            done, last = 0, 0.0
            while True:
                if cancel is not None and cancel.is_set():
                    raise _InstallCancelled()
                if deadline is not None and time.monotonic() > deadline:
                    raise _InstallError("timeout", "download timed out")
                chunk = resp.read(262144)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                now = time.monotonic()
                if now - last >= PROGRESS_STEP_SEC:
                    last = now
                    on_progress(done, total)
            on_progress(done, total)
    except (_InstallCancelled, _InstallError):
        raise
    except Exception as exc:
        raise _InstallError("network", str(exc)[:200]) from exc


def install_node(on_event: Callable[[str, str], None] | None = None, cancel: threading.Event | None = None,
                 deadline: float | None = None) -> str:
    """Downloads the official portable Node.js zip into the user's folder and returns its npm path."""
    emit = on_event or (lambda _stage, _detail="": None)
    version = node_lts()
    if not version:
        raise _InstallError("network", "no Node.js release found")
    name = f"node-v{version}-win-{node_arch()}.zip"
    url = f"{NODE_DIST_URL}/v{version}/{name}"
    emit("downloading_node", version)
    tmp = tempfile.mkdtemp(prefix="pixie_node_")
    try:
        archive = os.path.join(tmp, name)
        download_to_file(url, archive, lambda done, total: emit("node_progress", f"{done}|{total}"),
                         cancel=cancel, deadline=deadline)
        if cancel is not None and cancel.is_set():
            raise _InstallCancelled()
        emit("extracting_node")
        try:
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(tmp)
            roots = [p for p in Path(tmp).iterdir() if p.is_dir()]
            src = roots[0] if len(roots) == 1 else Path(tmp)
            dest = node_install_dir()
            dest.mkdir(parents=True, exist_ok=True)
            for item in list(src.iterdir()):
                target = dest / item.name
                if target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
                elif target.exists():
                    target.unlink()
                shutil.move(str(item), str(target))
        except Exception as exc:
            raise _InstallError("node", str(exc)[:200]) from exc
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    npm = _npm_in_dir(node_install_dir())
    if not npm:
        raise _InstallError("node", "npm.cmd not found after unpacking Node.js")
    emit("node_done", npm)
    return npm


def _looks_network_error(text: str) -> bool:
    low = (text or "").lower()
    return any(w in low for w in ("enotfound", "eai_again", "etimedout", "econnrefused", "econnreset",
                                  "network", "fetch failed", "getaddrinfo", "certificate", "proxy"))


def install_cli(provider: str, config: dict | None = None, on_event: Callable[[str, str], None] | None = None,
                cancel: threading.Event | None = None, timeout: float = INSTALL_TIMEOUT_SEC,
                popen=subprocess.Popen) -> CliInstallState:
    """Installs Codex / Gemini CLI in a hidden process and reports every stage to the setup page.

    on_event(stage, detail): checking | downloading_node (version) | node_progress ("done|total") |
    extracting_node | installing (package) | done (cli path) | error (code).
    When npm is missing the official portable Node.js is downloaded into the user's folder first:
    no download page opens and no administrator rights are needed.
    """
    def emit(stage: str, detail: str = "") -> None:
        if on_event:
            try:
                on_event(stage, detail)
            except Exception:
                pass

    deadline = time.monotonic() + max(1.0, timeout)
    emit("checking")
    existing = find_cli(provider, config)
    if existing:
        forget_status()
        emit("done", existing)
        return CliInstallState(True, existing)
    npm = find_npm()
    if not npm:
        try:
            npm = install_node(emit, cancel, deadline)
        except _InstallCancelled:
            return CliInstallState(code="cancelled")
        except _InstallError as exc:
            emit("error", exc.code)
            return CliInstallState(code=exc.code, detail=exc.detail)
    if cancel is not None and cancel.is_set():
        return CliInstallState(code="cancelled")
    emit("installing", NPM_PACKAGES[provider])
    env = claude_agent.scrub_env()
    node_dir = str(Path(npm).parent)
    env["PATH"] = node_dir + os.pathsep + str(env.get("PATH") or os.environ.get("PATH") or "")
    try:
        proc = popen([npm, "install", "-g", NPM_PACKAGES[provider], "--no-audit", "--no-fund"],
                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                     encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW, env=env)
    except OSError as exc:
        emit("error", "start")
        return CliInstallState(code="start", detail=str(exc)[:200])
    flags = {"timeout": False, "cancel": False}
    finished = threading.Event()

    def stop(flag: str = "") -> None:
        if flag:
            flags[flag] = True
        claude_agent._kill(proc)

    timer = threading.Timer(max(1.0, deadline - time.monotonic()), stop, kwargs={"flag": "timeout"})
    timer.daemon = True
    timer.start()
    if cancel is not None:
        def watch() -> None:
            while not finished.is_set() and not cancel.is_set():
                time.sleep(0.2)
            if cancel.is_set() and not finished.is_set():
                stop("cancel")
        threading.Thread(target=watch, daemon=True).start()
    logs: list[str] = []
    try:
        for line in proc.stdout:
            text = line.strip()
            if text:
                logs.append(text[:200])
                del logs[:-5]
        proc.wait()
    finally:
        finished.set()
        timer.cancel()
        try:
            proc.stdout.close()
        except (OSError, ValueError, AttributeError):
            pass
    if flags["cancel"]:
        return CliInstallState(code="cancelled")
    if flags["timeout"]:
        emit("error", "timeout")
        return CliInstallState(code="timeout")
    cli = find_cli(provider, config)
    if proc.returncode != 0 or not cli:
        tail = " ".join(logs[-3:])[:300]
        if proc.returncode == 0:
            code = "notfound"
        else:
            code = "network" if _looks_network_error(tail) else "install"
        emit("error", code)
        return CliInstallState(code=code, detail=tail)
    forget_status()
    emit("done", cli)
    return CliInstallState(True, cli)


# ================================================================================================ in-app sign-in (no console)
def prepare_gemini_login_settings() -> None:
    """Selects 'Sign in with Google' in ~/.gemini/settings.json so the CLI goes straight to the browser flow."""
    gdir = _home() / ".gemini"
    try:
        gdir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    path = gdir / "settings.json"
    data: dict[str, Any] = {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    except (OSError, ValueError):
        pass
    sec = data.get("security") if isinstance(data.get("security"), dict) else {}
    auth = sec.get("auth") if isinstance(sec.get("auth"), dict) else {}
    if auth.get("selectedType") == "oauth-personal" and data:
        return
    auth["selectedType"] = "oauth-personal"
    sec["auth"] = auth
    data["security"] = sec
    try:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


class CliLoginSession:
    """`codex login` / `gemini` driven from the Pixie window instead of a console.

    on_event(kind, text) is called from a worker thread with:
      kind "link"        — the sign-in URL to show (the browser opens it too)
      kind "code"        — Gemini is waiting for the code from the browser page (the window shows the field)
      kind "code_failed" — Gemini did not accept the code (it retries with a new link)
      kind "done"        — the sign-in is confirmed by the CLI state; text is its code
      kind "failed"      — the sign-in did not succeed ("timeout" / "start" / the CLI's message)
      kind "closed"      — the session was cancelled from the window
    """

    LINK_RE = re.compile(r"https?://[^\s\"'<>]+")
    ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*(?:\x07|\x1b\\)")

    def __init__(self, provider: str, cli: str, config: dict | None = None,
                 on_event: Callable[[str, str], None] | None = None, popen=subprocess.Popen,
                 verify: Callable[[], CliStatus] | None = None, timeout: float = LOGIN_TIMEOUT_SEC,
                 poll_interval: float = LOGIN_POLL_SEC) -> None:
        self.provider = provider if provider in CLI_PROVIDERS else "codex"
        self.cli = cli
        self.config = config or {}
        self.on_event = on_event
        self.verify = verify or (lambda: check_status(self.provider, self.config, use_cache=False))
        self._popen = popen
        self._timeout = timeout
        self._poll_interval = poll_interval
        self._proc = None
        self._timer: threading.Timer | None = None
        self._finished = False
        self._cancelled = False
        self._expired = False
        self._prompted = False
        self._confirming = False
        self._lines: list[str] = []
        self._stop = threading.Event()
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
        env_extra = {"COLUMNS": "1000"}
        if self.provider == "gemini":
            prepare_gemini_login_settings()
            env_extra["NO_BROWSER"] = "true"      # the CLI prints the link and asks for the code (no console needed)
            cmd = [self.cli]
            stdin = subprocess.PIPE
        else:
            cmd = [self.cli, "login"]
            stdin = subprocess.DEVNULL
        env = child_env(self.provider, self.config, env_extra)
        try:
            self._proc = self._popen(cmd, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW, env=env)
        except OSError:
            self._emit("failed", "start")
            return False
        threading.Thread(target=self._reader, daemon=True).start()
        threading.Thread(target=self._poller, daemon=True).start()
        self._timer = threading.Timer(self._timeout, self._expire)
        self._timer.daemon = True
        self._timer.start()
        return True

    def submit_code(self, code: str) -> bool:
        """Sends the code from the browser page to Gemini that is waiting at its prompt."""
        text = "".join((code or "").split())
        if self.provider != "gemini" or not text or not self.running or self._proc.stdin is None:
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
        self._stop.set()
        self._kill_proc()

    def _expire(self) -> None:
        if not self.running:
            return
        self._expired = True
        self._kill_proc()

    def _kill_proc(self) -> None:
        claude_agent._kill(self._proc)

    def _emit(self, kind: str, text: str = "") -> None:
        if self.on_event:
            try:
                self.on_event(kind, text)
            except Exception:
                pass


    def _finish_done(self, code: str) -> None:
        if self._finished:
            return
        self._finished = True
        self._stop.set()
        if self._timer:
            self._timer.cancel()
        self._emit("done", code or "ready")
        self._kill_proc()

    def _poller(self) -> None:
        """Confirms the sign-in from the CLI's own state (Codex credential cache / Gemini oauth_creds.json)."""
        while not self._finished:
            if self._stop.wait(self._poll_interval):
                return
            if self._finished or self._cancelled or self._expired:
                return
            try:
                status = self.verify()
            except Exception:
                status = None
            if status is not None and status.ready:
                self._finish_done(status.code)
                return

    def _confirm_done(self) -> None:
        """Gemini prints 'Authentication succeeded' before the credentials file lands: verify, then finish."""
        if self._confirming or self._finished:
            return
        self._confirming = True

        def work() -> None:
            for _ in range(20):
                if self._finished or self._cancelled:
                    return
                try:
                    status = self.verify()
                except Exception:
                    status = None
                if status is not None and status.ready:
                    self._finish_done(status.code)
                    return
                time.sleep(0.4)
            self._finish_done("ready")

        threading.Thread(target=work, daemon=True).start()

    def _clean(self, text: str) -> str:
        return self.ANSI_RE.sub("", text).replace("\r", "")

    def _find_link(self, text: str) -> None:
        """A complete line is scanned: a growing partial buffer would emit every prefix of the URL."""
        for match in self.LINK_RE.finditer(text):
            url = match.group(0).rstrip(".,);]")
            if not url or "localhost" in url.lower() or "127.0.0.1" in url:
                continue
            if url != self.link:
                self.link = url
                self._emit("link", url)
            return

    def _scan(self, cleaned: str) -> None:
        """Partial-buffer scan: Gemini's code prompt has no line break after it."""
        if self._finished or self.provider != "gemini":
            return
        low = cleaned.lower()
        if "authorization code" in low and not self._prompted:
            self._prompted = True
            self._emit("code")
        if "authentication succeeded" in low:
            self._confirm_done()

    def _handle_line(self, cleaned: str) -> None:
        self._find_link(cleaned)
        text = cleaned.strip()
        if not text:
            return
        low = text.lower()
        if self.provider == "gemini" and "failed to authenticate with authorization code" in low:
            self._prompted = False
            self.link = ""
            self._emit("code_failed", text[:200])
        elif self.provider == "gemini" and "failed to authenticate with user code" in low:
            self._emit("failed", text[:200])
        self._lines.append(text)
        del self._lines[:-10]

    def _reader(self) -> None:
        proc = self._proc
        buf = ""
        try:
            while True:
                char = proc.stdout.read(1)      # char by char: the Gemini code prompt has no line break
                if not char:
                    break
                buf += char
                cleaned = self._clean(buf)
                self._scan(cleaned)
                if char == "\n":
                    self._handle_line(cleaned)
                    buf = ""
        except (OSError, ValueError, AttributeError):
            pass
        if buf.strip():
            cleaned = self._clean(buf)
            self._scan(cleaned)
            self._handle_line(cleaned)
        if self._finished:
            self._close_streams(proc)
            return
        try:
            rc = proc.wait()
        except Exception:
            rc = -1
        if self._timer:
            self._timer.cancel()
        self._stop.set()
        self._close_streams(proc)
        if self._cancelled:
            self._emit("closed")
            return
        if self._expired:
            self._emit("failed", "timeout")
            return
        try:
            status = self.verify()
        except Exception:
            status = None
        if status is not None and status.ready:
            self._finish_done(status.code)
            return
        self._emit("failed", self._lines[-1] if self._lines else f"exit {rc}")

    @staticmethod
    def _close_streams(proc) -> None:
        for stream in (getattr(proc, "stdout", None), getattr(proc, "stdin", None)):
            try:
                stream.close()
            except (OSError, ValueError, AttributeError):
                pass


# ================================================================================================ OpenCode sign-in (hidden, in-window)
OPENCODE_LOGIN_TARGET = "opencode"          # OpenCode's own account/integration (device flow: link + code on the page)
_opencode_methods_cache: dict[tuple[str, str], list[str]] = {}
_METHOD_PREFERENCE = ("device", "browser", "oauth", "headless", "token")


def opencode_login_command(cli: str, target: str = OPENCODE_LOGIN_TARGET, method: str = "") -> list[str]:
    """`opencode auth login`: a target and a method make it run without an interactive terminal."""
    cmd = [cli, "auth", "login"]
    if target:
        cmd.append(target)
    if method:
        cmd += ["--method", method]
    return cmd


def parse_opencode_methods(rc: int, text: str) -> list[str]:
    """The available login methods from `opencode auth login <target> --method <unknown>`:
    '… Authentication method not found: x. Available: device, key' (the CLI itself lists them)."""
    clean = CliLoginSession.ANSI_RE.sub("", str(text or ""))
    match = re.search(r"Available:\s*([^\r\n]+)", clean, re.IGNORECASE)
    if not match:
        return []
    methods = [m.strip().strip(".,") for m in re.split(r"[,;]", match.group(1)) if m.strip()]
    return [m for m in methods if re.fullmatch(r"[A-Za-z0-9._-]+", m)]


def choose_opencode_method(methods: list[str]) -> str:
    """A headless-friendly method: one that gives a browser link (device / browser / OAuth) over a key form."""
    cleaned = [str(m).strip() for m in (methods or []) if str(m).strip()]
    if not cleaned:
        return ""
    for wanted in _METHOD_PREFERENCE:
        for method in cleaned:
            low = method.lower()
            if low == wanted or (wanted != "device" and wanted in low):
                return method
    return cleaned[0]


def discover_opencode_methods(cli: str, target: str = OPENCODE_LOGIN_TARGET,
                              runner: Callable[[list[str], dict, float], tuple[int, str]] | None = None,
                              timeout: float = 25.0) -> list[str]:
    """Asks the CLI which login methods this integration has (cached; a failed probe returns [])."""
    key = (str(cli or ""), str(target or ""))
    cached = _opencode_methods_cache.get(key)
    if cached is not None:
        return list(cached)
    rc, text = (runner or claude_agent._run_quick)(opencode_login_command(cli, target, "pixie-probe"),
                                                    claude_agent.scrub_env(), timeout)
    methods = parse_opencode_methods(rc, text)
    if methods:
        _opencode_methods_cache[key] = methods
    return methods


class OpencodeLoginSession:
    """`opencode auth login` driven from the Pixie window, hidden — the same flow as Claude's / Gemini's sign-in.

    In a pipe the CLI needs a target and a method; it then prints the official sign-in link (OpenCode's device
    page or a provider's OAuth page) and waits for the browser, no console needed. on_event(kind, text):
      "link"        — the sign-in URL to show (the browser page opens from the window)
      "device_code" — the code the page asks for (device flow prints "Enter code: XXXX")
      "code"        — the CLI waits for a code pasted into stdin (a paste-the-redirect flow)
      "code_failed" — the CLI did not accept the code and asks again
      "done"        — the CLI state confirms the sign-in (`opencode auth list`); text is its code
      "failed"      — "timeout" / "start" or the CLI's own message
      "closed"      — the session was cancelled from the window
    """

    LINK_RE = re.compile(r"https?://[^\s\"'<>]+")
    ANSI_RE = CliLoginSession.ANSI_RE
    DEVICE_RE = re.compile(r"(?i)(?:enter\s+code|user[_-]?code)\s*[:=]\s*([A-Za-z0-9][A-Za-z0-9-]{3,})")
    CODE_PROMPTS = ("paste code", "paste the url", "authorization code", "authorisation code",
                    "enter the code from", "paste the authorization")

    def __init__(self, provider: str, cli: str, config: dict | None = None,
                 on_event: Callable[[str, str], None] | None = None, popen=subprocess.Popen,
                 verify: Callable[[], CliStatus] | None = None, timeout: float = LOGIN_TIMEOUT_SEC,
                 poll_interval: float = LOGIN_POLL_SEC, target: str = OPENCODE_LOGIN_TARGET,
                 method: str = "", re_signin: bool = False) -> None:
        self.provider = provider if provider in CLI_PROVIDERS else "opencode"
        self.cli = cli
        self.config = config or {}
        self.on_event = on_event
        self.verify = verify or (lambda: check_status(self.provider, self.config, use_cache=False))
        self._popen = popen
        self._timeout = timeout
        self._poll_interval = poll_interval
        self.target = target
        self.method = method
        self._re_signin = bool(re_signin)   # an account is already connected: wait until it really changes
        self._baseline = ""
        self._saw_success = False
        self._proc = None
        self._started = False
        self._timer: threading.Timer | None = None
        self._finished = False
        self._cancelled = False
        self._expired = False
        self._prompted = False
        self._stop = threading.Event()
        self._lines: list[str] = []
        self._errors: list[str] = []
        self.link = ""
        self.device_code = ""

    @property
    def running(self) -> bool:
        try:
            return self._proc is not None and self._proc.poll() is None
        except Exception:
            return False

    def start(self) -> bool:
        """Starts the CLI in a worker thread: the method probe and the hidden process never block the window."""
        if self._started:
            return True
        self._started = True
        self._timer = threading.Timer(self._timeout, self._expire)
        self._timer.daemon = True
        self._timer.start()
        threading.Thread(target=self._launch, name="pixie-opencode-login-start", daemon=True).start()
        return True

    def _launch(self) -> None:
        if self._cancelled or self._finished:
            return
        if self._re_signin and not self._baseline:
            # Snapshot the current account BEFORE the CLI starts: while this snapshot stays the same the old
            # connection would answer "ready" at once and end the new sign-in before it began.
            try:
                self._baseline = opencode_account_fingerprint(self.cli, self.config)
            except Exception:
                self._baseline = ""
        method = self.method
        if not method:
            try:
                methods = discover_opencode_methods(self.cli, self.target)
            except Exception:
                methods = []
            method = choose_opencode_method(methods) or "device"
        if self._cancelled or self._finished:
            return
        cmd = opencode_login_command(self.cli, self.target, method)
        env = child_env(self.provider, self.config, {"COLUMNS": "1000"})
        try:
            self._proc = self._popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, encoding="utf-8", errors="replace",
                                     creationflags=CREATE_NO_WINDOW, env=env)
        except OSError:
            if self._timer:
                self._timer.cancel()
            self._finished = True
            self._emit("failed", "start")
            return
        threading.Thread(target=self._poller, daemon=True).start()
        self._reader()

    def submit_code(self, code: str) -> bool:
        """Sends a code pasted into the window to the CLI that is waiting at its stdin prompt."""
        text = "".join((code or "").split())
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
        self._stop.set()
        if self._timer:
            self._timer.cancel()
        claude_agent._kill(self._proc)

    def _expire(self) -> None:
        if self._finished:
            return
        if self._proc is None and not self._cancelled:
            self._finished = True          # never even started: the probe timed out
            self._emit("failed", "timeout")
            return
        if not self.running:
            return
        self._expired = True
        claude_agent._kill(self._proc)

    def _emit(self, kind: str, text: str = "") -> None:
        if self.on_event:
            try:
                self.on_event(kind, text)
            except Exception:
                pass

    def _finish_done(self, code: str) -> None:
        if self._finished:
            return
        self._finished = True
        self._stop.set()
        if self._timer:
            self._timer.cancel()
        forget_opencode_models()        # the signed-in account may expose other providers / models
        self._emit("done", code or "ready")
        claude_agent._kill(self._proc)

    def _account_changed(self) -> bool:
        """True when a re-sign-in really brought new credentials (the old account is no longer the only one)."""
        if not self._re_signin or not self._baseline:
            return True
        try:
            now = opencode_account_fingerprint(self.cli, self.config)
        except Exception:
            now = ""
        return bool(now) and now != self._baseline

    def _confirmed_status(self) -> CliStatus | None:
        try:
            status = self.verify()
        except Exception:
            status = None
        if status is None or not status.ready:
            return None
        if not self._account_changed():
            return None         # "ready" is still the account the user asked to replace
        return status

    def _poller(self) -> None:
        """Confirms the sign-in from OpenCode's state (`opencode auth list`) while the CLI waits for the browser."""
        while not self._finished:
            if self._stop.wait(self._poll_interval):
                return
            if self._finished or self._cancelled or self._expired:
                return
            status = self._confirmed_status()
            if status is not None:
                self._finish_done(status.code)
                return

    def _clean(self, text: str) -> str:
        return self.ANSI_RE.sub("", text).replace("\r", "")

    def _scan(self, cleaned: str) -> None:
        """Partial-buffer scan: a code prompt may have no line break after it (clack text prompt)."""
        if self._finished or self._prompted:
            return
        low = cleaned.lower()
        if "enter code:" in low or "enter code =" in low:
            return          # device flow: the CLI SHOWS a code for the page, it does not read one
        if any(prompt in low for prompt in self.CODE_PROMPTS):
            self._prompted = True
            self._emit("code")

    def _find_link(self, text: str) -> None:
        if self.link:
            return
        for match in self.LINK_RE.finditer(text):
            url = match.group(0).rstrip(".,);]")
            if not url or "localhost" in url.lower() or "127.0.0.1" in url:
                continue
            self.link = url
            self._emit("link", url)
            return

    def _find_device_code(self, text: str) -> None:
        if self.device_code:
            return
        match = self.DEVICE_RE.search(text)
        if not match:
            return
        code = match.group(1).rstrip(".,);]")
        if code:
            self.device_code = code
            self._emit("device_code", code)

    @staticmethod
    def _message(body: str) -> str:
        """Strips clack's glyph prefix ('x  ', '•  ', 'T  ', 'o  ', '—  ') and the box bars."""
        text = re.sub(r"^[^\w]+", "", body).strip()                 # •, x, —, |, └ …
        text = re.sub(r"^[Toxi]\s{2,}", "", text).strip()           # clack's one-letter step glyphs
        return text

    def _handle_line(self, line: str) -> None:
        raw = line.strip()
        if not raw:
            return
        is_error = bool(re.match(r"^x\s", raw))
        text = self._message(raw)
        if not text:
            return
        self._find_link(text)
        self._find_device_code(text)
        low = text.lower()
        if "failed to authenticate" in low or "not accepted" in low or "invalid code" in low:
            self._prompted = False
            self._emit("code_failed", text[:200])
            return
        if low.startswith("http"):
            return
        if "connected to" in low:
            self._saw_success = True       # clack's `log.success("Connected to …")` after a completed sign-in
        if is_error:
            self._errors.append(text[:300])
        self._lines.append(text[:300])
        del self._lines[:-10]
        del self._errors[:-5]

    def _last_error(self, rc: int) -> str:
        if self._errors:
            return self._errors[-1]
        if self._lines:
            return self._lines[-1]
        return f"exit {rc}"

    def _reader(self) -> None:
        proc = self._proc
        buf = ""
        try:
            while True:
                char = proc.stdout.read(1)      # char by char: a prompt may have no line break after it
                if not char:
                    break
                buf += char
                cleaned = self._clean(buf)
                self._scan(cleaned)
                if char == "\n":
                    self._handle_line(cleaned)
                    buf = ""
        except (OSError, ValueError, AttributeError):
            pass
        if buf.strip():
            cleaned = self._clean(buf)
            self._scan(cleaned)
            self._handle_line(cleaned)
        if self._finished:                  # the poller already confirmed the sign-in and stopped the CLI
            self._close_streams(proc)
            return
        try:
            rc = proc.wait()
        except Exception:
            rc = -1
        if self._timer:
            self._timer.cancel()
        self._stop.set()
        self._close_streams(proc)
        if self._cancelled:
            self._emit("closed")
            return
        if self._expired:
            self._emit("failed", "timeout")
            return
        status = self._confirmed_status()   # a clean exit is not trusted on its own: ask `opencode auth list`
        if status is None and rc == 0 and self._re_signin and self._saw_success:
            # The CLI itself reported a new sign-in (a fresh credential for the very same label may leave the
            # fingerprint equal): accept it once the CLI state says the integration is ready.
            try:
                status = self.verify()
            except Exception:
                status = None
            if status is not None and not status.ready:
                status = None
        if status is not None and status.ready:
            self._finish_done(status.code)
            return
        self._finished = True
        self._emit("failed", self._last_error(rc))

    @staticmethod
    def _close_streams(proc) -> None:
        for stream in (getattr(proc, "stdout", None), getattr(proc, "stdin", None)):
            try:
                stream.close()
            except (OSError, ValueError, AttributeError):
                pass


# ================================================================================================ OpenCode model catalog
OPENCODE_MODELS_TTL = 120.0
_opencode_models_cache: dict[str, tuple[float, list[str]]] = {}


def parse_opencode_models(text: str) -> list[str]:
    """`opencode models` prints the supported catalog: one `provider/model` reference per line."""
    clean = CliLoginSession.ANSI_RE.sub("", str(text or ""))
    models: list[str] = []
    seen: set[str] = set()
    for line in clean.splitlines():
        item = line.strip().strip("\"'")
        if not item or " " in item or "/" not in item:
            continue
        if not re.fullmatch(r"[A-Za-z0-9._:@/+-]+", item):
            continue
        if item not in seen:
            seen.add(item)
            models.append(item)
    return models


def filter_opencode_models(models: list[str], query: str) -> list[str]:
    """Models matching the search box: every word has to appear in the provider/model reference."""
    words = [w for w in str(query or "").lower().split() if w]
    if not words:
        return list(models)
    return [model for model in models if all(w in model.lower() for w in words)]


def forget_opencode_models() -> None:
    """Drops the cached catalog: a new sign-in / another account may see other providers and models."""
    _opencode_models_cache.clear()


def opencode_models(cli: str, config: dict | None = None, use_cache: bool = True,
                    runner: Callable[[list[str], dict, float], tuple[int, str]] | None = None,
                    timeout: float = 40.0) -> list[str]:
    """The models OpenCode supports right now (its own catalog for the connected providers), cached for a while."""
    key = str(cli or "")
    now = time.time()
    cached = _opencode_models_cache.get(key)
    if use_cache and cached and now - cached[0] < OPENCODE_MODELS_TTL:
        return list(cached[1])
    if not key:
        return []
    rc, text = (runner or claude_agent._run_quick)([key, "models"], child_env("opencode", config or {}, None),
                                                    timeout)
    models = parse_opencode_models(text) if rc == 0 else []
    if models:
        _opencode_models_cache[key] = (now, models)
    return models


def classify_login_error(text: str) -> str:
    """A sign-in failure message → a short code the setup page translates."""
    low = (text or "").lower()
    if any(w in low for w in ("code wasn't accepted", "code was not accepted", "invalid code", "expired",
                              "already used", "failed to authenticate with authorization code", "incomplete")):
        return "bad_code"
    if any(w in low for w in ("enotfound", "etimedout", "econnrefused", "econnreset", "network",
                              "fetch failed", "getaddrinfo", "timed out", "timeout")):
        return "network"
    return "unknown"


def clean_login_message(text: str) -> str:
    """The CLI's own error text without its prefixes, short enough for the setup page."""
    return claude_agent.clean_login_message(text)


# ================================================================================================ commands
def _gemini_settings(folder: str, mcp: dict | None, config: dict | None = None) -> str:
    """Settings for one Gemini CLI task: Pixie's MCP server and/or the chosen thinking level/budget."""
    data: dict[str, Any] = {}
    if isinstance(mcp, dict) and mcp.get("url") and mcp.get("token"):
        data["mcpServers"] = {"pixie": {"httpUrl": mcp["url"],
                                        "headers": {"Authorization": f"Bearer {mcp['token']}"},
                                        "timeout": 600000, "trust": True}}
    cfg = config or {}
    model_configs = brain_settings.gemini_model_configs(cfg.get("gemini_model"), cfg.get("gemini_reasoning"))
    if model_configs:
        data["modelConfigs"] = model_configs
    if not data:
        return ""
    path = os.path.join(folder, "pixie_gemini_settings.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return path


_opencode_major_cache: dict[str, int] = {}


def opencode_version_major(cli: str, runner: Callable[[list[str], dict, float], tuple[int, str]] | None = None) -> int:
    """1 for the opencode-ai (v1) CLI, 2 for @opencode/cli (v2): the MCP config shape and model variants differ.
    An unknown or broken CLI is treated as v2 (the current release)."""
    key = str(cli or "")
    cached = _opencode_major_cache.get(key)
    if cached:
        return cached
    major = 2
    try:
        exists = bool(key) and Path(key).is_file()
    except OSError:
        exists = False
    if exists:
        rc, text = (runner or claude_agent._run_quick)([key, "--version"], claude_agent.scrub_env(), 15.0)
        match = re.search(r"(\d+)\.\d+", text if rc == 0 else "")
        if match:
            major = max(1, int(match.group(1)))
            _opencode_major_cache[key] = major    # only a real answer: a slow first start must not fix the wrong one
    return major


def opencode_mcp_config(mcp: dict | None, major: int = 2) -> dict:
    """The OpenCode config block that connects Pixie's MCP server (v2 nests the servers under mcp.servers)."""
    if not (isinstance(mcp, dict) and mcp.get("url") and mcp.get("token")):
        return {}
    headers = {"Authorization": f"Bearer {mcp['token']}"}
    if major >= 2:
        # codemode off: the Pixie tools stay ordinary tools an agent can call directly instead of through Code Mode.
        return {"mcp": {"servers": {"pixie": {"type": "remote", "url": mcp["url"], "headers": headers,
                                              "oauth": False, "codemode": False}}}}
    return {"mcp": {"pixie": {"type": "remote", "url": mcp["url"], "headers": headers, "enabled": True}}}


def opencode_config_content(cli: str, mcp: dict | None, major: int | None = None) -> str:
    """OPENCODE_CONFIG_CONTENT: extra config for one run (Pixie's MCP server), merged over the user's own config."""
    block = opencode_mcp_config(mcp, opencode_version_major(cli) if major is None else major)
    return json.dumps(block, ensure_ascii=False) if block else ""


def build_command(provider: str, cli: str, config: dict, cwd: str, mcp: dict | None,
                  add_dirs: list[str] | None = None, resume: str = "") -> list[str]:
    allow_shell = bool(config.get("claude_allow_shell", True))
    model = str(config.get(f"{provider}_model") or "").strip()
    variant = brain_settings.opencode_variant(config) if provider == "opencode" else ""
    dirs = [d for d in (add_dirs or []) if d and os.path.isdir(d)]
    if provider == "codex":
        cmd = [cli, "exec", "--json", "--skip-git-repo-check"]
        if cwd:
            cmd += ["--cd", cwd]
        if model:
            cmd += ["--model", model]
        effort = brain_settings.codex_effort(config)
        if effort:
            cmd += ["-c", f'model_reasoning_effort="{effort}"']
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
    if provider == "opencode":
        # `opencode run` reads the prompt from piped stdin (the same convention as Codex), so no length limit.
        cmd = [cli, "run", "--format", "json", "--thinking"]
        if allow_shell:
            cmd.append("--auto")    # auto-approve the tools the user's OpenCode config does not deny
        major = opencode_version_major(cli)
        if major >= 2:
            # v2 carries the reasoning variant inside the model reference: provider/model#variant
            ref = f"{model}#{variant}" if (model and variant) else model
            if ref:
                cmd += ["--model", ref]
        else:
            if model:
                cmd += ["--model", model]
            if variant:
                cmd += ["--variant", variant]
        if resume:
            cmd += ["--session", resume]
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


class OpenCodeParser:
    """`opencode run --format json`: raw event lines (v1 and v2 share the shape, v2 streams text as deltas).

        {"type":"text","sessionID":"ses_…","part":{"id":…,"type":"text","text":…}}
        {"type":"reasoning",…}   {"type":"tool_use","part":{"tool":…,"state":{…}}}
        {"type":"step_start"|"step_finish","part":{…}}   {"type":"error","error":{…}}
    """

    def __init__(self) -> None:
        self.session_id = ""
        self.result: str | None = None
        self.is_error = False
        self.error = ""
        self.last_text = ""
        self.turns = 0
        self.events: list[tuple[str, str, dict]] = []
        self._text_id = ""
        self._text = ""
        self._reason_id = ""
        self._reason = ""

    def _flush_text(self) -> None:
        text = self._text.strip()
        if text:
            self.last_text = text
            self.events.append(("assistant", text, {}))
        self._text_id, self._text = "", ""

    def _flush_reason(self) -> None:
        text = self._reason.strip()
        if text:
            self.events.append(("thinking", text[:6000], {}))
        self._reason_id, self._reason = "", ""

    def finish(self) -> None:
        """End of stream: flush what is still buffered; the newest assistant message is the result."""
        self._flush_text()
        self._flush_reason()
        self.result = self.last_text

    @staticmethod
    def _error_text(err: Any) -> str:
        if isinstance(err, str):
            return err
        if isinstance(err, dict):
            data = err.get("data") if isinstance(err.get("data"), dict) else {}
            return str(data.get("message") or err.get("message") or err.get("name") or err.get("type")
                       or "OpenCode error")
        return str(err or "OpenCode error")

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
        if ev.get("sessionID"):
            self.session_id = str(ev["sessionID"])
        et = str(ev.get("type") or "")
        part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
        if et in ("text", "reasoning"):
            text = str((part.get("text") if part else None) or ev.get("text") or "")
            if not text:
                return None
            pid = str((part or {}).get("id") or (part or {}).get("messageID") or et)
            if et == "text":
                if self._reason:
                    self._flush_reason()
                if self._text_id and pid != self._text_id:
                    self._flush_text()
                self._text_id = pid
                self._text += text
            else:
                if self._reason_id and pid != self._reason_id:
                    self._flush_reason()
                self._reason_id = pid
                self._reason += text
            return None
        if et in ("tool_use", "tool"):
            self._flush_text()           # the text before a tool belongs to the earlier message: show it in order
            self._flush_reason()
            state = part.get("state") if isinstance(part.get("state"), dict) else {}
            tool = str(part.get("tool") or part.get("name") or ev.get("tool") or "tool")
            args = state.get("input") if state.get("input") is not None else (part.get("input") or {})
            status = str(state.get("status") or part.get("status") or "completed")
            target = ""
            if isinstance(args, dict):
                raw = (args.get("filePath") or args.get("file_path") or args.get("path") or args.get("command")
                       or args.get("pattern") or args.get("query") or args.get("url") or "")
                target = " ".join(str(x) for x in raw) if isinstance(raw, (list, tuple)) else str(raw)
            shown = tool.replace("mcp__pixie__", "")
            step = f"{shown} {target}".strip()[:160]
            self.events.append(("tool", step, {"name": tool, "args": _short(args)}))
            out = state.get("output") if state.get("output") is not None else state.get("error")
            if out is None:
                out = part.get("output") if part.get("output") is not None else part.get("error")
            self.events.append(("tool_result", _short(out or ""), {"error": status == "error"}))
            return step
        if et == "step_start":
            self._flush_reason()
            return "started"
        if et == "step_finish":
            self._flush_text()
            self._flush_reason()
            self.turns += 1
            return None
        if et == "error":
            self._flush_text()
            self._flush_reason()
            self.error = self._error_text(ev.get("error") if ev.get("error") is not None else ev.get("message"))
            self.is_error = True
            self.events.append(("error", self.error, {}))
            return None
        if et == "retry":
            self.events.append(("system", "retrying: " + self._error_text(ev.get("error")), {}))
            return None
        if et == "background_wait":
            jobs = ev.get("jobs") if isinstance(ev.get("jobs"), list) else []
            if jobs:
                self.events.append(("system", f"waiting for {len(jobs)} background job(s)", {}))
            return None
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
            gemini_settings = _gemini_settings(tmp, mcp, config)
            if gemini_settings:
                extra["GEMINI_CLI_SYSTEM_SETTINGS_PATH"] = gemini_settings
        elif provider == "opencode":
            content = opencode_config_content(cli, mcp)
            if content:
                extra["OPENCODE_CONFIG_CONTENT"] = content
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
        timed_out = threading.Event()
        killer = threading.Timer(timeout, lambda: claude_agent._timeout_kill(job, proc, timed_out))
        killer.daemon = True
        killer.start()
        parser = (CodexParser() if provider == "codex"
                  else OpenCodeParser() if provider == "opencode" else GeminiParser())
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
            if hasattr(parser, "finish"):
                parser.finish()         # OpenCode: flush the streamed text, the last message is the result
                for kind, text, extra_ev in parser.events:
                    claude_agent._event(job, kind, text, **extra_ev)
                parser.events.clear()
        finally:
            killer.cancel()
            killer.join(2)
            pump.join(2)
            for stream in (proc.stdout, proc.stderr):
                try:
                    stream.close()
                except (OSError, ValueError, AttributeError):
                    pass
        job.meta.update(session_id=parser.session_id or job.meta.get("session_id", ""), turns=parser.turns)
        job.meta["timed_out"] = timed_out.is_set()
        if timed_out.is_set():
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
