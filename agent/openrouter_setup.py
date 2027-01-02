"""openrouter_setup.py: the "Connect OpenRouter" page (inside the Pixie window) and the model drop-down.

The page replaces any console work of the second brain's OpenRouter mode: it saves the OpenRouter API key —
pasted here, checked against GET /key, stored encrypted (DPAPI).

The MODEL is chosen on the home screen, in the "Model" row of the second-brain card (ModelPickerPopup below):
it used to be a second step of this page as well, so the same choice lived in two places. The drop-down lists
the tool-capable models from GET /models with their live prices; the list is kept in openrouter_models.json and
re-synced with openrouter.ai on every app start (at most once per openrouter_agent.MODELS_MAX_AGE) and on
demand with "Update prices". It is a searchable list in a pop-up the width of the card — never a native
dropdown taller than the app.

The dashboard (app_shell.py) hides its home cards and packs this page into the same window;
the "Back" button calls on_back(). Every text comes from localization.py in the UI language.
"""

from __future__ import annotations

import threading
import time
import tkinter as tk
import webbrowser

import customtkinter as ctk

import openrouter_agent
import ui_theme as theme
from config_loader import load_config, update_config
from localization import _ as _loc

STEP_PENDING = "pending"
STEP_ACTIVE = "active"
STEP_DONE = "done"

# Wraplength = page width − these paddings (the page follows the window: 480…540 px wide + DPI scaling).
HEAD_WRAP_PAD = 28
BODY_WRAP_PAD = 72
TITLE_WRAP_PAD = 120

# The picker draws its rows in batches: OpenRouter lists 400+ tool-capable models, all at once is slow.
PICKER_BATCH = 30
PICKER_SEARCH_DELAY_MS = 180

# validate_key() failure code → the text that explains it.
_KEY_ERROR_KEYS = {
    "empty": "openrouter_setup_step1_err_empty",
    "auth": "openrouter_setup_step1_err_auth",
    "network": "openrouter_setup_step1_err_network",
    "timeout": "openrouter_setup_step1_err_network",
    "default": "openrouter_setup_step1_err_start",
}


def format_price(value, lang: str) -> str:
    if value is None:
        return "—"
    if value <= 0:
        return _loc("openrouter_setup_free", lang)
    return f"${value:.3f}" if value < 0.01 else f"${value:.2f}"


def short_price(info: dict, lang: str) -> str:
    """'$0.15 / $0.60' (input / output per 1M tokens) for a picker row; 'free' for a :free model."""
    prompt, completion = (info or {}).get("prompt_price"), (info or {}).get("completion_price")
    if prompt is None and completion is None:
        return ""
    if (prompt or 0) <= 0 and (completion or 0) <= 0:
        return _loc("openrouter_setup_free", lang)
    return f"{format_price(prompt, lang)} / {format_price(completion, lang)}"


def ordered_models(models: list[dict]) -> tuple[list[dict], dict[str, str]]:
    """Tool-capable models in picker order (the preferred ones first) and their shown names (an id is added
    when two models share a name)."""
    preferred = {mid: i for i, mid in enumerate(openrouter_agent.PREFERRED_MODELS)}
    ordered = sorted(openrouter_agent.tools_models(models or []),
                     key=lambda m: (preferred.get(m["id"], len(preferred)), str(m.get("name") or m["id"]).lower()))
    counts: dict[str, int] = {}
    for model in ordered:
        name = model.get("name") or model["id"]
        counts[name] = counts.get(name, 0) + 1
    names = {}
    for model in ordered:
        name = model.get("name") or model["id"]
        names[model["id"]] = name if counts[name] == 1 else f"{name} · {model['id']}"
    return ordered, names


