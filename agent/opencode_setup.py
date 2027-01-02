"""opencode_setup.py: the OpenCode model drop-down of the home screen's "Model" row.

The same searchable pop-up as openrouter_setup.ModelPickerPopup (a rounded panel under the button, a search box,
"Found: N · shown: M", rows drawn in batches, "Show more"), but the list comes from OpenCode itself:
`opencode models` prints the catalog of every provider connected in OpenCode (one `provider/model` per line).
There are no prices to show. The first row is always "Default (OpenCode)" — it clears the saved model so the
CLI picks its own default.

Closes on a pick, Esc, a click outside, the window moving, or another app coming to the front.
on_pick(model_id) saves the choice ('' = OpenCode's default); on_close() tells the owner the pop-up is gone.
"""

from __future__ import annotations

import threading
import time
import tkinter as tk

import customtkinter as ctk

import cli_brains
import ui_theme as theme
from localization import _ as _loc

PICKER_BATCH = 30
PICKER_SEARCH_DELAY_MS = 180


class OpenCodeModelPopup:
    """The OpenCode model drop-down of the home screen's "Model" row (the same look as the OpenRouter picker)."""

    WIDTH = 420         # logical px: wide enough for "provider/model"
    LIST_ROWS = 9
    ROW_H = 34

    def __init__(self, anchor, lang: str, cli: str, config: dict | None = None, current: str = "",
                 on_pick=None, on_close=None):
        self.anchor = anchor
        self.lang = lang
        self.cli = str(cli or "")
        self.config = dict(config or {})
        self.current = str(current or "").strip()
        self.on_pick = on_pick
        self.on_close = on_close
        self.models: list[str] = []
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
        self._load(force=False)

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
                                   font=theme.FONT_BODY, placeholder_text=self._t("opencode_model_search"))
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
        self.synced = ctk.CTkLabel(foot, text="", font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_FAINT,
                                   anchor="w")
        self.synced.pack(side="left", fill="x", expand=True, padx=(6, 0))
        theme.Tooltip(self.synced, self._t("opencode_model_available_hint"))
        theme.button(foot, self._t("opencode_model_refresh"), "ghost", height=30, font=theme.FONT_SMALL,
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
        geom = (self._top.winfo_rootx(), self._top.winfo_rooty(), self._top.winfo_width(),
                self._top.winfo_height())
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
        cli, cfg = self.cli, dict(self.config)

        def work():
            try:
                import acp_brains
                # The actual connected ACP session catalog, not the broad CLI provider directory.
                catalog_cfg=dict(cfg);catalog_cfg["opencode_model"]=""
                catalog=(None if force else acp_brains.cached(catalog_cfg,cli)) or acp_brains.refresh(catalog_cfg,cli)
                models=[v for v,_label in catalog.get("models",[]) if v]
            except Exception:
                models = []
            self._ui(lambda: self._loaded(models))

        threading.Thread(target=work, name="pixie-opencode-models", daemon=True).start()

    def _loaded(self, models: list[str]):
        self.loading = False
        if models:
            self.failed = False
            self.models = list(models)
            self.synced_at = time.time()
        else:
            self.failed = True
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
        if model_id != self.current and self.on_pick is not None:
            self.on_pick(model_id)

    def _render(self, keep_scroll: bool = False):
        if self._closed:
            return
        for child in list(self.list.winfo_children()):
            child.destroy()
        matches = cli_brains.filter_opencode_models(self.models, self.query) if self.models else []
        self.matches = matches
        shown = matches[:self.shown]
        if self.models and not self.query:
            self._default_row()
            # the saved model first, so the user sees what is chosen without scrolling
            if self.current and self.current in shown:
                shown.remove(self.current)
                shown.insert(0, self.current)
        for model_id in shown:
            self._row(model_id)
        if len(matches) > len(shown):
            left = min(PICKER_BATCH, len(matches) - len(shown))
            theme.button(self.list, self._t("opencode_model_more", count=left), "ghost", height=28,
                         font=theme.FONT_SMALL, command=self._more).pack(fill="x", pady=(4, 4))
        if self.models and not matches:
            ctk.CTkLabel(self.list, text=self._t("opencode_model_empty"), font=theme.FONT_SMALL,
                         text_color=theme.COLOR_TEXT_DIM, anchor="w").pack(fill="x", padx=8, pady=8)
        count = self._t("opencode_model_count", total=len(matches), shown=len(shown)) if self.models else ""
        if self.loading:
            count = self._t("opencode_model_loading")
        elif self.failed and not self.models:
            count = self._t("opencode_model_failed")
        self.count.configure(text=count, text_color=theme.COLOR_DANGER if self.failed and not self.models
                             else theme.COLOR_TEXT_DIM)
        when = time.strftime("%d.%m %H:%M", time.localtime(self.synced_at)) if self.synced_at else ""
        self.synced.configure(text=self._t("opencode_model_updated", when=when) if when else "")
        if not keep_scroll:
            try:
                self.list._parent_canvas.yview_moveto(0.0)
            except Exception:
                pass

    def _default_row(self):
        chosen = self.current == ""
        label = self._t("brain_model_opencode_default")
        ctk.CTkButton(self.list, text=("✓  " if chosen else "") + label, anchor="w", height=self.ROW_H - 4,
                      corner_radius=8, border_width=0, font=theme.FONT_SMALL,
                      fg_color=theme.ACCENT_SOFT if chosen else "transparent",
                      hover_color=theme.COLOR_CONTROL_HOVER,
                      text_color=theme.ACCENT_2 if chosen else theme.COLOR_TEXT,
                      command=lambda: self._pick("")).pack(fill="x", padx=2, pady=1)

    def _row(self, model_id: str):
        chosen = model_id == self.current
        ctk.CTkButton(self.list, text=("✓  " if chosen else "") + model_id, anchor="w", height=self.ROW_H - 4,
                      corner_radius=8, border_width=0, font=theme.FONT_SMALL,
                      fg_color=theme.ACCENT_SOFT if chosen else "transparent",
                      hover_color=theme.COLOR_CONTROL_HOVER,
                      text_color=theme.ACCENT_2 if chosen else theme.COLOR_TEXT,
                      command=lambda mid=model_id: self._pick(mid)).pack(fill="x", padx=2, pady=1)
