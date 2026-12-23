"""ui_theme.py: shared palette and theme setup (light/dark) for Pixie's CTk windows.

Used by onboarding (onboarding.py) and the start dashboard (app_shell.py)
so both screens look like one modern minimalist product.
"""

from __future__ import annotations

import tkinter as tk

import customtkinter as ctk

# The window style mirrors the floating control panel (control_pill.py): a near-black HUD, hairline borders,
# capsule controls, one quiet indigo accent and a soft status dot. Rules of the system:
#   * surfaces, not boxes: content sits on rounded groups with a hairline edge, rows inside a group are split
#     by hairlines (like macOS settings), never by nested bordered cards;
#   * one primary action per screen (indigo capsule); everything else is a quiet secondary capsule or a link;
#   * text is short and muted; no emoji on buttons (clean_label strips the ones the translations carry).
RADIUS = 16                 # groups
PILL = 100                  # buttons/fields: CTk caps the radius at half the height itself -> a capsule
_UI = "Segoe UI"
_UI_SEMI = "Segoe UI Semibold"
FONT_HERO = (_UI_SEMI, 24)
FONT_TITLE = (_UI_SEMI, 21)
FONT_SUBTITLE = (_UI, 13)
FONT_LABEL = (_UI_SEMI, 12)
FONT_BODY = (_UI, 12)
FONT_SMALL = (_UI, 11)
FONT_CAPS = (_UI_SEMI, 10)
FONT_BUTTON = (_UI_SEMI, 12)

ACCENT = ("#5856d6", "#5e5ce6")          # indigo, like the "Undo" chip on the panel
ACCENT_HOVER = ("#4a48c4", "#6f6df0")
ACCENT_SOFT = ("#ebebfb", "#25244a")     # selected segment / soft badges
ACCENT_2 = ("#5856d6", "#a5a3ff")        # links
COLOR_SUCCESS = ("#1f9d45", "#30d158")
COLOR_WARNING = ("#c77700", "#ffb340")
COLOR_DANGER = ("#e0352b", "#ff453a")
COLOR_DANGER_HOVER = ("#c42b22", "#ff6259")
COLOR_ONLINE = "#30d158"
COLOR_OFFLINE = "#8e8e93"
COLOR_SPEAKING = "#a78bfa"


# (light, dark): color tuples for CTk that switch automatically
# when ctk.set_appearance_mode(...) is called, without rebuilding the window.
COLOR_BG = ("#f4f4f6", "#0e0e10")
COLOR_CARD = ("#ffffff", "#18181b")      # groups: the panel's body color
COLOR_TEXT = ("#1c1c1e", "#f2f2f5")
COLOR_TEXT_DIM = ("#6e6e73", "#8e8e96")
COLOR_TEXT_FAINT = ("#a1a1a6", "#5c5c64")
COLOR_BORDER = ("#e2e2e7", "#27272c")    # hairlines
COLOR_BORDER_STRONG = ("#d1d1d6", "#3a3a41")
COLOR_ENTRY = ("#f2f2f5", "#1f1f23")
COLOR_CONTROL = ("#ececf0", "#26262b")   # capsule buttons, like the panel's mic button
COLOR_CONTROL_HOVER = ("#e1e1e6", "#313137")
COLOR_HERO = ("#5856d6", "#1c1c1f")      # the big capsule on the home screen: indigo in light mode, the panel in dark
COLOR_HERO_TEXT_DIM = ("#e2e1ff", "#9a9aa2")
COLOR_HERO_BORDER = ("#5856d6", "#424248")


def clean_label(text: str) -> str:
    """Drops leading pictographs/emoji ("▶  Start", "💾 Save", "⚙  Settings") but keeps arrows and letters."""
    import unicodedata
    out = str(text or "")
    while out and (unicodedata.category(out[0]) in ("So", "Mn", "Cf", "Sk") or out[0] in " \u00a0"):
        out = out[1:]
    return out or str(text or "")


def _install_ctk_theme() -> None:
    """Panel palette for ALL CustomTkinter widgets (buttons, fields, lists, checkboxes…)."""
    ctk.set_default_color_theme("blue")
    t = ctk.ThemeManager.theme
    L = lambda pair: list(pair)  # noqa: E731
    t["CTk"]["fg_color"] = L(COLOR_BG)
    t["CTkToplevel"]["fg_color"] = L(COLOR_BG)
    t["CTkFrame"].update(corner_radius=0, border_width=0, fg_color=L(COLOR_CARD),
                         top_fg_color=L(COLOR_ENTRY), border_color=L(COLOR_BORDER))
    t["CTkButton"].update(corner_radius=PILL, border_width=0, fg_color=L(ACCENT), hover_color=L(ACCENT_HOVER),
                          border_color=L(COLOR_BORDER), text_color=["#ffffff", "#ffffff"],
                          text_color_disabled=["#a1a1a6", "#6e6e73"])
    t["CTkLabel"]["text_color"] = L(COLOR_TEXT)
    t["CTkEntry"].update(corner_radius=12, border_width=1, fg_color=L(COLOR_ENTRY), border_color=L(COLOR_BORDER),
                         text_color=L(COLOR_TEXT), placeholder_text_color=L(COLOR_TEXT_DIM))
    for name in ("CTkCheckBox", "CTkRadioButton"):
        t[name].update(fg_color=L(ACCENT), hover_color=L(ACCENT_HOVER), border_color=L(COLOR_BORDER),
                       text_color=L(COLOR_TEXT))
    t["CTkCheckBox"]["corner_radius"] = 6
    # No border: an invisible one made the track thinner than its own knob.
    t["CTkSwitch"].update(border_width=0, fg_color=L(COLOR_CONTROL), progress_color=L(ACCENT), button_color=["#ffffff", "#ebebf0"],
                          button_hover_color=["#ffffff", "#ffffff"], text_color=L(COLOR_TEXT))
    t["CTkProgressBar"].update(fg_color=L(COLOR_CONTROL), progress_color=L(ACCENT), border_color=L(COLOR_BORDER))
    t["CTkSlider"].update(fg_color=L(COLOR_CONTROL), progress_color=L(ACCENT), button_color=["#ffffff", "#ebebf0"],
                          button_hover_color=["#ffffff", "#ffffff"])
    t["CTkOptionMenu"].update(corner_radius=PILL, fg_color=L(COLOR_CONTROL), button_color=L(COLOR_CONTROL),
                              button_hover_color=L(COLOR_CONTROL_HOVER), text_color=L(COLOR_TEXT),
                              text_color_disabled=L(COLOR_TEXT_DIM))
    t["CTkComboBox"].update(corner_radius=PILL, fg_color=L(COLOR_ENTRY), border_color=L(COLOR_BORDER),
                            button_color=L(COLOR_CONTROL), button_hover_color=L(COLOR_CONTROL_HOVER),
                            text_color=L(COLOR_TEXT))
    t["CTkScrollbar"].update(fg_color="transparent", button_color=L(COLOR_BORDER),
                             button_hover_color=L(COLOR_BORDER_STRONG))
    t["CTkSegmentedButton"].update(corner_radius=PILL, border_width=2, fg_color=L(COLOR_CONTROL),
                                   selected_color=L(ACCENT), selected_hover_color=L(ACCENT_HOVER),
                                   unselected_color=L(COLOR_CONTROL), unselected_hover_color=L(COLOR_CONTROL_HOVER),
                                   text_color=["#1c1c1e", "#ebebf0"])
    t["CTkTextbox"].update(corner_radius=12, border_width=1, fg_color=L(COLOR_ENTRY), border_color=L(COLOR_BORDER),
                           text_color=L(COLOR_TEXT))
    t["CTkScrollableFrame"]["label_fg_color"] = L(COLOR_CARD)
    t["DropdownMenu"].update(fg_color=L(COLOR_CARD), hover_color=L(COLOR_CONTROL_HOVER), text_color=L(COLOR_TEXT))
    t["CTkFont"]["Windows"] = {"family": "Segoe UI", "size": 12, "weight": "normal"}
    t["CTkOptionMenu"]["corner_radius"] = 10
    t["CTkComboBox"]["corner_radius"] = 10


