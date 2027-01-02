"""control_pill.py: Pixie's compact floating panel (a "pill" on top of all windows).

    ( ● )  ( 🎤 ) ( ✦• ) ( ⌨ )  🔈 ━━━━━━●──────  80%

  * the dot on the left is the state: green pulsing with the voice (listening), purple (speaking),
    red (microphone off), gray (connecting). The panel is dragged by it and by empty areas;
    the position is remembered;
  * the microphone button mutes/unmutes (the Ctrl+Alt+M hotkey and saying
    "turn off the microphone" do the same);
  * the sparkle button opens the second-brain window (brain_console.py, also Ctrl+Alt+B); its small lamp is
    the heavy model's state: grey (not connected), green (ready), violet pulsing (working), amber (queued),
    red (the last task failed);
  * the keyboard button opens the chat with Pixie (pixie_chat.py): a small translucent window next to the panel
    with an input line and the whole conversation, typed and spoken;
  * the speaker quickly mutes/restores Pixie's voice; the slider and the mouse wheel set the volume;
  * right click opens a menu: undo Pixie's last action, history, hotkeys, hide the panel
    (bring it back with Ctrl+Alt+P), reset the position;
  * the "island" (Island) pops up above the panel, Dynamic Island style: what Pixie is doing in Unreal right
    now, what she has just changed, and an "Undo" button (same as Ctrl+Alt+Z or saying "undo").
    Clicking the status dot opens the history of recent actions.

The window does not take focus (WS_EX_NOACTIVATE): clicking the panel does not steal input from UE, where Pixie
may be typing. Drawing uses Pillow with supersampling, so the edges are smooth, without Tk's "staircase".
Runs in its own thread inside the agent process; any error here does not touch the voice loop.
"""

from __future__ import annotations

import ctypes
import logging
import math
import os
import threading
import time
import tkinter as tk

from PIL import Image, ImageDraw, ImageFont, ImageTk

import audio_control
import hotkeys
from action_journal import journal
from config_loader import load_config, update_config

logger = logging.getLogger("pixie")

# ---- geometry (logical pixels, multiplied by the DPI scale) ----
import pill_files, pixie_files
PW, PH = 392, 52
ORB = (68, 26)
MIC = (110, 26, 17)          # x, y, button radius
BRAIN = (150, 26, 17)       # the second-brain button
KEYS = (190, 26, 17)        # the chat with Pixie (keyboard)
SPK = (232, 26)
SL_X0, SL_X1, SL_Y = 250, 330, 26
PCT_RIGHT = 374
SS = 3                      # supersampling

# ---- palette (dark macOS-style HUD) ----
BG = (28, 28, 31)
BORDER = (66, 66, 72)
MATTE = (44, 44, 48)        # background for the anti-aliased edge on the transparent key
KEY = (1, 2, 3)             # transparency key color (never appears in the drawing)
KEY_HEX = "#010203"
BTN = (54, 54, 59)
BTN_HOVER = (72, 72, 78)
RED = (255, 69, 58)
GREEN = (48, 209, 88)
VIOLET = (167, 139, 250)
GREY = (142, 142, 147)
AMBER = (255, 179, 64)
LAMP = {"working": VIOLET, "queued": AMBER, "failed": RED, "ready": GREEN, "off": (110, 110, 116)}
ICON = (235, 235, 240)
ICON_DIM = (190, 190, 196)
TRACK = (72, 72, 78)
TEXT_DIM = (160, 160, 166)

_FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")


