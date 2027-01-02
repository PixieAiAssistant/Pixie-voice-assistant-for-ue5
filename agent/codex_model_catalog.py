"""Read-only Codex model catalog and per-model reasoning capability discovery.

Uses the installed app-server model/list RPC; no thread or model turn is created.
The picker catalog is not proof of subscription entitlement or remaining limits.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
import subprocess
import threading
import time

_LABELS = {
    "off": ("brain_reasoning_off", "Off"), "none": ("brain_reasoning_off", "Off"),
    "minimal": ("brain_reasoning_minimal", "Minimal"), "low": ("brain_reasoning_low", "Low"),
    "medium": ("brain_reasoning_medium", "Medium"), "high": ("brain_reasoning_high", "High"),
    "xhigh": ("brain_reasoning_xhigh", "Extra high"), "max": ("brain_reasoning_max", "Max"),
    "ultra": ("brain_reasoning_ultra", "Ultra"), "persistent": ("brain_reasoning_persistent_conditional", "Persistent (availability depends on account)"),
}
_DEFAULT = ("", "brain_reasoning_default", "Default (model)")
# OpenAI Help Center, "Choosing a model in ChatGPT", Reasoning levels in ChatGPT and Codex:
# https://help.openai.com/en/articles/20001354-choosing-a-model-in-chatgpt
# Ultra is documented on personal Pro, not Plus, Free or Go. Managed seats have additional rules.
_NO_ULTRA_PLANS = frozenset({"plus", "free", "go"})
_PRO_PLANS = frozenset({"pro", "prolite", "promax"})
_CACHE_TTL = 300.0
_cache_lock = threading.Lock()
_cache = {}


@dataclass(frozen=True)
class Model:
    id: str
    model: str
    display_name: str
    default: bool
    hidden: bool
    reasoning: tuple[str, ...]
    default_reasoning: str


@dataclass(frozen=True)
class Catalog:
    models: tuple[Model, ...]
    fetched_at: float
    plan_type: str = ""  # only account/read planType; no user IDs, email or credentials

    def find(self, model="") -> Model | None:
        raw = str(model or "").strip()
        if raw:
            return next((entry for entry in self.models if raw in (entry.id, entry.model)), None)
        return next((entry for entry in self.models if entry.default and not entry.hidden), None)

    def _plan_model(self, entry):
        # The documented personal Free/Go Codex rollout lists Luna, not the paid Astra/Sol/Terra families.
        # Managed workspace seat permissions remain unknown; do not infer them from the plan label.
        return bool(entry) and (self.plan_type not in {"free","go"} or "luna" in entry.model.lower())

    def model_options(self):
        return [("", "brain_model_default", "Default (account)"), *(
            (entry.model, None, entry.display_name) for entry in self.models if not entry.hidden and self._plan_model(entry))]

    def efforts(self, model="") -> tuple[str, ...]:
        entry = self.find(model)
        return tuple(effort for effort in entry.reasoning if not (effort == "ultra" and self.plan_type in _NO_ULTRA_PLANS)) if self._plan_model(entry) else ()

    def reasoning_options(self, model=""):
        options = [_DEFAULT]
        for effort in self.efforts(model):
            if effort == "ultra" and self.plan_type not in _PRO_PLANS:
                options.append((effort, "brain_reasoning_ultra_conditional", "Ultra (availability depends on account)"))
            else:
                options.append((effort, *_LABELS.get(effort, (None, effort.title()))))
        return options

    def validate(self, model, effort):
        if model and not self.find(model):
            raise ValueError(f"Codex model {model!r} is not in this CLI's available catalog.")
        if model and not self._plan_model(self.find(model)):
            raise ValueError(f"Codex model {model!r} is outside the documented {self.plan_type.title()} plan model selection; choose Luna or the account default.")
        effort = str(effort or "").strip().lower()
        if effort == "ultra" and self.plan_type in _NO_ULTRA_PLANS:
            raise ValueError(f"Codex Ultra is not included in the documented {self.plan_type.title()} plan. Select another supported reasoning level, such as Max, or use an eligible account.")
        if effort and effort not in self.efforts(model):
            model_name = (self.find(model).display_name if self.find(model) else str(model or "default model"))
            supported = ", ".join(self.efforts(model)) or "not reported"
            raise ValueError(f"Codex {model_name} does not advertise reasoning {effort!r}; available: {supported}.")
        return effort


def parse_catalog(data, *, plan_type="") -> Catalog:
    models = []
    seen = set()
    for value in data:
        if not isinstance(value, dict):
            continue
        ident = value.get("id")
        model = value.get("model") or ident
        if not isinstance(ident, str) or not isinstance(model, str) or not model or model in seen:
            continue
        seen.add(model)
        efforts = []
        for entry in value.get("supportedReasoningEfforts") or []:
            effort = entry.get("reasoningEffort") if isinstance(entry, dict) else None
            if isinstance(effort, str) and effort and effort not in efforts:
                efforts.append(effort)
        models.append(Model(ident, model, str(value.get("displayName") or model), bool(value.get("isDefault")),
                           bool(value.get("hidden")), tuple(efforts), str(value.get("defaultReasoningEffort") or "")))
    if not models:
        raise ValueError("Codex returned an empty model catalog")
    return Catalog(tuple(models), time.monotonic(), str(plan_type or "").strip().lower())


def read(client, *, include_hidden=False) -> Catalog:
    """Use an already initialized native app-server client; follows opaque pagination."""
    from codex_interactive import ProtocolError
    plan_type = ""
    try:
        response = client.request("account/read", {"refreshToken": False})
        account = response.get("account") or {}
        if isinstance(account, dict) and account.get("type") == "chatgpt":
            value = account.get("planType")
            if isinstance(value, str):
                plan_type = value
        del response, account  # do not retain email, workspace or token metadata
    except ProtocolError:
        # Older/custom providers may not expose account metadata. Never infer their plan.
        pass
    data = []
    cursors = set()
    cursor = None
    for _ in range(20):
        params = {"limit": 100, "includeHidden": include_hidden}
        if cursor:
            params["cursor"] = cursor
        result = client.request("model/list", params)
        rows = result.get("data")
        if not isinstance(rows, list):
            raise ValueError("Codex model/list returned invalid data")
        data.extend(rows)
        cursor = result.get("nextCursor")
        if cursor is None:
            return parse_catalog(data, plan_type=plan_type)
        if not isinstance(cursor, str) or not cursor or cursor in cursors:
            raise ValueError("Codex model catalog pagination did not advance")
        cursors.add(cursor)
    raise ValueError("Codex model catalog contains too many pages")


def _key(config, cli):
    from cli_brains import auth_mode, find_cli
    cli = cli or find_cli("codex", config)
    if not cli:
        return None
    try:
        modified = os.stat(cli).st_mtime_ns
    except OSError:
        modified = None
    return (os.path.normcase(os.path.abspath(cli)), modified, auth_mode("codex", config),
            os.environ.get("CODEX_HOME"), os.environ.get("USERPROFILE"))


def cached(config=None, cli=None, *, allow_stale=False) -> Catalog | None:
    """Never starts a subprocess. Safe for GUI rendering; refresh separately in a worker."""
    key = _key(config or {}, cli)
    with _cache_lock:
        entry = _cache.get(key)
    if entry and (allow_stale or time.monotonic() - entry.fetched_at <= _CACHE_TTL):
        return entry
    return None


def remember(catalog, config=None, cli=None):
    key = _key(config or {}, cli)
    if key:
        with _cache_lock:
            # Keep bounded memory. Account credentials are not copied into the cache.
            if len(_cache) >= 16 and key not in _cache:
                _cache.pop(next(iter(_cache)))
            _cache[key] = catalog


def refresh(config=None, cli=None, *, timeout=20.0, popen=subprocess.Popen) -> Catalog:
    """Read actual installed CLI model metadata, not defaults guessed by Pixie."""
    from cli_brains import child_env, find_cli
    from codex_interactive import Client, command
    config = dict(config or {})
    cli = cli or find_cli("codex", config)
    if not cli:
        raise RuntimeError("Codex CLI is not installed")
    # Model settings are deliberately ignored for metadata discovery.
    config.pop("codex_model", None)
    config.pop("codex_reasoning", None)
    process = popen(command(cli, config, None), env=child_env("codex", config),
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    class MetadataJob:
        cancel_requested = False
    client = Client(MetadataJob(), process, time.monotonic() + max(1.0, float(timeout)), lambda *a, **k: None)
    try:
        client.request("initialize", {"clientInfo": {"name": "pixie_ai_assistant", "title": "Pixie", "version": "2.3.8"},
                                      "capabilities": {"experimentalApi": False, "requestAttestation": False}})
        client.send({"method": "initialized"})
        catalog = read(client)
        remember(catalog, config, cli)
        return catalog
    finally:
        client.close()


def forget_catalog():
    with _cache_lock:
        _cache.clear()
