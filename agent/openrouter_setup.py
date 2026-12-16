"""openrouter_setup.py: the "Connect OpenRouter" page, shown inside the Pixie window.

Replaces any console work of the second brain's OpenRouter mode: the page explains both steps in place
and runs them in the background.

  1. Save the OpenRouter API key: pasted here, checked against GET /key, stored encrypted (DPAPI).
  2. Pick the model: the tool-capable models from GET /models, with their context size and price.

The dashboard (app_shell.py) hides its home cards and packs this page into the same window;
the "Back" button calls on_back(). Every text comes from localization.py in the UI language.
"""

from __future__ import annotations

import threading
import webbrowser

import customtkinter as ctk

import openrouter_agent
import ui_theme as theme
from config_loader import update_config
from localization import _ as _loc

STEP_PENDING = "pending"
STEP_ACTIVE = "active"
STEP_DONE = "done"

# Wraplength = page width − these paddings (the page follows the window: 480…540 px wide + DPI scaling).
HEAD_WRAP_PAD = 44
BODY_WRAP_PAD = 60
TITLE_WRAP_PAD = 96

# validate_key() failure code → the text that explains it.
_KEY_ERROR_KEYS = {
    "empty": "openrouter_setup_step1_err_empty",
    "auth": "openrouter_setup_step1_err_auth",
    "network": "openrouter_setup_step1_err_network",
    "default": "openrouter_setup_step1_err_start",
}


