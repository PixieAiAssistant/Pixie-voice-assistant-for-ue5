"""onboarding.py: Pixie's animated first-run welcome wizard
+ a quick settings screen (Quick Settings) for editing later.

Shown once on first install. First-run steps:
  0. UI/conversation language (drop-down)
  1. Welcome + theme choice (light/dark): the selected button is highlighted
  2. AI provider + API key (only Gemini is available for now) + how to get a key
  3. Assistant name, voice, personality, project type
  4. UE project path (+ how to enable Remote Execution) + design doc (optional)
  5. Summary screen

If onboarding is already done, the "Settings" button in the dashboard (app_shell.py)
opens NOT this animated wizard from scratch but the compact QuickSettingsWindow:
one screen listing all saved parameters (labeled fields,
drop-downs) that can be edited and saved without going
through all the steps again.

All texts come from localization.py in the language from config.json. Choosing a language
on the first step redraws the step right away; in the settings the new language is applied
after "Save" (the window is rebuilt).

All data is saved to config.json through config_loader.update_config().
Nothing requires the user to edit files by hand.
"""

from __future__ import annotations

import shutil
import threading
import webbrowser
from pathlib import Path
from tkinter import filedialog

import customtkinter as ctk

import licensing
import ui_theme as theme
from config_loader import BASE_DIR, LIVE_MODELS, load_config, resolve_live_model, save_config
from presets import (
    AI_PROVIDERS,
    DEFAULT_PERSONALITY,
    DEFAULT_PROJECT_TYPE,
    DEFAULT_PROVIDER,
    DEFAULT_UI_LANGUAGE,
    GEMINI_VOICES,
    PERSONALITY_PRESETS,
    PROJECT_TYPES,
    UI_LANGUAGES,
)
from localization import _ as _loc, live_model_choice, personality_desc, personality_label, project_label, translate_reason

# One window shape for the whole app (ui_theme.APP_W x APP_H, the home screen's): the wizard and the settings
# used to open landscape (800x620) and wide (640x720) next to the portrait home window.
WINDOW_W, WINDOW_H = theme.APP_W, theme.APP_H
SETTINGS_W, SETTINGS_H = theme.APP_W, theme.APP_H
WINDOW_SIZE = f"{WINDOW_W}x{WINDOW_H}"
SETTINGS_WINDOW_SIZE = f"{SETTINGS_W}x{SETTINGS_H}"


# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------

def _paste_entry(master, **kwargs) -> ctk.CTkEntry:
    """CTkEntry with paste/copy that is guaranteed to work (Ctrl+V/C/X, right-click menu)."""
    kwargs["corner_radius"] = theme.PILL
    kwargs.setdefault("height", 36)
    kwargs.setdefault("font", theme.FONT_BODY)
    entry = ctk.CTkEntry(master, **kwargs)
    theme.enable_paste(entry)
    return entry


FREE_GREEN = ("#1f9d45", "#30d158")
FREE_SOFT = ("#e6f6eb", "#15291c")
FREE_EDGE = ("#bfe6cb", "#24452f")


def free_key_note(master, lang: str) -> ctk.CTkFrame:
    """A short, noticeable line next to the Gemini key: the key and the model cost nothing.
    A green "FREE" capsule + one sentence, on a soft green strip (wizard and settings)."""
    box = ctk.CTkFrame(master, fg_color=FREE_SOFT, corner_radius=12, border_width=1, border_color=FREE_EDGE)
    ctk.CTkLabel(box, text=_loc("free_badge", lang), font=theme.FONT_CAPS, text_color="#ffffff",
                 fg_color=FREE_GREEN, corner_radius=9, height=20).pack(anchor="w", padx=12, pady=(10, 4), ipadx=8)
    theme.autowrap(ctk.CTkLabel(box, text=_loc("free_key_note", lang), font=theme.FONT_BODY,
                                text_color=theme.COLOR_TEXT, justify="left", anchor="w"),
                   pad=28).pack(anchor="w", fill="x", padx=12, pady=(0, 10))
    return box


def _language_labels() -> dict[str, str]:
    """Shown label → language key. The flag emoji are dropped: Tk on Windows draws them as the bare
    letters "GB", "RU"… in front of the name."""
    return {theme.clean_label(info["label"]): key for key, info in UI_LANGUAGES.items()}


def _language_label(key: str) -> str:
    return theme.clean_label(UI_LANGUAGES.get(key, UI_LANGUAGES[DEFAULT_UI_LANGUAGE])["label"])


def _theme_labels(lang: str) -> dict[str, str]:
    """Theme key → label, in the picker's order: System, Light, Dark."""
    return {"system": _loc("system_btn", lang), "light": _loc("light_btn", lang), "dark": _loc("dark_btn", lang)}


def _saved_theme(data: dict) -> str:
    value = str(data.get("theme") or "system").strip().lower()
    return value if value in theme.THEMES else "system"


def _lang_of(data: dict) -> str:
    lang = data.get("language", DEFAULT_UI_LANGUAGE)
    return lang if lang in UI_LANGUAGES else DEFAULT_UI_LANGUAGE


def _provider_label(key: str, lang: str) -> str:
    info = AI_PROVIDERS[key]
    name = str(info["label"]).replace(" (coming soon)", "")
    return name if info.get("enabled") else f"{name} ({_loc('coming_soon', lang)})"


def _provider_options(lang: str) -> dict[str, str]:
    """List label → provider key."""
    return {_provider_label(key, lang): key for key in AI_PROVIDERS}


def _personality_options(lang: str) -> dict[str, str]:
    return {personality_label(key, lang): key for key in PERSONALITY_PRESETS}


def _project_options(lang: str) -> dict[str, str]:
    return {project_label(key, lang): key for key in PROJECT_TYPES}


def _gdd_display(path: str, lang: str) -> str:
    # The settings start with "./gdd.pdf" whether there is such a file or not: a new user was told it was attached.
    return _loc("gdd_attached", lang, name=Path(path).name) if _gdd_exists(path) else _loc("gdd_none", lang)


def _gdd_exists(path: str) -> bool:
    return bool(path) and (BASE_DIR / path).is_file()


def _gdd_filetypes(lang: str):
    return [(_loc("filetype_pdf_txt", lang), "*.pdf *.txt"), (_loc("filetype_all", lang), "*.*")]


def _license_status_text(status, lang: str) -> str:
    plan = getattr(status, "plan", "") or ""
    expiry = getattr(status, "expiry", "") or ""
    text = _loc("license_active", lang, plan=plan)
    if expiry:
        text += _loc("license_expires", lang, date=expiry[:10])
    return text


# ---------------------------------------------------------------------------
# Steps of the full wizard (first run)
# ---------------------------------------------------------------------------

class _StepFrame(ctk.CTkFrame):
    """Base step container: title + subtitle + content area."""

    def __init__(self, master, title: str, subtitle: str = ""):
        super().__init__(master, fg_color="transparent")
        # The title wraps too: the window is narrow now and "Verbinde Unreal Engine" must not run off its edge.
        theme.autowrap(ctk.CTkLabel(self, text=theme.clean_label(title), font=theme.FONT_TITLE,
                                    text_color=theme.COLOR_TEXT, anchor="w", justify="left"),
                       pad=8).pack(anchor="w", fill="x", pady=(0, 6))
        if subtitle:
            theme.autowrap(ctk.CTkLabel(
                self, text=subtitle, font=theme.FONT_BODY, text_color=theme.COLOR_TEXT_DIM,
                justify="left", anchor="w",
            ), pad=8).pack(fill="x", anchor="w", pady=(0, 20))
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True)

    def validate(self) -> str | None:
        """Return None if everything is fine, otherwise an error text."""
        return None

    def save(self, data: dict) -> None:
        pass


class LanguageStep(_StepFrame):
    """First screen: choosing the UI/conversation language (drop-down).

    When a language is chosen, the step (and the navigation buttons) are redrawn in it right away.
    """

    def __init__(self, master, data: dict, on_language_change=None):
        lang = _lang_of(data)
        super().__init__(master, _loc("lang_step_title", lang), _loc("lang_step_subtitle", lang))
        self._on_language_change = on_language_change
        ctk.CTkLabel(
            self.body, text=_loc("lang_picker_label", lang), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT,
        ).pack(anchor="w")
        self._label_to_key = _language_labels()
        self._labels = list(self._label_to_key)
        self.lang_var = ctk.StringVar(value=_language_label(lang))
        theme.option_menu(
            self.body, values=self._labels, variable=self.lang_var, width=320, command=self._picked,
        ).pack(anchor="w", fill="x", pady=(4, 18))

    def _picked(self, label: str) -> None:
        if self._on_language_change:
            self._on_language_change(self._label_to_key.get(label, DEFAULT_UI_LANGUAGE))

    def save(self, data: dict) -> None:
        data["language"] = self._label_to_key.get(self.lang_var.get(), DEFAULT_UI_LANGUAGE)


