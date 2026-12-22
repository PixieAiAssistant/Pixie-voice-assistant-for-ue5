"""cli_setup.py: the "Connect Codex / Gemini CLI / OpenCode" page, shown inside the Pixie window.

The same console-free flow as claude_setup.py and openrouter_setup.py:

  1. Install the CLI: the official npm package is installed by a hidden process and the page shows the
     stage. When npm is missing, the portable Node.js is downloaded into the user's folder by itself.
  2. Sign in: `codex login` opens the ChatGPT page in the browser; Gemini prints a Google sign-in link
     and waits for the code from the page — both are handled right here, nothing else opens. OpenCode
     runs its own `opencode auth login` hidden: Pixie shows its official sign-in link (and the code the
     device page asks for) and polls `opencode auth list` until the connection appears.

The dashboard (app_shell.py) hides its home cards and packs this page into the same window;
the "Back" button calls on_back(). Every text comes from localization.py in the UI language.
"""

from __future__ import annotations

import threading
import webbrowser

import customtkinter as ctk

import cli_brains
import ui_theme as theme
from localization import _ as _loc

STEP_PENDING = "pending"
STEP_ACTIVE = "active"
STEP_DONE = "done"

# Wraplength = page width − these paddings (the page follows the window: 480…540 px wide + DPI scaling).
HEAD_WRAP_PAD = 44      # header card: page margins + card padding
BODY_WRAP_PAD = 60      # card inside the body: plus the scrollbar
TITLE_WRAP_PAD = 96     # step title: plus the number badge

# Install error code from cli_brains.CliInstallState.code → the text that explains it.
_INSTALL_ERROR_KEYS = {
    "network": "cli_setup_step1_err_network",
    "install": "cli_setup_step1_err_install",
    "timeout": "cli_setup_step1_err_timeout",
    "start": "cli_setup_step1_err_start",
    "node": "cli_setup_step1_err_node",
    "no_npm": "cli_setup_step1_err_node",
    "notfound": "cli_setup_step1_err_notfound",
}
# Sign-in failure code from cli_brains.classify_login_error → the text that explains it.
_LOGIN_ERROR_KEYS = {
    "bad_code": "cli_setup_step2_err_bad_code",
    "no_code": "cli_setup_step2_err_no_code",
    "timeout": "cli_setup_step2_err_timeout",
    "start": "cli_setup_step2_err_start",
    "network": "cli_setup_step2_err_network",
    "unknown": "cli_setup_step2_err_unknown",
}


