"""app_shell.py: Pixie's start screen (home dashboard).

Shown on every launch (after the one-time onboarding). Provides the buttons
"Start", "Settings" (rerunning the wizard in edit mode) and
"Get Pro" (opens the pricing page on the website). Minimalist, with rounded
corners; the light/dark theme switches on the fly.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import tkinter
import webbrowser

import customtkinter as ctk

import brain_settings
import claude_agent
import claude_setup
import cli_brains
import cli_setup
import cursor_ui
import licensing
import openrouter_agent
import openrouter_setup
import opencode_setup
import ue_versions
import ui_theme as theme
import updates
from config_loader import BASE_DIR, load_config, update_config
from onboarding import QuickSettingsPage
from localization import _ as _loc, personality_label, project_label

PRICING_URL = licensing.PRO_PURCHASE_URL  # single purchase URL: the website's pricing section
WINDOW_W, WINDOW_H = theme.APP_W, theme.APP_H   # the same window shape as settings and the wizard
WINDOW_SIZE = f"{WINDOW_W}x{WINDOW_H}"
SETTINGS_PAD = {"padx": (theme.APP_PAD_X, 4), "pady": (12, 16)}      # the page keeps the right margin for its scroll bar
HOME_PAD = dict(SETTINGS_PAD)               # the home column's margins (the same after a setup page closes)
HOME_MAX_H = 880                            # the home window grows up to this (screen permitting) instead of scrolling
HERO_NAME_MAX = 18                          # a longer assistant name is shortened with "…" in the panel
AURA_MIN, AURA_MAX = 84, 216                # logical px: the sphere follows the window's height
PLUGIN_RETRY_MS = 5000      # plugin files locked by a running editor: try again by itself
PLUGIN_BUILD_POLL_MS = 4000  # PixieBridge being built on this PC for the selected version: check again

# Marker argument: when started with this flag, the process is the AGENT
# (launched by the dashboard as a child process; it runs main()).
AGENT_ARG = "--agent"

# The agent creates this file (writes its PID into it) once it has connected to Gemini (see main._write_ready_marker).
AGENT_READY_FILE = BASE_DIR / "agent_ready.txt"
LOADING_POLL_MS = 250
LOADING_SLOW_SEC = 25


def _is_agent_process() -> bool:
    """True if the current process was started as the child agent (--agent)."""
    return AGENT_ARG in sys.argv


def _agent_command() -> list[str]:
    """Returns the command that starts the child agent process.

    In the built .exe (PyInstaller --onedir) it is the same executable
    with the --agent flag. In development (python main.py) it is the interpreter + main.py.
    """
    if getattr(sys, "frozen", False) or hasattr(sys, "_MEIPASS"):
        return [os.path.abspath(sys.executable), AGENT_ARG]
    return [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py"), AGENT_ARG]


# Settings the running Pixie takes only when she starts.
AGENT_START_KEYS = ("language", "live_model", "gemini_api_key", "assistant_name", "voice_name", "personality",
                    "project_type", "ue_project_path", "ue_project_manual", "gdd_path", "audio_input_device", "audio_output_device")


def _kill_agent_tree(proc: subprocess.Popen) -> bool:
    """Stop only the child process launched by this dashboard and its helpers.

    Do not enumerate Pixie instances by executable name: license URI launches
    and independent installations can have a different live dashboard/agent.
    Popen retains the original process handle even if Windows reuses its PID.
    Never use taskkill /T (which also closes applications opened for the user).
    """
    if proc is None or proc.poll() is not None:
        return False
    pid = proc.pid
    helpers = []
    try:
        import win_apps
        helpers = [one for one in win_apps.own_process_tree(pid) if one != pid]
    except Exception:
        pass
    if helpers and proc.poll() is None:
        try:
            args = ["taskkill", "/F"]
            for helper in helpers:
                args += ["/PID", str(helper)]
            subprocess.run(
                args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=10,
            )
        except Exception:
            pass
    try:
        if proc.poll() is None:
            proc.kill()   # the owned process handle, not a possibly reused PID
        return True
    except Exception:
        return False


# The home column: a transparent scrollable area that follows live theme switches (moved to ui_theme).
_ScrollArea = theme.ScrollArea


class Dashboard(ctk.CTk):
    def __init__(self, app_version: str = ""):
        super().__init__()
        self.action = "exit"
        self.data = load_config()
        self._lang = self.data.get("language", "en")
        theme.apply_theme(self.data.get("theme", "system"))

        # --- Update banner (new Pixie release and/or PixieBridge plugin) ---
        self._app_version = str(app_version or "")
        self._app_update: tuple[str, str] = ("", "")   # (new version, page url) from the last GitHub check
        self._update_slot = None
        self._update_banner = None
        self._update_info = None
        self._update_status_label = None
        self._update_buttons = None
        self._update_progress = None
        self._update_progress_label = None
        self._update_cancel_btn = None
        self._app_updating = False          # the one-click update is downloading / starting the installer
        self._update_phase = ""             # downloading | installing
        self._update_revealed = False       # the home column was already scrolled to the banner once
        self._update_bytes = (0, 0)         # (downloaded, total) bytes of PixieSetup.exe
        self._update_cancel: threading.Event | None = None

        # --- Agent state ---
        self._agent_proc: subprocess.Popen | None = None
        self._agent_pid: int | None = None
        self._agent_expected = False        # Pixie got to work and nobody pressed Stop: an exit now is a failure
        self._agent_poll_job = None
        self._loading = None                # the loading card (a borderless window) while Pixie starts
        self._loading_hid_home = False
        self._loading_started = 0.0
        self._loading_wall_start = 0.0

        self.title(_loc("window_title", self._lang, name=self.data.get("assistant_name", "Pixie")))
        self.minsize(theme.APP_MIN_W, theme.APP_MIN_H)
        theme.center_window(self, WINDOW_W, WINDOW_H)
        theme.set_window_icon(self)
        self.configure(fg_color=theme.COLOR_BG)
        theme.style_frame(self)             # the title bar in the window's colour, rounded corners, hairline edge
        # Hidden until the home column is built and the height fitted: the window used to appear at 760 px,
        # draw its controls one after another and then jump to the fitted height.
        self.withdraw()
        self.protocol("WM_DELETE_WINDOW", self._on_exit)
        # Esc leaves a connection page (Claude / OpenRouter) back to the home screen.
        theme.bind_shortcut(self, "<Escape>", self._on_escape)

        self._build_ui()
        self._user_resized = False
        self._fit_size = None               # (w, h) in physical px the window was last fitted to
        self._fit_job = None
        tkinter.Misc.bind(self, "<Configure>", self._on_window_configure, "+")
        tkinter.Misc.bind(self._home, "<Configure>", lambda _e: self._schedule_fit(), "+")
        self._refresh_agent_state()
        self._fit_height()
        self.deiconify()
        self._refresh_update_banner(fetch_app=True)
        self._sync_openrouter_prices()

    def _sync_openrouter_prices(self):
        """Refreshes the OpenRouter model list and its prices once per app start (a timeline in the
        background thread: openrouter_agent.MODELS_MAX_AGE — nothing is downloaded on every launch)."""
        if not openrouter_agent.api_key_from(self.data):
            return      # OpenRouter is not connected: there are no prices to show yet
        threading.Thread(target=self._sync_openrouter_worker, daemon=True).start()

    @staticmethod
    def _sync_openrouter_worker():
        try:
            openrouter_agent.sync_models()
        except Exception:
            pass        # offline: the model picker keeps the prices of the last successful sync

    # ------------------------------------------------------------------
    # Window height follows the home column: no empty band under "Exit" (760 px was fixed for the tallest
    # case). Once the user resizes the window by hand, their size wins.
    # ------------------------------------------------------------------
    def _schedule_fit(self):
        if self._fit_job is None:
            self._fit_job = self.after(150, self._fit_height)

    def _on_window_configure(self, event):
        if event.widget is not self or self._fit_size is None:
            return
        w, h = int(event.width), int(event.height)
        if abs(w - self._fit_size[0]) > 3 or abs(h - self._fit_size[1]) > 3:
            self._user_resized = True

    def _fit_height(self):
        self._fit_job = None
        if self._user_resized or self._setup_page is not None or not self.winfo_exists():
            return
        try:
            self.update_idletasks()
            scale = float(self._get_window_scaling() or 1.0)
            content = self._home.winfo_reqheight() / scale          # the column's frame: its whole content
            pad = HOME_PAD["pady"][0] + HOME_PAD["pady"][1] + 8
            _left, top, _right, bottom = theme._work_area(self)
            room = (bottom - max(top, self.winfo_rooty())) / scale - 16
            height = int(min(max(WINDOW_H, min(HOME_MAX_H, content + pad)), room))
            # Only the height follows the content; the width is always the shared app width (until the user
            # resizes by hand, see _user_resized). Reading winfo_width here could catch a window that was not
            # mapped yet and shrink it to the 420 px minimum — narrower than settings and the wizard.
            width = WINDOW_W
            if self._fit_size is not None and abs(round(height * scale) - self._fit_size[1]) <= 2:
                return
            self._fit_size = (round(width * scale), round(height * scale))
            self.geometry(f"{width}x{height}")
        except Exception:
            pass

    def _build_ui(self):
        # Two parts: Pixie's panel on the left stays on every page, the right side is the home column or the page that
        # replaces it. The column scrolls when the window is short.
        self._setup_page = None
        self._side = self._build_side()
        self._home = _ScrollArea(self)
        outer = self._home

        # --- Who Pixie is now: three quiet tiles, a click opens the settings ---
        tiles = ctk.CTkFrame(outer, fg_color="transparent")
        tiles.pack(fill="x", pady=(0, 12))
        self._hero = tiles
        facts = (("voice_row", self.data.get("voice_name", "Aoede")),
                 ("personality_row", personality_label(self.data.get("personality", ""), self._lang)),
                 ("project_row", project_label(self.data.get("project_type", ""), self._lang)))
        for i, (key, value) in enumerate(facts):
            tiles.grid_columnconfigure(i, weight=1, uniform="fact")
            tile = theme.card(tiles)
            tile.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 6, 0 if i == 2 else 6))
            caption = ctk.CTkLabel(tile, text=theme.clean_label(_loc(key, self._lang)), font=theme.FONT_SMALL, height=16,
                                   text_color=theme.COLOR_TEXT_DIM, anchor="w")
            caption.pack(fill="x", padx=16, pady=(12, 2))
            text = theme.autowrap(ctk.CTkLabel(tile, text=theme.clean_label(value), font=theme.FONT_LABEL, height=20,
                                               text_color=theme.COLOR_TEXT, anchor="w", justify="left"), pad=32, minimum=90)
            text.pack(fill="x", padx=16, pady=(0, 12))
            for widget in (tile, caption, text):
                widget.bind("<Button-1>", lambda _e: self._on_settings())
                widget.configure(cursor="hand2")

        # Cursor control: the first switch of the page.
        self.cursor_card = cursor_ui.CursorCard(outer, self._lang)
        self.cursor_card.pack(fill="x", pady=(0, 12))
        self._build_ue_card(outer)
        import local_assets_ui
        local_assets_ui.build(outer,self)
        self._build_heavy_card(outer)

        # --- Update banner slot: above everything else ---
        # Packed only while there is something to offer (see _show_update_banner), so with everything current it
        # takes no space.
        self._update_slot = ctk.CTkFrame(outer, fg_color="transparent")
        self._refresh_theme_buttons()
        # Packed only now, complete: packing it first showed every block appearing in turn.
        self._home.pack(fill="both", expand=True, **HOME_PAD)
        self._mark_nav()

    def _build_side(self) -> ctk.CTkFrame:
        """The left panel: the plan and the theme button, Pixie's aura with her state, Start/Stop, the menu."""
        name = self.data.get("assistant_name", "Pixie")
        is_pro = getattr(licensing.get_license_status(), "valid", False)
        side = theme.card(self, width=theme.SIDE_W)
        side.pack_propagate(False)
        side.pack(side="left", fill="y", padx=(theme.APP_PAD_X, 0), pady=(theme.APP_PAD_X - 8, theme.APP_PAD_X))

        top = ctk.CTkFrame(side, fg_color="transparent")
        top.pack(fill="x", padx=14, pady=(14, 0))
        ctk.CTkLabel(top, text=theme.clean_label(_loc("pro_active" if is_pro else "free_plan", self._lang)),
                     font=theme.FONT_SMALL, height=28, corner_radius=9,
                     fg_color=theme.ACCENT_SOFT if is_pro else theme.COLOR_CONTROL,
                     text_color=theme.ACCENT_2 if is_pro else theme.COLOR_TEXT_DIM).pack(side="left", ipadx=4)
        # A drawn sun/moon picture (CTk swaps it with the theme).
        self._theme_icon = theme.theme_toggle_icon(16)
        self.theme_switch = theme.icon_button(side, "sun", self._toggle_theme, lambda: _loc(
            "theme_tip_to_light" if theme.effective_theme() == "dark" else "theme_tip_to_dark", self._lang),
            size=32, image=self._theme_icon, fg_color="transparent", hover_color=theme.COLOR_CONTROL)
        self.theme_switch.pack(in_=top, side="right")

        # The menu is packed (side=bottom) before the middle, so a short window never hides it.
        menu = ctk.CTkFrame(side, fg_color="transparent")
        menu.pack(side="bottom", fill="x", padx=12, pady=(0, 12))
        self._nav = {"home": theme.nav_button(menu, "home", _loc("nav_home", self._lang), self._go_home),
                     "settings": theme.nav_button(menu, "settings", _loc("settings_btn", self._lang), self._on_settings)}
        pro = theme.nav_button(menu, "star", _loc("manage_sub" if is_pro else "get_pro", self._lang),
                               lambda: webbrowser.open(PRICING_URL), colour=theme.ACCENT_2)
        if not is_pro:
            theme.Tooltip(pro, _loc("pro_hint", self._lang))
        for item in (*self._nav.values(), pro, theme.nav_button(menu, "power", _loc("exit_btn", self._lang), self._on_exit)):
            item.pack(fill="x", pady=1)

        middle = ctk.CTkFrame(side, fg_color="transparent")
        middle.pack(fill="both", expand=True, padx=18)
        inner = ctk.CTkFrame(middle, fg_color="transparent")
        inner.place(relx=0.5, rely=0.5, anchor="center", relwidth=1.0)
        self.orb = theme.Aura(inner, size=AURA_MAX)
        self.orb.pack()
        shown_name = name if len(name) <= HERO_NAME_MAX else name[:HERO_NAME_MAX - 1].rstrip() + "…"
        title = ctk.CTkLabel(inner, text=shown_name, font=theme.FONT_TITLE, text_color=theme.COLOR_TEXT, height=30)
        title.pack(fill="x")
        self.subtitle_label = theme.autowrap(ctk.CTkLabel(
            inner, text=_loc("subtitle_ready", self._lang), font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM,
            justify="center"), minimum=90)
        self.subtitle_label.pack(fill="x", pady=(4, 14))
        self.start_stop_btn = theme.button(inner, _loc("start_btn", self._lang), "primary", height=46,
                                           icon_name="play", command=self._on_start_stop)
        self.start_stop_btn.pack(fill="x")

        def fit(_event=None):
            """The aura takes what the texts and the button leave it: a low window shrinks it, never the button."""
            try:
                scale = float(self.start_stop_btn._get_widget_scaling() or 1.0)
                rest = (title.winfo_reqheight() + self.subtitle_label.winfo_reqheight()
                        + self.start_stop_btn.winfo_reqheight()) / scale + 36
                self.orb.resize(max(AURA_MIN, min(AURA_MAX, middle.winfo_height() / scale - rest)))
            except Exception:
                pass

        tkinter.Misc.bind(middle, "<Configure>", fit, "+")
        tkinter.Misc.bind(self.subtitle_label, "<Configure>", fit, "+")
        return side

    def _mark_nav(self):
        """Highlights the menu line of what the right side shows."""
        shown = "home" if self._setup_page is None else (
            "settings" if isinstance(self._setup_page, QuickSettingsPage) else "")
        for key, item in self._nav.items():
            on = key == shown
            item.configure(fg_color=theme.COLOR_CONTROL if on else "transparent",
                           font=theme.FONT_LABEL if on else theme.FONT_BODY)

    def _go_home(self):
        if self._setup_page is not None:
            self._on_escape()               # the settings ask about unsaved edits first

    # ------------------------------------------------------------------
    # Unreal Engine: version + PixieBridge plugin (Blueprint logic)
    # ------------------------------------------------------------------
    def _build_ue_card(self, outer):
        """The "Unreal Engine" group: version choice and one-click plugin install.

        The version decides which references/recipes/plugin Pixie uses (ue_versions/<version>).
        If no version is chosen yet, take it from the .uproject of the project set in the settings.
        """
        if self.data.get("project_type") == "no_ue":
            return  # the user works without Unreal: no group needed
        card = theme.card(outer)
        card.pack(fill="x", pady=(0, 12))
        texts, row = theme.card_head(card, "box", "Unreal Engine")

        versions = ue_versions.available_versions()
        project_version = ue_versions.best_version_for_project(self.data.get("ue_project_path"))
        if project_version and not self.data.get("ue_version_user_set") and self.data.get("ue_version") != project_version:
            # Follow the project's engine version until the user picks one by hand.
            self.data = update_config(ue_version=project_version)
        self.ue_version_var = ctk.StringVar(value=ue_versions.selected_version(self.data))
        self._ue_menu_var = ctk.StringVar(value=f"UE {self.ue_version_var.get()}" if self.data.get("ue_version_user_set") else "Auto")
        theme.option_menu(
            row, values=["Auto"]+[f"UE {v}" for v in versions], width=104,
            variable=self._ue_menu_var, command=self._on_ue_version_pick,
        ).pack()
        self.ue_status_label = theme.autowrap(ctk.CTkLabel(
            texts, text="", font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM, justify="left", anchor="w"))
        self.ue_status_label.pack(fill="x", pady=(1, 0))
        self.ue_retry_btn = theme.button(texts, _loc("ue_retry_btn", self._lang), "secondary", height=30,
                                         command=lambda: self._ensure_plugin(force_note=True, rebuild=True))
        self._plugin_retry_job = None
        self._ensure_plugin()
        def follow():
            fresh=load_config()
            for field in ("ue_project_path","ue_project_manual","ue_version","ue_version_user_set"):
                self.data[field]=fresh.get(field)
            v=ue_versions.selected_version(fresh)
            self.ue_version_var.set(v)
            self._ue_menu_var.set(f"UE {v}" if fresh.get("ue_version_user_set") else "Auto")
            card.after(2500,follow)
        card.after(2500,follow)

    def _on_ue_version_pick(self, label: str):
        if label == "Auto":
            # "Auto" refers to Unreal ENGINE VERSION only, not project choice.
            version = ue_versions.best_version_for_project(self.data.get("ue_project_path"))
            changes = {"ue_version_user_set": False}
            if version:
                changes["ue_version"] = version
            self.data = update_config(**changes)
            self.ue_version_var.set(ue_versions.selected_version(self.data))
            self._ensure_plugin()
            return
        version = label.replace("UE", "").strip()
        if version == self.ue_version_var.get() and self.data.get("ue_version_user_set"):
            return
        self.ue_version_var.set(version)
        self.data = update_config(ue_version=version, ue_version_user_set=True)
        note = _loc("ue_restart_hint", self._lang) if self._is_agent_running() else ""
        self._ensure_plugin(note)

    def _plugin_build_lines(self, version: str, rebuild: bool = False) -> tuple[list[str], bool, bool]:
        """No PixieBridge build for this version yet: build it on this PC (plugin_builder) and report.
        Returns (lines, retry button, poll again)."""
        import plugin_builder
        st = plugin_builder.status(version)
        state, code = st.get("state"), st.get("code")
        # A failed compile is retried only by the button; a missing engine/compiler is re-checked every time
        # (the user may have installed Visual Studio meanwhile).
        if state != "building" and (rebuild or state in ("idle", "done") or code not in ("build_failed", "error")):
            started = plugin_builder.start(version, self.data)
            st = plugin_builder.status(version)
            state, code = ("building", "") if started in ("started", "building") else (st.get("state"), st.get("code"))
        if state == "building":
            return [_loc("ue_plugin_building", self._lang, version=version)], False, True
        if code == "no_compiler":
            vs = " / ".join(plugin_builder.vs_label(m) for m in plugin_builder.expected_vs(version))
            return [_loc("ue_plugin_no_compiler", self._lang, version=version, vs=vs)], True, False
        if code == "no_engine":
            return [_loc("ue_plugin_no_engine", self._lang, version=version)], True, False
        if code == "no_source":
            return [_loc("ue_plugin_no_package", self._lang, version=version)], False, False
        error = str(st.get("detail") or code or "").strip().splitlines()
        return [_loc("ue_plugin_build_failed", self._lang, version=version, error=(error[0] if error else "?")[:220],
                     log=str(st.get("log") or plugin_builder.log_path(version)))], True, False

    def _ensure_plugin(self, note: str = "", force_note: bool = False, rebuild: bool = False):
        """Installs/updates PixieBridge for the selected version by itself and shows the result."""
        if getattr(self, "_plugin_retry_job", None):
            try:
                self.after_cancel(self._plugin_retry_job)
            except Exception:
                pass
            self._plugin_retry_job = None
        version = self.ue_version_var.get()
        result = ue_versions.ensure_plugin(self.data.get("ue_project_path"), version)
        state = result.state
        name = state.project.stem if state.project else ""
        lines: list[str] = []
        color = theme.COLOR_TEXT_DIM
        retry = False
        if result.code == "no_project":
            lines.append(_loc("ue_plugin_no_project", self._lang))
        elif result.code == "version_mismatch":
            supported = ue_versions.available_versions()
            if state.project_version not in supported:
                lines.append(_loc("ue_version_unsupported", self._lang,
                                  project=state.project_version, supported=", ".join(supported)))
            else:
                lines.append(_loc("ue_version_mismatch", self._lang, project=state.project_version, selected=version))
            lines.append(_loc("ue_plugin_not_touched", self._lang))
        elif result.code == "up_to_date":
            lines.append(_loc("ue_plugin_installed", self._lang, project=name))
            color = theme.COLOR_SUCCESS
        elif result.code == "installed_now":
            lines.append(_loc("ue_plugin_auto_installed", self._lang, project=name))
            color = theme.COLOR_SUCCESS
        elif result.code == "no_package":
            lines.append(_loc("ue_plugin_no_package", self._lang, version=version))
        elif result.code == "needs_build":
            build_lines, retry, poll = self._plugin_build_lines(version, rebuild)
            lines += build_lines
            if poll:  # the build runs in the background: look again until it is done, then install
                self._plugin_retry_job = self.after(PLUGIN_BUILD_POLL_MS, self._ensure_plugin)
        elif result.code == "locked":
            lines.append(_loc("ue_plugin_waiting_editor", self._lang))
            self._plugin_retry_job = self.after(PLUGIN_RETRY_MS, self._ensure_plugin)
        else:
            lines.append(_loc("ue_install_failed", self._lang, error=result.detail))
            retry = True
        if result.remote_exec == "enabled_now":
            lines.append(_loc("ue_remote_exec_enabled", self._lang, project=name))
        elif result.remote_exec == "error":
            lines.append(_loc("ue_remote_exec_failed", self._lang, error=result.remote_exec_detail[:200]))
            if color == theme.COLOR_SUCCESS:
                color = theme.COLOR_TEXT_DIM
        if note:
            lines.append(note)
        self.ue_status_label.configure(text=theme.clean_label("\n".join(lines)), text_color=color)
        self.ue_retry_btn.pack_forget()
        if retry:
            self.ue_retry_btn.pack(anchor="w", pady=(8, 0))
        if self._update_slot is not None:
            self._refresh_update_banner()   # the plugin state may have changed (updated / locked / mismatch)
        return result

    # ------------------------------------------------------------------
    # Update banner: a newer Pixie release and/or a newer PixieBridge plugin.
    # It cannot be dismissed: while an update is pending the card stays; with everything current it is hidden.
    # ------------------------------------------------------------------
    def _refresh_update_banner(self, fetch_app: bool = False):
        if self._update_slot is None:
            return
        cfg = dict(self.data)
        if not fetch_app:
            info = updates.collect_update_info(cfg, self._app_version, app=self._app_update)
            self._show_update_banner(info)
            return

        def work():
            try:
                info = updates.collect_update_info(cfg, self._app_version)
            except Exception:
                info = updates.UpdateInfo()
            try:
                self.after(0, lambda: self._on_update_checked(info))
            except Exception:
                pass  # the window was closed while the check was running

        threading.Thread(target=work, daemon=True).start()

    def _on_update_checked(self, info):
        if not self.winfo_exists():
            return
        self._app_update = (info.app_latest, info.app_url)
        self._show_update_banner(info)

    def _show_update_banner(self, info):
        if self._update_slot is None or not self.winfo_exists():
            return
        self._update_info = info
        self._update_status_label = None
        if self._update_banner is not None:
            try:
                self._update_banner.destroy()
            except Exception:
                pass
            self._update_banner = None
        view = updates.banner_view(info, self._lang, self._app_version)
        if view is None:
            if self._update_slot.winfo_manager():
                self._update_slot.pack_forget()     # everything is current: no banner at all
            return
        if not self._update_slot.winfo_manager():
            self._update_slot.pack(fill="x", pady=(0, 12), before=self._hero)
        card = theme.card(self._update_slot, border_color=theme.ACCENT)
        card.pack(fill="x")
        self._update_banner = card

        texts, _right = theme.card_head(card, "download", view["title"])
        theme.autowrap(ctk.CTkLabel(texts, text=view["desc"], font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM,
                                    justify="left", anchor="w")).pack(fill="x", pady=(1, 0))

        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(fill="x", padx=18, pady=(0, 16))
        self._update_buttons = buttons
        self._update_status_label = theme.autowrap(ctk.CTkLabel(
            card, text="", font=theme.FONT_SMALL, text_color=theme.COLOR_DANGER,
            justify="left", anchor="w",
        ), pad=32)
        if self._app_updating:
            self._render_update_progress()
        else:
            self._render_update_buttons(view["buttons"])
        self._reveal_update_banner()

    def _reveal_update_banner(self):
        """Brings the banner into view once, when it first appears (it sits at the top of the column)."""
        if self._update_revealed:
            return
        self._update_revealed = True
        try:
            self.after_idle(self._home.scroll_to_top)
        except Exception:
            pass

    def _render_update_buttons(self, kinds):
        buttons = self._update_buttons
        for child in list(buttons.winfo_children()):
            child.destroy()
        self._update_progress = None
        self._update_progress_label = None
        self._update_cancel_btn = None
        app_text = _loc("update_now_btn", self._lang)
        if len(kinds) == 2:
            buttons.grid_columnconfigure((0, 1), weight=1, uniform="half")
            theme.button(buttons, app_text, "primary", height=32,
                         command=self._on_update_app).grid(row=0, column=0, sticky="ew", padx=(0, 5))
            theme.button(buttons, _loc("update_plugin_btn", self._lang), "secondary", height=32,
                         command=self._on_update_plugin).grid(row=0, column=1, sticky="ew", padx=(5, 0))
            theme.button(buttons, _loc("update_page_btn", self._lang), "ghost", height=26, font=theme.FONT_SMALL,
                         command=self._open_release_page).grid(row=1, column=0, columnspan=2, sticky="ew",
                                                               pady=(6, 0))
        elif kinds == ["app"]:
            theme.button(buttons, app_text, "primary", height=32, command=self._on_update_app).pack(fill="x")
            theme.button(buttons, _loc("update_page_btn", self._lang), "ghost", height=26, font=theme.FONT_SMALL,
                         command=self._open_release_page).pack(fill="x", pady=(6, 0))
        else:
            theme.button(buttons, _loc("update_plugin_btn", self._lang), "primary", height=32,
                         command=self._on_update_plugin).pack(fill="x")

    def _render_update_progress(self):
        """Replaces the banner buttons with the download progress: bar, "X of Y MB" and Cancel."""
        buttons = self._update_buttons
        for child in list(buttons.winfo_children()):
            child.destroy()
        self._update_progress_label = theme.autowrap(ctk.CTkLabel(
            buttons, text="", font=theme.FONT_SMALL, text_color=theme.ACCENT_2,
            justify="left", anchor="w"))
        self._update_progress_label.pack(fill="x", pady=(0, 6))
        self._update_progress = ctk.CTkProgressBar(buttons, height=6, corner_radius=3)
        self._update_progress.pack(fill="x", pady=(0, 8))
        self._update_cancel_btn = theme.button(buttons, _loc("update_cancel_btn", self._lang), "ghost",
                                               height=26, font=theme.FONT_SMALL, command=self._cancel_app_update)
        self._update_cancel_btn.pack(fill="x")
        self._paint_update_progress()

    def _paint_update_progress(self):
        label, bar = self._update_progress_label, self._update_progress
        if label is None or bar is None:
            return
        done, total = self._update_bytes
        version = (self._update_info.app_latest if self._update_info else "") or ""
        try:
            if self._update_phase == "installing":
                label.configure(text=_loc("update_installing", self._lang))
                bar.configure(mode="indeterminate")
                bar.start()
                if self._update_cancel_btn is not None:
                    self._update_cancel_btn.configure(state="disabled")
            elif total:
                label.configure(text=_loc("update_progress", self._lang, version=version,
                                          done=updates.format_mb(done), total=updates.format_mb(total),
                                          percent=int(done * 100 / total)))
                bar.set(min(1.0, done / total))
            else:
                label.configure(text=_loc("update_progress_unknown", self._lang, version=version,
                                          done=updates.format_mb(done)))
                bar.set(0)
        except Exception:
            pass

    def _set_update_status(self, text: str, color=None):
        label = self._update_status_label
        if label is None:
            return
        label.configure(text=text, text_color=color or theme.COLOR_DANGER)
        label.pack(fill="x", padx=18, pady=(0, 16))

    def _open_release_page(self):
        info = self._update_info
        url = (info.app_url if info else "") or updates.RELEASES_PAGE
        try:
            webbrowser.open(url)
        except Exception:
            self._set_update_status(_loc("update_status_failed", self._lang))
            return
        self._set_update_status(_loc("update_app_opened", self._lang), theme.COLOR_TEXT_DIM)

    @staticmethod
    def _can_self_update() -> bool:
        """Only the installed .exe updates itself; a development run (python main.py) opens the page."""
        return sys.platform == "win32" and bool(getattr(sys, "frozen", False) or hasattr(sys, "_MEIPASS"))

    def _on_update_app(self):
        """One click: download PixieSetup.exe with progress, back up the settings, install over this folder."""
        if self._app_updating:
            return
        if not self._can_self_update():
            self._open_release_page()
            return
        info = self._update_info
        version = info.app_latest if info else ""
        self._app_updating = True
        self._update_phase = "downloading"
        self._update_bytes = (0, 0)
        self._update_cancel = threading.Event()
        cancel = self._update_cancel
        if self._update_status_label is not None:
            self._update_status_label.pack_forget()
        self._render_update_progress()
        dest = updates.update_download_path(BASE_DIR)
        last = {"t": 0.0}

        def on_progress(done, total):
            now = time.monotonic()
            if now - last["t"] < 0.15 and done != total:
                return      # ~7 repaints a second is plenty
            last["t"] = now
            self._ui_call(lambda: self._on_update_progress(done, total, cancel))

        def work():
            try:
                path = updates.download_file(updates.installer_urls(version), dest, on_progress, cancel)
            except updates.DownloadCancelled:
                self._ui_call(lambda: self._on_update_failed("", cancel))
                return
            except Exception:
                self._ui_call(lambda: self._on_update_failed("update_download_failed", cancel))
                return
            self._ui_call(lambda: self._on_update_downloaded(path, cancel))

        threading.Thread(target=work, daemon=True).start()

    def _ui_call(self, callback):
        try:
            self.after(0, callback)
        except Exception:
            pass    # the window is gone

    def _on_update_progress(self, done, total, cancel=None):
        if (cancel is not None and cancel is not self._update_cancel) or not self._app_updating or not self.winfo_exists():
            return
        self._update_bytes = (done, total)
        self._paint_update_progress()

    def _cancel_app_update(self):
        if self._update_phase == "downloading" and self._update_cancel is not None:
            self._update_cancel.set()

    def _on_update_failed(self, key: str, cancel=None):
        if (cancel is not None and cancel is not self._update_cancel) or not self.winfo_exists():
            return
        self._app_updating = False
        self._update_phase = ""
        self._update_cancel = None
        view = updates.banner_view(self._update_info, self._lang, self._app_version) if self._update_info else None
        if view is not None and self._update_buttons is not None:
            self._render_update_buttons(view["buttons"])
        if key:
            self._set_update_status(_loc(key, self._lang))

    def _on_update_downloaded(self, path, cancel=None):
        """Install only the active, uncancelled download; never launch a stale callback."""
        if cancel is None:
            cancel = self._update_cancel
        if cancel is not self._update_cancel or not self._app_updating or not self.winfo_exists():
            updates._remove_quietly(path)
            return
        if cancel is not None and cancel.is_set():
            updates._remove_quietly(path)
            self._on_update_failed("", cancel)
            return
        self._update_phase = "installing"
        self._paint_update_progress()
        self.update_idletasks()
        try:
            updates.backup_user_data(BASE_DIR, from_version=self._app_version,
                                     to_version=self._update_info.app_latest if self._update_info else "")
        except Exception:
            # Do not risk settings without a valid recovery copy.
            updates._remove_quietly(path)
            self._on_update_failed("update_start_failed", cancel)
            return
        if cancel is not self._update_cancel or (cancel is not None and cancel.is_set()) or not self.winfo_exists():
            updates._remove_quietly(path)
            self._on_update_failed("", cancel)
            return
        try:
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(updates.installer_command(path, BASE_DIR), close_fds=True, creationflags=flags)
        except Exception:
            self._on_update_failed("update_start_failed", cancel)
            return
        # The installer replaces the files of this very program: leave right away (it restarts Pixie).
        self.after(800, self._on_exit)

    def _on_update_plugin(self):
        result = self._ensure_plugin(force_note=True)   # also rebuilds this banner when the state changed
        code = getattr(result, "code", "")
        if code in ("installed_now", "up_to_date"):
            return
        if code == "locked":
            self._set_update_status(_loc("update_status_locked", self._lang))
        else:
            self._set_update_status(_loc("update_status_failed", self._lang))

    # ------------------------------------------------------------------
    # The second brain for heavy tasks: Claude Code CLI or OpenRouter (one switcher, one card)
    # ------------------------------------------------------------------
    def _heavy_provider(self) -> str:
        chosen = str(self.data.get("heavy_provider") or "opencode").strip().lower()
        return chosen if chosen in self._PROVIDER_LABELS else "opencode"

    # Brand names: the same in every language.
    _PROVIDER_LABELS = {"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI", "opencode": "OpenCode",
                        "openrouter": "OpenRouter"}

    def _provider_enabled(self, provider: str) -> bool:
        return bool(self.data.get(f"{provider}_enabled", True))

    def _build_heavy_card(self, outer):
        # Shown without Unreal too: the second brain also does Windows tasks, and Pixie's prompt tells the user to
        # connect it "on the card on the home screen", which "Windows assistant only" users did not have.
        card = theme.card(outer)
        card.pack(fill="x")
        texts, right = theme.card_head(card, "idea", _loc("heavy_card_title", self._lang))
        self.heavy_switch_var = ctk.BooleanVar(value=self._provider_enabled(self._heavy_provider()))
        self.heavy_switch = theme.switch(right, self.heavy_switch_var, self._on_heavy_toggle)
        self.heavy_switch.pack()
        # The lamp and a short status under the title. The full explanation (3–4 lines in Russian/French) is the
        # line's tooltip.
        status_row = ctk.CTkFrame(texts, fg_color="transparent")
        status_row.pack(fill="x")
        self.heavy_lamp = theme.StatusOrb(status_row, size=16, bg_pair=theme.COLOR_CARD)
        self.heavy_lamp.pack(side="left")
        self.heavy_status_label = ctk.CTkLabel(status_row, text="", font=theme.FONT_SMALL, height=18,
                                               text_color=theme.COLOR_TEXT_DIM, justify="left", anchor="w")
        self.heavy_status_label.pack(side="left", fill="x", expand=True, padx=(5, 0))
        self._heavy_status_full = ""
        tkinter.Misc.bind(status_row, "<Configure>", self._wrap_heavy_status, "+")
        theme.Tooltip(self.heavy_status_label, lambda: self._heavy_status_full)
        theme.Tooltip(self.heavy_lamp, lambda: self._heavy_status_full)
        # Switcher: which brain takes the heavy tasks (brand names: the same in every language). Five names in one
        # capsule need the small font to fit the card in a narrow window.
        self.provider_switch = theme.segmented(card, list(self._PROVIDER_LABELS.values()),
                                               command=self._on_provider_pick, font=theme.FONT_SMALL)
        self.provider_switch.pack(fill="x", padx=18, pady=(0, 14))
        self.provider_switch.set(self._PROVIDER_LABELS[self._heavy_provider()])
        # What can be done with this brain: its own action, and its window while Pixie runs.
        self.heavy_actions = ctk.CTkFrame(card, fg_color="transparent", height=1)
        self.heavy_btn = theme.button(self.heavy_actions, "", "secondary", command=self._on_heavy_action)
        self.heavy_window_btn = theme.button(self.heavy_actions, _loc("brain_title", self._lang), "secondary",
                                             icon_name="window", command=self._on_open_brain_window)
        # Model / reasoning for the selected brain: two rows (hidden while this brain is switched off).
        self._brain_line = theme.hairline(card, padx=18)
        self._brain_cfg = ctk.CTkFrame(card, fg_color="transparent")
        self._brain_cfg.pack(fill="x", padx=18, pady=14)
        self._brain_sig = None
        self._model_picker = None
        self._oc_model_popup = None
        # Pictures from prompts (generate_image): Google bills image models, so it is the user's explicit choice.
        self._img_line = theme.hairline(card, padx=18)
        img_row = ctk.CTkFrame(card, fg_color="transparent")
        img_row.pack(fill="x", padx=18, pady=12)
        self.image_gen_var = ctk.BooleanVar(value=bool(self.data.get("image_generation_enabled", False)))
        theme.switch(img_row, self.image_gen_var, lambda: setattr(self, "data", update_config(
            image_generation_enabled=bool(self.image_gen_var.get())))).pack(side="right")
        img_label = ctk.CTkLabel(img_row, text=_loc("image_gen_short", self._lang), font=theme.FONT_BODY,
                                 text_color=theme.COLOR_TEXT, justify="left", anchor="w")
        img_label.pack(side="left")
        theme.hint(img_row, theme.clean_label(_loc("image_gen_label", self._lang)))
        self._claude_state = None
        self._openrouter_state = None
        self._cli_states: dict = {}
        self._refresh_heavy(use_cache=True)

    @staticmethod
    def _brief(text: str, limit: int = 56) -> str:
        """The status line's short form: its first sentence, cut before a dash/colon clause when that is still
        long ("Optional: connect OpenRouter — one API key opens…" → "Optional: connect OpenRouter")."""
        import re
        text = " ".join(str(text or "").split())
        first = re.split(r"(?<=[.!?。！？])\s+|(?<=[。！？])", text, maxsplit=1)[0].strip()
        if len(first) > limit:
            for sep in (" — ", " – ", "：", ": ", "; ", ", "):
                cut = first.find(sep, 12)
                if 0 < cut <= limit:
                    first = first[:cut].rstrip(" ,;:")
                    break
        if len(first) > limit:
            first = first[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:—-") + "…"
        return first.rstrip(".。")

    def _set_heavy_status(self, text: str, color=None):
        """Short status in the row, the whole explanation in its tooltip."""
        full = theme.clean_label(text)
        short = self._brief(full)
        self._heavy_status_full = full if short.rstrip("…") != full.rstrip(".。") else ""
        self.heavy_status_label.configure(text=short, text_color=color or theme.COLOR_TEXT_DIM)
        self._wrap_heavy_status()

    def _wrap_heavy_status(self, _event=None):
        """The status line wraps in the room the lamp leaves it."""
        try:
            label = self.heavy_status_label
            scale = float(label._get_widget_scaling() or 1.0)
            row = label.master.winfo_width()
            if row <= 1:
                return
            room = int((row - self.heavy_lamp.winfo_reqwidth()) / scale) - 10
            room = max(90, room)
            if int(label.cget("wraplength") or 0) != room:
                label.configure(wraplength=room)
        except Exception:
            pass

    def _on_open_brain_window(self):
        """Asks the running agent to show the second-brain window (it lives in the agent's panel thread)."""
        try:
            import brain_console
            brain_console.request_open_file()
        except Exception:
            pass

    def _layout_heavy_actions(self, primary: tuple | None):
        """The provider's own action + the second-brain window (while Pixie runs), side by side."""
        shown = []
        if primary:
            text, command = primary
            self.heavy_btn.configure(text=theme.clean_label(text), state="normal", command=command)
            shown.append(self.heavy_btn)
        if self._is_agent_running() and self.heavy_switch_var.get():
            shown.append(self.heavy_window_btn)
        for i, button in enumerate((self.heavy_btn, self.heavy_window_btn)):
            button.grid_forget()
            self.heavy_actions.grid_columnconfigure(i, weight=1 if i < len(shown) else 0,
                                                    uniform="action" if i < len(shown) else "")
        for i, button in enumerate(shown):
            button.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 5, 5 if i == 0 and len(shown) == 2 else 0))
        self.after_idle(self._wrap_heavy_status)
        if shown and not self.heavy_actions.winfo_manager():
            anchor = self._brain_line if self._brain_line.winfo_manager() else self._img_line
            self.heavy_actions.pack(fill="x", padx=18, pady=(0, 14), before=anchor)
        elif not shown and self.heavy_actions.winfo_manager():
            self.heavy_actions.pack_forget()

    def _on_provider_pick(self, label: str):
        provider = next((k for k, v in self._PROVIDER_LABELS.items() if v == label), "claude")
        if provider == self._heavy_provider():
            return
        self._close_model_picker()
        self.data = update_config(heavy_provider=provider)
        self.heavy_switch_var.set(self._provider_enabled(provider))
        self._refresh_heavy(use_cache=True)

    def _on_heavy_toggle(self):
        flag = f"{self._heavy_provider()}_enabled"
        self.data = update_config(**{flag: bool(self.heavy_switch_var.get())})
        self._refresh_heavy(use_cache=True)

    def _render_brain_settings(self):
        """Model + reasoning rows for the selected brain. Compact enough to keep the home screen unscrolled.

        Rebuilt only when something it shows changed: it is called on every status update, and rebuilding
        the two drop-downs each time made the card flicker."""
        frame = getattr(self, "_brain_cfg", None)
        if frame is None or not self.winfo_exists():
            return
        provider = self._heavy_provider()
        enabled = self._provider_enabled(provider)
        or_model = str(getattr(self._openrouter_state, "model", "") or "") if provider == "openrouter" else ""
        # What the rows SHOW: a status check that confirms the saved model must not rebuild them (that closed an
        # open model list under the user's cursor).
        shown_model = str(self.data.get(brain_settings.model_key(provider)) or "") or or_model
        catalog_config = dict(self.data)
        catalog_config[brain_settings.model_key(provider)] = shown_model
        model_choices = brain_settings.model_choices(provider, catalog_config)
        reason_choices = brain_settings.reasoning_choices(provider, catalog_config)
        sig = (provider, enabled, shown_model, tuple(model_choices), tuple(reason_choices),
               str(self.data.get(brain_settings.reasoning_key(provider)) or ""),
               bool(openrouter_agent.api_key_from(self.data)) if provider == "openrouter" else True, self._lang)
        if sig == self._brain_sig:
            return
        self._brain_sig = sig
        self._close_model_picker()      # its button is about to be rebuilt
        for child in list(frame.winfo_children()):
            child.destroy()
        # A switched-off brain has nothing to tune: the rows (and their separator) go away.
        if not enabled:
            frame.pack_forget()
            self._brain_line.pack_forget()
            return
        if not frame.winfo_manager():
            self._brain_line.pack(fill="x", padx=18, before=self._img_line)
            frame.pack(fill="x", padx=18, pady=14, before=self._img_line)
        # Two columns: the model and how hard it thinks, each field under its caption.
        frame.grid_columnconfigure((0, 1), weight=1, uniform="half")
        model_row = ctk.CTkFrame(frame, fg_color="transparent")
        model_row.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        ctk.CTkLabel(model_row, text=_loc("brain_model_label", self._lang), font=theme.FONT_SMALL, height=18,
                     text_color=theme.COLOR_TEXT_DIM, anchor="w").pack(fill="x", pady=(0, 5))
        if provider == "openrouter":
            # A real drop-down (search + prices) right here; the connection page only holds the API key now.
            has_key = bool(openrouter_agent.api_key_from(self.data))
            model = shown_model.strip()
            if not has_key:
                text = _loc("brain_model_openrouter_need_key", self._lang)
            else:
                text = model if model else _loc("brain_model_openrouter_choose", self._lang)
            self._or_model_btn = theme.picker_button(model_row, text, self._on_openrouter_model_click, dim=not has_key)
            self._or_model_btn.pack(fill="x")
            self._fit_brain_field(self._or_model_btn, lambda value=text: value, picker=True)
        elif provider == "opencode":
            # OpenCode knows its connected providers itself: the model is a free provider/model reference.
            oc_model = str(self.data.get(brain_settings.model_key("opencode")) or "").strip()
            text = oc_model if oc_model else _loc("brain_model_opencode_default", self._lang)
            self._oc_model_btn = theme.picker_button(model_row, text, self._on_opencode_model_click)
            self._oc_model_btn.pack(fill="x")
            self._fit_brain_field(self._oc_model_btn, lambda value=text: value, picker=True)
        else:
            choices = list(model_choices)
            current = shown_model.strip()
            if current and current not in {c[0] for c in choices}:
                choices.insert(1, (current, None, _loc("brain_model_unverified",self._lang,model=current)))
            labels = [self._brain_choice_label(c) for c in choices]
            chosen = current if current in {c[0] for c in choices} else ""
            var = ctk.StringVar(value=self._brain_choice_label(next(c for c in choices if c[0] == chosen)))
            model_menu = theme.option_menu(model_row, values=labels, variable=var,
                                           command=lambda label, p=provider: self._on_brain_model_pick(p, label))
            model_menu.pack(fill="x")
            self._fit_brain_field(model_menu, model_menu.get, variable=var)

        reason_row = ctk.CTkFrame(frame, fg_color="transparent")
        reason_row.grid(row=0, column=1, sticky="new", padx=(6, 0))
        # The note about the cost of higher reasoning is the tooltip of the "i" next to the caption.
        note_key = "brain_gemini_orchestrator_note" if provider == "gemini" else "brain_reasoning_note"
        caption = ctk.CTkFrame(reason_row, fg_color="transparent")
        caption.pack(fill="x", pady=(0, 5))
        ctk.CTkLabel(caption, text=_loc("brain_reasoning_label", self._lang), font=theme.FONT_SMALL, height=18,
                     text_color=theme.COLOR_TEXT_DIM, anchor="w").pack(side="left")
        theme.hint(caption, _loc(note_key, self._lang) + "\n" + _loc("brain_catalog_note",self._lang))
        choices = list(reason_choices)
        values = [c[0] for c in choices]
        labels = [self._brain_choice_label(c) for c in choices]
        raw_effort = str(self.data.get(brain_settings.reasoning_key(provider)) or "")
        current = brain_settings.selected_reasoning(provider, catalog_config)
        shown_effort = brain_settings.selected_reasoning_label(provider,catalog_config,self._lang)
        if provider == "codex" and len(values)>1:
            idx = values.index(current) if current in values else 0
            # Keep the entire value under the slider, not squeezed beside the
            # caption/hint (Persistent and localized default labels may be long).
            val_lbl = ctk.CTkLabel(reason_row, text=shown_effort, font=theme.FONT_CAPS,
                                   text_color=theme.COLOR_TEXT, height=18, anchor="w", justify="left")
            def wrap_value(event):
                width = max(40, int(event.width / (val_lbl._get_widget_scaling() or 1.0)))
                if val_lbl.cget("wraplength") != width:
                    val_lbl.configure(wraplength=width)
            tkinter.Misc.bind(reason_row, "<Configure>", wrap_value, "+")

            last = [idx if raw_effort in values else -1]

            def moved(value, labels=labels, val_lbl=val_lbl, values=values, last=last, p=provider):
                i = max(0, min(len(values) - 1, int(round(float(value)))))
                val_lbl.configure(text=labels[i])
                if i != last[0]:
                    last[0] = i
                    self._save_brain_reasoning(p, values[i])

            slider = ctk.CTkSlider(reason_row, from_=0, to=max(1, len(values) - 1),
                                   number_of_steps=max(1, len(values) - 1), height=18,
                                   fg_color=theme.COLOR_CONTROL_HOVER, progress_color=theme.ACCENT,
                                   button_color=theme.ACCENT, button_hover_color=theme.ACCENT_HOVER,
                                   command=moved)
            slider.set(idx)
            slider.pack(fill="x", pady=(5, 2))
            val_lbl.pack(fill="x")
        else:
            var = ctk.StringVar(value=shown_effort)
            reason_menu = theme.option_menu(reason_row, values=labels, variable=var,
                                            command=lambda label, p=provider: self._on_brain_reasoning_pick(p, label))
            reason_menu.pack(fill="x")
            self._fit_brain_field(reason_menu, reason_menu.get, variable=var)

    @staticmethod
    def _fit_brain_field(widget, full_text, *, picker=False, variable=None):
        """Keep the displayed label out of the arrow while preserving exact menu values.

        CTkOptionMenu exposes its full value through get() and invokes callbacks
        with that value. Only its inner rendered label is abbreviated; the drop-
        down choices, config and full hover text remain untouched.
        """
        import tkinter.font as tkfont
        def fit(_event=None):
            try:
                if not widget.winfo_exists() or widget.winfo_width() <= 1:
                    return
                full = str(full_text())
                inner = widget._text_label
                scale = widget._get_widget_scaling() or 1.0
                # The arrow and left inset together require about 38 logical px.
                reserve = (42 if picker else 57) * scale
                width = max(1, widget.winfo_width() - reserve)
                measure = tkfont.Font(root=widget, font=inner.cget("font")).measure
                shown = full
                if measure(full) > width:
                    while shown and measure(shown + "\u2026") > width:
                        shown = shown[:-1]
                    shown = shown.rstrip() + "\u2026"
                if inner.cget("text") != shown:
                    inner.configure(text=shown)
            except (tkinter.TclError, AttributeError):
                pass
        tkinter.Misc.bind(widget, "<Configure>", fit, "+")
        widget.after_idle(fit)
        if variable is not None:
            def changed(*_args):
                try:
                    widget.after_idle(fit)
                except tkinter.TclError:
                    pass
            trace = variable.trace_add("write", changed)
            def remove_trace(event):
                if event.widget is widget:
                    try:
                        variable.trace_remove("write", trace)
                    except tkinter.TclError:
                        pass
            tkinter.Misc.bind(widget, "<Destroy>", remove_trace, "+")
        theme.Tooltip(widget, lambda: str(full_text()))

    # --- OpenRouter: the model drop-down on the home card ---
    def _on_openrouter_model_click(self):
        button = getattr(self, "_or_model_btn", None)
        if button is None or not button.winfo_exists():
            return
        if self._model_picker is not None:
            self._close_model_picker()
            return
        if time.monotonic() - getattr(self, "_model_picker_closed_at", 0.0) < 0.25:
            return      # this click is the one that just closed the list
        if not openrouter_agent.api_key_from(self.data):
            self._open_openrouter_setup()       # no key yet: the connection page is where it goes
            return
        current = str(getattr(self._openrouter_state, "model", "") or
                      self.data.get(brain_settings.model_key("openrouter")) or "")
        self._model_picker = openrouter_setup.ModelPickerPopup(
            self._or_model_btn, lang=self._lang, api_key=openrouter_agent.api_key_from(self.data),
            current=current, on_pick=self._on_openrouter_model_pick, on_close=self._model_picker_gone)

    def _model_picker_gone(self):
        self._model_picker = None
        self._model_picker_closed_at = time.monotonic()

    def _close_model_picker(self):
        picker = getattr(self, "_model_picker", None)
        if picker is not None:
            picker.close()
            self._model_picker_closed_at = 0.0     # closed by the app, not by a click: the next click opens it
        popup = getattr(self, "_oc_model_popup", None)
        if popup is not None:
            self._oc_model_popup = None
            try:
                popup.close()
            except Exception:
                pass
            self._model_picker_closed_at = 0.0     # closed by the app: the next click opens it again

    # --- OpenCode: the model drop-down on the home card (the same searchable picker as OpenRouter's) ---
    def _on_opencode_model_click(self):
        button = getattr(self, "_oc_model_btn", None)
        if button is None or not button.winfo_exists():
            return
        if self._oc_model_popup is not None:
            self._close_model_picker()
            return
        if time.monotonic() - getattr(self, "_model_picker_closed_at", 0.0) < 0.25:
            return      # this click is the one that just closed the list
        current = str(self.data.get(brain_settings.model_key("opencode")) or "").strip()
        cli = cli_brains.find_cli("opencode", self.data) or ""
        self._oc_model_popup = opencode_setup.OpenCodeModelPopup(
            button, lang=self._lang, cli=cli, config=dict(self.data), current=current,
            on_pick=self._on_opencode_model_pick, on_close=self._opencode_model_gone)

    def _opencode_model_gone(self):
        self._oc_model_popup = None
        self._model_picker_closed_at = time.monotonic()

    def _on_opencode_model_pick(self, model_id: str):
        model_id = str(model_id or "").strip()
        self._save_brain_model("opencode",model_id)
        self._oc_model_popup = None
        self._refresh_heavy(use_cache=True)

    def _on_openrouter_model_pick(self, model_id: str):
        model_id = str(model_id or "").strip()
        if not model_id:
            return
        self._save_brain_model("openrouter",model_id)
        self._refresh_heavy(use_cache=True)

    def _brain_choice_label(self, entry) -> str:
        return brain_settings.choice_label(entry, self._lang)

    @staticmethod
    def _short_model_name(text, limit: int = 30) -> str:
        text = str(text or "").strip()
        return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"

    def _save_brain_model(self, provider: str, model_id: str):
        if str(self.data.get(brain_settings.model_key(provider)) or "") == model_id:
            return
        new_config = dict(self.data)
        new_config[brain_settings.model_key(provider)] = model_id
        # When deliberately choosing a new model, keep the old effort only if the new model advertises it.
        effort=brain_settings.selected_reasoning(provider,new_config)
        self.data=update_config(**{brain_settings.model_key(provider):model_id,brain_settings.reasoning_key(provider):effort})

    def _on_brain_model_pick(self, provider: str, label: str):
        for entry in brain_settings.model_choices(provider,self.data):
            if self._brain_choice_label(entry) == label:
                self._save_brain_model(provider,entry[0])
                self._refresh_heavy(use_cache=True)
                return

    def _on_brain_reasoning_pick(self, provider: str, label: str):
        for entry in brain_settings.reasoning_choices(provider,self.data):
            if self._brain_choice_label(entry) == label:
                self._save_brain_reasoning(provider,entry[0])
                return

    def _save_brain_reasoning(self, provider: str, value: str):
        if value not in {v for v,_,_ in brain_settings.reasoning_choices(provider,self.data)}:
            return
        if str(self.data.get(brain_settings.reasoning_key(provider)) or "") == value:
            return
        self.data = update_config(**{brain_settings.reasoning_key(provider): value})

    def _on_heavy_action(self):
        """Opens the connection page of the selected brain (Claude or OpenRouter)."""
        if self._heavy_provider() == "openrouter":
            self._open_openrouter_setup()
        elif self._heavy_provider() in cli_brains.CLI_PROVIDERS:
            self._on_cli_action()
        else:
            self._open_claude_setup()

    def _refresh_heavy(self, use_cache: bool = False):
        if not hasattr(self, "heavy_status_label"):
            return      # the group is hidden (no Unreal project chosen)
        provider = self._heavy_provider()
        self._render_brain_settings()
        if provider in cli_brains.CLI_PROVIDERS:
            text = _loc("cli_checking", self._lang, name=cli_brains.LABELS[provider])
        else:
            text = _loc("openrouter_checking" if provider == "openrouter" else "claude_checking", self._lang)
        self._set_heavy_status(text)
        self.heavy_lamp.set_state("starting")
        self._layout_heavy_actions(None)
        if provider in cli_brains.CLI_PROVIDERS:
            self._refresh_cli(provider, use_cache)
        elif provider == "openrouter":
            self._refresh_openrouter(use_cache)
        else:
            self._refresh_claude(use_cache)

    def _refresh_claude(self, use_cache: bool = False):
        cfg = dict(self.data)

        def work():
            status = claude_agent.check_status(cfg, use_cache=use_cache)
            try:
                self.after(0, lambda: self._show_claude(status))
            except Exception:
                pass
            if status.ready:
                brain_settings.refresh_catalog("claude",cfg,getattr(status,"cli",None))
                try:
                    self.after(0,self._render_brain_settings)
                except Exception:
                    pass

        threading.Thread(target=work, daemon=True).start()

    def _show_claude(self, status):
        if not self.winfo_exists():
            return
        self._claude_state = status
        if self._heavy_provider() != "claude":
            return
        key = {"disabled": "claude_status_disabled", "not_installed": "claude_status_not_installed",
               "not_logged_in": "claude_status_not_logged_in", "ready": "claude_status_ready",
               "api_billing": "claude_status_api_billing"}.get(status.code, "claude_status_not_installed")
        ready = status.code in ("ready", "api_billing")
        self.heavy_lamp.set_state("online" if ready else "offline")
        self._set_heavy_status(_loc(key, self._lang), theme.COLOR_TEXT if ready else theme.COLOR_TEXT_DIM)
        action = {"not_installed": ("claude_install_btn", self._on_claude_action),
                  "not_logged_in": ("claude_login_btn", self._on_claude_action),
                  "ready": ("cli_settings_btn", self._on_claude_action),
                  "api_billing": ("cli_settings_btn", self._on_claude_action)}.get(status.code)
        self._layout_heavy_actions((_loc(action[0], self._lang, name="Claude Code"), action[1]) if action else None)

    def _refresh_openrouter(self, use_cache: bool = False):
        cfg = dict(self.data)

        def work():
            status = openrouter_agent.check_status(cfg, use_cache=use_cache)
            try:
                self.after(0, lambda: self._show_openrouter(status))
            except Exception:
                pass
            if status.ready:
                brain_settings.refresh_catalog("openrouter",cfg,getattr(status,"cli",None))
                try:
                    self.after(0,self._render_brain_settings)
                except Exception:
                    pass

        threading.Thread(target=work, daemon=True).start()

    def _show_openrouter(self, status):
        if not self.winfo_exists():
            return
        self._openrouter_state = status
        if self._heavy_provider() != "openrouter":
            return
        key = {"disabled": "openrouter_status_disabled", "no_key": "openrouter_status_no_key",
               "invalid_key": "openrouter_status_invalid_key", "no_model": "openrouter_status_no_model",
               "network": "openrouter_status_network", "error": "openrouter_status_network",
               "ready": "openrouter_status_ready"}.get(status.code, "openrouter_status_no_key")
        ready = status.code == "ready"
        self.heavy_lamp.set_state("online" if ready else ("error" if status.code == "invalid_key" else "offline"))
        self._set_heavy_status(_loc(key, self._lang, model=status.model),
                               theme.COLOR_TEXT if ready else theme.COLOR_TEXT_DIM)
        action = {"no_key": ("openrouter_connect_btn", self._on_openrouter_action),
                  "invalid_key": ("openrouter_connect_btn", self._on_openrouter_action),
                  "no_model": ("openrouter_choose_model_btn", self._on_openrouter_model_click),
                  "network": ("openrouter_connect_btn", self._on_openrouter_action),
                  "error": ("openrouter_connect_btn", self._on_openrouter_action),
                  "ready": ("openrouter_settings_btn", self._on_openrouter_action)}.get(status.code)
        self._layout_heavy_actions((_loc(action[0], self._lang), action[1]) if action else None)
        if hasattr(self, "_brain_cfg"):
            self._render_brain_settings()

    def _on_openrouter_action(self):
        self._open_openrouter_setup()

    # --- Codex CLI / Gemini CLI: no separate page; install, sign in and the window open their own consoles ---
    def _refresh_cli(self, provider: str, use_cache: bool = False):
        cfg = dict(self.data)

        def work():
            status = cli_brains.check_status(provider, cfg, use_cache=use_cache)
            try:
                self.after(0, lambda: self._show_cli(status))
            except Exception:
                pass
            if status.ready:
                brain_settings.refresh_catalog(provider,cfg,getattr(status,"cli",None))
                try:
                    self.after(0,self._render_brain_settings)
                except Exception:
                    pass

        threading.Thread(target=work, daemon=True).start()

    def _show_cli(self, status):
        if not self.winfo_exists():
            return
        provider = status.provider
        self._cli_states[provider] = status
        if self._heavy_provider() != provider:
            return
        name = cli_brains.LABELS[provider]
        sub = _loc(f"sub_{provider}", self._lang)
        key = {"disabled": "cli_status_disabled", "not_installed": "cli_status_not_installed",
               "not_logged_in": "cli_status_not_logged_in", "ready": "cli_status_ready",
               "api_billing": "cli_status_api_billing"}.get(status.code, "cli_status_not_installed")
        ready = status.ready
        self.heavy_lamp.set_state("online" if ready else "offline")
        status_text = _loc("brain_gemini_google_connected",self._lang) if provider == "gemini" and status.method == "google" and ready else _loc(key,self._lang,name=name,sub=sub)
        self._set_heavy_status(status_text, theme.COLOR_TEXT if ready else theme.COLOR_TEXT_DIM)
        if status.code in ("ready", "api_billing"):
            # Like OpenRouter: a connected brain keeps its connection/settings page one click away on the card.
            action = ("cli_settings_btn", self._on_cli_action)
        else:
            action = {"not_installed": ("cli_install_btn", self._on_cli_action),
                      "not_logged_in": ("cli_login_btn", self._on_cli_action)}.get(status.code)
        self._layout_heavy_actions((_loc(action[0], self._lang, name=name), action[1]) if action else None)

    def _on_cli_action(self):
        """Opens the connect / settings page of the selected CLI (Codex, Gemini CLI, OpenCode) in this window."""
        self._open_cli_setup(self._heavy_provider())

    def _on_cli_open_window(self):
        """Opens the interactive Codex / Gemini console (the user works with it directly there)."""
        provider = self._heavy_provider()
        if cli_brains.open_window(provider, self.data):
            return
        self._set_heavy_status(_loc("cli_setup_open_window_failed", self._lang, name=cli_brains.LABELS[provider]),
                               theme.COLOR_DANGER)

    def _on_claude_action(self):
        """Opens the "Connect Claude" page in this window: install and sign-in are explained there."""
        self._open_claude_setup()

    def _on_claude_open_window(self):
        """Opens the interactive Claude Code window (the user works with Claude directly there)."""
        if claude_agent.open_claude_window(self.data):
            return
        self._set_heavy_status(_loc("claude_open_window_failed", self._lang), theme.COLOR_DANGER)

    def _open_setup(self, factory, pad=None):
        """Shows a page (a connection page or the settings) instead of the home column, in this same window.

        The page is built while the window keeps showing the home screen and appears whole in one paint
        (theme.freeze_redraw): before, the home column vanished first and the page's controls then popped in
        one by one."""
        if self._setup_page is not None:
            return
        self._close_model_picker()
        with theme.freeze_redraw(self):
            page = factory()
            self._home.pack_forget()
            page.pack(fill="both", expand=True, **(pad or SETTINGS_PAD))
            self._setup_page = page
            self._mark_nav()

    def _open_claude_setup(self):
        self._open_setup(lambda: claude_setup.ClaudeSetupPage(
            self, lang=self._lang, config=dict(self.data), status=self._claude_state,
            on_back=self._close_setup, on_changed=self._on_claude_changed))

    def _open_openrouter_setup(self):
        self._open_setup(lambda: openrouter_setup.OpenRouterSetupPage(
            self, lang=self._lang, config=dict(self.data), status=self._openrouter_state,
            on_back=self._close_setup, on_changed=self._on_openrouter_changed))

    def _open_cli_setup(self, provider: str):
        """Opens the "Connect Codex / Gemini CLI" page for the selected provider."""
        self._open_setup(lambda: cli_setup.CliSetupPage(
            self, provider=provider, lang=self._lang, config=dict(self.data),
            status=self._cli_states.get(provider), on_back=self._close_setup,
            on_changed=lambda status, p=provider: self._on_cli_changed(p, status)))

    def _on_claude_changed(self, status):
        """The setup page reports a new Claude state: keep the home card in sync."""
        self._claude_state = status
        if self._heavy_provider() == "claude":
            self._show_claude(status)

    def _on_openrouter_changed(self, status):
        """The setup page reports a new OpenRouter state: keep the home card in sync."""
        self._openrouter_state = status
        if self._heavy_provider() == "openrouter":
            self._show_openrouter(status)

    def _on_cli_changed(self, provider: str, status):
        """The setup page reports a new Codex / Gemini state: keep the home card in sync."""
        self._cli_states[provider] = status
        if self._heavy_provider() == provider:
            self._show_cli(status)

    def _close_setup_page(self):
        """Closes the connection page (if open) and stops what it was running."""
        page, self._setup_page = self._setup_page, None
        if page is not None:
            try:
                page.close()
            except Exception:
                pass

    def _close_setup(self):
        with theme.freeze_redraw(self):
            self._close_setup_page()
            self.data = load_config()      # the page saved a new key/provider/model: pick it up
            self._home.pack(fill="both", expand=True, **HOME_PAD)
            self._mark_nav()
        self._schedule_fit()
        self._refresh_heavy(use_cache=False)

    def _on_theme_pick(self, new_theme: str):
        # Every widget repaints for the new theme: shown once, finished, instead of card by card.
        with theme.freeze_redraw(self):
            theme.apply_theme(new_theme)
            self.data = update_config(theme=new_theme)
            self._refresh_theme_buttons()

    def _toggle_theme(self):
        # 'system' resolves to what Windows shows: the button always flips what is on screen.
        self._on_theme_pick("light" if theme.effective_theme() == "dark" else "dark")

    def _on_escape(self):
        page = self._setup_page
        if page is None:
            self._close_model_picker()
        elif isinstance(page, QuickSettingsPage):
            page._on_close()            # asks about unsaved edits first
        else:
            self._close_setup()

    def _refresh_theme_buttons(self):
        """The theme button shows the theme it switches TO (a moon in light mode, a sun in dark mode)."""
        if self._theme_icon is None:      # no Pillow: the font glyphs
            self.theme_switch.configure(text="☀" if theme.effective_theme() == "dark" else "☾")
        for orb in (getattr(self, "orb", None), getattr(self, "heavy_lamp", None)):
            if orb is not None:
                orb.set_state(orb._state)   # repaint the dot background for the theme

    # ------------------------------------------------------------------
    # Agent control (Start/Stop)
    # ------------------------------------------------------------------
    def _refresh_agent_state(self):
        """Updates the button and the label according to the agent state."""
        running = self._is_agent_running()
        if running:
            self.start_stop_btn.configure(text=theme.clean_label(_loc("stop_btn", self._lang)))
            theme.restyle_button(self.start_stop_btn, "secondary", "stop")
            self.subtitle_label.configure(text=theme.clean_label(_loc("agent_running", self._lang)))
            self.orb.set_state("starting" if self._loading is not None else "online")
        else:
            self.start_stop_btn.configure(text=theme.clean_label(_loc("start_btn", self._lang)))
            theme.restyle_button(self.start_stop_btn, "primary", "play")
            self.subtitle_label.configure(text=_loc("subtitle_ready", self._lang))
            self.orb.set_state("offline")
        # The "second brain window" capsule exists only while the agent (and its panel) runs.
        if hasattr(self, "heavy_status_label"):
            if self._heavy_provider() == "claude" and self._claude_state is not None:
                self._show_claude(self._claude_state)
            elif self._heavy_provider() == "openrouter" and self._openrouter_state is not None:
                self._show_openrouter(self._openrouter_state)
            elif self._heavy_provider() in getattr(self, "_cli_states", {}):
                self._show_cli(self._cli_states[self._heavy_provider()])

    def _is_agent_running(self) -> bool:
        """Checks whether the child agent process is alive."""
        if self._agent_proc is None:
            return False
        if self._agent_proc.poll() is None:
            return True

        self._agent_exit_code=self._agent_proc.returncode
        self._agent_proc = None
        self._agent_pid = None
        return False

    def _exit_message(self):
        code=getattr(self,"_agent_exit_code",None)
        text = _loc("agent_exit_log", self._lang)
        return text if code is None else f"{text} (0x{code & 0xffffffff:08X})"

    def _on_start_stop(self):
        """Main button handler: Start ↔ Stop."""
        if self._is_agent_running():
            self._stop_agent()
        else:
            self._start_agent()

    def _start_agent(self):
        """Starts the agent as a separate process (--agent); the window stays."""
        if self._is_agent_running():
            return

        try:
            AGENT_READY_FILE.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            self._agent_exit_code=None
            self._agent_proc = subprocess.Popen(
                _agent_command(),
                cwd=os.path.dirname(os.path.abspath(sys.argv[0])),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self._agent_pid = self._agent_proc.pid
            print(f"[System]: Agent started (PID {self._agent_pid}). The window stays active.")
        except Exception as e:
            print(f"[System]: Failed to start the agent: {e}")
            self._agent_proc = None
            self._agent_pid = None
            self.subtitle_label.configure(text=f"{_loc('err_title', self._lang)}: {e}")
            self.orb.set_state("error")
            return

        self._refresh_agent_state()
        self._show_loading()
        self.orb.set_state("starting")
        self._poll_loading()

    def _stop_agent(self):
        """Stop the owned agent without permitting a second start until it exits."""
        self._hide_loading()
        self._agent_expected=False
        proc=self._agent_proc
        if proc is None or proc.poll() is not None:
            self._refresh_agent_state()
            return
        if getattr(self,"_stopping_agent",None) is proc:
            return
        self._stopping_agent=proc
        # Keep the Popen until it really exits: Start and Restart cannot
        # race the asynchronous kill and create a second active worker.
        threading.Thread(target=_kill_agent_tree,args=(proc,),name="pixie-agent-stop",daemon=True).start()
        deadline=time.monotonic()+15
        def finish_stop():
            if self._agent_proc is not proc:
                self._stopping_agent=None
                return
            if proc.poll() is not None or time.monotonic()>=deadline:
                self._stopping_agent=None
                self._refresh_agent_state()
                return
            self.after(150,finish_stop)
        self.after(150,finish_stop)

    def _poll_agent(self):
        """Periodically (every 2 s) checks whether the agent is alive and updates the button."""
        self._agent_poll_job = None
        if not self._is_agent_running():
            died = self._agent_expected
            self._agent_expected = False
            self._refresh_agent_state()
            if died:      # not stopped by the user: say so instead of quietly showing "ready" again
                self.subtitle_label.configure(text=self._exit_message())
                self.orb.set_state("error")
            return
        self._agent_poll_job = self.after(2000, self._poll_agent)

    # ------------------------------------------------------------------
    # Loading screen: the agent needs 5–10 s (process start, imports, connecting
    # to Gemini Live). Until it has written AGENT_READY_FILE, play the animation.
    # ------------------------------------------------------------------
    def _show_loading(self):
        """The loading card alone, without the window around it: the home window hides while Pixie starts
        and comes back when it is ready (or failed, or Stop was pressed)."""
        self._hide_loading()
        self._loading_started = time.monotonic()
        self._loading_wall_start = time.time()
        card_bg = theme.current_color(theme.COLOR_CARD)
        edge = theme.current_color(theme.COLOR_BORDER_STRONG)
        pop = tkinter.Toplevel(self)
        pop.withdraw()
        pop.overrideredirect(True)
        pop.configure(bg=card_bg)
        theme.set_window_icon(pop)
        box = ctk.CTkFrame(pop, fg_color=theme.COLOR_CARD, corner_radius=0, border_width=0)
        box.pack(fill="both", expand=True)
        self._spinner = theme.Aura(box, size=200)
        self._spinner.pack(padx=60, pady=(24, 6))
        self._spinner.set_state("starting")
        ctk.CTkLabel(
            box, text=_loc("loading_title", self._lang, name=self.data.get("assistant_name", "Pixie")),
            font=theme.FONT_TITLE, text_color=theme.COLOR_TEXT, wraplength=300, justify="center",
        ).pack(padx=30)
        self._loading_step = ctk.CTkLabel(
            box, text=_loc("loading_step1", self._lang), font=theme.FONT_SUBTITLE,
            text_color=theme.COLOR_TEXT_DIM, wraplength=300, justify="center",
        )
        self._loading_step.pack(padx=30, pady=(8, 20))
        theme.button(box, _loc("stop_btn", self._lang), "secondary", width=180, icon_name="stop",
                     command=self._stop_agent).pack(pady=(0, 30))

        # The card gets a fixed size below, so measure it with the LONGEST step text: measured with step 1, the
        # longer «Загружаю инструменты и проект…» / «Подключаюсь к Gemini Live…» were cut off on both sides.
        steps = [_loc(k, self._lang) for k in ("loading_step1", "loading_step2", "loading_step3")]
        self._loading_step.configure(text=max(steps, key=len))
        pop.update_idletasks()
        w, h = pop.winfo_reqwidth(), pop.winfo_reqheight()
        self._loading_step.configure(text=steps[0])

        # Centred where the home window is, then the window itself goes away.
        cx = self.winfo_rootx() + self.winfo_width() // 2
        cy = self.winfo_rooty() + self.winfo_height() // 2
        left, top, right, bottom = theme._work_area(self)
        x = max(left, min(cx - w // 2, right - w))
        y = max(top, min(cy - h // 2, bottom - h))
        pop.geometry(f"{w}x{h}+{x}+{y}")
        pop.deiconify()
        theme._round_window(pop, edge, large=True)
        pop.lift()
        pop.focus_force()

        # The card has no title bar: it can be dragged by any empty spot.
        drag = {}

        def press(e):
            drag["xy"] = (e.x_root - pop.winfo_x(), e.y_root - pop.winfo_y())

        def move(e):
            if "xy" in drag:
                dx, dy = drag["xy"]
                pop.geometry(f"+{e.x_root - dx}+{e.y_root - dy}")

        for widget in (box, self._spinner):
            tkinter.Misc.bind(widget, "<ButtonPress-1>", press, "+")
            tkinter.Misc.bind(widget, "<B1-Motion>", move, "+")

        self._loading = pop
        self._loading_hid_home = True
        self.withdraw()

    def _hide_loading(self, minimize: bool = False):
        """Closes the loading card and brings the home window back. minimize=True (Pixie is up and running):
        the window comes back minimized to the taskbar, out of the way of Unreal; the floating panel is Pixie's
        control from here on, and the taskbar button opens the home screen again."""
        if self._loading is not None:
            pop, self._loading = self._loading, None
            try:
                self._spinner.set_state("offline")
            except Exception:
                pass
            # The home window returns where the card was (the user may have moved it).
            try:
                if getattr(self, "_loading_hid_home", False):
                    cx = pop.winfo_rootx() + pop.winfo_width() // 2
                    cy = pop.winfo_rooty() + pop.winfo_height() // 2
                    w, h = self.winfo_width(), self.winfo_height()
                    left, top, right, bottom = theme._work_area(self)
                    x = max(left, min(cx - w // 2, right - w))
                    y = max(top, min(cy - h // 2, bottom - h))
                    self.geometry(f"+{x}+{y}")
            except Exception:
                pass
            try:
                pop.destroy()
            except Exception:
                pass
        if getattr(self, "_loading_hid_home", False):
            self._loading_hid_home = False
            try:
                if minimize:
                    self.iconify()
                else:
                    self.deiconify()
                    self.lift()
                    self.focus_force()
            except Exception:
                pass

    def _agent_is_ready(self) -> bool:
        # The file is deleted before launch, so it is enough that it appeared after
        # the start. We do not compare the PID: when running from source through a venv on Windows,
        # python.exe is a redirector, and the agent's PID differs from Popen.pid.
        try:
            return AGENT_READY_FILE.stat().st_mtime >= self._loading_wall_start - 1
        except OSError:
            return False

    def _poll_loading(self):
        if self._loading is None:
            return
        if not self._is_agent_running():
            # The agent exited before it could connect (no key, no network…).
            self._hide_loading()
            self._refresh_agent_state()
            self.subtitle_label.configure(text=self._exit_message())
            self.orb.set_state("error")
            return
        if self._agent_is_ready():
            self._hide_loading(minimize=True)      # Pixie is running: the app gets out of the way
            self._refresh_agent_state()
            self._agent_expected = True
            if self._agent_poll_job is None:       # one watcher, however often Pixie is stopped and started
                self._poll_agent()
            return
        elapsed = time.monotonic() - self._loading_started
        if elapsed >= LOADING_SLOW_SEC:
            step = "loading_slow"
        elif elapsed >= 5:
            step = "loading_step3"
        elif elapsed >= 2:
            step = "loading_step2"
        else:
            step = "loading_step1"
        self._loading_step.configure(text=_loc(step, self._lang))
        self.after(LOADING_POLL_MS, self._poll_loading)

    # ------------------------------------------------------------------
    # Settings / Exit
    # ------------------------------------------------------------------
    def _on_settings(self):
        """Opens the settings as a page of this window (it used to destroy the window and open another one).

        The page is kept after the first visit and shown again while the values it displays are unchanged:
        building its ~240 widgets is what made opening the settings slow."""
        if isinstance(self._setup_page, QuickSettingsPage):
            return
        if self._setup_page is not None:
            self._close_setup()             # from a connection page straight to the settings
        # A running Pixie keeps running: looking at the settings used to switch her off. After Save she is restarted
        # with the new values (see _settings_saved).
        current = load_config()
        cached = getattr(self, "_settings_page", None)
        if cached is not None and not cached.reusable_for(current):
            cached.close()
            cached = None
        self.title(_loc("settings_window_title", self._lang))
        if cached is not None:
            cached.reuse(current)
            self._open_setup(lambda: cached, pad=SETTINGS_PAD)
            return

        def build():
            page = QuickSettingsPage(self, on_back=self._close_settings, on_saved=self._settings_saved)
            self._settings_page = page
            return page

        self._open_setup(build, pad=SETTINGS_PAD)

    def _hide_settings_page(self):
        """Takes the settings page off screen but keeps it built for the next visit."""
        self.title(_loc("window_title", self._lang, name=self.data.get("assistant_name", "Pixie")))
        page, self._setup_page = self._setup_page, None
        if page is not None:
            page.pack_forget()

    def _close_settings(self):
        """"← Back" on the settings page: the home screen as it was."""
        with theme.freeze_redraw(self):
            self._hide_settings_page()
            self._home.pack(fill="both", expand=True, **HOME_PAD)
            self._mark_nav()
        self._schedule_fit()

    def _settings_saved(self, _data, language_changed: bool):
        """"Save" on the settings page: back home, redrawn with the new name, language, project, theme…"""
        with theme.freeze_redraw(self):
            self._hide_settings_page()
            if language_changed and getattr(self, "_settings_page", None) is not None:
                self._settings_page.close()         # its texts are in the old language
                self._settings_page = None
            before = self.data
            self.data = load_config()
            self._lang = self.data.get("language", "en")
            theme.apply_theme(self.data.get("theme", "system"))
            self.title(_loc("window_title", self._lang, name=self.data.get("assistant_name", "Pixie")))
            self._rebuild_home()
        self._schedule_fit()
        # Only what Pixie reads at her start needs a restart; the theme or the microphone mode do not.
        if self._is_agent_running() and any(before.get(k) != self.data.get(k) for k in AGENT_START_KEYS):
            self._restart_agent()

    def _restart_agent(self):
        """Stop, wait until the old process is really gone (it holds the global hotkeys and the microphone), start."""
        old = self._agent_proc
        self._stop_agent()
        deadline = time.monotonic() + 8

        def wait():
            if old is not None and old.poll() is None:
                if time.monotonic()<deadline:
                    self.after(150,wait)
                return
            if not self._is_agent_running():
                self._start_agent()

        wait()

    def _rebuild_home(self):
        """Builds the home column again in place (same window, no flicker: called inside freeze_redraw)."""
        if getattr(self, "_plugin_retry_job", None):
            try:
                self.after_cancel(self._plugin_retry_job)
            except Exception:
                pass
            self._plugin_retry_job = None
        self._close_model_picker()
        old, old_side = self._home, self._side
        self._update_banner = None
        self._update_status_label = None
        self._update_buttons = None
        self._update_slot = None
        self._build_ui()
        for part in (old, old_side):
            try:
                part.destroy()
            except Exception:
                pass
        tkinter.Misc.bind(self._home, "<Configure>", lambda _e: self._schedule_fit(), "+")
        self._refresh_agent_state()
        if self._update_info is not None:
            self._show_update_banner(self._update_info)

    def _on_exit(self):
        """Closing with the X: finish this dashboard's own agent, if any."""
        # The setup page may be waiting for a key check or downloading a model list: stop it first
        self._close_setup_page()
        if self._update_cancel is not None:
            self._update_cancel.set()      # a Pixie update still downloading stops with the window

        # The Popen belongs to this dashboard, not to another Pixie window.
        proc = self._agent_proc
        self._agent_proc = None
        self._agent_pid = None
        if proc is not None:
            _kill_agent_tree(proc)

        self.action = "exit"
        self.destroy()


def run_dashboard(app_version: str = "") -> str:
    """Shows the home screen. Returns 'start' or 'exit'.

    If the user opened Settings, the dashboard is shown again after the wizard closes
    (without restarting the process). app_version is the running APP_VERSION (main.py) —
    it is compared with the newest GitHub release for the update banner.
    """
    while True:
        dash = Dashboard(app_version)
        dash.mainloop()
        if dash.action == "settings_done":
            continue
        return dash.action


def run_agent_from_dashboard() -> None:
    """Entry point for the child agent process (started with --agent).

    Called from main.py when the process was started with the --agent flag:
    skips the dashboard and runs the agent's main logic right away.
    """
    from main import main as agent_main
    agent_main()


if __name__ == "__main__":
    print(run_dashboard())