class WelcomeStep(_StepFrame):
    def __init__(self, master, data: dict):
        lang = _lang_of(data)
        super().__init__(master, _loc("welcome_title", lang), _loc("welcome_subtitle", lang))
        ctk.CTkLabel(
            self.body, text=_loc("theme_picker_label", lang), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT,
        ).pack(anchor="w")
        self.theme_var = ctk.StringVar(value=_saved_theme(data))
        self._theme_labels = _theme_labels(lang)
        self.theme_switch = theme.segmented(
            self.body, values=list(self._theme_labels.values()), width=320,
            command=lambda label: self._pick(next(k for k, v in self._theme_labels.items() if v == label)),
        )
        self.theme_switch.pack(anchor="w", fill="x", pady=(4, 10))
        self._refresh_buttons()

    def _pick(self, val: str):
        self.theme_var.set(val)
        theme.apply_theme(val)
        self._refresh_buttons()

    def _refresh_buttons(self):
        """The selected theme is highlighted in the pill toggle."""
        self.theme_switch.set(self._theme_labels.get(self.theme_var.get(), self._theme_labels["system"]))

    def save(self, data: dict) -> None:
        data["theme"] = self.theme_var.get()


class ApiKeyStep(_StepFrame):
    def __init__(self, master, data: dict):
        lang = _lang_of(data)
        self._lang = lang
        super().__init__(master, _loc("api_step_title", lang), _loc("api_step_subtitle", lang))
        # One column (the window is portrait now): free note, provider, model, key, where to get it.
        free_key_note(self.body, lang).pack(anchor="w", fill="x", pady=(0, 16))
        provider_col = ctk.CTkFrame(self.body, fg_color="transparent")
        provider_col.pack(anchor="w", fill="x", pady=(0, 14))
        model_col = ctk.CTkFrame(self.body, fg_color="transparent")
        model_col.pack(anchor="w", fill="x", pady=(0, 14))

        ctk.CTkLabel(
            provider_col, text=_loc("api_provider_label", lang), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT,
        ).pack(anchor="w")
        self._provider_map = _provider_options(lang)
        current_provider = data.get("ai_provider", DEFAULT_PROVIDER)
        if current_provider not in AI_PROVIDERS:
            current_provider = DEFAULT_PROVIDER
        self.provider_var = ctk.StringVar(value=_provider_label(current_provider, lang))
        menu = theme.option_menu(provider_col, values=list(self._provider_map), variable=self.provider_var, width=260)
        menu.pack(anchor="w", fill="x", pady=(4, 0))

        ctk.CTkLabel(
            model_col, text=_loc("live_model_label", lang),
            font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT,
        ).pack(anchor="w")
        self._initial_model = resolve_live_model(data.get("live_model"))
        self.live_model_var = ctk.StringVar(value=live_model_choice(self._initial_model, lang))
        theme.option_menu(
            model_col, values=[live_model_choice(m, lang) for m in LIVE_MODELS], variable=self.live_model_var,
            width=260,
        ).pack(anchor="w", fill="x", pady=(4, 0))
        theme.autowrap(ctk.CTkLabel(
            model_col, text=_loc("live_model_hint", lang), font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM,
            justify="left", anchor="w",
        ), pad=4).pack(anchor="w", fill="x", pady=(4, 0))

        ctk.CTkLabel(
            self.body, text=_loc("api_key_label_onboard", lang), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT,
        ).pack(anchor="w")
        # show="•" by default, but pasting (Ctrl+V/right-click) always works: see ui_theme.enable_paste.
        self.key_entry = _paste_entry(
            self.body, width=260, show="•", placeholder_text=_loc("api_key_placeholder", lang),
            corner_radius=theme.RADIUS,
        )
        self.key_entry.pack(anchor="w", fill="x", pady=(4, 6))
        if data.get("gemini_api_key"):
            self.key_entry.insert(0, data["gemini_api_key"])

        self.show_var = ctk.BooleanVar(value=False)

        def _toggle_show():
            self.key_entry.configure(show="" if self.show_var.get() else "•")

        ctk.CTkCheckBox(
            self.body, text=_loc("show_key_check", lang), variable=self.show_var, command=_toggle_show,
            font=theme.FONT_SMALL,
        ).pack(anchor="w", pady=(0, 16))

        help_url = AI_PROVIDERS[DEFAULT_PROVIDER]["key_help_url"]
        info_card = theme.card(self.body)
        info_card.pack(anchor="w", fill="x", pady=(4, 0))
        theme.autowrap(ctk.CTkLabel(
            info_card, text=_loc('key_help_text', lang), font=theme.FONT_BODY,
            text_color=theme.COLOR_TEXT_DIM, justify="left", anchor="w",
        ), pad=32).pack(anchor="w", fill="x", padx=16, pady=(12, 4))
        ctk.CTkButton(
            info_card, text=_loc("open_ai_studio", lang), fg_color="transparent",
            text_color=theme.ACCENT_2, hover_color=theme.COLOR_CONTROL, anchor="w",
            command=lambda: webbrowser.open(help_url),
        ).pack(anchor="w", padx=8, pady=(0, 10))

    def validate(self) -> str | None:
        if not self.key_entry.get().strip():
            return _loc("api_key_required", self._lang)
        return None

    def save(self, data: dict) -> None:
        data["ai_provider"] = self._provider_map.get(self.provider_var.get(), DEFAULT_PROVIDER)
        data["live_model"] = resolve_live_model(self.live_model_var.get())
        if data["live_model"] != self._initial_model:
            data["live_model_user_set"] = True
        data["gemini_api_key"] = self.key_entry.get().strip()


class IdentityStep(_StepFrame):
    def __init__(self, master, data: dict):
        lang = _lang_of(data)
        self._lang = lang
        super().__init__(master, _loc("identity_title", lang), _loc("identity_subtitle", lang))
        left = ctk.CTkFrame(self.body, fg_color="transparent")
        left.pack(fill="x")
        right = ctk.CTkFrame(self.body, fg_color="transparent")
        right.pack(fill="x")

        ctk.CTkLabel(left, text=_loc("name_label", lang), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT).pack(anchor="w")
        self.name_entry = _paste_entry(
            left, width=280, corner_radius=theme.RADIUS, placeholder_text=_loc("name_placeholder", lang),
        )
        self.name_entry.pack(anchor="w", fill="x", pady=(4, 16))
        self.name_entry.insert(0, data.get("assistant_name", "Pixie"))

        ctk.CTkLabel(left, text=_loc("voice_label_onboard", lang), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT).pack(anchor="w")
        self.voice_var = ctk.StringVar(value=data.get("voice_name", GEMINI_VOICES[0]))
        theme.option_menu(left, values=GEMINI_VOICES, variable=self.voice_var, width=280).pack(
            anchor="w", fill="x", pady=(4, 16))

        ctk.CTkLabel(
            left, text=_loc("personality_label_onboard", lang), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT,
        ).pack(anchor="w")
        self._personality_map = _personality_options(lang)
        current_personality = data.get("personality", DEFAULT_PERSONALITY)
        if current_personality not in PERSONALITY_PRESETS:
            current_personality = DEFAULT_PERSONALITY
        self.personality_var = ctk.StringVar(value=personality_label(current_personality, lang))
        theme.option_menu(left, values=list(self._personality_map), variable=self.personality_var, width=280).pack(
            anchor="w", fill="x", pady=(4, 4)
        )
        self.personality_desc = theme.autowrap(ctk.CTkLabel(
            left, text="", font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM, justify="left", anchor="w"
        ), pad=4)
        self.personality_desc.pack(anchor="w", fill="x", pady=(0, 16))

        def _update_desc(*_):
            key = self._personality_map.get(self.personality_var.get())
            if key:
                self.personality_desc.configure(text=personality_desc(key, lang))

        self.personality_var.trace_add("write", _update_desc)
        _update_desc()

        ctk.CTkLabel(
            right, text=_loc("project_label_onboard", lang), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT,
        ).pack(anchor="w")
        self._project_map = _project_options(lang)
        current_project = data.get("project_type", DEFAULT_PROJECT_TYPE)
        if current_project not in PROJECT_TYPES:
            current_project = DEFAULT_PROJECT_TYPE
        self.project_var = ctk.StringVar(value=project_label(current_project, lang))
        for label in self._project_map:
            ctk.CTkRadioButton(
                right, text=label, variable=self.project_var, value=label, font=theme.FONT_BODY,
            ).pack(anchor="w", pady=6)

    def validate(self) -> str | None:
        if not self.name_entry.get().strip():
            return _loc("name_required", self._lang)
        return None

    def save(self, data: dict) -> None:
        data["assistant_name"] = self.name_entry.get().strip() or "Pixie"
        data["voice_name"] = self.voice_var.get()
        data["personality"] = self._personality_map.get(self.personality_var.get(), DEFAULT_PERSONALITY)
        data["project_type"] = self._project_map.get(self.project_var.get(), DEFAULT_PROJECT_TYPE)


