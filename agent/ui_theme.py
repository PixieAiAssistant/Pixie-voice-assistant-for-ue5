"""ui_theme.py: shared palette and theme setup (light/dark) for Pixie's CTk windows.

Used by onboarding (onboarding.py) and the start dashboard (app_shell.py)
so both screens look like one modern minimalist product.
"""

from __future__ import annotations

import tkinter as tk

import customtkinter as ctk

# The look of the app's windows (the floating control panel has its own style in control_pill.py):
#   * ink and paper: a near-black or warm white ground, soft rounded cards with a hairline edge, a lot of air;
#   * one strong button per screen, in the colour of the text (ivory on ink, ink on paper); the rest is quiet;
#   * violet only marks what is chosen or alive: switches, links, Pixie's aura;
#   * every icon comes from Windows' own icon font (icon()), never an emoji; text is short.
RADIUS = 18                 # cards
PILL = 11                   # buttons, fields, lists: one radius for every control


def _has_font(file_name: str) -> bool:
    import os
    return os.path.isfile(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", file_name))


# Windows 11 has the finer Segoe UI Variable (Tk knows its cuts by these shortened names), Windows 10 plain Segoe UI.
_VARIABLE = _has_font("SegUIVar.ttf")
_UI = "Segoe UI Variable Text" if _VARIABLE else "Segoe UI"
_UI_SEMI = "Segoe UI Variable Text Semibold" if _VARIABLE else "Segoe UI Semibold"
_UI_DISPLAY = "Segoe UI Variable Display Semib" if _VARIABLE else "Segoe UI Semibold"
FONT_HERO = (_UI_DISPLAY, 28)
FONT_TITLE = (_UI_DISPLAY, 24)
FONT_SUBTITLE = (_UI, 14)
FONT_LABEL = (_UI_SEMI, 13)
FONT_BODY = (_UI, 13)
FONT_SMALL = (_UI, 12)
FONT_CAPS = (_UI_SEMI, 12)
FONT_BUTTON = (_UI_SEMI, 13)

ACCENT = ("#5b4fe0", "#7a6cff")
ACCENT_HOVER = ("#4a3fca", "#8f83ff")
ACCENT_SOFT = ("#eceafc", "#262245")     # the chosen row of a list, soft badges
ACCENT_2 = ("#5145cf", "#b1a8ff")        # links
COLOR_SUCCESS = ("#1b7f3b", "#4cd787")
COLOR_WARNING = ("#a86200", "#ffbd59")
COLOR_DANGER = ("#c8322b", "#ff6b62")
COLOR_DANGER_HOVER = ("#a92620", "#ff857d")
COLOR_ONLINE = "#3ddc84"
COLOR_OFFLINE = "#8a8996"
COLOR_SPEAKING = "#a78bfa"


# (light, dark): color tuples for CTk that switch automatically
# when ctk.set_appearance_mode(...) is called, without rebuilding the window.
COLOR_BG = ("#f4f3f0", "#0a0a0d")
COLOR_CARD = ("#ffffff", "#141419")
COLOR_TEXT = ("#17161c", "#f3f1ec")
COLOR_TEXT_DIM = ("#5f5d68", "#a19fac")
COLOR_TEXT_FAINT = ("#76747f", "#7d7b89")
COLOR_BORDER = ("#e6e4de", "#23232b")    # hairlines
COLOR_BORDER_STRONG = ("#d2cfc7", "#3a3945")
COLOR_ENTRY = ("#f7f6f3", "#0f0f14")
COLOR_CONTROL = ("#efede8", "#1f1f27")
COLOR_CONTROL_HOVER = ("#e4e1da", "#2b2b35")
COLOR_INK = ("#17161c", "#f3f1ec")       # the strong button
COLOR_INK_HOVER = ("#34323d", "#ffffff")
COLOR_INK_TEXT = ("#ffffff", "#111015")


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
    t["CTkEntry"].update(corner_radius=PILL, border_width=1, fg_color=L(COLOR_ENTRY), border_color=L(COLOR_BORDER),
                         text_color=L(COLOR_TEXT), placeholder_text_color=L(COLOR_TEXT_DIM))
    for name in ("CTkCheckBox", "CTkRadioButton"):
        t[name].update(fg_color=L(ACCENT), hover_color=L(ACCENT_HOVER), border_color=L(COLOR_BORDER),
                       text_color=L(COLOR_TEXT))
    t["CTkCheckBox"].update(corner_radius=6, border_width=1, border_color=L(COLOR_BORDER_STRONG))
    t["CTkRadioButton"].update(border_width_unchecked=1, border_color=L(COLOR_BORDER_STRONG))
    # No border: an invisible one made the track thinner than its own knob.
    t["CTkSwitch"].update(border_width=0, fg_color=["#cfccc4", "#34343f"], progress_color=L(ACCENT), button_color=["#ffffff", "#ebebf0"],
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
    t["CTkSegmentedButton"].update(corner_radius=PILL, border_width=3, fg_color=L(COLOR_CONTROL),
                                   selected_color=["#ffffff", "#3a3947"], selected_hover_color=["#ffffff", "#44434f"],
                                   unselected_color=L(COLOR_CONTROL), unselected_hover_color=L(COLOR_CONTROL_HOVER),
                                   text_color=L(COLOR_TEXT_DIM))
    t["CTkTextbox"].update(corner_radius=PILL, border_width=1, fg_color=L(COLOR_ENTRY), border_color=L(COLOR_BORDER),
                           text_color=L(COLOR_TEXT))
    t["CTkScrollableFrame"]["label_fg_color"] = L(COLOR_CARD)
    t["DropdownMenu"].update(fg_color=L(COLOR_CARD), hover_color=L(COLOR_CONTROL_HOVER), text_color=L(COLOR_TEXT))
    t["CTkFont"]["Windows"] = {"family": _UI, "size": 13, "weight": "normal"}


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


def plain_title(text: str) -> str:
    """A page title without the emoji at its end: Tk draws it as a black outline."""
    return clean_label(text).rstrip(" \U0001f389\U0001f44b\ufe0f")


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
                top.update_idletasks()     # a size still on its way got lost in the freeze: Tk kept laying out for the old one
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
# One window shape for the whole app: home, settings and the first-run wizard open at the same size,
# with the same frame (the title bar takes the window's background colour, rounded corners, a hairline edge).
# ---------------------------------------------------------------------------
APP_W, APP_H = 960, 680          # logical px: Pixie's panel on the left, the page on the right
APP_MIN_W, APP_MIN_H = 800, 480
SIDE_W = 276                     # the panel on the left
APP_PAD_X = 20                   # the margin around both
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
        for attr, pair in ((34, COLOR_BORDER_STRONG), (35, COLOR_BG), (36, COLOR_TEXT_FAINT)):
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
    # bg_color too: a 1 px high CTkFrame draws no body of its own, and the line was not seen at all.
    line = ctk.CTkFrame(master, height=1, corner_radius=0, fg_color=COLOR_BORDER, bg_color=COLOR_BORDER)
    line.pack(fill="x", padx=padx)
    return line


def caps(master, text: str) -> ctk.CTkLabel:
    """A caption above a group."""
    return ctk.CTkLabel(master, text=clean_label(text), font=FONT_CAPS, text_color=COLOR_TEXT_DIM, anchor="w", height=18)


def autowrap(label: ctk.CTkLabel, pad: int = 0, minimum: int = 120) -> ctk.CTkLabel:
    """Wraps a label at the width of its container (a fixed wraplength overflows narrow windows and cuts
    words off). The container's width, not the label's own: the label shrinks when it wraps, so listening to
    the label itself would wrap it narrower and narrower."""
    parent = label.master
    state = {"width": 0}
    if label.cget("height") == 28:              # CTk's default is taller than a line and left odd gaps under titles
        label.configure(height=18)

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
        "primary": dict(fg_color=COLOR_INK, hover_color=COLOR_INK_HOVER, text_color=COLOR_INK_TEXT,
                        text_color_disabled=("#a3a1aa", "#6b6a74")),
        "secondary": dict(fg_color=COLOR_CONTROL, hover_color=COLOR_CONTROL_HOVER, text_color=COLOR_TEXT),
        "ghost": dict(fg_color="transparent", hover_color=COLOR_CONTROL, text_color=COLOR_TEXT_DIM),
        "danger": dict(fg_color=COLOR_DANGER, hover_color=COLOR_DANGER_HOVER, text_color="#ffffff"),
        "link": dict(fg_color="transparent", hover_color=COLOR_CONTROL, text_color=ACCENT_2, anchor="w"),
    }.get(kind) or {}


def button(master, text: str = "", kind: str = "primary", height: int = 38, icon_name: str = "", **kwargs) -> ctk.CTkButton:
    """kind: primary (the strong one) | secondary | ghost | danger | link."""
    opts = dict(_button_style(kind) or _button_style("primary"))
    opts.update(corner_radius=PILL, border_width=0, height=height, font=FONT_BUTTON if kind != "link" else FONT_BODY)
    if icon_name:
        opts.update(image=icon(icon_name, 15, opts["text_color"]), compound="left")
    opts.update(kwargs)
    return ctk.CTkButton(master, text=clean_label(text), **opts)


def restyle_button(btn: ctk.CTkButton, kind: str, icon_name: str = "") -> None:
    style = {k: v for k, v in _button_style(kind).items() if k != "anchor"}
    if icon_name:
        style["image"] = icon(icon_name, 15, style["text_color"])
    btn.configure(**style)


def option_menu(master, **kwargs) -> ctk.CTkOptionMenu:
    """Drop-down in the style of the panel buttons (colors come from the theme)."""
    for key in ("fg_color", "button_color", "button_hover_color", "corner_radius"):
        kwargs.pop(key, None)
    kwargs.setdefault("height", 38)
    kwargs.setdefault("anchor", "w")
    # CTk's default grows the menu to its longest item: a long microphone name pushed the field (and the
    # window's content) past the right edge. A fixed width clips the text inside the field instead.
    kwargs.setdefault("dynamic_resizing", False)
    kwargs.setdefault("font", FONT_BODY)
    kwargs.setdefault("dropdown_font", FONT_BODY)
    return _PopupOptionMenu(master, corner_radius=PILL, **kwargs)


class _PopupOptionMenu(ctk.CTkOptionMenu):
    """CTkOptionMenu whose list is Pixie's own popup instead of the native Win32 menu.

    The native menu (CTk's DropdownMenu is a tk.Menu) had a white system border, square corners and
    edge-to-edge rows. This popup is a rounded card in the theme's colours: rows with hover, the current
    value highlighted, a scrolled list when there are many values, and it closes on Esc, a
    click outside, or when the window moves.
    """

    MAX_ROWS = 9
    ROW_H = 36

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

    def _draw(self, no_color_updates=False):
        """A thin chevron instead of CTk's thick tick."""
        super()._draw(no_color_updates)
        try:
            from PIL import ImageTk
            scale = float(self._get_widget_scaling() or 1.0)
            colour = self._apply_appearance_mode(COLOR_TEXT_DIM)
            size = round(11 * scale)
            if getattr(self, "_chevron_key", None) != (colour, size):
                glyph = _glyph("down", colour)
                if glyph is None:
                    return
                from PIL import Image
                self._chevron = ImageTk.PhotoImage(glyph.resize((size, size), Image.LANCZOS), master=self)
                self._chevron_key = (colour, size)
            self._canvas.itemconfigure("dropdown_arrow", state="hidden")
            self._canvas.delete("pixie_chevron")
            self._canvas.create_image(self._apply_widget_scaling(self._current_width - 19),
                                      self._apply_widget_scaling(self._current_height / 2), image=self._chevron,
                                      tags="pixie_chevron")
        except Exception:            # another CustomTkinter version: its own arrow
            self._canvas.itemconfigure("dropdown_arrow", state="normal")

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
        card_bg = "#1a1a21" if dark else "#ffffff"
        edge = current_color(COLOR_BORDER_STRONG)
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
        # CTkButton keeps half its height free on both sides of the text; five brand names in a narrow window lost
        # their first and last letters to it («laude Code», «OpenRoute»). The capsule's ends need only a few pixels.
        for item in self._buttons_dict.values():
            self._tighten(item)
        self._keep_edge(list(self._buttons_dict.values())[-1])

    @staticmethod
    def _tighten(item) -> None:
        original = item._create_grid

        def create_grid():
            original()
            side = item._apply_widget_scaling(5)
            item.grid_columnconfigure((0, 4), minsize=side)

        item._create_grid = create_grid
        create_grid()

    def _keep_edge(self, item) -> None:
        original = item._draw

        def draw(*args, **kwargs):
            original(*args, **kwargs)
            self._clear_edge()

        item._draw = draw
        self._clear_edge()

    def _draw(self, no_color_updates=False):
        super()._draw(no_color_updates)
        self._clear_edge()

    def _clear_edge(self) -> None:
        """At 125/150 % the last button's drawing ends a pixel before its canvas does, and the canvas is the colour of
        the bar: that pixel was a stray line at the right end. Give it the colour behind the bar instead."""
        buttons = list(getattr(self, "_buttons_dict", {}).values())
        if buttons:
            buttons[-1]._canvas.configure(bg=self._apply_appearance_mode(self._bg_color))

    def _unselect_button_by_value(self, value):
        super()._unselect_button_by_value(value)
        if value in self._buttons_dict:
            self._buttons_dict[value].configure(text_color=self._sb_text_color)

    def _select_button_by_value(self, value):
        super()._select_button_by_value(value)
        self._buttons_dict[value].configure(text_color=COLOR_TEXT)

    def set(self, value, *args, **kwargs):
        return super().set(self._to_clean.get(value, value), *args, **kwargs)

    def get(self):
        shown = super().get()
        return self._to_orig.get(shown, shown)


def segmented(master, values: list[str], command=None, **kwargs) -> ctk.CTkSegmentedButton:
    """Capsule toggle (theme, modes)."""
    kwargs.setdefault("height", 38)
    kwargs.setdefault("font", FONT_BODY)
    return _Segmented(master, values=values, command=command, corner_radius=PILL, **kwargs)


class ScrollArea(ctk.CTkScrollableFrame):
    """Transparent scrollable column that follows live light/dark switches.

    CustomTkinter registers a CTkScrollableFrame for light/dark switches but never repaints its
    canvas, so the area around the content would keep the old theme's colour. This subclass
    recolours it (the frame is transparent: the canvas shows the window background).
    The thin scrollbar is seen only while there is something to scroll. scrollbar=False drops it altogether: the
    column still scrolls with the mouse wheel.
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
            self._scrollbar.configure(command=self._on_scrollbar, width=12)
            self._parent_canvas.configure(yscrollcommand=self._on_view)
        except Exception:
            pass
        self._bar_needed = None

    def _on_view(self, first, last) -> None:
        self._scrollbar.set(first, last)
        needed = float(first) > 0.0 or float(last) < 1.0
        if needed != self._bar_needed:
            self._bar_needed = needed
            self._scrollbar.configure(button_color=COLOR_BORDER_STRONG if needed else COLOR_BG,
                                      button_hover_color=COLOR_TEXT_FAINT if needed else COLOR_BG)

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
            back = "#2a2a33" if dark else "#201f26"
            tk.Label(tip, text=text, font=(_UI, 9), justify="left", bg=back, fg="#f3f1ec", padx=11, pady=7,
                     wraplength=round(340 * float(ctk.ScalingTracker.get_window_scaling(self.widget.winfo_toplevel())
                                                  or 1.0))).pack()
            tip.update_idletasks()
            _round_window(tip, back)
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
    """A lamp: a flat dot with a soft halo. Drawn 4× and scaled down, so it is smooth at any size and DPI."""
    from PIL import Image, ImageDraw, ImageFilter
    side = size * 4
    c, rgb = side / 2, _hex_to_rgb(color)
    base = Image.new("RGBA", (side, side), _hex_to_rgb(bg) + (255,))
    if lit:
        halo = Image.new("RGBA", (side, side), rgb + (0,))
        r = side * (0.30 + 0.10 * glow)
        ImageDraw.Draw(halo).ellipse((c - r, c - r, c + r, c + r), fill=rgb + (int(50 + 80 * glow),))
        base.alpha_composite(halo.filter(ImageFilter.GaussianBlur(side * 0.06)))
    r = side * 0.2
    ImageDraw.Draw(base).ellipse((c - r, c - r, c + r, c + r), fill=rgb + (255,))
    return base.convert("RGB").resize((size, size), Image.LANCZOS)


class StatusOrb(tk.Canvas):
    """Status dot with a soft glow: the same one as on the left of the Pixie panel.

    state: offline (gray) | starting (indigo, pulsing) | online (green, breathing) | error (red).
    `size` is in logical pixels (scaled by the window's DPI). Drawn with Pillow (antialiased); plain canvas
    ovals are the fallback when Pillow is missing.
    """

    COLORS = {"offline": COLOR_OFFLINE, "starting": "#7a6cff", "online": COLOR_ONLINE, "error": "#ff5a50"}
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


def theme_toggle_icon(px: int = 16):
    """One CTkImage for the theme button: a moon in light mode, a sun in dark mode (CTk swaps them itself)."""
    moon, sun = _glyph("moon", COLOR_TEXT[0]), _glyph("sun", COLOR_TEXT[1])
    return ctk.CTkImage(light_image=moon, dark_image=sun, size=(px, px)) if moon and sun else None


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


# ---------------------------------------------------------------------------
# Icons: Windows' own icon font (Segoe Fluent Icons on 11, Segoe MDL2 Assets on 10; the same code points)
# ---------------------------------------------------------------------------
_CODES = {
    "home": 0xE80F, "settings": 0xE713, "play": 0xE768, "stop": 0xE71A, "power": 0xE7E8, "globe": 0xE774, "mic": 0xE720,
    "speaker": 0xE767, "folder": 0xE8B7, "document": 0xE8A5, "key": 0xE8D7, "eye": 0xE7B3, "eye_off": 0xED1A,
    "star": 0xE734, "sun": 0xE706, "moon": 0xE708, "down": 0xE70D, "back": 0xE72B, "check": 0xE73E, "person": 0xE77B,
    "smile": 0xE76E, "game": 0xE7FC, "robot": 0xE99A, "box": 0xE7B8, "palette": 0xE790, "link": 0xE71B, "picture": 0xE91B,
    "pointer": 0xE7C9, "keyboard": 0xE765, "refresh": 0xE72C, "window": 0xE8A7, "info": 0xE946, "download": 0xE896,
    "idea": 0xEA80, "monitor": 0xE7F4,
}
_GLYPHS: dict = {}


def _glyph(name: str, colour: str, side: int = 96):
    """An icon as a side×side RGBA picture; None when the font is not there."""
    key = (name, colour, side)
    if key not in _GLYPHS:
        picture = None
        try:
            import os
            from PIL import Image, ImageDraw, ImageFont
            fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
            path = next(p for p in (os.path.join(fonts, f) for f in ("SegoeIcons.ttf", "segmdl2.ttf")) if os.path.isfile(p))
            picture = Image.new("RGBA", (side, side), _hex_to_rgb(colour) + (0,))
            ImageDraw.Draw(picture).text((side / 2, side / 2), chr(_CODES[name]), font=ImageFont.truetype(path, round(side * 0.96)),
                                         fill=_hex_to_rgb(colour) + (255,), anchor="mm")
        except Exception:
            picture = None
        _GLYPHS[key] = picture
    return _GLYPHS[key]


def icon(name: str, size: int = 16, colour=None):
    """A CTkImage that follows the theme; None (no picture) without the icon font."""
    pair = colour or COLOR_TEXT
    pair = (pair, pair) if isinstance(pair, str) else pair
    light, dark = _glyph(name, pair[0]), _glyph(name, pair[1])
    return ctk.CTkImage(light_image=light, dark_image=dark, size=(size, size)) if light and dark else None


def icon_tile(master, name: str = "", image=None, size: int = 38) -> ctk.CTkLabel:
    """The rounded square with an icon at the left of a card's heading."""
    return _picture_label(master, lambda dark: _tile(name, dark), size) if image is None else ctk.CTkLabel(
        master, text="", image=image, width=size, height=size)


def _tile(name: str, dark: int, side: int = 152):
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    ImageDraw.Draw(img).rounded_rectangle((1, 1, side - 2, side - 2), radius=side * 0.29,
                                          fill=_hex_to_rgb(ACCENT_SOFT[dark]) + (255,))
    if name=="asset_cube":
        draw=ImageDraw.Draw(img)
        ink=_hex_to_rgb(ACCENT_2[dark])+(255,)
        def line(*points):
            draw.line([(round(x*side),round(y*side)) for x,y in points],fill=ink,
                      width=max(2,round(side*.032)),joint="curve")
        line((.5,.24),(.72,.37),(.72,.63),(.5,.76),(.28,.63),(.28,.37),(.5,.24))
        line((.28,.37),(.5,.5),(.72,.37))
        line((.5,.5),(.5,.76))
        return img
    glyph = _glyph(name, ACCENT_2[dark]) if name else None
    if glyph is not None:
        inner = round(side * 0.46)
        img.alpha_composite(glyph.resize((inner, inner), Image.LANCZOS), ((side - inner) // 2, (side - inner) // 2))
    return img


def _picture_label(master, draw, size: int) -> ctk.CTkLabel:
    """A label with a picture drawn for each theme (draw(0) light, draw(1) dark)."""
    try:
        image = ctk.CTkImage(light_image=draw(0), dark_image=draw(1), size=(size, size))
    except Exception:
        image = None
    return ctk.CTkLabel(master, text="", image=image, width=size, height=size)


def badge(master, text: str, state: str = "active", size: int = 26) -> ctk.CTkLabel:
    """The round number of a step: active | done (a tick) | pending."""
    def draw(dark: int):
        from PIL import Image, ImageDraw, ImageFont
        import os
        side = size * 5
        img = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        pen = ImageDraw.Draw(img)
        fill, ink = {"active": (COLOR_INK, COLOR_INK_TEXT), "done": (ACCENT_SOFT, ACCENT_2)}.get(
            state, (COLOR_CONTROL, COLOR_TEXT_FAINT))
        pen.ellipse((2, 2, side - 3, side - 3), fill=_hex_to_rgb(fill[dark]) + (255,))
        if state == "done":
            width = round(side * 0.075)
            pen.line([(side * 0.31, side * 0.52), (side * 0.45, side * 0.655), (side * 0.70, side * 0.37)],
                     fill=_hex_to_rgb(ink[dark]) + (255,), width=width, joint="curve")
        else:
            font = ImageFont.truetype(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "seguisb.ttf"),
                                      round(side * 0.5))
            pen.text((side / 2, side / 2), text, font=font, fill=_hex_to_rgb(ink[dark]) + (255,), anchor="mm")
        return img
    label = _picture_label(master, draw, size)
    if label.cget("image") is None:
        label.configure(text="✓" if state == "done" else text)
    return label


# ---------------------------------------------------------------------------
# Building blocks of the pages
# ---------------------------------------------------------------------------

def card_head(card_frame, icon_name: str, title: str, image=None):
    """The heading of a card: an icon, the title with room for a line under it, and room for a control on the right.
    Returns (text column, right slot)."""
    head = ctk.CTkFrame(card_frame, fg_color="transparent")
    head.pack(fill="x", padx=18, pady=14)
    icon_tile(head, icon_name, image).pack(side="left", padx=(0, 14))
    right = ctk.CTkFrame(head, fg_color="transparent", width=1, height=1)
    right.pack(side="right", padx=(14, 0))
    texts = ctk.CTkFrame(head, fg_color="transparent")
    texts.pack(side="left", fill="x", expand=True)
    ctk.CTkLabel(texts, text=clean_label(title), font=(_UI_SEMI, 14), text_color=COLOR_TEXT, anchor="w", height=20).pack(
        anchor="w", fill="x")
    return texts, right


def form_row(master, label: str, hint: str = "", first: bool = False, wide: bool = False) -> ctk.CTkFrame:
    """A line of a form: the label (and a hint) on the left, the returned frame for the control on the right.
    wide=True puts the control under the label, over the whole width."""
    if not first:
        hairline(master, padx=0)
    row = ctk.CTkFrame(master, fg_color="transparent")
    row.pack(fill="x", pady=13)
    if not wide:
        row.grid_columnconfigure(0, weight=5, uniform="form")
        row.grid_columnconfigure(1, weight=7, uniform="form")
    left = ctk.CTkFrame(row, fg_color="transparent")
    right = ctk.CTkFrame(row, fg_color="transparent")
    if wide:
        left.pack(fill="x")
        right.pack(fill="x", pady=(9, 0))
    else:
        left.grid(row=0, column=0, sticky="ew", padx=(0, 18))
        right.grid(row=0, column=1, sticky="ew")
    autowrap(ctk.CTkLabel(left, text=clean_label(label), font=FONT_LABEL, text_color=COLOR_TEXT, anchor="w", justify="left",
                          height=20)).pack(anchor="w", fill="x")
    if hint:
        autowrap(ctk.CTkLabel(left, text=hint, font=FONT_SMALL, text_color=COLOR_TEXT_DIM, anchor="w",
                              justify="left")).pack(anchor="w", fill="x", pady=(2, 0))
    return right


def secret_toggle(master, entry: ctk.CTkEntry, tip: str, variable) -> ctk.CTkButton:
    """The eye next to a key field: shows and hides what is typed."""
    def flip():
        variable.set(not variable.get())
        entry.configure(show="" if variable.get() else "•")
        eye.configure(image=icon("eye_off" if variable.get() else "eye", 16, COLOR_TEXT_DIM))
    eye = icon_button(master, "eye", flip, tip)
    return eye


def icon_button(master, name: str, command, tip="", size: int = 38, colour=None, **kwargs) -> ctk.CTkButton:
    """A square button with an icon only; the tooltip says what it does."""
    picture = kwargs.pop("image", None) or icon(name, 16, colour or COLOR_TEXT_DIM)
    options = dict(fg_color=COLOR_CONTROL, hover_color=COLOR_CONTROL_HOVER, text_color=COLOR_TEXT)
    options.update(kwargs)
    made = ctk.CTkButton(master, text="" if picture else "•", image=picture, width=size, height=size, corner_radius=PILL,
                         border_width=0, command=command, **options)
    if tip:
        Tooltip(made, tip)
    return made


def nav_button(master, name: str, text: str, command, colour=None) -> ctk.CTkButton:
    """A line of the menu in the left panel."""
    return ctk.CTkButton(master, text="  " + clean_label(text), image=icon(name, 16, colour or COLOR_TEXT_DIM), compound="left",
                         anchor="w", height=38, corner_radius=PILL, border_width=0, font=FONT_BODY, fg_color="transparent",
                         hover_color=COLOR_CONTROL, text_color=colour or COLOR_TEXT, command=command)


def switch(master, variable, command) -> ctk.CTkSwitch:
    """The app's switch, one size everywhere."""
    made = ctk.CTkSwitch(master, text="", variable=variable, width=38, height=22, switch_width=38, switch_height=22,
                         progress_color=ACCENT, command=command)
    made.grid_columnconfigure(1, minsize=0)      # CTk's gap before the (empty) text pushed the switch off the edge
    try:
        made._text_label.grid_remove()
    except AttributeError:
        pass
    return made


def hint(master, text) -> ctk.CTkLabel:
    """A small "i" right after a caption; the explanation is its tooltip."""
    picture = icon("info", 13, COLOR_TEXT_FAINT)
    mark = ctk.CTkLabel(master, text="" if picture else "ⓘ", image=picture, width=18, height=18, font=FONT_SMALL,
                        text_color=COLOR_TEXT_FAINT)
    mark.pack(side="left", padx=(5, 0))
    Tooltip(mark, text)
    return mark


def picker_button(master, text: str, command, dim: bool = False) -> ctk.CTkButton:
    """Looks like option_menu, opens a searchable list of its own."""
    made = ctk.CTkButton(master, text=text, height=38, corner_radius=PILL, border_width=0, anchor="w", font=FONT_BODY,
                         fg_color=COLOR_CONTROL, hover_color=COLOR_CONTROL_HOVER,
                         text_color=COLOR_TEXT_DIM if dim else COLOR_TEXT, command=command)
    picture = icon("down", 11, COLOR_TEXT_DIM)
    arrow = ctk.CTkLabel(made, text="" if picture else "▾", image=picture, width=14, height=14, fg_color="transparent")
    arrow.place(relx=1.0, x=-12, rely=0.5, anchor="e")
    arrow.bind("<Button-1>", lambda _e: made.invoke())
    return made


class ChoiceGrid(ctk.CTkFrame):
    """A few answers as tiles instead of a drop-down: all of them are seen at once."""

    def __init__(self, master, labels: dict[str, str], command, columns: int = 2) -> None:
        super().__init__(master, fg_color="transparent")
        self._tiles: dict[str, ctk.CTkButton] = {}
        for i in range(columns):
            self.grid_columnconfigure(i, weight=1, uniform="choice")
        for i, (key, text) in enumerate(labels.items()):
            tile = ctk.CTkButton(self, text=clean_label(text), height=46, width=60, corner_radius=14, border_width=1,
                                 anchor="w", font=FONT_BODY, hover_color=COLOR_CONTROL, text_color=COLOR_TEXT,
                                 border_spacing=8, command=lambda k=key: command(k))
            column = i % columns
            tile.grid(row=i // columns, column=column, sticky="ew", pady=(0, 10),
                      padx=(0 if column == 0 else 5, 0 if column == columns - 1 else 5))
            self._tiles[key] = tile
        tk.Misc.bind(self, "<Configure>", self._wrap, "+")

    def _wrap(self, _event=None) -> None:
        """A long answer takes two lines instead of running into the edge."""
        for tile in self._tiles.values():
            label = getattr(tile, "_text_label", None)
            if label is not None and tile.winfo_width() > 1:
                label.configure(wraplength=max(80, tile.winfo_width() - round(34 * float(tile._get_widget_scaling()))),
                                justify="left")

    def set(self, key: str) -> None:
        for name, tile in self._tiles.items():
            on = name == key
            tile.configure(border_width=2 if on else 1, border_color=ACCENT if on else COLOR_BORDER,
                           fg_color=ACCENT_SOFT if on else COLOR_CARD, font=FONT_LABEL if on else FONT_BODY)


class ThemeTiles(ctk.CTkFrame):
    """System / light / dark as three small pictures of the window."""

    def __init__(self, master, labels: dict[str, str], command) -> None:
        super().__init__(master, fg_color="transparent")
        self._tiles: dict[str, ctk.CTkButton] = {}
        for i, (key, text) in enumerate(labels.items()):
            self.grid_columnconfigure(i, weight=1, uniform="tile")
            try:
                picture = ctk.CTkImage(self._preview(key), size=(132, 84))
            except Exception:
                picture = None
            tile = ctk.CTkButton(self, text=clean_label(text), image=picture, compound="top", height=136, width=60,
                                 corner_radius=16, border_width=1, font=FONT_BODY, fg_color=COLOR_CARD,
                                 hover_color=COLOR_CONTROL, text_color=COLOR_TEXT, command=lambda k=key: command(k))
            tile.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 6, 0 if i == len(labels) - 1 else 6))
            self._tiles[key] = tile

    def set(self, key: str) -> None:
        for name, tile in self._tiles.items():
            tile.configure(border_width=2 if name == key else 1, border_color=ACCENT if name == key else COLOR_BORDER)

    @staticmethod
    def _preview(key: str):
        from PIL import Image, ImageDraw
        w, h = 528, 336

        def window(dark: int):
            img = Image.new("RGB", (w, h), COLOR_BG[dark])
            pen = ImageDraw.Draw(img)
            pen.rounded_rectangle((26, 26, 176, h - 26), 26, fill=COLOR_CARD[dark], outline=COLOR_BORDER_STRONG[dark], width=3)
            pen.ellipse((66, 60, 136, 130), fill=ACCENT[dark])
            pen.rounded_rectangle((50, 166, 152, 200), 14, fill=COLOR_INK[dark])
            for y in (26, 128, 230):
                pen.rounded_rectangle((200, y, w - 26, y + 80), 22, fill=COLOR_CARD[dark], outline=COLOR_BORDER_STRONG[dark],
                                      width=3)
                pen.rounded_rectangle((224, y + 32, 350, y + 48), 8, fill=COLOR_BORDER_STRONG[dark])
            return img

        img = window(1 if key == "dark" else 0)
        if key == "system":
            half = Image.new("L", (w, h), 0)
            ImageDraw.Draw(half).polygon([(w * 0.62, 0), (w, 0), (w, h), (w * 0.38, h)], fill=255)
            img.paste(window(1), (0, 0), half)
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), 30, fill=255)
        img.putalpha(mask)
        return img


