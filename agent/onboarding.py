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
import hashlib
import tempfile
import os
import threading
import tkinter
import webbrowser
from pathlib import Path
from tkinter import filedialog

import customtkinter as ctk

import licensing
import ui_theme as theme
from config_loader import BASE_DIR, LIVE_MODELS, load_config, resolve_live_model, config_transaction, update_config_checked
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
# used to open in shapes of their own.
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
    kwargs.setdefault("height", 38)
    kwargs.setdefault("font", theme.FONT_BODY)
    entry = ctk.CTkEntry(master, **kwargs)
    theme.enable_paste(entry)
    return entry


def free_key_note(master, lang: str) -> ctk.CTkFrame:
    """A short, noticeable line next to the Gemini key: the key and the model cost nothing."""
    box = ctk.CTkFrame(master, fg_color=theme.ACCENT_SOFT, corner_radius=14)
    ctk.CTkLabel(box, text=_loc("free_badge", lang), font=theme.FONT_CAPS, text_color=theme.COLOR_INK_TEXT,
                 fg_color=theme.COLOR_INK, corner_radius=8, height=24).pack(side="left", padx=(14, 12), pady=14)
    text = ctk.CTkFrame(box, fg_color="transparent")
    text.pack(side="left", fill="x", expand=True, padx=(0, 14), pady=12)
    theme.autowrap(ctk.CTkLabel(text, text=_loc("free_key_note", lang), font=theme.FONT_BODY,
                                text_color=theme.COLOR_TEXT, justify="left", anchor="w")).pack(anchor="w", fill="x")
    return box


def _form_card(master) -> ctk.CTkFrame:
    """A card for form rows; returns its padded inside."""
    card = theme.card(master)
    card.pack(fill="x", pady=(0, 12))
    inner = ctk.CTkFrame(card, fg_color="transparent")
    inner.pack(fill="x", padx=18, pady=2)
    return inner


def _key_field(master, show_var, tip: str, **kwargs) -> ctk.CTkEntry:
    """The API key field with the eye that shows what is typed."""
    entry = _paste_entry(master, width=200, show="•", **kwargs)
    theme.secret_toggle(master, entry, tip, show_var).pack(side="right", padx=(8, 0))
    entry.pack(side="left", fill="x", expand=True)
    return entry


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


def _personality_name(key: str, lang: str) -> str:
    return theme.clean_label(personality_label(key, lang))      # the labels start with an emoji


def _personality_options(lang: str) -> dict[str, str]:
    return {_personality_name(key, lang): key for key in PERSONALITY_PRESETS}


def _project_options(lang: str) -> dict[str, str]:
    return {project_label(key, lang): key for key in PROJECT_TYPES}


def _gdd_display(path: str, lang: str, name: str = "") -> str:
    # The settings start with "./gdd.pdf" whether there is such a file or not: a new user was told it was attached.
    return _loc("gdd_attached", lang, name=name or Path(path).name) if _gdd_exists(path) else _loc("gdd_none", lang)


def _gdd_exists(path: str) -> bool:
    return bool(path) and (BASE_DIR / path).is_file()


def _save_settings_delta(delta):
    """Commit a selected GDD and the settings pointer together.

    Selection itself does not change the active document. A content-addressed
    copied source is never used until config.json was written successfully.
    """
    delta=dict(delta)
    created=None
    scratch=None
    try:
        with config_transaction():
            selected=delta.get("gdd_path")
            if selected and Path(selected).is_absolute():
                source=Path(selected)
                suffix=source.suffix.lower()
                if suffix not in (".pdf",".txt",".md"):
                    raise OSError("Unsupported document format")
                fd,tmp=tempfile.mkstemp(prefix=".gdd-stage-",suffix=suffix,dir=BASE_DIR)
                scratch=Path(tmp)
                with os.fdopen(fd,"wb") as target,source.open("rb") as src:
                    shutil.copyfileobj(src,target)
                with scratch.open("rb") as f:
                    digest=hashlib.file_digest(f,"sha256").hexdigest()
                dest=BASE_DIR/f"gdd.{digest}{suffix}"
                if dest.exists():
                    with dest.open("rb") as f:
                        existing=hashlib.file_digest(f,"sha256").hexdigest()
                    if existing!=digest:
                        raise OSError("Existing GDD copy has different content")
                else:
                    scratch.replace(dest)
                    created=dest
                delta["gdd_path"]="./"+dest.name
                delta["gdd_display_name"]=source.name
            saved,data=update_config_checked(**delta)
            if not saved and created is not None:
                created.unlink(missing_ok=True)
            return saved,data
    except (OSError,ValueError):
        if created is not None:
            try: created.unlink(missing_ok=True)
            except OSError: pass
        return False,load_config()
    finally:
        if scratch is not None:
            try: scratch.unlink(missing_ok=True)
            except OSError: pass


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
        theme.autowrap(ctk.CTkLabel(self, text=theme.plain_title(title), font=theme.FONT_TITLE,
                                    text_color=theme.COLOR_TEXT, anchor="w", justify="left"),
                       pad=8).pack(anchor="w", fill="x", pady=(6, 6))
        if subtitle:
            theme.autowrap(ctk.CTkLabel(
                self, text=subtitle, font=theme.FONT_BODY, text_color=theme.COLOR_TEXT_DIM,
                justify="left", anchor="w",
            ), pad=8).pack(fill="x", anchor="w", pady=(0, 22))
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True)

    def validate(self) -> str | None:
        """Return None if everything is fine, otherwise an error text."""
        return None

    def save(self, data: dict) -> None:
        pass


