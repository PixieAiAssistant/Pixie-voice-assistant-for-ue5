"""OpenRouter as Pixie's second, "heavy" agent — any tool-capable model behind one API key.

Why OpenRouter and not one more CLI:
* Claude Code has its own CLI; OpenRouter is an OpenAI-compatible HTTP API, so the agent loop itself
  lives here (pure standard library: urllib + json, no new dependencies).
* One key opens models from many makers (DeepSeek, Qwen, Claude, GPT, Gemini…): the user picks a model
  on the home screen, and Pixie hands the heavy background task to it just like she hands it to Claude.

What the agent can do inside a task:
* local file tools (list_dir, read_file, write_file, edit_file, search_files) and run_command, all
  confined to the project folder and the task's zone; the engine folder and Pixie's own folder are read-only;
* the running Unreal editor through Pixie's MCP endpoint (pixie_mcp_http.py), with the task's per-task token
  and the same resource locks as Claude.

Money safety: every task has a step limit (openrouter_max_turns), a time limit (openrouter_timeout_min)
and a per-task cost limit (openrouter_max_cost_usd, USD; 0 = off). OpenRouter returns the real cost in
`usage.cost` when usage accounting is requested.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

import brain_settings
import claude_agent   # scrub_env() and the shared "no secrets in child processes" rule
import win_system
from config_loader import BASE_DIR

API_BASE = "https://openrouter.ai/api/v1"
KEYS_PAGE = "https://openrouter.ai/keys"
REFERER = "https://pixie-ai.pro"
APP_TITLE = "Pixie"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
REQUEST_TIMEOUT = 300.0          # one chat completion request, seconds
TOOL_RESULT_LIMIT = 12000        # characters of one tool result that go back to the model
EVENT_TEXT_LIMIT = 6000         # characters of one tool result kept in the console transcript
SEARCH_FILE_LIMIT = 2000         # text files one search_files call reads
SEARCH_TIME_LIMIT = 30.0         # …and its time limit, seconds
CONTEXT_BUDGET = 240000          # characters of history before old tool results are trimmed

# ---------------------------------------------------------------------------
# Errors and the raw HTTP layer (urllib only: no requests/httpx dependency)
# ---------------------------------------------------------------------------

class OpenRouterError(Exception):
    """A failure with a short machine code (auth, credits, rate_limit, network…) and a human message."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


def _urlopen(request: urllib.request.Request, timeout: float):
    """Single point for tests: patch this to fake the network."""
    return urllib.request.urlopen(request, timeout=timeout)


def _cancelled(cancel: Callable[[], bool] | None) -> bool:
    if cancel is None:
        return False
    try:
        return bool(cancel())
    except Exception:
        return False


def _cancelled_error() -> OpenRouterError:
    return OpenRouterError("cancelled", "cancelled by the user")


def _sleep_or_cancel(seconds: float, cancel: Callable[[], bool] | None,
                     sleep: Callable[[float], None] | None = None) -> None:
    """Sleeps before a retry, but wakes up at once when the job was cancelled."""
    if cancel is None:
        (sleep or time.sleep)(seconds)
        return
    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        if _cancelled(cancel):
            raise _cancelled_error()
        left = deadline - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(0.05, left))


def _fetch_cancellable(request: urllib.request.Request, timeout: float,
                       cancel: Callable[[], bool]) -> bytes:
    """Reads one HTTP response while polling `cancel`.

    urlopen/read can block for the whole request timeout (a chat completion waits up to 5 minutes), so the
    network call runs in a daemon worker and this thread waits in short slices. A stopped task leaves at once
    (closing the response if it already arrived) and runs nothing else; tests still patch `_urlopen`.
    """
    done = threading.Event()
    box: dict[str, Any] = {}

    def work() -> None:
        try:
            with _urlopen(request, timeout) as response:
                box["response"] = response
                box["raw"] = response.read()
        except BaseException as exc:  # re-raised in the caller's thread
            box["error"] = exc
        finally:
            done.set()

    threading.Thread(target=work, name="pixie-openrouter-http", daemon=True).start()
    while not done.wait(0.05):
        if _cancelled(cancel):
            response = box.get("response")
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
            raise _cancelled_error()
    if _cancelled(cancel):
        raise _cancelled_error()
    if "error" in box:
        raise box["error"]
    return box.get("raw", b"")


def _error_message(body: Any) -> str:
    """OpenRouter error payload → one line of text. Accepts dict, JSON text or raw text."""
    data = body
    if isinstance(body, (bytes, bytearray)):
        body = body.decode("utf-8", "replace")
    if isinstance(body, str):
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            return body.strip()[:300]
    if isinstance(data, dict):
        err = data.get("error", data)
        if isinstance(err, dict):
            return str(err.get("message") or err.get("detail") or err.get("code") or "").strip()[:300]
        return str(err or "").strip()[:300]
    return str(data or "").strip()[:300]


def classify_http_error(status: Any, message: str = "") -> OpenRouterError:
    """HTTP status / error code → OpenRouterError with a code the UI and the agent can explain."""
    try:
        num = int(status)
    except (TypeError, ValueError):
        num = 0
    low = (message or "").lower()
    if num in (401, 403):
        return OpenRouterError("auth", message or "OpenRouter did not accept the API key")
    if num == 402:
        return OpenRouterError("credits", message or "Not enough credits on the OpenRouter balance")
    if num == 404:
        if "tool" in low:
            return OpenRouterError("no_tools", message or "This model cannot call tools")
        return OpenRouterError("model", message or "OpenRouter model not found")
    if num == 429:
        return OpenRouterError("rate_limit", message or "OpenRouter rate limit reached")
    if num == 408:
        return OpenRouterError("timeout", message or "OpenRouter did not answer in time")
    if num >= 500:
        return OpenRouterError("server", message or f"OpenRouter server error ({num})")
    if num == 400:
        return OpenRouterError("bad_request", message or "OpenRouter rejected the request")
    return OpenRouterError("http", message or f"OpenRouter error ({num})")


def _request(method: str, url: str, api_key: str | None = None, payload: Any = None,
             timeout: float = 60.0, attempts: int = 3,
             sleep: Callable[[float], None] | None = None,
             cancel: Callable[[], bool] | None = None) -> Any:
    """JSON request with retries for 429/5xx/network hiccups. Raises OpenRouterError."""
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json", "HTTP-Referer": REFERER, "X-Title": APP_TITLE}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    tries = max(1, int(attempts))
    last: OpenRouterError | None = None
    for attempt in range(tries):
        if _cancelled(cancel):
            raise _cancelled_error()
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            if cancel is None:
                with _urlopen(request, timeout=timeout) as response:
                    raw = response.read()
            else:
                raw = _fetch_cancellable(request, timeout, cancel)
            if _cancelled(cancel):
                raise _cancelled_error()
            try:
                return json.loads(raw.decode("utf-8") or "null")
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise OpenRouterError("bad_response", "OpenRouter sent an unexpected response")
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read()
            except Exception:
                body = b""
            message = _error_message(body) or str(getattr(exc, "reason", "") or "")
            err = classify_http_error(exc.code, message)
            last = err
            if exc.code == 429 or exc.code >= 500:
                if attempt + 1 < tries:
                    _sleep_or_cancel(min(8.0, 1.5 * (2 ** attempt)), cancel, sleep)
                    continue
            raise err
        except OpenRouterError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if _cancelled(cancel):
                raise _cancelled_error()
            reason = getattr(exc, "reason", exc)
            low = str(reason).lower()
            code = "timeout" if isinstance(reason, TimeoutError) or "timed out" in low else "network"
            last = OpenRouterError(code, f"Could not reach OpenRouter: {reason}")
            if attempt + 1 < tries:
                _sleep_or_cancel(1.0 * (attempt + 1), cancel, sleep)
                continue
            raise last
    raise last or OpenRouterError("network", "Could not reach OpenRouter")


def api_key_from(config: dict | None = None) -> str:
    """The OpenRouter key: the OPENROUTER_API_KEY environment variable first, then the saved one."""
    env = str(os.environ.get("OPENROUTER_API_KEY") or "").strip().splitlines()
    if env and env[0].strip():
        return env[0].strip()
    stored = str((config or {}).get("openrouter_api_key") or "").strip().splitlines()
    return stored[0].strip() if stored else ""


