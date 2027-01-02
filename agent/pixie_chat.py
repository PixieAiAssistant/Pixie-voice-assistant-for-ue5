"""pixie_chat.py: the small chat window with Pixie, opened by the keyboard button on the floating panel.

    ╭──────────────────────────────────────────────╮
    │ You    make the cube red                     │   ← the user (green, like the listening dot)
    │ Pixie  Done — the cube is red now.           │   ← Pixie (violet, like the speaking dot)
    │ ╭──────────────────────────────────────╮     │
    │ │ Message Pixie…                    (↑)│     │
    │ ╰──────────────────────────────────────╯     │
    ╰──────────────────────────────────────────────╯

* the whole conversation is here: what was typed AND what was said by voice (the Live API's input/output audio
  transcription, see main._note_transcripts), so a voice exchange can be read back;
* a typed message goes to the same Live session as a user turn (main.typed_chat_sender), Pixie answers by voice
  and her answer appears here as text;
* the window is a borderless, slightly translucent HUD in the panel's palette. It sits right next to the panel
  (above it when the panel is in the lower half of the screen) and the actions "island" moves out of its way,
  so the two never cover each other. It slides and fades in, and fades out on Esc / ✕ / the button again.

Two halves: a thread-safe message store (filled from the asyncio thread of main.py) and the Tk window (lives in
the panel's Tk thread, control_pill.py). Nothing here may break the voice loop: every hook swallows its errors.
"""

from __future__ import annotations

import collections
import ctypes
import logging
import math
import threading
import time
import tkinter as tk

logger = logging.getLogger("pixie")

MAX_MESSAGES = 200

# ======================================================================================
# Message store (any thread)
# ======================================================================================
_lock = threading.Lock()
_messages: list[dict] = []          # {"who": "user"|"pixie"|"system", "text": str, "open": bool, "typed": bool}
_outgoing: collections.deque = collections.deque()
_version = 0


def _bump() -> None:
    global _version
    _version += 1
    if len(_messages) > MAX_MESSAGES:
        del _messages[: len(_messages) - MAX_MESSAGES]


def _stream(who: str, chunk: str) -> None:
    if not chunk:
        return
    with _lock:
        last = _messages[-1] if _messages else None
        if last is not None and last["who"] == who and last["open"]:
            last["text"] += chunk
        else:
            for msg in _messages:
                msg["open"] = False
            _messages.append({"who": who, "text": chunk, "open": True, "typed": False})
        _bump()


def note_user(chunk: str) -> None:
    """A piece of the transcription of what the user SAID (streamed)."""
    try:
        _stream("user", str(chunk or ""))
    except Exception as exc:
        logger.debug("chat note_user: %s", exc)


def note_pixie(chunk: str) -> None:
    """A piece of the transcription of what Pixie SAID (streamed)."""
    try:
        _stream("pixie", str(chunk or ""))
    except Exception as exc:
        logger.debug("chat note_pixie: %s", exc)


def end_turn() -> None:
    """The model finished its turn: the next chunk starts a new bubble."""
    try:
        with _lock:
            changed = False
            for msg in _messages:
                if msg["open"]:
                    msg["open"] = False
                    changed = True
            if changed:
                _bump()
    except Exception as exc:
        logger.debug("chat end_turn: %s", exc)


def submit(text: str) -> bool:
    """The user typed a message: show it and queue it for the Live session."""
    text = " ".join(str(text or "").split())
    if not text:
        return False
    with _lock:
        for msg in _messages:
            msg["open"] = False
        _messages.append({"who": "user", "text": text, "open": False, "typed": True})
        from pixie_files import Message
        from asset_preview import BROKER
        message = Message(text)
        # Bind to the exact preview visible at submission; queued or retried
        # messages cannot approve a different image.
        message.preview_request = BROKER.voice_request()
        message.preview_answered = BROKER.answer_text(message.preview_request, str(message))
        _outgoing.append(message)
        _bump()
    return True


def outgoing_pending() -> bool:
    with _lock:
        return bool(_outgoing)


