"""openrouter_setup.py: the "Connect OpenRouter" page, shown inside the Pixie window.

Replaces any console work of the second brain's OpenRouter mode: the page explains both steps in place
and runs them in the background.

  1. Save the OpenRouter API key: pasted here, checked against GET /key, stored encrypted (DPAPI).
  2. Pick the model: the tool-capable models from GET /models with their live prices. The list is
     kept in openrouter_models.json and re-synced with openrouter.ai on every app start (at most
     once per openrouter_agent.MODELS_MAX_AGE) and on demand with "Update prices". The picker is a
     searchable list inside the window — never a dropdown taller than the app.

The dashboard (app_shell.py) hides its home cards and packs this page into the same window;
the "Back" button calls on_back(). Every text comes from localization.py in the UI language.
"""

from __future__ import annotations

import threading
import time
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

# The picker draws its rows in batches: OpenRouter lists 400+ tool-capable models, all at once is slow.
PICKER_BATCH = 30
PICKER_SEARCH_DELAY_MS = 180

# validate_key() failure code → the text that explains it.
_KEY_ERROR_KEYS = {
    "empty": "openrouter_setup_step1_err_empty",
    "auth": "openrouter_setup_step1_err_auth",
    "network": "openrouter_setup_step1_err_network",
    "default": "openrouter_setup_step1_err_start",
}