def _mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _font(size_px: int):
    for name in ("seguisb.ttf", "segoeui.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(os.path.join(_FONT_DIR, name), size_px)
        except Exception:
            continue
    return ImageFont.load_default()


def _round_corners(win: tk.Misc) -> None:
    """Rounded corners for pop-up windows (Windows 11 DWM; unchanged on Windows 10)."""
    try:
        win.update_idletasks()
        hwnd = int(win.wm_frame(), 16) or ctypes.windll.user32.GetParent(win.winfo_id())
        pref = ctypes.c_int(2)  # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
    except Exception:
        pass


def _t(key: str, **kw) -> str:
    try:
        from localization import _ as _loc
        return _loc(key, _LANG, **kw)
    except Exception:
        return key


_LANG = "en"


def _is_our_window(hwnd) -> bool:
    if not hwnd:
        return False
    pid = ctypes.c_ulong()
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value == os.getpid()


def _restore_foreground(previous) -> None:
    """If showing the panel window made Pixie's window active, returns focus to the previous window.
    Compared by process: what becomes active is not the panel window itself but Tk's service window ("tk")."""
    try:
        user32 = ctypes.windll.user32
        if previous and not _is_our_window(previous) and _is_our_window(user32.GetForegroundWindow()):
            user32.SetForegroundWindow(previous)
    except Exception as exc:
        logger.debug("restore foreground: %s", exc)


class Pill:
    def __init__(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.overrideredirect(True)
        self.root.configure(bg=KEY_HEX)
        self.root.attributes("-topmost", True)
        self.root.attributes("-transparentcolor", KEY_HEX)
        self.root.attributes("-alpha", 0.97)
        self.scale = self._dpi_scale()
        self.w, self.h = int(round(PW * self.scale)), int(round(PH * self.scale))
        self.font = _font(int(12.5 * self.scale * SS))

        self.label = tk.Label(self.root, bd=0, highlightthickness=0, bg=KEY_HEX, cursor="arrow")
        self.label.pack()
        self.photo = None
        self.hover = None           # "mic" | "spk" | "slider" | None
        self.press = None           # what is pressed: "mic" | "spk" | "slider" | "drag"
        self.drag_frac = None       # exact position of the volume knob while dragging
        self.drag_off = (0, 0)
        self.last_key = None
        self.last_topmost = 0.0
        self.shown = False
        self.hwnd = 0
        self.press_xy = (0, 0)
        self.island = Island(self)
        self.console = None         # brain_console.BrainConsole, created on first use
        self.chat = None            # pixie_chat.ChatPanel, created on first use
        self.lamp = "off"

        lbl = self.label
        lbl.bind("<ButtonPress-1>", self._on_press)
        lbl.bind("<B1-Motion>", self._on_drag)
        lbl.bind("<ButtonRelease-1>", self._on_release)
        lbl.bind("<Motion>", self._on_motion)
        lbl.bind("<Leave>", lambda _e: self._set_hover(None))
        lbl.bind("<MouseWheel>", self._on_wheel)
        lbl.bind("<ButtonPress-3>", self._on_menu)

        self._place(load_config().get("panel_pos"))
        self._tick()

    # ------------------------------------------------------------------ window
    def _dpi_scale(self) -> float:
        try:
            return max(1.0, ctypes.windll.user32.GetDpiForSystem() / 96.0)
        except Exception:
            return max(1.0, self.root.winfo_fpixels("1i") / 96.0)

    def _virtual_screen(self):
        gm = ctypes.windll.user32.GetSystemMetrics
        return gm(76), gm(77), gm(78), gm(79)   # x, y, w, h of all monitors

    def _place(self, pos):
        vx, vy, vw, vh = self._virtual_screen()
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            x, y = int(pos[0]), int(pos[1])
        else:
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            x, y = (sw - self.w) // 2, sh - self.h - int(96 * self.scale)
        # The monitor may have been disconnected: bring the panel back into the visible area.
        x = max(vx, min(x, vx + vw - self.w))
        y = max(vy, min(y, vy + vh - self.h))
        self.root.geometry(f"{self.w}x{self.h}+{x}+{y}")

    def _apply_no_activate(self):
        try:
            user32 = ctypes.windll.user32
            self.root.update_idletasks()
            hwnd = int(self.root.wm_frame(), 16) or user32.GetParent(self.root.winfo_id())
            self.hwnd = hwnd
            pill_files.install_drop(self)
            GWL_EXSTYLE = -20
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            style |= 0x08000000 | 0x00000080      # WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
            style &= ~0x00040000                   # no WS_EX_APPWINDOW: no taskbar button
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        except Exception as exc:
            logger.debug("NOACTIVATE: %s", exc)

    # ------------------------------------------------------------------ loop
    def _tick(self):
        try:
            st = audio_control.snapshot()
            want = st["panel_visible"]
            if want and not self.shown:
                user32 = ctypes.windll.user32
                previous = user32.GetForegroundWindow()
                self._apply_no_activate()
                self.root.deiconify()
                self._apply_no_activate()
                # When showing, Tk activates one of its own windows: give focus back to where it was (UE etc.).
                _restore_foreground(previous)
                self.root.attributes("-topmost", True)
                self.shown = True
            elif not want and self.shown:
                self.root.withdraw()
                self.shown = False
                if self.chat is not None:
                    self.chat.hide()
            if self.shown:
                now = time.monotonic()
                if now - self.last_topmost > 2.0:   # UE in fullscreen likes to cover it
                    self.root.attributes("-topmost", True)
                    self.last_topmost = now
                self._redraw(st, now)
            if self.chat is not None:
                self.chat.follow()
            self.island.update(self.shown)
            if getattr(self,"ticks",0)%3 == 0:
                import asset_preview
                asset_preview.tick(self,_LANG)
                pill_files.follow(self,_LANG)
                pill_files.progress(self,_LANG)
            else:
                pill_files.follow_strip(self)
            for _request in self._brain_requests():
                if _request == "toggle":
                    self.toggle_console()
                elif isinstance(_request, tuple) and _request[0] == "approval":
                    import brain_approvals, brain_console
                    _, job_id, run_number, request_id = _request
                    if any((r.id,r.job_id,r.run_number)==(request_id,job_id,run_number)
                           for r in brain_approvals.pending()):
                        if self.console is None:
                            self.console = brain_console.BrainConsole(self.root, _LANG)
                        self.console.show_permission(job_id)
            self.ticks = getattr(self, "ticks", 0) + 1
            if self.ticks % 10 == 0 and self._brain_file_request():
                self.show_console()
        except Exception as exc:
            logger.debug("pill tick: %s", exc)
        self.root.after(50, self._tick)

    @staticmethod
    def _brain_requests():
        try:
            import brain_console
            return brain_console.take_requests()
        except Exception:
            return []

    @staticmethod
    def _brain_file_request() -> bool:
        try:
            import brain_console
            return brain_console.take_file_request()
        except Exception:
            return False

    def show_console(self):
        if self.console is None or not self.console.visible():
            self.toggle_console()
        else:
            self.console.show()

    def toggle_console(self):
        """Shows/hides the second-brain window (the button, the hotkey, the menu)."""
        try:
            if self.console is None:
                import brain_console
                self.console = brain_console.BrainConsole(self.root, _LANG)
                self.console.show()
            else:
                self.console.toggle()
        except Exception as exc:
            logger.warning("Second brain window: %s", exc)

    def toggle_chat(self):
        """Shows/hides the chat with Pixie (the keyboard button, the menu)."""
        try:
            if self.chat is None:
                import pixie_chat
                self.chat = pixie_chat.ChatPanel(self, _LANG)
            self.chat.toggle()
            self.last_key = None
        except Exception as exc:
            logger.warning("Chat window: %s", exc)

    def _chat_open(self) -> bool:
        return self.chat is not None and self.chat.visible()

    def _lamp_state(self) -> str:
        try:
            import brain_console
            return brain_console.lamp_state()
        except Exception:
            return "off"

    def _mode(self, st, now):
        if not st["connected"]:
            return "offline"
        if st["mic_muted"]:
            return "muted"
        if now < st.get("speaking_until", 0.0):
            return "speaking"
        return "listening"

    def _redraw(self, st, now):
        mode = self._mode(st, now)
        if mode == "speaking":
            anim = int(now * 10) % 20
        elif mode == "listening":
            anim = int(st["mic_level"] * 8)
        else:
            anim = 0
        self.lamp = self._lamp_state()
        lamp_anim = int(now * 8) % 16 if self.lamp == "working" else 0
        key = (mode, anim, st["volume"], st["output_muted"], self.hover, self.press, self.drag_frac,
               self.lamp, lamp_anim, self._chat_open(), len(pixie_files.pending()))
        if key == self.last_key:
            return
        self.last_key = key
        img = self._render(st, mode, now)
        self.photo = ImageTk.PhotoImage(img, master=self.root)
        self.label.configure(image=self.photo)

    # ------------------------------------------------------------------ drawing
    def _render(self, st, mode, now) -> Image.Image:
        s = self.scale * SS
        W, H = self.w * SS, self.h * SS
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)

        def u(v):
            return v * s

        def circle(cx, cy, r, fill):
            d.ellipse([u(cx - r), u(cy - r), u(cx + r), u(cy + r)], fill=fill)

        def line(x0, y0, x1, y1, w, fill):
            d.line([u(x0), u(y0), u(x1), u(y1)], fill=fill, width=max(1, int(round(u(w)))))
            for x, y in ((x0, y0), (x1, y1)):          # rounded ends
                circle(x, y, w / 2, fill)

        d.rounded_rectangle([u(46), 0, W - 1, H - 1], radius=H / 2, fill=BG + (255,),
                            outline=BORDER + (255,), width=max(1, int(round(s))))

        # --- status dot ---
        ox, oy = ORB
        color = {"offline": GREY, "muted": RED, "speaking": VIOLET, "listening": GREEN}[mode]
        if mode == "listening":
            glow = 7.5 + 5.0 * st["mic_level"]
        elif mode == "speaking":
            glow = 8.0 + 3.0 * (0.5 + 0.5 * math.sin(now * 2 * math.pi * 1.2))
        else:
            glow = 7.5
        circle(ox, oy, glow, _mix(BG, color, 0.22))
        circle(ox, oy, 5.0, color)

        # --- microphone button ---
        mx, my, mr = MIC
        muted = st["mic_muted"]
        fill = RED if muted else (BTN_HOVER if self.hover == "mic" else BTN)
        if self.press == "mic":
            fill = _mix(fill, (0, 0, 0), 0.15)
        circle(mx, my, mr, fill)
        d.rounded_rectangle([u(mx - 3.2), u(my - 9), u(mx + 3.2), u(my + 2.2)], radius=u(3.2), fill=ICON)
        d.arc([u(mx - 6.4), u(my - 7.5), u(mx + 6.4), u(my + 5.0)], start=0, end=180,
              fill=ICON, width=max(1, int(round(u(1.7)))))
        line(mx, my + 5.0, mx, my + 8.2, 1.7, ICON)
        line(mx - 3.6, my + 8.6, mx + 3.6, my + 8.6, 1.7, ICON)
        if muted:
            line(mx - 7.5, my - 8.5, mx + 7.5, my + 8.5, 4.2, fill)
            line(mx - 7.5, my - 8.5, mx + 7.5, my + 8.5, 1.8, ICON)

        # --- second brain: a sparkle button with its status lamp ---
        bx, by, br = BRAIN
        fill = BTN_HOVER if self.hover == "brain" else BTN
        if self.press == "brain":
            fill = _mix(fill, (0, 0, 0), 0.15)
        circle(bx, by, br, fill)
        for side in (-1,1):
            points=[(0,-6),(2,-8),(5,-7),(6,-4),(8,-3),(9,0),(8,3),(6,4),(6,6),(4,8),(2,8),(0,6),(0,-6)]
            d.line([(u(bx+side*x),u(by+y)) for x,y in points],fill=ICON,width=max(1,round(u(1.45))),joint="curve")
            line(bx+side*6,by-4,bx+side*4,by-2,1.4,ICON)
            line(bx+side*6,by+4,bx+side*4,by+2,1.4,ICON)
        points=[(-6,2),(2,-6),(5,-7),(8,-5),(8,-2),(-2,8),(-6,8),(-9,5),(-9,1),(1,-9)]
        d.line([(u(26+x),u(26+y)) for x,y in points],fill=ICON,width=round(u(1.6)),joint="curve")
        line(20,28,22,30,1.5,ICON)
        line(22,30,30,22,1.5,ICON)
        count=len(pixie_files.pending())
        if count:
            circle(38,15,7,VIOLET)
            d.text((u(38),u(15)),str(count),fill='white',font=self.font,anchor='mm')
        lx, ly = bx + 11.5, by - 11.5
        lamp = LAMP.get(self.lamp, LAMP["off"])
        if self.lamp == "working":
            circle(lx, ly, 6.5 + 1.6 * (0.5 + 0.5 * math.sin(now * 2 * math.pi * 1.1)), _mix(BG, lamp, 0.35))
        circle(lx, ly, 5.2, BG)
        circle(lx, ly, 3.6, lamp)

        # --- chat with Pixie: a keyboard button, tinted violet while the chat is open ---
        kx_, ky_, kr_ = KEYS
        fill = BTN_HOVER if self.hover == "keys" else BTN
        if self._chat_open():
            fill = _mix(fill, VIOLET, 0.38)
        if self.press == "keys":
            fill = _mix(fill, (0, 0, 0), 0.15)
        circle(kx_, ky_, kr_, fill)
        bw_, bh_ = 8.6, 6.0
        d.rounded_rectangle([u(kx_ - bw_), u(ky_ - bh_), u(kx_ + bw_), u(ky_ + bh_)], radius=u(2.2),
                            outline=ICON, width=max(1, int(round(u(1.5)))))
        for row, y_ in enumerate((ky_ - 2.4, ky_ + 0.4)):
            for col in range(4 if row == 0 else 3):
                x_ = kx_ - 4.5 + col * 3.0 + (1.5 if row else 0)
                d.rectangle([u(x_ - 0.75), u(y_ - 0.75), u(x_ + 0.75), u(y_ + 0.75)], fill=ICON)
        line(kx_ - 3.4, ky_ + 3.2, kx_ + 3.4, ky_ + 3.2, 1.4, ICON)

        # --- speaker ---
        sx, sy = SPK
        out_muted = st["output_muted"] or st["volume"] == 0
        ic = ICON if self.hover == "spk" else ICON_DIM
        d.polygon([(u(sx - 8), u(sy - 3)), (u(sx - 4.5), u(sy - 3)), (u(sx), u(sy - 7.5)),
                   (u(sx), u(sy + 7.5)), (u(sx - 4.5), u(sy + 3)), (u(sx - 8), u(sy + 3))], fill=ic)
        if out_muted:
            line(sx + 3.5, sy - 3.5, sx + 9.5, sy + 3.5, 1.6, ic)
            line(sx + 3.5, sy + 3.5, sx + 9.5, sy - 3.5, 1.6, ic)
        else:
            waves = 1 if st["volume"] < 50 else 2
            for i, r in enumerate((4.5, 8.5)[:waves]):
                d.arc([u(sx - r + 1), u(sy - r), u(sx + r + 1), u(sy + r)], start=-48, end=48,
                      fill=ic, width=max(1, int(round(u(1.6)))))

        # --- slider ---
        vol = st["volume"]
        # While dragging, the knob follows the cursor exactly (fractional position), not in 1 % steps.
        frac = self.drag_frac if (self.press == "slider" and self.drag_frac is not None) else vol / 100.0
        kx = SL_X0 + (SL_X1 - SL_X0) * frac
        d.rounded_rectangle([u(SL_X0), u(SL_Y - 2), u(SL_X1), u(SL_Y + 2)], radius=u(2), fill=TRACK)
        if kx > SL_X0 + 1:
            d.rounded_rectangle([u(SL_X0), u(SL_Y - 2), u(kx), u(SL_Y + 2)], radius=u(2),
                                fill=GREY if out_muted else ICON)
        kr = 8.0 if self.press == "slider" else (7.5 if self.hover == "slider" else 7.0)
        circle(kx, SL_Y + 0.6, kr + 0.8, (16, 16, 18))
        circle(kx, SL_Y, kr, (250, 250, 252))

        # --- percentage ---
        d.text((u(PCT_RIGHT), u(PH / 2)), f"{vol}%", font=self.font, fill=TEXT_DIM, anchor="rm")

        img = img.resize((self.w, self.h), Image.LANCZOS)
        alpha = img.getchannel("A")
        flat = Image.new("RGB", img.size, MATTE)
        flat.paste(img, mask=alpha)
        key = Image.new("RGB", img.size, KEY)
        return Image.composite(flat, key, alpha.point(lambda a: 255 if a >= 110 else 0))

    # ------------------------------------------------------------------ mouse
    def _hit(self, x, y):
        lx, ly = x / self.scale, y / self.scale
        if (lx-26)**2+(ly-26)**2 <= 19**2:
            return "clip"
        if (lx - ORB[0]) ** 2 + (ly - ORB[1]) ** 2 <= 14 ** 2:
            return "orb"
        mx, my, mr = MIC
        if (lx - mx) ** 2 + (ly - my) ** 2 <= (mr + 2) ** 2:
            return "mic"
        bx, by, br = BRAIN
        if (lx - bx) ** 2 + (ly - by) ** 2 <= (br + 2) ** 2:
            return "brain"
        kx, ky, kr = KEYS
        if (lx - kx) ** 2 + (ly - ky) ** 2 <= (kr + 2) ** 2:
            return "keys"
        if abs(lx - SPK[0] + 2) <= 12 and abs(ly - SPK[1]) <= 14:
            return "spk"
        if SL_X0 - 8 <= lx <= SL_X1 + 8 and abs(ly - SL_Y) <= 14:
            return "slider"
        return None

    def _set_hover(self, what):
        if what == "orb":
            what = None  # the dot is not highlighted: it is also the drag handle
        if what != self.hover:
            self.hover = what
            self.label.configure(cursor="hand2" if what else "arrow")

    def _slider_to(self, x):
        lx = x / self.scale
        frac = max(0.0, min(1.0, (lx - SL_X0) / float(SL_X1 - SL_X0)))
        self.drag_frac = frac
        audio_control.set_volume(round(frac * 100), persist=False)
        # Redraw right on mouse movement without waiting for the tick (50 ms): no jerks.
        self.last_key = None
        try:
            self._redraw(audio_control.snapshot(), time.monotonic())
        except Exception as exc:
            logger.debug("slider redraw: %s", exc)

    def _on_motion(self, e):
        if not self.press:
            self._set_hover(self._hit(e.x, e.y))

    def _on_press(self, e):
        what = self._hit(e.x, e.y)
        if what == "slider":
            self.press = "slider"
            self._slider_to(e.x)
        elif what in ("mic", "spk", "brain", "keys", "clip"):
            self.press = what
        else:
            # Status dot: a click opens the history, movement drags the panel.
            self.press = "orb" if what == "orb" else "drag"
            self.press_xy = (e.x_root, e.y_root)
            self.drag_off = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())

    def _on_drag(self, e):
        if self.press == "orb" and abs(e.x_root - self.press_xy[0]) + abs(e.y_root - self.press_xy[1]) > 4:
            self.press = "drag"
        if self.press == "slider":
            self._slider_to(e.x)
        elif self.press == "drag":
            self.root.geometry(f"+{e.x_root - self.drag_off[0]}+{e.y_root - self.drag_off[1]}")

    def _on_release(self, e):
        what, self.press = self.press, None
        if what == "slider":
            self.drag_frac = None
            self.last_key = None
            audio_control.save_volume()
        elif what == "drag":
            self._save_pos()
        elif what == "orb":
            self.island.toggle_history()
        elif what and self._hit(e.x, e.y) == what:
            if what == "mic":
                audio_control.toggle_mic()
            elif what == "clip":
                pill_files.picker(self, _LANG)
            elif what == "brain":
                self.toggle_console()
            elif what == "keys":
                self.toggle_chat()
            elif what == "spk":
                if audio_control.volume() == 0:
                    audio_control.set_volume(50)
                else:
                    audio_control.toggle_output_mute()
        self.last_key = None

    def _on_wheel(self, e):
        audio_control.change_volume(5 if e.delta > 0 else -5)

    def _save_pos(self):
        try:
            update_config(panel_pos=[self.root.winfo_x(), self.root.winfo_y()])
        except Exception:
            pass

    # ------------------------------------------------------------------ menu
    def _on_menu(self, e):
        keys = audio_control.hotkeys()
        st = audio_control.snapshot()
        m = tk.Menu(self.root, tearoff=0, bg="#2c2c2f", fg="#ebebf0", activebackground="#3a3a40",
                    activeforeground="#ffffff", bd=0, relief="flat", font=("Segoe UI", 10))
        m.add_command(label=_t("pill_mic_on" if st["mic_muted"] else "pill_mic_off")
                      + f"    {hotkeys.pretty(keys['mute'])}", command=audio_control.toggle_mic)
        m.add_command(label=_t("pill_undo_last", hotkey=hotkeys.pretty(keys["undo"])),
                      command=lambda: journal.request_undo("panel"),
                      state="normal" if journal.undo_group() and not journal.undo_busy else "disabled")
        m.add_command(label=_t("pill_history"), command=self.island.toggle_history)
        m.add_command(label=_t("pill_brain_open", hotkey=hotkeys.pretty(keys.get("brain", "ctrl+alt+b"))),
                      command=self.toggle_console)
        m.add_command(label=_t("pill_chat_open"), command=self.toggle_chat)
        m.add_separator()
        m.add_command(label=_t("pill_hotkey_mute", hotkey=hotkeys.pretty(keys["mute"])),
                      command=lambda: self._capture_hotkey("mic_mute_hotkey"))
        m.add_command(label=_t("pill_hotkey_ptt", hotkey=hotkeys.pretty(keys.get("ptt", audio_control.DEFAULT_PTT_HOTKEY))),
                      command=lambda: self._capture_hotkey("ptt_hotkey"))
        m.add_command(label=_t("pill_hotkey_panel", hotkey=hotkeys.pretty(keys["panel"])),
                      command=lambda: self._capture_hotkey("panel_hotkey"))
        m.add_command(label=_t("pill_hotkey_undo", hotkey=hotkeys.pretty(keys["undo"])),
                      command=lambda: self._capture_hotkey("undo_hotkey"))
        m.add_command(label=_t("pill_hotkey_brain", hotkey=hotkeys.pretty(keys.get("brain", "ctrl+alt+b"))),
                      command=lambda: self._capture_hotkey("brain_hotkey"))
        m.add_separator()
        m.add_command(label=_t("pill_reset_pos"), command=self._reset_pos)
        m.add_command(label=_t("pill_hide", hotkey=hotkeys.pretty(keys["panel"])), command=audio_control.toggle_panel)
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def _reset_pos(self):
        try:
            update_config(panel_pos=None)
        except Exception:
            pass
        self._place(None)

    def _capture_hotkey(self, config_key: str):
        """The "press a new shortcut" pop-up (Esc cancels)."""
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg="#2c2c2f")
        msg = tk.Label(win, text=_t("pill_press_keys"), bg="#2c2c2f", fg="#ebebf0",
                       font=("Segoe UI", 11), padx=22, pady=14, justify="center")
        msg.pack()
        _round_corners(win)
        win.update_idletasks()
        x = self.root.winfo_x() + (self.w - win.winfo_width()) // 2
        y = self.root.winfo_y() - win.winfo_height() - int(10 * self.scale)
        if y < 0:
            y = self.root.winfo_y() + self.h + int(10 * self.scale)
        win.geometry(f"+{x}+{y}")
        win.focus_force()
        win.grab_set()

        mod_syms = {"Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R", "Win_L", "Win_R",
                    "Meta_L", "Meta_R", "Super_L", "Super_R"}

        def close(_e=None):
            try:
                win.grab_release()
            finally:
                win.destroy()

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
            key = e.keysym.lower()
            if len(key) == 1 and key.isalnum():
                pass
            elif key.startswith("f") and key[1:].isdigit():
                pass
            else:
                # Cyrillic and other layouts: take the physical key by its VK code.
                vk = e.keycode
                if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
                    key = chr(vk).lower()
                elif 0x70 <= vk <= 0x87:
                    key = f"f{vk - 0x6F}"
                else:
                    key = {"space": "space", "pause": "pause", "insert": "insert", "home": "home",
                           "end": "end", "prior": "pageup", "next": "pagedown"}.get(key, "")
            combo = "+".join(parts + [key]) if key else ""
            if not combo or not hotkeys.parse(combo):
                msg.configure(text=_t("pill_bad_keys"))
                return "break"
            update_config(**{config_key: combo})
            hotkeys.reload()
            msg.configure(text=_t("pill_hotkey_saved", hotkey=hotkeys.pretty(combo)))
            win.after(1100, close)
            self.root.after(400, self._check_hotkeys)
            return "break"

        win.bind("<KeyPress>", on_key)
        win.bind("<FocusOut>", lambda _e: win.after(200, lambda: win.winfo_exists() and close()))

    def _check_hotkeys(self):
        problems = [p for p in hotkeys.status().values() if p]
        if problems:
            logger.warning("Hotkeys: %s", "; ".join(problems))
            tip = tk.Toplevel(self.root)
            tip.overrideredirect(True)
            tip.attributes("-topmost", True)
            tk.Label(tip, text=_t("pill_hotkey_busy"), bg="#3a1d1d", fg="#ffd7d4",
                     font=("Segoe UI", 10), padx=16, pady=10).pack()
            _round_corners(tip)
            tip.update_idletasks()
            tip.geometry(f"+{self.root.winfo_x()}+{max(0, self.root.winfo_y() - tip.winfo_height() - 10)}")
            tip.after(3500, tip.destroy)

    def run(self):
        self.root.mainloop()