def mask_key(key: str) -> str:
    """sk-or-…ab12: enough for the user to recognise the key, never the whole secret."""
    text = str(key or "").strip()
    if not text:
        return ""
    if len(text) <= 8:
        return "••••"
    return "••••" + text[-4:]


# ---------------------------------------------------------------------------
# The key and the model list
# ---------------------------------------------------------------------------

@dataclass
class OpenRouterStatus:
    code: str                 # disabled | no_key | invalid_key | network | no_model | ready
    model: str = ""
    key_tail: str = ""
    detail: str = ""
    checked: float = field(default_factory=time.time)

    @property
    def ready(self) -> bool:
        return self.code == "ready" and bool(self.model)


_key_cache: dict[str, tuple[float, dict]] = {}
_models_cache: dict[str, tuple[float, list[dict]]] = {}
_cache_lock = threading.Lock()

# Tried in order when the user has not chosen a model yet (only a suggestion shown by the UI).
PREFERRED_MODELS = (
    "deepseek/deepseek-v4.1-flash-1214",
    "deepseek/deepseek-chat",
    "qwen/qwen3-coder",
    "google/gemini-2.5-flash",
    "openai/gpt-4o-mini",
)


def forget_status() -> None:
    with _cache_lock:
        _key_cache.clear()
        _models_cache.clear()


def _key_id(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def validate_key(key: str, timeout: float = 20.0, attempts: int = 2) -> dict:
    """GET /key: proves the API key works. Returns the key info (label, usage, limits…)."""
    data = _request("GET", f"{API_BASE}/key", api_key=key, timeout=timeout, attempts=attempts)
    info = data.get("data") if isinstance(data, dict) else None
    return info if isinstance(info, dict) else {}


def _per_million(value: Any) -> float | None:
    """OpenRouter prices are USD per token; the UI shows USD per 1M tokens."""
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return price * 1_000_000 if price >= 0 else None


def parse_models(data: Any) -> list[dict]:
    """GET /models payload → [{id, name, tools, context_length, prompt_price, completion_price}].

    `tools` = the model can call functions, so it can really work on a project instead of only chatting.
    """
    raw = data.get("data") if isinstance(data, dict) else data
    out: list[dict] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or "").strip()
        if not model_id:
            continue
        supported = item.get("supported_parameters")
        supports = [str(p).lower() for p in supported] if isinstance(supported, list) else []
        pricing = item.get("pricing") if isinstance(item.get("pricing"), dict) else {}
        try:
            context = int(item.get("context_length") or 0)
        except (TypeError, ValueError):
            context = 0
        out.append({
            "id": model_id,
            "name": str(item.get("name") or model_id).strip(),
            "tools": "tools" in supports,
            "context_length": context,
            "prompt_price": _per_million(pricing.get("prompt")),
            "completion_price": _per_million(pricing.get("completion")),
            "reasoning_metadata": True,
            "reasoning": dict(item["reasoning"]) if isinstance(item.get("reasoning"),dict) else None,
        })
    return out


def list_models(api_key: str | None = None, timeout: float = 30.0, tools_only: bool = True,
                use_cache: bool = False, max_age: float = 3600.0) -> list[dict]:
    """Models offered by OpenRouter (by default only those that support tool calling)."""
    cache_key = _key_id(api_key or "")
    with _cache_lock:
        cached = _models_cache.get(cache_key)
        if use_cache and cached and time.time() - cached[0] < max_age:
            models = cached[1]
            return [m for m in models if m["tools"]] if tools_only else list(models)
    data = _request("GET", f"{API_BASE}/models", api_key=api_key or None, timeout=timeout, attempts=2)
    models = parse_models(data)
    with _cache_lock:
        _models_cache[cache_key] = (time.time(), models)
    return [m for m in models if m["tools"]] if tools_only else list(models)


# ---------------------------------------------------------------------------
# Prices on disk: the model list is re-synced with openrouter.ai on a timeline
# ---------------------------------------------------------------------------
# GET /models is public (no key needed) and carries the live prices: USD per token in `pricing`,
# shown to the user per 1M tokens. The answer is cached in openrouter_models.json next to the
# config, so the model picker opens instantly with the prices of the last sync and still works
# offline; the dashboard asks for a fresh copy on every app start (at most once per MODELS_MAX_AGE).

MODELS_CACHE_FILE = "openrouter_models.json"
MODELS_MAX_AGE = 6 * 3600.0        # seconds: prices/context are re-read from openrouter.ai at most this often


def models_cache_path():
    return BASE_DIR / MODELS_CACHE_FILE


def load_models_cache() -> tuple[list[dict], float]:
    """(models, fetched_at) of the last successful sync; ([], 0.0) when there is none yet."""
    try:
        data = json.loads(models_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], 0.0
    if not isinstance(data, dict):
        return [], 0.0
    models = [m for m in (data.get("models") or []) if isinstance(m, dict) and m.get("id")]
    try:
        fetched_at = float(data.get("fetched_at") or 0.0)
    except (TypeError, ValueError):
        fetched_at = 0.0
    return models, fetched_at


def save_models_cache(models: list[dict], fetched_at: float | None = None) -> None:
    """Writes the synced model list + prices (atomic replace, never leaves a half-written file)."""
    payload = {"fetched_at": time.time() if fetched_at is None else float(fetched_at), "models": models}
    path = models_cache_path()
    part = path.with_name(path.name + ".part")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        part.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(part, path)
    except OSError:
        try:
            part.unlink()
        except OSError:
            pass


def sync_models(api_key: str | None = None, max_age: float = MODELS_MAX_AGE, force: bool = False,
                timeout: float = 30.0) -> tuple[list[dict], float]:
    """Models + real OpenRouter prices: (models, fetched_at).

    A cache younger than `max_age` is returned as is: the dashboard calls this on every app start,
    so the prices stay in sync without downloading the whole list on every launch. `force=True`
    re-reads GET /models right away ("Update prices" in the picker). When the network fails the
    last saved list is kept, so the picker still shows prices from the previous sync.
    """
    models, fetched_at = load_models_cache()
    if models and models[0].get("reasoning_metadata") and not force and time.time() - fetched_at < max_age:
        return models, fetched_at
    try:
        fresh = list_models(api_key=api_key, timeout=timeout, tools_only=False)
    except Exception:
        if models:
            return models, fetched_at
        raise
    if not fresh:
        if models:
            return models, fetched_at
        raise OpenRouterError("network", "OpenRouter returned an empty model list")
    fetched_at = time.time()
    save_models_cache(fresh, fetched_at)
    return fresh, fetched_at


_reasoning_snapshot = (None,0.0,[])


def model_reasoning_options(model: str, *, rows=None) -> tuple[str,...]:
    """Return verified gateway options for one model; absent metadata is default only."""
    global _reasoning_snapshot
    if rows is None:
        # The console polls often; don't parse the entire on-disk catalog each frame.
        cache_path=models_cache_path()
        try:
            signature=(str(cache_path),cache_path.stat().st_mtime_ns)
        except OSError:
            signature=(str(cache_path),0)
        cached_signature,checked,cached_rows=_reasoning_snapshot
        now=time.monotonic()
        if cached_signature==signature and now-checked<10:
            rows=cached_rows
        else:
            rows,_=load_models_cache()
            _reasoning_snapshot=(signature,now,rows)
    entry = next((r for r in rows if r.get("id") == model),None)
    if not entry or not isinstance(entry.get("reasoning"),dict):
        return ()
    r=entry["reasoning"]
    allowed=("minimal","low","medium","high","xhigh","max")
    efforts=r.get("supported_efforts", "missing")
    levels=list(allowed) if efforts is None else [x for x in allowed if isinstance(efforts,list) and x in efforts]
    if r.get("mandatory") is False:
        levels.insert(0,"off")
    return tuple(levels)


def tools_models(models: list[dict]) -> list[dict]:
    """Only the models that can call tools (they can really work on a project, not just chat)."""
    return [m for m in models if m.get("tools")]


def filter_models(names: dict[str, str], query: str) -> list[str]:
    """Model ids matching the search box: every word has to appear in the name or in the id.

    names: model id → the shown name, already in picker order. Lives here (no GUI imports), so the
    search logic is unit-testable in a clean environment without customtkinter.
    """
    words = [w for w in str(query or "").lower().split() if w]
    if not words:
        return list(names)
    return [mid for mid in names
            if all(w in names.get(mid, "").lower() or w in mid.lower() for w in words)]


