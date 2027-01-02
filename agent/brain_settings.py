"""Model and reasoning choices for the second brain (Claude Code, Codex CLI, Gemini CLI, OpenCode, OpenRouter).

One source for the home card, the second-brain chat window and the command builders, so the UI, the saved
config and the real CLI flags/API fields can never drift apart. Empty string always means "provider default"
(safe: nothing is passed and the user's plan/limits behave as before).
"""

from __future__ import annotations

from typing import Any
import threading
import time

PROVIDERS = ("claude", "codex", "gemini", "opencode", "openrouter")

# (value saved in config, localization key or None, English fallback label)
MODEL_OPTIONS: dict[str, list[tuple[str, str | None, str]]] = {
    "claude": [
        ("", "brain_model_default", "Default (account)"),
        ("opus", None, "Claude Opus"),
        ("sonnet", None, "Claude Sonnet"),
        ("haiku", None, "Claude Haiku"),
        ("fable", None, "Claude Fable"),
        ("opusplan", None, "Claude OpusPlan"),
    ],
    "codex": [
        ("", "brain_model_default", "Default (account)"),
        ("gpt-6.2-sol", None, "GPT-6.2 Sol"),
        ("gpt-6.1-terra", None, "GPT-6.1 Terra"),
        ("gpt-6.3-astra", None, "GPT-6.3 Astra"),
        ("gpt-6-luna", None, "Luna"),
    ],
    "gemini": [
        ("", "brain_model_gemini_auto", "Auto (orchestrator)"),
        ("auto-gemini-3", "brain_model_gemini_auto3", "Auto (Gemini 3)"),
        ("auto-gemini-2.5", "brain_model_gemini_auto25", "Auto (Gemini 2.5)"),
        ("gemini-3.1-pro-preview", None, "Gemini 3.1 Pro"),
        ("gemini-3.1-flash-lite", None, "Gemini 3.1 Flash-Lite"),
        ("gemini-2.5-pro", None, "Gemini 2.5 Pro"),
        ("gemini-2.5-flash", None, "Gemini 2.5 Flash"),
        ("gemini-2.5-flash-lite", None, "Gemini 2.5 Flash-Lite"),
    ],
    # OpenCode takes any model the user connected there as provider/model (set in its own picker on the card);
    # the only built-in choice is "let OpenCode choose".
    "opencode": [
        ("", "brain_model_opencode_default", "Default (OpenCode)"),
    ],
    "openrouter": [],
}

# (value, localization key or None, English fallback label); the order is the Codex slider order.
REASONING_OPTIONS: dict[str, list[tuple[str, str | None, str]]] = {
    "claude": [
        ("", "brain_reasoning_default", "Default (model)"),
        ("low", "brain_reasoning_low", "Low"),
        ("medium", "brain_reasoning_medium", "Medium"),
        ("high", "brain_reasoning_high", "High"),
        ("xhigh", "brain_reasoning_xhigh", "Extra high"),
        ("max", "brain_reasoning_max", "Max"),
    ],
    "codex": [
        ("", "brain_reasoning_default", "Default (model)"),
        ("low", "brain_reasoning_low", "Low"),
        ("medium", "brain_reasoning_medium", "Medium"),
        ("high", "brain_reasoning_high", "High"),
        ("xhigh", "brain_reasoning_xhigh", "Extra high"),
        ("max", "brain_reasoning_max", "Max"),
        ("ultra", "brain_reasoning_ultra", "Ultra"),
        ("persistent", "brain_reasoning_persistent", "Persistent"),
    ],
    "gemini": [
        ("", "brain_reasoning_default", "Default (model)"),
        ("minimal", "brain_reasoning_minimal", "Minimal"),
        ("low", "brain_reasoning_low", "Low"),
        ("medium", "brain_reasoning_medium", "Medium"),
        ("high", "brain_reasoning_high", "High"),
    ],
    # OpenCode calls these model variants (provider-specific effort: see `opencode models` / the docs).
    "opencode": [
        ("", "brain_reasoning_default", "Default (model)"),
        ("minimal", "brain_reasoning_minimal", "Minimal"),
        ("low", "brain_reasoning_low", "Low"),
        ("medium", "brain_reasoning_medium", "Medium"),
        ("high", "brain_reasoning_high", "High"),
        ("max", "brain_reasoning_max", "Max"),
    ],
    "openrouter": [
        ("", "brain_reasoning_default", "Default (model)"),
        ("off", "brain_reasoning_off", "Off"),
        ("minimal", "brain_reasoning_minimal", "Minimal"),
        ("low", "brain_reasoning_low", "Low"),
        ("medium", "brain_reasoning_medium", "Medium"),
        ("high", "brain_reasoning_high", "High"),
        ("xhigh", "brain_reasoning_xhigh", "Extra high"),
        ("max", "brain_reasoning_max", "Max"),
    ],
}