# ======================================================================================
# The "island": status of Pixie's actions in Unreal + undo (Dynamic Island style)
# ======================================================================================
IW = PW - 46
IH = 40                     # compact mode
ROW_H = 24
HIST_HEAD = 34
CHIP_H = 26
SHOW_RECENT = 15.0          # how long "just done" + its Undo chip stay (6 s was too short to reach it, 5.8 live test)
SHOW_FLASH = 5.0            # how long to show the undo result
RUN_DELAY = 0.35            # short actions do not flash the island
HIST_IDLE_CLOSE = 15.0      # the history closes by itself if the mouse is not over it


def _entry_text(entry) -> str:
    cat = _t(entry.category)
    return f"{cat} · {entry.target}" if entry.target else cat


class Island:
    def __init__(self, pill: "Pill"):
        self.pill = pill
        self.scale = pill.scale
        self.win = tk.Toplevel(pill.root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.configure(bg=KEY_HEX)
        self.win.attributes("-topmost", True)
        self.win.attributes("-transparentcolor", KEY_HEX)
        self.win.attributes("-alpha", 0.97)
        self.label = tk.Label(self.win, bd=0, highlightthickness=0, bg=KEY_HEX, cursor="arrow")
        self.label.pack()
        self.font = _font(int(12.5 * self.scale * SS))
        self.font_small = _font(int(11.5 * self.scale * SS))
        self.photo = None
        self.shown = False
        self.hwnd = 0
        self.hover = False
        self.chip_hover = False
        self.chip_box = None          # (x0, y0, x1, y1) in logical pixels
        self.history_open = False
        self.history_touched = 0.0
        self.last_key = None
        self.size = (0, 0)
        self.fade = 0.0
        self.run_since = None
        self.label.bind("<Enter>", lambda _e: self._set_hover(True))
        self.label.bind("<Leave>", lambda _e: self._set_hover(False))
        self.label.bind("<Motion>", self._on_motion)
        self.label.bind("<ButtonRelease-1>", self._on_click)

    # ---------------------------------------------------------------- state
    def toggle_history(self):
        self.history_open = not self.history_open
        self.history_touched = time.time()
        self.last_key = None

    def _set_hover(self, value: bool):
        self.hover = value
        if value:
            self.history_touched = time.time()
        else:
            self.chip_hover = False
        self.last_key = None

    def _content(self, now: float):
        """What to show: (kind, data), or None to hide the island."""
        if self.history_open:
            if not self.hover and now - self.history_touched > HIST_IDLE_CLOSE:
                self.history_open = False
            else:
                return ("history", None)
        flash = journal.flash
        journal.check_project()
        newest = journal.last(1)
        newer_action = bool(newest) and newest[0].started > (flash[2] if flash else 0)
        if flash and (flash[0] == "busy" or (now - flash[2] < SHOW_FLASH and not newer_action)):
            return ("flash", flash)
        tool = journal.activity()
        if tool:
            self.run_since = self.run_since or now
            if now - self.run_since >= RUN_DELAY:
                return ("run", journal.running())
        else:
            self.run_since = None
        last = journal.last(1)
        if last and last[0].state in ("done", "failed") and (now - last[0].finished < SHOW_RECENT or self.hover):
            return ("recent", last[0])
        group = journal.undo_group()
        if group:
            return ("recent", group[0])
        return None

    def _can_undo(self) -> bool:
        return bool(journal.undo_group()) and not journal.undo_busy

    # ---------------------------------------------------------------- loop (called by Pill._tick)
    def update(self, pill_shown: bool):
        now = time.time()
        content = self._content(now) if pill_shown else None
        if content is None:
            if self.shown:
                self.win.withdraw()
                self.shown = False
                self.fade = 0.0
            return
        spin = int(now * 12) % 24 if content[0] in ("run",) or (content[0] == "flash" and content[1][0] == "busy") else 0
        key = (content[0], id(content[1]), journal.version, spin, self.chip_hover, self.history_open)
        if key != self.last_key:
            self.last_key = key
            img = self._render(content, now)
            self.photo = ImageTk.PhotoImage(img, master=self.win)
            self.label.configure(image=self.photo)
        if not self._position():
            if self.shown:
                self.win.withdraw()
                self.shown = False
                self.fade = 0.0
            return
        if not self.shown:
            user32 = ctypes.windll.user32
            previous = user32.GetForegroundWindow()
            self._apply_no_activate()
            self.win.deiconify()
            self._apply_no_activate()
            _restore_foreground(previous)
            self.shown = True
            self.fade = 0.35
        if self.fade < 0.97:
            self.fade = min(0.97, self.fade + 0.2)
            self.win.attributes("-alpha", self.fade)
        self.win.attributes("-topmost", True)

    def _apply_no_activate(self):
        try:
            user32 = ctypes.windll.user32
            self.win.update_idletasks()
            hwnd = int(self.win.wm_frame(), 16) or user32.GetParent(self.win.winfo_id())
            self.hwnd = hwnd
            style = user32.GetWindowLongW(hwnd, -20)
            style |= 0x08000000 | 0x00000080
            style &= ~0x00040000
            user32.SetWindowLongW(hwnd, -20, style)
        except Exception as exc:
            logger.debug("island NOACTIVATE: %s", exc)

    def _position(self):
        box=pill_files.layout(self.pill,island_size=self.size).get("island")
        if box is None:
            return False
        x,y,w,h=box
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        return True

    # ---------------------------------------------------------------- drawing
    def _render(self, content, now) -> Image.Image:
        kind, data = content
        rows = journal.last(5) if kind == "history" else []
        can_undo = self._can_undo()
        if kind == "history":
            lh = HIST_HEAD + ROW_H * max(1, len(rows)) + (CHIP_H + 14 if can_undo else 10)
        else:
            lh = IH
        self.size = (int(round(IW * self.scale)), int(round(lh * self.scale)))
        s = self.scale * SS
        W, H = self.size[0] * SS, self.size[1] * SS
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)

        def u(v):
            return v * s

        radius = H / 2 if kind != "history" else u(18)
        d.rounded_rectangle([0, 0, W - 1, H - 1], radius=radius, fill=BG + (255,),
                            outline=BORDER + (255,), width=max(1, int(round(s))))
        self.chip_box = None

        if kind == "history":
            d.text((u(18), u(HIST_HEAD / 2 + 2)), _t("pill_history"), font=self.font, fill=ICON, anchor="lm")
            if not rows:
                d.text((u(18), u(HIST_HEAD + ROW_H / 2)), _t("pill_no_actions"), font=self.font_small,
                       fill=TEXT_DIM, anchor="lm")
            for i, entry in enumerate(reversed(rows)):
                cy = HIST_HEAD + ROW_H * i + ROW_H / 2
                state = {"done": "done", "failed": "failed", "undone": "undone"}.get(entry.state, "run")
                self._icon(d, u, 24, cy, state, now, small=True)
                text = _entry_text(entry)
                if entry.state == "undone":
                    text += f" — {_t('pill_undone')}"
                elif entry.state == "failed":
                    text += f" — {_t('pill_failed')}"
                fill = TEXT_DIM if entry.state in ("undone", "failed") else ICON
                d.text((u(38), u(cy)), self._fit(text, IW - 38 - 16, self.font_small), font=self.font_small,
                       fill=fill, anchor="lm")
            if can_undo:
                self._chip(d, u, lh - CHIP_H / 2 - 9, _t("pill_undo"))
        else:
            cy = IH / 2
            extra = ""
            if kind == "run":
                icon, text = "run", (_entry_text(data) if data else _t("pill_working"))
            elif kind == "flash":
                fk = data[0]
                icon = {"busy": "busy", "ok": "undone", "error": "failed", "info": "done"}.get(fk, "done")
                if fk == "busy":
                    text = _t("pill_undoing")
                elif fk == "info":
                    text = data[1]   # background tasks (Claude), blocked actions
                elif fk == "ok":
                    undone = [e for e in journal.last(8) if e.state == "undone"]
                    text = _t("pill_undone").capitalize() + (": " + _entry_text(undone[-1]) if undone else "")
                else:
                    text = data[1]
            else:  # recent
                icon, text = data.state, _entry_text(data)
                if data.state == "failed":
                    text += f" — {_t('pill_failed')}"
                group = journal.undo_group()
                if len(group) > 1 and data in group:
                    extra = f"+{len(group) - 1}"
            self._icon(d, u, 22, cy, icon, now)
            right = IW - 16
            if kind == "recent" and can_undo and data.undoable and group and data is group[0]:
                x0 = self._chip(d, u, cy, _t("pill_undo"))
                right = x0 - 8
            if extra:  # "+2": how many more actions will be undone together with this one
                ew = self.font_small.getlength(extra) / (self.scale * SS)
                d.text((u(right), u(cy)), extra, font=self.font_small, fill=TEXT_DIM, anchor="rm")
                right -= ew + 6
            d.text((u(40), u(cy)), self._fit(text, right - 40, self.font), font=self.font, fill=ICON, anchor="lm")

        img = img.resize(self.size, Image.LANCZOS)
        alpha = img.getchannel("A")
        flat = Image.new("RGB", img.size, MATTE)
        flat.paste(img, mask=alpha)
        keyimg = Image.new("RGB", img.size, KEY)
        return Image.composite(flat, keyimg, alpha.point(lambda a: 255 if a >= 110 else 0))

    def _fit(self, text: str, max_w: float, font) -> str:
        limit = max_w * self.scale * SS
        if font.getlength(text) <= limit:
            return text
        while text and font.getlength(text + "…") > limit:
            text = text[:-1]
        return text + "…"

    def _chip(self, d, u, cy, text) -> float:
        tw = self.font_small.getlength(text) / (self.scale * SS)
        x1 = IW - 7
        x0 = x1 - tw - 24
        fill = (88, 86, 214) if self.chip_hover else (72, 70, 190)
        d.rounded_rectangle([u(x0), u(cy - CHIP_H / 2), u(x1), u(cy + CHIP_H / 2)], radius=u(CHIP_H / 2), fill=fill)
        d.text((u((x0 + x1) / 2), u(cy)), text, font=self.font_small, fill=(255, 255, 255), anchor="mm")
        self.chip_box = (x0, cy - CHIP_H / 2, x1, cy + CHIP_H / 2)
        return x0

    def _icon(self, d, u, cx, cy, kind, now, small=False):
        r = 6.5 if small else 8.0
        w = max(1, int(round(u(1.8))))

        def ln(x0, y0, x1, y1, col):
            d.line([u(x0), u(y0), u(x1), u(y1)], fill=col, width=w)

        if kind in ("run", "busy"):
            col = VIOLET if kind == "busy" else ICON
            a = (now * 360 * 1.1) % 360
            d.ellipse([u(cx - r), u(cy - r), u(cx + r), u(cy + r)], outline=_mix(BG, col, 0.25), width=w)
            d.arc([u(cx - r), u(cy - r), u(cx + r), u(cy + r)], start=a, end=a + 100, fill=col, width=w)
        elif kind == "done":
            d.ellipse([u(cx - r), u(cy - r), u(cx + r), u(cy + r)], fill=GREEN)
            ln(cx - r * 0.45, cy + r * 0.02, cx - r * 0.1, cy + r * 0.38, (255, 255, 255))
            ln(cx - r * 0.1, cy + r * 0.38, cx + r * 0.5, cy - r * 0.35, (255, 255, 255))
        elif kind == "failed":
            d.ellipse([u(cx - r), u(cy - r), u(cx + r), u(cy + r)], fill=RED)
            k = r * 0.38
            ln(cx - k, cy - k, cx + k, cy + k, (255, 255, 255))
            ln(cx - k, cy + k, cx + k, cy - k, (255, 255, 255))
        else:  # undone: a "back" arrow
            d.ellipse([u(cx - r), u(cy - r), u(cx + r), u(cy + r)], fill=(99, 99, 104))
            k = r * 0.48
            d.arc([u(cx - k), u(cy - k), u(cx + k), u(cy + k)], start=200, end=90, fill=(255, 255, 255), width=w)
            d.polygon([(u(cx - k - 2.2), u(cy - 1.0)), (u(cx - k + 2.2), u(cy - 1.0)), (u(cx - k), u(cy + 2.4))],
                      fill=(255, 255, 255))

    # ---------------------------------------------------------------- mouse
    def _in_chip(self, e) -> bool:
        if not self.chip_box:
            return False
        lx, ly = e.x / self.scale, e.y / self.scale
        x0, y0, x1, y1 = self.chip_box
        return x0 - 3 <= lx <= x1 + 3 and y0 - 3 <= ly <= y1 + 3

    def _on_motion(self, e):
        inside = self._in_chip(e)
        if inside != self.chip_hover:
            self.chip_hover = inside
            self.label.configure(cursor="hand2" if inside else "arrow")
            self.last_key = None
        self.history_touched = time.time()

    def _on_click(self, e):
        if self._in_chip(e):
            journal.request_undo("panel")
        elif self.history_open:
            self.history_open = False
        else:
            self.history_open = True
            self.history_touched = time.time()
        self.last_key = None


_thread: threading.Thread | None = None


def start(lang: str = "en") -> None:
    """Starts the panel in a separate thread (Tk lives only there)."""
    global _thread, _LANG
    _LANG = lang or "en"
    if _thread is not None and _thread.is_alive():
        return

    def _run():
        try:
            Pill().run()
        except Exception as exc:
            logger.warning("Control panel stopped: %s", exc)

    _thread = threading.Thread(target=_run, name="pixie-panel", daemon=True)
    _thread.start()
