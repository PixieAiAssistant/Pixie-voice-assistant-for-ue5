"""onboarding.py — приветственный анимированный wizard первого запуска Pixie
+ быстрый экран настроек (Quick Settings) для повторного редактирования.

Показывается один раз при первой установке. Шаги первого запуска:
  0. Язык интерфейса/общения (всплывающий список)
  1. Приветствие + выбор темы (светлая/тёмная) — выбранная кнопка подсвечена
  2. AI-провайдер + API-ключ (сейчас доступен только Gemini) + инструкция получения ключа
  3. Имя ассистента, голос, характер, тип проекта
  4. Путь к проекту UE (+ инструкция включения Remote Execution) + диздок (опционально)
  5. Итоговый экран

Если онбординг уже пройден — кнопка "Settings" в дашборде (app_shell.py)
открывает НЕ этот анимированный wizard с нуля, а компактный QuickSettingsWindow:
один экран со списком всех сохранённых параметров (подписанные поля,
выпадающие списки), который можно отредактировать и сохранить без повторного
прохождения всех шагов заново.

Все тексты берутся из localization.py на языке из config.json. Выбор языка
на первом шаге сразу перерисовывает шаг; в настройках новый язык применяется
после «Сохранить» (окно пересобирается).

Все данные сохраняются в config.json через config_loader.update_config().
Ничего не требует от пользователя вручную редактировать файлы.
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
from localization import _ as _loc, personality_desc, personality_label, project_label, translate_reason

WINDOW_SIZE = "760x560"
SETTINGS_WINDOW_SIZE = "640x720"


# ---------------------------------------------------------------------------
# Общие мелкие хелперы
# ---------------------------------------------------------------------------

def _paste_entry(master, **kwargs) -> ctk.CTkEntry:
    """CTkEntry с гарантированно рабочей вставкой/копированием (Ctrl+V/C/X, ПКМ-меню)."""
    entry = ctk.CTkEntry(master, **kwargs)
    theme.enable_paste(entry)
    return entry


def _lang_of(data: dict) -> str:
    lang = data.get("language", DEFAULT_UI_LANGUAGE)
    return lang if lang in UI_LANGUAGES else DEFAULT_UI_LANGUAGE


def _provider_label(key: str, lang: str) -> str:
    info = AI_PROVIDERS[key]
    name = str(info["label"]).replace(" (coming soon)", "")
    return name if info.get("enabled") else f"{name} ({_loc('coming_soon', lang)})"


def _provider_options(lang: str) -> dict[str, str]:
    """Подпись в списке → ключ провайдера."""
    return {_provider_label(key, lang): key for key in AI_PROVIDERS}


def _personality_options(lang: str) -> dict[str, str]:
    return {personality_label(key, lang): key for key in PERSONALITY_PRESETS}


def _project_options(lang: str) -> dict[str, str]:
    return {project_label(key, lang): key for key in PROJECT_TYPES}


def _gdd_display(path: str, lang: str) -> str:
    return _loc("gdd_attached", lang, name=Path(path).name) if path else _loc("gdd_none", lang)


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
# Шаги полного wizard'а (первый запуск)
# ---------------------------------------------------------------------------

class _StepFrame(ctk.CTkFrame):
    """Базовый контейнер шага: заголовок + подзаголовок + область контента."""

    def __init__(self, master, title: str, subtitle: str = ""):
        super().__init__(master, fg_color="transparent")
        ctk.CTkLabel(self, text=title, font=theme.FONT_TITLE, text_color=theme.COLOR_TEXT).pack(
            anchor="w", pady=(0, 4)
        )
        if subtitle:
            ctk.CTkLabel(
                self, text=subtitle, font=theme.FONT_SUBTITLE, text_color=theme.COLOR_TEXT_DIM,
                wraplength=680, justify="left",
            ).pack(anchor="w", pady=(0, 20))
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True)

    def validate(self) -> str | None:
        """Вернуть None если всё ок, иначе текст ошибки."""
        return None

    def save(self, data: dict) -> None:
        pass


class LanguageStep(_StepFrame):
    """Первый экран — выбор языка интерфейса/общения (всплывающий список).

    При выборе языка шаг (и кнопки навигации) сразу перерисовываются на нём.
    """

    def __init__(self, master, data: dict, on_language_change=None):
        lang = _lang_of(data)
        super().__init__(master, _loc("lang_step_title", lang), _loc("lang_step_subtitle", lang))
        self._on_language_change = on_language_change
        ctk.CTkLabel(
            self.body, text=_loc("lang_picker_label", lang), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT,
        ).pack(anchor="w")
        self._labels = [info["label"] for info in UI_LANGUAGES.values()]
        self._label_to_key = {info["label"]: key for key, info in UI_LANGUAGES.items()}
        self.lang_var = ctk.StringVar(value=UI_LANGUAGES[lang]["label"])
        ctk.CTkOptionMenu(
            self.body, values=self._labels, variable=self.lang_var, width=320,
            fg_color=theme.ACCENT, button_color=theme.ACCENT_HOVER, button_hover_color=theme.ACCENT_HOVER,
            command=self._picked,
        ).pack(anchor="w", pady=(4, 18))

    def _picked(self, label: str) -> None:
        if self._on_language_change:
            self._on_language_change(self._label_to_key.get(label, DEFAULT_UI_LANGUAGE))

    def save(self, data: dict) -> None:
        data["language"] = self._label_to_key.get(self.lang_var.get(), DEFAULT_UI_LANGUAGE)


class WelcomeStep(_StepFrame):
    def __init__(self, master, data: dict):
        lang = _lang_of(data)
        super().__init__(master, _loc("welcome_title", lang), _loc("welcome_subtitle", lang))
        row = ctk.CTkFrame(self.body, fg_color="transparent")
        row.pack(anchor="w", pady=10)
        ctk.CTkLabel(
            row, text=_loc("theme_picker_label", lang), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT,
        ).pack(side="left", padx=(0, 16))
        self.theme_var = ctk.StringVar(value=data.get("theme", "dark"))

        self.dark_btn = ctk.CTkButton(
            row, text=_loc("dark_btn", lang), width=110, corner_radius=theme.RADIUS,
            command=lambda: self._pick("dark"),
        )
        self.dark_btn.pack(side="left", padx=6)
        self.light_btn = ctk.CTkButton(
            row, text=_loc("light_btn", lang), width=110, corner_radius=theme.RADIUS,
            command=lambda: self._pick("light"),
        )
        self.light_btn.pack(side="left", padx=6)
        self._refresh_buttons()

    def _pick(self, val: str):
        self.theme_var.set(val)
        theme.apply_theme(val)
        self._refresh_buttons()

    def _refresh_buttons(self):
        """Явно подсвечивает выбранную тему — заливка+обводка у активной кнопки,
        прозрачная кнопка с рамкой у неактивной. Без этого обе кнопки выглядели
        одинаково и было не видно, какая тема выбрана сейчас."""
        selected = self.theme_var.get()
        for btn, key in ((self.dark_btn, "dark"), (self.light_btn, "light")):
            if key == selected:
                btn.configure(
                    fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER,
                    text_color="#ffffff", border_width=2, border_color=theme.ACCENT,
                )
            else:
                btn.configure(
                    fg_color="transparent", hover_color=theme.COLOR_ENTRY,
                    text_color=theme.COLOR_TEXT, border_width=1, border_color=theme.COLOR_BORDER,
                )

    def save(self, data: dict) -> None:
        data["theme"] = self.theme_var.get()


class ApiKeyStep(_StepFrame):
    def __init__(self, master, data: dict):
        lang = _lang_of(data)
        self._lang = lang
        super().__init__(master, _loc("api_step_title", lang), _loc("api_step_subtitle", lang))
        provider_row = ctk.CTkFrame(self.body, fg_color="transparent")
        provider_row.pack(anchor="w", fill="x", pady=(0, 18))
        provider_col = ctk.CTkFrame(provider_row, fg_color="transparent")
        provider_col.pack(side="left", padx=(0, 24))
        model_col = ctk.CTkFrame(provider_row, fg_color="transparent")
        model_col.pack(side="left")

        ctk.CTkLabel(
            provider_col, text=_loc("api_provider_label", lang), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT,
        ).pack(anchor="w")
        self._provider_map = _provider_options(lang)
        current_provider = data.get("ai_provider", DEFAULT_PROVIDER)
        if current_provider not in AI_PROVIDERS:
            current_provider = DEFAULT_PROVIDER
        self.provider_var = ctk.StringVar(value=_provider_label(current_provider, lang))
        menu = ctk.CTkOptionMenu(provider_col, values=list(self._provider_map), variable=self.provider_var, width=260)
        menu.pack(anchor="w", pady=(4, 0))

        ctk.CTkLabel(
            model_col, text=_loc("live_model_label", lang),
            font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT,
        ).pack(anchor="w")
        self.live_model_var = ctk.StringVar(value=resolve_live_model(data.get("live_model")))
        ctk.CTkOptionMenu(
            model_col, values=list(LIVE_MODELS), variable=self.live_model_var, width=260,
        ).pack(anchor="w", pady=(4, 0))

        ctk.CTkLabel(
            self.body, text=_loc("api_key_label_onboard", lang), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT,
        ).pack(anchor="w")
        # show="•" по умолчанию, но вставка (Ctrl+V/ПКМ) работает всегда — см. ui_theme.enable_paste.
        self.key_entry = _paste_entry(
            self.body, width=460, show="•", placeholder_text=_loc("api_key_placeholder", lang),
            corner_radius=theme.RADIUS,
        )
        self.key_entry.pack(anchor="w", pady=(4, 6))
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
        info_card = ctk.CTkFrame(self.body, fg_color=theme.COLOR_CARD, corner_radius=theme.RADIUS)
        info_card.pack(anchor="w", fill="x", pady=(4, 0))
        ctk.CTkLabel(
            info_card, text=f"ℹ  {_loc('key_help_text', lang)}", font=theme.FONT_BODY,
            text_color=theme.COLOR_TEXT_DIM, wraplength=560, justify="left",
        ).pack(anchor="w", padx=16, pady=(12, 4))
        ctk.CTkButton(
            info_card, text=_loc("open_ai_studio", lang), fg_color="transparent",
            text_color=theme.ACCENT_2, hover_color=theme.COLOR_ENTRY, anchor="w",
            command=lambda: webbrowser.open(help_url),
        ).pack(anchor="w", padx=8, pady=(0, 10))

    def validate(self) -> str | None:
        if not self.key_entry.get().strip():
            return _loc("api_key_required", self._lang)
        return None

    def save(self, data: dict) -> None:
        data["ai_provider"] = self._provider_map.get(self.provider_var.get(), DEFAULT_PROVIDER)
        data["live_model"] = resolve_live_model(self.live_model_var.get())
        data["gemini_api_key"] = self.key_entry.get().strip()


class IdentityStep(_StepFrame):
    def __init__(self, master, data: dict):
        lang = _lang_of(data)
        self._lang = lang
        super().__init__(master, _loc("identity_title", lang), _loc("identity_subtitle", lang))
        left = ctk.CTkFrame(self.body, fg_color="transparent")
        left.pack(side="left", fill="both", expand=True, padx=(0, 24))
        right = ctk.CTkFrame(self.body, fg_color="transparent")
        right.pack(side="left", fill="both", expand=True)

        ctk.CTkLabel(left, text=_loc("name_label", lang), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT).pack(anchor="w")
        self.name_entry = _paste_entry(
            left, width=280, corner_radius=theme.RADIUS, placeholder_text=_loc("name_placeholder", lang),
        )
        self.name_entry.pack(anchor="w", pady=(4, 16))
        self.name_entry.insert(0, data.get("assistant_name", "Pixie"))

        ctk.CTkLabel(left, text=_loc("voice_label_onboard", lang), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT).pack(anchor="w")
        self.voice_var = ctk.StringVar(value=data.get("voice_name", GEMINI_VOICES[0]))
        ctk.CTkOptionMenu(left, values=GEMINI_VOICES, variable=self.voice_var, width=280).pack(anchor="w", pady=(4, 16))

        ctk.CTkLabel(
            left, text=_loc("personality_label_onboard", lang), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT,
        ).pack(anchor="w")
        self._personality_map = _personality_options(lang)
        current_personality = data.get("personality", DEFAULT_PERSONALITY)
        if current_personality not in PERSONALITY_PRESETS:
            current_personality = DEFAULT_PERSONALITY
        self.personality_var = ctk.StringVar(value=personality_label(current_personality, lang))
        ctk.CTkOptionMenu(left, values=list(self._personality_map), variable=self.personality_var, width=280).pack(
            anchor="w", pady=(4, 4)
        )
        self.personality_desc = ctk.CTkLabel(
            left, text="", font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM, wraplength=280, justify="left"
        )
        self.personality_desc.pack(anchor="w", pady=(0, 16))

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
        self.path_entry = _paste_entry(path_row, width=480, corner_radius=theme.RADIUS)
        self.path_entry.pack(side="left")
        self.path_entry.insert(0, data.get("ue_project_path", ""))
        ctk.CTkButton(
            path_row, text=_loc("browse_btn", lang), width=90, corner_radius=theme.RADIUS,
            fg_color="transparent", border_width=1, border_color=theme.COLOR_BORDER,
            text_color=theme.COLOR_TEXT, hover_color=theme.COLOR_ENTRY,
            command=self._browse_folder,
        ).pack(side="left", padx=(8, 0))

        info_card = ctk.CTkFrame(self.body, fg_color=theme.COLOR_CARD, corner_radius=theme.RADIUS)
        info_card.pack(anchor="w", fill="x", pady=(16, 16))
        ctk.CTkLabel(
            info_card, text=_loc("ue_help_text", lang),
            font=theme.FONT_BODY, text_color=theme.COLOR_TEXT_DIM, wraplength=600, justify="left",
        ).pack(anchor="w", padx=16, pady=12)

        ctk.CTkLabel(
            self.body, text=_loc("gdd_label_onboard", lang), font=theme.FONT_LABEL,
            text_color=theme.COLOR_TEXT,
        ).pack(anchor="w")
        gdd_row = ctk.CTkFrame(self.body, fg_color="transparent")
        gdd_row.pack(anchor="w", fill="x", pady=(4, 4))
        self.gdd_label = ctk.CTkLabel(
            gdd_row, text=_gdd_display(data.get("gdd_path", ""), lang), font=theme.FONT_BODY,
            text_color=theme.COLOR_TEXT_DIM,
        )
        self.gdd_label.pack(side="left")
        ctk.CTkButton(
            gdd_row, text=_loc("gdd_upload_btn", lang), width=90, corner_radius=theme.RADIUS,
            fg_color="transparent", border_width=1, border_color=theme.COLOR_BORDER,
            text_color=theme.COLOR_TEXT, hover_color=theme.COLOR_ENTRY,
            command=self._browse_gdd,
        ).pack(side="left", padx=(12, 0))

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
            # ЯВНОЕ подтверждение: зелёный цвет + галочка + временная плашка
            # "Document attached successfully" под полем.
            self.gdd_label.configure(
                text=_gdd_display(self._gdd_path_value, self._lang), text_color=theme.COLOR_SUCCESS,
            )
            self._show_gdd_confirmation()
        except OSError as exc:
            self.gdd_label.configure(text=_loc("gdd_fail", self._lang, error=exc), text_color="#ef4444")

    def _show_gdd_confirmation(self):
        """Кратковременная зелёная плашка-подтверждение под кнопкой Upload…"""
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


class SummaryStep(_StepFrame):
    def __init__(self, master, data: dict):
        lang = _lang_of(data)
        super().__init__(master, _loc("summary_title", lang), _loc("summary_subtitle", lang))
        card = ctk.CTkFrame(self.body, fg_color=theme.COLOR_CARD, corner_radius=theme.RADIUS)
        card.pack(fill="both", expand=True)
        rows = [
            (_loc("language_row", lang), UI_LANGUAGES[lang]["label"]),
            (_loc("assistant_row", lang), data.get("assistant_name", "Pixie")),
            (_loc("voice_row", lang), data.get("voice_name", "Aoede")),
            (_loc("personality_row", lang), personality_label(data.get("personality", DEFAULT_PERSONALITY), lang)),
            (_loc("project_row", lang), project_label(data.get("project_type", DEFAULT_PROJECT_TYPE), lang)),
            (_loc("ue_path_row", lang), data.get("ue_project_path") or _loc("not_set", lang)),
            (_loc("gdd_path_row", lang), data.get("gdd_path") or _loc("not_attached", lang)),
        ]
        for label, value in rows:
            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", padx=20, pady=8)
            ctk.CTkLabel(row, text=label, font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT_DIM, width=200, anchor="w").pack(
                side="left"
            )
            ctk.CTkLabel(row, text=str(value), font=theme.FONT_BODY, text_color=theme.COLOR_TEXT, anchor="w").pack(
                side="left"
            )


class OnboardingWizard(ctk.CTk):
    """Полный анимированный wizard — показывается ТОЛЬКО при первом запуске
    (когда onboarding_complete=False в config.json). Повторное редактирование
    настроек уже настроенного приложения идёт через QuickSettingsWindow ниже."""

    def __init__(self):
        super().__init__()
        self.data = load_config()
        self.title(_loc("wizard_title", _lang_of(self.data)))
        self.geometry(WINDOW_SIZE)
        self.minsize(720, 520)
        self.resizable(True, True)

        theme.apply_theme(self.data.get("theme", "dark"))
        self.configure(fg_color=theme.COLOR_BG)

        self.step_classes = [LanguageStep, WelcomeStep, ApiKeyStep, IdentityStep, UnrealSetupStep, SummaryStep]
        self.step_index = 0
        self.current_step: _StepFrame | None = None

        outer = ctk.CTkFrame(self, fg_color="transparent")
        outer.pack(fill="both", expand=True, padx=36, pady=28)

        self.progress = ctk.CTkProgressBar(outer, height=6, corner_radius=3, progress_color=theme.ACCENT)
        self.progress.pack(fill="x", pady=(0, 24))

        self.content_area = ctk.CTkFrame(outer, fg_color="transparent")
        self.content_area.pack(fill="both", expand=True)

        nav = ctk.CTkFrame(outer, fg_color="transparent")
        nav.pack(fill="x", pady=(20, 0))
        self.back_btn = ctk.CTkButton(
            nav, text="", width=110, corner_radius=theme.RADIUS, fg_color="transparent",
            border_width=1, border_color=theme.COLOR_BORDER, text_color=theme.COLOR_TEXT,
            hover_color=theme.COLOR_ENTRY, command=self._go_back,
        )
        self.back_btn.pack(side="left")
        self.error_label = ctk.CTkLabel(nav, text="", font=theme.FONT_SMALL, text_color="#f87171")
        self.error_label.pack(side="left", padx=16)
        self.next_btn = ctk.CTkButton(
            nav, text="", width=140, corner_radius=theme.RADIUS, fg_color=theme.ACCENT,
            hover_color=theme.ACCENT_HOVER, command=self._go_next,
        )
        self.next_btn.pack(side="right")

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._render_step()

    def _clear_content(self):
        for widget in self.content_area.winfo_children():
            widget.destroy()

    def _on_language_change(self, lang: str):
        """Язык выбран на первом шаге — сразу перерисовываем всё на нём."""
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
        self.progress.set((self.step_index + 1) / len(self.step_classes))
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
        # Если пользователь закрыл окно крестиком до завершения первого запуска —
        # сохраняем то, что уже успел ввести, но НЕ отмечаем онбординг завершённым,
        # чтобы wizard показался снова при следующем запуске (иначе пользователь
        # окажется с неполным config.json и без возможности его донастроить).
        if self.current_step:
            self.current_step.save(self.data)
        save_config(self.data)
        self.destroy()


# ---------------------------------------------------------------------------
# Quick Settings — компактный экран редактирования уже настроенного приложения
# ---------------------------------------------------------------------------

class QuickSettingsWindow(ctk.CTk):
    """Открывается по кнопке "Settings" в дашборде, когда онбординг уже пройден.

    В отличие от OnboardingWizard, это ОДИН прокручиваемый экран со всеми
    сохранёнными параметрами сразу — подписанные поля и выпадающие списки,
    без пошагового "Next →". Пользователю не нужно проходить всю анимированную
    настройку с нуля, чтобы поменять, например, только голос или тему.

    Лицензия Pixie Pro — первая секция: ключ вставляют чаще всего.
    """

    def __init__(self):
        super().__init__()
        self.data = load_config()
        self._lang = _lang_of(self.data)
        L = self._t
        theme.apply_theme(self.data.get("theme", "dark"))
        self.configure(fg_color=theme.COLOR_BG)

        self.title(L("settings_window_title"))
        self.geometry(SETTINGS_WINDOW_SIZE)
        self.minsize(520, 480)
        self.saved = False
        self.reopen = False  # True → окно пересоздаётся на новом языке (см. run_onboarding)

        outer = ctk.CTkFrame(self, fg_color="transparent")
        outer.pack(fill="both", expand=True, padx=28, pady=24)

        ctk.CTkLabel(outer, text=L("settings_title"), font=theme.FONT_TITLE, text_color=theme.COLOR_TEXT).pack(
            anchor="w", pady=(0, 4)
        )
        ctk.CTkLabel(
            outer, text=L("settings_subtitle"),
            font=theme.FONT_SUBTITLE, text_color=theme.COLOR_TEXT_DIM,
        ).pack(anchor="w", pady=(0, 16))

        scroll = ctk.CTkScrollableFrame(outer, fg_color="transparent")
        scroll.pack(fill="both", expand=True)

        self._build_field_license(scroll)
        self._build_field_language(scroll)
        self._build_field_theme(scroll)
        self._build_field_provider_and_key(scroll)
        self._build_field_identity(scroll)
        self._build_field_project(scroll)
        self._build_field_ue(scroll)
        self._build_field_gdd(scroll)
        # Импорт get_audio_device_list из audio_utils (а не из main, чтобы избежать циклического импорта)
        # Функция создаёт собственный PyAudio внутри и гарантированно его закрывает.
        from audio_utils import get_audio_device_list as _gadl
        self._get_audio_device_list = _gadl
        self._build_field_audio(scroll)

        nav = ctk.CTkFrame(outer, fg_color="transparent")
        nav.pack(fill="x", pady=(16, 0))
        ctk.CTkButton(
            nav, text=L("close_btn"), width=110, corner_radius=theme.RADIUS, fg_color="transparent",
            border_width=1, border_color=theme.COLOR_BORDER, text_color=theme.COLOR_TEXT,
            hover_color=theme.COLOR_ENTRY, command=self._on_close,
        ).pack(side="left")
        self.status_label = ctk.CTkLabel(nav, text="", font=theme.FONT_SMALL, text_color="#34d399")
        self.status_label.pack(side="left", padx=16)
        ctk.CTkButton(
            nav, text=L("save_btn"), width=140, corner_radius=theme.RADIUS, fg_color=theme.ACCENT,
            hover_color=theme.ACCENT_HOVER, command=self._save,
        ).pack(side="right")

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _t(self, key: str, **kwargs) -> str:
        return _loc(key, self._lang, **kwargs)

    # --- Секции полей ---

    def _section_label(self, master, text: str, first: bool = False):
        ctk.CTkLabel(master, text=text, font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT).pack(
            anchor="w", pady=(0 if first else 14, 4)
        )

    def _build_field_license(self, master):
        """Секция активации Pixie Pro — карточка вверху: статус + поле ключа."""
        L = self._t
        card = ctk.CTkFrame(master, fg_color=theme.COLOR_CARD, corner_radius=theme.RADIUS)
        card.pack(fill="x", pady=(0, 4))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=16, pady=14)
        self._section_label(inner, L("license_section"), first=True)

        pro_status = licensing.get_license_status()
        if getattr(pro_status, "valid", False):
            status_text = _license_status_text(pro_status, self._lang)
            status_color = theme.COLOR_SUCCESS
        else:
            status_text = f"❌ {translate_reason(getattr(pro_status, 'reason', ''), self._lang)}"
            status_color = "#f87171"

        self._license_status_label = ctk.CTkLabel(
            inner, text=status_text, font=theme.FONT_BODY, text_color=status_color,
            wraplength=500, justify="left",
        )
        self._license_status_label.pack(anchor="w", pady=(0, 6))

        lic_row = ctk.CTkFrame(inner, fg_color="transparent")
        lic_row.pack(anchor="w", fill="x")
        self.license_entry = _paste_entry(
            lic_row, width=380, corner_radius=theme.RADIUS,
            placeholder_text=L("license_placeholder"),
        )
        self.license_entry.pack(side="left")
        if self.data.get("license_key"):
            self.license_entry.insert(0, self.data["license_key"])

        self._activate_btn = ctk.CTkButton(
            lic_row, text=L("activate_btn"), width=110, corner_radius=theme.RADIUS,
            fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER,
            command=self._on_activate_license,
        )
        self._activate_btn.pack(side="left", padx=(8, 0))
        self._activating = False

        ctk.CTkButton(
            inner, text=L("get_license_link"), fg_color="transparent",
            text_color=theme.ACCENT_2, hover_color=theme.COLOR_ENTRY, anchor="w",
            command=lambda: webbrowser.open(licensing.PRO_PURCHASE_URL),
        ).pack(anchor="w", pady=(4, 0))

    def _on_activate_license(self):
        """Проверяет введённый лицензионный ключ и обновляет статус."""
        L = self._t
        if self._activating:
            return
        key = self.license_entry.get().strip()
        if not key:
            self._license_status_label.configure(text=L("license_enter_key"), text_color="#f87171")
            return

        # Сетевой запрос (до ~20 с при плохом DNS) идёт в фоновом потоке, чтобы
        # окно не зависало («Не отвечает») и не рисовало обрывки старого текста.
        self._activating = True
        self._activate_btn.configure(state="disabled")
        base = L("license_activating").rstrip("…. ")
        box: dict = {}

        def worker():
            try:
                box["result"] = licensing.apply_license_key(key)
            except Exception as exc:  # не даём потоку умереть молча
                box["error"] = exc

        threading.Thread(target=worker, daemon=True).start()

        def poll(tick=0):
            try:
                if not self.winfo_exists():
                    return
            except Exception:  # окно уже закрыто
                return
            if "result" not in box and "error" not in box:
                self._license_status_label.configure(
                    text=base + "." * (tick % 3 + 1), text_color=theme.COLOR_TEXT_DIM
                )
                self.after(350, poll, tick + 1)
                return
            self._activating = False
            self._activate_btn.configure(state="normal")
            if "error" in box:
                self._license_status_label.configure(
                    text=f"❌ {box['error']}", text_color="#f87171"
                )
                return
            self._finish_activation(box["result"])

        poll()

    def _finish_activation(self, result):
        L = self._t
        if result.valid:
            # apply_license_key сохранил в config.json уже привязанный к этому ПК
            # ключ. Синхронизируем self.data и поле ввода — иначе кнопка Save
            # перезапишет config.json старым значением и сотрёт активацию.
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
                text=f"❌ {translate_reason(result.reason, self._lang)}", text_color="#f87171"
            )

    def _build_field_language(self, master):
        self._section_label(master, self._t("language_label"))
        labels = [info["label"] for info in UI_LANGUAGES.values()]
        self._lang_label_to_key = {info["label"]: key for key, info in UI_LANGUAGES.items()}
        self.lang_var = ctk.StringVar(value=UI_LANGUAGES[self._lang]["label"])
        ctk.CTkOptionMenu(master, values=labels, variable=self.lang_var, width=320).pack(anchor="w")

    def _build_field_theme(self, master):
        self._section_label(master, self._t("theme_label"))
        row = ctk.CTkFrame(master, fg_color="transparent")
        row.pack(anchor="w")
        self.theme_var = ctk.StringVar(value=self.data.get("theme", "dark"))
        self.dark_btn = ctk.CTkButton(row, text=self._t("dark_btn"), width=110, corner_radius=theme.RADIUS,
                                       command=lambda: self._pick_theme("dark"))
        self.dark_btn.pack(side="left", padx=(0, 6))
        self.light_btn = ctk.CTkButton(row, text=self._t("light_btn"), width=110, corner_radius=theme.RADIUS,
                                        command=lambda: self._pick_theme("light"))
        self.light_btn.pack(side="left")
        self._refresh_theme_buttons()

    def _pick_theme(self, val: str):
        self.theme_var.set(val)
        theme.apply_theme(val)
        self._refresh_theme_buttons()

    def _refresh_theme_buttons(self):
        selected = self.theme_var.get()
        for btn, key in ((self.dark_btn, "dark"), (self.light_btn, "light")):
            if key == selected:
                btn.configure(fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER,
                              text_color="#ffffff", border_width=2, border_color=theme.ACCENT)
            else:
                btn.configure(fg_color="transparent", hover_color=theme.COLOR_ENTRY,
                              text_color=theme.COLOR_TEXT, border_width=1, border_color=theme.COLOR_BORDER)

    def _build_field_provider_and_key(self, master):
        L = self._t
        self._section_label(master, L("ai_provider_label"))
        self._provider_label_to_key = _provider_options(self._lang)
        current_provider = self.data.get("ai_provider", DEFAULT_PROVIDER)
        if current_provider not in AI_PROVIDERS:
            current_provider = DEFAULT_PROVIDER
        self.provider_var = ctk.StringVar(value=_provider_label(current_provider, self._lang))
        ctk.CTkOptionMenu(
            master, values=list(self._provider_label_to_key), variable=self.provider_var, width=320,
        ).pack(anchor="w")

        self._section_label(master, L("live_model_label"))
        self.live_model_var = ctk.StringVar(value=resolve_live_model(self.data.get("live_model")))
        ctk.CTkOptionMenu(master, values=list(LIVE_MODELS), variable=self.live_model_var, width=320).pack(anchor="w")

        self._section_label(master, L("api_key_label"))
        key_row = ctk.CTkFrame(master, fg_color="transparent")
        key_row.pack(anchor="w", fill="x")
        self.key_entry = _paste_entry(key_row, width=380, show="•", corner_radius=theme.RADIUS)
        self.key_entry.pack(side="left")
        if self.data.get("gemini_api_key"):
            self.key_entry.insert(0, self.data["gemini_api_key"])
        self.show_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            key_row, text=L("show_key"), variable=self.show_var, font=theme.FONT_SMALL,
            command=lambda: self.key_entry.configure(show="" if self.show_var.get() else "•"),
        ).pack(side="left", padx=(12, 0))

    def _build_field_identity(self, master):
        L = self._t
        self._section_label(master, L("assistant_name_label"))
        self.name_entry = _paste_entry(master, width=320, corner_radius=theme.RADIUS)
        self.name_entry.pack(anchor="w")
        self.name_entry.insert(0, self.data.get("assistant_name", "Pixie"))

        self._section_label(master, L("voice_label"))
        self.voice_var = ctk.StringVar(value=self.data.get("voice_name", GEMINI_VOICES[0]))
        ctk.CTkOptionMenu(master, values=GEMINI_VOICES, variable=self.voice_var, width=320).pack(anchor="w")

        self._section_label(master, L("personality_label"))
        self._personality_label_to_key = _personality_options(self._lang)
        current_personality = self.data.get("personality", DEFAULT_PERSONALITY)
        if current_personality not in PERSONALITY_PRESETS:
            current_personality = DEFAULT_PERSONALITY
        self.personality_var = ctk.StringVar(value=personality_label(current_personality, self._lang))
        ctk.CTkOptionMenu(
            master, values=list(self._personality_label_to_key),
            variable=self.personality_var, width=320,
        ).pack(anchor="w")

    def _build_field_project(self, master):
        self._section_label(master, self._t("project_type_label"))
        self._project_label_to_key = _project_options(self._lang)
        current_project = self.data.get("project_type", DEFAULT_PROJECT_TYPE)
        if current_project not in PROJECT_TYPES:
            current_project = DEFAULT_PROJECT_TYPE
        self.project_var = ctk.StringVar(value=project_label(current_project, self._lang))
        ctk.CTkOptionMenu(
            master, values=list(self._project_label_to_key),
            variable=self.project_var, width=320,
        ).pack(anchor="w")

    def _build_field_ue(self, master):
        self._section_label(master, self._t("ue_folder_label"))
        row = ctk.CTkFrame(master, fg_color="transparent")
        row.pack(anchor="w", fill="x")
        self.path_entry = _paste_entry(row, width=380, corner_radius=theme.RADIUS)
        self.path_entry.pack(side="left")
        self.path_entry.insert(0, self.data.get("ue_project_path", ""))
        ctk.CTkButton(
            row, text=self._t("browse_btn"), width=90, corner_radius=theme.RADIUS,
            fg_color="transparent", border_width=1, border_color=theme.COLOR_BORDER,
            text_color=theme.COLOR_TEXT, hover_color=theme.COLOR_ENTRY,
            command=self._browse_folder,
        ).pack(side="left", padx=(8, 0))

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
        self.gdd_label = ctk.CTkLabel(
            row, text=_gdd_display(self._gdd_path_value, self._lang), font=theme.FONT_BODY,
            text_color=theme.COLOR_TEXT_DIM,
        )
        self.gdd_label.pack(side="left")
        ctk.CTkButton(
            row, text=self._t("gdd_upload_btn"), width=90, corner_radius=theme.RADIUS,
            fg_color="transparent", border_width=1, border_color=theme.COLOR_BORDER,
            text_color=theme.COLOR_TEXT, hover_color=theme.COLOR_ENTRY,
            command=self._browse_gdd,
        ).pack(side="left", padx=(12, 0))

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
            self.gdd_label.configure(text=self._t("gdd_fail", error=exc), text_color="#ef4444")

    # --- Audio Settings ---

    def _build_field_audio(self, master):
        """Секция выбора аудиоустройств ввода/вывода.

        Создаёт временный PyAudio для перечисления устройств.
        Первый пункт — "По умолчанию" (соответствует null в config.json).
        """
        L = self._t
        default_item = L("audio_default")
        self._section_label(master, L("audio_section"))

        # Создаём временный PyAudio для опроса устройств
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
        ctk.CTkLabel(
            master, text=L("mic_hint"),
            font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))

        # Собираем список микрофонов
        mic_items = [default_item]
        self._audio_index_map = {default_item: None}  # display_name -> index or None
        if _p is not None:
            try:
                for idx, display in self._get_audio_device_list(want_input=True):
                    mic_items.append(display)
                    self._audio_index_map[display] = idx
            except Exception:
                pass

        # Текущее сохранённое значение
        current_input = self.data.get("audio_input_device")
        current_input_display = default_item
        if current_input is not None:
            for display, idx in self._audio_index_map.items():
                if idx == current_input:
                    current_input_display = display
                    break

        self.audio_input_var = ctk.StringVar(value=current_input_display)
        ctk.CTkOptionMenu(
            master, values=mic_items, variable=self.audio_input_var, width=420,
            fg_color=theme.ACCENT, button_color=theme.ACCENT_HOVER, button_hover_color=theme.ACCENT_HOVER,
        ).pack(anchor="w", pady=(0, 16))

        # --- Speakers (Output Device) ---
        ctk.CTkLabel(
            master, text=L("output_label"), font=theme.FONT_LABEL, text_color=theme.COLOR_TEXT
        ).pack(anchor="w")
        ctk.CTkLabel(
            master, text=L("output_hint"),
            font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM,
        ).pack(anchor="w", pady=(0, 4))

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
        current_output_display = default_item
        if current_output is not None:
            for display, idx in self._audio_spk_map.items():
                if idx == current_output:
                    current_output_display = display
                    break

        self.audio_output_var = ctk.StringVar(value=current_output_display)
        ctk.CTkOptionMenu(
            master, values=spk_items, variable=self.audio_output_var, width=420,
            fg_color=theme.ACCENT, button_color=theme.ACCENT_HOVER, button_hover_color=theme.ACCENT_HOVER,
        ).pack(anchor="w", pady=(0, 16))

        # Освобождаем PyAudio
        if _p is not None:
            try:
                _p.terminate()
            except Exception:
                pass

    # --- Сохранение ---

    def _collect(self) -> dict:
        self.data["language"] = self._lang_label_to_key.get(self.lang_var.get(), DEFAULT_UI_LANGUAGE)
        self.data["theme"] = self.theme_var.get()
        self.data["ai_provider"] = self._provider_label_to_key.get(self.provider_var.get(), DEFAULT_PROVIDER)
        self.data["live_model"] = resolve_live_model(self.live_model_var.get())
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
        self.data["onboarding_complete"] = True
        return self.data

    def _save(self):
        data = self._collect()
        save_config(data)
        self.saved = True
        if data["language"] != self._lang:
            # Язык сменился — пересоздаём окно уже на новом языке.
            self.reopen = True
            self.destroy()
            return
        self.status_label.configure(text=self._t("saved_label"))
        self.after(1500, lambda: self.status_label.configure(text=""))

    def _on_close(self):
        self.destroy()


def run_onboarding(edit_mode: bool = False) -> dict:
    """Точка входа.

    edit_mode=False (первый запуск, onboarding_complete=False) → полный
    анимированный wizard по шагам (OnboardingWizard).

    edit_mode=True (пользователь уже настроен и открыл "Settings" из
    дашборда) → компактный QuickSettingsWindow со всеми полями на одном
    экране, без повторного прохождения шагов с нуля. После смены языка
    окно открывается заново уже на нём.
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
