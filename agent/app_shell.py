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

import claude_agent
import claude_setup
import licensing
import openrouter_agent
import openrouter_setup
import ue_versions
import ui_theme as theme
import updates
from config_loader import BASE_DIR, load_config, update_config
from localization import _ as _loc, personality_label, project_label

PRICING_URL = licensing.PRO_PURCHASE_URL  # single purchase URL: the website's pricing section
WINDOW_SIZE = "540x760"
PLUGIN_RETRY_MS = 5000      # plugin files locked by a running editor: try again by itself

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
    return [sys.executable, os.path.abspath("main.py"), AGENT_ARG]


def _kill_agent_tree(pid: int) -> bool:
    """Forcefully terminates the agent process together with all its child processes.

    Uses taskkill /PID <pid> /T /F, the most reliable way on Windows:
    it kills both the process and its whole tree (audio/video threads, subprocesses).
    """
    if not pid:
        return False
    try:
        proc = subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return proc.returncode == 0
    except Exception:
        return False


def _kill_all_pixie_agents() -> bool:
    """Kills ALL Pixie agent processes (Pixie.exe / python main.py --agent).

    Used when the window is closed (the X) so that no hanging agent processes
    are left in Task Manager.
    """
    killed_any = False
    try:
        # Kill all Pixie.exe processes (except ours! taskkill /IM itself
        # does not touch the current process, only others with the same name)
        proc = subprocess.run(
            ["taskkill", "/IM", "Pixie.exe", "/F"],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0:
            killed_any = True
    except Exception:
        pass

    try:
        # In case of running in development mode (python main.py --agent):
        # look for python processes whose command line contains --agent.
        out = subprocess.run(
            ["wmic", "process", "where", "name='python.exe'", "get", "ProcessId,CommandLine", "/format:csv"],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for line in (out.stdout or "").splitlines():
            if AGENT_ARG in line:
                # CSV: Node,CommandLine,ProcessId
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 3 and parts[-1].isdigit():
                    pid = int(parts[-1])
                    if pid != os.getpid():
                        if _kill_agent_tree(pid):
                            killed_any = True
    except Exception:
        pass

    return killed_any


class _ScrollArea(ctk.CTkScrollableFrame):
    """Scrollable container for the home cards.

    CustomTkinter registers a CTkScrollableFrame for light/dark switches but never repaints its
    canvas, so the area around the cards would keep the old theme's colour. This subclass
    recolours it (the frame is transparent: the canvas shows the window background).
    """

    def _set_appearance_mode(self, mode_string: str):
        super()._set_appearance_mode(mode_string)
        try:
            bg = self._apply_appearance_mode(self._parent_frame.cget("bg_color"))
            tkinter.Frame.configure(self, bg=bg)      # the cards' own frame, under the canvas
            self._parent_canvas.configure(bg=bg)
        except Exception:
            pass

    def scroll_to_bottom(self) -> None:
        """Brings the last block of the column into view (the update banner lives under Exit)."""
        try:
            self.update_idletasks()
            bbox = self._parent_canvas.bbox("all")
            if bbox and bbox[3] > self._parent_canvas.winfo_height():
                self._parent_canvas.yview_moveto(1.0)
        except Exception:
            pass


class Dashboard(ctk.CTk):
    def __init__(self, app_version: str = ""):
        super().__init__()
        self.action = "exit"
        self.data = load_config()
        self._lang = self.data.get("language", "en")
        theme.apply_theme(self.data.get("theme", "light"))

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
        self._loading: ctk.CTkFrame | None = None
        self._loading_started = 0.0
        self._loading_wall_start = 0.0

        self.title(_loc("window_title", self._lang, name=self.data.get("assistant_name", "Pixie")))
        self.geometry(WINDOW_SIZE)
        self.minsize(480, 700)
        self.configure(fg_color=theme.COLOR_BG)
        self.protocol("WM_DELETE_WINDOW", self._on_exit)

        self._build_ui()
        self._refresh_agent_state()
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

    def _build_ui(self):
        # The home cards live in their own scrollable frame: a connection page (Claude or OpenRouter)
        # replaces them here, and a short window scrolls them instead of cutting a card off.
        self._setup_page = None
        self._home = _ScrollArea(self, fg_color="transparent",
                                 scrollbar_button_color=theme.COLOR_CONTROL,
                                 scrollbar_button_hover_color=theme.COLOR_CONTROL_HOVER)
        self._home.pack(fill="both", expand=True, padx=26, pady=22)
        outer = self._home
        name = self.data.get("assistant_name", "Pixie")

        # --- Header island: status dot (as on the panel), name, status, theme ---
        head = theme.card(outer)
        head.pack(fill="x", pady=(0, 14))
        head_row = ctk.CTkFrame(head, fg_color="transparent")
        head_row.pack(fill="x", padx=16, pady=14)
        self.orb = theme.StatusOrb(head_row, size=34)
        self.orb.pack(side="left", padx=(0, 10))
        titles = ctk.CTkFrame(head_row, fg_color="transparent")
        titles.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(titles, text=name, font=theme.FONT_TITLE, text_color=theme.COLOR_TEXT,
                     anchor="w", height=30).pack(anchor="w")
        self.subtitle_label = ctk.CTkLabel(
            titles, text=_loc("subtitle_ready", self._lang), font=theme.FONT_BODY,
            text_color=theme.COLOR_TEXT_DIM, anchor="w", justify="left", wraplength=280,
        )
        self.subtitle_label.pack(anchor="w")
        self._theme_labels = {"light": _loc("light_btn", self._lang), "dark": _loc("dark_btn", self._lang)}
        self.theme_switch = theme.segmented(
            head_row, values=list(self._theme_labels.values()), width=150,
            command=lambda label: self._on_theme_pick(
                next(k for k, v in self._theme_labels.items() if v == label)),
        )
        self.theme_switch.pack(side="right")
        self._refresh_theme_buttons()

        # --- Status island: plan and assistant profile ---
        status_card = theme.card(outer)
        status_card.pack(fill="x", pady=(0, 14))
        pro_status = licensing.get_license_status()
        is_pro = getattr(pro_status, "valid", False)
        badge_row = ctk.CTkFrame(status_card, fg_color="transparent")
        badge_row.pack(fill="x", padx=16, pady=(14, 6))
        ctk.CTkLabel(
            badge_row, text=_loc("pro_active", self._lang) if is_pro else _loc("free_plan", self._lang),
            font=theme.FONT_LABEL, corner_radius=12, height=26,
            fg_color=theme.ACCENT if is_pro else theme.COLOR_CONTROL,
            text_color="#ffffff" if is_pro else theme.COLOR_TEXT,
        ).pack(side="left", ipadx=8)
        details = _loc("details_line", self._lang,
            voice=self.data.get('voice_name', 'Aoede'),
            personality=personality_label(self.data.get("personality", ""), self._lang),
            project=project_label(self.data.get("project_type", ""), self._lang),
        )
        ctk.CTkLabel(
            status_card, text=details, font=theme.FONT_BODY, text_color=theme.COLOR_TEXT_DIM,
            justify="left", anchor="w", wraplength=460,
        ).pack(anchor="w", padx=16, pady=(0, 14))

        self._build_ue_card(outer)
        self._build_heavy_card(outer)

        # --- Main Start/Stop button ---
        self.start_stop_btn = theme.button(outer, _loc("start_btn", self._lang), "primary", height=50,
                                           command=self._on_start_stop)
        self.start_stop_btn.pack(fill="x", pady=(4, 10))

        row = ctk.CTkFrame(outer, fg_color="transparent")
        row.pack(fill="x", pady=(0, 8))
        row.grid_columnconfigure((0, 1), weight=1, uniform="half")
        theme.button(row, _loc("settings_btn", self._lang), "secondary", command=self._on_settings).grid(
            row=0, column=0, sticky="ew", padx=(0, 5))
        pro_btn = theme.button(row, _loc("manage_sub", self._lang) if is_pro else _loc("get_pro", self._lang),
                               "secondary", text_color=theme.ACCENT_2, command=lambda: webbrowser.open(PRICING_URL))
        pro_btn.grid(row=0, column=1, sticky="ew", padx=(5, 0))

        if not is_pro:
            ctk.CTkLabel(
                outer, text=_loc("pro_hint", self._lang),
                font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM, wraplength=460, justify="center",
            ).pack(pady=(4, 6))

        theme.button(outer, _loc("exit_btn", self._lang), "ghost", height=32, font=theme.FONT_SMALL,
                     command=self._on_exit).pack(pady=(6, 0))

        # --- Update banner slot: the lowest block of the home screen, under the Exit button ---
        # It is a normal card in the home column (the column scrolls, so it never covers a card).
        # Packed only while there is something to offer (see _show_update_banner), so with
        # everything current it takes no space.
        self._update_slot = ctk.CTkFrame(outer, fg_color="transparent")

    # ------------------------------------------------------------------
    # Unreal Engine: version + PixieBridge plugin (Blueprint logic)
    # ------------------------------------------------------------------
    def _build_ue_card(self, outer):
        """The "Unreal Engine" island: version choice and one-click plugin install.

        The version decides which references/recipes/plugin Pixie uses (ue_versions/<version>).
        If no version is chosen yet, take it from the .uproject of the project set in the settings.
        """
        if self.data.get("project_type") == "no_ue":
            return  # the user works without Unreal: no card needed
        card = theme.card(outer)
        card.pack(fill="x", pady=(0, 14))

        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(12, 2))
        theme.section_title(row, _loc("ue_card_title", self._lang)).pack(side="left")

        versions = ue_versions.available_versions()
        project_version = ue_versions.best_version_for_project(self.data.get("ue_project_path"))
        if project_version and not self.data.get("ue_version_user_set") and self.data.get("ue_version") != project_version:
            # Follow the project's engine version until the user picks one by hand.
            self.data = update_config(ue_version=project_version)
        self.ue_version_var = ctk.StringVar(value=ue_versions.selected_version(self.data))
        self._ue_menu_var = ctk.StringVar(value=f"UE {self.ue_version_var.get()}")
        theme.option_menu(
            row, values=[f"UE {v}" for v in versions], width=110,
            variable=self._ue_menu_var, command=self._on_ue_version_pick,
        ).pack(side="right")
        ctk.CTkLabel(row, text=_loc("ue_version_label", self._lang), font=theme.FONT_BODY,
                     text_color=theme.COLOR_TEXT_DIM).pack(side="right", padx=(0, 8))

        self.ue_status_label = ctk.CTkLabel(
            card, text="", font=theme.FONT_BODY, text_color=theme.COLOR_TEXT_DIM,
            justify="left", anchor="w", wraplength=460,
        )
        self.ue_status_label.pack(fill="x", padx=16, pady=(4, 14))
        self.ue_retry_btn = theme.button(card, _loc("ue_retry_btn", self._lang), "secondary", height=32,
                                         command=lambda: self._ensure_plugin(force_note=True))
        self._plugin_retry_job = None
        self._ensure_plugin()

    def _on_ue_version_pick(self, label: str):
        version = label.replace("UE", "").strip()
        if version == self.ue_version_var.get():
            return
        self.ue_version_var.set(version)
        self.data = update_config(ue_version=version, ue_version_user_set=True)
        note = _loc("ue_restart_hint", self._lang) if self._is_agent_running() else ""
        self._ensure_plugin(note)

    def _ensure_plugin(self, note: str = "", force_note: bool = False):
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
        elif result.code == "locked":
            lines.append(_loc("ue_plugin_waiting_editor", self._lang))
            self._plugin_retry_job = self.after(PLUGIN_RETRY_MS, self._ensure_plugin)
        else:
            lines.append(_loc("ue_install_failed", self._lang, error=result.detail))
            retry = True
        if note:
            lines.append(note)
        self.ue_status_label.configure(text="\n".join(lines), text_color=color)
        self.ue_retry_btn.pack_forget()
        if retry:
            self.ue_status_label.pack_configure(pady=(4, 4))
            self.ue_retry_btn.pack(fill="x", padx=16, pady=(4, 14))
        else:
            self.ue_status_label.pack_configure(pady=(4, 14))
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
            self._update_slot.pack(fill="x", pady=(10, 0))
        card = theme.card(self._update_slot)
        card.pack(fill="x")
        self._update_banner = card

        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(12, 2))
        theme.section_title(row, view["title"]).pack(side="left")
        ctk.CTkLabel(card, text=view["desc"], font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM,
                     justify="left", anchor="w", wraplength=460).pack(fill="x", padx=16, pady=(4, 10))

        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(fill="x", padx=16, pady=(0, 14))
        self._update_buttons = buttons
        self._update_status_label = ctk.CTkLabel(
            card, text="", font=theme.FONT_SMALL, text_color=theme.COLOR_DANGER,
            justify="left", anchor="w", wraplength=460,
        )
        if self._app_updating:
            self._render_update_progress()
        else:
            self._render_update_buttons(view["buttons"])
        self._reveal_update_banner()

    def _reveal_update_banner(self):
        """Scrolls the home column down to the banner once, when it first appears.

        The banner is the last block (under the Exit button) and the column is taller than the
        window, so without this the notice would sit just below the visible part of the page.
        """
        if self._update_revealed:
            return
        self._update_revealed = True
        try:
            self.after_idle(self._home.scroll_to_bottom)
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
        self._update_progress_label = ctk.CTkLabel(
            buttons, text="", font=theme.FONT_SMALL, text_color=theme.ACCENT_2,
            justify="left", anchor="w", wraplength=460)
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
        label.pack(fill="x", padx=16, pady=(0, 14))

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
        dest = updates.user_backup_dir().parent / "updates" / updates.INSTALLER_NAME
        last = {"t": 0.0}

        def on_progress(done, total):
            now = time.monotonic()
            if now - last["t"] < 0.15 and done != total:
                return      # ~7 repaints a second is plenty
            last["t"] = now
            self._ui_call(lambda: self._on_update_progress(done, total))

        def work():
            try:
                path = updates.download_file(updates.installer_urls(version), dest, on_progress, cancel)
            except updates.DownloadCancelled:
                self._ui_call(lambda: self._on_update_failed(""))
                return
            except Exception:
                self._ui_call(lambda: self._on_update_failed("update_download_failed"))
                return
            self._ui_call(lambda: self._on_update_downloaded(path))

        threading.Thread(target=work, daemon=True).start()

    def _ui_call(self, callback):
        try:
            self.after(0, callback)
        except Exception:
            pass    # the window is gone

    def _on_update_progress(self, done, total):
        if not self._app_updating or not self.winfo_exists():
            return
        self._update_bytes = (done, total)
        self._paint_update_progress()

    def _cancel_app_update(self):
        if self._update_cancel is not None:
            self._update_cancel.set()

    def _on_update_failed(self, key: str):
        if not self.winfo_exists():
            return
        self._app_updating = False
        self._update_phase = ""
        view = updates.banner_view(self._update_info, self._lang, self._app_version) if self._update_info else None
        if view is not None and self._update_buttons is not None:
            self._render_update_buttons(view["buttons"])
        if key:
            self._set_update_status(_loc(key, self._lang))

    def _on_update_downloaded(self, path):
        """The installer is here: save the settings aside, start it silently and close Pixie for it."""
        if not self.winfo_exists():
            return
        self._update_phase = "installing"
        self._paint_update_progress()
        self.update_idletasks()
        try:
            updates.backup_user_data(BASE_DIR, from_version=self._app_version,
                                     to_version=self._update_info.app_latest if self._update_info else "")
        except Exception:
            pass    # the installer keeps these files anyway: the backup is only a spare copy
        try:
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            subprocess.Popen(updates.installer_command(path, BASE_DIR), close_fds=True, creationflags=flags)
        except Exception:
            self._on_update_failed("update_start_failed")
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
        chosen = str(self.data.get("heavy_provider") or "claude").strip().lower()
        return chosen if chosen in ("claude", "openrouter") else "claude"

    def _provider_enabled(self, provider: str) -> bool:
        flag = "claude_enabled" if provider == "claude" else "openrouter_enabled"
        return bool(self.data.get(flag, True))

    def _build_heavy_card(self, outer):
        if self.data.get("project_type") == "no_ue":
            return
        card = theme.card(outer)
        card.pack(fill="x", pady=(0, 14))
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(12, 2))
        theme.section_title(row, _loc("heavy_card_title", self._lang)).pack(side="left")
        self.heavy_switch_var = ctk.BooleanVar(value=self._provider_enabled(self._heavy_provider()))
        self.heavy_switch = ctk.CTkSwitch(row, text="", variable=self.heavy_switch_var, width=46,
                                          command=self._on_heavy_toggle, progress_color=theme.ACCENT)
        self.heavy_switch.pack(side="right")
        # Switcher: which brain takes the heavy tasks (brand names: the same in every language).
        self.provider_switch = theme.segmented(card, ["Claude", "OpenRouter"], command=self._on_provider_pick,
                                               width=380)
        self.provider_switch.pack(fill="x", padx=16, pady=(2, 2))
        self.provider_switch.set("Claude" if self._heavy_provider() == "claude" else "OpenRouter")
        self.heavy_status_label = ctk.CTkLabel(
            card, text=_loc("openrouter_checking" if self._heavy_provider() == "openrouter" else "claude_checking",
                            self._lang),
            font=theme.FONT_BODY, text_color=theme.COLOR_TEXT_DIM, justify="left", anchor="w", wraplength=460)
        self.heavy_status_label.pack(fill="x", padx=16, pady=(4, 14))
        self.heavy_btn = theme.button(card, "", "secondary", height=32, command=self._on_heavy_action)
        self._claude_state = None
        self._openrouter_state = None
        self._refresh_heavy(use_cache=True)

    def _on_provider_pick(self, label: str):
        provider = "claude" if label == "Claude" else "openrouter"
        if provider == self._heavy_provider():
            return
        self.data = update_config(heavy_provider=provider)
        self.heavy_switch_var.set(self._provider_enabled(provider))
        self._refresh_heavy(use_cache=True)

    def _on_heavy_toggle(self):
        flag = "claude_enabled" if self._heavy_provider() == "claude" else "openrouter_enabled"
        self.data = update_config(**{flag: bool(self.heavy_switch_var.get())})
        self._refresh_heavy(use_cache=True)

    def _on_heavy_action(self):
        """Opens the connection page of the selected brain (Claude or OpenRouter)."""
        if self._heavy_provider() == "openrouter":
            self._open_openrouter_setup()
        else:
            self._open_claude_setup()

    def _refresh_heavy(self, use_cache: bool = False):
        if not hasattr(self, "heavy_status_label"):
            return      # the card is hidden (no Unreal project chosen)
        key = "openrouter_checking" if self._heavy_provider() == "openrouter" else "claude_checking"
        self.heavy_status_label.configure(text=_loc(key, self._lang), text_color=theme.COLOR_TEXT_DIM)
        self.heavy_btn.pack_forget()
        if self._heavy_provider() == "openrouter":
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
        color = theme.COLOR_SUCCESS if status.code == "ready" else theme.COLOR_TEXT_DIM
        self.heavy_status_label.configure(text=_loc(key, self._lang), text_color=color)
        self.heavy_btn.pack_forget()
        action = {"not_installed": ("claude_install_btn", self._on_claude_action),
                  "not_logged_in": ("claude_login_btn", self._on_claude_action),
                  "ready": ("claude_open_window_btn", self._on_claude_open_window),
                  "api_billing": ("claude_open_window_btn", self._on_claude_open_window)}.get(status.code)
        if action:
            text_key, command = action
            self.heavy_btn.configure(text=_loc(text_key, self._lang), state="normal", command=command)
            self.heavy_status_label.pack_configure(pady=(4, 4))
            self.heavy_btn.pack(fill="x", padx=16, pady=(4, 14))
        else:
            self.heavy_status_label.pack_configure(pady=(4, 14))

    def _refresh_openrouter(self, use_cache: bool = False):
        cfg = dict(self.data)

        def work():
            status = openrouter_agent.check_status(cfg, use_cache=use_cache)
            try:
                self.after(0, lambda: self._show_openrouter(status))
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
        color = theme.COLOR_SUCCESS if status.code == "ready" else theme.COLOR_TEXT_DIM
        self.heavy_status_label.configure(text=_loc(key, self._lang, model=status.model), text_color=color)
        self.heavy_btn.pack_forget()
        action = {"no_key": ("openrouter_connect_btn", self._on_openrouter_action),
                  "invalid_key": ("openrouter_connect_btn", self._on_openrouter_action),
                  "no_model": ("openrouter_choose_model_btn", self._on_openrouter_action),
                  "network": ("openrouter_connect_btn", self._on_openrouter_action),
                  "error": ("openrouter_connect_btn", self._on_openrouter_action),
                  "ready": ("openrouter_settings_btn", self._on_openrouter_action)}.get(status.code)
        if action:
            text_key, command = action
            self.heavy_btn.configure(text=_loc(text_key, self._lang), state="normal", command=command)
            self.heavy_status_label.pack_configure(pady=(4, 4))
            self.heavy_btn.pack(fill="x", padx=16, pady=(4, 14))
        else:
            self.heavy_status_label.pack_configure(pady=(4, 14))

    def _on_openrouter_action(self):
        self._open_openrouter_setup()

    def _on_claude_action(self):
        """Opens the "Connect Claude" page in this window: install and sign-in are explained there."""
        self._open_claude_setup()

    def _on_claude_open_window(self):
        """Opens the interactive Claude Code window (the user works with Claude directly there)."""
        if claude_agent.open_claude_window(self.data):
            return
        self.heavy_status_label.configure(text=_loc("claude_open_window_failed", self._lang),
                                          text_color=theme.COLOR_DANGER)

    def _open_setup(self, factory):
        """Packs a connection page (Claude or OpenRouter) instead of the home cards."""
        if self._setup_page is not None:
            return
        self._home.pack_forget()
        page = factory()
        page.pack(fill="both", expand=True, padx=26, pady=22)
        self._setup_page = page

    def _open_claude_setup(self):
        self._open_setup(lambda: claude_setup.ClaudeSetupPage(
            self, lang=self._lang, config=dict(self.data), status=self._claude_state,
            on_back=self._close_setup, on_changed=self._on_claude_changed))

    def _open_openrouter_setup(self):
        self._open_setup(lambda: openrouter_setup.OpenRouterSetupPage(
            self, lang=self._lang, config=dict(self.data), status=self._openrouter_state,
            on_back=self._close_setup, on_changed=self._on_openrouter_changed))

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

    def _close_setup_page(self):
        """Closes the connection page (if open) and stops what it was running."""
        page, self._setup_page = self._setup_page, None
        if page is not None:
            try:
                page.close()
            except Exception:
                pass

    def _close_setup(self):
        self._close_setup_page()
        self.data = load_config()      # the page saved a new key/provider/model: pick it up
        self._home.pack(fill="both", expand=True, padx=26, pady=22)
        self._refresh_heavy(use_cache=False)

    def _on_theme_pick(self, new_theme: str):
        theme.apply_theme(new_theme)
        self.data = update_config(theme=new_theme)
        self._refresh_theme_buttons()

    def _refresh_theme_buttons(self):
        """The selected theme is highlighted in the pill toggle."""
        selected = self.data.get("theme", "light")
        self.theme_switch.set(self._theme_labels.get(selected, self._theme_labels["light"]))
        if hasattr(self, "orb"):
            self.orb.set_state(self.orb._state)   # repaint the dot background for the theme

    # ------------------------------------------------------------------
    # Agent control (Start/Stop)
    # ------------------------------------------------------------------
    def _refresh_agent_state(self):
        """Updates the button and the label according to the agent state."""
        running = self._is_agent_running()
        if running:
            self.start_stop_btn.configure(text=_loc("stop_btn", self._lang))
            theme.restyle_button(self.start_stop_btn, "danger")
            self.subtitle_label.configure(text=_loc("agent_running", self._lang))
            self.orb.set_state("starting" if self._loading is not None else "online")
        else:
            self.start_stop_btn.configure(text=_loc("start_btn", self._lang))
            theme.restyle_button(self.start_stop_btn, "primary")
            self.subtitle_label.configure(text=_loc("subtitle_ready", self._lang))
            self.orb.set_state("offline")

    def _is_agent_running(self) -> bool:
        """Checks whether the child agent process is alive."""
        if self._agent_proc is None:
            return False
        if self._agent_proc.poll() is None:
            return True

        # The process has exited: check the PID (in case the process
        # was killed from outside and _agent_proc is already stale).
        if self._agent_pid:
            try:
                os.kill(self._agent_pid, 0)
                return True
            except OSError:
                pass

        self._agent_proc = None
        self._agent_pid = None
        return False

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
            return

        self._refresh_agent_state()
        self._show_loading()
        self.orb.set_state("starting")
        self._poll_loading()

    def _stop_agent(self):
        """Stops the agent (keeps the app running)."""
        self._hide_loading()
        if self._agent_pid:
            _kill_agent_tree(self._agent_pid)
        self._agent_proc = None
        self._agent_pid = None
        self._refresh_agent_state()

    def _poll_agent(self):
        """Periodically (every 2 s) checks whether the agent is alive and updates the button."""
        if not self._is_agent_running():
            self._refresh_agent_state()
            return
        self.after(2000, self._poll_agent)

    # ------------------------------------------------------------------
    # Loading screen: the agent needs 5–10 s (process start, imports, connecting
    # to Gemini Live). Until it has written AGENT_READY_FILE, play the animation.
    # ------------------------------------------------------------------
    def _show_loading(self):
        self._hide_loading()
        self._loading_started = time.monotonic()
        self._loading_wall_start = time.time()
        overlay = ctk.CTkFrame(self, fg_color=theme.COLOR_BG, corner_radius=0)
        overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
        box = theme.card(overlay)
        box.place(relx=0.5, rely=0.45, anchor="center")
        self._spinner = theme.LoadingSpinner(box, size=110)
        self._spinner.configure(bg=theme.current_color(theme.COLOR_CARD))
        self._spinner._bg = theme.current_color(theme.COLOR_CARD)
        self._spinner.pack(padx=60, pady=(34, 18))
        self._spinner.start()
        ctk.CTkLabel(
            box, text=_loc("loading_title", self._lang, name=self.data.get("assistant_name", "Pixie")),
            font=theme.FONT_TITLE, text_color=theme.COLOR_TEXT,
        ).pack(padx=30)
        self._loading_step = ctk.CTkLabel(
            box, text=_loc("loading_step1", self._lang), font=theme.FONT_SUBTITLE,
            text_color=theme.COLOR_TEXT_DIM, wraplength=420, justify="center",
        )
        self._loading_step.pack(padx=30, pady=(8, 20))
        theme.button(box, _loc("stop_btn", self._lang), "secondary", width=180, height=34,
                     command=self._stop_agent).pack(pady=(0, 26))
        self._loading = overlay

    def _hide_loading(self):
        if self._loading is not None:
            try:
                self._spinner.stop()
                self._loading.destroy()
            except Exception:
                pass
            self._loading = None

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
            self.subtitle_label.configure(text=_loc("agent_failed", self._lang))
            self.orb.set_state("error")
            return
        if self._agent_is_ready():
            self._hide_loading()
            self._refresh_agent_state()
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
        # If the agent is running, stop it before opening the settings
        if self._is_agent_running():
            self._stop_agent()
        self._close_setup_page()
        self.destroy()
        try:
            from onboarding import run_onboarding
            run_onboarding(edit_mode=True)
        except Exception:
            pass
        # After the settings, show the dashboard again (recursively, through run_dashboard).
        self.action = "settings_done"

    def _on_exit(self):
        """Closing with the X: kill ALL agent processes and exit."""
        # The setup page may be waiting for a key check or downloading a model list: stop it first
        self._close_setup_page()
        if self._update_cancel is not None:
            self._update_cancel.set()      # a Pixie update still downloading stops with the window

        # Forcefully kill all Pixie agent processes (including their child tree)
        _kill_all_pixie_agents()

        # If the agent was started by this dashboard, also finish off its PID
        if self._agent_pid:
            _kill_agent_tree(self._agent_pid)
            self._agent_proc = None
            self._agent_pid = None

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