class UnrealSetupStep(_StepFrame):
    def __init__(self, master, data: dict):
        lang = _lang_of(data)
        self._lang = lang
        super().__init__(master, _loc("ue_step_title", lang), _loc("ue_step_subtitle", lang))
        ctk.CTkLabel(
            self.body, text=_loc("ue_folder_label_onboard", lang), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT,
        ).pack(anchor="w")
        path_row = ctk.CTkFrame(self.body, fg_color="transparent")
        path_row.pack(anchor="w", fill="x", pady=(4, 4))
        ctk.CTkButton(
            path_row, text=_loc("browse_btn", lang), width=90, corner_radius=theme.PILL,
            fg_color=theme.COLOR_CONTROL, hover_color=theme.COLOR_CONTROL_HOVER,
            text_color=theme.COLOR_TEXT,
            command=self._browse_folder,
        ).pack(side="right", padx=(8, 0))
        self.path_entry = _paste_entry(path_row, width=200, corner_radius=theme.RADIUS,
                                       placeholder_text="D:/Projects/MyGame")
        self.path_entry.pack(side="left", fill="x", expand=True)
        self.path_entry.insert(0, data.get("ue_project_path", ""))

        info_card = theme.card(self.body)
        info_card.pack(anchor="w", fill="x", pady=(16, 16))
        theme.autowrap(ctk.CTkLabel(
            info_card, text=_loc("ue_help_text", lang),
            font=theme.FONT_BODY, text_color=theme.COLOR_TEXT_DIM, justify="left", anchor="w",
        ), pad=32).pack(anchor="w", fill="x", padx=16, pady=12)

        ctk.CTkLabel(
            self.body, text=_loc("gdd_label_onboard", lang), font=theme.FONT_LABEL,
            text_color=theme.COLOR_TEXT,
        ).pack(anchor="w")
        gdd_row = ctk.CTkFrame(self.body, fg_color="transparent")
        gdd_row.pack(anchor="w", fill="x", pady=(4, 4))
        ctk.CTkButton(
            gdd_row, text=_loc("gdd_upload_btn", lang), width=90, corner_radius=theme.PILL,
            fg_color=theme.COLOR_CONTROL, hover_color=theme.COLOR_CONTROL_HOVER,
            text_color=theme.COLOR_TEXT,
            command=self._browse_gdd,
        ).pack(side="right", padx=(12, 0))
        self.gdd_label = theme.autowrap(ctk.CTkLabel(
            gdd_row, text=_gdd_display(data.get("gdd_path", ""), lang), font=theme.FONT_BODY,
            text_color=theme.COLOR_TEXT_DIM, justify="left", anchor="w",
        ), pad=110, minimum=80)
        self.gdd_label.pack(side="left", fill="x", expand=True)

        self._gdd_path_value = data.get("gdd_path", "")

    def _browse_folder(self):
        folder = filedialog.askdirectory(title=_loc("select_ue_folder", self._lang))
        if folder:
            self.path_entry.delete(0, "end")
            self.path_entry.insert(0, folder)

    def _browse_gdd(self):
        file_path = filedialog.askopenfilename(
            title=_loc("select_gdd", self._lang),
            filetypes=_gdd_filetypes(self._lang),
        )
        if not file_path:
            return
        try:
            dest_name = "gdd" + Path(file_path).suffix.lower()
            dest_path = BASE_DIR / dest_name
            shutil.copy(file_path, dest_path)
            self._gdd_path_value = f"./{dest_name}"
            # EXPLICIT confirmation: green color + check mark + a temporary
            # "Document attached successfully" banner under the field.
            self.gdd_label.configure(
                text=_gdd_display(self._gdd_path_value, self._lang), text_color=theme.COLOR_SUCCESS,
            )
            self._show_gdd_confirmation()
        except OSError as exc:
            self.gdd_label.configure(text=_loc("gdd_fail", self._lang, error=exc), text_color=theme.COLOR_DANGER)

    def _show_gdd_confirmation(self):
        """A short-lived green confirmation banner under the Upload… button"""
        if getattr(self, "_gdd_confirm_label", None) is not None:
            try:
                self._gdd_confirm_label.destroy()
            except Exception:
                pass
        self._gdd_confirm_label = ctk.CTkLabel(
            self.body, text=_loc("gdd_success", self._lang), font=theme.FONT_SMALL,
            text_color=theme.COLOR_SUCCESS,
        )
        self._gdd_confirm_label.pack(anchor="w", pady=(0, 8))

        def _remove():
            if getattr(self, "_gdd_confirm_label", None) is not None:
                try:
                    self._gdd_confirm_label.destroy()
                except Exception:
                    pass
                self._gdd_confirm_label = None

        self.after(3500, _remove)

    def save(self, data: dict) -> None:
        data["ue_project_path"] = self.path_entry.get().strip()
        data["gdd_path"] = self._gdd_path_value


class CursorStep(_StepFrame):
    """The optional cursor control: one button, everything else happens in the background. "Next" skips it."""

    def __init__(self, master, data: dict):
        lang = _lang_of(data)
        super().__init__(master, _loc("cursor_title", lang), _loc("cursor_step_sub", lang))
        from cursor_ui import CursorOffer
        CursorOffer(self.body, data).pack(fill="x")


class SummaryStep(_StepFrame):
    def __init__(self, master, data: dict):
        lang = _lang_of(data)
        super().__init__(master, _loc("summary_title", lang), _loc("summary_subtitle", lang))
        card = theme.card(self.body)
        card.pack(fill="both", expand=True)
        rows = [
            (_loc("language_row", lang), _language_label(lang)),
            (_loc("theme_label", lang), theme.clean_label(_theme_labels(lang)[_saved_theme(data)])),
            (_loc("assistant_row", lang), data.get("assistant_name", "Pixie")),
            (_loc("voice_row", lang), data.get("voice_name", "Aoede")),
            (_loc("personality_row", lang), personality_label(data.get("personality", DEFAULT_PERSONALITY), lang)),
            (_loc("project_row", lang), project_label(data.get("project_type", DEFAULT_PROJECT_TYPE), lang)),
            (_loc("ue_path_row", lang), data.get("ue_project_path") or _loc("not_set", lang)),
            (_loc("gdd_path_row", lang), Path(data["gdd_path"]).name if _gdd_exists(data.get("gdd_path", "")) else _loc("not_attached", lang)),
        ]
        for label, value in rows:
            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", padx=16, pady=6)
            ctk.CTkLabel(row, text=label, font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT_DIM, width=130,
                         wraplength=126, anchor="w", justify="left").pack(side="left", anchor="n")
            # A long project path wrapped nowhere and ran past the card: it wraps at the card's width now.
            theme.autowrap(ctk.CTkLabel(row, text=str(value), font=theme.FONT_BODY, text_color=theme.COLOR_TEXT,
                                        anchor="w", justify="left"), pad=150).pack(side="left", fill="x", expand=True)