THEMES = ("system", "light", "dark")


def system_theme() -> str:
    """'light' or 'dark': the app mode chosen in Windows (Settings → Personalization → Colors)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            value, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return "light" if int(value) else "dark"
    except Exception:
        try:
            import darkdetect  # shipped with customtkinter (macOS/Linux runs from source)
            return "dark" if str(darkdetect.theme() or "").lower() == "dark" else "light"
        except Exception:
            return "light"


def resolve_theme(theme: str | None) -> str:
    """'system' (or anything unknown/empty) → the Windows mode; 'light'/'dark' stay as they are."""
    return theme if theme in ("light", "dark") else system_theme()


def _stop_ctk_title_bar_blink() -> None:
    """CTk recolours the Windows title bar by HIDING the whole window and showing it again (withdraw +
    deiconify): when a window is created, when its mainloop starts and on every light/dark switch. That was the
    "the window vanishes and opens again" blink. Pixie colours the title bar itself through DWM (style_frame), so
    CTk's own trick is switched off for every window and pop-up."""
    for cls in (ctk.CTk, ctk.CTkToplevel):
        try:
            cls._deactivate_windows_window_header_manipulation = True
        except Exception:
            pass


_stop_ctk_title_bar_blink()


def _skip_idle_flush_in_draw() -> None:
    """CTkOptionMenu._draw and CTkScrollbar._draw end with canvas.update_idletasks() — an APP-WIDE flush of all
    pending layout. Inside a scrollable column every new drop-down re-laid out the whole column, which redrew
    its scrollbar, which flushed again…: building the settings page took 3–4 s and switching pages stuttered.
    Tk paints the canvas on its next idle pass anyway, so the flush is skipped (the drawing itself is unchanged)."""
    def noop():
        return None

    for cls in (ctk.CTkOptionMenu, ctk.CTkScrollbar):
        original = cls._draw
        if getattr(original, "_pixie_no_flush", False):
            continue

        def _draw(self, *args, _original=original, **kwargs):
            canvas = getattr(self, "_canvas", None)
            if canvas is None:
                return _original(self, *args, **kwargs)
            canvas.update_idletasks = noop
            try:
                return _original(self, *args, **kwargs)
            finally:
                try:
                    del canvas.update_idletasks
                except AttributeError:
                    pass

        _draw._pixie_no_flush = True
        cls._draw = _draw


_skip_idle_flush_in_draw()


def _inset_switch_knob() -> None:
    """CTkSwitch draws the knob as high as the track: a white knob on a white card had no edge and seemed to bite a piece
    out of the switch. Here the knob is a little smaller and lies inside the track, like the switches of Windows 11."""
    original = ctk.CTkSwitch._draw
    if getattr(original, "_pixie", False):
        return

    def _draw(self, no_color_updates=False):
        original(self, no_color_updates)
        try:
            canvas, on = self._canvas, bool(self._check_state)
            width, height = (self._apply_widget_scaling(v) for v in (self._switch_width, self._switch_height))
            x, radius = (width - height / 2 if on else height / 2), round(height / 2 - self._apply_widget_scaling(2.5))
            canvas.itemconfigure("slider_parts", state="hidden")
            if canvas.find_withtag("pixie_knob"):
                canvas.coords("pixie_knob", x, height / 2, radius)
            else:
                canvas.create_aa_circle(x, height / 2, radius, tags="pixie_knob")
            canvas.itemconfigure("pixie_knob", fill=self._apply_appearance_mode(self._button_color))
            canvas.tag_raise("pixie_knob")
            colour = self._apply_appearance_mode(self._progress_color if on else self._fg_color)
            for part in ("inner_parts", "progress_parts"):       # one colour behind the knob too
                for item in canvas.find_withtag(part):
                    if canvas.type(item) == "text":
                        canvas.itemconfigure(item, fill=colour)
                    else:
                        canvas.itemconfigure(item, fill=colour, outline=colour)
        except Exception:                # another CustomTkinter version: its own look
            self._canvas.itemconfigure("slider_parts", state="normal")

    _draw._pixie = True
    ctk.CTkSwitch._draw = _draw


_inset_switch_knob()


def apply_theme(theme: str) -> None:
    """theme: 'system' | 'light' | 'dark'. Switches the CTk mode on the fly."""
    ctk.set_appearance_mode(resolve_theme(theme))
    _install_ctk_theme()
    _restyle_frames()


class freeze_redraw:
    """`with freeze_redraw(window): ...` — the window keeps showing its old picture while the block rebuilds or
    swaps its content, then paints the finished result in one go.

    Without it every CTk widget drew itself on its own <Configure> event, so opening a page showed the controls
    popping in one after another (and half-drawn cards). Windows only (WM_SETREDRAW); elsewhere a no-op.
    """

    WM_SETREDRAW = 0x000B
    RDW_FLAGS = 0x0001 | 0x0004 | 0x0080 | 0x0400 | 0x0100   # INVALIDATE | ERASE | ALLCHILDREN | FRAME | UPDATENOW

    def __init__(self, win):
        self.win = win
        self.hwnd = 0

    def __enter__(self):
        try:
            import ctypes
            top = self.win.winfo_toplevel()
            if top.winfo_viewable():
                self.hwnd = ctypes.windll.user32.GetParent(top.winfo_id()) or top.winfo_id()
                ctypes.windll.user32.SendMessageW(self.hwnd, self.WM_SETREDRAW, 0, 0)
        except Exception:
            self.hwnd = 0
        return self

    def __exit__(self, *exc):
        try:
            self.win.update_idletasks()
            self.win.update()            # the <Configure> redraws of the new widgets happen here, unseen
        except Exception:
            pass
        if self.hwnd:
            try:
                import ctypes
                ctypes.windll.user32.SendMessageW(self.hwnd, self.WM_SETREDRAW, 1, 0)
                ctypes.windll.user32.RedrawWindow(self.hwnd, None, None, self.RDW_FLAGS)
            except Exception:
                pass
        return False