def resolve_model(configured: str, models: list[dict]) -> str:
    """The model the UI should preselect: the saved one, else the first preferred tool-capable model."""
    saved = str(configured or "").strip()
    ids = {m["id"] for m in models}
    if saved and (not ids or saved in ids):
        return saved
    for candidate in PREFERRED_MODELS:
        if not ids or candidate in ids:
            return candidate
    return models[0]["id"] if models else ""


def check_status(config: dict | None, use_cache: bool = True, max_age: float = 120.0,
                 validate: Callable[[str], dict] | None = None) -> OpenRouterStatus:
    """Is OpenRouter usable right now? Cheap when cached (one /key request)."""
    cfg = config or {}
    if not cfg.get("openrouter_enabled", True):
        return OpenRouterStatus("disabled")
    key = api_key_from(cfg)
    if not key:
        return OpenRouterStatus("no_key")
    model = str(cfg.get("openrouter_model") or "").strip()
    kid = _key_id(key)
    now = time.time()
    info: dict | None = None
    with _cache_lock:
        cached = _key_cache.get(kid)
        if use_cache and cached and now - cached[0] < max_age:
            info = cached[1]
    if info is None:
        tail = mask_key(key)
        try:
            info = (validate or validate_key)(key)
        except OpenRouterError as exc:
            code = "invalid_key" if exc.code == "auth" else "network" if exc.code in ("network", "timeout") else "error"
            return OpenRouterStatus(code, model=model, key_tail=tail, detail=exc.message)
        except Exception as exc:      # a status check must never break the home screen
            return OpenRouterStatus("network", model=model, key_tail=tail, detail=str(exc)[:200])
        with _cache_lock:
            _key_cache[kid] = (time.time(), info)
    tail = mask_key(key)
    if not model:
        return OpenRouterStatus("no_model", key_tail=tail)
    return OpenRouterStatus("ready", model=model, key_tail=tail)


# ---------------------------------------------------------------------------
# One chat completion
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """You are the heavy-lifting partner of Pixie, a voice assistant on the user's Windows PC (and a buddy
for Unreal Engine 5 developers). Pixie (a real-time voice model) handles simple requests herself and delegated THIS
task to you ({model}) because it needs deep work: C++ or other programming, complex logic, debugging, refactoring,
builds, Windows automation, scripts, installing/configuring software or long multi-step operations on the PC. Work
autonomously within granted permissions. Pixie may show the user an approval request for sensitive tools; never bypass a denied operation or try an equivalent tool to evade it. The user can watch your work live in the Pixie console and may type
messages to you there: a message from the user in the middle of the task is a correction or an extra instruction,
follow it.

You work across the WHOLE Windows PC like a desktop IDE agent — not only inside the Unreal project.

Your tools:
- Files: list_dir, find_files (glob), read_file, write_file, edit_file, search_files, delete_path. Relative paths
  start in the working folder; absolute paths, ~ and %USERPROFILE% work anywhere on the PC the user can access.
  The engine folder and Pixie's own folder are READ-ONLY.
- Shell: run_command (cmd.exe or PowerShell with shell="powershell", any working folder): builds, compiles, system
  info, processes, services, installs, git status, checks, scripts, scheduled tasks. Destructive disk/system commands
  are refused — if a command is blocked, tell the user it must be done by hand.
- Desktop and system tools (through the `pixie` MCP server): open_app, open_url, focus_window, type_text, press_key,
  window_control (open/focus/close real programs and windows), system_info, list_processes,
  kill_process, list_windows, screenshot (returns a PNG path plus the pixel mapping), clipboard. Use them to see and
  drive the desktop like a user would (open, focus, type, press keys, close); there is no mouse tool, so do not try
  to click at coordinates.
- Web: fetch_url reads documentation pages (Unreal docs, API references, error messages).
- Running Unreal Editor: the `pixie` tools (names starting with ue_, plus execute_unreal_python): actors, levels,
  Blueprint graphs, variables, materials, input, assets, Python in the editor, compile. They are the same tools
  Pixie herself uses: prefer them over guessing; read before you edit. execute_unreal_python can do anything the
  editor's Python API can. Every edit you make there is one undoable step in the editor ("{agent_label} task #{task_id}").

Rules:
- If the task lists a locked zone (files, folders, assets), Pixie locked it for you and keeps the user away from
  it: stay inside it. Writes outside the zone are refused by your tools: then finish what you can and explain what
  is left. A task without a zone (system-wide Windows work) may use the whole PC.
- Never destroy user data: no disk formatting, no boot/registry-HKLM changes, no deleting system folders or whole
  drives, no committing or pushing to git unless the task explicitly says so.
- The engine folder is READ-ONLY reference (headers, sources): never edit, write or delete files there.
- C++ changes: keep them compiling. If you build, use the project's own engine (path in the task). If the editor is
  open, prefer Live Coding (ue_run_console "LiveCoding.Compile") or explain that the editor must be closed to build.
- {final_rule}"""

FINAL_SPOKEN = ("FINAL MESSAGE: when the work is done, answer WITHOUT calling any more tools. Pixie reads your final "
                "message out loud: write it in {language}, plain spoken words, at most 6 short sentences: what you "
                "changed (file / asset names), whether it compiles/works, and what the user must do next (if "
                "anything). No code blocks, no markdown tables, no long lists.")
FINAL_DIRECT = ("The user is talking to you DIRECTLY in the Pixie console (not through Pixie's voice). When the work "
                "is done, answer WITHOUT calling any more tools, in {language}: a clear, compact report (markdown is "
                "fine): what you changed, whether it works, what is left.")