# Gemini CLI thinking settings: 2.5 models take a token budget, Gemini 3 models a thinking level.
_GEMINI_BUDGET = {"low": 1024, "medium": 4096, "high": 8192}
_GEMINI_LEVEL = {"minimal":"MINIMAL", "low": "LOW", "medium": "MEDIUM", "high": "HIGH"}


def model_key(provider: str) -> str:
    return f"{provider}_model"


def reasoning_key(provider: str) -> str:
    return f"{provider}_reasoning"


def normalize_reasoning(provider: str, value: Any) -> str:
    """Only a value offered for this provider is accepted; anything else means the provider default."""
    raw = str(value or "").strip().lower()
    allowed = {v for v, _key, _fallback in REASONING_OPTIONS.get(provider, [])}
    return raw if raw in allowed else ""


def choice_label(entry: tuple[str, str | None, str], lang: str = "en") -> str:
    _value, key, fallback = entry
    if key:
        try:
            from localization import _ as _loc
            text = _loc(key, lang)
            if text and text != key:
                return text
        except Exception:
            pass
    return fallback


def model_label(provider: str, value: Any, lang: str = "en") -> str:
    raw = str(value or "").strip()
    for entry in MODEL_OPTIONS.get(provider, []):
        if entry[0] == raw:
            return choice_label(entry, lang)
    return raw or choice_label(MODEL_OPTIONS.get(provider, [("", None, "")])[0], lang)


def reasoning_label(provider: str, value: Any, lang: str = "en") -> str:
    raw = normalize_reasoning(provider, value)
    for entry in REASONING_OPTIONS.get(provider, []):
        if entry[0] == raw:
            return choice_label(entry, lang)
    return choice_label(REASONING_OPTIONS.get(provider, [("", None, "")])[0], lang)


def claude_effort(config: dict | None) -> str:
    return normalize_reasoning("claude", (config or {}).get("claude_reasoning"))


def codex_effort(config: dict | None) -> str:
    return normalize_reasoning("codex", (config or {}).get("codex_reasoning"))


def gemini_reasoning(config: dict | None) -> str:
    return normalize_reasoning("gemini", (config or {}).get("gemini_reasoning"))


def opencode_variant(config: dict | None) -> str:
    """The OpenCode model variant for the saved reasoning level ('' = the model's own default)."""
    # Native ACP verifies the model-specific variant. Do not normalize its opaque identifier
    # to a different effort or silently drop a provider-advertised option.
    return str((config or {}).get("opencode_reasoning") or "").strip()


def openrouter_reasoning_payload(config: dict | None) -> dict | None:
    """The OpenRouter `reasoning` request object for the saved level, or None for the model default."""
    level = normalize_reasoning("openrouter", (config or {}).get("openrouter_reasoning"))
    if not level:
        return None
    if level == "off":
        return {"enabled": False}
    return {"effort": level}


def _gemini_family(model: str) -> str:
    """'3' for Gemini 3 (thinkingLevel), '2.5' otherwise (thinkingBudget)."""
    low = str(model or "").lower()
    if "gemini-3" in low or low.startswith("auto-gemini-3") or low == "gemini-3":
        return "3"
    return "2.5"


def gemini_model_configs(model: Any, reasoning: Any) -> dict:
    """The `modelConfigs` block for Gemini CLI's settings file (empty dict = provider default).

    The thinking budget/level is written as an override for the chosen model (or for the Auto aliases when no
    model is chosen), so Gemini CLI applies it to the main conversation only and keeps its own defaults for
    internal helper calls.
    """
    # Auto may switch families; the 2.5 family uses a numeric budget, not named effort.
    # Expose only concrete Gemini 3+ model levels documented by Google.
    from acp_brains import gemini_levels
    chosen=str(model or "").strip()
    level=str(reasoning or "").strip().lower()
    if not level or level not in gemini_levels(chosen):
        return {}
    return {"overrides":[{"match":{"model":chosen},"modelConfig":{"generateContentConfig":{"thinkingConfig":{"thinkingLevel":_GEMINI_LEVEL[level]}}}}]}



