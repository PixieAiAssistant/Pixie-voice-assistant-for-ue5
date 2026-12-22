"""Model and reasoning choices for the second brain (Claude Code, Codex CLI, Gemini CLI, OpenCode, OpenRouter).

One source for the home card, the second-brain chat window and the command builders, so the UI, the saved
config and the real CLI flags/API fields can never drift apart. Empty string always means "provider default"
(safe: nothing is passed and the user's plan/limits behave as before).
"""

from __future__ import annotations

from typing import Any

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
        ("gemini-3.1-flash-lite-preview", None, "Gemini 3.1 Flash-Lite"),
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
    ],
    "gemini": [
        ("", "brain_reasoning_default", "Default (model)"),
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
_GEMINI_LEVEL = {"low": "LOW", "medium": "MEDIUM", "high": "HIGH"}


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
    return normalize_reasoning("opencode", (config or {}).get("opencode_reasoning"))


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
    level = normalize_reasoning("gemini", reasoning)
    if not level:
        return {}
    chosen = str(model or "").strip()
    targets = [chosen] if chosen else ["auto", "auto-gemini-2.5", "auto-gemini-3"]
    overrides = []
    for target in targets:
        if _gemini_family(target) == "3":
            thinking = {"thinkingLevel": _GEMINI_LEVEL[level]}
        else:
            thinking = {"thinkingBudget": _GEMINI_BUDGET[level]}
        overrides.append({
            "match": {"model": target},
            "modelConfig": {"generateContentConfig": {"thinkingConfig": thinking}},
        })
    return {"overrides": overrides}


def gemini_is_orchestrator(config: dict | None) -> bool:
    """True when Gemini CLI runs its Auto model (which routes Pro/Flash by itself)."""
    model = str((config or {}).get("gemini_model") or "").strip().lower()
    return model in ("", "auto", "auto-gemini-3", "auto-gemini-2.5")