def take_outgoing() -> list[str]:
    with _lock:
        items = list(_outgoing)
        _outgoing.clear()
    return items


def requeue(items: list[str]) -> None:
    with _lock:
        for text in reversed(items):
            _outgoing.appendleft(text)


def snapshot() -> tuple[int, list[dict]]:
    with _lock:
        return _version, [dict(m) for m in _messages]


def last_lines(count: int = 10, limit: int = 1500) -> str:
    """The end of the conversation as text: a session on another model starts without it."""
    with _lock:
        lines = [("User: " if m["who"] == "user" else "You: ") + " ".join(m["text"].split())[:300]
                 for m in _messages if m["who"] in ("user", "pixie") and m["text"].strip()][-count:]
    return "\n".join(lines)[-limit:]


def clear() -> None:
    with _lock:
        _messages.clear()
        _bump()


def display_text(text: str) -> str:
    """Streamed chunks carry their own spaces ("Hel", "lo there"): join, then squeeze the whitespace."""
    return " ".join(str(text or "").split())


# ======================================================================================
# The window (panel's Tk thread)
# ======================================================================================
CW, CH = 420, 268               # logical size: normal width, low height
GAP = 8                         # between the panel and the chat (and the chat and the island)
ALPHA = 0.95                    # translucent like the panel, a touch more so the desktop shows through
ANIM_IN_MS, ANIM_OUT_MS = 220, 140
SLIDE = 16                      # px the window travels while it fades in

BG = "#1c1c1f"
BORDER = "#3a3a41"
SURFACE = "#26262b"
SURFACE_EDGE = "#34343b"
TEXT = "#ececf1"
TEXT_DIM = "#9a9aa2"
TEXT_FAINT = "#62626a"
USER = "#7ddc9a"                # the listening dot is green: the user
PIXIE = "#b9a6ff"               # the speaking dot is violet: Pixie
SYSTEM = "#ffb340"

_LANG = "en"


def _t(key: str, **kw) -> str:
    try:
        from localization import _ as _loc
        return _loc(key, _LANG, **kw)
    except Exception:
        return key


def _ease_out(t: float) -> float:
    return 1 - (1 - max(0.0, min(1.0, t))) ** 3


def _hwnd(win: tk.Misc) -> int:
    try:
        win.update_idletasks()
        return int(win.wm_frame(), 16) or ctypes.windll.user32.GetParent(win.winfo_id())
    except Exception:
        return 0


def _round(win: tk.Misc) -> None:
    """Windows 11 rounded corners + a hairline edge drawn by DWM (no effect on Windows 10)."""
    try:
        hwnd = _hwnd(win)
        pref = ctypes.c_int(2)          # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        r, g, b = int(BORDER[1:3], 16), int(BORDER[3:5], 16), int(BORDER[5:7], 16)
        color = ctypes.c_int(r | (g << 8) | (b << 16))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(color), ctypes.sizeof(color))
    except Exception:
        pass