class OnboardingWizard(ctk.CTk):
    """The full animated wizard: shown ONLY on first run
    (when onboarding_complete=False in config.json). Editing the
    settings of an already configured app goes through QuickSettingsWindow below."""

    def __init__(self):
        super().__init__()
        self.data = load_config()
        self.title(_loc("wizard_title", _lang_of(self.data)))
        self.minsize(theme.APP_MIN_W, theme.APP_MIN_H)
        self.resizable(True, True)
        theme.center_window(self, WINDOW_W, WINDOW_H)
        theme.set_window_icon(self)

        theme.apply_theme(_saved_theme(self.data))
        self.configure(fg_color=theme.COLOR_BG)
        theme.style_frame(self)

        self.step_classes = [LanguageStep, WelcomeStep, ApiKeyStep, IdentityStep, UnrealSetupStep, CursorStep,
                             SummaryStep]
        self.step_index = 0
        self.current_step: _StepFrame | None = None

        outer = ctk.CTkFrame(self, fg_color="transparent")
        outer.pack(fill="both", expand=True, padx=(theme.APP_PAD_X, 0), pady=(18, 16))
        edge = (0, theme.APP_PAD_X)              # everything but the scrolling column, whose bar lives in this margin

        # Top: the panel's status dot + the name, a thin progress line and "2 / 6".
        top = ctk.CTkFrame(outer, fg_color="transparent")
        top.pack(fill="x", padx=edge)
        orb = theme.StatusOrb(top, size=22, bg_pair=theme.COLOR_BG)
        orb.pack(side="left")
        orb.set_state("starting")
        ctk.CTkLabel(top, text="Pixie", font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT).pack(side="left", padx=(6, 0))
        self.step_counter = ctk.CTkLabel(top, text="", font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_FAINT)
        self.step_counter.pack(side="right")
        self.progress = ctk.CTkProgressBar(outer, height=3, corner_radius=2)
        self.progress.pack(fill="x", padx=edge, pady=(12, 22))

        # The navigation is packed (side=bottom) before the content: with a long translation or a small
        # screen the step scrolls, and Back/Next always stay visible instead of being pushed off the window.
        nav = ctk.CTkFrame(outer, fg_color="transparent")
        nav.pack(side="bottom", fill="x", padx=edge, pady=(16, 0))
        nav_line = theme.hairline(outer, padx=0)
        nav_line.pack_configure(side="bottom", padx=edge)

        self.content_area = theme.ScrollArea(outer)
        self.content_area.pack(fill="both", expand=True)

        # The error goes on its own line above the buttons: next to them it had no room in the narrow window.
        self.error_label = theme.autowrap(ctk.CTkLabel(nav, text="", font=theme.FONT_SMALL,
                                                       text_color=theme.COLOR_DANGER, justify="left", anchor="w"))
        self.error_label.pack(side="top", fill="x")
        self.back_btn = theme.button(nav, "", "ghost", width=110, command=self._go_back)
        self.back_btn.pack(side="left")
        self.next_btn = theme.button(nav, "", "primary", width=150, command=self._go_next)
        self.next_btn.pack(side="right")

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        # Enter = Next (Finish on the last step).
        theme.bind_shortcut(self, "<Return>", self._go_next)
        theme.bind_shortcut(self, "<KP_Enter>", self._go_next)
        self._render_step()

    def _clear_content(self):
        for widget in self.content_area.winfo_children():
            widget.destroy()

    def _on_language_change(self, lang: str):
        """The language was chosen on the first step: redraw everything in it right away."""
        self.data["language"] = lang
        self.title(_loc("wizard_title", lang))
        self._render_step()

    def _render_step(self):
        self._clear_content()
        self.error_label.configure(text="")
        step_cls = self.step_classes[self.step_index]
        if step_cls is LanguageStep:
            self.current_step = step_cls(self.content_area, self.data, on_language_change=self._on_language_change)
        else:
            self.current_step = step_cls(self.content_area, self.data)
        self.current_step.pack(fill="both", expand=True)
        self.content_area.scroll_to_top()
        self.progress.set((self.step_index + 1) / len(self.step_classes))
        self.step_counter.configure(text=f"{self.step_index + 1} / {len(self.step_classes)}")
        lang = _lang_of(self.data)
        self.back_btn.configure(
            text=_loc("back_btn", lang), state="normal" if self.step_index > 0 else "disabled",
        )
        is_last = self.step_index == len(self.step_classes) - 1
        self.next_btn.configure(text=_loc("finish_btn", lang) if is_last else _loc("next_btn", lang))

    def _go_back(self):
        if self.current_step:
            self.current_step.save(self.data)
        if self.step_index > 0:
            self.step_index -= 1
            self._render_step()

    def _go_next(self):
        if self.current_step:
            error = self.current_step.validate()
            if error:
                self.error_label.configure(text=error)
                return
            self.current_step.save(self.data)

        if self.step_index < len(self.step_classes) - 1:
            self.step_index += 1
            self._render_step()
        else:
            self._finish()

    def _finish(self):
        self.data["onboarding_complete"] = True
        save_config(self.data)
        self.destroy()

    def _on_close(self):
        # If the user closed the window with the X before finishing the first run,
        # save what they already entered but do NOT mark onboarding as complete,
        # so the wizard shows again on the next launch (otherwise the user
        # would be left with an incomplete config.json and no way to finish setting it up).
        if self.current_step:
            self.current_step.save(self.data)
        save_config(self.data)
        self.destroy()


# ---------------------------------------------------------------------------
# Quick Settings: compact editing screen for an already configured app
# ---------------------------------------------------------------------------

