"""ui_theme.py: shared palette and theme setup (light/dark) for Pixie's CTk windows.

Used by onboarding (onboarding.py) and the start dashboard (app_shell.py)
so both screens look like one modern minimalist product.
"""

from __future__ import annotations

import tkinter as tk

import customtkinter as ctk

# The window style mirrors the control panel (control_pill.py): a dark macOS-style HUD,
# "islands" with a thin border, pill buttons, an indigo accent, a status dot.
RADIUS = 18                 # island cards
PILL = 100                  # buttons/fields: CTk caps the radius at half the height itself -> a pill
FONT_TITLE = ("Segoe UI Semibold", 26)
FONT_SUBTITLE = ("Segoe UI", 14)
FONT_LABEL = ("Segoe UI Semibold", 13)
FONT_BODY = ("Segoe UI", 12)
FONT_SMALL = ("Segoe UI", 11)
FONT_BUTTON = ("Segoe UI Semibold", 13)

ACCENT = ("#5856d6", "#4846be")          # indigo, like the "Undo" button on the panel
ACCENT_HOVER = ("#4a48c4", "#5856d6")
ACCENT_2 = ("#5856d6", "#a78bfa")        # links
COLOR_SUCCESS = ("#1f9d45", "#30d158")
COLOR_DANGER = ("#e0352b", "#ff453a")
COLOR_DANGER_HOVER = ("#c42b22", "#ff6259")
COLOR_ONLINE = "#30d158"
COLOR_OFFLINE = "#8e8e93"
COLOR_SPEAKING = "#a78bfa"