class OpenRouterSetupPage(ctk.CTkFrame):
    """The "Connect OpenRouter" page: two explained steps, no console.

    master: the dashboard window; lang: UI language; config: config.json contents;
    status: openrouter_agent.OpenRouterStatus or None (then it is checked on open);
    on_back(): the dashboard closes this page; on_changed(status): a new OpenRouter status is known.
    """

    def __init__(self, master, lang: str, config: dict, status=None, on_back=None, on_changed=None):
        super().__init__(master, fg_color="transparent")
        self._lang = lang
        self._config = dict(config or {})
        self._status = status
        self._on_back = on_back
        self._on_changed = on_changed

        self._key_form_open = bool(status is None or not self._key_ok())
        self._key_value = ""
        self._key_var: ctk.StringVar | None = None
        self._checking = False
        self._key_error = ""
        self._key_detail = ""

        self._models: list[dict] = []
        self._models_loading = False
        self._models_error = False
        self._models_ready = False
        self._model_var: ctk.StringVar | None = None
        self._model_labels: dict[str, str] = {}     # option label → model id
        self._model_ids: dict[str, dict] = {}       # model id → model dict
        self._change_model = False
        self._wrap_labels: list[tuple[ctk.CTkLabel, int]] = []
        self._head_wrap_count = 0

        self._build()
        self.bind("<Configure>", self._on_resize)
        self._refresh_status()

    # ------------------------------------------------------------------
    # Layout helpers (the same look as claude_setup.py)
    # ------------------------------------------------------------------
    def _t(self, key: str, **kwargs) -> str:
        return _loc(key, self._lang, **kwargs)

    def _key_ok(self) -> bool:
        return bool(self._status is not None and self._status.code in ("ready", "no_model"))

    def _logical_width(self) -> float:
        width = self.winfo_width()
        if width <= 1:
            return 0.0
        try:
            scale = self._get_widget_scaling() or 1.0
        except Exception:
            scale = 1.0
        return width / scale

    def _wrap_label(self, master, text: str, font, color, wrap_pad: int, **pack_kwargs) -> ctk.CTkLabel:
        width = self._logical_width()
        label = ctk.CTkLabel(master, text=text, font=font, text_color=color, justify="left", anchor="w",
                             wraplength=max(160, width - wrap_pad) if width else 430)
        label.pack(**pack_kwargs)
        self._wrap_labels.append((label, wrap_pad))
        return label

    def _on_resize(self, event=None):
        width = self._logical_width()
        if not width:
            return
        for label, wrap_pad in self._wrap_labels:
            try:
                label.configure(wraplength=max(160, width - wrap_pad))
            except Exception:
                pass

    def _build(self):
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x")
        theme.button(top, self._t("openrouter_setup_back"), "link", height=30, command=self._back).pack(side="left")

        head = theme.card(self)
        head.pack(fill="x", pady=(6, 10))
        ctk.CTkLabel(head, text=self._t("openrouter_setup_title"), font=theme.FONT_TITLE,
                     text_color=theme.COLOR_TEXT, anchor="w").pack(fill="x", padx=16, pady=(12, 2))
        self._wrap_label(head, self._t("openrouter_setup_subtitle"), theme.FONT_BODY, theme.COLOR_TEXT_DIM,
                         HEAD_WRAP_PAD, fill="x", padx=16, pady=(0, 12))

        self._body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self._body.pack(fill="both", expand=True)
        self._head_wrap_count = len(self._wrap_labels)
        self._render()

    def _note(self, master, text: str, color=theme.COLOR_TEXT_DIM, font=theme.FONT_BODY) -> ctk.CTkLabel:
        return self._wrap_label(master, text, font, color, BODY_WRAP_PAD, fill="x", pady=(0, 6))

    def _step(self, number: str, title: str, desc: str, state: str) -> ctk.CTkFrame:
        card = theme.card(self._body)
        card.pack(fill="x", pady=(0, 10))
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(12, 0))
        if state == STEP_DONE:
            badge_fg, badge_text, badge_color = theme.COLOR_SUCCESS, "✓", "#ffffff"
        elif state == STEP_ACTIVE:
            badge_fg, badge_text, badge_color = theme.ACCENT, number, "#ffffff"
        else:
            badge_fg, badge_text, badge_color = theme.COLOR_CONTROL, number, theme.COLOR_TEXT_DIM
        ctk.CTkLabel(row, text=badge_text, font=theme.FONT_LABEL, width=26, height=26, corner_radius=13,
                     fg_color=badge_fg, text_color=badge_color).pack(side="left", padx=(0, 10))
        self._wrap_label(row, title, theme.FONT_LABEL, theme.COLOR_TEXT, TITLE_WRAP_PAD,
                         side="left", fill="x", expand=True)
        self._wrap_label(card, desc, theme.FONT_BODY, theme.COLOR_TEXT_DIM, BODY_WRAP_PAD,
                         fill="x", padx=16, pady=(6, 8))
        body = ctk.CTkFrame(card, fg_color="transparent")
        body.pack(fill="x", padx=16, pady=(0, 12))
        return body

    # ------------------------------------------------------------------
    # Content (rebuilt whenever a step changes)
    # ------------------------------------------------------------------
    def _render(self):
        for child in list(self._body.winfo_children()):
            child.destroy()
        del self._wrap_labels[self._head_wrap_count:]      # the header labels stay, the step labels are rebuilt
        self._key_var = None
        self._model_var = None
        self._model_info = None
        code = self._status.code if self._status is not None else ""
        if code == "disabled":
            self._render_disabled()
            return
        key_ok = self._key_ok()
        signed_in = code == "ready"
        self._render_step1(key_ok)
        self._render_step2(key_ok, signed_in)
        if signed_in and not self._change_model:
            self._render_done()

    def _render_disabled(self):
        card = theme.card(self._body)
        card.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(card, text=self._t("openrouter_setup_disabled_title"), font=theme.FONT_LABEL,
                     text_color=theme.COLOR_TEXT, anchor="w").pack(fill="x", padx=16, pady=(14, 2))
        self._wrap_label(card, self._t("openrouter_setup_disabled_text"), theme.FONT_BODY, theme.COLOR_TEXT_DIM,
                         BODY_WRAP_PAD, fill="x", padx=16, pady=(0, 14))

    def _render_step1(self, key_ok: bool):
        state = STEP_DONE if key_ok else STEP_ACTIVE
        body = self._step("1", self._t("openrouter_setup_step1_title"),
                          self._t("openrouter_setup_step1_desc"), state)
        if key_ok and not self._key_form_open:
            tail = (self._status.key_tail if self._status else "") or ""
            self._note(body, self._t("openrouter_setup_step1_ready", masked=tail), theme.COLOR_SUCCESS)
            theme.button(body, self._t("openrouter_setup_step1_change_btn"), "secondary", height=34,
                         command=self._open_key_form).pack(fill="x", pady=(0, 4))
            return
        ctk.CTkLabel(body, text=self._t("openrouter_setup_step1_key_label"), font=theme.FONT_SMALL,
                     text_color=theme.COLOR_TEXT_DIM, anchor="w").pack(fill="x", pady=(2, 2))
        self._key_var = ctk.StringVar(value=self._key_value)
        entry = ctk.CTkEntry(body, textvariable=self._key_var, show="•",
                             placeholder_text=self._t("openrouter_setup_step1_key_placeholder"),
                             corner_radius=theme.PILL, height=36, font=theme.FONT_BODY)
        theme.enable_paste(entry)
        entry.pack(fill="x", pady=(0, 6))
        entry.bind("<Return>", lambda _event: self._start_check_key())
        self._key_var.trace_add("write", lambda *_args: self._remember_key())
        if self._checking:
            self._note(body, self._t("openrouter_setup_step1_checking"), theme.ACCENT)
            busy = theme.button(body, self._t("openrouter_setup_step1_checking"), "secondary", height=36)
            busy.configure(state="disabled")
            busy.pack(fill="x", pady=(0, 4))
        else:
            if self._key_error:
                self._note(body, self._t(_KEY_ERROR_KEYS.get(self._key_error, _KEY_ERROR_KEYS["default"])),
                           theme.COLOR_DANGER)
                if self._key_detail:
                    self._note(body, self._t("openrouter_setup_detail", detail=self._key_detail),
                               theme.COLOR_TEXT_DIM, theme.FONT_SMALL)
            theme.button(body, self._t("openrouter_setup_step1_check_btn"), "primary", height=36,
                         command=self._start_check_key).pack(fill="x", pady=(0, 6))
        theme.button(body, self._t("openrouter_setup_step1_get_btn"), "ghost", height=30, font=theme.FONT_SMALL,
                     command=self._open_keys_page).pack(fill="x", pady=(0, 2))
        self._note(body, self._t("openrouter_setup_step1_note"), theme.COLOR_TEXT_DIM, theme.FONT_SMALL)

    def _render_step2(self, key_ok: bool, saved: bool):
        state = STEP_DONE if saved else (STEP_ACTIVE if key_ok else STEP_PENDING)
        body = self._step("2", self._t("openrouter_setup_step2_title"),
                          self._t("openrouter_setup_step2_desc"), state)
        if not key_ok:
            self._note(body, self._t("openrouter_setup_step2_key_first"))
            return
        saved_model = (self._status.model if saved else "") or ""
        if saved and not self._change_model:
            self._note(body, self._t("openrouter_setup_done_model", model=saved_model), theme.COLOR_SUCCESS)
            theme.button(body, self._t("openrouter_choose_model_btn"), "secondary", height=34,
                         command=self._open_model_chooser).pack(fill="x", pady=(0, 4))
            return
        if self._models_loading:
            self._note(body, self._t("openrouter_setup_step2_loading"), theme.ACCENT)
            return
        if self._models_error:
            self._note(body, self._t("openrouter_setup_step2_err_network"), theme.COLOR_DANGER)
            theme.button(body, self._t("openrouter_setup_step2_retry_btn"), "secondary", height=34,
                         command=self._load_models).pack(fill="x", pady=(0, 4))
            return
        if not self._models:
            self._note(body, self._t("openrouter_setup_step2_no_tools"))
            return
        labels = list(self._model_labels)
        ctk.CTkLabel(body, text=self._t("openrouter_setup_step2_model_label"), font=theme.FONT_SMALL,
                     text_color=theme.COLOR_TEXT_DIM, anchor="w").pack(fill="x", pady=(2, 2))
        current = ""
        for label, model_id in self._model_labels.items():
            if model_id == saved_model:
                current = label
                break
        if not current:
            current = labels[0]
        self._model_var = ctk.StringVar(value=current)
        theme.option_menu(body, values=labels, variable=self._model_var, width=380,
                          command=self._on_model_pick).pack(fill="x", pady=(0, 4))
        self._model_info = self._note(body, self._model_info_text(self._model_labels.get(current, "")),
                                      theme.COLOR_TEXT_DIM, theme.FONT_SMALL)
        theme.button(body, self._t("openrouter_setup_step2_save_btn"), "primary", height=36,
                     command=self._save_model).pack(fill="x", pady=(4, 4))

    def _render_done(self):
        card = theme.card(self._body)
        card.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(card, text=self._t("openrouter_setup_done_title"), font=theme.FONT_LABEL,
                     text_color=theme.COLOR_SUCCESS, anchor="w").pack(fill="x", padx=16, pady=(14, 2))
        model = (self._status.model if self._status else "") or ""
        self._wrap_label(card, self._t("openrouter_setup_done_model", model=model), theme.FONT_BODY,
                         theme.COLOR_TEXT, BODY_WRAP_PAD, fill="x", padx=16, pady=(0, 4))
        self._wrap_label(card, self._t("openrouter_setup_done_text"), theme.FONT_BODY, theme.COLOR_TEXT_DIM,
                         BODY_WRAP_PAD, fill="x", padx=16, pady=(0, 10))
        theme.button(card, self._t("openrouter_setup_done_btn"), "primary", height=38,
                     command=self._back).pack(fill="x", padx=16, pady=(0, 12))

    # ------------------------------------------------------------------
    # Formatting the model info line
    # ------------------------------------------------------------------
    def _format_context(self, value: int) -> str:
        if not value:
            return "—"
        if value >= 1_000_000:
            text = f"{value / 1_000_000:.1f}".rstrip("0").rstrip(".")
            return f"{text}M"
        return f"{max(1, round(value / 1000))}K"

    def _format_price(self, value) -> str:
        if value is None:
            return "—"
        if value <= 0:
            return self._t("openrouter_setup_free")
        return f"${value:.3f}" if value < 0.01 else f"${value:.2f}"

    def _model_info_text(self, model_id: str) -> str:
        info = self._model_ids.get(model_id) or {}
        return self._t("openrouter_setup_step2_info",
                       context=self._format_context(int(info.get("context_length") or 0)),
                       prompt_price=self._format_price(info.get("prompt_price")),
                       completion_price=self._format_price(info.get("completion_price")))

    # ------------------------------------------------------------------
    # Worker callbacks (workers report through _ui: everything on the Tk thread)
    # ------------------------------------------------------------------
    def _ui(self, callback):
        """Runs callback on the Tk thread if the page is still on screen."""
        try:
            if self.winfo_exists():
                self.after(0, callback)
        except Exception:
            pass

    def _refresh_status(self):
        cfg = dict(self._config)

        def work():
            status = openrouter_agent.check_status(cfg, use_cache=False)
            self._ui(lambda: self._apply_status(status))

        threading.Thread(target=work, daemon=True).start()

    def _apply_status(self, status):
        if status is None:
            return
        self._status = status
        if status.code == "ready":
            self._change_model = False
        if status.code in ("ready", "no_model") and not self._models_ready and not self._models_loading:
            self._load_models()
        else:
            self._render()
        if self._on_changed:
            self._on_changed(status)

    # ------------------------------------------------------------------
    # Step 1: the API key
    # ------------------------------------------------------------------
    def _remember_key(self):
        if self._key_var is None:
            return
        try:
            self._key_value = self._key_var.get()
        except Exception:
            pass

    def _open_key_form(self):
        self._key_form_open = True
        self._key_value = ""
        self._key_error = ""
        self._key_detail = ""
        self._render()

    def _open_keys_page(self):
        try:
            webbrowser.open(openrouter_agent.KEYS_PAGE)
        except Exception:
            pass

    def _start_check_key(self):
        if self._checking:
            return
        key = (self._key_value or "").strip()
        if not key:
            self._key_error = "empty"
            self._key_detail = ""
            self._render()
            return
        self._checking = True
        self._key_error = ""
        self._key_detail = ""
        self._render()
        cfg = dict(self._config)

        def work():
            try:
                info = openrouter_agent.validate_key(key)
            except openrouter_agent.OpenRouterError as exc:
                code = exc.code if exc.code in ("auth", "network", "timeout") else "default"
                self._ui(lambda: self._key_check_failed(code, exc.message))
                return
            except Exception as exc:
                self._ui(lambda: self._key_check_failed("default", str(exc)[:200]))
                return
            self._ui(lambda: self._key_check_done(key, info, cfg))

        threading.Thread(target=work, daemon=True).start()

    def _key_check_done(self, key: str, info: dict, cfg: dict):
        self._checking = False
        try:
            update_config(openrouter_api_key=key)
        except Exception:
            pass
        self._config["openrouter_api_key"] = key
        self._key_form_open = False
        self._key_value = ""
        self._key_error = ""
        self._key_detail = ""
        openrouter_agent.forget_status()
        status = openrouter_agent.check_status(dict(self._config), use_cache=False,
                                                validate=lambda _k: dict(info or {}))
        self._apply_status(status)

    def _key_check_failed(self, code: str, detail: str = ""):
        self._checking = False
        self._key_error = code
        self._key_detail = detail if code == "default" else ""
        self._render()

    # ------------------------------------------------------------------
    # Step 2: the model
    # ------------------------------------------------------------------
    def _open_model_chooser(self):
        self._change_model = True
        if not self._models_ready and not self._models_loading:
            self._load_models()
        else:
            self._render()

    def _load_models(self):
        if self._models_loading:
            return
        key = openrouter_agent.api_key_from(self._config)
        if not key:
            self._models_error = True
            self._render()
            return
        self._models_loading = True
        self._models_error = False
        self._render()

        def work():
            try:
                models = openrouter_agent.list_models(api_key=key, tools_only=True)
            except Exception:
                self._ui(self._models_failed)
                return
            self._ui(lambda: self._models_loaded(models))

        threading.Thread(target=work, daemon=True).start()

    def _models_loaded(self, models: list[dict]):
        self._models_loading = False
        self._models_error = False
        preferred = {mid: i for i, mid in enumerate(openrouter_agent.PREFERRED_MODELS)}
        ordered = sorted(models or [], key=lambda m: (preferred.get(m["id"], len(preferred)), m["name"].lower()))
        self._models = ordered
        self._models_ready = True
        self._model_labels = {}
        self._model_ids = {}
        names: dict[str, int] = {}
        for model in ordered:
            name = model["name"] or model["id"]
            names[name] = names.get(name, 0) + 1
        for model in ordered:
            name = model["name"] or model["id"]
            label = name if names[name] == 1 else f"{name} · {model['id']}"
            self._model_labels[label] = model["id"]
            self._model_ids[model["id"]] = model
        self._render()

    def _models_failed(self):
        self._models_loading = False
        self._models_error = True
        self._render()

    def _on_model_pick(self, label: str):
        model_id = self._model_labels.get(label, "")
        info = getattr(self, "_model_info", None)
        if info is not None:
            try:
                info.configure(text=self._model_info_text(model_id))
            except Exception:
                pass

    def _save_model(self):
        label = self._model_var.get() if self._model_var is not None else ""
        model_id = self._model_labels.get(label, "")
        if not model_id:
            return
        try:
            update_config(openrouter_model=model_id)
        except Exception:
            pass
        self._config["openrouter_model"] = model_id
        self._change_model = False
        status = openrouter_agent.check_status(dict(self._config), use_cache=True)
        self._apply_status(status)

    # ------------------------------------------------------------------
    # Leaving the page
    # ------------------------------------------------------------------
    def _back(self):
        if self._on_back:
            self._on_back()

    def close(self):
        try:
            self.destroy()
        except Exception:
            pass