class LanguageStep(_StepFrame):
    """First screen: choosing the UI/conversation language.

    When a language is chosen, the step (and the navigation buttons) are redrawn in it right away.
    """

    def __init__(self, master, data: dict, on_language_change=None):
        lang = _lang_of(data)
        super().__init__(master, _loc("lang_step_title", lang), _loc("lang_step_subtitle", lang))
        self._on_language_change = on_language_change
        self._label_to_key = _language_labels()
        self.lang_var = ctk.StringVar(value=_language_label(lang))
        tiles = theme.ChoiceGrid(self.body, {label: label for label in self._label_to_key}, self._picked)
        tiles.pack(fill="x")
        tiles.set(self.lang_var.get())

    def _picked(self, label: str) -> None:
        self.lang_var.set(label)
        if self._on_language_change:
            self._on_language_change(self._label_to_key.get(label, DEFAULT_UI_LANGUAGE))

    def save(self, data: dict) -> None:
        data["language"] = self._label_to_key.get(self.lang_var.get(), DEFAULT_UI_LANGUAGE)


class WelcomeStep(_StepFrame):
    def __init__(self, master, data: dict):
        lang = _lang_of(data)
        super().__init__(master, _loc("welcome_title", lang), _loc("welcome_subtitle", lang))
        theme.caps(self.body, _loc("theme_picker_label", lang)).pack(anchor="w", pady=(0, 10))
        self.theme_var = ctk.StringVar(value=_saved_theme(data))
        self.theme_switch = theme.ThemeTiles(self.body, _theme_labels(lang), self._pick)
        self.theme_switch.pack(fill="x")
        self._refresh_buttons()

    def _pick(self, val: str):
        self.theme_var.set(val)
        with theme.freeze_redraw(self.winfo_toplevel()):
            theme.apply_theme(val)
            self._refresh_buttons()

    def _refresh_buttons(self):
        self.theme_switch.set(self.theme_var.get())

    def save(self, data: dict) -> None:
        data["theme"] = self.theme_var.get()