# (light, dark): color tuples for CTk that switch automatically
# when ctk.set_appearance_mode(...) is called, without rebuilding the window.
COLOR_BG = ("#ececf0", "#121214")
COLOR_CARD = ("#ffffff", "#1c1c1f")      # Pixie panel background
COLOR_TEXT = ("#1c1c1e", "#ebebf0")
COLOR_TEXT_DIM = ("#6e6e73", "#a0a0a6")
COLOR_BORDER = ("#d1d1d6", "#424248")
COLOR_ENTRY = ("#f2f2f5", "#2c2c30")
COLOR_CONTROL = ("#e5e5ea", "#36363b")   # panel buttons
COLOR_CONTROL_HOVER = ("#d8d8de", "#48484e")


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
    t["CTkCheckBox"]["corner_radius"] = 6
    t["CTkSwitch"].update(fg_color=L(COLOR_CONTROL), progress_color=L(ACCENT), button_color=["#ffffff", "#ebebf0"],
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
    t["CTkScrollbar"].update(fg_color="transparent", button_color=L(COLOR_CONTROL),
                             button_hover_color=L(COLOR_CONTROL_HOVER))
    t["CTkSegmentedButton"].update(corner_radius=PILL, border_width=3, fg_color=L(COLOR_CONTROL),
                                   selected_color=L(ACCENT), selected_hover_color=L(ACCENT_HOVER),
                                   unselected_color=L(COLOR_CONTROL), unselected_hover_color=L(COLOR_CONTROL_HOVER),
                                   text_color=["#1c1c1e", "#ebebf0"])
    t["CTkTextbox"].update(corner_radius=12, fg_color=L(COLOR_ENTRY), border_color=L(COLOR_BORDER),
                           text_color=L(COLOR_TEXT))
    t["CTkScrollableFrame"]["label_fg_color"] = L(COLOR_CARD)
    t["DropdownMenu"].update(fg_color=L(COLOR_CARD), hover_color=L(COLOR_CONTROL_HOVER), text_color=L(COLOR_TEXT))
    t["CTkFont"]["Windows"] = {"family": "Segoe UI", "size": 13, "weight": "normal"}


def apply_theme(theme: str) -> None:
    """theme: 'light' | 'dark'. Switches the CTk mode on the fly."""
    ctk.set_appearance_mode("light" if theme == "light" else "dark")
    _install_ctk_theme()


# ---------------------------------------------------------------------------
# Panel-style building blocks
# ---------------------------------------------------------------------------

def card(master, **kwargs) -> ctk.CTkFrame:
    """Island: a dark card with a thin border and large rounding, like the Pixie panel."""
    kwargs.setdefault("fg_color", COLOR_CARD)
    kwargs.setdefault("corner_radius", RADIUS)
    kwargs.setdefault("border_width", 1)
    kwargs.setdefault("border_color", COLOR_BORDER)
    return ctk.CTkFrame(master, **kwargs)


def button(master, text: str = "", kind: str = "primary", height: int = 40, **kwargs) -> ctk.CTkButton:
    """Pill button. kind: primary (indigo) | secondary (like the panel buttons) | ghost | danger | link."""
    styles = {
        "primary": dict(fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#ffffff"),
        "secondary": dict(fg_color=COLOR_CONTROL, hover_color=COLOR_CONTROL_HOVER, text_color=COLOR_TEXT),
        "ghost": dict(fg_color="transparent", hover_color=COLOR_CONTROL, text_color=COLOR_TEXT_DIM),
        "danger": dict(fg_color=COLOR_DANGER, hover_color=COLOR_DANGER_HOVER, text_color="#ffffff"),
        "link": dict(fg_color="transparent", hover_color=COLOR_CONTROL, text_color=ACCENT_2, anchor="w"),
    }
    opts = dict(styles.get(kind, styles["primary"]))
    opts.update(corner_radius=PILL, border_width=0, height=height, font=FONT_BUTTON if kind != "link" else FONT_BODY)
    opts.update(kwargs)
    return ctk.CTkButton(master, text=text, **opts)


def restyle_button(btn: ctk.CTkButton, kind: str) -> None:
    styles = {
        "primary": dict(fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#ffffff"),
        "danger": dict(fg_color=COLOR_DANGER, hover_color=COLOR_DANGER_HOVER, text_color="#ffffff"),
        "secondary": dict(fg_color=COLOR_CONTROL, hover_color=COLOR_CONTROL_HOVER, text_color=COLOR_TEXT),
    }
    btn.configure(**styles[kind])


def option_menu(master, **kwargs) -> ctk.CTkOptionMenu:
    """Drop-down in the style of the panel buttons (colors come from the theme)."""
    for key in ("fg_color", "button_color", "button_hover_color", "corner_radius"):
        kwargs.pop(key, None)
    kwargs.setdefault("height", 34)
    kwargs.setdefault("anchor", "w")
    kwargs.setdefault("font", FONT_BODY)
    kwargs.setdefault("dropdown_font", FONT_BODY)
    return ctk.CTkOptionMenu(master, corner_radius=PILL, **kwargs)


def segmented(master, values: list[str], command=None, **kwargs) -> ctk.CTkSegmentedButton:
    """Pill toggle (theme, modes)."""
    kwargs.setdefault("height", 32)
    kwargs.setdefault("font", FONT_BODY)
    return ctk.CTkSegmentedButton(master, values=values, command=command, corner_radius=PILL, **kwargs)


def section_title(master, text: str) -> ctk.CTkLabel:
    """Island heading: small and muted, like "Recent actions" on the panel."""
    return ctk.CTkLabel(master, text=text, font=FONT_LABEL, text_color=COLOR_TEXT_DIM, anchor="w")


class StatusOrb(tk.Canvas):
    """Status dot with a soft glow: the same one as on the left of the Pixie panel.

    state: offline (gray) | starting (indigo, pulsing) | online (green, breathing) | error (red).
    """

    COLORS = {"offline": COLOR_OFFLINE, "starting": "#5856d6", "online": COLOR_ONLINE, "error": "#ff453a"}

    def __init__(self, master, size: int = 22, bg_pair=None, **kwargs):
        self._bg_pair = bg_pair or COLOR_CARD
        super().__init__(master, width=size, height=size, highlightthickness=0, bd=0,
                         bg=current_color(self._bg_pair), **kwargs)
        self._size = size
        self._state = "offline"
        self._phase = 0.0
        self._job = None
        c = size / 2
        self._glow = self.create_oval(0, 0, size, size, outline="", fill=self["bg"])
        r = size * 0.23
        self._core = self.create_oval(c - r, c - r, c + r, c + r, outline="", fill=COLOR_OFFLINE)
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
            k = 0.4
        c = self._size / 2
        g = self._size * (0.36 + 0.14 * k)
        self.coords(self._glow, c - g, c - g, c + g, c + g)
        self.itemconfigure(self._glow, fill=_blend(bg, color, 0.18 + 0.10 * k))
        self.itemconfigure(self._core, fill=color)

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


def toggle_theme(current: str) -> str:
    new_theme = "dark" if current == "light" else "light"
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
