"""brain_console.py: the window of the second ("heavy") brain — Claude Code or an OpenRouter model.

Opened from the floating panel (the sparkle button, Ctrl+Alt+B) while Pixie runs. In the spirit of the
Claude Code desktop app:

    ┌───────────────┬────────────────────────────────────────────────┐
    │ ● Second brain│  Fix the fall damage            ● working  ■  │
    │ OpenRouter ·… │                                                │
    │ [+ New chat]  │   ┌ you ─────────────────────────────────┐     │
    │               │   │ make the hero take fall damage       │     │
    │ ● Fix the fa… │   └──────────────────────────────────────┘     │
    │ ✓ Explain …   │   ● read_file Source/Hero.cpp                  │
    │               │     ⎿ 212 lines                                │
    │               │   I added a Landed() override…                 │
    │               │  ╭──────────────────────────────────────────╮  │
    │ Claude Code ↗ │  │ Message the model…                    (↑)│  │
    └───────────────┴──╰──────────────────────────────────────────╯──┘

* every heavy task (delegated by Pixie or started here) is a session in the sidebar, with its live
  transcript: the model's text and thinking, each tool call and what came back;
* typing into a running session sends the message to the model (it reads it at its next step);
  typing into a finished one continues the same conversation; "New chat" starts a direct task;
* "Claude Code ↗" opens the interactive CLI (resuming the selected Claude session), with Unreal tools.

Plain Tk (no customtkinter: this runs in the panel's Tk thread inside the agent process). Dark palette of
the panel; fonts Segoe UI / Cascadia Mono.
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import threading
import time
import tkinter as tk
import tkinter.font as tkfont

logger = logging.getLogger("pixie")

# ---- palette: the floating panel's HUD, one step lighter for a big window ----
BG = "#18181b"
SIDEBAR = "#121214"
SURFACE = "#202024"         # user bubble, composer
SURFACE_HI = "#2a2a2f"
BORDER = "#2e2e34"
BORDER_HI = "#3d3d45"
TEXT = "#ececf1"
TEXT_DIM = "#9a9aa2"
TEXT_FAINT = "#64646c"
ACCENT = "#5856d6"
ACCENT_HI = "#6d6bf0"
VIOLET = "#a78bfa"
GREEN = "#30d158"
AMBER = "#ffb340"
RED = "#ff453a"
CODE_BG = "#111113"

STATE_COLORS = {"running": VIOLET, "queued": AMBER, "done": GREEN, "failed": RED, "cancelled": TEXT_FAINT}
COLUMN = 760                # max width of the transcript column (logical px)
POLL_MS = 180

_LANG = "en"


def _t(key: str, **kw) -> str:
    try:
        from localization import _ as _loc
        return _loc(key, _LANG, **kw)
    except Exception:
        return key


def _font_family(candidates: tuple[str, ...], fallback: str) -> str:
    try:
        families = set(tkfont.families())
    except Exception:
        return fallback
    for name in candidates:
        if name in families:
            return name
    return fallback


def _brain_hotkey() -> str:
    try:
        import audio_control
        import hotkeys
        return hotkeys.pretty(audio_control.hotkeys().get("brain", "ctrl+alt+b"))
    except Exception:
        return "Ctrl+Alt+B"


def _ago(ts: float) -> str:
    if not ts:
        return ""
    sec = max(0, int(time.time() - ts))
    if sec < 60:
        return _t("brain_now")
    if sec < 3600:
        return _t("brain_min_ago", n=sec // 60)
    return time.strftime("%H:%M", time.localtime(ts))


def _duration(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 60}m {sec % 60:02d}s" if sec >= 60 else f"{sec}s"


def round_rect(canvas: tk.Canvas, x0, y0, x1, y1, r, **kw):
    """A rounded rectangle on a Tk canvas (smoothed polygon)."""
    r = max(0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
           x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return canvas.create_polygon(pts, smooth=True, splinesteps=24, **kw)


def _dark_title_bar(win: tk.Misc) -> None:
    """Windows 10/11: a dark caption bar to match the window (DWMWA_USE_IMMERSIVE_DARK_MODE)."""
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or int(win.wm_frame(), 16)
        on = ctypes.c_int(1)
        for attr in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), ctypes.sizeof(on)) == 0:
                break
        color = ctypes.c_int(0x001B1818)        # caption color (COLORREF 0x00BBGGRR), Windows 11
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(color), ctypes.sizeof(color))
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Provider status (shared with the panel's lamp): refreshed in the background
# ---------------------------------------------------------------------------

class ProviderStatus:
    """What the second brain is and whether it is usable: one cached answer, refreshed every minute."""

    def __init__(self) -> None:
        self.provider = "claude"
        self.ready = False
        self.label = ""             # "Claude Code" | "OpenRouter · deepseek/…"
        self.detail = ""
        self.checked = 0.0
        self._busy = False

    def refresh(self, force: bool = False) -> None:
        if self._busy or (not force and time.time() - self.checked < 60):
            return
        self._busy = True
        threading.Thread(target=self._work, name="pixie-brain-status", daemon=True).start()

    def _work(self) -> None:
        try:
            from config_loader import load_config
            cfg = load_config()
            provider = str(cfg.get("heavy_provider") or "claude").lower()
            if provider == "openrouter":
                import openrouter_agent
                st = openrouter_agent.check_status(cfg)
                model = st.model or str(cfg.get("openrouter_model") or "")
                self.label = "OpenRouter" + (f" · {model}" if model else "")
                self.ready, self.detail = st.ready, st.code
            else:
                import claude_agent
                st = claude_agent.check_status(cfg)
                model = str(cfg.get("claude_model") or "")
                self.label = "Claude Code" + (f" · {model}" if model else "")
                self.ready, self.detail = st.ready, st.code
            self.provider = "openrouter" if provider == "openrouter" else "claude"
        except Exception as exc:
            logger.debug("brain status: %s", exc)
            self.ready, self.detail = False, "error"
        finally:
            self.checked = time.time()
            self._busy = False


status = ProviderStatus()


def lamp_state() -> str:
    """The panel lamp: working | queued | failed | ready | off."""
    status.refresh()
    try:
        import claude_tools
        state = claude_tools.heavy_state()
    except Exception:
        state = "ready"
    if state == "ready" and not status.ready:
        return "off"
    return state


# ---------------------------------------------------------------------------
# A slim scrollbar in the panel's style
# ---------------------------------------------------------------------------

class SlimScrollbar(tk.Canvas):
    def __init__(self, master, command, bg=BG, **kw):
        super().__init__(master, width=10, bg=bg, highlightthickness=0, bd=0, **kw)
        self.command = command
        self.first, self.last = 0.0, 1.0
        self.hover = False
        self.drag_y = None
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", lambda _e: setattr(self, "drag_y", None))

    def set(self, first, last):
        self.first, self.last = float(first), float(last)
        self._draw()

    def _set_hover(self, value):
        self.hover = value
        self._draw()

    def _draw(self):
        self.delete("all")
        if self.last - self.first >= 0.999:
            return
        h = self.winfo_height()
        y0, y1 = self.first * h, max(self.first * h + 24, self.last * h)
        w = 6 if self.hover or self.drag_y is not None else 4
        x = (10 - w) / 2
        round_rect(self, x, y0 + 2, x + w, y1 - 2, w / 2, fill=BORDER_HI if self.hover else BORDER, outline="")

    def _press(self, e):
        self.drag_y = (e.y, self.first)

    def _drag(self, e):
        if self.drag_y is None:
            return
        y, first = self.drag_y
        h = max(1, self.winfo_height())
        self.command("moveto", first + (e.y - y) / h)


# ---------------------------------------------------------------------------
# The window
# ---------------------------------------------------------------------------

class BrainConsole:
    def __init__(self, root: tk.Misc, lang: str = "en"):
        global _LANG
        _LANG = lang or "en"
        self.root = root
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.title(_t("brain_window_title"))
        self.win.configure(bg=BG)
        self.win.minsize(720, 480)
        self.win.protocol("WM_DELETE_WINDOW", self.hide)
        try:
            from config_loader import BASE_DIR
            icon = os.path.join(str(BASE_DIR), "icon.ico")
            if os.path.isfile(icon):
                self.win.iconbitmap(icon)
        except Exception:
            pass
        sans = _font_family(("Segoe UI Variable Text", "Segoe UI"), "TkDefaultFont")
        mono = _font_family(("Cascadia Mono", "Cascadia Code", "Consolas"), "TkFixedFont")
        self.f_body = (sans, 11)
        self.f_bold = (sans, 11, "bold")
        self.f_small = (sans, 9)
        self.f_title = (sans, 13, "bold")
        self.f_h = (sans, 12, "bold")
        self.f_mono = (mono, 10)
        self.f_mono_small = (mono, 9)
        self.f_icon = ("Segoe UI Symbol", 11)

        self.selected: int | None = None     # job id; None = a new chat
        self.rendered = 0                    # events of the selected job already in the transcript
        self.rendered_version = -1
        self.list_sig = None
        self.header_sig = None
        self.sending = False
        self.notice = ""
        self.notice_until = 0.0
        self._dots = 0                       # tool-call markers ("●") drawn so far: recoloured by their result
        self._last_assistant = ""
        self._fonts: dict = {}
        self._build()
        self._geometry()
        _dark_title_bar(self.win)
        self._poll()

    # ------------------------------------------------------------------ layout
    def _geometry(self):
        try:
            sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
            w, h = min(1080, int(sw * 0.62)), min(760, int(sh * 0.74))
            self.win.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(20, (sh - h) // 2 - 30)}")
        except Exception:
            self.win.geometry("1000x700")

    def _build(self):
        w = self.win
        # ---- sidebar ----
        self.side = tk.Frame(w, bg=SIDEBAR, width=250)
        self.side.pack(side="left", fill="y")
        self.side.pack_propagate(False)
        head = tk.Frame(self.side, bg=SIDEBAR)
        head.pack(fill="x", padx=16, pady=(18, 4))
        self.side_lamp = tk.Canvas(head, width=14, height=14, bg=SIDEBAR, highlightthickness=0)
        self.side_lamp.pack(side="left", pady=(2, 0))
        tk.Label(head, text=_t("brain_title"), bg=SIDEBAR, fg=TEXT, font=self.f_h).pack(side="left", padx=(8, 0))
        self.provider_lbl = tk.Label(self.side, text="", bg=SIDEBAR, fg=TEXT_DIM, font=self.f_small, anchor="w",
                                     justify="left", wraplength=218)
        self.provider_lbl.pack(fill="x", padx=16, pady=(0, 14))
        self.new_btn = self._side_button(self.side, "＋  " + _t("brain_new_chat"), self._new_chat, primary=True)
        self.new_btn.pack(fill="x", padx=12, pady=(0, 14))
        tk.Label(self.side, text=_t("brain_sessions").upper(), bg=SIDEBAR, fg=TEXT_FAINT,
                 font=(self.f_small[0], 8, "bold"), anchor="w").pack(fill="x", padx=18, pady=(0, 6))
        self.list_frame = tk.Frame(self.side, bg=SIDEBAR)
        self.list_frame.pack(fill="both", expand=True, padx=8)
        foot = tk.Frame(self.side, bg=SIDEBAR)
        foot.pack(fill="x", side="bottom", padx=12, pady=14)
        self.cli_btn = self._side_button(foot, _t("brain_open_cli") + "  ↗", self._open_cli)
        self.cli_btn.pack(fill="x")
        self.hint_lbl = tk.Label(foot, text=_t("brain_hotkey_hint", hotkey=_brain_hotkey()), bg=SIDEBAR, fg=TEXT_FAINT, font=self.f_small,
                                 anchor="w", justify="left", wraplength=218)
        self.hint_lbl.pack(fill="x", pady=(10, 0))
        tk.Frame(w, bg=BORDER, width=1).pack(side="left", fill="y")

        # ---- main column ----
        main = tk.Frame(w, bg=BG)
        main.pack(side="left", fill="both", expand=True)
        self.main = main
        top = tk.Frame(main, bg=BG, height=56)
        top.pack(fill="x")
        top.pack_propagate(False)
        self.title_lbl = tk.Label(top, text="", bg=BG, fg=TEXT, font=self.f_title, anchor="w")
        self.title_lbl.pack(side="left", padx=(24, 10))
        self.chip = tk.Canvas(top, height=24, width=110, bg=BG, highlightthickness=0)
        self.chip.pack(side="left")
        self.stop_btn = self._pill_button(top, "■  " + _t("brain_stop"), self._stop)
        self.meta_lbl = tk.Label(top, text="", bg=BG, fg=TEXT_FAINT, font=self.f_small)
        self.meta_lbl.pack(side="right", padx=(0, 20))
        tk.Frame(main, bg=BORDER, height=1).pack(fill="x")

        # composer (packed first at the bottom so the transcript takes the rest)
        self.composer = tk.Canvas(main, bg=BG, highlightthickness=0, height=118)
        self.composer.pack(side="bottom", fill="x")
        self.input = tk.Text(self.composer, bg=SURFACE, fg=TEXT, insertbackground=TEXT, relief="flat", bd=0,
                             highlightthickness=0, font=self.f_body, wrap="word", height=3, undo=True,
                             selectbackground=ACCENT, selectforeground="#ffffff", padx=2, pady=2)
        self.input_win = self.composer.create_window(0, 0, anchor="nw", window=self.input)
        self.placeholder = tk.Label(self.composer, text="", bg=SURFACE, fg=TEXT_FAINT, font=self.f_body, anchor="w")
        self.placeholder_win = self.composer.create_window(0, 0, anchor="nw", window=self.placeholder)
        self.placeholder.bind("<Button-1>", lambda _e: self.input.focus_set())
        self.composer.bind("<Configure>", lambda _e: self._draw_composer())
        self.composer.tag_bind("send", "<Button-1>", lambda _e: self._send())
        self.composer.tag_bind("send", "<Enter>", lambda _e: self.composer.configure(cursor="hand2"))
        self.composer.tag_bind("send", "<Leave>", lambda _e: self.composer.configure(cursor=""))
        self.input.bind("<Return>", self._on_return)
        self.input.bind("<KeyRelease>", lambda _e: self._update_placeholder())
        self.input.bind("<FocusIn>", lambda _e: self._draw_composer())
        self.input.bind("<FocusOut>", lambda _e: self._draw_composer())
        self._enable_clipboard(self.input)

        body = tk.Frame(main, bg=BG)
        body.pack(fill="both", expand=True)
        self.text = tk.Text(body, bg=BG, fg=TEXT, relief="flat", bd=0, highlightthickness=0, wrap="word",
                            font=self.f_body, cursor="arrow", padx=0, pady=18, spacing1=2, spacing3=2,
                            selectbackground=ACCENT, selectforeground="#ffffff", insertwidth=0)
        self.scroll = SlimScrollbar(body, self.text.yview)
        self.text.configure(yscrollcommand=self.scroll.set)
        self.scroll.pack(side="right", fill="y", padx=(0, 4))
        self.text.pack(side="left", fill="both", expand=True)
        self.text.bind("<Key>", self._readonly_key)
        self.text.bind("<Configure>", lambda _e: self._apply_margins())
        self.text.bind("<Button-3>", self._copy_menu)
        self._tags()
        self.empty = tk.Frame(body, bg=BG)       # the "new chat" welcome, placed over the transcript
        self._build_empty()

    def _side_button(self, master, text, command, primary=False):
        bg, hover = (SURFACE_HI, BORDER_HI) if primary else (SIDEBAR, SURFACE)
        lbl = tk.Label(master, text=text, bg=bg, fg=TEXT, font=self.f_body, anchor="w", padx=12, pady=7,
                       cursor="hand2")
        lbl.bind("<Enter>", lambda _e: lbl.configure(bg=hover))
        lbl.bind("<Leave>", lambda _e: lbl.configure(bg=bg))
        lbl.bind("<Button-1>", lambda _e: command())
        return lbl

    def _pill_button(self, master, text, command):
        lbl = tk.Label(master, text=text, bg=SURFACE_HI, fg=TEXT, font=self.f_small, padx=12, pady=4, cursor="hand2")
        lbl.bind("<Enter>", lambda _e: lbl.configure(bg=BORDER_HI))
        lbl.bind("<Leave>", lambda _e: lbl.configure(bg=SURFACE_HI))
        lbl.bind("<Button-1>", lambda _e: command())
        return lbl

    def _build_empty(self):
        box = tk.Frame(self.empty, bg=BG)
        box.place(relx=0.5, rely=0.42, anchor="center")
        star = tk.Canvas(box, width=56, height=56, bg=BG, highlightthickness=0)
        star.pack()
        self._sparkle(star, 28, 28, 22, VIOLET)
        tk.Label(box, text=_t("brain_empty_title"), bg=BG, fg=TEXT, font=(self.f_title[0], 17, "bold")).pack(pady=(12, 4))
        self.empty_sub = tk.Label(box, text="", bg=BG, fg=TEXT_DIM, font=self.f_body, wraplength=460,
                                  justify="center")
        self.empty_sub.pack()
        chips = tk.Frame(box, bg=BG)
        chips.pack(pady=(18, 0))
        for key in ("brain_suggest_1", "brain_suggest_2", "brain_suggest_3"):
            text = _t(key)
            chip = tk.Label(chips, text=text, bg=SURFACE, fg=TEXT_DIM, font=self.f_small, padx=12, pady=6,
                            cursor="hand2")
            chip.pack(side="left", padx=4)
            chip.bind("<Enter>", lambda _e, c=chip: c.configure(bg=SURFACE_HI, fg=TEXT))
            chip.bind("<Leave>", lambda _e, c=chip: c.configure(bg=SURFACE, fg=TEXT_DIM))
            chip.bind("<Button-1>", lambda _e, t=text: self._prefill(t))

    @staticmethod
    def _sparkle(canvas, cx, cy, r, color):
        """The second brain's mark: a four-point star (the same one as on the panel button)."""
        k = r * 0.22
        pts = [cx, cy - r, cx + k, cy - k, cx + r, cy, cx + k, cy + k, cx, cy + r, cx - k, cy + k, cx - r, cy,
               cx - k, cy - k]
        canvas.create_polygon(pts, fill=color, outline="", smooth=False)

    def _tags(self):
        t = self.text
        t.tag_configure("user", background=SURFACE, foreground=TEXT, spacing1=10, spacing3=10,
                        lmargincolor=BG, rmargincolor=BG)
        t.tag_configure("user_label", foreground=TEXT_FAINT, font=(self.f_small[0], 8, "bold"), spacing1=14)
        t.tag_configure("assistant", foreground=TEXT, spacing1=4, spacing3=4)
        t.tag_configure("bold", font=self.f_bold)
        t.tag_configure("h", font=self.f_h, spacing1=10, spacing3=4)
        t.tag_configure("code", font=self.f_mono, foreground="#d8d8f0", background=SURFACE)
        t.tag_configure("codeblock", font=self.f_mono, foreground="#d8d8f0", background=CODE_BG, spacing1=0,
                        spacing3=0, lmargincolor=BG, rmargincolor=BG)
        t.tag_configure("thinking", foreground=TEXT_FAINT, font=(self.f_body[0], 10, "italic"), spacing3=6)
        t.tag_configure("think_label", foreground=TEXT_FAINT, font=(self.f_small[0], 9, "bold"), spacing1=8)
        t.tag_configure("tool", foreground=TEXT, font=self.f_mono, spacing1=8)
        t.tag_configure("tool_dot", foreground=VIOLET, font=self.f_mono)
        t.tag_configure("tool_dot_ok", foreground=GREEN, font=self.f_mono)
        t.tag_configure("tool_dot_err", foreground=RED, font=self.f_mono)
        t.tag_configure("tool_name", foreground=TEXT, font=(self.f_mono[0], 10, "bold"))
        t.tag_configure("tool_out", foreground=TEXT_DIM, font=self.f_mono_small, spacing3=2)
        t.tag_configure("tool_err", foreground="#ff8a80", font=self.f_mono_small, spacing3=2)
        t.tag_configure("system", foreground=TEXT_FAINT, font=self.f_small, spacing1=2, spacing3=8)
        t.tag_configure("error", foreground=RED, spacing1=6, spacing3=6)
        t.tag_configure("done", foreground=GREEN, font=self.f_small, spacing1=12, spacing3=14)
        t.tag_configure("failed", foreground=RED, font=self.f_small, spacing1=12, spacing3=14)
        t.tag_configure("pending", foreground=TEXT_FAINT, font=self.f_small, spacing1=10)
        self._apply_margins()

    def _apply_margins(self):
        try:
            width = self.text.winfo_width()
        except tk.TclError:
            return
        side = max(28, (width - COLUMN) // 2)
        t = self.text
        for tag in ("assistant", "h", "thinking", "think_label", "tool", "system", "error", "done", "failed",
                    "pending", "user_label"):
            t.tag_configure(tag, lmargin1=side, lmargin2=side, rmargin=side)
        t.tag_configure("bullet", lmargin1=side, lmargin2=side + 18, rmargin=side)
        t.tag_configure("tool_out", lmargin1=side + 22, lmargin2=side + 40, rmargin=side)
        t.tag_configure("tool_err", lmargin1=side + 22, lmargin2=side + 40, rmargin=side)
        t.tag_configure("user", lmargin1=side + 16, lmargin2=side + 16, rmargin=side + 16)
        t.tag_configure("codeblock", lmargin1=side + 14, lmargin2=side + 14, rmargin=side)
        self._draw_composer()

    def _draw_composer(self):
        c = self.composer
        c.delete("bg")
        c.delete("send")
        width = max(200, c.winfo_width())
        side = max(28, (width - COLUMN) // 2)
        x0, x1, y0, y1 = side - 8, width - side + 8, 10, 104
        focus = self.win.focus_get() is self.input if self.win.winfo_exists() else False
        round_rect(c, x0, y0, x1, y1, 18, fill=SURFACE, outline=BORDER_HI if focus else BORDER, width=1, tags="bg")
        c.tag_lower("bg")
        c.coords(self.input_win, x0 + 16, y0 + 12)
        c.itemconfigure(self.input_win, width=x1 - x0 - 72, height=y1 - y0 - 40)
        c.coords(self.placeholder_win, x0 + 18, y0 + 13)
        # send button
        has_text = bool(self.input.get("1.0", "end").strip())
        bx, by, r = x1 - 26, y1 - 24, 15
        fill = ACCENT if has_text and not self.sending else SURFACE_HI
        c.create_oval(bx - r, by - r, bx + r, by + r, fill=fill, outline="", tags="send")
        col = "#ffffff" if has_text else TEXT_FAINT
        c.create_line(bx, by + 6, bx, by - 6, fill=col, width=2, capstyle="round", tags="send")
        c.create_line(bx - 5, by - 1, bx, by - 6, bx + 5, by - 1, fill=col, width=2, capstyle="round",
                      joinstyle="round", tags="send")
        # under the input: which brain answers, and the Enter hint
        c.create_text(x0 + 18, y1 - 22, text=self._composer_caption(), anchor="w", fill=TEXT_FAINT,
                      font=self.f_small, tags="bg")

    def _composer_caption(self) -> str:
        job = self._job()
        if job is not None:
            who = "Claude Code" if job.kind == "claude" else "OpenRouter" + (
                f" · {job.meta.get('model')}" if job.meta.get("model") else "")
        else:
            who = status.label or "…"
        if self.notice and time.time() < self.notice_until:
            return self.notice
        return f"{who}   ·   {_t('brain_enter_hint')}"

    # ------------------------------------------------------------------ data
    def _jobs(self):
        try:
            import claude_tools
            return claude_tools.heavy_jobs()
        except Exception:
            return []

    def _job(self):
        if self.selected is None:
            return None
        for job in self._jobs():
            if job.id == self.selected:
                return job
        return None

    # ------------------------------------------------------------------ loop
    def _poll(self):
        try:
            if self.win.winfo_viewable():
                self._refresh()
        except tk.TclError:
            return
        except Exception as exc:
            logger.debug("brain console: %s", exc)
        self.win.after(POLL_MS, self._poll)

    def _refresh(self):
        status.refresh()
        jobs = self._jobs()
        # sidebar
        sig = tuple((j.id, j.state, j.title) for j in jobs) + (self.selected, int(time.time() // 30))
        if sig != self.list_sig:
            self.list_sig = sig
            self._render_list(jobs)
        self._draw_lamp(self.side_lamp, 7, 7, lamp_state(), SIDEBAR)
        self.provider_lbl.configure(text=status.label + ("" if status.ready else "  ·  " + _t("brain_not_ready")))
        job = self._job()
        if self.selected is not None and job is None:
            self.selected = None
            self.rendered, self.rendered_version = 0, -1
        # header
        if job is None:
            self.title_lbl.configure(text=_t("brain_new_chat"))
            self.chip.delete("all")
            self.stop_btn.pack_forget()
            self.meta_lbl.configure(text="")
            self.empty.place(relx=0, rely=0, relwidth=1, relheight=1)
            self.empty_sub.configure(text=_t("brain_empty_sub_ready" if status.ready else "brain_empty_sub_off",
                                             who=status.label or "—"))
        else:
            self.empty.place_forget()
            self.title_lbl.configure(text=self._fit(job.title, self.f_title, max(200, self.main.winfo_width() - 420)))
            self._draw_chip(job.state)
            if job.active:
                self.stop_btn.pack(side="right", padx=(0, 16))
            else:
                self.stop_btn.pack_forget()
            self.meta_lbl.configure(text=self._meta_text(job))
            if job.version != self.rendered_version:
                self._render_events(job)
        claude_here = (job.kind == "claude") if job is not None else status.provider == "claude"
        if claude_here and not self.cli_btn.winfo_ismapped():
            self.cli_btn.pack(fill="x", before=self.hint_lbl)
        elif not claude_here and self.cli_btn.winfo_ismapped():
            self.cli_btn.pack_forget()
        self.cli_btn.configure(fg=TEXT if self._can_open_cli() else TEXT_FAINT)
        self._update_placeholder()
        self._draw_composer()

    def _meta_text(self, job) -> str:
        parts = []
        if job.meta.get("model"):
            parts.append(str(job.meta["model"]))
        if job.started:
            parts.append(_duration(job.elapsed()))
        cost = job.meta.get("cost_usd")
        if isinstance(cost, (int, float)) and cost:
            parts.append(f"${cost:.3f}")
        return "   ·   ".join(parts)

    def _draw_chip(self, state: str):
        c = self.chip
        c.delete("all")
        color = STATE_COLORS.get(state, TEXT_FAINT)
        text = _t("brain_state_" + state)
        width = int(self.chip.tk.call("font", "measure", self.f_small, text)) + 30
        c.configure(width=width)
        round_rect(c, 1, 2, width - 1, 22, 10, fill=SURFACE_HI, outline="")
        c.create_oval(10, 8, 18, 16, fill=color, outline="")
        c.create_text(23, 12, text=text, anchor="w", fill=TEXT_DIM, font=self.f_small)

    @staticmethod
    def _draw_lamp(canvas, cx, cy, state, bg):
        canvas.delete("all")
        color = {"working": VIOLET, "queued": AMBER, "failed": RED, "ready": GREEN}.get(state, "#6e6e73")
        if state == "working":
            k = 0.5 + 0.5 * abs(((time.time() * 1.2) % 2) - 1)
            g = 5 + 2 * k
            canvas.create_oval(cx - g, cy - g, cx + g, cy + g, fill=_blend(bg, color, 0.3), outline="")
        canvas.create_oval(cx - 4, cy - 4, cx + 4, cy + 4, fill=color, outline="")

    def _render_list(self, jobs):
        for child in self.list_frame.winfo_children():
            child.destroy()
        if not jobs:
            tk.Label(self.list_frame, text=_t("brain_no_sessions"), bg=SIDEBAR, fg=TEXT_FAINT, font=self.f_small,
                     anchor="w", justify="left", wraplength=210).pack(fill="x", padx=10, pady=4)
            return
        for job in reversed(jobs[-30:]):
            selected = job.id == self.selected
            bg = SURFACE_HI if selected else SIDEBAR
            row = tk.Frame(self.list_frame, bg=bg, cursor="hand2")
            row.pack(fill="x", pady=1)
            dot = tk.Canvas(row, width=10, height=10, bg=bg, highlightthickness=0)
            dot.create_oval(1, 1, 9, 9, fill=STATE_COLORS.get(job.state, TEXT_FAINT), outline="")
            dot.pack(side="left", padx=(10, 8), pady=(0, 0))
            texts = tk.Frame(row, bg=bg)
            texts.pack(side="left", fill="x", expand=True, pady=6)
            title = self._fit(job.title, self.f_body, 196)
            t1 = tk.Label(texts, text=title, bg=bg, fg=TEXT if selected else "#cfcfd6", font=self.f_body, anchor="w")
            t1.pack(fill="x")
            who = "Claude" if job.kind == "claude" else "OpenRouter"
            sub = f"#{job.id} · {who} · " + (_t("brain_state_" + job.state) if job.active else
                                              _ago(job.finished or job.created))
            t2 = tk.Label(texts, text=sub, bg=bg, fg=TEXT_FAINT, font=self.f_small, anchor="w")
            t2.pack(fill="x")
            widgets = (row, dot, texts, t1, t2)
            for wdg in widgets:
                wdg.bind("<Button-1>", lambda _e, i=job.id: self.select(i))
                if not selected:
                    wdg.bind("<Enter>", lambda _e, ws=widgets: [x.configure(bg=SURFACE) for x in ws])
                    wdg.bind("<Leave>", lambda _e, ws=widgets: [x.configure(bg=SIDEBAR) for x in ws])

    def _fit(self, text: str, font, px: int) -> str:
        """Ellipsize by real pixel width (titles of any script fit the sidebar)."""
        try:
            f = self._fonts.get(font)
            if f is None:
                f = self._fonts[font] = tkfont.Font(root=self.win, font=font)
        except Exception:
            return text if len(text) <= 28 else text[:27] + "…"
        if f.measure(text) <= px:
            return text
        while text and f.measure(text + "…") > px:
            text = text[:-1]
        return text.rstrip() + "…"

    # ------------------------------------------------------------------ transcript
    def _render_events(self, job):
        t = self.text
        at_bottom = self.scroll.last >= 0.995 or self.rendered == 0
        events = list(job.events)
        if self.rendered_version == -1 or self.rendered > len(events):
            t.delete("1.0", "end")
            self.rendered = 0
            self._last_assistant = ""
            if job.meta.get("task") and not job.meta.get("direct") and (not events or events[0]["kind"] != "user"):
                self._put_user(job.meta["task"], label=_t("brain_from_pixie"))
        if t.tag_ranges("pending_line"):
            t.delete("pending_line.first", "pending_line.last")
        for ev in events[self.rendered:]:
            self._put_event(job, ev)
        self.rendered = len(events)
        self.rendered_version = job.version
        if job.state == "running":
            t.insert("end", "●  " + (job.progress[-1] if job.progress else _t("brain_thinking")) + "\n",
                     ("pending", "pending_line"))
        elif job.state == "queued":
            t.insert("end", "◌  " + _t("brain_state_queued") + "\n", ("pending", "pending_line"))
        if at_bottom:
            t.see("end")

    def _put_user(self, text: str, label: str = ""):
        t = self.text
        t.insert("end", (label or _t("brain_you")).upper() + "\n", "user_label")
        t.insert("end", text.strip() + "\n", "user")

    def _put_event(self, job, ev):
        t = self.text
        kind, text = ev.get("kind"), str(ev.get("text") or "")
        if kind == "user":
            self._put_user(text)
        elif kind == "assistant":
            if text.strip():
                self._last_assistant = text.strip()
                self._markdown(text)
        elif kind == "thinking":
            short = " ".join(text.split())
            if len(short) > 420:
                short = short[:420] + "…"
            t.insert("end", "✻ " + _t("brain_thought") + "\n", "think_label")
            t.insert("end", short + "\n", "thinking")
        elif kind == "tool":
            name = str(ev.get("name") or text.split(" ", 1)[0])
            target = text[len(name):].strip() if text.startswith(name) else text
            if name.startswith("mcp__pixie__"):
                name = name[len("mcp__pixie__"):]
            self._dots += 1
            t.insert("end", "●  ", ("tool", "tool_dot", f"dot{self._dots}"))
            t.insert("end", name, ("tool", "tool_name"))
            t.insert("end", ("  " + target if target else "") + "\n", "tool")
        elif kind == "tool_result":
            lines = [ln for ln in text.strip().splitlines() if ln.strip()]
            err = bool(ev.get("error"))
            tag = f"dot{self._dots}"
            if t.tag_ranges(tag):
                t.tag_configure(tag, foreground=RED if err else GREEN)
            if not lines:
                body = _t("brain_no_output")
            elif len(lines) <= 4:
                body = "\n   ".join(ln[:220] for ln in lines)
            else:
                body = "\n   ".join(ln[:220] for ln in lines[:3]) + "\n   " + _t("brain_more_lines", n=len(lines) - 3)
            t.insert("end", "⎿  " + body + "\n", "tool_err" if err else "tool_out")
        elif kind == "system":
            t.insert("end", text + "\n", "system")
        elif kind == "error":
            t.insert("end", "✕  " + text + "\n", "error")
        elif kind == "result":
            state = ev.get("state") or job.state
            if text.strip() and text.strip() != getattr(self, "_last_assistant", "") and state == "done":
                self._markdown(text)
            elif text.strip() and state != "done":
                t.insert("end", text.strip() + "\n", "error")
            took = _duration(job.elapsed()) if job.started else ""
            mark = {"done": "✓  " + _t("brain_done"), "cancelled": "■  " + _t("brain_state_cancelled")}.get(
                state, "✕  " + _t("brain_state_failed"))
            t.insert("end", mark + (f"  ·  {took}" if took else "") + "\n", "done" if state == "done" else "failed")

    def _markdown(self, text: str):
        """Light markdown: ``` blocks, # headings, - bullets, **bold**, `code`."""
        t = self.text
        in_code = False
        for raw in text.strip("\n").splitlines():
            if raw.strip().startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                t.insert("end", raw + "\n", "codeblock")
                continue
            line = raw.rstrip()
            m = re.match(r"^(#{1,4})\s+(.*)", line)
            if m:
                t.insert("end", m.group(2) + "\n", ("assistant", "h"))
                continue
            base = ("assistant",)
            b = re.match(r"^(\s*)([-*•]|\d+\.)\s+(.*)", line)
            if b:
                bullet = "•" if b.group(2) in "-*•" else b.group(2)
                t.insert("end", f"{bullet}  ", ("assistant", "bullet"))
                line = b.group(3)
                base = ("assistant", "bullet")
            for part in re.split(r"(\*\*[^*]+\*\*|`[^`]+`)", line):
                if not part:
                    continue
                if part.startswith("**") and part.endswith("**") and len(part) > 4:
                    t.insert("end", part[2:-2], base + ("bold",))
                elif part.startswith("`") and part.endswith("`") and len(part) > 2:
                    t.insert("end", part[1:-1], base + ("code",))
                else:
                    t.insert("end", part, base)
            t.insert("end", "\n", base)

    # ------------------------------------------------------------------ actions
    def select(self, job_id):
        self.selected = job_id
        self.rendered, self.rendered_version = 0, -1
        self.list_sig = None
        self.text.delete("1.0", "end")
        self._refresh()

    def _new_chat(self):
        self.select(None)
        self.input.focus_set()

    def _prefill(self, text: str):
        self.input.delete("1.0", "end")
        self.input.insert("1.0", text)
        self.input.focus_set()
        self._update_placeholder()

    def _on_return(self, e):
        if e.state & 0x1:          # Shift+Enter: a new line
            return None
        self._send()
        return "break"

    def _send(self):
        text = self.input.get("1.0", "end").strip()
        if not text or self.sending:
            return
        self.sending = True
        self.input.delete("1.0", "end")
        self._update_placeholder()
        job_id = self.selected

        def work():
            try:
                import claude_tools
                ok, info, job = claude_tools.console_send(text, job_id)
            except Exception as exc:
                ok, info, job = False, str(exc), None
            self.win.after(0, lambda: self._sent(ok, info, job, text))

        threading.Thread(target=work, name="pixie-brain-send", daemon=True).start()

    def _sent(self, ok, info, job, text):
        self.sending = False
        if not ok:
            self.input.insert("1.0", text)        # never lose what the user typed
            self._flash(info.lstrip("❌ ").split(". ")[0][:140])
        elif job is not None and job.id != self.selected:
            self.select(job.id)
        self._refresh()

    def _flash(self, text: str):
        self.notice = text
        self.notice_until = time.time() + 7
        self._draw_composer()

    def _stop(self):
        job = self._job()
        if job is None:
            return
        try:
            import claude_tools
            jobs = claude_tools._console.get("jobs")
            if jobs is not None:
                threading.Thread(target=jobs.cancel, args=(job.id,), daemon=True).start()
        except Exception as exc:
            logger.debug("brain stop: %s", exc)

    def _can_open_cli(self) -> bool:
        job = self._job()
        if job is not None:
            return job.kind == "claude" and not job.active
        return status.provider == "claude" and status.ready

    def _open_cli(self):
        if not self._can_open_cli():
            self._flash(_t("brain_cli_unavailable"))
            return
        job = self._job()
        resume = str(job.meta.get("session_id") or "") if job is not None else ""
        try:
            import claude_agent
            from config_loader import load_config
            ok = claude_agent.open_claude_window(load_config(), resume=resume)
        except Exception:
            ok = False
        if not ok:
            self._flash(_t("brain_cli_unavailable"))

    # ------------------------------------------------------------------ input helpers
    def _update_placeholder(self):
        empty = not self.input.get("1.0", "end").strip()
        job = self._job()
        if job is None:
            key = "brain_placeholder_new"
        elif job.active:
            key = "brain_placeholder_running"
        else:
            key = "brain_placeholder_continue"
        self.placeholder.configure(text=_t(key))
        self.composer.itemconfigure(self.placeholder_win, state="normal" if empty else "hidden")

    @staticmethod
    def _readonly_key(e):
        if e.state & 0x4 and e.keysym.lower() in ("c", "a") or e.keycode in (67, 65) and e.state & 0x4:
            return None
        if e.keysym in ("Up", "Down", "Prior", "Next", "Home", "End", "Left", "Right"):
            return None
        return "break"

    def _copy_menu(self, e):
        menu = tk.Menu(self.win, tearoff=0, bg=SURFACE_HI, fg=TEXT, activebackground=ACCENT, bd=0)
        menu.add_command(label=_t("brain_copy"), command=lambda: self.text.event_generate("<<Copy>>"))
        try:
            menu.tk_popup(e.x_root, e.y_root)
        finally:
            menu.grab_release()

    @staticmethod
    def _enable_clipboard(widget: tk.Text):
        """Ctrl+V/C/X/A by physical key: works with the Cyrillic layout too (like ui_theme.enable_paste)."""
        def on_ctrl(e):
            action = {86: "<<Paste>>", 67: "<<Copy>>", 88: "<<Cut>>"}.get(e.keycode)
            if action:
                widget.event_generate(action)
                return "break"
            if e.keycode == 65:
                widget.tag_add("sel", "1.0", "end")
                return "break"
            return None
        widget.bind("<Control-KeyPress>", on_ctrl)

    # ------------------------------------------------------------------ show / hide
    def show(self, job_id: int | None = None):
        if job_id is not None:
            self.select(job_id)
        elif self.selected is None:
            jobs = self._jobs()
            active = [j for j in jobs if j.active]
            if active:
                self.select(active[-1].id)
        self.win.deiconify()
        self.win.lift()
        self.win.attributes("-topmost", True)
        self.win.after(200, lambda: self.win.attributes("-topmost", False))
        try:
            self.win.focus_force()
            self.input.focus_set()
        except tk.TclError:
            pass
        self._refresh()

    def hide(self):
        self.win.withdraw()

    def visible(self) -> bool:
        try:
            return bool(self.win.winfo_viewable())
        except tk.TclError:
            return False

    def toggle(self):
        if self.visible() and self.win.focus_displayof() is not None:
            self.hide()
        else:
            self.show()


def _blend(c1: str, c2: str, t: float) -> str:
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


# ---------------------------------------------------------------------------
# Opening from other threads (the global hotkey)
# ---------------------------------------------------------------------------

_requests: list[str] = []


def request_toggle() -> None:
    """Thread-safe: the panel's Tk loop picks this up on its next tick (hotkeys run in their own thread)."""
    _requests.append("toggle")


def take_requests() -> list[str]:
    out = list(_requests)
    del _requests[:len(out)]
    return out


# The home screen runs in another process (the dashboard): it asks the agent to show the window via a file.
REQUEST_FILE = "brain_open.request"


def _request_path():
    from config_loader import BASE_DIR
    return os.path.join(str(BASE_DIR), REQUEST_FILE)


def request_open_file() -> None:
    try:
        with open(_request_path(), "w", encoding="utf-8") as f:
            f.write(str(time.time()))
    except OSError:
        pass


def take_file_request() -> bool:
    """True once per request written by request_open_file (requests older than a minute are dropped)."""
    path = _request_path()
    try:
        fresh = time.time() - os.path.getmtime(path) < 60
        os.remove(path)
        return fresh
    except OSError:
        return False