class QuickSettingsPage(ctk.CTkFrame):
    """The settings screen, shown INSIDE the home window ("Settings" on the home screen) once onboarding is done.

    Unlike OnboardingWizard, this is ONE scrollable screen with all
    saved parameters at once (labeled fields and drop-downs),
    with no step-by-step "Next →". The user does not have to go through the whole animated
    setup from scratch to change, say, just the voice or the theme.

    It used to be a window of its own: the home window was destroyed, the settings window was built (each control
    popping in one after another) and on Close the home window was built again from scratch. As a page it swaps
    with the home column in place, like the second-brain connection pages.

    on_back(): leave without saving (asks first when there are unsaved edits);
    on_saved(data, language_changed): Save was pressed and config.json is written — the host goes back home.

    The Pixie Pro license is the first section: the key is what people paste most often.
    """

    def __init__(self, master, on_back=None, on_saved=None):
        super().__init__(master, fg_color="transparent")
        self.data = load_config()
        self._lang = _lang_of(self.data)
        self._on_back_cb = on_back
        self._on_saved_cb = on_saved
        self._closed = False
        L = self._t
        self.saved = False
        self.reopen = False  # True → the language changed: the host redraws everything in the new language

        outer = self
        edge = (0, theme.APP_PAD_X)              # the host leaves the right margin to the page (SETTINGS_PAD)

        # Top bar like the home screen: the status dot + the title on the left.
        head = ctk.CTkFrame(outer, fg_color="transparent")
        head.pack(fill="x", padx=edge, pady=(0, 2))
        orb = theme.StatusOrb(head, size=22, bg_pair=theme.COLOR_BG)
        orb.pack(side="left")
        orb.set_state("ready")
        theme.autowrap(ctk.CTkLabel(head, text=L("settings_title"), font=theme.FONT_TITLE,
                                    text_color=theme.COLOR_TEXT, anchor="w", justify="left"),
                       pad=40).pack(side="left", fill="x", expand=True, padx=(8, 0))
        theme.autowrap(ctk.CTkLabel(
            outer, text=L("settings_subtitle"),
            font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM, justify="left", anchor="w",
        )).pack(anchor="w", fill="x", padx=edge, pady=(6, 14))

        # Save/Close are packed (side=bottom) before the list so they never leave a short window.
        nav = ctk.CTkFrame(outer, fg_color="transparent")
        nav.pack(side="bottom", fill="x", padx=edge, pady=(14, 0))
        theme.hairline(outer, padx=0).pack_configure(side="bottom", padx=edge)

        # ScrollArea, not a bare CTkScrollableFrame: the theme switch below repaints the window live, and the
        # plain frame kept the old theme's colour around the cards.
        scroll = theme.ScrollArea(outer)
        scroll.pack(fill="both", expand=True)
        self._scroll = scroll
        self._built_from = dict(self.data)

        # Each settings group is a separate island, like the Pixie panel pop-ups.
        self._build_field_license(scroll)
        interface = self._island(scroll)
        self._build_field_language(interface)
        self._build_field_theme(interface)
        self._build_field_provider_and_key(self._island(scroll))
        identity = self._island(scroll)
        self._build_field_identity(identity)
        self._build_field_project(identity)
        unreal = self._island(scroll)
        self._build_field_ue(unreal)
        self._build_field_gdd(unreal)
        # Import get_audio_device_list from audio_utils (not from main, to avoid a circular import).
        # The function creates its own PyAudio inside and is guaranteed to close it.
        from audio_utils import get_audio_device_list as _gadl
        self._get_audio_device_list = _gadl
        self._build_field_audio(self._island(scroll))
        self._build_field_voice_input(self._island(scroll))

        self.status_label = theme.autowrap(ctk.CTkLabel(nav, text="", font=theme.FONT_SMALL,
                                                        text_color=theme.COLOR_SUCCESS, justify="left", anchor="w"))
        self.status_label.pack(side="top", fill="x")
        # "← Back" where Close used to be, in the same style as the second-brain pages (a link with an arrow).
        theme.button(nav, L("back_btn"), "link", height=34, width=110, command=self._on_close).pack(side="left")
        theme.button(nav, L("save_btn"), "primary", width=140, command=self._save).pack(side="right")

        # Ctrl+S saves (by the physical key: works in the Cyrillic layout too). Bound on the window while the page
        # is shown and removed in close(); Esc is routed here by the host window.
        top = self.winfo_toplevel()
        self._ctrl_bind = (top, top.bind("<Control-KeyPress>", self._on_ctrl_key, "+"))
        self.after(300, self._remember_initial)

    # The config keys this page shows: the host keeps the built page between visits (building ~240 widgets is
    # the slow part of opening it) and reuses it while none of these changed.
    SHOWN_KEYS = ("language", "theme", "ai_provider", "live_model", "gemini_api_key", "assistant_name", "voice_name",
                  "personality", "project_type", "ue_project_path", "gdd_path", "audio_input_device",
                  "audio_output_device", "mic_mode", "ptt_hotkey", "license_key")

    def shown_values(self, data: dict | None = None) -> tuple:
        data = self.data if data is None else data
        return tuple(data.get(key) for key in self.SHOWN_KEYS)

    def reusable_for(self, data: dict) -> bool:
        """True when the built page still shows exactly `data` (and holds no edits left from the last visit)."""
        if self._closed:
            return False
        try:
            return self.shown_values(data) == self.shown_values(self._built_from) and not self._has_unsaved_changes()
        except Exception:
            return False

    def reuse(self, data: dict) -> None:
        """Shown again: work on the CURRENT config (the home screen may have changed other keys meanwhile)."""
        self.data = dict(data)
        self.saved = False
        self.reopen = False
        self._license_tried = ""
        # The running Pixie may have changed keys this page does not show (volume, panel position): compared with the
        # old snapshot they looked like unsaved edits, and "Back" asked to save changes nobody had made.
        self._remember_initial()
        try:
            self.status_label.configure(text="")
            self._scroll.scroll_to_top()
        except Exception:
            pass

    def close(self):
        """The host removes the page: drop the window-wide shortcut and the widgets."""
        if self._closed:
            return
        self._closed = True
        top, funcid = getattr(self, "_ctrl_bind", (None, None))
        theme._unbind_one(top, "<Control-KeyPress>", funcid)
        try:
            self.destroy()
        except Exception:
            pass

    def _t(self, key: str, **kwargs) -> str:
        return _loc(key, self._lang, **kwargs)

    def _on_ctrl_key(self, event):
        if self._closed or not self.winfo_ismapped():
            return None                          # the page is kept hidden between visits: Ctrl+S is not for it then
        if getattr(event, "keycode", 0) == 83:   # S
            self._save()
            return "break"
        return None

    # --- Unsaved changes ---

    def _snapshot(self) -> dict:
        """What Save would write, without touching self.data (compared on Close)."""
        saved = dict(self.data)
        try:
            return dict(self._collect())
        finally:
            self.data.clear()
            self.data.update(saved)

    def _remember_initial(self):
        try:
            self._initial_snapshot = self._snapshot()
        except Exception:
            self._initial_snapshot = None

    def _has_unsaved_changes(self) -> bool:
        initial = getattr(self, "_initial_snapshot", None)
        if initial is None:
            return False
        try:
            current = self._snapshot()
        except Exception:
            return False
        return any(current.get(k) != initial.get(k) for k in set(current) | set(initial))

    # --- Field sections ---

    def _island(self, master) -> ctk.CTkFrame:
        """Island card for a settings group; returns the padded inner area."""
        card = theme.card(master)
        card.pack(fill="x", pady=(0, 12), padx=(0, 4))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=16, pady=(4, 14))
        return inner

    def _section_label(self, master, text: str, first: bool = False):
        ctk.CTkLabel(master, text=theme.clean_label(text), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT).pack(
            anchor="w", pady=(10 if first else 14, 6)
        )

    def _build_field_license(self, master):
        """Pixie Pro activation section: a card at the top with the status + key field."""
        L = self._t
        card = theme.card(master)
        card.pack(fill="x", pady=(0, 12), padx=(0, 4))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=16, pady=14)
        self._section_label(inner, L("license_section"), first=True)

        pro_status = licensing.get_license_status()
        if getattr(pro_status, "valid", False):
            status_text = _license_status_text(pro_status, self._lang)
            status_color = theme.COLOR_SUCCESS
        else:
            status_text = translate_reason(getattr(pro_status, 'reason', ''), self._lang)
            status_color = theme.COLOR_DANGER

        self._license_status_label = theme.autowrap(ctk.CTkLabel(
            inner, text=status_text, font=theme.FONT_BODY, text_color=status_color,
            justify="left", anchor="w",
        ))
        self._license_status_label.pack(anchor="w", fill="x", pady=(0, 6))

        lic_row = ctk.CTkFrame(inner, fg_color="transparent")
        lic_row.pack(anchor="w", fill="x")
        self._activate_btn = ctk.CTkButton(
            lic_row, text=L("activate_btn"), width=110, corner_radius=theme.PILL,
            fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER,
            command=self._on_activate_license,
        )
        self._activate_btn.pack(side="right", padx=(8, 0))
        self.license_entry = _paste_entry(
            lic_row, width=200, corner_radius=theme.RADIUS,
            placeholder_text=L("license_placeholder"),
        )
        self.license_entry.pack(side="left", fill="x", expand=True)
        if self.data.get("license_key"):
            self.license_entry.insert(0, self.data["license_key"])
        # Enter in the key field activates it.
        self.license_entry.bind("<Return>", lambda _e: (self._on_activate_license(), "break")[1], "+")
        self._activating = False
        self._save_after_activation = False
        self._license_tried = ""          # a typed key the server refused: the next Save goes through without it

        ctk.CTkButton(
            inner, text=L("get_license_link"), fg_color="transparent",
            text_color=theme.ACCENT_2, hover_color=theme.COLOR_CONTROL, anchor="w",
            command=lambda: webbrowser.open(licensing.PRO_PURCHASE_URL),
        ).pack(anchor="w", pady=(4, 0))

    def _on_activate_license(self):
        """Checks the entered license key and updates the status."""
        L = self._t
        if self._activating:
            return
        key = self.license_entry.get().strip()
        if not key:
            self._license_status_label.configure(text=L("license_enter_key"), text_color=theme.COLOR_DANGER)
            return

        # The network request (up to ~20 s with bad DNS) runs in a background thread so
        # the window does not freeze ("Not responding") or draw fragments of old text.
        self._activating = True
        self._activate_btn.configure(state="disabled")
        base = L("license_activating").rstrip("…. ")
        box: dict = {}

        def worker():
            try:
                box["result"] = licensing.apply_license_key(key)
            except Exception as exc:  # do not let the thread die silently
                box["error"] = exc

        threading.Thread(target=worker, daemon=True).start()

        def poll(tick=0):
            try:
                if not self.winfo_exists():
                    return
            except Exception:  # the window is already closed
                return
            if "result" not in box and "error" not in box:
                self._license_status_label.configure(
                    text=base + "." * (tick % 3 + 1), text_color=theme.COLOR_TEXT_DIM
                )
                self.after(350, poll, tick + 1)
                return
            self._activating = False
            self._activate_btn.configure(state="normal")
            self._license_tried = key
            save_after, self._save_after_activation = self._save_after_activation, False
            if "error" in box:
                self._license_status_label.configure(
                    text=str(box['error']), text_color=theme.COLOR_DANGER
                )
                return
            self._finish_activation(box["result"])
            if save_after and box["result"].valid:
                self._save()

        poll()

    def _finish_activation(self, result):
        L = self._t
        if result.valid:
            # apply_license_key saved a key already bound to this PC into config.json.
            # Sync self.data and the input field, otherwise the Save button
            # would overwrite config.json with the old value and wipe the activation.
            bound_key = licensing.current_license_key()
            self.data["license_key"] = bound_key
            self.license_entry.delete(0, "end")
            self.license_entry.insert(0, bound_key)
            self._license_status_label.configure(
                text=_license_status_text(result, self._lang), text_color=theme.COLOR_SUCCESS,
            )
            self.status_label.configure(text=L("license_activated"))
            self.after(3000, lambda: self.status_label.configure(text=""))
        else:
            self._license_status_label.configure(
                text=translate_reason(result.reason, self._lang), text_color=theme.COLOR_DANGER
            )

    def _build_field_language(self, master):
        self._section_label(master, self._t("language_label"))
        self._lang_label_to_key = _language_labels()
        self.lang_var = ctk.StringVar(value=_language_label(self._lang))
        theme.option_menu(master, values=list(self._lang_label_to_key), variable=self.lang_var, width=320).pack(
            anchor="w", fill="x")

    def _build_field_theme(self, master):
        self._section_label(master, self._t("theme_label"))
        self.theme_var = ctk.StringVar(value=_saved_theme(self.data))
        self._theme_labels = _theme_labels(self._lang)
        self.theme_switch = theme.segmented(
            master, values=list(self._theme_labels.values()), width=320,
            command=lambda label: self._pick_theme(next(k for k, v in self._theme_labels.items() if v == label)),
        )
        self.theme_switch.pack(anchor="w", fill="x")
        self._refresh_theme_buttons()

    def _pick_theme(self, val: str):
        self.theme_var.set(val)
        theme.apply_theme(val)
        self._refresh_theme_buttons()

    def _refresh_theme_buttons(self):
        self.theme_switch.set(self._theme_labels.get(self.theme_var.get(), self._theme_labels["system"]))

    def _build_field_provider_and_key(self, master):
        L = self._t
        self._section_label(master, L("ai_provider_label"))
        self._provider_label_to_key = _provider_options(self._lang)
        current_provider = self.data.get("ai_provider", DEFAULT_PROVIDER)
        if current_provider not in AI_PROVIDERS:
            current_provider = DEFAULT_PROVIDER
        self.provider_var = ctk.StringVar(value=_provider_label(current_provider, self._lang))
        theme.option_menu(
            master, values=list(self._provider_label_to_key), variable=self.provider_var, width=320,
        ).pack(anchor="w", fill="x")

        self._section_label(master, L("live_model_label"))
        self._initial_model = resolve_live_model(self.data.get("live_model"))
        self.live_model_var = ctk.StringVar(value=live_model_choice(self._initial_model, self._lang))
        theme.option_menu(master, values=[live_model_choice(m, self._lang) for m in LIVE_MODELS],
                          variable=self.live_model_var, width=320).pack(anchor="w", fill="x")
        theme.autowrap(ctk.CTkLabel(
            master, text=L("live_model_hint"), font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM,
            justify="left", anchor="w",
        ), pad=4).pack(anchor="w", fill="x", pady=(4, 0))

        self._section_label(master, L("api_key_label"))
        key_row = ctk.CTkFrame(master, fg_color="transparent")
        key_row.pack(anchor="w", fill="x")
        self.show_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            key_row, text=L("show_key"), variable=self.show_var, font=theme.FONT_SMALL,
            command=lambda: self.key_entry.configure(show="" if self.show_var.get() else "•"),
        ).pack(side="right", padx=(12, 0))
        self.key_entry = _paste_entry(key_row, width=200, show="•", corner_radius=theme.RADIUS)
        self.key_entry.pack(side="left", fill="x", expand=True)
        if self.data.get("gemini_api_key"):
            self.key_entry.insert(0, self.data["gemini_api_key"])
        free_key_note(master, self._lang).pack(anchor="w", fill="x", pady=(12, 0))

    def _build_field_identity(self, master):
        L = self._t
        self._section_label(master, L("assistant_name_label"))
        self.name_entry = _paste_entry(master, width=320, corner_radius=theme.RADIUS)
        self.name_entry.pack(anchor="w", fill="x")
        self.name_entry.insert(0, self.data.get("assistant_name", "Pixie"))

        self._section_label(master, L("voice_label"))
        self.voice_var = ctk.StringVar(value=self.data.get("voice_name", GEMINI_VOICES[0]))
        theme.option_menu(master, values=GEMINI_VOICES, variable=self.voice_var, width=320).pack(anchor="w", fill="x")

        self._section_label(master, L("personality_label"))
        self._personality_label_to_key = _personality_options(self._lang)
        current_personality = self.data.get("personality", DEFAULT_PERSONALITY)
        if current_personality not in PERSONALITY_PRESETS:
            current_personality = DEFAULT_PERSONALITY
        self.personality_var = ctk.StringVar(value=personality_label(current_personality, self._lang))
        theme.option_menu(
            master, values=list(self._personality_label_to_key),
            variable=self.personality_var, width=320,
        ).pack(anchor="w", fill="x")

    def _build_field_project(self, master):
        self._section_label(master, self._t("project_type_label"))
        self._project_label_to_key = _project_options(self._lang)
        current_project = self.data.get("project_type", DEFAULT_PROJECT_TYPE)
        if current_project not in PROJECT_TYPES:
            current_project = DEFAULT_PROJECT_TYPE
        self.project_var = ctk.StringVar(value=project_label(current_project, self._lang))
        theme.option_menu(
            master, values=list(self._project_label_to_key),
            variable=self.project_var, width=320,
        ).pack(anchor="w", fill="x")

    def _build_field_ue(self, master):
        self._section_label(master, self._t("ue_folder_label"))
        row = ctk.CTkFrame(master, fg_color="transparent")
        row.pack(anchor="w", fill="x")
        ctk.CTkButton(
            row, text=self._t("browse_btn"), width=90, corner_radius=theme.PILL,
            fg_color=theme.COLOR_CONTROL, hover_color=theme.COLOR_CONTROL_HOVER,
            text_color=theme.COLOR_TEXT,
            command=self._browse_folder,
        ).pack(side="right", padx=(8, 0))
        self.path_entry = _paste_entry(row, width=200, corner_radius=theme.RADIUS,
                                       placeholder_text="D:/Projects/MyGame")
        self.path_entry.pack(side="left", fill="x", expand=True)
        self.path_entry.insert(0, self.data.get("ue_project_path", ""))

    def _browse_folder(self):
        folder = filedialog.askdirectory(title=self._t("select_ue_folder"))
        if folder:
            self.path_entry.delete(0, "end")
            self.path_entry.insert(0, folder)

    def _build_field_gdd(self, master):
        self._section_label(master, self._t("gdd_label"))
        row = ctk.CTkFrame(master, fg_color="transparent")
        row.pack(anchor="w", fill="x")
        self._gdd_path_value = self.data.get("gdd_path", "")
        ctk.CTkButton(
            row, text=self._t("gdd_upload_btn"), width=90, corner_radius=theme.PILL,
            fg_color=theme.COLOR_CONTROL, hover_color=theme.COLOR_CONTROL_HOVER,
            text_color=theme.COLOR_TEXT,
            command=self._browse_gdd,
        ).pack(side="right", padx=(12, 0))
        self.gdd_label = theme.autowrap(ctk.CTkLabel(
            row, text=_gdd_display(self._gdd_path_value, self._lang), font=theme.FONT_BODY,
            text_color=theme.COLOR_TEXT_DIM, justify="left", anchor="w",
        ), pad=110, minimum=80)
        self.gdd_label.pack(side="left", fill="x", expand=True)

    def _browse_gdd(self):
        file_path = filedialog.askopenfilename(
            title=self._t("select_gdd"),
            filetypes=_gdd_filetypes(self._lang),
        )
        if not file_path:
            return
        try:
            dest_name = "gdd" + Path(file_path).suffix.lower()
            dest_path = BASE_DIR / dest_name
            shutil.copy(file_path, dest_path)
            self._gdd_path_value = f"./{dest_name}"
            self.gdd_label.configure(
                text=_gdd_display(self._gdd_path_value, self._lang), text_color=theme.COLOR_SUCCESS,
            )
            self.status_label.configure(text=self._t("gdd_success"))
            self.after(3500, lambda: self.status_label.configure(text=""))
        except OSError as exc:
            self.gdd_label.configure(text=self._t("gdd_fail", error=exc), text_color=theme.COLOR_DANGER)

    # --- Audio Settings ---

    def _build_field_audio(self, master):
        """Section for choosing audio input/output devices.

        Creates a temporary PyAudio to enumerate devices.
        The first item is "Default" (corresponds to null in config.json).
        """
        L = self._t
        default_item = L("audio_default")
        self._section_label(master, L("audio_section"))

        # Create a temporary PyAudio to query devices
        _p = None
        try:
            import pyaudio as _pa
            _p = _pa.PyAudio()
        except Exception:
            pass

        # --- Microphone (Input Device) ---
        ctk.CTkLabel(
            master, text=L("mic_label"), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT
        ).pack(anchor="w")
        theme.autowrap(ctk.CTkLabel(
            master, text=L("mic_hint"),
            font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM, justify="left", anchor="w",
        )).pack(anchor="w", fill="x", pady=(0, 4))

        # Build the list of microphones
        mic_items = [default_item]
        self._audio_index_map = {default_item: None}  # display_name -> index or None
        if _p is not None:
            try:
                for idx, display in self._get_audio_device_list(want_input=True):
                    mic_items.append(display)
                    self._audio_index_map[display] = idx
            except Exception:
                pass

        # Currently saved value
        current_input = self.data.get("audio_input_device")
        current_input_display = self._saved_device_display(
            current_input, default_item, mic_items, self._audio_index_map, _p)

        self.audio_input_var = ctk.StringVar(value=current_input_display)
        theme.option_menu(
            master, values=mic_items, variable=self.audio_input_var, width=240,
        ).pack(anchor="w", fill="x", pady=(0, 16))

        # --- Speakers (Output Device) ---
        ctk.CTkLabel(
            master, text=L("output_label"), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT
        ).pack(anchor="w")
        theme.autowrap(ctk.CTkLabel(
            master, text=L("output_hint"),
            font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM, justify="left", anchor="w",
        )).pack(anchor="w", fill="x", pady=(0, 4))

        spk_items = [default_item]
        self._audio_spk_map = {default_item: None}
        if _p is not None:
            try:
                for idx, display in self._get_audio_device_list(want_input=False):
                    spk_items.append(display)
                    self._audio_spk_map[display] = idx
            except Exception:
                pass

        current_output = self.data.get("audio_output_device")
        current_output_display = self._saved_device_display(
            current_output, default_item, spk_items, self._audio_spk_map, _p)

        self.audio_output_var = ctk.StringVar(value=current_output_display)
        theme.option_menu(
            master, values=spk_items, variable=self.audio_output_var, width=240,
        ).pack(anchor="w", fill="x", pady=(0, 4))

        # Release PyAudio
        if _p is not None:
            try:
                _p.terminate()
            except Exception:
                pass

    @staticmethod
    def _saved_device_display(saved, default_item, items, index_map, p_audio):
        """Label for the saved device. If it was chosen from the old (long) list and is missing
        from the new one, add an entry so that "Save" does not reset the user's choice."""
        if saved is None:
            return default_item
        for display, idx in index_map.items():
            if idx == saved:
                return display
        if p_audio is None:
            return default_item
        try:
            from audio_utils import device_label
            display = device_label(p_audio, saved)
        except Exception:
            return default_item
        while display in index_map:
            display += " "
        items.append(display)
        index_map[display] = saved
        return display

    # --- Voice input (free talk / mic on-off button / push-to-talk) ---

    @staticmethod
    def _pretty_hotkey(combo: str) -> str:
        try:
            import hotkeys as hk
            return hk.pretty(combo)
        except Exception:
            return str(combo or "").upper()

    def _fit_control_width(self, widget, parent, minimum: int = 260, maximum: int = 520, pad: int = 32) -> None:
        """Keeps a control inside its card whatever the window width: the segmented labels never get clipped."""
        state = {"width": 0}

        def on_resize(_event=None):
            try:
                scale = float(widget._get_widget_scaling() or 1.0)
                width = int(int(parent.winfo_width()) / scale) - pad
                width = max(minimum, min(maximum, width))
            except Exception:
                return
            if abs(width - state["width"]) >= 2:
                state["width"] = width
                try:
                    widget.configure(width=width)
                except Exception:
                    pass

        parent.bind("<Configure>", on_resize, "+")
        widget.after(60, on_resize)

    def _build_field_voice_input(self, master):
        """One card: how the microphone is activated (free talk / push-to-talk) + the push-to-talk hotkey.
        The "mic on/off" mode is no longer offered here (the mic button and its hotkey mute in free talk anyway);
        a config that still has it is shown and saved as free talk."""
        from audio_control import DEFAULT_MIC_MODE, DEFAULT_PTT_HOTKEY, MIC_MODES, normalize_mic_mode

        L = self._t
        self._section_label(master, L("voice_input_section"), first=True)
        order = ("free", "ptt")
        self._voice_mode_labels = {mode: L("voice_mode_" + mode) for mode in order}
        self._voice_mode_descs = {mode: L("voice_mode_" + mode + "_hint") for mode in order}
        self._voice_mode = normalize_mic_mode(self.data.get("mic_mode", DEFAULT_MIC_MODE))
        if self._voice_mode not in order:
            self._voice_mode = "free" if "free" in MIC_MODES else DEFAULT_MIC_MODE
        self.voice_mode_switch = theme.segmented(
            master, values=[self._voice_mode_labels[mode] for mode in order],
            command=self._pick_voice_mode,
        )
        self.voice_mode_switch.pack(anchor="w", fill="x")
        self._fit_control_width(self.voice_mode_switch, master)
        self.voice_mode_hint = theme.autowrap(ctk.CTkLabel(
            master, text="", font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM, justify="left", anchor="w",
        ))
        self.voice_mode_hint.pack(anchor="w", fill="x", pady=(6, 0))

        # Push-to-talk hotkey (shown only for the Push-to-talk mode)
        self.ptt_row = ctk.CTkFrame(master, fg_color="transparent")
        ctk.CTkLabel(self.ptt_row, text=L("voice_ptt_hotkey_label"), font=theme.FONT_LABEL,
                     text_color=theme.COLOR_TEXT).pack(anchor="w")
        ptt_line = ctk.CTkFrame(self.ptt_row, fg_color="transparent")
        ptt_line.pack(anchor="w", fill="x", pady=(6, 0))
        self._ptt_hotkey = str(self.data.get("ptt_hotkey") or DEFAULT_PTT_HOTKEY)
        self.ptt_btn = theme.button(ptt_line, self._pretty_hotkey(self._ptt_hotkey), "secondary", width=200,
                                    command=self._capture_ptt_hotkey)
        self.ptt_btn.pack(side="left")
        theme.autowrap(ctk.CTkLabel(
            self.ptt_row, text=L("voice_ptt_hotkey_hint"), font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM,
            justify="left", anchor="w",
        )).pack(anchor="w", fill="x", pady=(6, 0))
        self._ptt_shown = False
        self._refresh_voice_mode()

    def _pick_voice_mode(self, label: str):
        for mode, text in self._voice_mode_labels.items():
            if text == label:
                self._voice_mode = mode
                break
        self._refresh_voice_mode()

    def _refresh_voice_mode(self):
        self.voice_mode_switch.set(self._voice_mode_labels.get(self._voice_mode, self._voice_mode_labels["free"]))
        self.voice_mode_hint.configure(text=self._voice_mode_descs.get(self._voice_mode, ""))
        if self._voice_mode == "ptt":
            if not self._ptt_shown:
                self.ptt_row.pack(anchor="w", fill="x", pady=(12, 0))
                self._ptt_shown = True
        elif self._ptt_shown:
            self.ptt_row.pack_forget()
            self._ptt_shown = False

    def _capture_ptt_hotkey(self):
        """Pop-up that records the push-to-talk shortcut (Esc cancels)."""
        L = self._t
        win = ctk.CTkToplevel(self)
        win.title(L("voice_ptt_capture_title"))
        win.configure(fg_color=theme.COLOR_BG)
        win.resizable(False, False)
        win.transient(self.winfo_toplevel())
        theme.set_window_icon(win)
        body = ctk.CTkFrame(win, fg_color=theme.COLOR_CARD, corner_radius=theme.RADIUS, border_width=1,
                            border_color=theme.COLOR_BORDER)
        body.pack(fill="both", expand=True, padx=16, pady=16)
        msg = theme.autowrap(ctk.CTkLabel(body, text=L("voice_ptt_press_keys"), font=theme.FONT_BODY,
                                          text_color=theme.COLOR_TEXT, justify="center"))
        msg.pack(padx=20, pady=22)
        theme.center_window(win, 380, 150)
        win.grab_set()
        win.focus_force()

        mod_syms = {"Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R", "Win_L", "Win_R",
                    "Meta_L", "Meta_R", "Super_L", "Super_R"}

        def close(_e=None):
            try:
                win.grab_release()
            except Exception:
                pass
            try:
                win.destroy()
            except Exception:
                pass

        def on_key(e):
            if e.keysym == "Escape":
                close()
                return "break"
            if e.keysym in mod_syms:
                return "break"
            parts = []
            if e.state & 0x4:
                parts.append("ctrl")
            if e.state & 0x20000:          # not 0x8: on Windows that bit is Num Lock, and it added Alt to every shortcut
                parts.append("alt")
            if e.state & 0x1:
                parts.append("shift")
            key = str(e.keysym or "").lower()
            if len(key) == 1 and key.isascii() and key.isalnum():
                pass
            elif key.startswith("f") and key[1:].isdigit() and key[1:]:
                pass
            else:
                # Any layout (Cyrillic, AZERTY…): take the physical key by its virtual-key code.
                vk = int(getattr(e, "keycode", 0) or 0)
                if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
                    key = chr(vk).lower()
                elif 0x70 <= vk <= 0x87:
                    key = f"f{vk - 0x6F}"
                else:
                    key = {"space": "space", "pause": "pause", "insert": "insert", "home": "home", "end": "end",
                           "prior": "pageup", "next": "pagedown", "delete": "delete", "backspace": "backspace",
                           "tab": "tab", "return": "enter", "minus": "-", "equal": "=", "bracketleft": "[",
                           "bracketright": "]", "semicolon": ";", "apostrophe": "'", "comma": ",",
                           "period": ".", "slash": "/", "backslash": "\\", "grave": "`"}.get(key, "")
            combo = "+".join(parts + [key]) if key else ""
            valid = bool(combo)
            if valid:
                try:
                    import hotkeys as hk
                    valid = bool(hk.parse(combo))
                except Exception:
                    valid = False
            if not combo or not valid:
                msg.configure(text=L("voice_ptt_bad_keys"), text_color=theme.COLOR_DANGER)
                return "break"
            self._ptt_hotkey = combo
            pretty = self._pretty_hotkey(combo)
            self.ptt_btn.configure(text=pretty)
            msg.configure(text=L("voice_ptt_saved", hotkey=pretty), text_color=theme.COLOR_SUCCESS)
            win.after(800, close)
            return "break"

        win.bind("<KeyPress>", on_key)
        win.protocol("WM_DELETE_WINDOW", close)

    # --- Saving ---

    def _collect(self) -> dict:
        self.data["language"] = self._lang_label_to_key.get(self.lang_var.get(), DEFAULT_UI_LANGUAGE)
        self.data["theme"] = self.theme_var.get()
        self.data["ai_provider"] = self._provider_label_to_key.get(self.provider_var.get(), DEFAULT_PROVIDER)
        self.data["live_model"] = resolve_live_model(self.live_model_var.get())
        if self.data["live_model"] != self._initial_model:
            self.data["live_model_user_set"] = True
        self.data["gemini_api_key"] = self.key_entry.get().strip()
        self.data["assistant_name"] = self.name_entry.get().strip() or "Pixie"
        self.data["voice_name"] = self.voice_var.get()
        self.data["personality"] = self._personality_label_to_key.get(self.personality_var.get(), DEFAULT_PERSONALITY)
        self.data["project_type"] = self._project_label_to_key.get(self.project_var.get(), DEFAULT_PROJECT_TYPE)
        self.data["ue_project_path"] = self.path_entry.get().strip()
        self.data["gdd_path"] = self._gdd_path_value
        # Audio settings
        self.data["audio_input_device"] = self._audio_index_map.get(self.audio_input_var.get(), None)
        self.data["audio_output_device"] = self._audio_spk_map.get(self.audio_output_var.get(), None)
        # Voice input: how the microphone is activated + the push-to-talk hotkey
        self.data["mic_mode"] = self._voice_mode
        self.data["ptt_hotkey"] = self._ptt_hotkey
        self.data["onboarding_complete"] = True
        return self.data

    def _save(self):
        """Writes config.json and goes back to the home screen (the host redraws it with the new values)."""
        if self._closed:
            return
        typed_key = self.license_entry.get().strip()
        if self._activating or (typed_key and typed_key != str(self.data.get("license_key") or "").strip()
                                and typed_key != self._license_tried):
            # A key pasted into the field and then "Save" instead of "Activate": it used to be dropped silently.
            self._save_after_activation = True
            self._scroll.scroll_to_top()          # the licence card shows what happens
            self._on_activate_license()
            return
        data = self._collect()
        # Only this page's settings go on top of the file as it is NOW: Pixie may be running and writing her own keys
        # (volume, panel position, hotkeys) while the page is open.
        fresh = load_config()
        fresh.update({key: data[key] for key in (*self.SHOWN_KEYS, "live_model_user_set", "onboarding_complete")
                      if key in data and key != "license_key"})
        data = self.data = fresh
        save_config(data)
        self.saved = True
        self.reopen = data["language"] != self._lang
        self._built_from = dict(data)
        self._remember_initial()
        if self._on_saved_cb is not None:
            self._on_saved_cb(dict(data), self.reopen)
            return
        self._remember_initial()
        self.status_label.configure(text=self._t("saved_label"))
        self.after(1500, lambda: self.status_label.configure(text="") if not self._closed else None)

    def _on_close(self):
        """Back; with unsaved edits ask first (Yes = save and go back, No = drop them, Cancel = stay)."""
        if self._closed:
            return
        if self._has_unsaved_changes():
            from tkinter import messagebox
            answer = messagebox.askyesnocancel(self._t("unsaved_title"), self._t("unsaved_text"),
                                               parent=self.winfo_toplevel())
            if answer is None:
                return
            if answer:
                self._save()
                return
        # A theme tried on this page but not saved must not stay on screen.
        theme.apply_theme(_saved_theme(load_config()))
        if self._on_back_cb is not None:
            self._on_back_cb()