def filter_models(names: dict[str, str], query: str) -> list[str]:
    """Model ids matching the search box: every word has to appear in the name or in the id.

    names: model id → the name shown in the picker (already in picker order). Pure function,
    so the picker logic is unit-testable without a window.
    """
    words = [w for w in str(query or "").lower().split() if w]
    if not words:
        return list(names)
    return [mid for mid in names
            if all(w in names.get(mid, "").lower() or w in mid.lower() for w in words)]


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
        self._key_form_forced = False        # the user pressed "Change the key": keep the form open
        self._key_value = ""
        self._key_var: ctk.StringVar | None = None
        self._checking = False
        self._key_error = ""
        self._key_detail = ""

        self._models: list[dict] = []
        self._models_loading = False
        self._models_error = False
        self._models_ready = False
        self._models_synced_at = 0.0                # when the prices were last read from openrouter.ai
        self._model_names: dict[str, str] = {}     # model id → the name shown in the picker
        self._model_ids: dict[str, dict] = {}       # model id → model dict (in picker order)
        self._pending_model_id = ""                 # picked in the picker, not saved yet
        self._change_model = False
        self._picker_open = False
        self._picker_frame: ctk.CTkFrame | None = None
        self._picker_list: ctk.CTkScrollableFrame | None = None
        self._picker_search: ctk.CTkEntry | None = None
        self._picker_search_var: ctk.StringVar | None = None
        self._picker_count: ctk.CTkLabel | None = None
        self._picker_query = ""
        self._picker_shown = PICKER_BATCH
        self._picker_matches: list[str] = []
        self._picker_job = None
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
        body = ctk.CTkFrame(card, fg_color="transparent")
        if state == STEP_DONE:
            body.pack(fill="x", padx=16, pady=(6, 12))    # the explanation is only for a step still to do
        else:
            self._wrap_label(card, desc, theme.FONT_BODY, theme.COLOR_TEXT_DIM, BODY_WRAP_PAD,
                             fill="x", padx=16, pady=(6, 8))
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
        code = self._status.code if self._status is not None else ""
        if code == "disabled":
            self._render_disabled()
        else:
            key_ok = self._key_ok()
            signed_in = code == "ready"
            self._render_step1(key_ok)
            self._render_step2(key_ok, signed_in)
            if signed_in and not self._change_model:
                self._render_done()
        if self._picker_open:
            self._render_picker()      # the list follows the state too (models arrived / prices updated)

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
            info = self._model_info_text(saved_model)
            if info:
                self._note(body, info, theme.COLOR_TEXT_DIM, theme.FONT_SMALL)
            theme.button(body, self._t("openrouter_choose_model_btn"), "secondary", height=34,
                         command=self._open_model_chooser).pack(fill="x", pady=(2, 4))
            self._sync_note(body)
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
        model_id = self._chosen_model_id(saved_model)
        self._note(body, self._t("openrouter_setup_done_model", model=model_id), theme.COLOR_TEXT)
        info = self._model_info_text(model_id)
        if info:
            self._note(body, info, theme.COLOR_TEXT_DIM, theme.FONT_SMALL)
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x", pady=(2, 4))
        row.grid_columnconfigure((0, 1), weight=1, uniform="half")
        theme.button(row, self._t("openrouter_choose_model_btn"), "secondary", height=36,
                     command=self._open_model_picker).grid(row=0, column=0, sticky="ew", padx=(0, 5))
        theme.button(row, self._t("openrouter_setup_step2_save_btn"), "primary", height=36,
                     command=self._save_model).grid(row=0, column=1, sticky="ew", padx=(5, 0))
        self._sync_note(body)

    def _render_done(self):
        # Everything works: one button back to the home screen (no paragraph to scroll past).
        theme.button(self._body, self._t("openrouter_setup_done_btn"), "primary", height=40,
                     command=self._back).pack(fill="x", pady=(2, 10))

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

    def _short_price(self, model_id: str) -> str:
        """'$0.15 / $0.60' (input / output per 1M tokens) for a picker row; 'free' for a :free model."""
        info = self._model_ids.get(model_id) or {}
        prompt, completion = info.get("prompt_price"), info.get("completion_price")
        if prompt is None and completion is None:
            return ""
        if (prompt or 0) <= 0 and (completion or 0) <= 0:
            return self._t("openrouter_setup_free")
        return f"{self._format_price(prompt)} / {self._format_price(completion)}"

    def _model_info_text(self, model_id: str) -> str:
        info = self._model_ids.get(model_id) or {}
        if not info:
            return ""
        return self._t("openrouter_setup_step2_info",
                       context=self._format_context(int(info.get("context_length") or 0)),
                       prompt_price=self._format_price(info.get("prompt_price")),
                       completion_price=self._format_price(info.get("completion_price")))

    def _chosen_model_id(self, saved_model: str = "") -> str:
        """The model step 2 is about: the one picked in the picker, else the saved one, else the first."""
        if self._pending_model_id and self._pending_model_id in self._model_ids:
            return self._pending_model_id
        if saved_model and saved_model in self._model_ids:
            return saved_model
        return next(iter(self._model_ids), saved_model or "")

    def _sync_note(self, master):
        """Shows when the prices were last read from openrouter.ai (they are re-synced on every start)."""
        if not self._models_synced_at:
            return
        when = time.strftime("%d.%m %H:%M", time.localtime(self._models_synced_at))
        self._note(master, self._t("openrouter_setup_step2_synced", when=when),
                   theme.COLOR_TEXT_DIM, theme.FONT_SMALL)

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
        if status.code in ("ready", "no_model") and not self._key_form_forced:
            # the key is already saved: collapse step 1 to a one-line status (the page then fits
            # the window whole, without scrolling to reach the "Done" button)
            self._key_form_open = False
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
        self._key_form_forced = True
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
        self._key_form_forced = False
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
        self._pending_model_id = (self._status.model if self._status else "") or ""
        if not self._models_ready and not self._models_loading:
            self._load_models()
        else:
            self._render()

    def _load_models(self, force: bool = False):
        """Syncs the model list + prices with openrouter.ai (the disk cache comes first, see openrouter_agent)."""
        if self._models_loading:
            return
        key = openrouter_agent.api_key_from(self._config)
        if not key and not force:
            self._models_error = True
            self._render()
            return
        self._models_loading = True
        self._models_error = False
        if self._picker_open and self._picker_count is not None:
            self._picker_count.configure(text=self._t("openrouter_setup_step2_loading"))
        else:
            self._render()

        def work():
            try:
                models, fetched_at = openrouter_agent.sync_models(api_key=key or None, force=force)
            except Exception:
                self._ui(self._models_failed)
                return
            self._ui(lambda: self._models_loaded(models, fetched_at))

        threading.Thread(target=work, daemon=True).start()

    def _models_loaded(self, models: list[dict], fetched_at: float = 0.0):
        self._models_loading = False
        self._models_error = False
        self._models_synced_at = float(fetched_at or 0.0)
        preferred = {mid: i for i, mid in enumerate(openrouter_agent.PREFERRED_MODELS)}
        ordered = sorted(openrouter_agent.tools_models(models or []),
                         key=lambda m: (preferred.get(m["id"], len(preferred)), m["name"].lower()))
        self._models = ordered
        self._models_ready = True
        names: dict[str, int] = {}
        for model in ordered:
            name = model["name"] or model["id"]
            names[name] = names.get(name, 0) + 1
        self._model_names = {}
        for model in ordered:
            name = model["name"] or model["id"]
            self._model_names[model["id"]] = name if names[name] == 1 else f"{name} · {model['id']}"
        self._model_ids = {m["id"]: m for m in ordered}
        self._render()

    def _models_failed(self):
        self._models_loading = False
        self._models_error = True
        self._render()

    def _save_model(self):
        model_id = self._chosen_model_id((self._status.model if self._status else "") or "")
        if not model_id:
            return
        try:
            update_config(openrouter_model=model_id)
        except Exception:
            pass
        self._config["openrouter_model"] = model_id
        self._change_model = False
        self._pending_model_id = ""
        status = openrouter_agent.check_status(dict(self._config), use_cache=True)
        self._apply_status(status)

    # ------------------------------------------------------------------
    # The model picker: a searchable list inside the window (no dropdown wider than the app)
    # ------------------------------------------------------------------
    def _open_model_picker(self):
        if not self._models:
            return
        self._change_model = True
        self._picker_open = True
        self._picker_query = ""
        self._picker_shown = PICKER_BATCH
        self._body.pack_forget()
        if self._picker_frame is None:
            self._build_picker()
        self._picker_frame.pack(fill="both", expand=True)
        self._render_picker()
        try:
            self._picker_search.focus_set()
        except Exception:
            pass

    def _build_picker(self):
        frame = ctk.CTkFrame(self, fg_color="transparent")
        self._picker_frame = frame
        card = theme.card(frame)
        card.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(card, text=self._t("openrouter_setup_pick_title"), font=theme.FONT_LABEL,
                     text_color=theme.COLOR_TEXT, anchor="w").pack(fill="x", padx=16, pady=(12, 6))
        self._picker_search_var = ctk.StringVar()
        self._picker_search = ctk.CTkEntry(card, textvariable=self._picker_search_var,
                                            placeholder_text=self._t("openrouter_setup_pick_search"),
                                            corner_radius=theme.PILL, height=36, font=theme.FONT_BODY)
        theme.enable_paste(self._picker_search)
        self._picker_search.pack(fill="x", padx=16, pady=(0, 6))
        self._picker_search.bind("<Return>", lambda _event: self._pick_first_match())
        self._picker_search.bind("<Escape>", lambda _event: self._close_model_picker())
        self._picker_search_var.trace_add("write", lambda *_args: self._on_picker_query())
        self._picker_count = ctk.CTkLabel(card, text="", font=theme.FONT_SMALL,
                                          text_color=theme.COLOR_TEXT_DIM, anchor="w", justify="left")
        self._picker_count.pack(fill="x", padx=16, pady=(0, 10))
        self._picker_list = ctk.CTkScrollableFrame(frame, fg_color="transparent")
        self._picker_list.pack(fill="both", expand=True)
        footer = ctk.CTkFrame(frame, fg_color="transparent")
        footer.pack(fill="x", pady=(8, 0))
        footer.grid_columnconfigure((0, 1), weight=1, uniform="half")
        theme.button(footer, self._t("openrouter_setup_pick_sync_btn"), "ghost", height=34,
                     font=theme.FONT_SMALL, command=self._refresh_prices).grid(row=0, column=0, sticky="ew", padx=(0, 5))
        theme.button(footer, self._t("openrouter_setup_pick_cancel"), "secondary", height=34,
                     command=self._close_model_picker).grid(row=0, column=1, sticky="ew", padx=(5, 0))

    def _close_model_picker(self):
        self._picker_open = False
        if self._picker_frame is not None:
            self._picker_frame.pack_forget()
        self._body.pack(fill="both", expand=True)
        self._render()

    def _pick_model(self, model_id: str):
        self._pending_model_id = model_id
        self._close_model_picker()

    def _pick_first_match(self):
        if self._picker_matches:
            self._pick_model(self._picker_matches[0])

    def _on_picker_query(self):
        """Typing in the search box filters after a short pause (every row is a real widget)."""
        if self._picker_job is not None:
            try:
                self.after_cancel(self._picker_job)
            except Exception:
                pass
        self._picker_job = self.after(PICKER_SEARCH_DELAY_MS, self._apply_picker_query)

    def _apply_picker_query(self):
        self._picker_job = None
        try:
            self._picker_query = self._picker_search_var.get() if self._picker_search_var is not None else ""
        except Exception:
            self._picker_query = ""
        self._picker_shown = PICKER_BATCH
        self._render_picker()

    def _show_more_models(self):
        self._picker_shown += PICKER_BATCH
        self._render_picker()

    def _refresh_prices(self):
        """'Update prices': re-reads GET /models right now and repaints the list."""
        self._load_models(force=True)

    def _render_picker(self):
        if self._picker_list is None or not self._picker_open:
            return
        for child in list(self._picker_list.winfo_children()):
            child.destroy()
        matches = filter_models({mid: self._model_names.get(mid, mid) for mid in self._model_ids},
                                self._picker_query)
        self._picker_matches = matches
        chosen = self._chosen_model_id((self._status.model if self._status else "") or "")
        shown = matches[:self._picker_shown]
        for model_id in shown:
            self._picker_row(model_id, model_id == chosen)
        if len(matches) > len(shown):
            left = min(PICKER_BATCH, len(matches) - len(shown))
            theme.button(self._picker_list, self._t("openrouter_setup_pick_more", count=left), "ghost",
                         height=32, font=theme.FONT_SMALL,
                         command=self._show_more_models).pack(fill="x", pady=(4, 6))
        if not matches:
            ctk.CTkLabel(self._picker_list, text=self._t("openrouter_setup_pick_empty"),
                         font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM,
                         anchor="w").pack(fill="x", pady=8)
        try:
            self._picker_count.configure(text=self._t("openrouter_setup_pick_count",
                                                      shown=len(shown), total=len(matches)))
            self._picker_list._parent_canvas.yview_moveto(0.0)
        except Exception:
            pass

    def _picker_row(self, model_id: str, chosen: bool):
        name = self._model_names.get(model_id, model_id)
        price = self._short_price(model_id)
        text = f"{name} · {price}" if price else name
        if chosen:
            text = f"✓ {text}"
        ctk.CTkButton(self._picker_list, text=text, anchor="w", height=30, corner_radius=10,
                      font=theme.FONT_SMALL, fg_color=theme.COLOR_CONTROL if chosen else "transparent",
                      hover_color=theme.COLOR_CONTROL_HOVER, text_color=theme.COLOR_TEXT,
                      command=lambda mid=model_id: self._pick_model(mid)).pack(fill="x", pady=2)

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