class ApiKeyStep(_StepFrame):
    def __init__(self, master, data: dict):
        lang = _lang_of(data)
        self._lang = lang
        super().__init__(master, _loc("api_step_title", lang), _loc("api_step_subtitle", lang))
        free_key_note(self.body, lang).pack(anchor="w", fill="x", pady=(0, 12))
        card = _form_card(self.body)

        self._provider_map = _provider_options(lang)
        current_provider = data.get("ai_provider", DEFAULT_PROVIDER)
        if current_provider not in AI_PROVIDERS:
            current_provider = DEFAULT_PROVIDER
        self.provider_var = ctk.StringVar(value=_provider_label(current_provider, lang))
        theme.option_menu(theme.form_row(card, _loc("api_provider_label", lang), first=True),
                          values=list(self._provider_map), variable=self.provider_var).pack(fill="x")

        self._initial_model = resolve_live_model(data.get("live_model"))
        self.live_model_var = ctk.StringVar(value=live_model_choice(self._initial_model, lang))
        theme.option_menu(theme.form_row(card, _loc("live_model_label", lang), _loc("live_model_hint", lang)),
                          values=[live_model_choice(m, lang) for m in LIVE_MODELS],
                          variable=self.live_model_var).pack(fill="x")

        # The key is hidden by default, but pasting (Ctrl+V/right-click) always works: see ui_theme.enable_paste.
        self.show_var = ctk.BooleanVar(value=False)
        place = theme.form_row(card, _loc("api_key_label_onboard", lang), _loc("key_help_text", lang), wide=True)
        line = ctk.CTkFrame(place, fg_color="transparent")
        line.pack(fill="x")
        self.key_entry = _key_field(line, self.show_var, _loc("show_key_check", lang),
                                    placeholder_text=_loc("api_key_placeholder", lang))
        if data.get("gemini_api_key"):
            self.key_entry.insert(0, data["gemini_api_key"])
        help_url = AI_PROVIDERS[DEFAULT_PROVIDER]["key_help_url"]
        theme.button(place, _loc("open_ai_studio", lang), "link", command=lambda: webbrowser.open(help_url)).pack(
            anchor="w", pady=(6, 0))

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
        card = _form_card(self.body)
        self.name_entry = _paste_entry(theme.form_row(card, _loc("name_label", lang), first=True),
                                       placeholder_text=_loc("name_placeholder", lang))
        self.name_entry.pack(fill="x")
        self.name_entry.insert(0, data.get("assistant_name", "Pixie"))

        self.voice_var = ctk.StringVar(value=data.get("voice_name", GEMINI_VOICES[0]))
        theme.option_menu(theme.form_row(card, _loc("voice_label_onboard", lang)), values=GEMINI_VOICES,
                          variable=self.voice_var).pack(fill="x")

        self._personality_map = _personality_options(lang)
        current_personality = data.get("personality", DEFAULT_PERSONALITY)
        if current_personality not in PERSONALITY_PRESETS:
            current_personality = DEFAULT_PERSONALITY
        self.personality_var = ctk.StringVar(value=_personality_name(current_personality, lang))
        place = theme.form_row(card, _loc("personality_label_onboard", lang))
        theme.option_menu(place, values=list(self._personality_map), variable=self.personality_var).pack(fill="x")
        self.personality_desc = theme.autowrap(ctk.CTkLabel(
            place, text="", font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM, justify="left", anchor="w"
        ), pad=4)
        self.personality_desc.pack(anchor="w", fill="x", pady=(6, 0))

        def _update_desc(*_):
            key = self._personality_map.get(self.personality_var.get())
            if key:
                self.personality_desc.configure(text=personality_desc(key, lang))

        self.personality_var.trace_add("write", _update_desc)
        _update_desc()

        theme.caps(self.body, _loc("project_label_onboard", lang)).pack(anchor="w", padx=2, pady=(6, 10))
        self._project_map = _project_options(lang)
        current_project = data.get("project_type", DEFAULT_PROJECT_TYPE)
        if current_project not in PROJECT_TYPES:
            current_project = DEFAULT_PROJECT_TYPE
        self.project_var = ctk.StringVar(value=project_label(current_project, lang))
        tiles = theme.ChoiceGrid(self.body, {label: label for label in self._project_map},
                                 lambda label: (self.project_var.set(label), tiles.set(label)))
        tiles.pack(fill="x")
        tiles.set(self.project_var.get())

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
        card = _form_card(self.body)
        path_row = theme.form_row(card, _loc("ue_folder_label_onboard", lang), first=True, wide=True)
        theme.button(path_row, _loc("browse_btn", lang), "secondary", icon_name="folder", width=90,
                     command=self._browse_folder).pack(side="right", padx=(8, 0))
        self.path_entry = _paste_entry(path_row, width=200, placeholder_text="D:/Projects/MyGame")
        self.path_entry.pack(side="left", fill="x", expand=True)
        self.path_entry.insert(0, data.get("ue_project_path", ""))

        gdd_row = theme.form_row(card, _loc("gdd_label_onboard", lang), wide=True)
        theme.button(gdd_row, _loc("gdd_upload_btn", lang), "secondary", icon_name="document", width=90,
                     command=self._browse_gdd).pack(side="right", padx=(12, 0))
        self.gdd_label = theme.autowrap(ctk.CTkLabel(
            gdd_row, text=_gdd_display(data.get("gdd_path", ""), lang,data.get("gdd_display_name","")), font=theme.FONT_BODY,
            text_color=theme.COLOR_TEXT_DIM, justify="left", anchor="w",
        ), pad=170, minimum=80)
        self.gdd_label.pack(side="left", fill="x", expand=True)

        note = theme.card(self.body)
        note.pack(fill="x")
        theme.icon_tile(note, "info").pack(side="left", anchor="n", padx=(18, 14), pady=16)
        words = ctk.CTkFrame(note, fg_color="transparent")
        words.pack(side="left", fill="x", expand=True, padx=(0, 18), pady=16)
        theme.autowrap(ctk.CTkLabel(
            words, text=_loc("ue_help_text", lang).lstrip("\u2139\ufe0f "),
            font=theme.FONT_BODY, text_color=theme.COLOR_TEXT_DIM, justify="left", anchor="w",
        )).pack(anchor="w", fill="x")

        self._gdd_path_value = data.get("gdd_path", "")

    def _browse_folder(self):
        folder = filedialog.askdirectory(title=_loc("select_ue_folder", self._lang))
        if folder:
            self._project_selected_explicit=True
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
            selected=Path(file_path).resolve(strict=True)
            if not selected.is_file() or selected.suffix.lower() not in (".pdf",".txt",".md"):
                raise OSError("Unsupported document format")
            self._gdd_path_value = str(selected)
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
        chosen=self.path_entry.get().strip()
        if chosen!=data.get("ue_project_path") or getattr(self,"_project_selected_explicit",False) is True:
            data["ue_project_manual"]=bool(chosen)
        data["ue_project_path"]=chosen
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
        card = _form_card(self.body)
        rows = [
            (_loc("language_row", lang), _language_label(lang)),
            (_loc("theme_label", lang), theme.clean_label(_theme_labels(lang)[_saved_theme(data)])),
            (_loc("assistant_row", lang), data.get("assistant_name", "Pixie")),
            (_loc("voice_row", lang), data.get("voice_name", "Aoede")),
            (_loc("personality_row", lang), _personality_name(data.get("personality", DEFAULT_PERSONALITY), lang)),
            (_loc("project_row", lang), project_label(data.get("project_type", DEFAULT_PROJECT_TYPE), lang)),
            (_loc("ue_path_row", lang), data.get("ue_project_path") or _loc("not_set", lang)),
            (_loc("gdd_path_row", lang), (data.get("gdd_display_name") or Path(data["gdd_path"]).name) if _gdd_exists(data.get("gdd_path", "")) else _loc("not_attached", lang)),
        ]
        for i, (label, value) in enumerate(rows):
            if i:
                theme.hairline(card, padx=0)
            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", pady=11)
            ctk.CTkLabel(row, text=theme.clean_label(label), font=theme.FONT_BODY, text_color=theme.COLOR_TEXT_DIM, width=180,
                         wraplength=174, height=20, anchor="w", justify="left").pack(side="left", anchor="n")
            # A long project path wraps at the card's width.
            theme.autowrap(ctk.CTkLabel(row, text=theme.clean_label(str(value)), font=theme.FONT_LABEL,
                                        text_color=theme.COLOR_TEXT, height=20, anchor="w", justify="left"),
                           pad=190).pack(side="left", fill="x", expand=True)