def _message_text(content: Any) -> str:
    """OpenAI message.content is usually a string, but some providers send a list of text parts."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") in (None, "text") and item.get("text") is not None:
                    parts.append(str(item.get("text") or ""))
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts)
    return str(content)


def extract_completion(data: Any) -> dict:
    """A /chat/completions answer → {content, tool_calls, finish_reason, usage}, or raises OpenRouterError."""
    if not isinstance(data, dict):
        raise OpenRouterError("bad_response", "OpenRouter returned an unexpected response")
    if data.get("error"):
        err = data["error"]
        message = _error_message(data) or "OpenRouter returned an error"
        code = err.get("code") if isinstance(err, dict) else None
        raise classify_http_error(code, message)
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise OpenRouterError("bad_response", "OpenRouter returned an empty response")
    choice = choices[0]
    if choice.get("error"):
        raise OpenRouterError("bad_response", "The model returned an error inside its completion")
    message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    calls: list[dict] = []
    for raw in message.get("tool_calls") or []:
        if not isinstance(raw, dict):
            continue
        function = raw.get("function") if isinstance(raw.get("function"), dict) else {}
        name = str(function.get("name") or "").strip()
        if name:
            calls.append({"id": str(raw.get("id") or ""), "name": name, "arguments": function.get("arguments")})
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    return {
        "content": _message_text(message.get("content")),
        "tool_calls": calls,
        "finish_reason": str(choice.get("finish_reason") or ""),
        "usage": usage,
        "reasoning": _message_text(message.get("reasoning") or message.get("reasoning_content")),
        "reasoning_details": message.get("reasoning_details") if isinstance(message.get("reasoning_details"),list) else None,
        "reasoning_replay": message.get("reasoning") if isinstance(message.get("reasoning"),str) else message.get("reasoning_content") if isinstance(message.get("reasoning_content"),str) else None,
    }


def chat_completion(model: str, messages: list[dict], tools: list[dict] | None, api_key: str,
                    timeout: float = REQUEST_TIMEOUT, attempts: int = 3,
                    cancel: Callable[[], bool] | None = None,
                    reasoning: dict | None = None) -> Any:
    """POST /chat/completions. `usage: {include: true}` asks OpenRouter to report the real USD cost."""
    payload: dict[str, Any] = {"model": model, "messages": messages, "usage": {"include": True}}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    if reasoning:
        payload["reasoning"] = reasoning
    return _request("POST", f"{API_BASE}/chat/completions", api_key=api_key, payload=payload,
                    timeout=timeout, attempts=attempts, cancel=cancel)


# ---------------------------------------------------------------------------
# Pixie's tools over MCP (the Unreal editor side of the task)
# ---------------------------------------------------------------------------

class McpClient:
    """Minimal MCP client (Streamable HTTP, JSON responses) for Pixie's own endpoint.

    Only what the agent needs: initialize, tools/list and tools/call with the task's bearer token.
    """

    PROTOCOL = "2025-06-18"

    def __init__(self, url: str, token: str, timeout: float = 120.0,
                 cancel: Callable[[], bool] | None = None) -> None:
        self.url = url
        self.token = token
        self.timeout = timeout
        self.cancel = cancel
        self.tools: list[dict] = []
        self.tool_names: set[str] = set()
        self._next_id = 0

    def _post(self, message: dict) -> Any:
        if _cancelled(self.cancel):
            raise _cancelled_error()
        data = json.dumps(message).encode("utf-8")
        request = urllib.request.Request(self.url, data=data, method="POST", headers={
            "Content-Type": "application/json", "Accept": "application/json",
            "Authorization": f"Bearer {self.token}"})
        try:
            if self.cancel is None:
                with _urlopen(request, self.timeout) as response:
                    raw = response.read()
            else:
                raw = _fetch_cancellable(request, self.timeout, self.cancel)
        except OpenRouterError:
            raise
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read()
            except Exception:
                body = b""
            raise OpenRouterError("mcp", _error_message(body) or f"Pixie tools answered HTTP {exc.code}")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if _cancelled(self.cancel):
                raise _cancelled_error()
            raise OpenRouterError("mcp", f"Pixie tools are unreachable: {getattr(exc, 'reason', exc)}")
        if not raw:
            return None                      # 202: a notification needs no answer
        try:
            reply = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise OpenRouterError("mcp", "Pixie tools sent an unexpected response")
        if isinstance(reply, dict) and reply.get("error"):
            err = reply["error"]
            raise OpenRouterError("mcp", str(err.get("message") if isinstance(err, dict) else err))
        return reply.get("result") if isinstance(reply, dict) else None

    def _rpc(self, method: str, params: dict | None = None) -> Any:
        self._next_id += 1
        return self._post({"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": params or {}})

    def connect(self) -> list[dict]:
        """Handshake + tools/list: fills self.tools (OpenAI definitions) and self.tool_names."""
        self._rpc("initialize", {"protocolVersion": self.PROTOCOL, "capabilities": {},
                                 "clientInfo": {"name": APP_TITLE, "version": "1"}})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        result = self._rpc("tools/list") or {}
        self.tools = [self._to_tool(t) for t in (result.get("tools") or [])
                      if isinstance(t, dict) and t.get("name")]
        self.tool_names = {t["function"]["name"] for t in self.tools}
        return self.tools

    @staticmethod
    def _to_tool(tool: dict) -> dict:
        schema = tool.get("inputSchema")
        if not isinstance(schema, dict) or not schema:
            schema = {"type": "object", "properties": {}}
        else:
            schema = dict(schema)
            schema.setdefault("type", "object")
            schema.setdefault("properties", {})
        return {"type": "function", "function": {
            "name": str(tool.get("name") or ""),
            "description": str(tool.get("description") or "")[:2000],
            "parameters": schema,
        }}

    def call_tool(self, name: str, arguments: dict) -> str:
        result = self._rpc("tools/call", {"name": name, "arguments": arguments or {}}) or {}
        parts: list[str] = []
        content = result.get("content") if isinstance(result, dict) else None
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("text") is not None:
                    parts.append(str(item.get("text") or ""))
        text = "\n".join(p for p in parts if p).strip()
        if not text:
            text = json.dumps(result, ensure_ascii=False) if result else "✅ done"
        if isinstance(result, dict) and result.get("isError") and not text.lstrip().startswith(("❌", "⛔")):
            text = "❌ " + text
        return text


# ---------------------------------------------------------------------------
# Local tools: files, search and the shell — confined to the project and the task's zone
# ---------------------------------------------------------------------------

def _fn(name: str, description: str, properties: dict, required: list[str] | None = None) -> dict:
    params: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        params["required"] = required
    return {"type": "function", "function": {"name": name, "description": description, "parameters": params}}


LOCAL_TOOLS: list[dict] = [
    _fn("list_dir", "List folders and files anywhere on the PC: relative paths start in the working folder, "
                    "absolute paths, ~ and %USERPROFILE% work too.",
        {"path": {"type": "string", "description": "Folder (default: the working folder)."}}),
    _fn("read_file", "Read a text file anywhere on the PC (optionally a 1-based line range).",
        {"path": {"type": "string", "description": "File path (relative to the working folder, absolute, ~ or %VAR%)."},
         "start_line": {"type": "integer", "description": "First line to read (1-based, optional)."},
         "end_line": {"type": "integer", "description": "Last line to read (1-based, optional)."}},
        ["path"]),
    _fn("write_file", "Create or overwrite a text file anywhere the user can write (never Windows/Program Files, "
                      "the engine folder or Pixie's own folder).",
        {"path": {"type": "string", "description": "File path (relative to the working folder, absolute, ~ or %VAR%)."},
         "content": {"type": "string", "description": "Full file content."}}, ["path", "content"]),
    _fn("edit_file", "Replace one exact, unique piece of text in a file (old_text → new_text).",
        {"path": {"type": "string", "description": "File path."},
         "old_text": {"type": "string", "description": "Exact text to replace; must appear once."},
         "new_text": {"type": "string", "description": "Replacement text."}}, ["path", "old_text", "new_text"]),
    _fn("delete_path", "Delete a file or folder on the PC (folder: recursive=true). System folders, drive roots and "
                       "locked/read-only folders are refused.",
        {"path": {"type": "string", "description": "File or folder path."},
         "recursive": {"type": "boolean", "description": "Delete a folder with everything inside."}}, ["path"]),
    _fn("search_files", "Search text files with a regular expression (or plain text), anywhere on the PC.",
        {"query": {"type": "string", "description": "Regular expression or plain text to find."},
         "path": {"type": "string", "description": "Folder or file to search; default is the working folder."},
         "max_results": {"type": "integer", "description": "Maximum matches to return (default 50, max 200)."}},
        ["query"]),
    _fn("find_files", "Find files by a glob pattern, e.g. **/*.cpp or Source/**/Hero*.h.",
        {"pattern": {"type": "string", "description": "Glob pattern; ** matches any folders."},
         "path": {"type": "string", "description": "Folder to search in; default is the working folder."}},
        ["pattern"]),
    _fn("fetch_url", "Read a web page (documentation, API reference, an error message search result) as plain text.",
        {"url": {"type": "string", "description": "http(s) address."},
         "max_chars": {"type": "integer", "description": "Maximum characters to return (default 12000)."}},
        ["url"]),
    _fn("run_command", "Run a shell command on the PC: cmd.exe by default, PowerShell with shell=\"powershell\". "
                       "Builds, compiles, system info, processes, installs, scripts. Destructive disk/system commands "
                       "are refused. Optional cwd sets the working folder.",
        {"command": {"type": "string", "description": "Command line to run."},
         "shell": {"type": "string", "enum": ["cmd", "powershell"], "description": "cmd (default) or powershell."},
         "cwd": {"type": "string", "description": "Working folder (default: the project/working folder)."},
         "timeout": {"type": "integer", "description": "Seconds before the command is stopped (default 120, max 600)."}},
        ["command"]),
]
LOCAL_TOOL_NAMES = {t["function"]["name"] for t in LOCAL_TOOLS}

_BINARY_EXT = {".uasset", ".umap", ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".dll", ".exe", ".pdb",
               ".lib", ".obj", ".bin", ".pdf", ".zip", ".7z", ".rar", ".pak", ".ttf", ".otf", ".wav", ".mp3",
               ".ogg", ".mp4", ".avi", ".mov", ".dds", ".fbx", ".glb"}
_SKIP_DIRS = {".git", "binaries", "intermediate", "saved", "deriveddatacache", "node_modules", "__pycache__",
              ".venv", "venv", ".idea", ".vs"}


class _ToolError(Exception):
    """A tool misuse the model can fix: it comes back as a failed tool result, never as a crash."""


class _PermissionDenied(_ToolError):
    """A denied or expired approval terminates the current batch without retrying it."""


def _norm(path: str) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))


def _is_under(path: str, base: str) -> bool:
    try:
        return os.path.commonpath([_norm(path), _norm(base)]) == _norm(base)
    except ValueError:
        return False          # different drives


def _fmt_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def _looks_text(path: str) -> bool:
    if os.path.splitext(path)[1].lower() in _BINARY_EXT:
        return False
    try:
        with open(path, "rb") as f:
            head = f.read(1024)
    except OSError:
        return False
    return b"\x00" not in head


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class Toolbox:
    """The tools the model calls: local files/shell across the whole PC plus Pixie's MCP tools.

    System-level like a desktop IDE agent: files and commands work anywhere the user can access (relative
    paths start in the working folder; ~ and %VAR% work too). Safety: the engine folder and Pixie's own
    folder stay read-only; Windows/Program Files/boot/drive roots and the user profile folder itself are
    never written or deleted (win_system.write_block_reason); destructive disk/system commands are refused.
    When the task lists explicit files (the zone Pixie locked), writes stay inside that zone.
    """

    def __init__(self, root: str, config: dict | None = None, add_dirs: list[str] | None = None,
                 mcp: McpClient | None = None, task_files: list[str] | None = None, job=None) -> None:
        cfg = config or {}
        self.root = os.path.abspath(str(root)) if root and os.path.isdir(str(root)) else ""
        self.job = job
        self.mcp = mcp
        self.add_dirs = [os.path.abspath(str(d)) for d in (add_dirs or []) if d and os.path.isdir(str(d))]
        self.read_only = self.add_dirs + ([str(BASE_DIR)] if os.path.isdir(str(BASE_DIR)) else [])
        self.allow_shell = bool(cfg.get("openrouter_allow_shell", cfg.get("claude_allow_shell", True)))
        self.write_roots = self._write_roots(task_files or [])

    def _stopping(self) -> bool:
        return bool(getattr(self.job, "cancel_requested", False))

    def _require_approval(self, title: str, details: str) -> None:
        """The provider has no native approval protocol: Pixie must ask before sensitive operations."""
        import brain_approvals
        if self.job is None or self._stopping():
            raise _PermissionDenied("Permission not granted: no active second-brain task.")
        if len(details) > 10000:
            raise _ToolError("Permission request is too large to display in full; split the action into reviewable steps.")
        decision = brain_approvals.request(self.job, title, details, options={"allow":"allow_once", "deny":"deny"})
        if decision != "allow" or self._stopping():
            raise _PermissionDenied("Permission not granted. Do not retry this operation or bypass the decision; report it to the user.")

    def _outside_workspace(self, path: str) -> bool:
        return not self.root or _norm(self.root) == _norm(os.path.expanduser("~")) or not _is_under(path, self.root)

    def _write_roots(self, task_files: list[str]) -> list[str]:
        """Explicit paths of the task's locked zone; empty = system-wide access (safety guards still apply)."""
        roots: list[str] = []
        for raw in task_files:
            text = str(raw or "").strip().strip('"')
            if not text:
                continue
            full = win_system.resolve_path(text, self.root)
            if full:
                roots.append(os.path.abspath(full))
        return roots

    def _rel(self, full: str) -> str:
        if self.root and _is_under(full, self.root):
            return os.path.relpath(full, self.root).replace("\\", "/")
        return full

    def _resolve_read(self, raw: Any) -> str:
        text = str(raw or "").strip().strip('"')
        if not text:
            if self.root:
                return self.root
            return win_system.resolve_path("~")
        return win_system.resolve_path(text, self.root)

    def _resolve_write(self, raw: Any) -> str:
        text = str(raw or "").strip().strip('"')
        if not text:
            raise _ToolError("Give a file path.")
        full = os.path.realpath(win_system.resolve_path(text, self.root))
        if any(_is_under(full, ro) for ro in self.read_only):
            raise _ToolError(f"{self._rel(full)} is read-only: the engine folder and Pixie's own folder are never "
                             "changed.")
        reason = win_system.write_block_reason(full)
        if reason:
            raise _ToolError(reason)
        if self.write_roots and not any(_is_under(full, r) for r in self.write_roots):
            raise _ToolError(f"{self._rel(full)} is outside the task's zone. Pixie locked the zone for this task: "
                             "only the files listed in the task can be changed.")
        return full


    # ------------------------------------------------------------------ local tools
    def tool_list_dir(self, args: dict) -> str:
        full = self._resolve_read(args.get("path") or ".")
        if not os.path.isdir(full):
            raise _ToolError(f"Not a folder: {self._rel(full)}")
        with os.scandir(full) as scan:
            entries = sorted(scan, key=lambda e: (not e.is_dir(), e.name.lower()))
        lines: list[str] = []
        for index, entry in enumerate(entries):
            if index >= 200:
                lines.append(f"… ({len(entries) - index} more entries not shown)")
                break
            if entry.is_dir():
                lines.append(f"{entry.name}/")
            else:
                try:
                    size = entry.stat().st_size
                except OSError:
                    size = 0
                lines.append(f"{entry.name} ({_fmt_size(size)})")
        return "\n".join(lines) or "(empty folder)"

    def tool_read_file(self, args: dict) -> str:
        full = self._resolve_read(args.get("path"))
        if os.path.isdir(full):
            raise _ToolError(f"{self._rel(full)} is a folder: use list_dir.")
        try:
            with open(full, "rb") as handle:
                decoded = win_system.decode_text(handle.read())
        except OSError as exc:
            raise _ToolError(f"Could not read {self._rel(full)}: {exc}")
        if decoded is None:
            raise _ToolError(f"{self._rel(full)} is a binary file, not text.")
        lines = decoded.splitlines()
        start = max(1, _as_int(args.get("start_line"), 1))
        end = _as_int(args.get("end_line"), 0) or len(lines)
        text = "\n".join(lines[start - 1:max(start - 1, end)])
        if not text:
            return "(empty file)"
        # The dispatcher cuts every result at TOOL_RESULT_LIMIT. The note has to fit inside: a file cut at 12,000
        # characters without a word looked complete to the model, which then edited it as if nothing followed.
        room = TOOL_RESULT_LIMIT - 200
        if len(text) > room:
            part = text[:room].rsplit("\n", 1)[0] or text[:room]
            last = start + part.count("\n")
            text = (f"{part}\n… (truncated after line {last} of {len(lines)}: continue with start_line={last + 1})")
        return text

    def tool_write_file(self, args: dict) -> str:
        full = self._resolve_write(args.get("path"))
        content = args.get("content")
        content = "" if content is None else str(content)
        if self._outside_workspace(full):
            self._require_approval("write_file", json.dumps({"path":full,"content":content},ensure_ascii=False))
            if self._resolve_write(args.get("path")) != full:
                raise _ToolError("The target changed while awaiting permission.")
        try:
            parent = os.path.dirname(full)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(full, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
        except OSError as exc:
            raise _ToolError(f"Could not write {self._rel(full)}: {exc}")
        return f"✅ Wrote {len(content)} characters to {self._rel(full)}."

    def tool_edit_file(self, args: dict) -> str:
        full = self._resolve_write(args.get("path"))
        if self._outside_workspace(full):
            self._require_approval("edit_file", json.dumps({"path":full,"old_text":args.get("old_text"),"new_text":args.get("new_text")},ensure_ascii=False))
            if self._resolve_write(args.get("path")) != full:
                raise _ToolError("The target changed while awaiting permission.")
        try:
            # Keeps the file's encoding and line ends (a cp1251 or CRLF source used to be rewritten as damaged UTF-8/LF).
            win_system.edit_file(full, args.get("old_text"), args.get("new_text"))
        except win_system.SystemToolError as exc:
            raise _ToolError(str(exc))
        return f"✅ Edited {self._rel(full)}."

    def tool_delete_path(self, args: dict) -> str:
        full = self._resolve_write(args.get("path"))
        raw = args.get("recursive")
        recursive = raw is True or str(raw).strip().lower() in ("1", "true", "yes", "on")
        self._require_approval("delete_path", json.dumps({"path":full,"recursive":recursive},ensure_ascii=False))
        if self._resolve_write(args.get("path")) != full:
            raise _ToolError("The target changed while awaiting permission.")
        try:
            return win_system.delete_path(full, recursive=recursive)
        except win_system.SystemToolError as exc:
            raise _ToolError(str(exc))

    def tool_search_files(self, args: dict) -> str:
        query = str(args.get("query") or "").strip()
        if not query:
            raise _ToolError("Give query: the text or regular expression to find.")
        try:
            pattern = re.compile(query, re.IGNORECASE)
        except re.error:
            pattern = re.compile(re.escape(query), re.IGNORECASE)
        base = self._resolve_read(args.get("path") or ".")
        if not os.path.exists(base):
            raise _ToolError(f"Not found: {self._rel(base)}")
        limit = max(1, min(200, _as_int(args.get("max_results"), 50)))

        def walk():
            if os.path.isfile(base):
                yield base
                return
            for folder, dirnames, filenames in os.walk(base):
                dirnames[:] = sorted(d for d in dirnames if d.lower() not in _SKIP_DIRS)
                for name in sorted(filenames):
                    yield os.path.join(folder, name)

        matches: list[str] = []
        scanned = 0
        note = ""
        deadline = time.monotonic() + SEARCH_TIME_LIMIT
        for path in walk():          # lazily: a search from C:\\ used to list the whole disk before the first match
            if len(matches) >= limit or self._stopping():
                break
            if scanned >= SEARCH_FILE_LIMIT or time.monotonic() > deadline:
                note = (f"… (stopped after {scanned} text files, the rest of the folder was NOT searched: give a "
                        "narrower path)")
                break
            if not _looks_text(path):
                continue
            scanned += 1
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as handle:
                    for number, line in enumerate(handle, 1):
                        if pattern.search(line):
                            matches.append(f"{self._rel(path)}:{number}: {line.strip()[:300]}")
                            if len(matches) >= limit:
                                break
            except OSError:
                continue
        return "\n".join(([] if matches else ["No matches."]) + matches + ([note] if note else []))

    def tool_find_files(self, args: dict) -> str:
        import fnmatch
        pattern = str(args.get("pattern") or "").strip().replace("\\", "/")
        if not pattern:
            raise _ToolError("Give pattern: a glob such as **/*.cpp.")
        base = self._resolve_read(args.get("path") or ".")
        if not os.path.isdir(base):
            raise _ToolError(f"Not a folder: {self._rel(base)}")
        bare = "/" not in pattern
        found: list[str] = []
        for folder, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d.lower() not in _SKIP_DIRS)
            for name in sorted(filenames):
                rel = os.path.relpath(os.path.join(folder, name), base).replace("\\", "/")
                if fnmatch.fnmatch(name if bare else rel, pattern) or (
                        pattern.startswith("**/") and fnmatch.fnmatch(rel, pattern[3:])):
                    found.append(self._rel(os.path.join(folder, name)))
                    if len(found) >= 300:
                        return "\n".join(found) + "\n… (more than 300 files: narrow the pattern)"
        return "\n".join(found) or "No files match."

    def tool_fetch_url(self, args: dict) -> str:
        url = str(args.get("url") or "").strip()
        if not re.match(r"^https?://", url, re.IGNORECASE):
            raise _ToolError("Give an http(s) URL.")
        limit = max(500, min(40000, _as_int(args.get("max_chars"), 12000)))
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Pixie heavy agent)",
                                                       "Accept": "text/html,text/plain,application/json"})
        try:
            cancel = (lambda: self._stopping()) if self.job is not None else None
            if cancel is not None:
                raw = _fetch_cancellable(request, 30.0, cancel)[:3_000_000]
                ctype = ""
            else:
                with _urlopen(request, 30.0) as response:
                    raw = response.read(3_000_000)
                    ctype = str(response.headers.get("Content-Type") or "") if hasattr(response, "headers") else ""
        except OpenRouterError as exc:
            if exc.code == "cancelled":
                raise _ToolError("cancelled by the user")
            raise _ToolError(exc.message)
        except urllib.error.HTTPError as exc:
            raise _ToolError(f"HTTP {exc.code} for {url}")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if self._stopping():
                raise _ToolError("cancelled by the user")
            raise _ToolError(f"Could not open {url}: {getattr(exc, 'reason', exc)}")
        text = raw.decode("utf-8", "replace")
        if "html" in ctype.lower() or "<html" in text[:2000].lower():
            text = html_to_text(text)
        text = text.strip()
        return (text[:limit] + "\n… (truncated)") if len(text) > limit else (text or "(empty page)")

    def tool_run_command(self, args: dict) -> str:
        command = str(args.get("command") or "").strip()
        if not command:
            raise _ToolError("Give command: the shell command to run.")
        if not self.allow_shell:
            raise _ToolError("Shell commands are disabled for the heavy agent (openrouter_allow_shell in config.json).")
        reason = win_system.blocked_terminal_reason(command)
        if reason:
            raise _ToolError(f"Security: the command was blocked ({reason}). Do not try to work around it with "
                             "another command: tell the user this must be done by hand.")
        shell = str(args.get("shell") or "cmd").strip().lower()
        if shell not in ("cmd", "powershell", "pwsh", "ps"):
            raise _ToolError("Unknown shell: use cmd or powershell.")
        cwd_raw = str(args.get("cwd") or "").strip()
        cwd = win_system.resolve_path(cwd_raw, self.root) if cwd_raw else (self.root or os.path.expanduser("~"))
        if not os.path.isdir(cwd):
            raise _ToolError(f"Working folder not found: {cwd}")
        timeout = max(5, min(600, _as_int(args.get("timeout"), 120)))
        cwd = os.path.realpath(cwd)
        self._require_approval("run_command", json.dumps({"shell":shell,"cwd":cwd,"timeout":timeout,"command":command},ensure_ascii=False))
        # Do not let a path change between displaying and running the request.
        original = win_system.resolve_path(cwd_raw, self.root) if cwd_raw else (self.root or os.path.expanduser("~"))
        if os.path.realpath(original) != cwd or not os.path.isdir(cwd):
            raise _ToolError("The working directory changed while awaiting permission.")
        output = tempfile.TemporaryFile()
        try:
            if shell in ("powershell", "pwsh", "ps"):
                proc = subprocess.Popen(claude_agent.encoded_powershell(command), cwd=cwd,
                                        stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                        env=claude_agent.scrub_env(), creationflags=CREATE_NO_WINDOW)
            else:
                proc = subprocess.Popen(command, shell=True, cwd=cwd, stdin=subprocess.DEVNULL,
                                        stdout=output, stderr=subprocess.STDOUT, env=claude_agent.scrub_env(),
                                        creationflags=CREATE_NO_WINDOW)
        except OSError as exc:
            output.close()
            raise _ToolError(f"Could not start the command: {exc}")
        if self.job is not None:
            self.job.proc = proc
        started = time.monotonic()
        cancelled = timed_out = False
        try:
            while proc.poll() is None:
                if self._stopping():
                    cancelled = True
                    _kill_tree(proc)
                    break
                if time.monotonic() - started > timeout:
                    timed_out = True
                    _kill_tree(proc)
                    break
                time.sleep(0.15)
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
        finally:
            if self.job is not None:
                self.job.proc = None
        output.seek(0)
        text = win_system._console_output(output.read())
        output.close()
        tail = text[-8000:].strip()
        if cancelled:
            return "❌ cancelled by the user"
        if timed_out:
            return f"⏱ The command did not finish in {timeout} s and was stopped.\n{tail}".strip()
        prefix = "" if proc.returncode == 0 else "\u274c "
        return f"{prefix}exit code {proc.returncode}\n{tail}".strip()

    # ------------------------------------------------------------------ dispatch
    def call(self, name: str, args: Any) -> str:
        """Runs one tool call from the model. Tool problems come back as ❌ text, never as exceptions."""
        args = args if isinstance(args, dict) else {}
        if self._stopping():
            return "❌ cancelled by the user"
        if name in LOCAL_TOOL_NAMES:
            try:
                return str(getattr(self, "tool_" + name)(args))[:TOOL_RESULT_LIMIT]
            except _ToolError as exc:
                return f"❌ {exc}"
            except Exception as exc:
                return f"❌ {name}: {exc}"
        if self.mcp is not None and name in self.mcp.tool_names:
            try:
                # OpenRouter is a model API, not an IDE process. Its desktop or arbitrary-code MCP tools
                # also need explicit approval. Ordinary Unreal editor operations stay in the normal workflow.
                sensitive = name in {"execute_unreal_python", "kill_process", "open_app", "open_url", "type_text", "press_key", "window_control", "unreal_mcp"} or (name == "clipboard" and args.get("action") != "read")
                if sensitive:
                    self._require_approval(name, json.dumps(args, ensure_ascii=False, indent=2))
                if self._stopping():
                    raise _ToolError("cancelled by the user")
                return self.mcp.call_tool(name, args)[:TOOL_RESULT_LIMIT]
            except _ToolError as exc:
                return "\u274c " + str(exc)
            except OpenRouterError as exc:
                return f"❌ {name}: {exc.message}"
            except Exception as exc:
                return f"❌ {name}: {exc}"
        return f"❌ Unknown tool: {name}"