class ChatPanel:
    """The chat pop-up. Owned by control_pill.Pill: created on the first click of the keyboard button."""

    def __init__(self, pill, lang: str = "en"):
        global _LANG
        _LANG = lang or "en"
        self.pill = pill
        self.root = pill.root
        self.scale = pill.scale
        self.w, self.h = int(round(CW * self.scale)), int(round(CH * self.scale))
        self.desired_w,self.desired_h=self.w,self.h
        self.open = False               # wanted state (the animation may still be running)
        self.shown = False              # the window is mapped
        self.above = True               # opened above the panel (panel in the lower half of the screen)
        self._anim = None               # (start, duration, direction)
        self._anim_job = None
        self._rendered = -1
        self._previous_fg = 0
        self._send_photo = {}

        win = self.win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.attributes("-alpha", 0.0)
        win.configure(bg=BG)
        self._build()
        win.bind("<Escape>", lambda _e: self.hide())

    # ------------------------------------------------------------------ layout
    def px(self, v: float) -> int:
        return int(round(v * self.scale))

    def _build(self):
        px = self.px
        win = self.win
        sans = ("Segoe UI Variable Text", 10)
        try:
            import tkinter.font as tkfont
            if "Segoe UI Variable Text" not in tkfont.families(win):
                sans = ("Segoe UI", 10)
        except Exception:
            sans = ("Segoe UI", 10)
        self.f_body = sans
        self.f_name = (sans[0], 9, "bold")
        self.f_small = (sans[0], 9)

        # bottom: the input field (a rounded box drawn on a canvas, like the second-brain composer)
        self.bar = tk.Canvas(win, bg=BG, highlightthickness=0, height=px(54))
        self.bar.pack(side="bottom", fill="x")
        self.entry = tk.Entry(self.bar, bg=SURFACE, fg=TEXT, insertbackground=PIXIE, insertwidth=max(2, px(2)),
                              relief="flat", bd=0, highlightthickness=0, font=self.f_body,
                              selectbackground="#5856d6", selectforeground="#ffffff")
        self.entry_win = self.bar.create_window(0, 0, anchor="w", window=self.entry)
        self.placeholder = tk.Label(self.bar, text=_t("chat_placeholder"), bg=SURFACE, fg=TEXT_FAINT,
                                    font=self.f_body, bd=0, padx=0, pady=0, cursor="xterm", anchor="w")
        self.placeholder_win = self.bar.create_window(0, 0, anchor="w", window=self.placeholder)
        self.placeholder.bind("<Button-1>", lambda _e: self.entry.focus_set())
        self.bar.bind("<Configure>", lambda _e: self._draw_bar())
        self.bar.tag_bind("send", "<Button-1>", lambda _e: self._send())
        self.bar.tag_bind("send", "<Enter>", lambda _e: self.bar.configure(cursor="hand2"))
        self.bar.tag_bind("send", "<Leave>", lambda _e: self.bar.configure(cursor=""))
        self.entry.bind("<Return>", lambda _e: self._send())
        self.entry.bind("<KP_Enter>", lambda _e: self._send())
        self.entry.bind("<KeyRelease>", lambda _e: self._draw_bar(), "+")
        self.entry.bind("<FocusIn>", lambda _e: self._draw_bar(), "+")
        self.entry.bind("<FocusOut>", lambda _e: self._draw_bar(), "+")
        self.entry.bind("<Control-KeyPress>", self._on_ctrl, "+")

        # top: the conversation
        body = tk.Frame(win, bg=BG)
        body.pack(side="top", fill="both", expand=True)
        self.text = tk.Text(body, bg=BG, fg=TEXT, relief="flat", bd=0, highlightthickness=0, wrap="word",
                            font=self.f_body, cursor="arrow", padx=px(16), pady=px(12), spacing1=px(1),
                            spacing3=px(5), selectbackground="#5856d6", selectforeground="#ffffff",
                            insertwidth=0, height=1)
        self.text.pack(fill="both", expand=True)
        self.text.bind("<Key>", self._readonly)
        self.text.bind("<MouseWheel>", self._wheel)
        t = self.text
        t.tag_configure("name_user", foreground=USER, font=self.f_name)
        t.tag_configure("name_pixie", foreground=PIXIE, font=self.f_name)
        t.tag_configure("name_system", foreground=SYSTEM, font=self.f_name)
        t.tag_configure("user", foreground=_blend(USER, TEXT, 0.35), lmargin1=0, lmargin2=0)
        t.tag_configure("pixie", foreground=_blend(PIXIE, TEXT, 0.45), lmargin1=0, lmargin2=0)
        t.tag_configure("system", foreground=TEXT_DIM, font=self.f_small)
        t.tag_configure("live", foreground=TEXT_FAINT)
        t.tag_configure("empty", foreground=TEXT_FAINT, justify="center", spacing1=px(54))

        # the ✕ in the top-right corner (the only control besides the field)
        self.close_lbl = tk.Label(win, text="✕", bg=BG, fg=TEXT_FAINT, font=(sans[0], 9), cursor="hand2",
                                  padx=px(6), pady=px(2))
        self.close_lbl.place(relx=1.0, x=-px(8), y=px(6), anchor="ne")
        self.close_lbl.bind("<Enter>", lambda _e: self.close_lbl.configure(fg=TEXT))
        self.close_lbl.bind("<Leave>", lambda _e: self.close_lbl.configure(fg=TEXT_FAINT))
        self.close_lbl.bind("<Button-1>", lambda _e: self.hide())

    def _draw_bar(self):
        c = self.bar
        px = self.px
        c.delete("bg")
        c.delete("send")
        width = max(px(120), c.winfo_width())
        x0, x1, y0, y1 = px(10), width - px(10), px(6), px(46)
        try:
            focus = self.win.focus_get() is self.entry
        except (tk.TclError, KeyError):
            focus = False
        edge = "#4a4a54" if focus else SURFACE_EDGE
        photo = self._photo(("box", x1 - x0, y1 - y0, edge),
                            lambda: _box(x1 - x0, y1 - y0, (y1 - y0) // 2, SURFACE, edge, BG, max(1, px(1))))
        if photo is not None:
            c.create_image(x0, y0, image=photo, anchor="nw", tags="bg")
        else:
            c.create_rectangle(x0, y0, x1, y1, fill=SURFACE, outline=edge, tags="bg")
        c.tag_lower("bg")
        cy = (y0 + y1) // 2
        d = px(28)
        bx = x1 - px(6) - d // 2
        tx = x0 + px(16)
        c.coords(self.entry_win, tx, cy)
        c.itemconfigure(self.entry_win, width=max(px(40), bx - d // 2 - px(8) - tx))
        c.coords(self.placeholder_win, tx + px(3), cy)
        empty = not self.entry.get()
        c.itemconfigure(self.placeholder_win, state="normal" if empty else "hidden")
        active = not empty
        send = self._photo(("send", d, active), lambda: _send_image(d, active, SURFACE))
        if send is not None:
            c.create_image(bx, cy, image=send, anchor="center", tags="send")
        else:
            r = d / 2
            c.create_oval(bx - r, cy - r, bx + r, cy + r, fill="#5856d6" if active else "#3a3a40", outline="",
                          tags="send")

    def _photo(self, key, make):
        photo = self._send_photo.get(key)
        if photo is None:
            try:
                from PIL import ImageTk
                photo = ImageTk.PhotoImage(make(), master=self.win)
            except Exception as exc:
                logger.debug("chat image: %s", exc)
                return None
            if len(self._send_photo) > 40:
                self._send_photo.clear()
            self._send_photo[key] = photo
        return photo

    # ------------------------------------------------------------------ input
    def _send(self):
        text = self.entry.get()
        if submit(text):
            self.entry.delete(0, "end")
            self._draw_bar()
            self.refresh(force=True)
        return "break"

    def _on_ctrl(self, e):
        # By the physical key, so Ctrl+V/C/X/A also work in the Cyrillic layout.
        code = int(getattr(e, "keycode", 0) or 0)
        action = {86: "<<Paste>>", 67: "<<Copy>>", 88: "<<Cut>>"}.get(code)
        if action:
            self.entry.event_generate(action)
            self.win.after_idle(self._draw_bar)
            return "break"
        if code == 65:
            self.entry.select_range(0, "end")
            self.entry.icursor("end")
            return "break"
        return None

    @staticmethod
    def _readonly(e):
        if e.state & 0x4 and int(getattr(e, "keycode", 0) or 0) in (67, 65):
            return None             # copy / select all are fine
        return "break"

    def _wheel(self, e):
        self.text.yview_scroll(int(-e.delta / 40) or (-1 if e.delta > 0 else 1), "units")
        return "break"

    # ------------------------------------------------------------------ content
    def refresh(self, force: bool = False):
        version, messages = snapshot()
        if version == self._rendered and not force:
            return
        self._rendered = version
        t = self.text
        at_bottom = t.yview()[1] > 0.98
        t.configure(state="normal")
        t.delete("1.0", "end")
        if not messages:
            t.insert("end", _t("chat_empty"), "empty")
        names = {"user": _t("chat_you"), "pixie": self.pill_name(), "system": "Pixie"}
        self._indent(names)
        for i, msg in enumerate(messages):
            who = msg["who"] if msg["who"] in names else "system"
            if i:
                t.insert("end", "\n")
            t.insert("end", names[who] + "\t", ("name_" + who, "msg"))
            t.insert("end", display_text(msg["text"]), (who, "msg"))
            if msg["open"]:
                t.insert("end", " …", "live")
        if at_bottom or force:
            t.see("end")

    def _indent(self, names: dict) -> None:
        """A hanging indent: the text column starts after the widest name, wrapped lines stay under the text."""
        try:
            import tkinter.font as tkfont
            font = tkfont.Font(root=self.win, font=self.f_name)
            width = max(font.measure(n) for n in names.values()) + self.px(12)
        except Exception:
            width = self.px(56)
        width = min(width, self.px(120))
        if width != getattr(self, "_indent_w", None):
            self._indent_w = width
            self.text.tag_configure("msg", tabs=(width,), lmargin1=0, lmargin2=width, spacing1=self.px(5))

    @staticmethod
    def pill_name() -> str:
        try:
            from config_loader import load_config
            name = str(load_config().get("assistant_name") or "Pixie").strip()
            return name[:24] or "Pixie"
        except Exception:
            return "Pixie"

    # ------------------------------------------------------------------ placement
    def _target(self):
        """Use the same monitor-aware geometry as the island and progress strip."""
        from pill_files import layout,work_area
        box=layout(self.pill,island_size=(0,0),include_strip=False,chat_size=(self.desired_w,self.desired_h)).get("chat")
        if box is None:
            # Extremely small work area: fit the window inside it.
            left,top,right,bottom=work_area(self.pill)
            self.w=min(self.desired_w,right-left)
            self.h=min(self.desired_h,bottom-top)
            self.above=False
            return left,top
        x,y,self.w,self.h=box
        self.above=y<self.root.winfo_rooty()
        return x,y

    def occupied(self) -> int:
        """How far the island must step aside (px), 0 when the chat is closed."""
        return self.h + self.px(GAP) if (self.open or self.shown) else 0

    def follow(self):
        """Called by the panel's tick: keep next to the panel (it may have been dragged)."""
        if self.shown and self._anim is None:
            x, y = self._target()
            if (x, y, self.w, self.h) != (self.win.winfo_x(), self.win.winfo_y(), self.win.winfo_width(), self.win.winfo_height()):
                self.win.geometry(f"{self.w}x{self.h}+{x}+{y}")
        if self.shown:
            self.refresh()

    # ------------------------------------------------------------------ show / hide
    def visible(self) -> bool:
        return self.open

    def toggle(self):
        if self.open:
            self.hide()
        else:
            self.show()

    def show(self):
        if self.open:
            self.entry.focus_set()
            return
        self.open = True
        try:
            self._previous_fg = ctypes.windll.user32.GetForegroundWindow()
        except Exception:
            self._previous_fg = 0
        x, y = self._target()
        off = min(self.px(SLIDE),self.px(GAP)//2) * (1 if self.above else -1)
        self.win.geometry(f"{self.w}x{self.h}+{x}+{y + off}")
        if not self.shown:
            self.win.attributes("-alpha", 0.0)
            self.win.deiconify()
            _round(self.win)
            self.shown = True
        self.win.attributes("-topmost", True)
        self.win.lift()
        self.refresh(force=True)
        self._draw_bar()
        try:
            self.win.focus_force()
            self.entry.focus_set()
        except tk.TclError:
            pass
        self._start_anim(+1)

    def hide(self):
        if not self.open:
            return
        self.open = False
        self._start_anim(-1)
        # Typing went to this window: give the keyboard back to where the user was (UE, an IDE…).
        try:
            prev = self._previous_fg
            user32 = ctypes.windll.user32
            if prev and user32.IsWindow(prev):
                user32.SetForegroundWindow(prev)
        except Exception:
            pass
        return "break"

    def _start_anim(self, direction: int):
        if self._anim_job is not None:
            try:
                self.win.after_cancel(self._anim_job)
            except Exception:
                pass
        # Continue from the current alpha, so a quick re-click reverses smoothly instead of jumping.
        try:
            alpha = float(self.win.attributes("-alpha"))
        except Exception:
            alpha = 0.0
        duration = ANIM_IN_MS if direction > 0 else ANIM_OUT_MS
        done = alpha / ALPHA
        progress = done if direction > 0 else 1 - done
        self._anim = (time.monotonic() - progress * duration / 1000.0, duration, direction)
        self._anim_step()

    def _anim_step(self):
        self._anim_job = None
        if self._anim is None:
            return
        start, duration, direction = self._anim
        t = (time.monotonic() - start) / (duration / 1000.0)
        k = _ease_out(t)
        level = k if direction > 0 else 1 - k
        x, y = self._target()
        off = min(self.px(SLIDE),self.px(GAP)//2) * (1 if self.above else -1)
        try:
            self.win.attributes("-alpha", round(ALPHA * level, 3))
            self.win.geometry(f"{self.w}x{self.h}+{x}+{int(round(y + off * (1 - level)))}")
        except tk.TclError:
            return
        if t >= 1:
            self._anim = None
            if direction < 0:
                self.win.withdraw()
                self.shown = False
            return
        self._anim_job = self.win.after(12, self._anim_step)

    def destroy(self):
        try:
            self.win.destroy()
        except Exception:
            pass


# ---------------------------------------------------------------------------------------- drawing helpers
def _rgb(color: str) -> tuple:
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


def _blend(c1: str, c2: str, t: float) -> str:
    a, b = _rgb(c1), _rgb(c2)
    return "#%02x%02x%02x" % tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _box(w: int, h: int, r: int, fill: str, outline: str, bg: str, line: int = 1):
    from PIL import Image, ImageDraw
    k = 3
    img = Image.new("RGB", (w * k, h * k), _rgb(bg))
    ImageDraw.Draw(img).rounded_rectangle((0, 0, w * k - 1, h * k - 1), radius=r * k, fill=_rgb(fill),
                                          outline=_rgb(outline), width=max(1, line * k))
    return img.resize((w, h), Image.LANCZOS)


def _send_image(d: int, active: bool, bg: str):
    try:
        import brain_console
        return brain_console.send_image(d, active, bg)
    except Exception:
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (d, d), _rgb(bg))
        ImageDraw.Draw(img).ellipse((0, 0, d - 1, d - 1), fill=_rgb("#5856d6" if active else "#3a3a40"))
        return img


# ---------------------------------------------------------------------------------------- dev preview
def demo(root: tk.Misc, lang: str = "en"):
    """A standalone preview with a fake panel (used for screenshots; not called by Pixie)."""

    class _FakePill:
        def __init__(self, r):
            self.root = r
            self.scale = max(1.0, ctypes.windll.user32.GetDpiForSystem() / 96.0)
            self.w, self.h = int(352 * self.scale), int(52 * self.scale)

        def _virtual_screen(self):
            gm = ctypes.windll.user32.GetSystemMetrics
            return gm(76), gm(77), gm(78), gm(79)

    root.geometry("+%d+%d" % (root.winfo_screenwidth() // 2 - 176, root.winfo_screenheight() - 160))
    pill = _FakePill(root)
    for who, text in (("user", "Привет! Поставь в центр уровня куб и сделай его красным."),
                      ("pixie", "Готово — куб стоит в центре уровня, материал красный."),
                      ("user", "А теперь добавь свет над ним"),
                      ("pixie", "Добавила точечный свет на высоте трёх метров над кубом.")):
        _stream(who, text)
        end_turn()
    note_user("и включи симуляцию")
    panel = ChatPanel(pill, lang)
    panel.show()
    return panel