class OnboardingWizard(ctk.CTk):
    """The full animated wizard: shown ONLY on first run
    (when onboarding_complete=False in config.json). Editing the
    settings of an already configured app goes through QuickSettingsWindow below."""

    def __init__(self):
        super().__init__()
        self.data = load_config()
        self._initial_data=dict(self.data)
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

        # The left panel of the home screen, with the steps instead of the menu.
        side = theme.card(self, width=theme.SIDE_W)
        side.pack_propagate(False)
        side.pack(side="left", fill="y", padx=(theme.APP_PAD_X, 0), pady=(theme.APP_PAD_X - 8, theme.APP_PAD_X))
        orb = theme.Aura(side, size=150)
        orb.pack(pady=(14, 0))
        orb.set_state("online")
        ctk.CTkLabel(side, text="Pixie", font=theme.FONT_TITLE, text_color=theme.COLOR_TEXT, height=30).pack()
        self.step_list = ctk.CTkFrame(side, fg_color="transparent")
        self.step_list.pack(fill="x", padx=20, pady=(18, 0))

        def fit(_event=None):       # a low window shrinks the aura, never the list of steps
            scale = float(self._get_window_scaling() or 1.0)
            orb.resize(max(60, min(150, side.winfo_height() / scale - 32 * len(self.step_classes) - 90)))

        tkinter.Misc.bind(side, "<Configure>", fit, "+")

        outer = ctk.CTkFrame(self, fg_color="transparent")
        outer.pack(fill="both", expand=True, padx=(theme.APP_PAD_X, 4), pady=(16, theme.APP_PAD_X))
        edge = (0, theme.APP_PAD_X - 4)          # everything but the scrolling column, whose bar lives in this margin

        # The navigation is packed (side=bottom) before the content: with a long translation or a small
        # screen the step scrolls, and Back/Next always stay visible instead of being pushed off the window.
        nav = ctk.CTkFrame(outer, fg_color="transparent")
        nav.pack(side="bottom", fill="x", padx=edge, pady=(14, 0))

        self.content_area = theme.ScrollArea(outer)
        self.content_area.pack(fill="both", expand=True)

        # The error goes on its own line above the buttons.
        self.error_label = theme.autowrap(ctk.CTkLabel(nav, text="", font=theme.FONT_SMALL,
                                                       text_color=theme.COLOR_DANGER, justify="left", anchor="w"))
        self.error_label.pack(side="top", fill="x")
        self.back_btn = theme.button(nav, "", "ghost", height=44, width=110, command=self._go_back)
        self.back_btn.pack(side="left")
        self.next_btn = theme.button(nav, "", "primary", height=44, width=170, command=self._go_next)
        self.next_btn.pack(side="right")

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        # Enter = Next (Finish on the last step).
        theme.bind_shortcut(self, "<Return>", self._go_next)
        theme.bind_shortcut(self, "<KP_Enter>", self._go_next)
        self._render_step()

    def _render_steps(self, lang: str):
        """The list of steps in the left panel: done, current, to come."""
        for child in self.step_list.winfo_children():
            child.destroy()
        names = (_loc("language_label", lang), _loc("theme_label", lang), _loc("ai_provider_label", lang),
                 _loc("settings_assistant", lang), "Unreal Engine", _loc("cursor_title", lang), _loc("step_check", lang))
        for i, name in enumerate(names):
            state = "done" if i < self.step_index else "active" if i == self.step_index else "pending"
            row = ctk.CTkFrame(self.step_list, fg_color="transparent")
            row.pack(fill="x", pady=4)
            theme.badge(row, str(i + 1), state, 24).pack(side="left", padx=(0, 12))
            ctk.CTkLabel(row, text=theme.clean_label(name), height=24, anchor="w", wraplength=190, justify="left",
                         font=theme.FONT_LABEL if state == "active" else theme.FONT_BODY,
                         text_color=theme.COLOR_TEXT if state == "active" else theme.COLOR_TEXT_DIM if state == "done"
                         else theme.COLOR_TEXT_FAINT).pack(side="left")

    def _clear_content(self):
        for widget in self.content_area.winfo_children():
            widget.destroy()

    def _on_language_change(self, lang: str):
        """The language was chosen on the first step: redraw everything in it right away."""
        self.data["language"] = lang
        self.title(_loc("wizard_title", lang))
        self._render_step()

    def _render_step(self):
        with theme.freeze_redraw(self):
            self._draw_step()

    def _draw_step(self):
        self._clear_content()
        self.error_label.configure(text="")
        step_cls = self.step_classes[self.step_index]
        if step_cls is LanguageStep:
            self.current_step = step_cls(self.content_area, self.data, on_language_change=self._on_language_change)
        else:
            self.current_step = step_cls(self.content_area, self.data)
        self.current_step.pack(fill="both", expand=True)
        self.content_area.scroll_to_top()
        lang = _lang_of(self.data)
        self._render_steps(lang)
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

    def _persist(self):
        baseline=getattr(self,"_initial_data",{})
        delta={k:v for k,v in self.data.items() if baseline.get(k)!=v and k!="license_key"}
        if "ue_project_path" in delta or "ue_project_manual" in delta:
            delta["ue_project_path"]=self.data.get("ue_project_path","")
            delta["ue_project_manual"]=bool(self.data.get("ue_project_manual"))
        saved,data=_save_settings_delta(delta)
        if not saved:
            self.error_label.configure(text=_loc("settings_save_failed",_lang_of(self.data)))
            return False
        self.data=data
        return True

    def _finish(self):
        self.data["onboarding_complete"] = True
        if self._persist():
            self.destroy()

    def _on_close(self):
        # If the user closed the window with the X before finishing the first run,
        # save what they already entered but do NOT mark onboarding as complete,
        # so the wizard shows again on the next launch (otherwise the user
        # would be left with an incomplete config.json and no way to finish setting it up).
        if self.current_step:
            self.current_step.save(self.data)
        if self._persist():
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
        edge = (0, theme.APP_PAD_X - 4)          # the host leaves the right margin to the page (SETTINGS_PAD)

        head = ctk.CTkFrame(outer, fg_color="transparent")
        head.pack(fill="x", padx=edge, pady=(4, 14))
        theme.autowrap(ctk.CTkLabel(head, text=theme.clean_label(L("settings_title")), font=theme.FONT_TITLE,
                                    text_color=theme.COLOR_TEXT, anchor="w", justify="left"), pad=8).pack(fill="x")
        theme.autowrap(ctk.CTkLabel(
            head, text=L("settings_subtitle"), font=theme.FONT_BODY, text_color=theme.COLOR_TEXT_DIM, justify="left",
            anchor="w")).pack(fill="x", pady=(2, 0))

        # Save/Back are packed (side=bottom) before the list so they never leave a short window.
        nav = ctk.CTkFrame(outer, fg_color="transparent")
        nav.pack(side="bottom", fill="x", padx=edge, pady=(12, 0))

        # ScrollArea, not a bare CTkScrollableFrame: the theme switch below repaints the window live, and the
        # plain frame kept the old theme's colour around the cards.
        scroll = theme.ScrollArea(outer)
        scroll.pack(fill="both", expand=True)
        self._scroll = scroll
        self._built_from = dict(self.data)

        # Each group of settings is a card of its own.
        self._build_field_license(scroll)
        interface = self._island(scroll, "palette", L("settings_look"))
        self._build_field_language(interface)
        self._build_field_theme(interface)
        self._build_field_provider_and_key(self._island(scroll, "globe", L("settings_ai")))
        identity = self._island(scroll, "smile", L("settings_assistant"))
        self._build_field_identity(identity)
        self._build_field_project(identity)
        unreal = self._island(scroll, "box", "Unreal Engine")
        self._build_field_ue(unreal)
        self._build_field_gdd(unreal)
        # Import get_audio_device_list from audio_utils (not from main, to avoid a circular import).
        # The function creates its own PyAudio inside and is guaranteed to close it.
        from audio_utils import get_audio_device_list as _gadl
        self._get_audio_device_list = _gadl
        self._build_field_audio(self._island(scroll, "speaker", L("audio_section")))
        self._build_field_voice_input(self._island(scroll, "mic", L("voice_input_section")))

        self.status_label = theme.autowrap(ctk.CTkLabel(nav, text="", font=theme.FONT_SMALL,
                                                        text_color=theme.COLOR_SUCCESS, justify="left", anchor="w"))
        self.status_label.pack(side="top", fill="x")
        # "← Back" where Close used to be, in the same style as the second-brain pages (a link with an arrow).
        theme.button(nav, L("back_btn"), "ghost", height=44, width=110, command=self._on_close).pack(side="left")
        theme.button(nav, L("save_btn"), "primary", height=44, width=170, command=self._save).pack(side="right")

        # Ctrl+S saves (by the physical key: works in the Cyrillic layout too). Bound on the window while the page
        # is shown and removed in close(); Esc is routed here by the host window.
        top = self.winfo_toplevel()
        self._ctrl_bind = (top, top.bind("<Control-KeyPress>", self._on_ctrl_key, "+"))
        self._remember_initial()

    # The config keys this page shows: the host keeps the built page between visits (building ~240 widgets is
    # the slow part of opening it) and reuses it while none of these changed.
    SHOWN_KEYS = ("language", "theme", "ai_provider", "live_model", "gemini_api_key", "assistant_name", "voice_name",
                  "personality", "project_type", "ue_project_path", "ue_project_manual", "gdd_path", "gdd_display_name", "audio_input_device",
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
        self._project_selected_explicit=False
        self._gdd_path_value=self.data.get("gdd_path","")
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

    def _island(self, master, icon_name: str, title: str) -> ctk.CTkFrame:
        """A card with a heading for a group of settings; returns the padded area for its rows."""
        card = theme.card(master)
        card.pack(fill="x", pady=(0, 12))
        theme.card_head(card, icon_name, title)
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=18, pady=(0, 4))
        return inner

    def _build_field_license(self, master):
        """Pixie Pro activation section: a card at the top with the status + key field."""
        L = self._t
        card = theme.card(master)
        card.pack(fill="x", pady=(0, 12))
        texts, _right = theme.card_head(card, "star", L("license_section"))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=18, pady=(0, 14))

        pro_status = licensing.get_license_status()
        if getattr(pro_status, "valid", False):
            status_text = _license_status_text(pro_status, self._lang)
            status_color = theme.COLOR_SUCCESS
        else:
            status_text = translate_reason(getattr(pro_status, 'reason', ''), self._lang)
            status_color = theme.COLOR_DANGER

        self._license_status_label = theme.autowrap(ctk.CTkLabel(
            texts, text=status_text, font=theme.FONT_SMALL, text_color=status_color, height=18,
            justify="left", anchor="w",
        ))
        self._license_status_label.pack(anchor="w", fill="x", pady=(1, 0))

        lic_row = ctk.CTkFrame(inner, fg_color="transparent")
        lic_row.pack(anchor="w", fill="x")
        self._activate_btn = theme.button(lic_row, L("activate_btn"), "secondary", width=120,
                                          command=self._on_activate_license)
        self._activate_btn.pack(side="right", padx=(8, 0))
        self.license_entry = _paste_entry(
            lic_row, width=200,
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

        theme.button(inner, L("get_license_link"), "link",
                     command=lambda: webbrowser.open(licensing.PRO_PURCHASE_URL)).pack(anchor="w", pady=(6, 0))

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
        self._lang_label_to_key = _language_labels()
        self.lang_var = ctk.StringVar(value=_language_label(self._lang))
        theme.option_menu(theme.form_row(master, self._t("language_label")), values=list(self._lang_label_to_key),
                          variable=self.lang_var).pack(fill="x")

    def _build_field_theme(self, master):
        self.theme_var = ctk.StringVar(value=_saved_theme(self.data))
        self.theme_switch = theme.ThemeTiles(theme.form_row(master, self._t("theme_label"), wide=True),
                                             _theme_labels(self._lang), self._pick_theme)
        self.theme_switch.pack(fill="x")
        self._refresh_theme_buttons()

    def _pick_theme(self, val: str):
        self.theme_var.set(val)
        with theme.freeze_redraw(self.winfo_toplevel()):
            theme.apply_theme(val)
            self._refresh_theme_buttons()

    def _refresh_theme_buttons(self):
        self.theme_switch.set(self.theme_var.get())

    def _build_field_provider_and_key(self, master):
        L = self._t
        self._provider_label_to_key = _provider_options(self._lang)
        current_provider = self.data.get("ai_provider", DEFAULT_PROVIDER)
        if current_provider not in AI_PROVIDERS:
            current_provider = DEFAULT_PROVIDER
        self.provider_var = ctk.StringVar(value=_provider_label(current_provider, self._lang))
        theme.option_menu(theme.form_row(master, L("ai_provider_label")), values=list(self._provider_label_to_key),
                          variable=self.provider_var).pack(fill="x")

        self._initial_model = resolve_live_model(self.data.get("live_model"))
        self.live_model_var = ctk.StringVar(value=live_model_choice(self._initial_model, self._lang))
        theme.option_menu(theme.form_row(master, L("live_model_label"), L("live_model_hint")),
                          values=[live_model_choice(m, self._lang) for m in LIVE_MODELS],
                          variable=self.live_model_var).pack(fill="x")

        self.show_var = ctk.BooleanVar(value=False)
        place = theme.form_row(master, L("api_key_label"), wide=True)
        line = ctk.CTkFrame(place, fg_color="transparent")
        line.pack(fill="x")
        self.key_entry = _key_field(line, self.show_var, L("show_key"))
        if self.data.get("gemini_api_key"):
            self.key_entry.insert(0, self.data["gemini_api_key"])
        free_key_note(place, self._lang).pack(fill="x", pady=(12, 0))

    def _build_field_identity(self, master):
        L = self._t
        self.name_entry = _paste_entry(theme.form_row(master, L("assistant_name_label")))
        self.name_entry.pack(fill="x")
        self.name_entry.insert(0, self.data.get("assistant_name", "Pixie"))

        self.voice_var = ctk.StringVar(value=self.data.get("voice_name", GEMINI_VOICES[0]))
        theme.option_menu(theme.form_row(master, L("voice_label")), values=GEMINI_VOICES,
                          variable=self.voice_var).pack(fill="x")

        self._personality_label_to_key = _personality_options(self._lang)
        current_personality = self.data.get("personality", DEFAULT_PERSONALITY)
        if current_personality not in PERSONALITY_PRESETS:
            current_personality = DEFAULT_PERSONALITY
        self.personality_var = ctk.StringVar(value=_personality_name(current_personality, self._lang))
        theme.option_menu(theme.form_row(master, L("personality_label")), values=list(self._personality_label_to_key),
                          variable=self.personality_var).pack(fill="x")

    def _build_field_project(self, master):
        self._project_label_to_key = _project_options(self._lang)
        current_project = self.data.get("project_type", DEFAULT_PROJECT_TYPE)
        if current_project not in PROJECT_TYPES:
            current_project = DEFAULT_PROJECT_TYPE
        self.project_var = ctk.StringVar(value=project_label(current_project, self._lang))
        theme.option_menu(theme.form_row(master, self._t("project_type_label")),
                          values=list(self._project_label_to_key), variable=self.project_var).pack(fill="x")

    def _build_field_ue(self, master):
        row = theme.form_row(master, self._t("ue_folder_label"), wide=True)
        theme.button(row, self._t("browse_btn"), "secondary", icon_name="folder", width=90,
                     command=self._browse_folder).pack(side="right", padx=(8, 0))
        self.path_entry = _paste_entry(row, width=200, placeholder_text="D:/Projects/MyGame")
        self.path_entry.pack(side="left", fill="x", expand=True)
        self.path_entry.insert(0, self.data.get("ue_project_path", ""))

    def _browse_folder(self):
        folder = filedialog.askdirectory(title=self._t("select_ue_folder"))
        if folder:
            self._project_selected_explicit=True
            self.path_entry.delete(0, "end")
            self.path_entry.insert(0, folder)

    def _build_field_gdd(self, master):
        row = theme.form_row(master, self._t("gdd_label"), wide=True)
        self._gdd_path_value = self.data.get("gdd_path", "")
        theme.button(row, self._t("gdd_upload_btn"), "secondary", icon_name="document", width=90,
                     command=self._browse_gdd).pack(side="right", padx=(12, 0))
        self.gdd_label = theme.autowrap(ctk.CTkLabel(
            row, text=_gdd_display(self._gdd_path_value, self._lang,self.data.get("gdd_display_name","")), font=theme.FONT_BODY,
            text_color=theme.COLOR_TEXT_DIM, justify="left", anchor="w",
        ), pad=170, minimum=80)
        self.gdd_label.pack(side="left", fill="x", expand=True)

    def _browse_gdd(self):
        file_path = filedialog.askopenfilename(
            title=self._t("select_gdd"),
            filetypes=_gdd_filetypes(self._lang),
        )
        if not file_path:
            return
        try:
            selected=Path(file_path).resolve(strict=True)
            if not selected.is_file() or selected.suffix.lower() not in (".pdf",".txt",".md"):
                raise OSError("Unsupported document format")
            self._gdd_path_value = str(selected)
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

        # Create a temporary PyAudio to query devices
        _p = None
        try:
            import pyaudio as _pa
            _p = _pa.PyAudio()
        except Exception:
            pass

        # --- Microphone (Input Device) ---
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
        theme.option_menu(theme.form_row(master, L("mic_label"), L("mic_hint")), values=mic_items,
                          variable=self.audio_input_var).pack(fill="x")

        # --- Speakers (Output Device) ---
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
        theme.option_menu(theme.form_row(master, L("output_label"), L("output_hint")), values=spk_items,
                          variable=self.audio_output_var).pack(fill="x")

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

    def _build_field_voice_input(self, master):
        """One card: how the microphone is activated (free talk / push-to-talk) + the push-to-talk hotkey.
        The "mic on/off" mode is no longer offered here (the mic button and its hotkey mute in free talk anyway);
        a config that still has it is shown and saved as free talk."""
        from audio_control import DEFAULT_MIC_MODE, DEFAULT_PTT_HOTKEY, MIC_MODES, normalize_mic_mode

        L = self._t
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
        self.voice_mode_switch.pack(fill="x")
        self.voice_mode_hint = theme.autowrap(ctk.CTkLabel(
            master, text="", font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM, justify="left", anchor="w",
        ))
        self.voice_mode_hint.pack(anchor="w", fill="x", pady=(8, 14))

        # Push-to-talk hotkey (shown only for the Push-to-talk mode)
        self.ptt_row = ctk.CTkFrame(master, fg_color="transparent")
        place = theme.form_row(self.ptt_row, L("voice_ptt_hotkey_label"), L("voice_ptt_hotkey_hint"))
        self._ptt_hotkey = str(self.data.get("ptt_hotkey") or DEFAULT_PTT_HOTKEY)
        self.ptt_btn = theme.button(place, self._pretty_hotkey(self._ptt_hotkey), "secondary", icon_name="keyboard",
                                    command=self._capture_ptt_hotkey)
        self.ptt_btn.pack(fill="x")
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
                self.ptt_row.pack(anchor="w", fill="x")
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
        theme.style_frame(win)
        body = ctk.CTkFrame(win, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=16, pady=16)
        theme.icon_tile(body, "keyboard", size=44).pack(pady=(10, 0))
        msg = theme.autowrap(ctk.CTkLabel(body, text=L("voice_ptt_press_keys"), font=theme.FONT_BODY,
                                          text_color=theme.COLOR_TEXT, justify="center"))
        msg.pack(padx=20, pady=(14, 10))
        theme.center_window(win, 400, 190)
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
        chosen=self.path_entry.get().strip()
        if chosen!=self.data.get("ue_project_path") or getattr(self,"_project_selected_explicit",False) is True:
            self.data["ue_project_manual"]=bool(chosen)
        self.data["ue_project_path"] = chosen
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
        baseline=getattr(self,"_initial_snapshot",None)
        if not isinstance(baseline,dict):
            baseline=dict(self.data)
        data = self._collect()
        keys=(*self.SHOWN_KEYS,"live_model_user_set","onboarding_complete")
        delta={key:data[key] for key in keys
               if key in data and key!="license_key" and baseline.get(key)!=data[key]}
        # A manual path and its selection flag must be applied as one pair.
        if "ue_project_path" in delta or "ue_project_manual" in delta:
            delta["ue_project_path"]=data["ue_project_path"]
            delta["ue_project_manual"]=bool(data.get("ue_project_manual"))
        saved,fresh=_save_settings_delta(delta)
        if not saved:
            self.saved=False
            self.status_label.configure(text=self._t("settings_save_failed"),text_color=theme.COLOR_DANGER)
            return
        data=self.data=fresh
        self._gdd_path_value=data.get("gdd_path","")
        self._project_selected_explicit=False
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
            answer = theme.ask(self.winfo_toplevel(), self._t("unsaved_title"), self._t("unsaved_text"), (
                (None, self._t("unsaved_stay"), "ghost"), (False, self._t("unsaved_drop"), "secondary"),
                (True, self._t("save_btn"), "primary")), "document")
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
        self.page.pack(fill="both", expand=True, padx=(theme.APP_PAD_X, 4), pady=(16, 16))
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