def html_to_text(html: str) -> str:
    """A web page → readable text: scripts/styles dropped, tags removed, entities decoded, blank runs squeezed."""
    import html as _html
    text = re.sub(r"(?is)<(script|style|noscript|svg|head)\b.*?</\1>", " ", html)
    text = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6]|tr|pre|section|article)>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = _html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def _kill_tree(proc) -> None:
    try:
        from job_manager import kill_tree
        kill_tree(proc)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Running one task (called inside a job thread)
# ---------------------------------------------------------------------------

def _parse_arguments(raw: Any) -> tuple[dict, str]:
    """tool_calls[].function.arguments → (dict, error). Some models send a dict, most send JSON text."""
    if raw is None or raw == "":
        return {}, ""
    if isinstance(raw, dict):
        return raw, ""
    try:
        value = json.loads(str(raw))
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}, "❌ The tool arguments were not valid JSON. Send a JSON object as function.arguments."
    if not isinstance(value, dict):
        return {}, "❌ The tool arguments must be a JSON object."
    return value, ""


def _args_text(raw: Any) -> str:
    if isinstance(raw, str):
        return raw
    try:
        return json.dumps(raw if raw is not None else {}, ensure_ascii=False)
    except (TypeError, ValueError):
        return "{}"


def _describe_call(name: str, args: dict) -> str:
    """A short progress line: what the model is doing right now ('read_file Source/Hero.cpp')."""
    target = ""
    for key in ("path", "command", "query"):
        if args.get(key):
            target = str(args.get(key))
            break
    return f"{name} {target}".strip()[:160]