def ask(window, title: str, text: str, choices, icon_name: str = "info"):
    """A question in Pixie's own style instead of the grey Windows box. choices: [(value, label, kind)…], the last one is
    Enter; Esc and closing give None."""
    result = {"value": None}
    pop = tk.Toplevel(window)
    pop.withdraw()
    pop.overrideredirect(True)
    pop.transient(window)
    pop.configure(bg=current_color(COLOR_CARD))
    box = ctk.CTkFrame(pop, fg_color=COLOR_CARD, corner_radius=0)
    box.pack(fill="both", expand=True)
    icon_tile(box, icon_name, size=44).pack(pady=(26, 14))
    ctk.CTkLabel(box, text=clean_label(title), font=(_UI_DISPLAY, 19), text_color=COLOR_TEXT, wraplength=340).pack(padx=30)
    ctk.CTkLabel(box, text=text, font=FONT_BODY, text_color=COLOR_TEXT_DIM, wraplength=340, justify="center").pack(
        padx=30, pady=(8, 22))

    def finish(value=None):
        result["value"] = value
        try:
            pop.grab_release()
            pop.destroy()
        except tk.TclError:
            pass

    for value, label, kind in reversed(choices):
        button(box, label, kind, width=340, command=lambda v=value: finish(v)).pack(fill="x", padx=26, pady=(0, 8))
    ctk.CTkFrame(box, fg_color="transparent", height=14, width=1).pack()
    place_over(pop, window)
    pop.bind("<Escape>", lambda _e: finish())
    pop.bind("<Return>", lambda _e: finish(choices[-1][0]))
    pop.grab_set()
    pop.focus_force()
    window.wait_window(pop)
    return result["value"]


