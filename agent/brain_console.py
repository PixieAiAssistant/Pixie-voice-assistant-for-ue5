"""brain_console.py: the window of the second ("heavy") brain — Claude Code, Codex, Gemini CLI, OpenCode or OpenRouter.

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

Plain Tk (no customtkinter: this runs in the panel's Tk thread inside the agent process). Dark, like the
panel it opens from; fonts Segoe UI / Cascadia Mono.
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import threading
import time

import brain_settings
import brain_approvals
import tkinter as tk
import tkinter.font as tkfont

logger = logging.getLogger("pixie")

# ---- palette: the app's dark theme (ui_theme.py) ----
BG = "#0a0a0d"
SIDEBAR = "#141419"
SURFACE = "#17171d"         # user bubble, composer
SURFACE_HI = "#26262f"
BORDER = "#23232b"
BORDER_HI = "#3a3945"
TEXT = "#f3f1ec"
TEXT_DIM = "#a19fac"
TEXT_FAINT = "#7d7b89"
ACCENT = "#7a6cff"
ACCENT_HI = "#b1a8ff"
VIOLET = "#a78bfa"
GREEN = "#4cd787"
AMBER = "#ffbd59"
RED = "#ff6b62"
CODE_BG = "#101015"

STATE_COLORS = {"running": VIOLET, "queued": AMBER, "stopping": AMBER, "done": GREEN, "failed": RED,
                "cancelled": TEXT_FAINT, "approval": AMBER}
COLUMN = 760                # max width of the transcript column (logical px)
POLL_MS = 180
RENDER_MAX_EVENTS = 60      # transcript entries drawn per tick: opening a busy task never freezes the window
RENDER_BUDGET_S = 0.035     # or at most this many seconds of drawing per tick, whichever comes first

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


# ---------------------------------------------------------------------------
# Antialiased marks (Pillow, supersampled). Tk's canvas draws ovals, lines and polygons without smoothing:
# small round shapes came out as jagged blobs, worse on a 4K screen. Every mark is drawn SS times bigger on
# the known background colour and scaled down with LANCZOS, like the floating panel (control_pill.py).
# ---------------------------------------------------------------------------

SS = 4


def _rgb(color: str) -> tuple:
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def _layer(size: int):
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (size * SS, size * SS), (0, 0, 0, 0))
    return img, ImageDraw.Draw(img)


def _flatten(layer, bg: str, size):
    """An RGBA layer composited over the solid background, downsampled to `size` (w, h)."""
    from PIL import Image
    base = Image.new("RGBA", layer.size, _rgb(bg) + (255,))
    base.alpha_composite(layer)
    return base.convert("RGB").resize(size, Image.LANCZOS)


def dot_image(d: int, color: str, bg: str):
    """A crisp status dot of diameter d (sessions list, state chip)."""
    layer, dr = _layer(d)
    S = d * SS
    dr.ellipse((S * 0.06, S * 0.06, S * 0.94, S * 0.94), fill=_rgb(color) + (255,))
    return _flatten(layer, bg, (d, d))


def lamp_image(d: int, color: str, bg: str, glow: float = 0.0):
    """The status lamp: a soft halo, a rim one shade darker, the core and a small highlight (a glass bead)."""
    from PIL import ImageDraw, ImageFilter
    layer, _dr = _layer(d)
    S = d * SS
    c = S / 2
    rgb = _rgb(color)
    halo, hd = _layer(d)
    hr = S * (0.30 + 0.12 * glow)
    hd.ellipse((c - hr, c - hr, c + hr, c + hr), fill=rgb + (int(70 + 80 * glow),))
    layer.alpha_composite(halo.filter(ImageFilter.GaussianBlur(S * 0.09)))
    dr = ImageDraw.Draw(layer)
    r = S * 0.25
    dr.ellipse((c - r, c - r, c + r, c + r), fill=_rgb(_blend(color, "#000000", 0.28)) + (255,))
    ri = r - max(SS, S * 0.035)
    dr.ellipse((c - ri, c - ri, c + ri, c + ri), fill=rgb + (255,))
    shine, sd = _layer(d)
    hx, hy, hr2 = c - r * 0.32, c - r * 0.36, r * 0.38
    sd.ellipse((hx - hr2, hy - hr2, hx + hr2, hy + hr2), fill=(255, 255, 255, 120))
    layer.alpha_composite(shine.filter(ImageFilter.GaussianBlur(S * 0.03)))
    return _flatten(layer, bg, (d, d))


def sparkle_image(d: int, color: str, bg: str):
    """The second brain's mark: a four-point star with smoothly curved (concave) sides, a soft glow and a
    lighter heart."""
    from PIL import ImageDraw, ImageFilter
    S = d * SS
    c = S / 2

    def star(radius: float, pinch: float):
        tips = [(c, c - radius), (c + radius, c), (c, c + radius), (c - radius, c)]
        pts = []
        for i in range(4):
            (ax, ay), (bx, by) = tips[i], tips[(i + 1) % 4]
            qx, qy = c + (ax + bx - 2 * c) * pinch, c + (ay + by - 2 * c) * pinch
            for k in range(32):
                t = k / 32
                pts.append(((1 - t) ** 2 * ax + 2 * (1 - t) * t * qx + t * t * bx,
                            (1 - t) ** 2 * ay + 2 * (1 - t) * t * qy + t * t * by))
        return pts

    rgb = _rgb(color)
    layer, _dr = _layer(d)
    glow, gd = _layer(d)
    gd.polygon(star(S * 0.40, 0.16), fill=rgb + (110,))
    layer.alpha_composite(glow.filter(ImageFilter.GaussianBlur(S * 0.06)))
    dr = ImageDraw.Draw(layer)
    dr.polygon(star(S * 0.42, 0.14), fill=rgb + (255,))
    heart, hd = _layer(d)
    hr = S * 0.10
    hd.ellipse((c - hr, c - hr, c + hr, c + hr), fill=_rgb(_blend(color, "#ffffff", 0.6)) + (170,))
    layer.alpha_composite(heart.filter(ImageFilter.GaussianBlur(S * 0.05)))
    return _flatten(layer, bg, (d, d))


def send_image(d: int, active: bool, bg: str):
    """The send button: a filled circle with an up arrow (round caps and a round joint)."""
    layer, dr = _layer(d)
    S = d * SS
    dr.ellipse((0, 0, S - 1, S - 1), fill=_rgb(ACCENT if active else SURFACE_HI) + (255,))
    col = _rgb("#ffffff" if active else TEXT_DIM) + (255,)
    w = max(SS, S * 0.085)
    cx, top, bot, arm = S / 2, S * 0.29, S * 0.71, S * 0.19
    for seg in ((cx, bot, cx, top), (cx - arm, top + arm, cx, top), (cx, top, cx + arm, top + arm)):
        dr.line(seg, fill=col, width=int(w))
    for x, y in ((cx, bot), (cx, top), (cx - arm, top + arm), (cx + arm, top + arm)):
        dr.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=col)
    return _flatten(layer, bg, (d, d))


def stop_image(d: int, hover: bool, bg: str):
    """The stop button next to send while the model works: a light circle with a dark rounded square."""
    from PIL import ImageDraw  # noqa: F401  (Pillow is required for _layer)
    layer, dr = _layer(d)
    S = d * SS
    dr.ellipse((0, 0, S - 1, S - 1), fill=_rgb("#ffffff" if hover else TEXT) + (255,))
    q = S * 0.33
    dr.rounded_rectangle((q, q, S - q, S - q), radius=S * 0.06, fill=_rgb(BG) + (255,))
    return _flatten(layer, bg, (d, d))


def box_image(w: int, h: int, r: int, fill: str, outline: str, bg: str, line: int = 1):
    """A rounded box with a hairline edge (the composer), smooth corners."""
    from PIL import Image, ImageDraw
    k = 3
    img = Image.new("RGB", (w * k, h * k), _rgb(bg))
    ImageDraw.Draw(img).rounded_rectangle((0, 0, w * k - 1, h * k - 1), radius=r * k, fill=_rgb(fill),
                                          outline=_rgb(outline), width=max(1, line * k))
    return img.resize((w, h), Image.LANCZOS)


def _dark_title_bar(win: tk.Misc) -> None:
    """Windows 10/11: a dark caption bar to match the window (DWMWA_USE_IMMERSIVE_DARK_MODE)."""
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or int(win.wm_frame(), 16)
        on = ctypes.c_int(1)
        for attr in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), ctypes.sizeof(on)) == 0:
                break
        color = ctypes.c_int(0x000D0A0A)        # caption color (COLORREF 0x00BBGGRR), Windows 11
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(color), ctypes.sizeof(color))
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Provider status (shared with the panel's lamp): refreshed in the background
# ---------------------------------------------------------------------------

class ProviderStatus:
    """What the second brain is and whether it is usable: one cached answer, refreshed every minute."""

    def __init__(self) -> None:
        self.provider = "opencode"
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
            provider = str(cfg.get("heavy_provider") or "opencode").lower()
            if provider in ("codex", "gemini", "opencode"):
                import cli_brains
                st = cli_brains.check_status(provider, cfg)
                model = str(cfg.get(f"{provider}_model") or "")
                self.label = cli_brains.LABELS[provider] + (f" · {model}" if model else "")
                self.ready, self.detail = st.ready, st.code
            elif provider == "openrouter":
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
            self.provider = provider if provider in ("openrouter", "codex", "gemini", "opencode") else "claude"
            if self.ready:
                brain_settings.refresh_catalog(self.provider,cfg,getattr(st,"cli",None))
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
    if brain_approvals.pending():
        return "queued"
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
    def __init__(self, master, command, bg=BG, scale=1.0, **kw):
        self.s = scale
        super().__init__(master, width=round(10 * scale), bg=bg, highlightthickness=0, bd=0, **kw)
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
        s = self.s
        y0, y1 = self.first * h, max(self.first * h + 24 * s, self.last * h)
        w = (6 if self.hover or self.drag_y is not None else 4) * s
        x = (10 * s - w) / 2
        round_rect(self, x, y0 + 2 * s, x + w, y1 - 2 * s, w / 2, fill=BORDER_HI if self.hover else BORDER,
                   outline="")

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
        # Geometry below is in logical pixels × this scale. Tk already scales point-sized fonts by the
        # monitor's DPI, but not pixel sizes: at 200 % (4K) the text grew while the composer, the chips and
        # the margins stayed 1080p-sized, so captions ran under the send button and got cut off.
        try:
            self.s = max(1.0, float(self.win.winfo_fpixels("1i")) / 96.0)
        except Exception:
            self.s = 1.0
        self._photos: dict = {}              # antialiased images by key (Tk drops an image nobody refers to)
        self.side_w = self.px(250)           # the sidebar's width: dragged by the splitter, 0 = collapsed
        self.side_open = True
        self.win.minsize(self.px(720), self.px(480))
        self.win.protocol("WM_DELETE_WINDOW", self.hide)
        try:
            from ui_theme import set_window_icon   # finds icon.ico in the build (_internal) or next to the exe
            set_window_icon(self.win)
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
        self._selection_version = 0
        self._drafts = {}
        self._last_event = None
        self._approval_id = None
        self.notice = ""
        self.notice_until = 0.0
        self._composer_sig = None
        self._dots = 0                       # tool-call markers ("●") drawn so far: recoloured by their result
        self._tool_dots = {}
        self._last_tool_dots = {}
        self._last_assistant = ""
        self._fonts: dict = {}
        self._pending: list = []             # callbacks from worker threads, run in the Tk thread by _poll
        self._pending_lock = threading.Lock()
        self._build()
        self._geometry()
        _dark_title_bar(self.win)
        self._poll()

    # ------------------------------------------------------------------ scaling and images
    def px(self, value: float) -> int:
        """Logical pixels → physical pixels on this monitor."""
        return int(round(value * self.s))

    def _photo(self, key, make):
        """A cached PhotoImage (antialiased mark); None when Pillow is missing (the caller falls back)."""
        photo = self._photos.get(key)
        if photo is None:
            try:
                from PIL import ImageTk
                photo = ImageTk.PhotoImage(make(), master=self.win)
            except Exception as exc:
                logger.debug("brain image %s: %s", key, exc)
                return None
            if len(self._photos) > 300:
                # Only boxes and chips (one per width while the window is resized; "round" ones are held by their widgets) are dropped: the others are
                # on screen, and Tk blanks a picture nobody refers to (the lamp and the dots of the list vanished).
                for old in [k for k in self._photos if k[0] in ("box", "chip", "round")][:-2]:
                    del self._photos[old]
            self._photos[key] = photo
        return photo

    def _dot(self, d: int, color: str, bg: str):
        return self._photo(("dot", d, color, bg), lambda: dot_image(d, color, bg))

    # ------------------------------------------------------------------ layout
    def _geometry(self):
        try:
            sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
            w, h = min(self.px(1080), int(sw * 0.62)), min(self.px(760), int(sh * 0.74))
            self.win.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(20, (sh - h) // 2 - 30)}")
        except Exception:
            self.win.geometry("1000x700")

    def _build(self):
        w = self.win
        px = self.px
        # ---- sidebar ----
        self.side = tk.Frame(w, bg=SIDEBAR, width=self.side_w)
        self.side.pack(side="left", fill="y")
        self.side.pack_propagate(False)
        head = tk.Frame(self.side, bg=SIDEBAR)
        head.pack(fill="x", padx=px(14), pady=(px(18), px(4)))
        self._lamp_key = None
        self.side_lamp = tk.Label(head, bg=SIDEBAR, fg=GREEN, bd=0, highlightthickness=0, padx=0, pady=0)
        self.side_lamp.pack(side="left")
        tk.Label(head, text=_t("brain_title"), bg=SIDEBAR, fg=TEXT, font=self.f_h).pack(side="left", padx=(px(6), 0))
        self.provider_lbl = tk.Label(self.side, text="", bg=SIDEBAR, fg=TEXT_DIM, font=self.f_small, anchor="w",
                                     justify="left", wraplength=self.side_w - px(32))
        self.provider_lbl.pack(fill="x", padx=px(16), pady=(0, px(14)))
        self.new_btn = self._side_button(self.side, "＋  " + _t("brain_new_chat"), self._new_chat, primary=True)
        self.new_btn.pack(fill="x", padx=px(12), pady=(0, px(14)))
        sess_head = tk.Frame(self.side, bg=SIDEBAR)
        sess_head.pack(fill="x", padx=px(18), pady=(0, px(6)))
        tk.Label(sess_head, text=_t("brain_sessions"), bg=SIDEBAR, fg=TEXT_DIM,
                 font=(self.f_small[0], 9, "bold"), anchor="w").pack(side="left")
        self.clear_btn = tk.Label(sess_head, text=_t("brain_clear_finished"), bg=SIDEBAR, fg=TEXT_FAINT,
                                  font=self.f_small, cursor="hand2")
        self.clear_btn.bind("<Enter>", lambda _e: self.clear_btn.configure(fg=TEXT_DIM))
        self.clear_btn.bind("<Leave>", lambda _e: self.clear_btn.configure(fg=TEXT_FAINT))
        self.clear_btn.bind("<Button-1>", lambda _e: self._clear_finished())
        # The foot is packed first and the list scrolls: ten sessions used to push the button and the hint out of the window.
        foot = tk.Frame(self.side, bg=SIDEBAR)
        foot.pack(fill="x", side="bottom", padx=px(12), pady=px(14))
        self.cli_btn = self._side_button(foot, _t("brain_open_cli") + "  ↗", self._open_cli)
        self.cli_btn.pack(fill="x")
        self.hint_lbl = tk.Label(foot, text=_t("brain_hotkey_hint", hotkey=_brain_hotkey()), bg=SIDEBAR, fg=TEXT_FAINT,
                                 font=self.f_small, anchor="w", justify="left", wraplength=self.side_w - px(32))
        self.hint_lbl.pack(fill="x", pady=(px(10), 0))
        holder = tk.Frame(self.side, bg=SIDEBAR)
        holder.pack(fill="both", expand=True, padx=(px(8), 0))
        self.list_view = tk.Canvas(holder, bg=SIDEBAR, highlightthickness=0, bd=0, height=px(60), width=px(100))
        self.list_scroll = SlimScrollbar(holder, self.list_view.yview, bg=SIDEBAR, scale=self.s)
        self.list_scroll.pack(side="right", fill="y")
        self.list_view.pack(side="left", fill="both", expand=True)
        self.list_view.configure(yscrollcommand=self.list_scroll.set)
        self.list_frame = tk.Frame(self.list_view, bg=SIDEBAR)
        inner = self.list_view.create_window(0, 0, anchor="nw", window=self.list_frame)
        self.list_view.bind("<Configure>", lambda e: self.list_view.itemconfigure(inner, width=e.width))
        self.list_frame.bind("<Configure>", lambda _e: self.list_view.configure(
            scrollregion=(0, 0, 1, self.list_frame.winfo_reqheight())))
        self.side.bind_all("<MouseWheel>", self._list_wheel, add="+")
        self._build_splitter()

        # ---- main column ----
        main = tk.Frame(w, bg=BG)
        main.pack(side="left", fill="both", expand=True)
        self.main = main
        top = tk.Frame(main, bg=BG, height=px(56))
        top.pack(fill="x")
        top.pack_propagate(False)
        self.title_lbl = tk.Label(top, text="", bg=BG, fg=TEXT, font=self.f_title, anchor="w")
        self.title_lbl.pack(side="left", padx=(px(24), px(10)))
        self.chip = tk.Canvas(top, height=px(24), width=px(110), bg=BG, highlightthickness=0)
        self.chip.pack(side="left")
        # Stop lives in the composer now, next to the send arrow (where chat apps keep it), see _draw_composer.
        self.stop_hover = False
        self.reason_hover = False
        self._reason_popup = None
        self._reason_opened_at = 0.0
        self._cfg_cache: tuple[float, dict] = (0.0, {})
        self.meta_lbl = tk.Label(top, text="", bg=BG, fg=TEXT_FAINT, font=self.f_small)
        self.meta_lbl.pack(side="right", padx=(0, px(20)))
        tk.Frame(main, bg=BORDER, height=max(1, px(1))).pack(fill="x")

        # A visible notice even when the sidebar is collapsed or another chat is selected.
        self.other_approval = self._permission_button(main, "", self._open_pending_approval,
                                                       notice=True, parent_bg=BG)

        # composer (packed first at the bottom so the transcript takes the rest)
        self.composer = tk.Canvas(main, bg=BG, highlightthickness=0, height=px(118))
        self.composer.pack(side="bottom", fill="x")
        # The caret: a 2 px violet bar that blinks while the field has focus, so it is clear typing goes here.
        self.input = tk.Text(self.composer, bg=SURFACE, fg=TEXT, insertbackground=VIOLET, insertwidth=max(2, px(2)),
                             insertontime=550, insertofftime=450, relief="flat", bd=0, highlightthickness=0,
                             font=self.f_body, wrap="word", height=3, undo=True, cursor="xterm",
                             selectbackground=ACCENT, selectforeground="#ffffff", inactiveselectbackground=SURFACE,
                             padx=px(2), pady=px(2))
        self.input_win = self.composer.create_window(0, 0, anchor="nw", window=self.input)
        # The hint over an empty field: a plain label (never part of the text, so it cannot be selected or
        # copied). It starts right of the caret and disappears with the first typed character.
        self.placeholder = tk.Label(self.composer, text="", bg=SURFACE, fg=TEXT_FAINT, font=self.f_body, anchor="w",
                                    padx=0, pady=0, bd=0, cursor="xterm")
        self.placeholder_win = self.composer.create_window(0, 0, anchor="nw", window=self.placeholder)
        self.placeholder.bind("<Button-1>", self._focus_input)
        self.composer.bind("<Configure>", lambda _e: self._draw_composer())
        self.composer.tag_bind("send", "<Button-1>", lambda _e: self._send())
        self.composer.tag_bind("send", "<Enter>", lambda _e: self.composer.configure(cursor="hand2"))
        self.composer.tag_bind("send", "<Leave>", lambda _e: self.composer.configure(cursor=""))
        self.composer.tag_bind("stop", "<Button-1>", lambda _e: self._stop())
        self.composer.tag_bind("stop", "<Enter>", lambda _e: self._stop_hover(True))
        self.composer.tag_bind("stop", "<Leave>", lambda _e: self._stop_hover(False))
        self.composer.tag_bind("reason", "<Button-1>", self._open_reason_menu)
        self.composer.tag_bind("reason", "<Enter>", lambda _e: self._reason_hover(True))
        self.composer.tag_bind("reason", "<Leave>", lambda _e: self._reason_hover(False))
        self.win.bind("<Button-1>", self._reason_click_outside, add="+")
        self.input.bind("<Return>", self._on_return)
        self.input.bind("<KeyPress>", lambda _e: self.input.after_idle(self._update_placeholder), "+")
        self.input.bind("<<Modified>>", self._on_modified)
        self.input.bind("<<Selection>>", self._no_empty_selection)
        self.input.bind("<B1-Motion>", lambda _e: "break" if self._input_empty() else None)
        self.input.bind("<Double-Button-1>", lambda _e: "break" if self._input_empty() else None)
        self.input.bind("<FocusIn>", lambda _e: self._draw_composer())
        self.input.bind("<FocusOut>", lambda _e: self._draw_composer())
        self._enable_clipboard(self.input)

        # Pinned above the composer, independently of transcript rendering.
        self.approval_card = tk.Frame(main, bg=SURFACE, highlightbackground=BORDER_HI, highlightthickness=1)
        self.approval_title = tk.Label(self.approval_card, bg=SURFACE, fg=AMBER, font=self.f_bold,
                                       justify="left", anchor="w", height=2)
        self.approval_title.pack(fill="x", padx=px(12), pady=(px(7), px(2)))
        details_box = tk.Frame(self.approval_card, bg=CODE_BG, height=px(86))
        details_box.pack(fill="x", padx=px(12))
        details_box.pack_propagate(False)
        self.approval_details = tk.Text(details_box, bg=CODE_BG, fg=TEXT, font=self.f_mono_small,
                                        wrap="word", height=4, width=1, relief="flat", padx=px(6), pady=px(4),
                                        bd=0, highlightthickness=0)
        details_scroll = SlimScrollbar(details_box, self.approval_details.yview, scale=self.s,
                                       bg=CODE_BG, height=1)
        self.approval_details.configure(yscrollcommand=details_scroll.set, state="disabled")
        details_scroll.pack(side="right", fill="y")
        self.approval_details.pack(side="left", fill="both", expand=True)
        self.approval_options = tk.Frame(self.approval_card, bg=SURFACE)
        self.approval_options.pack(fill="x", padx=px(12), pady=(px(4), px(8)))
        def fit_permission_title(e):
            width = max(px(100), e.width-px(24))
            lines = 1 if self._measure(self.approval_title.cget("text"), self.f_bold) <= width else 2
            self.approval_title.configure(wraplength=width, height=lines)
        self.approval_card.bind("<Configure>", fit_permission_title)

        body = tk.Frame(main, bg=BG)
        body.pack(fill="both", expand=True)
        self.text = tk.Text(body, bg=BG, fg=TEXT, relief="flat", bd=0, highlightthickness=0, wrap="word",
                            font=self.f_body, cursor="arrow", padx=0, pady=px(18), spacing1=px(2), spacing3=px(2),
                            selectbackground=ACCENT, selectforeground="#ffffff", insertwidth=0)
        self.scroll = SlimScrollbar(body, self.text.yview, scale=self.s)
        self.text.configure(yscrollcommand=self.scroll.set)
        self.scroll.pack(side="right", fill="y", padx=(0, px(4)))
        self.text.pack(side="left", fill="both", expand=True)
        self.text.bind("<Key>", self._readonly_key)
        self.text.bind("<Configure>", lambda _e: self._apply_margins())
        self.text.bind("<Button-3>", self._copy_menu)
        self._tags()
        self.empty = tk.Frame(body, bg=BG)       # the "new chat" welcome, placed over the transcript
        self._build_empty()

    # ---- the splitter between the sidebar and the chat: drag to resize, click to collapse/expand ----
    SIDE_MIN, SIDE_MAX, MAIN_MIN = 190, 460, 440

    def _build_splitter(self):
        px = self.px
        self.splitter = tk.Frame(self.win, bg=BG, width=px(7), cursor="sb_h_double_arrow")
        self.splitter.pack(side="left", fill="y")
        self.splitter.pack_propagate(False)
        self.split_line = tk.Frame(self.splitter, bg=BORDER, width=max(1, px(1)))
        self.split_line.pack(side="left", fill="y")
        self._split_drag = None
        self._split_tip = None
        self._split_tip_job = None
        for widget in (self.splitter, self.split_line):
            widget.bind("<Enter>", self._split_enter)
            widget.bind("<Leave>", self._split_leave)
            widget.bind("<ButtonPress-1>", self._split_press)
            widget.bind("<B1-Motion>", self._split_motion)
            widget.bind("<ButtonRelease-1>", self._split_release)

    def _list_wheel(self, e):
        """The wheel anywhere over the list of sessions."""
        try:
            path = str(e.widget)
            if path.startswith(str(self.list_view)) and self.list_frame.winfo_reqheight() > self.list_view.winfo_height():
                self.list_view.yview_scroll(-1 if e.delta > 0 else 1, "units")
        except tk.TclError:
            pass

    def _split_enter(self, _e=None):
        self.split_line.configure(bg=ACCENT, width=max(2, self.px(2)))
        if self._split_tip_job is None and self._split_tip is None:
            self._split_tip_job = self.win.after(600, self._split_show_tip)

    def _split_leave(self, _e=None):
        if self._split_drag is None:
            self.split_line.configure(bg=BORDER, width=max(1, self.px(1)))
        self._split_hide_tip()

    def _split_show_tip(self):
        self._split_tip_job = None
        try:
            x, y = self.win.winfo_pointerxy()
            tip = tk.Toplevel(self.win)
            tip.wm_overrideredirect(True)
            tip.attributes("-topmost", True)
            tk.Label(tip, text=_t("brain_resize_tip"), bg=SURFACE_HI, fg=TEXT, font=self.f_small,
                     padx=self.px(10), pady=self.px(5)).pack()
            tip.geometry(f"+{x + self.px(14)}+{y + self.px(12)}")
            self._split_tip = tip
        except tk.TclError:
            self._split_tip = None

    def _split_hide_tip(self):
        if self._split_tip_job is not None:
            try:
                self.win.after_cancel(self._split_tip_job)
            except tk.TclError:
                pass
            self._split_tip_job = None
        if self._split_tip is not None:
            try:
                self._split_tip.destroy()
            except tk.TclError:
                pass
            self._split_tip = None

    def _split_press(self, e):
        self._split_hide_tip()
        self._split_drag = (e.x_root, self.side_w if self.side_open else 0, False)

    def _split_motion(self, e):
        if self._split_drag is None:
            return
        x0, start, moved = self._split_drag
        dx = e.x_root - x0
        if not moved and abs(dx) < self.px(4):
            return
        self._split_drag = (x0, start, True)
        width = start + dx
        if width < self.px(self.SIDE_MIN) * 0.6:
            self._set_side(None)               # dragged far left: collapse, like the Claude app
            return
        limit = max(self.px(self.SIDE_MIN), min(self.px(self.SIDE_MAX),
                                                self.win.winfo_width() - self.px(self.MAIN_MIN)))
        self._set_side(max(self.px(self.SIDE_MIN), min(limit, width)))

    def _split_release(self, _e=None):
        drag, self._split_drag = self._split_drag, None
        if drag is not None and not drag[2]:
            self._set_side(None if self.side_open else self.side_w)    # a click: collapse / expand
        self.split_line.configure(bg=BORDER, width=max(1, self.px(1)))

    def _set_side(self, width):
        """width: the sidebar's new width in physical px, or None to collapse it."""
        if width is None:
            if self.side_open:
                self.side.pack_forget()
                self.side_open = False
            return
        width = int(width)
        changed = width != self.side_w
        self.side_w = width
        self.side.configure(width=width)
        if not self.side_open:
            self.side.pack(side="left", fill="y", before=self.splitter)
            self.side_open = True
            changed = True
        if changed:
            wrap = max(self.px(80), width - self.px(32))
            self.provider_lbl.configure(wraplength=wrap)
            self.hint_lbl.configure(wraplength=wrap)
            self.list_sig = None               # re-ellipsize the session titles for the new width

    def _side_button(self, master, text, command, primary=False):
        """A rounded button over the whole width of the sidebar."""
        fill, hover = (TEXT, "#ffffff") if primary else (SURFACE_HI, BORDER_HI)
        lbl = tk.Label(master, text=text, bg=SIDEBAR, fg=BG if primary else TEXT, cursor="hand2", bd=0, padx=0, pady=0,
                       font=(self.f_body[0], 10, "bold"))
        self._round_label(lbl, fill, hover, SIDEBAR, self.px(38), stretch=True)
        lbl.bind("<Button-1>", lambda _e: command())
        return lbl

    def _round_label(self, lbl, fill, hover, bg, height, stretch=False, width=0):
        """Puts a rounded box under a label's text; `hover` replaces `fill` under the mouse."""
        state = {"fill": fill, "width": width}

        def draw(_event=None):
            if stretch:
                state["width"] = lbl.winfo_width()
            w, colour = state["width"], state["fill"]
            if w < 8:
                return
            img = self._photo(("round", w, height, colour, bg), lambda: box_image(w, height, self.px(11), colour, colour, bg))
            if img is None:
                lbl.configure(bg=colour, pady=self.px(7))
            else:
                lbl._img = img                       # the cache may drop it
                lbl.configure(image=img, compound="center", width=1 if stretch else w, height=height)

        def turn(colour):
            state["fill"] = colour
            draw()

        lbl.bind("<Enter>", lambda _e: turn(hover), "+")
        lbl.bind("<Leave>", lambda _e: turn(fill), "+")
        if stretch:
            lbl.bind("<Configure>", draw, "+")
        draw()

    def _build_empty(self):
        px = self.px
        box = tk.Frame(self.empty, bg=BG)
        box.place(relx=0.5, rely=0.42, anchor="center")
        d = px(60)
        star_img = self._photo(("sparkle", d), lambda: sparkle_image(d, VIOLET, BG))
        if star_img is not None:
            star = tk.Label(box, image=star_img, bg=BG, bd=0)
            star.pack()
        else:
            star = tk.Canvas(box, width=d, height=d, bg=BG, highlightthickness=0)
            star.pack()
            self._sparkle(star, d / 2, d / 2, d * 0.4, VIOLET)
        self._star = star
        self._empty_title = tk.Label(box, text=_t("brain_empty_title"), bg=BG, fg=TEXT, font=(self.f_title[0], 19, "bold"))
        self._empty_title.pack(pady=(px(12), px(4)))
        self.empty_sub = tk.Label(box, text="", bg=BG, fg=TEXT_DIM, font=self.f_body, wraplength=px(460),
                                  justify="center")
        self.empty_sub.pack()
        chips = tk.Frame(box, bg=BG)
        chips.pack(pady=(px(18), 0))
        self._chips: list[tk.Label] = []
        for key in ("brain_suggest_1", "brain_suggest_2", "brain_suggest_3"):
            text = _t(key)
            chip = tk.Label(chips, text=text, bg=BG, fg=TEXT, font=self.f_small, padx=0, pady=0, bd=0, cursor="hand2")
            self._chips.append(chip)
            self._round_label(chip, SURFACE_HI, BORDER_HI, BG, px(34), width=self._measure(text, self.f_small) + px(28))
            chip.bind("<Button-1>", lambda _e, t=text: self._prefill(t))
        self._chips_row: bool | None = None
        self.empty.bind("<Configure>", lambda e: self._flow_chips(e.width, e.height))

    def _flow_chips(self, width: int, height: int):
        """The suggestions side by side, or one under another when the window is too narrow for them."""
        px = self.px
        self.empty_sub.configure(wraplength=max(px(200), min(px(460), width - px(40))))
        if height < px(360):
            self._star.pack_forget()              # a low window: the words matter more than the star
        elif not self._star.winfo_manager():
            self._star.pack(before=self._empty_title)
        row = sum(c.winfo_reqwidth() + px(8) for c in self._chips) <= width - px(16)
        if row != self._chips_row:
            self._chips_row = row
            for chip in self._chips:
                chip.pack_forget()
                chip.pack(**({"side": "left", "padx": px(4)} if row else {"side": "top", "pady": px(3)}))

    @staticmethod
    def _sparkle(canvas, cx, cy, r, color):
        """Fallback without Pillow: the four-point star as a plain polygon."""
        k = r * 0.22
        pts = [cx, cy - r, cx + k, cy - k, cx + r, cy, cx + k, cy + k, cx, cy + r, cx - k, cy + k, cx - r, cy,
               cx - k, cy - k]
        canvas.create_polygon(pts, fill=color, outline="", smooth=False)

    def _tags(self):
        t = self.text
        px = self.px
        t.tag_configure("user", background=SURFACE, foreground=TEXT, spacing1=px(10), spacing3=px(10),
                        lmargincolor=BG, rmargincolor=BG)
        t.tag_configure("user_label", foreground=TEXT_FAINT, font=(self.f_small[0], 8, "bold"), spacing1=px(14))
        t.tag_configure("assistant", foreground=TEXT, spacing1=px(4), spacing3=px(4))
        t.tag_configure("bold", font=self.f_bold)
        t.tag_configure("h", font=self.f_h, spacing1=px(10), spacing3=px(4))
        t.tag_configure("code", font=self.f_mono, foreground="#d8d8f0", background=SURFACE)
        t.tag_configure("codeblock", font=self.f_mono, foreground="#d8d8f0", background=CODE_BG, spacing1=0,
                        spacing3=0, lmargincolor=BG, rmargincolor=BG)
        t.tag_configure("thinking", foreground=TEXT_FAINT, font=(self.f_body[0], 10, "italic"), spacing3=px(6))
        t.tag_configure("think_label", foreground=TEXT_FAINT, font=(self.f_small[0], 9, "bold"), spacing1=px(8))
        t.tag_configure("tool", foreground=TEXT, font=self.f_mono, spacing1=px(8))
        t.tag_configure("tool_dot", foreground=VIOLET, font=self.f_mono)
        t.tag_configure("tool_dot_ok", foreground=GREEN, font=self.f_mono)
        t.tag_configure("tool_dot_err", foreground=RED, font=self.f_mono)
        t.tag_configure("tool_name", foreground=TEXT, font=(self.f_mono[0], 10, "bold"))
        t.tag_configure("tool_out", foreground=TEXT_DIM, font=self.f_mono_small, spacing3=px(2))
        t.tag_configure("tool_err", foreground="#ff9a93", font=self.f_mono_small, spacing3=px(2))
        t.tag_configure("system", foreground=TEXT_FAINT, font=self.f_small, spacing1=px(2), spacing3=px(8))
        t.tag_configure("error", foreground=RED, spacing1=px(6), spacing3=px(6))
        t.tag_configure("done", foreground=GREEN, font=self.f_small, spacing1=px(12), spacing3=px(14))
        t.tag_configure("failed", foreground=RED, font=self.f_small, spacing1=px(12), spacing3=px(14))
        t.tag_configure("pending", foreground=TEXT_FAINT, font=self.f_small, spacing1=px(10))
        self._apply_margins()

    def _apply_margins(self):
        try:
            width = self.text.winfo_width()
        except tk.TclError:
            return
        px = self.px
        side = max(px(28), (width - px(COLUMN)) // 2)
        t = self.text
        for tag in ("assistant", "h", "thinking", "think_label", "tool", "system", "error", "done", "failed",
                    "pending", "user_label"):
            t.tag_configure(tag, lmargin1=side, lmargin2=side, rmargin=side)
        t.tag_configure("bullet", lmargin1=side, lmargin2=side + px(18), rmargin=side)
        t.tag_configure("tool_out", lmargin1=side + px(22), lmargin2=side + px(40), rmargin=side)
        t.tag_configure("tool_err", lmargin1=side + px(22), lmargin2=side + px(40), rmargin=side)
        t.tag_configure("user", lmargin1=side + px(16), lmargin2=side + px(16), rmargin=side + px(16))
        t.tag_configure("codeblock", lmargin1=side + px(14), lmargin2=side + px(14), rmargin=side)
        self._draw_composer()

    def _draw_composer(self, force: bool = True):
        c = self.composer
        px = self.px
        if not force:
            # The poll asks for this five times a second: nothing is redrawn while nothing has changed.
            sig = (c.winfo_width(), self._job_active(), self.sending, self._composer_caption(), self._reasoning_chip_text())
            if sig == self._composer_sig:
                return
            self._composer_sig = sig
        c.delete("bg")
        c.delete("send")
        c.delete("stop")
        c.delete("reason")
        self._stop_item = None
        self._reason_item = None
        width = max(px(200), c.winfo_width())
        side = max(px(28), (width - px(COLUMN)) // 2)
        x0, x1, y0, y1 = side - px(8), width - side + px(8), px(10), px(104)
        try:
            focus = self.win.focus_get() is self.input
        except (tk.TclError, KeyError):
            focus = False
        edge = BORDER_HI if focus else BORDER
        bw, bh = x1 - x0, y1 - y0
        box = self._photo(("box", bw, bh, edge), lambda: box_image(bw, bh, px(18), SURFACE, edge, BG, px(1)))
        if box is not None:
            c.create_image(x0, y0, image=box, anchor="nw", tags="bg")
        else:
            round_rect(c, x0, y0, x1, y1, px(18), fill=SURFACE, outline=edge, width=1, tags="bg")
        c.tag_lower("bg")
        tx, ty = x0 + px(16), y0 + px(12)
        c.coords(self.input_win, tx, ty)
        # The field stops short of the buttons (it is a real window: drawn over the canvas, it would cover them).
        busy = self._job_active()
        c.itemconfigure(self.input_win, width=bw - px(72) - (px(38) if busy else 0), height=bh - px(44))
        # Right of the caret (padx + caret width + a gap): the caret stays visible over an empty field.
        c.coords(self.placeholder_win, tx + px(2) + max(2, px(2)) + px(4), ty + px(2))
        # send button
        active = bool(self.input.get("1.0", "end").strip()) and not self.sending
        d = px(30)
        bx, by = x1 - px(26), y1 - px(24)
        send = self._photo(("send", d, active), lambda: send_image(d, active, SURFACE))
        if send is not None:
            c.create_image(bx, by, image=send, anchor="center", tags="send")
        else:
            r = d / 2
            c.create_oval(bx - r, by - r, bx + r, by + r, fill=ACCENT if active else SURFACE_HI, outline="",
                          tags="send")
        # stop: left of the send arrow while the selected session is working (typing still talks to the model)
        left_edge = bx - d // 2
        self._stop_d = d
        if busy:
            sx = bx - d - px(8)
            stop = self._photo(("stop", d, self.stop_hover), lambda: stop_image(d, self.stop_hover, SURFACE))
            if stop is not None:
                self._stop_item = c.create_image(sx, by, image=stop, anchor="center", tags="stop")
            else:
                r = d / 2
                self._stop_item = c.create_oval(sx - r, by - r, sx + r, by + r, fill=TEXT, outline="", tags="stop")
                c.create_rectangle(sx - d * 0.17, by - d * 0.17, sx + d * 0.17, by + d * 0.17, fill=BG, outline="",
                                   tags="stop")
            left_edge = sx - d // 2
        # under the input: which brain answers, the reasoning mode (clickable), and the Enter hint
        cap_x = x0 + px(18)
        reason_max = max(px(80), int((left_edge - cap_x) * 0.42))
        reason_text = self._fit(self._reasoning_chip_text(), self.f_small, reason_max)
        reason_w = self._measure(reason_text, self.f_small)
        self._reason_item = c.create_text(left_edge - px(8), y1 - px(22), text=reason_text, anchor="e",
                                          fill=ACCENT_HI if self.reason_hover else TEXT_DIM, font=self.f_small,
                                          tags=("reason",))
        caption = self._fit(self._composer_caption(), self.f_small,
                            max(px(40), left_edge - px(14) - cap_x - reason_w - px(12)))
        self._caption_item = c.create_text(cap_x, y1 - px(22), text=caption, anchor="w", fill=TEXT_FAINT,
                                           font=self.f_small, tags="bg")

    def _job_active(self) -> bool:
        job = self._job()
        return bool(job is not None and job.active)

    @staticmethod
    def _job_state_key(job) -> str:
        """A stopped task stays 'stopping' until its runner has really ended."""
        if job is not None and job.active and getattr(job, "cancel_requested", False):
            return "stopping"
        if job is not None and brain_approvals.pending(job):
            return "approval"
        return job.state if job is not None else ""

    def _stop_hover(self, value: bool):
        if self.stop_hover == value:
            return
        self.stop_hover = value
        self.composer.configure(cursor="hand2" if value else "")
        item = getattr(self, "_stop_item", None)
        if item is None:
            return
        try:
            d = getattr(self, "_stop_d", None) or self.px(30)
            photo = self._photo(("stop", d, value), lambda: stop_image(d, value, SURFACE))
            if photo is not None:
                self.composer.itemconfigure(item, image=photo)
        except tk.TclError:
            pass

    def _reason_hover(self, value: bool):
        if self.reason_hover == value:
            return
        self.reason_hover = value
        item = getattr(self, "_reason_item", None)
        if item is None:
            return
        try:
            self.composer.itemconfigure(item, fill=ACCENT_HI if value else TEXT_DIM)
        except tk.TclError:
            pass

    def _brain_config(self) -> dict:
        """Current config.json (cached for a second: _refresh calls this every 180 ms on the Tk thread)."""
        now = time.monotonic()
        cached_at, cached = getattr(self, "_cfg_cache", (0.0, {}))
        if cached and now - cached_at < 1.0:
            return dict(cached)
        cfg: dict = {}
        try:
            import claude_tools
            fn = claude_tools._console.get("config")
            if callable(fn):
                value = fn()
                if isinstance(value, dict):
                    cfg = dict(value)
        except Exception:
            cfg = {}
        if not cfg:
            try:
                from config_loader import load_config
                cfg = dict(load_config() or {})
            except Exception:
                cfg = {}
        self._cfg_cache = (now, dict(cfg))
        return cfg

    def _current_provider(self, job=None) -> str:
        job = job if job is not None else self._job()
        if job is not None and job.kind in brain_settings.PROVIDERS:
            return job.kind
        cfg = self._brain_config()
        provider = str(cfg.get("heavy_provider") or status.provider or "opencode").strip().lower()
        return provider if provider in brain_settings.PROVIDERS else "opencode"

    def _session_model_config(self,provider: str) -> dict:
        cfg=dict(self._brain_config())
        job=self._job()
        if job is not None and job.kind==provider:
            if "requested_model" in job.meta:
                cfg[brain_settings.model_key(provider)]=job.meta["requested_model"] or job.meta.get("model","")
                if provider=="gemini":
                    cfg[brain_settings.model_key(provider)]=job.meta["requested_model"]
            value=job.meta.get("reasoning_requested",cfg.get(brain_settings.reasoning_key(provider),""))
            if not job.active:
                value=job.meta.get("next_reasoning",value)
            cfg[brain_settings.reasoning_key(provider)]=value
        return cfg

    def _reasoning_chip_text(self, provider: str | None = None) -> str:
        provider = provider or self._current_provider()
        cfg = self._session_model_config(provider)
        level = brain_settings.selected_reasoning_label(provider,cfg,_LANG)
        return _t("brain_reasoning_chip", level=level)

    def _composer_who(self, provider: str, cfg: dict) -> str:
        if provider == "gemini":
            if brain_settings.gemini_is_orchestrator(cfg):
                return "Gemini CLI · " + _t("brain_gemini_orchestrator_short")
            return "Gemini CLI · " + brain_settings.model_label("gemini", cfg.get("gemini_model"), _LANG)
        if provider == "claude":
            model = str(cfg.get("claude_model") or "").strip()
            return "Claude Code" + (f" · {model}" if model else "")
        if provider == "codex":
            model = str(cfg.get("codex_model") or "").strip()
            return "Codex" + (f" · {model}" if model else "")
        if provider == "opencode":
            model = str(cfg.get("opencode_model") or "").strip()
            return "OpenCode" + (f" · {model}" if model else "")
        model = str(cfg.get("openrouter_model") or "").strip()
        if not model and status.provider == "openrouter":
            model = str(status.label or "").replace("OpenRouter", "").strip(" ·")
        return "OpenRouter" + (f" · {model}" if model else "")

    def _composer_caption(self) -> str:
        job = self._job()
        if self.notice and time.time() < self.notice_until:
            return self.notice
        if job is not None and self._job_state_key(job) == "stopping":
            return _t("brain_stopping")
        provider = self._current_provider(job)
        who = self._composer_who(provider, self._session_model_config(provider))
        return f"{who}   ·   {_t('brain_enter_hint')}"

    def _close_reason_menu(self):
        pop = getattr(self, "_reason_popup", None)
        self._reason_popup = None
        if pop is not None:
            try:
                pop.destroy()
            except tk.TclError:
                pass

    def _reason_click_outside(self, _event=None):
        if self._reason_popup is None:
            return
        if time.monotonic() - self._reason_opened_at < 0.2:
            return      # the click that opened the list also reaches the toplevel binding
        self._close_reason_menu()

    def _open_reason_menu(self, event=None):
        """A small dark list in the window's palette: the reasoning mode for this provider."""
        try:
            provider = self._current_provider()
            cfg = self._session_model_config(provider)
            job=self._job()
            if job is not None and job.active:
                self._flash(_t("brain_reasoning_during_run"))
                return
            choices = brain_settings.reasoning_choices(provider,cfg)
            if len(choices)==1:
                # Off the Tk thread; the next opening uses the real metadata if available.
                threading.Thread(target=lambda:brain_settings.refresh_catalog(provider,cfg),daemon=True).start()
            self._close_reason_menu()
            current = brain_settings.selected_reasoning(provider,cfg)
            pop = tk.Toplevel(self.win)
            pop.overrideredirect(True)
            pop.attributes("-topmost", True)
            pop.configure(bg=BORDER_HI)
            box = tk.Frame(pop, bg=SURFACE_HI)
            box.pack(fill="both", expand=True, padx=1, pady=1)
            for value, key, fallback in choices:
                label = brain_settings.choice_label((value, key, fallback), _LANG)
                chosen = value == current
                if chosen:
                    label = "✓  " + label
                item = tk.Label(box, text=label, bg=SURFACE if chosen else SURFACE_HI,
                                fg=TEXT if chosen else "#cbc9d2", font=self.f_small, anchor="w",
                                padx=self.px(14), pady=self.px(8), cursor="hand2")
                item.pack(fill="x")
                item.bind("<Enter>", lambda _e, w=item: w.configure(bg=SURFACE))
                item.bind("<Leave>", lambda _e, w=item, cur=chosen: w.configure(
                    bg=SURFACE if cur else SURFACE_HI))
                item.bind("<Button-1>", lambda _e, v=value, p=provider: self._set_reasoning(p, v))
            pop.update_idletasks()
            if event is not None:
                x = int(event.x_root)
                y = int(event.y_root) - pop.winfo_reqheight() - self.px(6)
            else:
                x = self.win.winfo_rootx() + self.px(120)
                y = self.win.winfo_rooty() + self.px(120)
            sw, sh = pop.winfo_screenwidth(), pop.winfo_screenheight()
            x = max(0, min(x, sw - pop.winfo_reqwidth() - 8))
            y = max(0, min(y, sh - pop.winfo_reqheight() - 8))
            pop.geometry(f"+{x}+{y}")
            try:
                from ui_theme import _round_window
                _round_window(pop, BORDER_HI)
            except Exception:
                pass
            pop.bind("<Escape>", lambda _e: self._close_reason_menu())
            self._reason_popup = pop
            self._reason_opened_at = time.monotonic()
            pop.focus_force()
        except Exception as exc:
            logger.debug("brain reason menu: %s", exc)

    def _set_reasoning(self, provider: str, value: str):
        self._close_reason_menu()
        try:
            job = self._job()
            if job is not None and job.active:
                self._flash(_t("brain_reasoning_during_run"))
                return
            cfg=self._session_model_config(provider)
            if value not in {v for v,_,_ in brain_settings.reasoning_choices(provider,cfg)}:
                return
            if job is not None and job.kind==provider:
                job.meta["next_reasoning"]=value
            else:
                from config_loader import update_config
                update_config(**{brain_settings.reasoning_key(provider): value})
        except Exception as exc:
            logger.debug("brain reasoning save: %s", exc)
        self._cfg_cache = (0.0, {})
        self._refresh()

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
    def _post(self, callback) -> None:
        """Thread-safe: a worker thread hands work to the Tk thread (run by _poll)."""
        with self._pending_lock:
            self._pending.append(callback)

    def _run_pending(self) -> None:
        with self._pending_lock:
            callbacks, self._pending = self._pending, []
        for callback in callbacks:
            try:
                callback()
            except Exception as exc:
                logger.debug("brain console pending: %s", exc)

    def _poll(self):
        try:
            self._run_pending()
            if self.win.winfo_viewable():
                self._refresh()
        except tk.TclError:
            pass        # a transient Tk error must never stop the poll loop (the window would look frozen)
        except Exception as exc:
            logger.debug("brain console: %s", exc)
        try:
            self.win.after(POLL_MS, self._poll)
        except tk.TclError:
            pass

    def _refresh(self):
        status.refresh()
        jobs = self._jobs()
        job = next((j for j in jobs if j.id == self.selected), None) if self.selected is not None else None
        if self.notice and self.notice == _t("brain_stopping") and (job is None or not job.active):
            self.notice_until = 0
        # sidebar
        sig = tuple((j.id, self._job_state_key(j), j.title) for j in jobs) + (self.selected, int(time.time() // 30))
        if sig != self.list_sig:
            self.list_sig = sig
            self._render_list(jobs)
        self._set_lamp(lamp_state())
        self.provider_lbl.configure(text=status.label + ("" if status.ready else "  ·  " + _t("brain_not_ready")))
        if self.selected is not None and job is None:
            self._drafts[self.selected] = self.input.get("1.0", "end-1c")
            self.input.delete("1.0", "end")
            draft = self._drafts.pop(None, "")
            if draft:
                self.input.insert("1.0", draft)
            self._selection_version += 1
            self.selected = None
            self.rendered, self.rendered_version = 0, -1
        # header
        if job is None:
            self.title_lbl.configure(text=_t("brain_new_chat"))
            self.chip.delete("all")
            self.meta_lbl.configure(text="")
            self.empty.place(relx=0, rely=0, relwidth=1, relheight=1)
            self.empty_sub.configure(text=_t("brain_empty_sub_ready" if status.ready else "brain_empty_sub_off",
                                             who=status.label or "—"))
        else:
            self.empty.place_forget()
            self._draw_chip(self._job_state_key(job))
            # The header shares one row: the title gets what the chip and the meta leave. On a narrow window the
            # model name goes first.
            px = self.px
            reserve = px(24 + 10 + 20 + 12) + int(self.chip.cget("width"))
            meta = self._meta_text(job)
            if self.main.winfo_width() - reserve - self._measure(meta, self.f_small) < px(220):
                meta = self._meta_text(job, with_model=False)
            self.meta_lbl.configure(text=meta)
            room = self.main.winfo_width() - reserve - self._measure(meta, self.f_small)
            self.title_lbl.configure(text=self._fit(job.title, self.f_title, max(px(120), room)))
            if job.version != self.rendered_version:
                self._render_events(job)
        self._refresh_approval(job)
        claude_here = (job.kind == "claude") if job is not None else status.provider == "claude"
        if claude_here and not self.cli_btn.winfo_ismapped():
            self.cli_btn.pack(fill="x", before=self.hint_lbl)
        elif not claude_here and self.cli_btn.winfo_ismapped():
            self.cli_btn.pack_forget()
        self.cli_btn.configure(fg=TEXT if self._can_open_cli() else TEXT_FAINT)
        self._update_placeholder()
        self._draw_composer(force=False)

    @staticmethod
    def _approval_label(label):
        if label in ("allow_once", "allow_session", "deny", "cancel", "expired"):
            return _t("brain_approval_" + label)
        return label

    def _permission_button(self, parent, text, command, *, label="", notice=False, parent_bg=SURFACE):
        """Native button hit-test, keyboard activation, and a rounded Pixie-style face."""
        fill = TEXT if label == "allow_once" else SURFACE_HI
        foreground = BG if label == "allow_once" else (AMBER if notice else TEXT)
        hover = "#ffffff" if label == "allow_once" else BORDER_HI
        height = self.px(32 if notice else 42)
        button = tk.Button(parent, text=text, command=command, font=self.f_small, cursor="hand2",
                           bg=parent_bg, activebackground=parent_bg, fg=foreground,
                           activeforeground=foreground, relief="flat", overrelief="flat", bd=0,
                           highlightthickness=0, padx=0, pady=0, takefocus=True, compound="center")
        button._perm_hover = False
        button._perm_focus = False
        def repaint(_e=None):
            width = max(1,button.winfo_width())
            if width < self.px(16):
                width = self.px(90)
            colour = hover if button._perm_hover else fill
            edge = ACCENT_HI if button._perm_focus else (ACCENT if label == "allow_session" else colour)
            img = self._photo(("round",width,height,colour,edge,parent_bg),
                              lambda: box_image(width,height,self.px(9),colour,edge,parent_bg))
            if img is not None:
                button._img = img
                button.configure(image=img, width=1, height=height,
                                 wraplength=max(self.px(24),width-self.px(12)))
            else:
                button.configure(bg=colour, activebackground=hover,
                                 wraplength=max(self.px(24),width-self.px(12)), pady=self.px(4))
        def mode(attribute, value):
            setattr(button, attribute, value)
            repaint()
        for event, attribute, value in (("<Enter>","_perm_hover",True),("<Leave>","_perm_hover",False),
                                         ("<FocusIn>","_perm_focus",True),("<FocusOut>","_perm_focus",False)):
            button.bind(event, lambda _e,a=attribute,v=value: mode(a,v), add="+")
        button.bind("<Configure>", repaint, add="+")
        repaint()
        return button

    def _open_pending_approval(self):
        waiting = brain_approvals.pending()
        req = next((r for r in waiting if r.job_id != self.selected), None)
        if req is not None:
            self.select(req.job_id)

    def _refresh_approval(self, job):
        others = [r for r in brain_approvals.pending() if r.job_id != self.selected]
        if others:
            self.other_approval.configure(text=_t("brain_state_approval") + f" ({len(others)})")
            if not self.other_approval.winfo_manager():
                self.other_approval.pack(side="top",fill="x",before=self.composer,padx=self.px(18),pady=self.px(3))
        else:
            self.other_approval.pack_forget()
        requests = brain_approvals.pending(job) if job is not None else ()
        req = requests[0] if requests else None
        key = (req.id, len(requests)) if req else None
        if self._approval_id == key:
            return
        self._approval_id = key
        for child in self.approval_options.winfo_children():
            child.destroy()
        if req is None:
            self.approval_card.pack_forget()
            return
        heading = _t("brain_approval_heading") + "  |  " + brain_approvals.display_title(req.title, _LANG)
        if len(requests) > 1:
            heading += f"  (+{len(requests)-1})"
        self.approval_title.configure(text=heading)
        self.approval_details.configure(state="normal")
        self.approval_details.delete("1.0", "end")
        self.approval_details.insert("1.0", brain_approvals.display_details(req.title, req.details, _LANG))
        self.approval_details.configure(state="disabled")
        for index, (k, label) in enumerate(req.options):
            b = self._permission_button(self.approval_options, self._approval_label(label),
                                        lambda r=req, decision=k: self._resolve_approval(r, decision), label=label)
            b.grid(row=index//2,column=index%2,sticky="ew",padx=(0,self.px(5)),pady=(0,self.px(3)))
            self.approval_options.grid_columnconfigure(index%2,weight=1)
        self.approval_card.pack(side="bottom", fill="x", padx=self.px(18), pady=(0,self.px(4)),
                                before=self.text.master)

    def _resolve_approval(self, request, option):
        if self.selected != request.job_id:
            return
        brain_approvals.resolve(request.id, request.job_id, request.run_number, option)
        self._refresh()

    def _measure(self, text: str, font) -> int:
        try:
            f = self._fonts.get(font)
            if f is None:
                f = self._fonts[font] = tkfont.Font(root=self.win, font=font)
            return int(f.measure(text))
        except Exception:
            return len(text) * self.px(7)

    def _meta_text(self, job, with_model: bool = True) -> str:
        parts = []
        if with_model and job.meta.get("model"):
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
        px = self.px
        h = px(24)
        width = int(self.chip.tk.call("font", "measure", self.f_small, text)) + px(32)
        c.configure(width=width, height=h)
        pill = self._photo(("chip", width, h), lambda: box_image(width, h - px(2), (h - px(2)) // 2, SURFACE_HI,
                                                                 SURFACE_HI, BG))
        if pill is not None:
            c.create_image(0, px(1), image=pill, anchor="nw")
        else:
            round_rect(c, 1, 2, width - 1, h - 2, h / 2 - 2, fill=SURFACE_HI, outline="")
        dot = self._dot(px(8), color, SURFACE_HI)
        if dot is not None:
            c.create_image(px(14), h // 2, image=dot, anchor="center")
        else:
            c.create_oval(px(10), h / 2 - px(4), px(18), h / 2 + px(4), fill=color, outline="")
        c.create_text(px(24), h // 2, text=text, anchor="w", fill=TEXT_DIM, font=self.f_small)

    def _set_lamp(self, state: str):
        """The sidebar's status lamp: green ready, violet breathing while working, amber queued, red failed."""
        color = {"working": VIOLET, "queued": AMBER, "failed": RED, "ready": GREEN}.get(state, "#6e6e73")
        glow = 0.0
        if state == "working":
            glow = round((0.5 + 0.5 * abs(((time.time() * 1.2) % 2) - 1)) * 8) / 8
        elif state == "ready":
            glow = 0.4
        d = self.px(18)
        key = ("lamp", d, color, glow)
        if key == self._lamp_key:
            return
        img = self._photo(key, lambda: lamp_image(d, color, SIDEBAR, glow))
        if img is not None:
            self.side_lamp.configure(image=img)
        else:
            self.side_lamp.configure(text="●", fg=color, font=self.f_body)
        self._lamp_key = key

    def _render_list(self, jobs):
        for child in self.list_frame.winfo_children():
            child.destroy()
        px = self.px
        # "Clear" appears only when there is something finished to tidy up.
        if any(not j.active for j in jobs):
            if not self.clear_btn.winfo_ismapped():
                self.clear_btn.pack(side="right")
        elif self.clear_btn.winfo_ismapped():
            self.clear_btn.pack_forget()
        if not jobs:
            tk.Label(self.list_frame, text=_t("brain_no_sessions"), bg=SIDEBAR, fg=TEXT_FAINT, font=self.f_small,
                     anchor="w", justify="left", wraplength=max(px(80), self.side_w - px(40))).pack(
                fill="x", padx=px(10), pady=px(4))
            return
        recent = jobs[-30:]
        recent_ids = {j.id for j in recent}
        visible_jobs = [j for j in jobs if j.id not in recent_ids and brain_approvals.pending(j)] + recent
        for job in reversed(visible_jobs):
            selected = job.id == self.selected
            bg = SURFACE_HI if selected else SIDEBAR
            row = tk.Frame(self.list_frame, bg=SIDEBAR, cursor="hand2")
            row.pack(fill="x", pady=1)
            back = tk.Label(row, bg=SIDEBAR, bd=0, padx=0, pady=0)       # the rounded highlight under the row
            back.place(x=0, y=0, relwidth=1, relheight=1)

            def fill(colour, row=row, back=back):
                w, h = row.winfo_width(), row.winfo_height()
                back._colour = colour
                if w > 8 and h > 8:
                    img = None if colour == SIDEBAR else self._photo(
                        ("round", w, h, colour, SIDEBAR), lambda: box_image(w, h, px(11), colour, colour, SIDEBAR))
                    back.configure(image=img or "")
                    back._img = img

            back._colour = bg
            row.bind("<Configure>", lambda _e, f=fill, b=back: f(b._colour))
            state_key = self._job_state_key(job)
            color = STATE_COLORS.get(state_key, TEXT_FAINT)
            d = px(9)
            dot_img = self._dot(d, color, bg)
            if dot_img is not None:
                dot = tk.Label(row, image=dot_img, bg=bg, bd=0)
            else:
                dot = tk.Label(row, text="●", fg=color, bg=bg, font=self.f_small)
            dot.pack(side="left", padx=(px(10), px(8)))
            # The ✕ deletes the session (a running one asks first and is stopped).
            delete_btn = tk.Label(row, text="✕", bg=bg, fg=TEXT_FAINT, font=self.f_small, padx=px(6),
                                  cursor="hand2")
            delete_btn.pack(side="right", padx=(0, px(4)), pady=px(6))
            texts = tk.Frame(row, bg=bg)
            texts.pack(side="left", fill="x", expand=True, pady=px(6))
            title = self._fit(job.title, self.f_body, max(px(60), self.side_w - px(84)))
            t1 = tk.Label(texts, text=title, bg=bg, fg=TEXT if selected else "#cbc9d2", font=self.f_body, anchor="w")
            t1.pack(fill="x")
            who = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini CLI",
                   "opencode": "OpenCode"}.get(job.kind, "OpenRouter")
            sub = f"#{job.id} · {who} · " + (_t("brain_state_" + state_key) if job.active else
                                              _ago(job.finished or job.created))
            if state_key == "approval":
                # Give the actionable status the available width instead of truncating it behind the provider.
                sub = _t("brain_state_approval")
            t2 = tk.Label(texts, text=sub, bg=bg, fg=AMBER if state_key == "approval" else TEXT_FAINT,
                          font=self.f_small, anchor="w")
            t2.pack(fill="x")
            widgets = (row, back, dot, texts, t1, t2)
            all_bg = (dot, texts, t1, t2, delete_btn)

            def paint(new_bg, ws=all_bg, dot=dot, d=d, color=color, fill=fill):
                fill(new_bg)
                for x in ws:
                    x.configure(bg=new_bg)
                img = self._dot(d, color, new_bg)
                if img is not None:
                    dot.configure(image=img)

            for wdg in widgets:
                wdg.bind("<Button-1>", lambda _e, i=job.id: self.select(i))
                if not selected:
                    wdg.bind("<Enter>", lambda _e, p=paint: p(SURFACE))
                    wdg.bind("<Leave>", lambda _e, p=paint: p(SIDEBAR))
            delete_btn.bind("<Button-1>", lambda _e, j=job: self._delete_session(j))
            delete_btn.bind("<Enter>", lambda _e, p=paint, b=delete_btn: (p(SURFACE), b.configure(fg=RED)))
            delete_btn.bind("<Leave>", lambda _e, p=paint, b=delete_btn: (
                p(SURFACE_HI if selected else SIDEBAR), b.configure(fg=TEXT_FAINT)))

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
        if self.rendered and getattr(self,"_last_event",None) is not None:
            seq = self._last_event.get("seq")
            last_index = next((i for i in range(len(events)-1,-1,-1) if events[i] is self._last_event or (seq is not None and events[i].get("seq") == seq)), None)
            if last_index is None:
                self.rendered_version = -1
            else:
                self.rendered = last_index + 1
        if self.rendered_version == -1 or self.rendered > len(events):
            t.delete("1.0", "end")
            self.rendered = 0
            self._dots = 0
            self._tool_dots = {}
            self._last_tool_dots = {}
            self.rendered_version = -2          # cleared; -1 alone means "rebuild from scratch"
            self._last_assistant = ""
            self._last_event = None
            if job.meta.get("task") and not job.meta.get("direct") and (not events or events[0]["kind"] != "user"):
                self._put_user(job.meta["task"], label=_t("brain_from_pixie"))
        if t.tag_ranges("pending_line"):
            t.delete("pending_line.first", "pending_line.last")
        # Draw in slices: a task that ran while this window was hidden can have hundreds of entries, and
        # inserting all of them in one Tk call froze the window (Not Responding) exactly when the user opened
        # it to press Stop. The rest is drawn on the next poll ticks; clicks and Stop stay responsive.
        deadline = time.monotonic() + RENDER_BUDGET_S
        drawn = 0
        total = len(events)
        while self.rendered < total and drawn < RENDER_MAX_EVENTS:
            self._put_event(job, events[self.rendered])
            self._last_event = events[self.rendered]
            self.rendered += 1
            drawn += 1
            if time.monotonic() >= deadline:
                break
        if self.rendered >= total:
            self.rendered_version = job.version
        if job.state == "running":
            if brain_approvals.pending(job):
                pending = "!  " + _t("brain_state_approval")
            elif getattr(job, "cancel_requested", False):
                pending = "◌  " + _t("brain_stopping")
            else:
                pending = "●  " + (job.progress[-1] if job.progress else _t("brain_thinking"))
            t.insert("end", pending + "\n", ("pending", "pending_line"))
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
        limit = int(getattr(job, "MAX_EVENT_CHARS", 12000) or 12000)
        if len(text) > limit:
            text = text[: limit - 1] + "…"
        if kind == "user":
            self._put_user(text, label=_t("brain_from_pixie") if ev.get("source")=="pixie" else "")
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
            tag = f"dot{self._dots}"
            run = ev.get("run_number", getattr(job, "run_number", 1))
            tool_id = ev.get("tool_id")
            if tool_id is not None and tool_id != "":
                self._tool_dots[(run, str(tool_id))] = tag
            self._last_tool_dots[run] = tag
            # Tk retains tag definitions after clearing the transcript. Reset the
            # dot's color before reusing its name on a rebuild.
            t.tag_configure(tag, foreground=VIOLET)
            t.insert("end", "●  ", ("tool", "tool_dot", tag))
            t.insert("end", name, ("tool", "tool_name"))
            t.insert("end", ("  " + target if target else "") + "\n", "tool")
        elif kind == "tool_result":
            lines = [ln for ln in text.strip().splitlines() if ln.strip()]
            err = bool(ev.get("error"))
            run = ev.get("run_number", getattr(job, "run_number", 1))
            tool_id = ev.get("tool_id")
            if tool_id is not None and tool_id != "":
                # An unknown identified result must not alter an unrelated call.
                tag = self._tool_dots.get((run, str(tool_id)))
            else:
                tag = self._last_tool_dots.get(run)
            if tag and t.tag_ranges(tag):
                t.tag_configure(tag, foreground=RED if err else GREEN)
            if not lines:
                body = _t("brain_no_output")
            elif len(lines) <= 4:
                body = "\n   ".join(ln[:220] for ln in lines)
            else:
                body = "\n   ".join(ln[:220] for ln in lines[:3]) + "\n   " + _t("brain_more_lines", n=len(lines) - 3)
            t.insert("end", "⎿  " + body + "\n", "tool_err" if err else "tool_out")
        elif kind == "approval_request":
            t.insert("end", _t("brain_approval_heading") + ": " + brain_approvals.display_title(text, _LANG) + "\n", "system")
            details = brain_approvals.display_details(text, str(ev.get("details") or ""), _LANG)
            if details:
                t.insert("end", details[:limit] + "\n", "tool")
        elif kind == "approval_result":
            t.insert("end", _t("brain_approval_result") + ": " + self._approval_label(ev.get("decision_label", "expired")) + "\n", "system")
        elif kind == "system":
            t.insert("end", brain_approvals.display_notice(text, _LANG) + "\n", "system")
        elif kind == "error":
            t.insert("end", "✕  " + text + "\n", "error")
        elif kind == "result":
            state = ev.get("state") or job.state
            if text.strip() and text.strip() != getattr(self, "_last_assistant", "") and state == "done":
                self._markdown(text)
            elif text.strip() and state != "done":
                t.insert("end", text.strip() + "\n", "error")
            took = _duration(ev["elapsed_sec"]) if "elapsed_sec" in ev else (_duration(job.elapsed()) if job.started else "")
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
        if job_id != self.selected:
            self._drafts[self.selected] = self.input.get("1.0", "end-1c")
            self.input.delete("1.0", "end")
            draft = self._drafts.pop(job_id, "")
            if draft:
                self.input.insert("1.0", draft)
        self._selection_version += 1
        self.selected = job_id
        self._last_event = None
        self.rendered, self.rendered_version = 0, -1
        self.list_sig = None
        self.text.delete("1.0", "end")
        self._refresh()

    def _delete_session(self, job):
        """The ✕ on a session row: delete it (a running session asks first and is stopped)."""
        if job.active:
            try:
                from tkinter import messagebox
                if not messagebox.askyesno(_t("brain_delete_title"), _t("brain_delete_active", title=job.title),
                                           parent=self.win):
                    return
            except Exception:
                pass

        def work():
            try:
                import claude_tools
                ok, info = claude_tools.console_delete(job.id)
            except Exception as exc:
                ok, info = False, str(exc)
            self._post(lambda: self._deleted(job.id, ok, info))

        threading.Thread(target=work, name="pixie-brain-delete", daemon=True).start()

    def _deleted(self, job_id, ok: bool, info: str):
        if self.selected == job_id:
            self.select(None)
        if not ok:
            self._flash(str(info).lstrip("❌ ").split(". ")[0][:140])
        self.list_sig = None
        self._refresh()

    def _clear_finished(self):
        """Deletes every finished session; running or queued ones stay."""

        def work():
            try:
                import claude_tools
                ok, info, removed = claude_tools.console_clear_finished()
            except Exception as exc:
                ok, info, removed = False, str(exc), 0
            self._post(lambda: self._cleared(ok, info, removed))

        threading.Thread(target=work, name="pixie-brain-clear", daemon=True).start()

    def _cleared(self, ok: bool, info: str, removed: int):
        if not ok:
            self._flash(str(info).lstrip("❌ ").split(". ")[0][:140])
        self.list_sig = None              # a running session stays open; a deleted one is left by _refresh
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
        selection_version = self._selection_version

        def work():
            try:
                import claude_tools
                ok, info, job = claude_tools.console_send(text, job_id)
            except Exception as exc:
                ok, info, job = False, str(exc), None
            self._post(lambda: self._sent(ok, info, job, text, job_id, selection_version))

        threading.Thread(target=work, name="pixie-brain-send", daemon=True).start()

    def _sent(self, ok, info, job, text, origin=None, selection_version=None):
        self.sending = False
        still_here = self.selected == origin and (selection_version is None or self._selection_version == selection_version)
        if not ok:
            if self.selected == origin:
                self.input.insert("1.0", text + "\n")
                self._flash(info[:140])
            else:
                self._drafts[origin] = text + "\n" + self._drafts.get(origin, "")
                self._flash(_t("brain_approval_send_failed"))
        elif still_here and job is not None and job.id != self.selected:
            self.select(job.id)
        self._refresh()

    def _flash(self, text: str):
        self.notice = brain_approvals.display_notice(text, _LANG)
        self.notice_until = time.time() + 7
        self._draw_composer()

    def _stop(self):
        job = self._job()
        if job is None or getattr(job, "cancel_requested", False):
            return
        # Set the flag on the Tk thread first: the runner stops even if the background cancel thread is slow.
        try:
            job.cancel_requested = True
        except Exception:
            pass
        self._flash(_t("brain_stopping"))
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
    def _input_empty(self) -> bool:
        return self.input.get("1.0", "end-1c") == ""

    def _focus_input(self, _e=None):
        self.input.focus_set()
        self.input.mark_set("insert", "end-1c")
        return "break"

    def _on_modified(self, _e=None):
        """Any change of the text (a typed key, paste, undo, delete): the hint hides/returns at once."""
        try:
            self.input.edit_modified(False)
        except tk.TclError:
            return
        self._update_placeholder()
        self._draw_composer()

    def _no_empty_selection(self, _e=None):
        """An empty field has nothing to select: Tk would paint its line end blue on a drag."""
        if self._input_empty() and self.input.tag_ranges("sel"):
            self.input.tag_remove("sel", "1.0", "end")

    def _update_placeholder(self):
        empty = self._input_empty()
        job = self._job()
        if job is None:
            key = "brain_placeholder_new"
        elif job.active:
            key = "brain_placeholder_running"
        else:
            key = "brain_placeholder_continue"
        self.placeholder.configure(text=_t(key))
        self.composer.itemconfigure(self.placeholder_win, state="normal" if empty else "hidden")

    def _readonly_key(self, e):
        if e.state & 0x4 and e.keycode in (67, 65):       # by the physical key: with a Cyrillic layout Tk copies nothing
            if e.keycode == 67:
                self.text.event_generate("<<Copy>>")
            else:
                self.text.tag_add("sel", "1.0", "end-1c")
            return "break"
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
                if widget.get("1.0", "end-1c"):
                    widget.tag_add("sel", "1.0", "end-1c")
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

    def show_permission(self, job_id):
        if not self.visible():
            self.select(job_id)
            # On Windows, Tk's ordinary deiconify may activate the newly mapped
            # window even without focus_force. Guard the wrapper during mapping;
            # restore normal keyboard/mouse activation immediately afterward.
            if os.name == "nt":
                try:
                    from ctypes import wintypes
                    u = ctypes.windll.user32
                    u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
                    u.GetAncestor.restype = wintypes.HWND
                    get_style, set_style = u.GetWindowLongPtrW, u.SetWindowLongPtrW
                    get_style.argtypes = [wintypes.HWND, ctypes.c_int]
                    get_style.restype = ctypes.c_ssize_t
                    set_style.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
                    set_style.restype = ctypes.c_ssize_t
                    hwnd = u.GetAncestor(self.win.winfo_id(), 2)
                    style = get_style(hwnd, -20)
                    set_style(hwnd, -20, style | 0x08000000)  # WS_EX_NOACTIVATE
                    try:
                        self.win.deiconify()
                        self.win.update_idletasks()
                    finally:
                        set_style(hwnd, -20, style)
                except Exception:
                    self.win.deiconify()
            else:
                self.win.deiconify()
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

_requests: list = []
_requests_lock = threading.Lock()


def request_toggle() -> None:
    """Thread-safe: the panel's Tk loop picks this up on its next tick (hotkeys run in their own thread)."""
    with _requests_lock:
        _requests.append("toggle")


def request_show(job_id, run_number, request_id):
    with _requests_lock:
        _requests.append(("approval", job_id, run_number, request_id))


def take_requests() -> list:
    with _requests_lock:
        out = list(_requests)
        _requests.clear()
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