def _last_step(job) -> str:
    try:
        return str(job.progress[-1]) if job.progress else "none"
    except Exception:
        return "none"


def _spoken_error(exc: OpenRouterError, model: str) -> str:
    """An OpenRouter failure as one sentence Pixie can say and act on."""
    messages = {
        "auth": "OpenRouter did not accept the API key (HTTP 401). On the Pixie home screen open the second-brain "
                "card and save a new OpenRouter key.",
        "credits": "OpenRouter refused the task: not enough credits on the OpenRouter balance (HTTP 402).",
        "no_tools": f"OpenRouter model {model} cannot call tools, so it cannot work on a project. Choose a different "
                    "model on the Pixie home screen second-brain card.",
        "model": f"OpenRouter model {model} was not found. Choose a different model on the Pixie home screen "
                 "second-brain card.",
        "rate_limit": "OpenRouter rate limit reached (HTTP 429). Wait a little and ask again.",
        "bad_request": f"OpenRouter rejected the request ({exc.message}).",
        "server": f"OpenRouter had a server error ({exc.message}). Try again a bit later.",
        "network": "Could not reach OpenRouter. Check the internet connection (or VPN) and try again.",
        "timeout": "OpenRouter did not answer in time. Try again.",
        "mcp": f"Pixie's Unreal tools could not be reached ({exc.message}).",
    }
    return messages.get(exc.code, f"OpenRouter error: {exc.message}")