def place_over(pop, window) -> None:
    """Shows a borderless window over the middle of another one, inside the screen."""
    pop.update_idletasks()
    w, h = pop.winfo_reqwidth(), pop.winfo_reqheight()
    left, top, right, bottom = _work_area(window)
    x = max(left, min(window.winfo_rootx() + (window.winfo_width() - w) // 2, right - w))
    y = max(top, min(window.winfo_rooty() + (window.winfo_height() - h) // 2, bottom - h))
    pop.geometry(f"{w}x{h}+{x}+{y}")
    pop.deiconify()
    _round_window(pop, current_color(COLOR_BORDER_STRONG), large=True)
    pop.lift()


# ---------------------------------------------------------------------------
# Pixie's aura: the sphere of light in the left panel. It also shows her state.
# ---------------------------------------------------------------------------
_AURAS = {                  # base of the sphere, its lights
    "online": ("#1c1452", ("#8b5cff", "#3f7dff", "#5ee7ff", "#ff7ad1")),
    "error": ("#3c0f1c", ("#ff5a50", "#ff9a5c", "#c23a6b", "#ff7a90")),
}


def aura_image(size: int, state: str, phase: float, bg: str):
    """One frame: soft lights drifting inside a glass sphere with a glow around it. phase 0..1 is one full loop."""
    import math
    from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter
    base, lights = _AURAS["error" if state == "error" else "online"]
    small = 112                                            # the lights are blurred anyway: a small picture is enough
    ball = Image.new("RGB", (small, small), base)
    for i, colour in enumerate(lights):
        turn = 2 * math.pi * (phase * (1 if i % 2 == 0 else -1) + i / len(lights))
        x = small * (0.5 + 0.27 * math.cos(turn))
        y = small * (0.5 + 0.25 * math.sin(turn + i * 0.7))
        r = small * (0.29 + 0.04 * math.sin(2 * math.pi * phase + i))
        layer = Image.new("RGB", (small, small), "#000000")
        ImageDraw.Draw(layer).ellipse((x - r, y - r, x + r, y + r), fill=colour)
        ball = ImageChops.screen(ball, layer.filter(ImageFilter.GaussianBlur(small * 0.13)))
    shade = Image.new("L", (small, small), 0)              # darker towards the lower right: a sphere, not a disc
    ImageDraw.Draw(shade).ellipse((-small * 0.12, -small * 0.16, small * 0.92, small * 0.88), fill=255)
    shade = shade.filter(ImageFilter.GaussianBlur(small * 0.16)).point(lambda v: 120 + v * 135 // 255)
    ball = ImageChops.multiply(ball, Image.merge("RGB", (shade,) * 3))
    if state == "offline":
        ball = ImageEnhance.Brightness(ImageEnhance.Color(ball).enhance(0.72)).enhance(0.86)
    side = size * 2
    d = round(side * 0.64)
    ball = ball.resize((d, d), Image.BICUBIC).convert("RGBA")
    mask = Image.new("L", (d * 2, d * 2), 0)
    ImageDraw.Draw(mask).ellipse((2, 2, d * 2 - 3, d * 2 - 3), fill=255)
    mask = mask.resize((d, d), Image.LANCZOS)
    gloss = Image.new("L", (d, d), 0)                      # the light on the glass and the thin rim
    pen = ImageDraw.Draw(gloss)
    pen.ellipse((d * 0.20, d * 0.07, d * 0.70, d * 0.36), fill=85)
    gloss = gloss.filter(ImageFilter.GaussianBlur(d * 0.05))
    ImageDraw.Draw(gloss).ellipse((3, 3, d - 4, d - 4), outline=95, width=max(2, round(d * 0.008)))
    ball.alpha_composite(Image.merge("RGBA", (Image.new("L", (d, d), 255),) * 3 + (gloss.filter(ImageFilter.GaussianBlur(1.2)),)))
    ball.putalpha(mask)
    canvas = Image.new("RGBA", (side, side), _hex_to_rgb(bg) + (255,))
    breath = 0.5 + 0.5 * math.sin(2 * math.pi * phase * 2)
    dark = sum(_hex_to_rgb(bg)) < 380
    strength = {"offline": 38, "error": 80}.get(state, 78 + 34 * breath) * (1.0 if dark else 0.75)
    glow = Image.new("L", (small, small), 0)
    r = small * 0.33
    ImageDraw.Draw(glow).ellipse((small / 2 - r, small / 2 - r + 2, small / 2 + r, small / 2 + r + 2), fill=round(strength))
    glow = glow.filter(ImageFilter.GaussianBlur(small * 0.065)).resize((side, side), Image.BICUBIC)
    canvas.alpha_composite(Image.merge("RGBA", [Image.new("L", (side, side), v) for v in _hex_to_rgb(lights[0])] + [glow]))
    canvas.alpha_composite(ball, ((side - d) // 2, (side - d) // 2))
    return canvas.convert("RGB").resize((size, size), Image.LANCZOS)


class Aura(tk.Canvas):
    """state: offline (still) | starting (fast) | online (slow) | error (red, still). Frames are drawn once and kept; nothing
    is drawn while the window is minimised."""

    FRAMES = 60
    TICK_MS = {"starting": 40, "online": 95}

    def __init__(self, master, size: int = 200, bg_pair=None) -> None:
        self._bg_pair = bg_pair or COLOR_CARD
        try:
            self._scale = float(ctk.ScalingTracker.get_widget_scaling(master) or 1.0)
        except Exception:
            self._scale = 1.0
        self._px = round(size * self._scale)
        super().__init__(master, width=self._px, height=self._px, highlightthickness=0, bd=0, bg=current_color(self._bg_pair))
        self._state, self._step, self._job, self._photos = "offline", 0, None, {}
        self._item = self.create_image(self._px // 2, self._px // 2)
        self._draw()

    def set_state(self, state: str) -> None:
        state = state if state in ("offline", "starting", "online", "error") else "offline"
        if state != self._state and {state, self._state} != {"starting", "online"}:
            self._photos.clear()
        self._state = state
        self._draw()
        if state in self.TICK_MS and self._job is None:
            self._job = self.after(self.TICK_MS[state], self._tick)

    def resize(self, size: int) -> None:
        px = round(size * self._scale)
        if abs(px - self._px) < 6:
            return
        self._px = px
        self._photos.clear()
        self.configure(width=px, height=px)
        self.coords(self._item, px // 2, px // 2)
        self._draw()

    def _draw(self) -> None:
        bg = current_color(self._bg_pair)
        self.configure(bg=bg)
        state = "online" if self._state == "starting" else self._state
        step = self._step if self._state in self.TICK_MS else 0
        key = (state, step, bg)
        if key not in self._photos:
            try:
                from PIL import ImageTk
                if self._photos and next(iter(self._photos))[2] != bg:
                    self._photos.clear()
                self._photos[key] = ImageTk.PhotoImage(aura_image(self._px, state, step / self.FRAMES, bg), master=self)
            except Exception:              # no Pillow: a plain disc
                self.delete("plain")
                c, r = self._px / 2, self._px * 0.3
                self.create_oval(c - r, c - r, c + r, c + r, outline="", fill=current_color(ACCENT), tags="plain")
                return
        self.itemconfigure(self._item, image=self._photos[key])

    def _tick(self) -> None:
        self._job = None
        if self._state not in self.TICK_MS:
            return
        if self.winfo_viewable():
            self._step = (self._step + 1) % self.FRAMES
            self._draw()
        self._job = self.after(self.TICK_MS[self._state] if self.winfo_viewable() else 500, self._tick)

    def destroy(self) -> None:
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except Exception:
                pass
            self._job = None
        super().destroy()
