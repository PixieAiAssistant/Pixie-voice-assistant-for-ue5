"""Cursor control in the app's windows: the switch on the home screen, the question before installing, the setup step."""

from __future__ import annotations

import tkinter as tk

import customtkinter as ctk

import cursor_setup
import ui_theme as theme
from config_loader import load_config, update_config
from localization import _ as _loc

POLL_MS = 300


def cursor_icon(size: int = 26, tile: bool = False):
    """Pixie's own cursor as a picture: the same drawing the user will see on the screen. tile=True puts it on the
    rounded square the other cards' icons have."""
    try:
        from ghost_cursor import render
        image = render("move", 0.0, 4.0)
        image = image.crop(image.getbbox())
        if tile:
            from PIL import Image
            side = 152
            image = image.convert("RGBA").resize((side // 2, side // 2), Image.LANCZOS)
            pair = [theme._tile("", dark, side) for dark in (0, 1)]
            for back in pair:
                back.alpha_composite(image, (side // 4, side // 4))
            return ctk.CTkImage(*pair, size=(size, size))
        return ctk.CTkImage(image, size=(size, size))
    except Exception:
        return None


def status_text(snap: dict, on: bool, lang: str) -> str:
    state = snap["state"]
    if state == "error":
        return _loc({"disk": "cursor_error_disk", "write": "cursor_error_write"}.get(snap["error"], "cursor_error_network"), lang)
    if state == "preparing":
        return _loc("cursor_preparing", lang)
    if state == "downloading":
        minutes = cursor_setup.minutes_left(snap["eta"])
        return (_loc("cursor_installing", lang) if minutes < 0 else _loc("cursor_left_less", lang) if minutes == 0
                else _loc("cursor_left", lang, minutes=minutes))
    return _loc("cursor_on" if on and state == "ready" else "cursor_off", lang)


class ProgressRing(ctk.CTkLabel):
    """A smooth ring with the percent inside."""

    def __init__(self, master, size: int = 34, **kwargs) -> None:
        super().__init__(master, text="", width=size, height=size, font=(theme._UI_SEMI, 9),
                         text_color=theme.COLOR_TEXT, **kwargs)
        self._ring, self._shown = size, None

    def set(self, value: float) -> None:
        percent = max(0, min(99 if value < 1 else 100, int(value * 100)))
        if percent == self._shown:
            return
        self._shown = percent
        try:
            image = ctk.CTkImage(self._picture(percent, 0), self._picture(percent, 1), size=(self._ring, self._ring))
        except Exception:
            image = None
        self.configure(image=image, text=str(percent), compound="center")

    def _picture(self, percent: int, dark: int):
        from PIL import Image, ImageDraw
        side = self._ring * 8
        pad, width = side * 0.06, int(side * 0.1)
        img = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        box = [pad, pad, side - pad, side - pad]
        draw.ellipse(box, outline=theme._hex_to_rgb(theme.COLOR_CONTROL[dark]) + (255,), width=width)
        draw.arc(box, -90, -90 + max(6, 3.6 * percent), fill=theme._hex_to_rgb(theme.ACCENT[dark]) + (255,), width=width)
        return img.resize((side // 2, side // 2), Image.LANCZOS)


class CursorCard(ctk.CTkFrame):
    """The row right under Start: Pixie's cursor, what it does, a switch; while installing also the ring and the time left."""

    def __init__(self, master, lang: str, installer=None) -> None:
        super().__init__(master, corner_radius=theme.RADIUS, fg_color=theme.COLOR_CARD, border_width=1,
                         border_color=theme.COLOR_BORDER)
        self._lang, self._installer = lang, installer or cursor_setup.INSTALLER
        self._job = self._question = None
        texts, self._right = theme.card_head(self, "pointer", _loc("cursor_title", lang), cursor_icon(38, tile=True))
        self.on = ctk.BooleanVar(value=False)
        self.switch = theme.switch(self._right, self.on, self._toggled)
        self.switch.pack(side="right")
        self.ring = ProgressRing(self._right)
        self.retry = theme.button(self._right, _loc("cursor_retry", lang), "secondary", height=32, width=84,
                                  command=self._install)
        self.status = theme.autowrap(ctk.CTkLabel(texts, text="", font=theme.FONT_SMALL, height=16,
                                                  text_color=theme.COLOR_TEXT_DIM, anchor="w", justify="left"), minimum=90)
        self.status.pack(anchor="w", fill="x")
        cursor_setup.resume(load_config())
        self._refresh()

    def _refresh(self) -> None:
        self._job = None
        snap = self._installer.snapshot()
        wanted = bool(load_config().get("cursor_control"))
        busy = snap["state"] in ("downloading", "preparing")
        failed = snap["state"] == "error" and wanted
        if self._question is None:
            self.on.set(wanted)
        shown = snap if wanted else dict(snap, state="idle")
        text = status_text(shown, wanted, self._lang)
        if self.status.cget("text") != text:
            self.status.configure(text=text, text_color=theme.COLOR_DANGER if failed else theme.COLOR_TEXT_DIM)
        self._place(self.ring, busy and wanted)
        self._place(self.retry, failed)
        if busy:
            self.ring.set(snap["progress"])
        self._job = self.after(POLL_MS if busy else 1500, self._refresh)

    def _place(self, widget, visible: bool) -> None:
        if visible and not widget.winfo_manager():
            widget.pack(side="right", padx=(0, 12), after=self.switch)
        elif not visible and widget.winfo_manager():
            widget.pack_forget()

    def _now(self) -> None:
        if self._job:
            self.after_cancel(self._job)
        self._refresh()

    def _toggled(self) -> None:
        if not self.on.get():
            update_config(cursor_control=False)
            self._installer.cancel()
            self._now()
        elif cursor_setup.is_installed():
            update_config(cursor_control=True)
            self._now()
        else:
            self._question = InstallQuestion(self.winfo_toplevel(), self._lang, self._answered)

    def _answered(self, yes: bool) -> None:
        self._question = None
        if yes:
            self._install()
        else:
            self._now()

    def _install(self) -> None:
        update_config(cursor_control=True)
        self._installer.start()
        self._now()

    def destroy(self) -> None:
        if self._job:
            try:
                self.after_cancel(self._job)
            except Exception:
                pass
            self._job = None
        if self._question is not None:
            self._question.close(False)
        super().destroy()


class InstallQuestion:
    """The short explanation with «Install» and «Not now». Esc, a click outside or losing the focus close it."""

    def __init__(self, window, lang: str, answer) -> None:
        self._answer, self._done = answer, False
        background, edge = theme.current_color(theme.COLOR_CARD), theme.current_color(theme.COLOR_BORDER_STRONG)
        pop = self.win = tk.Toplevel(window)
        pop.withdraw()
        pop.overrideredirect(True)
        pop.transient(window)
        pop.configure(bg=background)
        box = ctk.CTkFrame(pop, fg_color=theme.COLOR_CARD, corner_radius=0)
        box.pack(fill="both", expand=True)
        ctk.CTkLabel(box, text="", image=cursor_icon(52, tile=True)).pack(pady=(28, 14))
        ctk.CTkLabel(box, text=_loc("cursor_title", lang), font=theme.FONT_TITLE, text_color=theme.COLOR_TEXT,
                     wraplength=320).pack(padx=28)
        ctk.CTkLabel(box, text=_loc("cursor_about", lang), font=theme.FONT_BODY, text_color=theme.COLOR_TEXT_DIM,
                     wraplength=320, justify="center").pack(padx=28, pady=(8, 20))
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x", padx=24, pady=(0, 22))
        row.grid_columnconfigure((0, 1), weight=1, uniform="half")
        theme.button(row, _loc("cursor_not_now", lang), "secondary", command=lambda: self.close(False)).grid(
            row=0, column=0, sticky="ew", padx=(0, 5))
        self.yes = theme.button(row, _loc("cursor_install", lang), "primary", command=lambda: self.close(True))
        self.yes.grid(row=0, column=1, sticky="ew", padx=(5, 0))
        pop.update_idletasks()
        w, h = pop.winfo_reqwidth(), pop.winfo_reqheight()
        left, top, right, bottom = theme._work_area(window)
        x = max(left, min(window.winfo_rootx() + (window.winfo_width() - w) // 2, right - w))
        y = max(top, min(window.winfo_rooty() + (window.winfo_height() - h) // 2, bottom - h))
        pop.geometry(f"{w}x{h}+{x}+{y}")
        pop.deiconify()
        theme._round_window(pop, edge, large=True)
        pop.lift()
        pop.focus_force()
        pop.bind("<Escape>", lambda _e: self.close(False))
        pop.bind("<Return>", lambda _e: self.close(True))
        pop.bind("<FocusOut>", lambda e: pop.after(120, self._left) if e.widget is pop else None)

    def _left(self) -> None:
        try:
            if not self._done and self.win.focus_displayof() is None:
                self.close(False)
        except (tk.TclError, KeyError):
            pass

    def close(self, yes: bool) -> None:
        if self._done:
            return
        self._done = True
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        self._answer(yes)


class CursorOffer(ctk.CTkFrame):
    """The offer on the first-run setup: one big button; after it the setup simply goes on."""

    def __init__(self, master, data: dict, installer=None) -> None:
        super().__init__(master, corner_radius=22, fg_color=theme.COLOR_CARD, border_width=1,
                         border_color=theme.COLOR_BORDER)
        self._lang, self._data = data.get("language", "en"), data
        self._installer = installer or cursor_setup.INSTALLER
        self._job = None
        ctk.CTkLabel(self, text="", image=cursor_icon(72, tile=True)).pack(pady=(34, 18))
        theme.autowrap(ctk.CTkLabel(self, text=_loc("cursor_about", self._lang), font=theme.FONT_BODY,
                                    text_color=theme.COLOR_TEXT, justify="center"), pad=48).pack(fill="x", padx=24)
        self.button = theme.button(self, _loc("cursor_install", self._lang), "primary", height=44, width=220,
                                   command=self._install)
        self.button.pack(pady=(22, 26))
        self.progress = ctk.CTkFrame(self, fg_color="transparent")
        self.ring = ProgressRing(self.progress, size=52)
        self.ring.pack()
        self.status = theme.autowrap(ctk.CTkLabel(self.progress, text="", font=theme.FONT_SMALL,
                                                  text_color=theme.COLOR_TEXT_DIM, justify="center"), pad=48)
        self.status.pack(fill="x", padx=24, pady=(8, 0))
        if data.get("cursor_control"):
            self._show()

    def _install(self) -> None:
        self._data["cursor_control"] = True
        self._installer.start()
        self._show()

    def _show(self) -> None:
        self._job = None
        snap = self._installer.snapshot()
        if snap["state"] in ("error", "idle"):
            self.progress.pack_forget()
            self.button.configure(text=_loc("cursor_retry" if snap["state"] == "error" else "cursor_install", self._lang))
            self.button.pack(pady=(22, 26))
            return
        self.button.pack_forget()
        self.progress.pack(fill="x", padx=12, pady=(22, 24))
        ready = snap["state"] == "ready"
        self.ring.set(1.0 if ready else snap["progress"])
        self.status.configure(text=_loc("cursor_on", self._lang) if ready else
                              status_text(snap, True, self._lang) + "\n" + _loc("cursor_go_on", self._lang))
        if not ready:
            self._job = self.after(POLL_MS, self._show)

    def destroy(self) -> None:
        if self._job:
            try:
                self.after_cancel(self._job)
            except Exception:
                pass
            self._job = None
        super().destroy()