def _event(job, kind: str, text: str = "", **extra) -> None:
    """Transcript entry for the console; a job without add_event (old tests, fakes) is simply skipped."""
    add = getattr(job, "add_event", None)
    if callable(add):
        try:
            add(kind, text, **extra)
        except Exception:
            pass


def _inbox(job) -> list[str]:
    take = getattr(job, "take_messages", None)
    if callable(take):
        try:
            return list(take())
        except Exception:
            return []
    return []


def compact_history(messages: list[dict], budget: int = CONTEXT_BUDGET, keep_recent: int = 8) -> int:
    """Keeps a long task inside the model's context: once the history is bigger than `budget` characters,
    old tool results (all but the last `keep_recent`) are cut down to their head. Returns how many were trimmed."""
    def size() -> int:
        return sum(len(str(m.get("content") or "")) + len(json.dumps(m.get("tool_calls") or "")) + len(json.dumps(m.get("reasoning_details") or m.get("reasoning") or "")) for m in messages)

    if size() <= budget:
        return 0
    tool_indexes = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    trimmed = 0
    for i in tool_indexes[:-keep_recent] if keep_recent else tool_indexes:
        content = str(messages[i].get("content") or "")
        if len(content) > 700 and not content.endswith("[trimmed to save context]"):
            messages[i]["content"] = content[:600] + "\n… [trimmed to save context]"
            trimmed += 1
            if size() <= budget:
                break
    return trimmed