class CliSetupPage(ctk.CTkFrame):
    """The "Connect Codex / Gemini CLI" page: two explained steps, no console.

    master: the dashboard window; provider: "codex", "gemini" or "opencode"; lang: UI language;
    config: config.json contents; status: cli_brains.CliStatus or None (then it is checked on open);
    on_back(): the dashboard closes this page; on_changed(status): a new CLI status is known.
    """

    def __init__(self, master, provider: str, lang: str, config: dict, status=None,
                 on_back=None, on_changed=None):
        super().__init__(master, fg_color="transparent")
        self._provider = provider if provider in cli_brains.CLI_PROVIDERS else "codex"
        self._name = cli_brains.LABELS[self._provider]
        self._lang = lang
        self._config = dict(config or {})
        self._status = status
        self._on_back = on_back
        self._on_changed = on_changed

        self._installing = False
        self._install_cancel: threading.Event | None = None
        self._install_stage = ""
        self._install_version = ""
        self._install_error = ""
        self._install_detail = ""
        self._install_bytes = (0, 0)        # (downloaded, total) bytes of Node.js, for the progress bar
        self._progress_bar = None
        self._progress_label = None

        self._login: cli_brains.CliLoginSession | cli_brains.OpencodeLoginSession | None = None
        self._login_cli = ""
        self._login_link = ""
        self._device_code = ""              # OpenCode's device flow prints a code the page asks for
        self._login_prompt = False
        self._login_busy = False
        self._login_error = ""
        self._login_detail = ""
        self._code_value = ""
        self._code_var: ctk.StringVar | None = None
        self._link_copied = False
        self._open_error = False
        self._wrap_labels: list[tuple[ctk.CTkLabel, int]] = []
        self._head_wrap_count = 0

        self._build()
        self.bind("<Configure>", self._on_resize)
        self._refresh_status()

    # ------------------------------------------------------------------
    # Layout (the same look as claude_setup.py / openrouter_setup.py)
    # ------------------------------------------------------------------
    def _t(self, key: str, **kwargs) -> str:
        kwargs.setdefault("name", self._name)
        kwargs.setdefault("sub", _loc(f"sub_{self._provider}", self._lang))
        return _loc(key, self._lang, **kwargs)

    def _logical_width(self) -> float:
        width = self.winfo_width()
        if width <= 1:
            return 0.0
        try:
            scale = self._get_widget_scaling() or 1.0
        except Exception:
            scale = 1.0
        return width / scale

    def _wrap_label(self, master, text: str, font, color, wrap_pad: int, **pack_kwargs) -> ctk.CTkLabel:
        width = self._logical_width()
        label = ctk.CTkLabel(master, text=text, font=font, text_color=color, justify="left", anchor="w",
                             wraplength=max(160, width - wrap_pad) if width else 430)
        label.pack(**pack_kwargs)
        self._wrap_labels.append((label, wrap_pad))
        return label

    def _on_resize(self, event=None):
        width = self._logical_width()
        if not width:
            return
        for label, wrap_pad in self._wrap_labels:
            try:
                label.configure(wraplength=max(160, width - wrap_pad))
            except Exception:
                pass

    def _build(self):
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x")
        theme.button(top, self._t("cli_setup_back"), "link", height=30, command=self._back).pack(side="left")

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", pady=(4, 8))
        self._wrap_label(head, self._t("cli_setup_title"), theme.FONT_TITLE, theme.COLOR_TEXT,
                         HEAD_WRAP_PAD, fill="x", padx=4, pady=(0, 2))
        self._wrap_label(head, self._t("cli_setup_subtitle"), theme.FONT_BODY, theme.COLOR_TEXT_DIM,
                         HEAD_WRAP_PAD, fill="x", padx=4)

        self._body = ctk.CTkFrame(self, fg_color="transparent")
        self._body.pack(fill="both", expand=True)
        self._head_wrap_count = len(self._wrap_labels)
        self._render()

    def _note(self, master, text: str, color=theme.COLOR_TEXT_DIM, font=theme.FONT_BODY) -> ctk.CTkLabel:
        return self._wrap_label(master, text, font, color, BODY_WRAP_PAD, fill="x", pady=(0, 4))

    def _step(self, number: str, title: str, desc: str, state: str) -> ctk.CTkFrame:
        """One numbered step card: badge + title + description + a body frame for the controls."""
        card = theme.card(self._body)
        card.pack(fill="x", pady=(0, 8))
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(10, 0))
        if state == STEP_DONE:
            badge_fg, badge_text, badge_color = theme.COLOR_SUCCESS, "✓", "#ffffff"
        elif state == STEP_ACTIVE:
            badge_fg, badge_text, badge_color = theme.ACCENT, number, "#ffffff"
        else:
            badge_fg, badge_text, badge_color = theme.COLOR_CONTROL, number, theme.COLOR_TEXT_DIM
        ctk.CTkLabel(row, text=badge_text, font=theme.FONT_LABEL, width=26, height=26, corner_radius=13,
                     fg_color=badge_fg, text_color=badge_color).pack(side="left", padx=(0, 10))
        self._wrap_label(row, title, theme.FONT_LABEL, theme.COLOR_TEXT, TITLE_WRAP_PAD,
                         side="left", fill="x", expand=True)
        body = ctk.CTkFrame(card, fg_color="transparent")
        if state == STEP_DONE:
            # A finished step keeps only its status line (the page fits the window without scrolling).
            body.pack(fill="x", padx=16, pady=(6, 10))
        else:
            self._wrap_label(card, desc, theme.FONT_BODY, theme.COLOR_TEXT_DIM, BODY_WRAP_PAD,
                             fill="x", padx=16, pady=(4, 6))
            body.pack(fill="x", padx=16, pady=(0, 10))
        return body

    # ------------------------------------------------------------------
    # Content (rebuilt whenever a step changes)
    # ------------------------------------------------------------------
    def _render(self):
        for child in list(self._body.winfo_children()):
            child.destroy()
        del self._wrap_labels[self._head_wrap_count:]      # the header labels stay, the step labels are rebuilt
        self._code_var = None
        self._progress_bar = None
        self._progress_label = None
        code = self._status.code if self._status is not None else ""
        if code == "disabled":
            self._render_disabled()
            return
        installed = code in ("not_logged_in", "ready", "api_billing")
        # While a sign-in session is active ("Sign in again" / "Change account") the page shows that session
        # instead of the finished card — even though the old connection is still valid.
        signed_in = code in ("ready", "api_billing") and self._login is None
        self._render_step1(installed)
        self._render_step2(installed, signed_in)
        if signed_in:
            self._render_done()

    def _render_disabled(self):
        card = theme.card(self._body)
        card.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(card, text=self._t("cli_setup_disabled_title"), font=theme.FONT_LABEL,
                     text_color=theme.COLOR_TEXT, anchor="w").pack(fill="x", padx=16, pady=(12, 2))
        self._wrap_label(card, self._t("cli_setup_disabled_text"), theme.FONT_BODY, theme.COLOR_TEXT_DIM,
                         BODY_WRAP_PAD, fill="x", padx=16, pady=(0, 12))

    def _render_step1(self, installed: bool):
        state = STEP_DONE if installed else STEP_ACTIVE
        body = self._step("1", self._t("cli_setup_step1_title"), self._t("cli_setup_step1_desc"), state)
        if installed:
            cli = (self._status.cli if self._status else "") or cli_brains.find_cli(self._provider, self._config) or ""
            self._note(body, self._t("cli_setup_step1_installed", path=cli), theme.COLOR_SUCCESS, theme.FONT_SMALL)
            return
        if self._installing:
            self._note(body, self._stage_text(), theme.ACCENT)
            if self._install_stage == "downloading_node" and self._install_bytes[1]:
                self._progress_bar = ctk.CTkProgressBar(body, height=6, corner_radius=3)
                self._progress_bar.pack(fill="x", pady=(0, 4))
                self._progress_label = ctk.CTkLabel(body, text="", font=theme.FONT_SMALL,
                                                    text_color=theme.COLOR_TEXT_DIM, anchor="w", justify="left")
                self._progress_label.pack(fill="x", pady=(0, 4))
                self._paint_progress()
            busy = theme.button(body, self._t("cli_setup_step1_busy"), "secondary", height=34)
            busy.configure(state="disabled")
            busy.pack(fill="x", pady=(0, 2))
            return
        if self._install_error:
            self._note(body, self._t(_INSTALL_ERROR_KEYS.get(self._install_error, "cli_setup_step1_err_install")),
                       theme.COLOR_DANGER)
            if self._install_detail:
                self._note(body, self._t("cli_setup_detail", detail=self._install_detail),
                           theme.COLOR_TEXT_DIM, theme.FONT_SMALL)
            button_text = self._t("cli_setup_step1_retry_btn")
        elif self._status is None:
            self._note(body, self._t("cli_checking"))
            return
        else:
            button_text = self._t("cli_setup_step1_install_btn")
        theme.button(body, button_text, "primary", height=34, command=self._start_install).pack(
            fill="x", pady=(0, 4))
        if not self._install_error:
            self._note(body, self._t("cli_setup_step1_note"), theme.COLOR_TEXT_DIM, theme.FONT_SMALL)

    def _paint_progress(self):
        """Updates the bar and 'Downloaded X of Y MB' in place (no page rebuild, no flicker)."""
        bar, label = self._progress_bar, self._progress_label
        done, total = self._install_bytes
        if bar is None or label is None or not total:
            return
        try:
            bar.set(min(1.0, done / total))
            label.configure(text=self._t("cli_setup_step1_node_progress", done=f"{done / 1048576:.1f}",
                                         total=f"{total / 1048576:.1f}", percent=int(done * 100 / total)))
        except Exception:
            pass

    def _stage_text(self) -> str:
        if self._install_stage == "checking":
            return self._t("cli_setup_step1_checking")
        if self._install_stage == "downloading_node":
            return self._t("cli_setup_step1_node_downloading", version=self._install_version or "…")
        if self._install_stage == "extracting_node":
            return self._t("cli_setup_step1_node_extracting")
        if self._install_stage == "installing":
            return self._t("cli_setup_step1_installing")
        return self._t("cli_setup_step1_busy")

    def _render_step2(self, installed: bool, signed_in: bool):
        state = STEP_DONE if signed_in else (STEP_ACTIVE if installed else STEP_PENDING)
        body = self._step("2", self._t("cli_setup_step2_title"),
                          self._t(f"cli_setup_step2_desc_{self._provider}"), state)
        if signed_in:
            key = "cli_setup_step2_ready" if self._status.code == "ready" else "cli_setup_step2_api_billing"
            self._note(body, self._t(key), theme.COLOR_SUCCESS, theme.FONT_SMALL)
            account = str(getattr(self._status, "detail", "") or "").strip() if self._provider == "opencode" else ""
            if account:
                self._note(body, self._t("cli_setup_step2_account", account=account),
                           theme.COLOR_TEXT_DIM, theme.FONT_SMALL)
            return
        if not installed:
            self._note(body, self._t("cli_setup_step2_install_first"), theme.COLOR_TEXT_DIM, theme.FONT_SMALL)
            return
        if self._login is None:
            if self._login_error:
                self._note(body, self._t(_LOGIN_ERROR_KEYS.get(self._login_error, "cli_setup_step2_err_unknown")),
                           theme.COLOR_DANGER)
                if self._login_detail:
                    self._note(body, self._t("cli_setup_detail", detail=self._login_detail),
                               theme.COLOR_TEXT_DIM, theme.FONT_SMALL)
            link_text = self._t("cli_setup_step2_relink_btn") if self._login_error \
                else self._t("cli_setup_step2_signin_btn")
            theme.button(body, link_text, "primary", height=34, command=self._start_login).pack(
                fill="x", pady=(0, 4))
            self._note(body, self._t("cli_setup_step2_note"), theme.COLOR_TEXT_DIM, theme.FONT_SMALL)
            return

        # An active sign-in: the CLI is waiting for the browser page (and for the code from it when it asks).
        if self._login_link:
            ctk.CTkLabel(body, text=self._t("cli_setup_step2_link_label"), font=theme.FONT_SMALL,
                         text_color=theme.COLOR_TEXT_DIM, anchor="w").pack(fill="x")
            link_field = ctk.CTkEntry(body, height=32, corner_radius=theme.PILL, font=theme.FONT_SMALL,
                                      border_width=1, text_color=theme.ACCENT_2)
            link_field.insert(0, self._login_link)
            link_field.configure(state="readonly")
            theme.enable_paste(link_field)      # select + Ctrl+C in any keyboard layout
            link_field.pack(fill="x", pady=(0, 4))
            row = ctk.CTkFrame(body, fg_color="transparent")
            row.pack(fill="x", pady=(0, 6))
            row.grid_columnconfigure((0, 1), weight=1, uniform="half")
            theme.button(row, self._t("cli_setup_step2_open_btn"), "secondary", height=30,
                         command=self._open_link).grid(row=0, column=0, sticky="ew", padx=(0, 4))
            copy_text = self._t("cli_setup_step2_copied_btn") if self._link_copied \
                else self._t("cli_setup_step2_copy_btn")
            theme.button(row, copy_text, "secondary", height=30,
                         command=self._copy_link).grid(row=0, column=1, sticky="ew", padx=(4, 0))
        else:
            self._note(body, self._t("cli_setup_step2_opening"), theme.ACCENT, theme.FONT_SMALL)
        if self._device_code:
            # OpenCode's device flow: the page asks for this code (the CLI prints it next to the link).
            ctk.CTkLabel(body, text=self._t("cli_setup_step2_device_code_label"), font=theme.FONT_SMALL,
                         text_color=theme.COLOR_TEXT_DIM, anchor="w").pack(fill="x", pady=(2, 0))
            code_field = ctk.CTkEntry(body, height=34, corner_radius=theme.PILL, font=theme.FONT_BODY,
                                      border_width=1, text_color=theme.ACCENT_2)
            code_field.insert(0, self._device_code)
            code_field.configure(state="readonly")
            theme.enable_paste(code_field)      # select + Ctrl+C in any keyboard layout
            code_field.pack(fill="x", pady=(2, 6))
        if self._login_error:
            self._note(body, self._t(_LOGIN_ERROR_KEYS.get(self._login_error, "cli_setup_step2_err_unknown")),
                       theme.COLOR_DANGER, theme.FONT_SMALL)

        if self._login_prompt and not self._login_busy:
            ctk.CTkLabel(body, text=self._t("cli_setup_step2_code_label"), font=theme.FONT_SMALL,
                         text_color=theme.COLOR_TEXT_DIM, anchor="w").pack(fill="x", pady=(2, 0))
            row = ctk.CTkFrame(body, fg_color="transparent")
            row.pack(fill="x", pady=(2, 4))
            self._code_var = ctk.StringVar(value=self._code_value)
            entry = ctk.CTkEntry(row, textvariable=self._code_var,
                                 placeholder_text=self._t("cli_setup_step2_code_placeholder"),
                                 corner_radius=theme.PILL, height=34, font=theme.FONT_BODY)
            theme.enable_paste(entry)     # Ctrl+V works with the Russian keyboard layout too
            entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
            entry.bind("<Return>", lambda _event: self._submit_code())
            self._code_var.trace_add("write", lambda *_args: self._remember_code())
            theme.button(row, self._t("cli_setup_step2_confirm_btn"), "primary", height=34, width=104,
                         command=self._submit_code).pack(side="right")

        if self._login_busy:
            self._note(body, self._t("cli_setup_step2_checking"), theme.ACCENT, theme.FONT_SMALL)
        elif self._login_prompt or self._login_link:
            self._note(body, self._t("cli_setup_step2_waiting"), theme.ACCENT, theme.FONT_SMALL)
        theme.button(body, self._t("cli_setup_step2_cancel_btn"), "ghost", height=28, font=theme.FONT_SMALL,
                     command=self._cancel_login).pack(fill="x")

    def _render_done(self):
        card = theme.card(self._body)
        card.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(card, text=self._t("cli_setup_done_title"), font=theme.FONT_LABEL,
                     text_color=theme.COLOR_SUCCESS, anchor="w").pack(fill="x", padx=16, pady=(10, 2))
        self._wrap_label(card, self._t("cli_setup_done_text"), theme.FONT_BODY, theme.COLOR_TEXT_DIM,
                         BODY_WRAP_PAD, fill="x", padx=16, pady=(0, 8))
        # OpenCode is set up like OpenRouter: back to the home screen (where the model is chosen), plus a quiet
        # "Change account" button that runs the same hidden sign-in again; the console window is not part of this page.
        has_window = self._provider != "opencode"
        theme.button(card, self._t("cli_setup_done_btn"), "primary", height=34,
                     command=self._back).pack(fill="x", padx=16, pady=(0, 6))
        if has_window:
            theme.button(card, self._t("cli_setup_open_window_btn"), "secondary", height=32,
                         command=self._open_window).pack(fill="x", padx=16, pady=(0, 10))
            if self._open_error:
                self._wrap_label(card, self._t("cli_setup_open_window_failed"), theme.FONT_SMALL,
                                 theme.COLOR_DANGER, BODY_WRAP_PAD, fill="x", padx=16, pady=(0, 10))
        else:
            theme.button(card, self._t("cli_setup_change_account_btn"), "secondary", height=32,
                         command=self._start_login).pack(fill="x", padx=16, pady=(0, 10))

    def _open_window(self):
        """Opens the interactive CLI window: for direct work with Codex / Gemini next to Pixie."""
        self._open_error = not cli_brains.open_window(self._provider, self._config)
        self._render()

    # ------------------------------------------------------------------
    # Status and worker callbacks (workers report through _ui: everything on the Tk thread)
    # ------------------------------------------------------------------
    def _ui(self, callback):
        """Runs callback on the Tk thread if the page is still on screen."""
        try:
            if self.winfo_exists():
                self.after(0, callback)
        except Exception:
            pass

    def _refresh_status(self):
        provider, cfg = self._provider, dict(self._config)

        def work():
            status = cli_brains.check_status(provider, cfg, use_cache=False)
            self._ui(lambda: self._apply_status(status))

        threading.Thread(target=work, daemon=True).start()

    def _apply_status(self, status):
        if status is None:
            return
        self._status = status
        if status.ready and self._login is None:
            self._login_error = ""
        self._render()
        if self._on_changed:
            self._on_changed(status)

    # ------------------------------------------------------------------
    # Step 1: install the CLI (hidden, stages in the window)
    # ------------------------------------------------------------------
    def _start_install(self):
        if self._installing:
            return
        self._installing = True
        self._install_cancel = threading.Event()
        self._install_stage = "checking"
        self._install_version = ""
        self._install_error = ""
        self._install_detail = ""
        self._install_bytes = (0, 0)
        self._render()
        provider, cfg, cancel = self._provider, dict(self._config), self._install_cancel

        def on_event(stage, detail):
            self._ui(lambda stage=stage, detail=detail: self._install_event(stage, detail))

        def work():
            state = cli_brains.install_cli(provider, config=cfg, on_event=on_event, cancel=cancel)
            self._ui(lambda state=state: self._install_finished(state))

        threading.Thread(target=work, daemon=True).start()

    def _install_event(self, stage, detail):
        if stage == "checking":
            self._install_stage = "checking"
        elif stage == "downloading_node":
            self._install_stage = "downloading_node"
            self._install_version = detail
        elif stage == "node_progress":
            if not self._installing or self._install_stage != "downloading_node":
                return
            done, _, total = str(detail).partition("|")
            try:
                bytes_now = (int(done), int(total))
            except ValueError:
                return
            had_bar = self._progress_bar is not None and bool(self._install_bytes[1])
            self._install_bytes = bytes_now
            if had_bar:
                self._paint_progress()
                return
        elif stage == "extracting_node":
            self._install_stage = "extracting_node"
        elif stage == "installing":
            self._install_stage = "installing"
        elif stage == "error":
            self._installing = False
            self._install_error = detail or "install"
        elif stage == "done":
            self._installing = False
            self._install_stage = ""
        else:
            return
        self._render()

    def _install_finished(self, state):
        if state.code == "cancelled":
            return
        self._installing = False
        self._install_stage = ""
        if state.detail:
            self._install_detail = state.detail
        if not state.ok:
            self._install_error = state.code or self._install_error or "install"
            self._render()
            return
        # Installed: show step 2 right away, then confirm with the real CLI status.
        self._status = cli_brains.CliStatus("not_logged_in", cli=state.cli, provider=self._provider)
        if self._on_changed:
            self._on_changed(self._status)
        self._render()
        self._refresh_status()

    # ------------------------------------------------------------------
    # Step 2: sign in to the subscription (the link and Gemini's code live in this window)
    # ------------------------------------------------------------------
    def _start_login(self):
        self._stop_login()
        cli = (self._status.cli if self._status else "") or cli_brains.find_cli(self._provider, self._config)
        if not cli:
            self._login_error = "start"
            self._render()
            return
        self._login_cli = cli
        self._login_link = ""
        self._device_code = ""
        self._login_prompt = False
        self._login_busy = False
        self._login_error = ""
        self._login_detail = ""
        self._code_value = ""
        self._link_copied = False
        # OpenCode runs its own hidden `opencode auth login` (link + optional device code); Codex / Gemini keep theirs.
        factory = (cli_brains.OpencodeLoginSession if self._provider == "opencode"
                   else cli_brains.CliLoginSession)
        options = {}
        if self._provider == "opencode" and self._status is not None and self._status.ready:
            options["re_signin"] = True     # already connected: wait for the NEW account, not the current one
        session = factory(
            self._provider, cli, config=dict(self._config),
            on_event=lambda kind, text: self._ui(
                lambda kind=kind, text=text: self._login_event(kind, text)),
            **options,
        )
        if not session.start():
            self._login_error = "start"
            self._render()
            return
        self._login = session
        self._render()

    def _login_event(self, kind, text):
        if kind == "link":
            self._login_link = text
            if self._login_error == "bad_code":
                self._login_error = ""
        elif kind == "device_code":
            self._device_code = text
        elif kind == "code":
            self._login_prompt = True
        elif kind == "code_failed":
            self._login_prompt = False
            self._login_busy = False
            self._login_error = "bad_code"
            self._login_link = ""
            self._login_detail = cli_brains.clean_login_message(text) if text else ""
        elif kind == "done":
            self._login = None
            self._login_busy = False
            self._login_prompt = False
            self._login_link = ""
            self._device_code = ""
            self._status = cli_brains.CliStatus(text or "ready", cli=self._login_cli, provider=self._provider)
            self._render()
            if self._on_changed:
                self._on_changed(self._status)
            self._refresh_status()
            return
        elif kind == "failed":
            self._login = None
            self._login_busy = False
            self._login_prompt = False
            if text in ("timeout", "start"):
                self._login_error = text
            else:
                self._login_error = cli_brains.classify_login_error(text)
                self._login_detail = cli_brains.clean_login_message(text) \
                    if self._login_error == "unknown" else ""
        elif kind == "closed":
            self._login = None
            self._login_busy = False
            self._login_prompt = False
            self._login_link = ""
            self._device_code = ""
        else:
            return
        self._render()

    def _submit_code(self):
        if self._login is None or self._login_busy:
            return
        code = (self._code_value or "").strip()
        if not code:
            self._login_error = "no_code"
            self._render()
            return
        if not self._login.submit_code(code):
            self._login_error = "start"
            self._render()
            return
        self._code_value = ""
        self._login_error = ""
        self._login_busy = True
        self._render()

    def _remember_code(self):
        if self._code_var is None:
            return
        try:
            self._code_value = self._code_var.get()
        except Exception:
            pass

    def _open_link(self):
        if self._login_link:
            try:
                webbrowser.open(self._login_link)
            except Exception:
                pass

    def _copy_link(self):
        if not self._login_link:
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(self._login_link)
        except Exception:
            return
        self._link_copied = True
        self._render()
        try:
            self.after(1600, self._clear_copied)
        except Exception:
            pass

    def _clear_copied(self):
        try:
            if self.winfo_exists():
                self._link_copied = False
                self._render()
        except Exception:
            pass

    def _cancel_login(self):
        """Stops waiting for the sign-in (for example when the browser page did not open)."""
        self._stop_login()
        self._login_link = ""
        self._device_code = ""
        self._login_prompt = False
        self._login_busy = False
        self._login_error = ""
        self._login_detail = ""
        self._code_value = ""
        self._link_copied = False
        self._render()

    def _stop_login(self):
        session, self._login = self._login, None
        if session is not None:
            try:
                session.cancel()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Leaving the page
    # ------------------------------------------------------------------
    def _back(self):
        if self._on_back:
            self._on_back()

    def close(self):
        """Leaving the page: stops a waiting sign-in and an installation that is still running."""
        self._stop_login()
        if self._install_cancel is not None:
            self._install_cancel.set()
        try:
            self.destroy()
        except Exception:
            pass