class QuickSettingsWindow(ctk.CTk):
    """The settings page in a window of its own (run_onboarding(edit_mode=True), e.g. from the command line).
    The app itself opens QuickSettingsPage inside the home window."""

    def __init__(self):
        super().__init__()
        data = load_config()
        theme.apply_theme(_saved_theme(data))
        self.configure(fg_color=theme.COLOR_BG)
        self.title(_loc("settings_window_title", _lang_of(data)))
        self.minsize(theme.APP_MIN_W, theme.APP_MIN_H)
        theme.center_window(self, SETTINGS_W, SETTINGS_H)
        theme.set_window_icon(self)
        theme.style_frame(self)
        self.saved = False
        self.reopen = False
        self.page = QuickSettingsPage(self, on_back=self.destroy, on_saved=self._saved)
        self.page.pack(fill="both", expand=True, padx=(theme.APP_PAD_X, 0), pady=(18, 14))
        self.protocol("WM_DELETE_WINDOW", self.page._on_close)
        theme.bind_shortcut(self, "<Escape>", self.page._on_close)

    def _saved(self, _data, language_changed: bool):
        self.saved = True
        self.reopen = language_changed
        self.destroy()


def run_onboarding(edit_mode: bool = False) -> dict:
    """Entry point.

    edit_mode=False (first run, onboarding_complete=False) → the full
    animated step-by-step wizard (OnboardingWizard).

    edit_mode=True (the user is already set up and opened "Settings" from the
    dashboard) → the compact QuickSettingsWindow with all fields on one
    screen, without going through the steps from scratch. After a language change
    the window reopens in that language.
    """
    if edit_mode:
        while True:
            app = QuickSettingsWindow()
            app.mainloop()
            if not app.reopen:
                break
    else:
        app = OnboardingWizard()
        app.mainloop()
    return load_config()


if __name__ == "__main__":
    run_onboarding()