def run_task(job, model: str, prompt: str, config: dict, cwd: str, mcp: dict | None,
             add_dirs: list[str] | None = None, history: list[dict] | None = None) -> tuple[bool, str]:
    """Runs one delegated task on OpenRouter. mcp = {"url":..., "token":...} or None.

    `history`: the messages of an earlier run of the same conversation (a follow-up typed in the console);
    `prompt` is then the user's new message. Returns (ok, spoken summary) exactly like claude_agent.run_task.
    The whole conversation is kept in job.meta["_messages"] so the console can continue it later.
    """
    cfg = dict(config or {})
    model = str(model or cfg.get("openrouter_model") or "").strip()
    api_key = api_key_from(cfg)
    if not api_key:
        return False, _spoken_error(OpenRouterError("auth"), model or "?")
    if not model:
        return False, "OpenRouter has no model chosen yet. Pick one on the Pixie home screen second-brain card."
    if getattr(job, "cancel_requested", False):
        return False, "cancelled by the user"
    language = str(cfg.get("claude_reply_language") or cfg.get("openrouter_reply_language") or "English")
    timeout_min = max(0.05, float(cfg.get("openrouter_timeout_min") or cfg.get("claude_timeout_min") or 60))
    run_meta = getattr(job, "meta", {})
    run_number = getattr(job, "run_number", 1)
    budget = run_meta.get("_openrouter_budget") if isinstance(run_meta, dict) else None
    if not isinstance(budget, dict) or budget.get("run") != run_number:
        budget = {"run": run_number, "deadline": time.monotonic() + timeout_min * 60, "cost": 0.0, "turns": 0}
        if isinstance(run_meta, dict):
            run_meta["_openrouter_budget"] = budget
    deadline = budget["deadline"]
    max_turns = int(cfg.get("openrouter_max_turns") or 100)
    if max_turns <= 0:
        max_turns = 100
    max_cost = max(0.0, float(cfg.get("openrouter_max_cost_usd") or 0))
    direct = bool(cfg.get("_direct"))
    reasoning = brain_settings.openrouter_reasoning_payload(cfg)
    selected_effort = str(cfg.get("openrouter_reasoning") or "").strip()
    if selected_effort:
        rows,_=load_models_cache()
        if not any(r.get("id")==model and r.get("reasoning_metadata") for r in rows):
            try:
                rows,_=sync_models(timeout=10.0)
            except Exception:
                rows=[]
        if selected_effort not in model_reasoning_options(model,rows=rows):
            return False, f"OpenRouter: reasoning '{selected_effort}' is not verified for {model}. Choose the model default or refresh the model catalog."

    mcp_client: McpClient | None = None
    mcp_failed = False
    cancel = lambda: bool(getattr(job, "cancel_requested", False))
    if isinstance(mcp, dict) and mcp.get("url") and mcp.get("token"):
        mcp_client = McpClient(str(mcp["url"]), str(mcp["token"]), cancel=cancel)
        try:
            mcp_client.connect()
        except OpenRouterError as exc:
            if exc.code == "cancelled":
                return False, "cancelled by the user"
            mcp_client = None
            mcp_failed = True
        except Exception:
            mcp_client = None
            mcp_failed = True
        if cancel():
            return False, "cancelled by the user"
    toolbox = Toolbox(cwd, config=cfg, add_dirs=add_dirs, mcp=mcp_client,
                      task_files=list(cfg.get("task_files") or []), job=job)
    tools = list(LOCAL_TOOLS) + (list(mcp_client.tools) if mcp_client else [])
    final_rule = (FINAL_DIRECT if direct else FINAL_SPOKEN).format(language=language)
    system = SYSTEM_PROMPT.format(model=model, agent_label="OpenRouter", task_id=getattr(job, "id", 0),
                                  final_rule=final_rule)
    try:
        import content_tools
        system += "\n" + content_tools.brain_prompt_current()
    except Exception:
        pass
    user_text = prompt
    if mcp_failed:
        user_text += ("\nNOTE: the Unreal editor tools are not available in this task (Pixie's MCP endpoint did "
                      "not answer).\n")
    if history:
        messages = [dict(m) for m in history if isinstance(m, dict)]
        if messages and messages[0].get("role") == "system":
            messages[0] = {"role": "system", "content": system}
        else:
            messages.insert(0, {"role": "system", "content": system})
        messages.append({"role": "user", "content": user_text})
    else:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user_text}]
    tool_count = len(mcp_client.tool_names) if mcp_client else 0
    _event(job, "system", f"{model} · " + (f"{len(LOCAL_TOOLS)} local tools + {tool_count} Unreal tools"
                                          if mcp_client else f"{len(LOCAL_TOOLS)} local tools, Unreal tools offline"))

    meta = getattr(job, "meta", None)
    if not isinstance(meta, dict):
        meta = {}
    total_cost = 0.0
    prompt_tokens = completion_tokens = 0
    turns = 0

    def close_pending_calls(items: list[dict]) -> None:
        """Maintain an OpenAI-compatible history even after an interrupted tool batch."""
        i=0
        while i<len(items):
            entry=items[i]
            i+=1
            if entry.get("role")!="assistant" or not entry.get("tool_calls"):
                continue
            calls=entry["tool_calls"]
            j=i
            answered=set()
            while j<len(items) and items[j].get("role")=="tool":
                answered.add(items[j].get("tool_call_id"))
                j+=1
            missing=[{"role":"tool","tool_call_id":call["id"],"name":call.get("function",{}).get("name",""),
                      "content":"Not executed because the previous tool batch stopped."}
                     for call in calls if call.get("id") and call["id"] not in answered]
            items[j:j]=missing
            i=j+len(missing)

    # Legacy resumes can contain unfinished calls left by an earlier release.
    close_pending_calls(messages)

    def save_meta() -> None:
        try:
            meta["_messages"] = messages
            budget["cost"] += total_cost
            budget["turns"] += turns
            meta.update(model=model, prompt_tokens=int(meta.get("prompt_tokens") or 0) + prompt_tokens,
                        completion_tokens=int(meta.get("completion_tokens") or 0) + completion_tokens,
                        turns=int(meta.get("turns") or 0) + turns)
            spent = float(meta.get("cost_usd") or 0) + total_cost
            meta["cost_usd"] = round(spent, 6) if spent else None
        except Exception:
            pass

    def stop(ok: bool, text: str) -> tuple[bool, str]:
        close_pending_calls(messages)
        save_meta()
        return ok, text

    failures={}
    recent=[]
    completed=[]
    while budget["turns"] + turns < max_turns:
        if max_cost > 0 and budget["cost"] + total_cost >= max_cost:
            return stop(False, f"OpenRouter stopped the task: the per-task cost limit of ${max_cost:.2f} was reached. No further tool calls were made.")
        if cancel():
            return stop(False, "cancelled by the user")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return stop(False, f"OpenRouter did not finish in {int(timeout_min)} minutes and was stopped. "
                               f"Last step: {_last_step(job)}.")
        for text in _inbox(job):
            recent.clear()
            failures.clear()
            messages.append({"role": "user", "content": "Message from the user (typed in the Pixie console): " + text})
        compact_history(messages)
        turns += 1
        try:
            data = chat_completion(model, messages, tools, api_key, timeout=min(remaining, REQUEST_TIMEOUT),
                                   cancel=cancel, reasoning=reasoning)
            if cancel():
                return stop(False, "cancelled by the user")
            result = extract_completion(data)
        except OpenRouterError as exc:
            if exc.code == "cancelled":
                return stop(False, "cancelled by the user")
            if exc.code == "auth":
                forget_status()
            spoken = _spoken_error(exc, model)
            _event(job, "error", spoken)
            return stop(False, spoken)
        usage = result["usage"]
        prompt_tokens += _as_int(usage.get("prompt_tokens"), 0)
        completion_tokens += _as_int(usage.get("completion_tokens"), 0)
        cost = usage.get("cost")
        if isinstance(cost, (int, float)) and cost > 0:
            total_cost += float(cost)
        # The provider has already billed this response. Check it before any side effects or success report.
        if max_cost > 0 and budget["cost"] + total_cost >= max_cost:
            return stop(False, f"OpenRouter stopped the task: the per-task cost limit of ${max_cost:.2f} was reached. No further tool calls were made.")
        if time.monotonic() >= deadline:
            return stop(False, "OpenRouter exceeded its task time limit; no further tool calls were made.")
        if result.get("reasoning"):
            _event(job, "thinking", result["reasoning"][:EVENT_TEXT_LIMIT])

        calls, content = result["tool_calls"], result["content"]
        reasoning_replay = {}
        if result.get("reasoning_details") is not None:
            reasoning_replay["reasoning_details"] = result["reasoning_details"]
        elif result.get("reasoning_replay") is not None:
            reasoning_replay["reasoning"] = result["reasoning_replay"]
        if not calls:
            reason=result["finish_reason"].lower()
            if reason in {"error","content_filter","length"} or not content.strip():
                final = content.strip() or "OpenRouter returned no complete answer."
                final += f" (Incomplete result: {reason or 'empty response'}.)"
                messages.append({"role":"assistant", "content":content or final, **reasoning_replay})
                return stop(False, final)
            if getattr(job, "inbox", None):
                # The user typed something while the model was writing its final answer: keep going.
                messages.append({"role": "assistant", "content": content or "", **reasoning_replay})
                _event(job, "assistant", content)
                continue
            final = content.strip()
            if mcp_failed:
                final += " (The Unreal tools were not available to OpenRouter in this task.)"
            messages.append({"role": "assistant", "content": content or final, **reasoning_replay})
            return stop(True, final)
        if content.strip():
            _event(job, "assistant", content.strip())
        assistant_calls = [{
            "id": call["id"] or f"call_{turns}_{index}", "type": "function",
            "function": {"name": call["name"], "arguments": _args_text(call["arguments"])},
        } for index, call in enumerate(calls)]
        messages.append({"role": "assistant", "content": content or None, "tool_calls": assistant_calls, **reasoning_replay})
        for call in assistant_calls:
            if cancel():
                return stop(False, "cancelled by the user")
            name = call["function"]["name"]
            args, arg_error = _parse_arguments(call["function"]["arguments"])
            step = _describe_call(name, args)
            if step:
                try:
                    job.add_progress(step)
                except Exception:
                    pass
            _event(job, "tool", step or name, name=name, tool_id=call["id"], args=_args_text(args)[:EVENT_TEXT_LIMIT])
            text = arg_error or toolbox.call(name, args)
            text = str(text)
            failed = bool(arg_error or text.lstrip().startswith(("\u274c", "\u26d4", "Error:")) or re.match(r"exit code (?!0(?:\s|$))-?\d+", text.lstrip()))
            _event(job, "tool_result", text[:EVENT_TEXT_LIMIT], name=name, tool_id=call["id"], error=failed)
            messages.append({"role": "tool", "tool_call_id": call["id"], "name": name,
                             "content": text[:TOOL_RESULT_LIMIT]})
            signature=(name,hash(call["function"]["arguments"]),hash(text))
            recent=(recent+[signature])[-12:]
            if any(len(recent)>=3*n and recent[-n:]==recent[-2*n:-n]==recent[-3*n:-2*n] for n in range(1,5)):
                return stop(False,f"Stopped a repeated tool loop at {name}. Partial result only. "
                            f"Recent replies: {', '.join(completed[-8:])}. Completion unverified.")
            if failed:
                if "Permission not granted" in text[:160]:
                    return stop(False, f"Stopped at {name}: permission not granted. No further actions were attempted.")
                failure_key=(name,call["function"]["arguments"])
                failures[failure_key]=failures.get(failure_key,0)+1
                if name.endswith("generate_asset") or failures[failure_key]>=2:
                    return stop(False,f"Stopped at {name}: {text[:250]}. Prior tool replies: {', '.join(completed[-8:]) or 'none'}. Completion unverified.")
            else:
                completed.append(name)
                failures.clear()
            if cancel():
                return stop(False, "cancelled by the user")
    return stop(False, f"OpenRouter stopped after {max_turns} steps without a final answer. "
                       f"Partial result only. Recent tool replies: {', '.join(completed[-8:]) or 'none'}. Completion unverified. "
                       f"Last step: {_last_step(job)}.")