def gemini_is_orchestrator(config: dict | None) -> bool:
    """True when Gemini CLI runs its Auto model (which routes Pro/Flash by itself)."""
    model = str((config or {}).get("gemini_model") or "").strip().lower()
    return model in ("", "auto", "auto-gemini-3", "auto-gemini-2.5")


# Verified capability menus. Static tables above are label vocabulary / compatibility only.
# Call refresh_catalog on a worker; rendering and clicks use cached information only.

_catalog_attempts = {}
_catalog_lock = threading.Lock()


def clear_catalog_attempts():
    with _catalog_lock:
        _catalog_attempts.clear()


def refresh_catalog(provider: str, config: dict, cli=None):
    key=(provider,str(cli or ""),str(config.get(model_key(provider)) or ""),str(config.get(provider+"_auth") or ""))
    now=time.monotonic()
    with _catalog_lock:
        if now-_catalog_attempts.get(key,-1e9)<30:
            return None
        _catalog_attempts[key]=now
    try:
        if provider == "codex":
            import codex_model_catalog as c
            return c.cached(config,cli) or c.refresh(config,cli)
        if provider == "claude":
            import claude_agent as c
            return c.cached_model_catalog(config,cli) or c.refresh_model_catalog(config,cli)
        if provider == "opencode":
            import acp_brains as c
            return c.cached(config,cli) or c.refresh(config,cli)
        if provider == "gemini":
            import acp_brains as c
            return c.gemini_cached(config,cli) or c.gemini_refresh(config,cli)
        if provider == "openrouter":
            import openrouter_agent as c
            return c.sync_models()
    except Exception:
        # Never invent a model or effort when a catalog cannot be read.
        return None
    return None


def model_choices(provider: str, config: dict) -> list[tuple[str,str|None,str]]:
    default=MODEL_OPTIONS.get(provider,[("","brain_model_default","Default (account)")])[0] if provider!="openrouter" else ("","brain_model_default","Default (account)")
    try:
        if provider == "codex":
            import codex_model_catalog as c
            catalog=c.cached(config)
            if catalog:
                return catalog.model_options()
        if provider == "claude":
            import claude_agent as c
            catalog=c.cached_model_catalog(config)
            if catalog:
                return catalog.model_options()
        if provider in ("opencode","gemini"):
            import acp_brains as c
            catalog=c.cached(config) if provider=="opencode" else c.gemini_cached(config)
            if catalog:
                return [default]+[(v,None,label) for v,label in catalog.get("models",[]) if v]
    except Exception:
        pass
    return [default]


def _effort_entry(value: str, fallback: str|None=None):
    label = next((row for rows in REASONING_OPTIONS.values() for row in rows if row[0]==value),None)
    if label:
        return label
    if value=="none":
        return (value,"brain_reasoning_off","Off")
    return value,None,fallback or value


def reasoning_choices(provider: str, config: dict) -> list[tuple[str,str|None,str]]:
    default=REASONING_OPTIONS[provider][0] if provider in REASONING_OPTIONS else ("","brain_reasoning_default","Default (model)")
    model=str(config.get(model_key(provider)) or "").strip()
    try:
        if provider == "codex":
            import codex_model_catalog as c
            catalog=c.cached(config)
            if catalog:
                return catalog.reasoning_options(model)
        if provider == "claude":
            import claude_agent as c
            catalog=c.cached_model_catalog(config)
            if catalog:
                return [default]+[_effort_entry(v) for v in catalog.reasoning_options(model) if v]
        if provider in ("opencode","gemini"):
            import acp_brains as c
            catalog=c.cached(config) if provider=="opencode" else c.gemini_cached(config)
            if catalog:
                if provider=="gemini" and not model:
                    return [default]
                return [default]+[_effort_entry(v,label) for v,label in catalog.get("efforts",{}).get(model or catalog.get("default_model"),[]) if v]
        if provider == "openrouter":
            import openrouter_agent as c
            return [default]+[_effort_entry(v) for v in c.model_reasoning_options(model)]
    except Exception:
        pass
    return [default]


def selected_reasoning(provider: str, config: dict) -> str:
    value=str(config.get(reasoning_key(provider)) or "").strip()
    return value if value in {v for v,_,_ in reasoning_choices(provider,config)} else ""


def selected_reasoning_label(provider: str,config: dict, lang="en"):
    raw=str(config.get(reasoning_key(provider)) or "").strip()
    choices=reasoning_choices(provider,config)
    for entry in choices:
        if entry[0]==raw:
            return choice_label(entry,lang)
    if raw:
        from localization import _ as loc
        return loc("brain_reasoning_unverified",lang,level=raw)
    return choice_label(choices[0],lang)