def effective_theme() -> str:
    """'light' or 'dark': what is on screen right now."""
    return "dark" if ctk.get_appearance_mode() == "Dark" else "light"


# ---------------------------------------------------------------------------
# Windows: icon, centering
# ---------------------------------------------------------------------------

def set_window_icon(win) -> None:
    """Pixie's icon in the title bar and the taskbar instead of Tk's feather."""
    try:
        import os
        import sys
        candidates = []
        base = getattr(sys, "_MEIPASS", None)
        if base:
            candidates.append(os.path.join(base, "icon.ico"))
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "icon.ico"))
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico"))
        for path in candidates:
            if os.path.isfile(path):
                # CTk sets its own icon ~200 ms after start: set ours after that, too.
                win.iconbitmap(path)
                win.after(250, lambda p=path: _safe_icon(win, p))
                return
    except Exception:
        pass


def _safe_icon(win, path: str) -> None:
    try:
        win.iconbitmap(path)
    except Exception:
        pass


def _work_area(win) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) of the primary screen without the taskbar, in physical pixels."""
    try:
        import ctypes
        from ctypes import wintypes
        rect = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
            return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        pass
    return 0, 0, win.winfo_screenwidth(), win.winfo_screenheight()


def center_window(win, width: int, height: int) -> None:
    """Opens a CTk window in the middle of the screen (Tk's default is the top-left corner).

    width/height are logical (CTk multiplies them by the DPI scaling, the position is not scaled). A window
    taller than the free screen area (760 px at 150 % on a 1080p laptop) is shrunk to fit it.
    """
    try:
        scale = float(ctk.ScalingTracker.get_window_scaling(win) or 1.0)
    except Exception:
        scale = 1.0
    left, top, right, bottom = _work_area(win)
    avail_w, avail_h = max(200, right - left), max(200, bottom - top)
    margin = round(16 * scale)
    phys_w = min(round(width * scale), avail_w - 2 * margin)
    phys_h = min(round(height * scale), avail_h - 2 * margin)
    x = left + max(0, (avail_w - phys_w) // 2)
    y = top + max(0, (avail_h - phys_h) // 2)
    win.geometry(f"{max(1, round(phys_w / scale))}x{max(1, round(phys_h / scale))}+{x}+{y}")


# ---------------------------------------------------------------------------
# One window shape for the whole app: home, settings and the first-run wizard open at the same portrait size,
# with the same frame (the title bar takes the window's background colour, rounded corners, a hairline edge).
# ---------------------------------------------------------------------------
APP_W, APP_H = 468, 760          # logical px: the home screen's size, now shared by settings and the wizard
APP_MIN_W, APP_MIN_H = 420, 560
APP_PAD_X = 22                   # the column's side margins in all three windows
_STYLED: list = []               # windows whose frame follows live theme switches


def _hwnd_of(win) -> int:
    try:
        import ctypes
        win.update_idletasks()
        return ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
    except Exception:
        return 0


def _colorref(hex_color: str):
    import ctypes
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return ctypes.c_int(r | (g << 8) | (b << 16))


def _style_frame_now(win) -> None:
    """Windows 11: the caption bar in the window's own background colour (no black strip above the content),
    dim caption text, a hairline edge and rounded corners. Windows 10 gets the dark/light caption only."""
    try:
        import ctypes
        hwnd = _hwnd_of(win)
        if not hwnd:
            return
        dwm = ctypes.windll.dwmapi
        dark = ctypes.c_int(1 if effective_theme() == "dark" else 0)
        for attr in (20, 19):                                   # DWMWA_USE_IMMERSIVE_DARK_MODE (new / old id)
            if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(dark), ctypes.sizeof(dark)) == 0:
                break
        pref = ctypes.c_int(2)                                  # DWMWCP_ROUND
        dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        for attr, pair in ((34, COLOR_BORDER_STRONG), (35, COLOR_BG), (36, COLOR_TEXT_DIM)):
            color = _colorref(current_color(pair))              # border, caption, caption text
            dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(color), ctypes.sizeof(color))
    except Exception:
        pass


def style_frame(win) -> None:
    """Applies the shared frame to a top-level window now and again on every theme switch."""
    if win not in _STYLED:
        _STYLED.append(win)
    _style_frame_now(win)
    try:
        win.after(60, lambda: _style_frame_now(win))           # once CTk has finished its own first paint
    except Exception:
        pass


def _restyle_frames() -> None:
    for win in list(_STYLED):
        try:
            if not win.winfo_exists():
                raise RuntimeError
        except Exception:
            _STYLED.remove(win)
            continue
        _style_frame_now(win)


def bind_shortcut(win, sequence: str, handler) -> None:
    """A window-wide keyboard shortcut (Esc, Enter, Ctrl+S…); errors in the handler never reach Tk."""
    def run(_event=None):
        try:
            handler()
        except Exception:
            pass
        return "break"
    win.bind(sequence, run, "+")


# ---------------------------------------------------------------------------
# Panel-style building blocks
# ---------------------------------------------------------------------------

def card(master, **kwargs) -> ctk.CTkFrame:
    """A group: a rounded surface with a hairline edge (the panel's body)."""
    kwargs.setdefault("fg_color", COLOR_CARD)
    kwargs.setdefault("corner_radius", RADIUS)
    kwargs.setdefault("border_width", 1)
    kwargs.setdefault("border_color", COLOR_BORDER)
    return ctk.CTkFrame(master, **kwargs)


group = card


def hairline(master, padx: int = 16) -> ctk.CTkFrame:
    """The separator between rows of one group."""
    line = ctk.CTkFrame(master, height=1, corner_radius=0, fg_color=COLOR_BORDER)
    line.pack(fill="x", padx=padx)
    return line


def caps(master, text: str) -> ctk.CTkLabel:
    """A group caption above a group: small, uppercase, faint (like "SESSIONS" in the second-brain window)."""
    return ctk.CTkLabel(master, text=clean_label(text).upper(), font=FONT_CAPS, text_color=COLOR_TEXT_FAINT,
                        anchor="w", height=18)


def autowrap(label: ctk.CTkLabel, pad: int = 0, minimum: int = 120) -> ctk.CTkLabel:
    """Wraps a label at the width of its container (a fixed wraplength overflows narrow windows and cuts
    words off). The container's width, not the label's own: the label shrinks when it wraps, so listening to
    the label itself would wrap it narrower and narrower."""
    parent = label.master
    state = {"width": 0}

    def on_resize(_event=None):
        try:
            # winfo_width is physical pixels, CTkLabel multiplies wraplength by the DPI scaling itself:
            # without this division the text ran past the right edge at 125 % / 150 % scaling.
            scale = float(label._get_widget_scaling() or 1.0)
            width = max(minimum, int(int(parent.winfo_width()) / scale) - pad - 4)
        except Exception:
            return
        if abs(width - state["width"]) >= 2:
            state["width"] = width
            label.configure(wraplength=width)

    tk.Misc.bind(parent, "<Configure>", on_resize, "+")
    label.after(50, on_resize)
    return label


def _button_style(kind: str) -> dict:
    return {
        "primary": dict(fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#ffffff"),
        "secondary": dict(fg_color=COLOR_CONTROL, hover_color=COLOR_CONTROL_HOVER, text_color=COLOR_TEXT),
        "ghost": dict(fg_color="transparent", hover_color=COLOR_CONTROL, text_color=COLOR_TEXT_DIM),
        "danger": dict(fg_color=COLOR_DANGER, hover_color=COLOR_DANGER_HOVER, text_color="#ffffff"),
        "link": dict(fg_color="transparent", hover_color=COLOR_CONTROL, text_color=ACCENT_2, anchor="w"),
        "light": dict(fg_color=("#ffffff", "#f2f2f5"), hover_color=("#e9e9ee", "#ffffff"), text_color="#111113"),
        "dark": dict(fg_color=("#2c2c30", "#2c2c30"), hover_color=("#3a3a40", "#3a3a40"), text_color="#f2f2f5"),
    }.get(kind) or {}


def button(master, text: str = "", kind: str = "primary", height: int = 36, **kwargs) -> ctk.CTkButton:
    """Capsule button. kind: primary (indigo) | secondary (like the panel buttons) | ghost | danger | link | light."""
    opts = dict(_button_style(kind) or _button_style("primary"))
    opts.update(corner_radius=PILL, border_width=0, height=height, font=FONT_BUTTON if kind != "link" else FONT_BODY)
    opts.update(kwargs)
    return ctk.CTkButton(master, text=clean_label(text), **opts)


def restyle_button(btn: ctk.CTkButton, kind: str) -> None:
    btn.configure(**{k: v for k, v in _button_style(kind).items() if k != "anchor"})


def option_menu(master, **kwargs) -> ctk.CTkOptionMenu:
    """Drop-down in the style of the panel buttons (colors come from the theme)."""
    for key in ("fg_color", "button_color", "button_hover_color", "corner_radius"):
        kwargs.pop(key, None)
    kwargs.setdefault("height", 32)
    kwargs.setdefault("anchor", "w")
    # CTk's default grows the menu to its longest item: a long microphone name pushed the field (and the
    # window's content) past the right edge. A fixed width clips the text inside the field instead.
    kwargs.setdefault("dynamic_resizing", False)
    kwargs.setdefault("font", FONT_BODY)
    kwargs.setdefault("dropdown_font", FONT_BODY)
    return _PopupOptionMenu(master, corner_radius=10, **kwargs)


class _PopupOptionMenu(ctk.CTkOptionMenu):
    """CTkOptionMenu whose list is Pixie's own popup instead of the native Win32 menu.

    The native menu (CTk's DropdownMenu is a tk.Menu) had a white system border, square corners and
    edge-to-edge rows. This popup is a rounded card in the theme's colours: rows with hover, the current
    value highlighted, a scrolled list when there are many values, and it closes on Esc, a
    click outside, or when the window moves.
    """

    MAX_ROWS = 9
    ROW_H = 32

    def __init__(self, *args, **kwargs):
        self._emoji_photo = None
        super().__init__(*args, **kwargs)
        self._popup = None
        self._popup_closed_at = 0.0
        self._decorate()

    # ---- a value with a leading emoji ("🎮 Witty gamer"): the emoji is a crisp picture centred on the text
    # line. As text, Tk drew it as a blurry glyph sitting above the words.
    def _decorate(self):
        label = getattr(self, "_text_label", None)
        if label is None:
            return
        value = str(getattr(self, "_current_value", "") or "")
        emoji, rest = split_emoji(value)
        photo = None
        if emoji:
            try:
                from PIL import ImageTk
                scale = float(self._get_widget_scaling() or 1.0)
                size = max(12, round(16 * scale))
                bg = self._apply_appearance_mode(self._fg_color)
                pil = emoji_image(emoji, size * 4)
                if pil is not None:
                    photo = ImageTk.PhotoImage(_on_background(pil, bg, size), master=self)
            except Exception:
                photo = None
        try:
            if photo is not None:
                label.configure(text=" " + rest, image=photo, compound="left")
            else:
                label.configure(image="", compound="none")
        except tk.TclError:
            return
        self._emoji_photo = photo

    def set(self, value: str):
        super().set(value)
        self._decorate()

    def _dropdown_callback(self, value: str):
        super()._dropdown_callback(value)
        self._decorate()

    def _variable_callback(self, var_name, index, mode):
        super()._variable_callback(var_name, index, mode)
        self._decorate()

    def configure(self, require_redraw=False, **kwargs):
        super().configure(require_redraw=require_redraw, **kwargs)
        self._decorate()

    def _set_appearance_mode(self, mode_string):
        super()._set_appearance_mode(mode_string)
        self._decorate()

    def _set_scaling(self, *args, **kwargs):
        super()._set_scaling(*args, **kwargs)
        self._decorate()

    # CTk calls these two on a click
    def _clicked(self, event=0):
        import time
        if self._popup is not None:
            self._close_popup()
            return
        if time.monotonic() - self._popup_closed_at < 0.25:
            return              # this click is the one that just closed the list (focus left it)
        if self._state is not tk.DISABLED and len(self._values) > 0:
            self._open_dropdown_menu()

    def _open_dropdown_menu(self):
        try:
            self._show_popup()
        except Exception:
            self._close_popup()
            super()._open_dropdown_menu()       # never leave the user without a working list

    def _show_popup(self):
        scale = float(self._get_widget_scaling() or 1.0)
        dark = ctk.get_appearance_mode() == "Dark"
        card_bg = "#1f1f23" if dark else "#ffffff"
        edge = "#34343b" if dark else "#d9d9de"
        pop = tk.Toplevel(self)
        pop.withdraw()
        pop.overrideredirect(True)
        pop.attributes("-topmost", True)
        pop.configure(bg=edge)
        self._popup = pop

        rows = len(self._values)
        visible = min(rows, self.MAX_ROWS)
        width_lg = max(int(self.winfo_width() / scale), 120)
        frame_kw = dict(corner_radius=10, fg_color=card_bg, border_width=0)
        if rows > self.MAX_ROWS:
            body = ctk.CTkScrollableFrame(pop, width=width_lg - 20, height=visible * self.ROW_H,
                                          scrollbar_button_color=COLOR_CONTROL_HOVER,
                                          scrollbar_button_hover_color=COLOR_BORDER_STRONG, **frame_kw)
        else:
            body = ctk.CTkFrame(pop, width=40, height=10, **frame_kw)
        body.pack(fill="both", expand=True, padx=1, pady=1)

        current = self.get()
        selected_row = None
        for value in self._values:
            chosen = value == current
            emoji, rest = split_emoji(str(value))
            icon = None
            if emoji:
                pil = emoji_image(emoji, 64)
                if pil is not None:
                    icon = ctk.CTkImage(light_image=pil, dark_image=pil, size=(16, 16))
            row = ctk.CTkButton(
                body, text=("  " + rest) if icon is not None else str(value), image=icon, compound="left",
                anchor="w", height=self.ROW_H - 4, width=40,
                corner_radius=8, border_width=0, font=FONT_BODY,
                fg_color=ACCENT_SOFT if chosen else "transparent", hover_color=COLOR_CONTROL_HOVER,
                text_color=ACCENT_2 if chosen else COLOR_TEXT,
                command=lambda v=value: self._pick(v))
            row.pack(fill="x", padx=5, pady=1)
            if chosen:
                selected_row = row

        pop.update_idletasks()
        w = max(self.winfo_width(), pop.winfo_reqwidth())
        h = pop.winfo_reqheight()
        x = self.winfo_rootx() + self.winfo_width() - w       # right edges line up (it never sticks out)
        y = self.winfo_rooty() + self.winfo_height() + round(4 * scale)
        screen_bottom = self.winfo_vrooty() + self.winfo_screenheight()
        if y + h > screen_bottom - 8:                       # no room below: open upwards
            y = self.winfo_rooty() - h - round(4 * scale)
        x = max(0, min(x, self.winfo_screenwidth() - w - 4))
        pop.geometry(f"{w}x{h}+{x}+{y}")
        pop.deiconify()
        _round_window(pop, edge)
        if selected_row is not None and rows > self.MAX_ROWS:
            index = list(self._values).index(current)
            pop.after(30, lambda: body._parent_canvas.yview_moveto(max(0.0, (index - 2) / rows)))
        # Closing: a click anywhere outside the list, Esc, the window moving, or another app coming to the
        # front. Not on focus loss: Windows hands the focus back to the main window when the mouse button
        # that opened the list goes up, which closed the list the moment it appeared.
        top = self.winfo_toplevel()
        self._popup_top = top
        self._popup_geom = (top.winfo_rootx(), top.winfo_rooty(), top.winfo_width(), top.winfo_height())
        self._popup_binds = [
            ("<ButtonPress>", top.bind("<ButtonPress>", self._on_outside_press, "+")),
            ("<Escape>", top.bind("<Escape>", lambda _e: self._close_popup(), "+")),
            ("<Configure>", top.bind("<Configure>", self._on_top_configure, "+")),
            ("<Unmap>", top.bind("<Unmap>", lambda _e: self._close_popup(), "+")),
        ]
        pop.bind("<Escape>", lambda _e: self._close_popup())
        self._watch_foreground()

    def _on_outside_press(self, event=None):
        # Clicks on the option menu itself are handled by _clicked (it runs first and toggles the list).
        try:
            if event is not None and str(event.widget).startswith(str(self)):
                return
        except Exception:
            pass
        self._close_popup()

    def _on_top_configure(self, event=None):
        top = getattr(self, "_popup_top", None)
        if top is None or event is None or event.widget is not top:
            return          # a child widget was resized: not a reason to close
        geom = (top.winfo_rootx(), top.winfo_rooty(), top.winfo_width(), top.winfo_height())
        if geom != self._popup_geom:
            self._close_popup()

    def _watch_foreground(self):
        """Closes the list when another application is brought to the front (Alt+Tab, a click elsewhere)."""
        if self._popup is None:
            return
        try:
            import ctypes
            import os
            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if hwnd and pid.value and pid.value != os.getpid():
                self._close_popup()
                return
        except Exception:
            pass
        self.after(200, self._watch_foreground)

    def _pick(self, value):
        self._close_popup()
        self._dropdown_callback(value)

    def _close_popup(self):
        import time
        pop, self._popup = self._popup, None
        if pop is None:
            return
        self._popup_closed_at = time.monotonic()
        top = getattr(self, "_popup_top", None)
        for sequence, funcid in getattr(self, "_popup_binds", []):
            _unbind_one(top, sequence, funcid)
        self._popup_binds = []
        self._popup_top = None
        try:
            pop.destroy()
        except tk.TclError:
            pass

    def destroy(self):
        self._close_popup()
        super().destroy()


def split_emoji(text: str) -> tuple[str, str]:
    """'🎮 Witty gamer' -> ('🎮', 'Witty gamer'); text without a leading emoji -> ('', text)."""
    text = str(text or "")
    rest = clean_label(text)
    if rest == text:
        return "", text
    prefix = text[:len(text) - len(rest)].strip()
    return (prefix, rest) if prefix else ("", text)


_EMOJI_CACHE: dict = {}


def emoji_image(emoji: str, size: int):
    """A colour emoji (Segoe UI Emoji) as a size×size RGBA picture, centred; None when it cannot be drawn."""
    key = (emoji, size)
    if key in _EMOJI_CACHE:
        return _EMOJI_CACHE[key]
    img = None
    try:
        import os
        from PIL import Image, ImageDraw, ImageFont
        path = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "seguiemj.ttf")
        font = ImageFont.truetype(path, int(size * 0.8))
        canvas = Image.new("RGBA", (size * 2, size * 2), (0, 0, 0, 0))
        ImageDraw.Draw(canvas).text((size, size), emoji, font=font, embedded_color=True, anchor="mm")
        box = canvas.getbbox()
        if box:
            glyph = canvas.crop(box)
            side = max(glyph.size)
            img = Image.new("RGBA", (side, side), (0, 0, 0, 0))
            img.paste(glyph, ((side - glyph.size[0]) // 2, (side - glyph.size[1]) // 2))
            img = img.resize((size, size), Image.LANCZOS)
    except Exception:
        img = None
    _EMOJI_CACHE[key] = img
    return img


def _on_background(rgba, bg: str, size: int):
    """An RGBA picture flattened on a solid colour and scaled to size×size (a plain tk.Label has no alpha)."""
    from PIL import Image
    base = Image.new("RGBA", rgba.size, _hex_to_rgb(bg) + (255,))
    base.alpha_composite(rgba)
    return base.convert("RGB").resize((size, size), Image.LANCZOS)


def _unbind_one(widget, sequence: str, funcid) -> None:
    """Removes ONE handler added with bind(..., "+"). tkinter's unbind(sequence, funcid) on Python < 3.13
    drops every handler of that sequence on the widget (other code's <Configure> on the window too)."""
    if widget is None or not funcid:
        return
    try:
        script = widget.bind(sequence) or ""
        kept = "\n".join(line for line in script.split("\n") if funcid not in line)
        widget.bind(sequence, kept)
        widget.deletecommand(funcid)
    except Exception:
        pass


def _round_window(win, border_hex: str, large: bool = False) -> None:
    """Windows 11: native rounded corners and a 1 px border colour for a borderless popup (no-op elsewhere)."""
    try:
        import ctypes
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        pref = ctypes.c_int(2 if large else 3)          # DWMWCP_ROUND / DWMWCP_ROUNDSMALL
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        r, g, b = (int(border_hex[i:i + 2], 16) for i in (1, 3, 5))
        color = ctypes.c_int(r | (g << 8) | (b << 16))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(color), ctypes.sizeof(color))
    except Exception:
        pass


class _Segmented(ctk.CTkSegmentedButton):
    """CTkSegmentedButton that SHOWS clean labels (no emoji) but speaks the caller's original labels:
    set()/get()/command all use the original strings, so code comparing with its own labels keeps working."""

    def __init__(self, master, values: list[str], command=None, **kwargs):
        self._to_clean = {v: clean_label(v) for v in values}
        self._to_orig = {c: v for v, c in self._to_clean.items()}
        user_command = command

        def relay(shown):
            if user_command is not None:
                user_command(self._to_orig.get(shown, shown))

        super().__init__(master, values=list(self._to_clean.values()), command=relay, **kwargs)
        # CTkButton keeps half its height free on both sides of the text; five brand names in the 480 px window lost
        # their first and last letters to it («laude Code», «OpenRoute»). The capsule's ends need only a few pixels.
        for item in self._buttons_dict.values():
            self._tighten(item)

    @staticmethod
    def _tighten(item) -> None:
        original = item._create_grid

        def create_grid():
            original()
            side = item._apply_widget_scaling(5)
            item.grid_columnconfigure((0, 4), minsize=side)

        item._create_grid = create_grid
        create_grid()

    # The chosen part is the accent colour in both themes, so its label is white in both (it was black on violet in light).
    def _unselect_button_by_value(self, value):
        super()._unselect_button_by_value(value)
        if value in self._buttons_dict:
            self._buttons_dict[value].configure(text_color=self._sb_text_color)

    def _select_button_by_value(self, value):
        super()._select_button_by_value(value)
        self._buttons_dict[value].configure(text_color="#ffffff")

    def set(self, value, *args, **kwargs):
        return super().set(self._to_clean.get(value, value), *args, **kwargs)

    def get(self):
        shown = super().get()
        return self._to_orig.get(shown, shown)


def segmented(master, values: list[str], command=None, **kwargs) -> ctk.CTkSegmentedButton:
    """Capsule toggle (theme, modes)."""
    kwargs.setdefault("height", 30)
    kwargs.setdefault("font", FONT_BODY)
    return _Segmented(master, values=values, command=command, corner_radius=PILL, **kwargs)


class ScrollArea(ctk.CTkScrollableFrame):
    """Transparent scrollable column that follows live light/dark switches.

    CustomTkinter registers a CTkScrollableFrame for light/dark switches but never repaints its
    canvas, so the area around the content would keep the old theme's colour. This subclass
    recolours it (the frame is transparent: the canvas shows the window background).
    The scrollbar is invisible until hovered (it takes the background colour). scrollbar=False drops it
    altogether: the column still scrolls with the mouse wheel (the short home screen — a gray bar along the
    whole window edge looked like a stray line next to the cards).
    """

    WHEEL_STEP = 72          # logical px per wheel notch (CTk's own was 20 px: the settings crawled)

    def __init__(self, master, scrollbar: bool = True, **kwargs):
        self._show_scrollbar = scrollbar
        self._drag_to = None
        self._drag_job = None
        kwargs.setdefault("fg_color", "transparent")
        kwargs.setdefault("scrollbar_button_color", COLOR_BG)
        kwargs.setdefault("scrollbar_button_hover_color", COLOR_CONTROL_HOVER)
        super().__init__(master, **kwargs)
        try:
            # Every move of the scrollbar used to scroll the canvas at once, faster than the cards could repaint:
            # dragging the bar left stripes of half-drawn cards ("ghosting"). Moves are now coalesced and each one
            # is painted completely before the next.
            self._scrollbar.configure(command=self._on_scrollbar)
        except Exception:
            pass

    def _step_px(self) -> int:
        try:
            scale = float(self._get_widget_scaling() or 1.0)
        except Exception:
            scale = 1.0
        return max(1, round(self.WHEEL_STEP * scale))

    def _scroll_by(self, pixels: float) -> None:
        canvas = self._parent_canvas
        if canvas.yview() == (0.0, 1.0):
            return
        # yscrollincrement is 1 px on Windows (CTk), so units are pixels.
        canvas.yview_scroll(int(round(pixels)), "units")
        try:
            canvas.update_idletasks()
        except Exception:
            pass

    def _mouse_wheel_all(self, event):
        try:
            if self._orientation == "vertical" and not self._shift_pressed and self._check_if_valid_scroll(event.widget):
                self._scroll_by(-event.delta / 120.0 * self._step_px())
                return
        except Exception:
            pass
        super()._mouse_wheel_all(event)

    def _on_scrollbar(self, *args):
        canvas = self._parent_canvas
        if not args:
            return
        if args[0] == "moveto":
            self._drag_to = float(args[1])
            if self._drag_job is None:
                self._drag_job = self.after(10, self._apply_drag)
        elif args[0] == "scroll":
            # The wheel over the bar itself: CTk sends delta/40 units (3 px a notch).
            try:
                notches = float(args[1]) / 3.0
            except Exception:
                notches = 1.0
            self._scroll_by(notches * self._step_px())
        else:
            canvas.yview(*args)

    def _apply_drag(self):
        self._drag_job = None
        if self._drag_to is None:
            return
        target, self._drag_to = self._drag_to, None
        canvas = self._parent_canvas
        try:
            canvas.yview_moveto(target)
            canvas.update_idletasks()        # paint this position fully before the next move is taken
        except Exception:
            pass

    def _create_grid(self):
        super()._create_grid()
        if self._orientation == "vertical":
            # The bar goes over the window's right margin, so the cards end exactly where the header and the buttons do.
            self._scrollbar.grid_configure(padx=(self._apply_widget_scaling(6), 0))
        if not getattr(self, "_show_scrollbar", True):
            try:
                self._scrollbar.grid_remove()
            except Exception:
                pass

    def _set_appearance_mode(self, mode_string: str):
        super()._set_appearance_mode(mode_string)
        try:
            bg = self._apply_appearance_mode(self._parent_frame.cget("bg_color"))
            tk.Frame.configure(self, bg=bg)      # the content's own frame, under the canvas
            self._parent_canvas.configure(bg=bg)
        except Exception:
            pass

    def scroll_to_top(self) -> None:
        try:
            self._parent_canvas.yview_moveto(0.0)
        except Exception:
            pass

    def scroll_to_bottom(self) -> None:
        """Brings the last block of the column into view."""
        try:
            self.update_idletasks()
            bbox = self._parent_canvas.bbox("all")
            if bbox and bbox[3] > self._parent_canvas.winfo_height():
                self._parent_canvas.yview_moveto(1.0)
        except Exception:
            pass


class Tooltip:
    """A small hint that appears under a widget after a short hover (icon-only buttons need one)."""

    DELAY_MS = 450

    def __init__(self, widget, text_or_fn):
        self.widget = widget
        self._text = text_or_fn
        self._tip = None
        self._job = None
        for target in (widget, getattr(widget, "_canvas", None), getattr(widget, "_text_label", None),
                       getattr(widget, "_label", None)):      # CTkLabel draws its text in an inner tk.Label
            if target is not None:
                target.bind("<Enter>", self._schedule, "+")
                target.bind("<Leave>", self._hide, "+")
                target.bind("<ButtonPress>", self._hide, "+")

    def _schedule(self, _event=None):
        self._cancel()
        self._job = self.widget.after(self.DELAY_MS, self._show)

    def _cancel(self):
        if self._job is not None:
            try:
                self.widget.after_cancel(self._job)
            except Exception:
                pass
            self._job = None

    def _show(self):
        self._job = None
        text = self._text() if callable(self._text) else self._text
        if not text or self._tip is not None:
            return
        try:
            tip = tk.Toplevel(self.widget)
            tip.wm_overrideredirect(True)
            tip.attributes("-topmost", True)
            dark = ctk.get_appearance_mode() == "Dark"
            tk.Label(tip, text=text, font=(_UI, 9), justify="left",
                     bg="#2c2c30" if dark else "#1c1c1e", fg="#f2f2f5", padx=8, pady=4).pack()
            tip.update_idletasks()
            x = self.widget.winfo_rootx() + self.widget.winfo_width() // 2 - tip.winfo_reqwidth() // 2
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
            screen_w = self.widget.winfo_screenwidth()
            x = max(4, min(x, screen_w - tip.winfo_reqwidth() - 4))
            tip.geometry(f"+{x}+{y}")
            self._tip = tip
        except Exception:
            self._tip = None

    def _hide(self, _event=None):
        self._cancel()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except Exception:
                pass
            self._tip = None


def section_title(master, text: str) -> ctk.CTkLabel:
    """Group heading inside a group: medium weight, the main text color."""
    return ctk.CTkLabel(master, text=clean_label(text), font=FONT_LABEL, text_color=COLOR_TEXT, anchor="w")


def orb_image(size: int, color: str, bg: str, glow: float, lit: bool = True):
    """The status dot as a glass bead: a soft halo, a rim one shade darker, the core with a light-to-dark
    fall-off and a small highlight. Drawn 4× and scaled down, so it is smooth at any size and DPI."""
    from PIL import Image, ImageDraw, ImageFilter
    k = 4
    S = size * k
    c = S / 2
    rgb = _hex_to_rgb(color)
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    if lit:
        halo = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        hr = S * (0.30 + 0.12 * glow)
        ImageDraw.Draw(halo).ellipse((c - hr, c - hr, c + hr, c + hr), fill=rgb + (int(60 + 90 * glow),))
        layer.alpha_composite(halo.filter(ImageFilter.GaussianBlur(S * 0.08)))
    r = S * 0.24
    draw = ImageDraw.Draw(layer)
    draw.ellipse((c - r, c - r, c + r, c + r), fill=_hex_to_rgb(_blend(color, "#000000", 0.30)) + (255,))
    # the core: concentric rings from the edge colour to a lighter centre shifted up-left (a lit sphere)
    ri = r - max(k, S * 0.03)
    steps = 14
    for i in range(steps):
        t = i / (steps - 1)
        rr = ri * (1 - 0.55 * t)
        ox, oy = -ri * 0.18 * t, -ri * 0.22 * t
        col = _blend(color, "#ffffff", 0.32 * t)
        draw.ellipse((c + ox - rr, c + oy - rr, c + ox + rr, c + oy + rr), fill=_hex_to_rgb(col) + (255,))
    shine = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sx, sy, sr = c - ri * 0.36, c - ri * 0.42, ri * 0.30
    ImageDraw.Draw(shine).ellipse((sx - sr, sy - sr, sx + sr, sy + sr), fill=(255, 255, 255, 150))
    layer.alpha_composite(shine.filter(ImageFilter.GaussianBlur(S * 0.025)))
    base = Image.new("RGBA", (S, S), _hex_to_rgb(bg) + (255,))
    base.alpha_composite(layer)
    return base.convert("RGB").resize((size, size), Image.LANCZOS)


class StatusOrb(tk.Canvas):
    """Status dot with a soft glow: the same one as on the left of the Pixie panel.

    state: offline (gray) | starting (indigo, pulsing) | online (green, breathing) | error (red).
    `size` is in logical pixels (scaled by the window's DPI). Drawn with Pillow (antialiased); plain canvas
    ovals are the fallback when Pillow is missing.
    """

    COLORS = {"offline": COLOR_OFFLINE, "starting": "#6d6bf0", "online": COLOR_ONLINE, "error": "#ff453a"}
    LEVELS = 12                 # glow steps of the animation (pictures are cached per step)

    def __init__(self, master, size: int = 22, bg_pair=None, **kwargs):
        self._bg_pair = bg_pair or COLOR_CARD
        try:
            scale = float(ctk.ScalingTracker.get_widget_scaling(master) or 1.0)
        except Exception:
            scale = 1.0
        px = max(8, round(size * scale))
        super().__init__(master, width=px, height=px, highlightthickness=0, bd=0,
                         bg=current_color(self._bg_pair), **kwargs)
        self._size = px
        self._state = "offline"
        self._phase = 0.0
        self._job = None
        self._photos: dict = {}
        self._shown = None
        self._item = self.create_image(px // 2, px // 2, anchor="center")
        self._draw()

    def set_state(self, state: str) -> None:
        self._state = state if state in self.COLORS else "offline"
        if self._state in ("online", "starting") and self._job is None:
            self._animate()
        self._draw()

    def _draw(self) -> None:
        import math
        bg = current_color(self._bg_pair)
        self.configure(bg=bg)
        color = self.COLORS[self._state]
        if self._state == "starting":
            k = 0.5 + 0.5 * math.sin(self._phase * 2 * math.pi * 1.4)
        elif self._state == "online":
            k = 0.5 + 0.5 * math.sin(self._phase * 2 * math.pi * 0.5)
        else:
            k = 0.0
        level = round(k * (self.LEVELS - 1))
        key = (color, bg, level, self._state != "offline")
        if key == self._shown:
            return
        photo = self._photos.get(key)
        if photo is None:
            try:
                from PIL import ImageTk
                img = orb_image(self._size, color, bg, level / (self.LEVELS - 1), lit=self._state != "offline")
                photo = ImageTk.PhotoImage(img, master=self)
            except Exception:
                photo = None
            if photo is not None:
                if len(self._photos) > 120:
                    self._photos.clear()
                self._photos[key] = photo
        if photo is not None:
            self.itemconfigure(self._item, image=photo)
        else:
            self.delete("fallback")
            c, r = self._size / 2, self._size * 0.23
            self.create_oval(c - r, c - r, c + r, c + r, outline="", fill=color, tags="fallback")
        self._shown = key

    def _animate(self) -> None:
        if self._state not in ("online", "starting"):
            self._job = None
            self._draw()
            return
        self._phase += 0.05
        self._draw()
        self._job = self.after(50, self._animate)

    def destroy(self) -> None:
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except Exception:
                pass
            self._job = None
        super().destroy()


def _icon_layer(size: int):
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    return img, ImageDraw.Draw(img)


def sun_icon(size: int = 96, color: str = "#f2f2f5"):
    """A sun: a disc and eight rounded rays (the theme button in dark mode)."""
    import math
    img, d = _icon_layer(size)
    c = size / 2
    rgb = _hex_to_rgb(color) + (255,)
    r = size * 0.19
    d.ellipse((c - r, c - r, c + r, c + r), fill=rgb)
    w = size * 0.085
    for i in range(8):
        a = math.pi / 4 * i
        x0, y0 = c + math.cos(a) * size * 0.31, c + math.sin(a) * size * 0.31
        x1, y1 = c + math.cos(a) * size * 0.43, c + math.sin(a) * size * 0.43
        d.line((x0, y0, x1, y1), fill=rgb, width=int(w))
        for x, y in ((x0, y0), (x1, y1)):
            d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=rgb)
    return img


def moon_icon(size: int = 96, color: str = "#1c1c1e"):
    """A crescent moon (the theme button in light mode)."""
    from PIL import Image, ImageChops, ImageDraw
    c = size / 2
    r = size * 0.36
    disc = Image.new("L", (size, size), 0)
    ImageDraw.Draw(disc).ellipse((c - r, c - r, c + r, c + r), fill=255)
    bite = Image.new("L", (size, size), 0)
    bx, by, br = c + size * 0.17, c - size * 0.14, r * 0.86
    ImageDraw.Draw(bite).ellipse((bx - br, by - br, bx + br, by + br), fill=255)
    mask = ImageChops.subtract(disc, bite)
    img = Image.new("RGBA", (size, size), _hex_to_rgb(color) + (0,))
    img.putalpha(mask)
    return img


def theme_toggle_icon(px: int = 16):
    """One CTkImage for the theme button: a moon in light mode, a sun in dark mode (CTk swaps them itself)."""
    try:
        return ctk.CTkImage(light_image=moon_icon(96, "#1c1c1e"), dark_image=sun_icon(96, "#f2f2f5"), size=(px, px))
    except Exception:
        return None


def toggle_theme(current: str) -> str:
    new_theme = "dark" if resolve_theme(current) == "light" else "light"
    apply_theme(new_theme)
    return new_theme


def _clipboard_labels() -> tuple:
    """Context menu labels in the UI language."""
    try:
        from config_loader import load_config
        lang = load_config().get("language", "en")
    except Exception:
        lang = "en"
    if lang == "ru":
        return ("Вырезать", "Копировать", "Вставить", "Выделить всё")
    if lang == "uk":
        return ("Вирізати", "Копіювати", "Вставити", "Виділити все")
    return ("Cut", "Copy", "Paste", "Select All")


def enable_paste(entry: ctk.CTkEntry) -> None:
    """Enables paste/copy/select-all in a CTkEntry input field.

    Why this is needed: CTkEntry wraps a plain tk.Entry, and in some
    builds/keyboard layouts Ctrl+V may not reach the
    inner widget (no active binding). Nobody will type an
    API key by hand character by character: pasting from the clipboard MUST
    always work. We add support in two ways:
      1. Explicit Ctrl+V/C/X/A bindings on the inner tk.Entry (._entry):
         they work regardless of the layout because they use physical
         key combinations, not text keysyms.
      2. A right-click context menu (Cut/Copy/Paste/Select All):
         a universal fallback if the shortcuts still do not work
         (for example, because of global hotkey hooks on some systems).
    """
    target = getattr(entry, "_entry", entry)

    def _paste(_event=None):
        try:
            target.event_generate("<<Paste>>")
        except Exception:
            pass
        return "break"

    def _copy(_event=None):
        target.event_generate("<<Copy>>")
        return "break"

    def _cut(_event=None):
        target.event_generate("<<Cut>>")
        return "break"

    def _select_all(_event=None):
        target.select_range(0, "end")
        target.icursor("end")
        return "break"

    # Ctrl+V/C/X/A by PHYSICAL key (keycode = Windows virtual key code), not by character:
    # with the Russian layout Tk gets the keysyms «м»/«с»/«ч»/«ф», and <Control-v> bindings silently do not fire.
    actions = {86: _paste, 67: _copy, 88: _cut, 65: _select_all, 45: None}  # 45 = Insert

    def _ctrl_key(event):
        if event.keycode == 45:  # Ctrl+Insert: copy
            return _copy()
        handler = actions.get(event.keycode)
        return handler() if handler else None

    target.bind("<Control-KeyPress>", _ctrl_key)
    target.bind("<Shift-Insert>", _paste)

    labels = _clipboard_labels()
    menu = tk.Menu(target, tearoff=0)
    menu.add_command(label=labels[0], accelerator="Ctrl+X", command=_cut)
    menu.add_command(label=labels[1], accelerator="Ctrl+C", command=_copy)
    menu.add_command(label=labels[2], accelerator="Ctrl+V", command=_paste)
    menu.add_separator()
    menu.add_command(label=labels[3], accelerator="Ctrl+A", command=_select_all)

    def _popup(event):
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    target.bind("<Button-3>", _popup)


def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    color = color.lstrip("#")
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)


def _blend(c1: str, c2: str, t: float) -> str:
    """Blends two #rrggbb colors: t=0 → c1, t=1 → c2."""
    r1, g1, b1 = _hex_to_rgb(c1)
    r2, g2, b2 = _hex_to_rgb(c2)
    return "#%02x%02x%02x" % (
        round(r1 + (r2 - r1) * t), round(g1 + (g2 - g1) * t), round(b1 + (b2 - b1) * t)
    )


def current_color(pair) -> str:
    """The (light, dark) color for the current CTk mode, for plain tk widgets."""
    if isinstance(pair, str):
        return pair
    return pair[1] if ctk.get_appearance_mode() == "Dark" else pair[0]


class LoadingSpinner(tk.Canvas):
    """Loading animation: rays in a circle with a wave of brightness running over them.

    Drawn on a plain tk.Canvas (no images), so it needs no assets
    and looks the same in the light and dark themes.
    """

    RAYS = 12
    FRAME_MS = 70

    def __init__(self, master, size: int = 120, **kwargs):
        self._bg = current_color(COLOR_BG)
        super().__init__(master, width=size, height=size, bg=self._bg, highlightthickness=0, **kwargs)
        self._size = size
        self._step = 0
        self._job = None
        self._rays: list[int] = []
        import math
        center = size / 2
        inner, outer = size * 0.20, size * 0.44
        width = max(3, round(size / 22))
        for i in range(self.RAYS):
            angle = 2 * math.pi * i / self.RAYS - math.pi / 2
            x1, y1 = center + inner * math.cos(angle), center + inner * math.sin(angle)
            x2, y2 = center + outer * math.cos(angle), center + outer * math.sin(angle)
            self._rays.append(self.create_line(x1, y1, x2, y2, width=width, capstyle="round", fill=self._bg))

    def start(self) -> None:
        if self._job is None:
            self._tick()

    def stop(self) -> None:
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except Exception:
                pass
            self._job = None

    def _tick(self) -> None:
        accent = current_color(ACCENT)
        dim = _blend(self._bg, accent, 0.18)
        for i, ray in enumerate(self._rays):
            # Head of the wave is the brightest ray, the tail fades out smoothly.
            age = (self._step - i) % self.RAYS
            t = max(0.0, 1.0 - age / (self.RAYS * 0.75))
            self.itemconfigure(ray, fill=_blend(dim, accent, t))
        self._step = (self._step + 1) % self.RAYS
        self._job = self.after(self.FRAME_MS, self._tick)

    def destroy(self) -> None:
        self.stop()
        super().destroy()