class OpenRouterSetupPage(ctk.CTkFrame):
    """The "Connect OpenRouter" page: the API key, explained in place, no console (the model: home screen).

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
        label = ctk.CTkLabel(master, text=theme.clean_label(text), font=font, text_color=color, justify="left", anchor="w",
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
        theme.button(top, self._t("openrouter_setup_back"), "ghost", height=34, width=60, command=self._back).pack(side="left")

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", pady=(8, 14))
        ctk.CTkLabel(head, text=self._t("openrouter_setup_title"), font=theme.FONT_TITLE,
                     text_color=theme.COLOR_TEXT, anchor="w").pack(fill="x", padx=0, pady=(0, 4))
        self._wrap_label(head, self._t("openrouter_setup_subtitle"), theme.FONT_BODY, theme.COLOR_TEXT_DIM,
                         HEAD_WRAP_PAD, fill="x", padx=0)

        self._body = theme.ScrollArea(self)
        self._body.pack(fill="both", expand=True)
        self._head_wrap_count = len(self._wrap_labels)
        self._render()

    def _note(self, master, text: str, color=theme.COLOR_TEXT_DIM, font=theme.FONT_BODY) -> ctk.CTkLabel:
        return self._wrap_label(master, text, font, color, BODY_WRAP_PAD, fill="x", pady=(0, 6))

    def _step(self, number: str, title: str, desc: str, state: str) -> ctk.CTkFrame:
        card = theme.card(self._body)
        card.pack(fill="x", pady=(0, 10))
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=(16, 0))
        theme.badge(row, number, {STEP_DONE: "done", STEP_ACTIVE: "active"}.get(state, "pending")).pack(
            side="left", padx=(0, 12))
        self._wrap_label(row, title, theme.FONT_LABEL, theme.COLOR_TEXT, TITLE_WRAP_PAD,
                         side="left", fill="x", expand=True)
        body = ctk.CTkFrame(card, fg_color="transparent")
        if state == STEP_DONE:
            body.pack(fill="x", padx=18, pady=(6, 16))    # the explanation is only for a step still to do
        else:
            self._wrap_label(card, desc, theme.FONT_BODY, theme.COLOR_TEXT_DIM, BODY_WRAP_PAD,
                             fill="x", padx=18, pady=(6, 8))
            body.pack(fill="x", padx=18, pady=(0, 16))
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
            return
        key_ok = self._key_ok()
        self._render_step1(key_ok)
        if key_ok and not self._key_form_open:
            self._render_done()

    def _render_disabled(self):
        card = theme.card(self._body)
        card.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(card, text=self._t("openrouter_setup_disabled_title"), font=theme.FONT_LABEL,
                     text_color=theme.COLOR_TEXT, anchor="w").pack(fill="x", padx=18, pady=(14, 2))
        self._wrap_label(card, self._t("openrouter_setup_disabled_text"), theme.FONT_BODY, theme.COLOR_TEXT_DIM,
                         BODY_WRAP_PAD, fill="x", padx=18, pady=(0, 14))

    def _render_step1(self, key_ok: bool):
        state = STEP_DONE if key_ok else STEP_ACTIVE
        body = self._step("1", self._t("openrouter_setup_step1_title"),
                          self._t("openrouter_setup_step1_desc"), state)
        if key_ok and not self._key_form_open:
            tail = (self._status.key_tail if self._status else "") or ""
            self._note(body, self._t("openrouter_setup_step1_ready", masked=tail), theme.COLOR_SUCCESS)
            theme.button(body, self._t("openrouter_setup_step1_change_btn"), "secondary", height=38,
                         command=self._open_key_form).pack(fill="x", pady=(0, 4))
            return
        ctk.CTkLabel(body, text=self._t("openrouter_setup_step1_key_label"), font=theme.FONT_SMALL,
                     text_color=theme.COLOR_TEXT_DIM, anchor="w").pack(fill="x", pady=(2, 2))
        self._key_var = ctk.StringVar(value=self._key_value)
        entry = ctk.CTkEntry(body, textvariable=self._key_var, show="•",
                             placeholder_text=self._t("openrouter_setup_step1_key_placeholder"),
                             corner_radius=theme.PILL, height=38, font=theme.FONT_BODY)
        theme.enable_paste(entry)
        entry.pack(fill="x", pady=(0, 6))
        entry.bind("<Return>", lambda _event: self._start_check_key())
        self._key_var.trace_add("write", lambda *_args: self._remember_key())
        if self._checking:
            self._note(body, self._t("openrouter_setup_step1_checking"), theme.ACCENT)
            busy = theme.button(body, self._t("openrouter_setup_step1_checking"), "secondary", height=38)
            busy.configure(state="disabled")
            busy.pack(fill="x", pady=(0, 4))
        else:
            if self._key_error:
                self._note(body, self._t(_KEY_ERROR_KEYS.get(self._key_error, _KEY_ERROR_KEYS["default"])),
                           theme.COLOR_DANGER)
                if self._key_detail:
                    self._note(body, self._t("openrouter_setup_detail", detail=self._key_detail),
                               theme.COLOR_TEXT_DIM, theme.FONT_SMALL)
            theme.button(body, self._t("openrouter_setup_step1_check_btn"), "primary", height=38,
                         command=self._start_check_key).pack(fill="x", pady=(0, 6))
        theme.button(body, self._t("openrouter_setup_step1_get_btn"), "ghost", height=38, font=theme.FONT_SMALL,
                     command=self._open_keys_page).pack(fill="x", pady=(0, 2))
        self._note(body, self._t("openrouter_setup_step1_note"), theme.COLOR_TEXT_DIM, theme.FONT_SMALL)

    def _render_done(self):
        # The key works: where the model is chosen (the home card), then one button back to the home screen.
        model = (self._status.model if self._status is not None else "") or ""
        if model:
            self._note(self._body, self._t("openrouter_setup_done_model", model=model), theme.COLOR_SUCCESS)
        self._note(self._body, self._t("openrouter_setup_model_on_home"), theme.COLOR_TEXT_DIM, theme.FONT_SMALL)
        theme.button(self._body, self._t("openrouter_setup_done_btn"), "primary", height=40,
                     command=self._back).pack(fill="x", pady=(4, 10))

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
        if status.code in ("ready", "no_model") and not self._key_form_forced:
            # the key is already saved: collapse step 1 to a one-line status (the page then fits
            # the window whole, without scrolling to reach the "Done" button)
            self._key_form_open = False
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
                self._ui(lambda code=code, detail=exc.message: self._key_check_failed(code, detail))
                return
            except Exception as exc:
                self._ui(lambda detail=str(exc)[:200]: self._key_check_failed("default", detail))
                return
            self._ui(lambda: self._key_check_done(key, info, cfg))

        threading.Thread(target=work, daemon=True).start()

    def _key_check_done(self, key: str, info: dict, cfg: dict):
        self._checking = False
        try:
            update_config(openrouter_api_key=key)
            # Config writes can fail without raising (e.g. a locked or
            # unreadable settings file). Do not report a saved key then.
            saved = load_config().get("openrouter_api_key") == key
        except Exception:
            saved = False
        if not saved:
            self._key_check_failed("default")
            return
        self._config["openrouter_api_key"] = key
        self._key_form_open = False
        self._key_form_forced = False
        self._key_value = ""
        self._key_error = ""
        self._key_detail = ""
        openrouter_agent.forget_status()
        # A saved key and the effective key can differ (environment has precedence).
        # Never cache the successful validation of one under the identity of another.
        if openrouter_agent.api_key_from(self._config) != key:
            self._status = None
            self._render()
            self._refresh_status()
            return
        status = openrouter_agent.check_status(dict(self._config), use_cache=False,
                                                validate=lambda actual: dict(info or {}) if actual == key else openrouter_agent.validate_key(actual))
        self._apply_status(status)

    def _key_check_failed(self, code: str, detail: str = ""):
        self._checking = False
        self._key_error = code
        self._key_detail = detail if code == "default" else ""
        self._render()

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


class ModelPickerPopup:
    """The OpenRouter model drop-down of the home screen's "Model" row.

    A rounded pop-up under the button, in the theme's colours (like ui_theme's option menus), but with a search
    box: OpenRouter lists 400+ tool-capable models, so a plain list would be taller than the screen. Rows show
    the price per 1M tokens (input / output). The list comes from the disk cache at once and is re-synced with
    openrouter.ai in the background when it is old; "Update prices" re-reads it right away.

    Closes on a pick, Esc, a click outside, the window moving, or another app coming to the front.
    on_pick(model_id) saves the choice; on_close() tells the owner the pop-up is gone.
    """

    WIDTH = 420         # logical px: wide enough for "name · $in / $out"
    LIST_ROWS = 9
    ROW_H = 34

    def __init__(self, anchor, lang: str, api_key: str, current: str, on_pick, on_close=None):
        self.anchor = anchor
        self.lang = lang
        self.api_key = api_key
        self.current = str(current or "")
        self.on_pick = on_pick
        self.on_close = on_close
        self.models: list[dict] = []
        self.names: dict[str, str] = {}
        self.ids: dict[str, dict] = {}
        self.query = ""
        self.shown = PICKER_BATCH
        self.matches: list[str] = []
        self.loading = False
        self.failed = False
        self.synced_at = 0.0
        self._search_job = None
        self._closed = False
        self._binds = []
        self._build()
        models, fetched_at = openrouter_agent.load_models_cache()
        if models:
            self._loaded(models, fetched_at, quiet=True)
        if not models or time.time() - fetched_at >= openrouter_agent.MODELS_MAX_AGE:
            self._load(force=False)
        else:
            self._render()

    def _t(self, key: str, **kwargs) -> str:
        return _loc(key, self.lang, **kwargs)

    # ------------------------------------------------------------------
    def _build(self):
        a = self.anchor
        scale = float(a._get_widget_scaling() or 1.0)
        dark = ctk.get_appearance_mode() == "Dark"
        card_bg = "#1a1a21" if dark else "#ffffff"
        edge = theme.current_color(theme.COLOR_BORDER_STRONG)
        # A child of the window, not of the button: a redraw of the card must not take the pop-up with it
        # unnoticed (the owner closes it through close(), which reports back).
        pop = tk.Toplevel(a.winfo_toplevel())
        pop.withdraw()
        pop.overrideredirect(True)
        pop.attributes("-topmost", True)
        pop.configure(bg=edge)
        self.pop = pop
        body = ctk.CTkFrame(pop, corner_radius=10, fg_color=card_bg, border_width=0)
        body.pack(fill="both", expand=True, padx=1, pady=1)
        self.search_var = ctk.StringVar()
        self.search = ctk.CTkEntry(body, textvariable=self.search_var, height=38, corner_radius=theme.PILL,
                                   font=theme.FONT_BODY, placeholder_text=self._t("openrouter_setup_pick_search"))
        theme.enable_paste(self.search)
        self.search.pack(fill="x", padx=8, pady=(8, 4))
        self.search.bind("<Return>", lambda _e: self._pick_first())
        self.search.bind("<Escape>", lambda _e: self.close())
        self.search_var.trace_add("write", lambda *_a: self._on_query())
        self.count = ctk.CTkLabel(body, text="", font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM,
                                  anchor="w", height=18)
        self.count.pack(fill="x", padx=14, pady=(0, 2))
        self.list = ctk.CTkScrollableFrame(body, fg_color="transparent", width=self.WIDTH - 30,
                                           height=self.LIST_ROWS * self.ROW_H,
                                           scrollbar_button_color=theme.COLOR_CONTROL_HOVER,
                                           scrollbar_button_hover_color=theme.COLOR_BORDER_STRONG)
        self.list.pack(fill="both", expand=True, padx=4)
        foot = ctk.CTkFrame(body, fg_color="transparent")
        foot.pack(fill="x", padx=8, pady=(4, 8))
        self.synced = ctk.CTkLabel(foot, text="", font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_FAINT, anchor="w")
        self.synced.pack(side="left", fill="x", expand=True, padx=(6, 0))
        theme.button(foot, self._t("openrouter_setup_pick_sync_btn"), "ghost", height=30, font=theme.FONT_SMALL,
                     command=lambda: self._load(force=True)).pack(side="right")

        pop.update_idletasks()
        w = max(a.winfo_width(), round(self.WIDTH * scale), pop.winfo_reqwidth())
        h = pop.winfo_reqheight()
        top = a.winfo_toplevel()
        x = a.winfo_rootx() + a.winfo_width() - w                      # right edges line up with the button
        x = max(top.winfo_rootx() + 4, x)                              # …but it never leaves the window on the left
        y = a.winfo_rooty() + a.winfo_height() + round(4 * scale)
        screen_bottom = a.winfo_vrooty() + a.winfo_screenheight()
        if y + h > screen_bottom - 8:                                   # no room below: open upwards
            y = a.winfo_rooty() - h - round(4 * scale)
        x = max(0, min(x, a.winfo_screenwidth() - w - 4))
        pop.geometry(f"{w}x{h}+{x}+{y}")
        pop.deiconify()
        theme._round_window(pop, edge)
        pop.bind("<Escape>", lambda _e: self.close())
        self._top = top
        self._top_geom = (top.winfo_rootx(), top.winfo_rooty(), top.winfo_width(), top.winfo_height())
        self._binds = [
            ("<ButtonPress>", top.bind("<ButtonPress>", self._on_outside_press, "+")),
            ("<Configure>", top.bind("<Configure>", self._on_top_configure, "+")),
            ("<Unmap>", top.bind("<Unmap>", lambda _e: self.close(), "+")),
        ]
        pop.after(30, self._focus_search)
        self._watch_foreground()

    def _focus_search(self):
        try:
            self.pop.focus_force()
            self.search.focus_set()
        except tk.TclError:
            pass

    def _on_outside_press(self, event=None):
        # Clicks on the "Model" button itself are handled by its own command (it toggles the list).
        try:
            if event is not None and str(event.widget).startswith(str(self.anchor)):
                return
        except Exception:
            pass
        self.close()

    def _on_top_configure(self, event=None):
        if event is None or event.widget is not self._top:
            return
        geom = (self._top.winfo_rootx(), self._top.winfo_rooty(), self._top.winfo_width(), self._top.winfo_height())
        if geom != self._top_geom:
            self.close()

    def _watch_foreground(self):
        if self._closed:
            return
        try:
            import ctypes
            import os
            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if hwnd and pid.value and pid.value != os.getpid():
                self.close()
                return
        except Exception:
            pass
        try:
            self.pop.after(200, self._watch_foreground)
        except tk.TclError:
            pass

    def close(self):
        if self._closed:
            return
        self._closed = True
        for sequence, funcid in self._binds:
            theme._unbind_one(self._top, sequence, funcid)
        self._binds = []
        try:
            self.pop.destroy()
        except tk.TclError:
            pass
        if self.on_close is not None:
            try:
                self.on_close()
            except Exception:
                pass

    # ------------------------------------------------------------------
    def _ui(self, callback):
        try:
            if not self._closed:
                self.pop.after(0, callback)
        except Exception:
            pass

    def _load(self, force: bool):
        if self.loading:
            return
        self.loading = True
        self.failed = False
        self._render()
        key = self.api_key

        def work():
            try:
                models, fetched_at = openrouter_agent.sync_models(api_key=key or None, force=force)
            except Exception:
                self._ui(self._load_failed)
                return
            self._ui(lambda: self._loaded(models, fetched_at))

        threading.Thread(target=work, daemon=True).start()

    def _load_failed(self):
        self.loading = False
        self.failed = True
        self._render()

    def _loaded(self, models, fetched_at, quiet: bool = False):
        self.loading = False
        self.failed = False
        self.synced_at = float(fetched_at or 0.0)
        ordered, self.names = ordered_models(models)
        self.models = ordered
        self.ids = {m["id"]: m for m in ordered}
        if not quiet:
            self._render()

    def _on_query(self):
        if self._search_job is not None:
            try:
                self.pop.after_cancel(self._search_job)
            except Exception:
                pass
        self._search_job = self.pop.after(PICKER_SEARCH_DELAY_MS, self._apply_query)

    def _apply_query(self):
        self._search_job = None
        try:
            self.query = self.search_var.get()
        except Exception:
            self.query = ""
        self.shown = PICKER_BATCH
        self._render()

    def _more(self):
        self.shown += PICKER_BATCH
        self._render(keep_scroll=True)

    def _pick_first(self):
        if self.matches:
            self._pick(self.matches[0])

    def _pick(self, model_id: str):
        self.close()
        if model_id and model_id != self.current:
            self.on_pick(model_id)

    def _render(self, keep_scroll: bool = False):
        if self._closed:
            return
        for child in list(self.list.winfo_children()):
            child.destroy()
        matches = openrouter_agent.filter_models(self.names, self.query) if self.names else []
        self.matches = matches
        if self.models:
            shown = matches[:self.shown]
            # the saved model first, so the user sees what is chosen without scrolling
            if not self.query and self.current in self.ids and self.current in shown:
                shown.remove(self.current)
                shown.insert(0, self.current)
            for model_id in shown:
                self._row(model_id)
            if len(matches) > len(shown):
                left = min(PICKER_BATCH, len(matches) - len(shown))
                theme.button(self.list, self._t("openrouter_setup_pick_more", count=left), "ghost", height=38,
                             font=theme.FONT_SMALL, command=self._more).pack(fill="x", pady=(4, 4))
            if not matches:
                ctk.CTkLabel(self.list, text=self._t("openrouter_setup_pick_empty"), font=theme.FONT_SMALL,
                             text_color=theme.COLOR_TEXT_DIM, anchor="w").pack(fill="x", padx=8, pady=8)
            count = self._t("openrouter_setup_pick_count", shown=len(shown), total=len(matches))
        else:
            count = ""
        if self.loading:
            count = self._t("openrouter_setup_step2_loading")
        elif self.failed and not self.models:
            count = self._t("openrouter_setup_step2_err_network")
        self.count.configure(text=count, text_color=theme.COLOR_DANGER if self.failed and not self.models
                             else theme.COLOR_TEXT_DIM)
        when = time.strftime("%d.%m %H:%M", time.localtime(self.synced_at)) if self.synced_at else ""
        self.synced.configure(text=self._t("openrouter_setup_step2_synced", when=when) if when else "")
        if not keep_scroll:
            try:
                self.list._parent_canvas.yview_moveto(0.0)
            except Exception:
                pass

    def _row(self, model_id: str):
        chosen = model_id == self.current
        name = self.names.get(model_id, model_id)
        price = short_price(self.ids.get(model_id) or {}, self.lang)
        text = f"{name} · {price}" if price else name
        ctk.CTkButton(self.list, text=("✓  " if chosen else "") + text, anchor="w", height=self.ROW_H - 4,
                      corner_radius=8, border_width=0, font=theme.FONT_SMALL,
                      fg_color=theme.ACCENT_SOFT if chosen else "transparent", hover_color=theme.COLOR_CONTROL_HOVER,
                      text_color=theme.ACCENT_2 if chosen else theme.COLOR_TEXT,
                      command=lambda mid=model_id: self._pick(mid)).pack(fill="x", padx=2, pady=1)
