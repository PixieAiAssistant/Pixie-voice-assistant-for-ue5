"""app_shell.py — стартовый экран Pixie (домашний дашборд).

Показывается при каждом запуске (после разового онбординга). Даёт кнопки
"Start", "Settings" (повторный запуск wizard'а в режиме редактирования) и
"Get Pro" (переход на сайт с тарифами). Минималистичный, со скруглёнными
углами, светлая/тёмная тема переключаются на лету.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import webbrowser

import customtkinter as ctk

import licensing
import ue_versions
import ui_theme as theme
from config_loader import BASE_DIR, load_config, update_config
from localization import _ as _loc, personality_label, project_label

PRICING_URL = licensing.PRO_PURCHASE_URL  # единый URL покупки: сайт, раздел тарифов
WINDOW_SIZE = "560x760"

# Маркер-аргумент: при запуске с этим флагом процесс является АГЕНТОМ
# (запускается дашбордом как дочерний процесс и выполняет main()).
AGENT_ARG = "--agent"

# Агент создаёт этот файл (пишет в него PID), когда подключился к Gemini (см. main._write_ready_marker).
AGENT_READY_FILE = BASE_DIR / "agent_ready.txt"
LOADING_POLL_MS = 250
LOADING_SLOW_SEC = 25


def _is_agent_process() -> bool:
    """True, если текущий процесс запущен как дочерний агент (--agent)."""
    return AGENT_ARG in sys.argv


def _agent_command() -> list[str]:
    """Возвращает команду запуска дочернего процесса-агента.

    В собранном .exe (PyInstaller --onedir) — это тот же исполняемый файл
    с флагом --agent. В разработке (python main.py) — интерпретатор + main.py.
    """
    if getattr(sys, "frozen", False) or hasattr(sys, "_MEIPASS"):
        return [os.path.abspath(sys.executable), AGENT_ARG]
    return [sys.executable, os.path.abspath("main.py"), AGENT_ARG]


def _kill_agent_tree(pid: int) -> bool:
    """Жёстко завершает процесс агента вместе со всеми дочерними процессами.

    Использует taskkill /PID <pid> /T /F — наиболее надёжный способ на Windows:
    убивает и сам процесс, и весь его дерево (аудио/видео потоки, subprocess'ы).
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
    """Убивает ВСЕ процессы Pixie-агента (Pixie.exe / python main.py --agent).

    Используется при закрытии окна (крестик), чтобы в диспетчере задач
    не оставалось висящих процессов агента.
    """
    killed_any = False
    try:
        # Убиваем все Pixie.exe (кроме нашего процесса! taskkill /IM сам
        # не тронет текущий процесс, только другие с тем же именем)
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
        # На случай запуска в режиме разработки (python main.py --agent) —
        # ищем процессы python, у которых в командной строке есть --agent.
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


class Dashboard(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.action = "exit"
        self.data = load_config()
        self._lang = self.data.get("language", "en")
        theme.apply_theme(self.data.get("theme", "dark"))

        # --- Состояние агента ---
        self._agent_proc: subprocess.Popen | None = None
        self._agent_pid: int | None = None
        self._loading: ctk.CTkFrame | None = None
        self._loading_started = 0.0
        self._loading_wall_start = 0.0

        self.title(_loc("window_title", self._lang, name=self.data.get("assistant_name", "Pixie")))
        self.geometry(WINDOW_SIZE)
        self.minsize(480, 680)
        self.configure(fg_color=theme.COLOR_BG)
        self.protocol("WM_DELETE_WINDOW", self._on_exit)

        self._build_ui()
        self._refresh_agent_state()

    def _build_ui(self):
        outer = ctk.CTkFrame(self, fg_color="transparent")
        outer.pack(fill="both", expand=True, padx=32, pady=28)

        top_row = ctk.CTkFrame(outer, fg_color="transparent")
        top_row.pack(fill="x")
        theme_row = ctk.CTkFrame(top_row, fg_color="transparent")
        theme_row.pack(side="right")
        self.dark_btn = ctk.CTkButton(
            theme_row, text=_loc("dark_btn", self._lang), width=90, height=30, corner_radius=theme.RADIUS,
            command=lambda: self._on_theme_pick("dark"),
        )
        self.dark_btn.pack(side="left", padx=(0, 6))
        self.light_btn = ctk.CTkButton(
            theme_row, text=_loc("light_btn", self._lang), width=90, height=30, corner_radius=theme.RADIUS,
            command=lambda: self._on_theme_pick("light"),
        )
        self.light_btn.pack(side="left")
        self._refresh_theme_buttons()

        # --- Заголовок / логотип ---
        ctk.CTkLabel(
            outer, text=self.data.get("assistant_name", "Pixie"), font=theme.FONT_TITLE,
            text_color=theme.COLOR_TEXT,
        ).pack(pady=(24, 0))
        self.subtitle_label = ctk.CTkLabel(
            outer, text=_loc("subtitle_ready", self._lang), font=theme.FONT_SUBTITLE,
            text_color=theme.COLOR_TEXT_DIM,
        )
        self.subtitle_label.pack(pady=(4, 24))

        # --- Карточка статуса ---
        status_card = ctk.CTkFrame(outer, fg_color=theme.COLOR_CARD, corner_radius=theme.RADIUS)
        status_card.pack(fill="x", pady=(0, 24))
        pro_status = licensing.get_license_status()
        is_pro = getattr(pro_status, "valid", False)
        badge_text = _loc("pro_active", self._lang) if is_pro else _loc("free_plan", self._lang)
        badge_color = theme.ACCENT if is_pro else theme.COLOR_TEXT_DIM
        ctk.CTkLabel(status_card, text=badge_text, font=theme.FONT_LABEL, text_color=badge_color).pack(
            anchor="w", padx=18, pady=(14, 2)
        )
        details = _loc("details_line", self._lang,
            voice=self.data.get('voice_name', 'Aoede'),
            personality=personality_label(self.data.get("personality", ""), self._lang),
            project=project_label(self.data.get("project_type", ""), self._lang),
        )
        ctk.CTkLabel(
            status_card, text=details, font=theme.FONT_BODY, text_color=theme.COLOR_TEXT_DIM,
            justify="left",
        ).pack(anchor="w", padx=18, pady=(0, 14))

        self._build_ue_card(outer)

        # --- Основная кнопка Запуск/Остановка ---
        self.start_stop_btn = ctk.CTkButton(
            outer, text=_loc("start_btn", self._lang), height=52, font=theme.FONT_LABEL,
            corner_radius=theme.RADIUS, fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER,
            command=self._on_start_stop,
        )
        self.start_stop_btn.pack(fill="x", pady=(0, 12))

        ctk.CTkButton(
            outer, text=_loc("settings_btn", self._lang), height=44, font=theme.FONT_BODY,
            corner_radius=theme.RADIUS, fg_color="transparent", border_width=1,
            border_color=theme.COLOR_BORDER, text_color=theme.COLOR_TEXT, hover_color=theme.COLOR_ENTRY,
            command=self._on_settings,
        ).pack(fill="x", pady=(0, 12))

        pro_btn_text = _loc("manage_sub", self._lang) if is_pro else _loc("get_pro", self._lang)
        ctk.CTkButton(
            outer, text=pro_btn_text, height=44, font=theme.FONT_BODY,
            corner_radius=theme.RADIUS, fg_color="transparent", border_width=1,
            border_color=theme.ACCENT, text_color=theme.ACCENT, hover_color=theme.COLOR_ENTRY,
            command=lambda: webbrowser.open(PRICING_URL),
        ).pack(fill="x", pady=(0, 12))

        if not is_pro:
            ctk.CTkLabel(
                outer,
                text=_loc("pro_hint", self._lang),
                font=theme.FONT_SMALL, text_color=theme.COLOR_TEXT_DIM, wraplength=460, justify="center",
            ).pack(pady=(0, 12))

        ctk.CTkButton(
            outer, text=_loc("exit_btn", self._lang), height=36, font=theme.FONT_SMALL,
            corner_radius=theme.RADIUS, fg_color="transparent", text_color=theme.COLOR_TEXT_DIM,
            hover_color=theme.COLOR_ENTRY, command=self._on_exit,
        ).pack(fill="x", pady=(8, 0))

    # ------------------------------------------------------------------
    # Unreal Engine: версия + плагин PixieBridge (Blueprint-логика)
    # ------------------------------------------------------------------
    def _build_ue_card(self, outer):
        """Карточка «Unreal Engine»: выбор версии и установка плагина одной кнопкой.

        Версия определяет, какие справки/рецепты/плагин использует Pixie (ue_versions/<версия>).
        Если версия ещё не выбрана — берём её из .uproject проекта, указанного в настройках.
        """
        if self.data.get("project_type") == "no_ue":
            return  # пользователь работает без Unreal — карточка не нужна
        card = ctk.CTkFrame(outer, fg_color=theme.COLOR_CARD, corner_radius=theme.RADIUS)
        card.pack(fill="x", pady=(0, 24))

        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=(14, 4))
        ctk.CTkLabel(row, text=_loc("ue_card_title", self._lang), font=theme.FONT_LABEL,
                     text_color=theme.COLOR_TEXT).pack(side="left")

        versions = ue_versions.available_versions()
        uproject = ue_versions.find_uproject(self.data.get("ue_project_path"))
        project_version = ue_versions.project_engine_version(uproject)
        if not self.data.get("ue_version") and project_version in versions:
            # Автовыбор по проекту, один раз: дальше пользователь меняет сам.
            self.data = update_config(ue_version=project_version)
        self.ue_version_var = ctk.StringVar(value=ue_versions.selected_version(self.data))
        ctk.CTkOptionMenu(
            row, values=[f"UE {v}" for v in versions], width=120, corner_radius=theme.RADIUS,
            fg_color=theme.ACCENT, button_color=theme.ACCENT, button_hover_color=theme.ACCENT_HOVER,
            variable=ctk.StringVar(value=f"UE {self.ue_version_var.get()}"),
            command=self._on_ue_version_pick,
        ).pack(side="right")
        ctk.CTkLabel(row, text=_loc("ue_version_label", self._lang), font=theme.FONT_BODY,
                     text_color=theme.COLOR_TEXT_DIM).pack(side="right", padx=(0, 8))

        self.ue_status_label = ctk.CTkLabel(
            card, text="", font=theme.FONT_BODY, text_color=theme.COLOR_TEXT_DIM,
            justify="left", anchor="w", wraplength=460,
        )
        self.ue_status_label.pack(fill="x", padx=18, pady=(4, 4))
        self.ue_install_btn = ctk.CTkButton(
            card, text=_loc("ue_install_btn", self._lang), height=36, font=theme.FONT_BODY,
            corner_radius=theme.RADIUS, fg_color="transparent", border_width=1,
            border_color=theme.ACCENT, text_color=theme.ACCENT, hover_color=theme.COLOR_ENTRY,
            command=self._on_install_plugin,
        )
        self._ue_bottom_pad = ctk.CTkFrame(card, fg_color="transparent", height=10)
        self._refresh_ue_card()

    def _on_ue_version_pick(self, label: str):
        version = label.replace("UE", "").strip()
        if version == self.ue_version_var.get():
            return
        self.ue_version_var.set(version)
        self.data = update_config(ue_version=version)
        note = _loc("ue_restart_hint", self._lang) if self._is_agent_running() else ""
        self._refresh_ue_card(note)

    def _refresh_ue_card(self, note: str = ""):
        version = self.ue_version_var.get()
        state = ue_versions.plugin_state(self.data.get("ue_project_path"), version)
        lines: list[str] = []
        color = theme.COLOR_TEXT_DIM
        if state.code == "no_project":
            lines.append(_loc("ue_plugin_no_project", self._lang))
        else:
            name = state.project.stem if state.project else ""
            supported = ue_versions.available_versions()
            if state.project_version and state.project_version not in supported:
                lines.append(_loc("ue_version_unsupported", self._lang,
                                  project=state.project_version, supported=", ".join(supported)))
            elif state.project_version and state.project_version != version:
                lines.append(_loc("ue_version_mismatch", self._lang,
                                  project=state.project_version, selected=version))
            if state.code == "installed":
                lines.append(_loc("ue_plugin_installed", self._lang, project=name))
                if not lines[0].startswith("⚠"):
                    color = theme.COLOR_SUCCESS
            elif state.code == "no_package":
                lines.append(_loc("ue_plugin_no_package", self._lang, version=version))
            elif state.code == "outdated":
                lines.append(_loc("ue_plugin_outdated", self._lang, version=state.package_version))
            elif state.code == "wrong_engine":
                lines.append(_loc("ue_plugin_wrong_engine", self._lang))
            else:
                lines.append(_loc("ue_plugin_missing", self._lang, project=name))
        if note:
            lines.append(note)
        self.ue_status_label.configure(text="\n".join(lines), text_color=color)

        self.ue_install_btn.pack_forget()
        self._ue_bottom_pad.pack_forget()
        if state.can_install:
            key = "ue_install_btn" if state.code == "not_installed" else "ue_update_btn"
            self.ue_install_btn.configure(text=_loc(key, self._lang), state="normal")
            self.ue_install_btn.pack(fill="x", padx=18, pady=(4, 14))
        else:
            self._ue_bottom_pad.pack(fill="x")

    def _on_install_plugin(self):
        self.ue_install_btn.configure(state="disabled")
        self.update_idletasks()
        ok, code, detail = ue_versions.install_plugin(self.data.get("ue_project_path"), self.ue_version_var.get())
        if ok:
            note = _loc("ue_install_done", self._lang)
        elif code == "locked":
            note = _loc("ue_install_locked", self._lang)
        else:
            note = _loc("ue_install_failed", self._lang, error=detail)
        self._refresh_ue_card(note)

    def _on_theme_pick(self, new_theme: str):
        theme.apply_theme(new_theme)
        self.data = update_config(theme=new_theme)
        self._refresh_theme_buttons()

    def _refresh_theme_buttons(self):
        """Подсвечивает активную тему заливкой+обводкой, вторая кнопка — прозрачная
        с рамкой. Раньше был обычный CTkSwitch без чёткой индикации выбранного
        состояния — по просьбе сделано явным и презентабельным, как в онбординге."""
        selected = self.data.get("theme", "dark")
        for btn, key in ((self.dark_btn, "dark"), (self.light_btn, "light")):
            if key == selected:
                btn.configure(
                    fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER,
                    text_color="#ffffff", border_width=2, border_color=theme.ACCENT,
                )
            else:
                btn.configure(
                    fg_color="transparent", hover_color=theme.COLOR_ENTRY,
                    text_color=theme.COLOR_TEXT, border_width=1, border_color=theme.COLOR_BORDER,
                )

    # ------------------------------------------------------------------
    # Управление агентом (Start/Stop)
    # ------------------------------------------------------------------
    def _refresh_agent_state(self):
        """Обновляет кнопку и подпись в соответствии с состоянием агента."""
        running = self._is_agent_running()
        if running:
            self.start_stop_btn.configure(
                text=_loc("stop_btn", self._lang),
                fg_color="#e74c3c", hover_color="#c0392b",
            )
            self.subtitle_label.configure(text=_loc("agent_running", self._lang))
        else:
            self.start_stop_btn.configure(
                text=_loc("start_btn", self._lang),
                fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER,
            )
            self.subtitle_label.configure(text=_loc("subtitle_ready", self._lang))

    def _is_agent_running(self) -> bool:
        """Проверяет, жив ли дочерний процесс агента."""
        if self._agent_proc is None:
            return False
        if self._agent_proc.poll() is None:
            return True

        # Процесс завершился — проверяем PID (для случая, если процесс
        # был убит снаружи, и _agent_proc уже устарел).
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
        """Обработчик главной кнопки: Start ↔ Stop."""
        if self._is_agent_running():
            self._stop_agent()
        else:
            self._start_agent()

    def _start_agent(self):
        """Запускает агента как отдельный процесс (--agent), окно остаётся."""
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
            print(f"[Система]: Агент запущен (PID {self._agent_pid}). Окно остаётся активным.")
        except Exception as e:
            print(f"[Система]: Ошибка запуска агента: {e}")
            self._agent_proc = None
            self._agent_pid = None
            return

        self._refresh_agent_state()
        self._show_loading()
        self._poll_loading()

    def _stop_agent(self):
        """Останавливает агента (оставляет приложение активным)."""
        self._hide_loading()
        if self._agent_pid:
            _kill_agent_tree(self._agent_pid)
        self._agent_proc = None
        self._agent_pid = None
        self._refresh_agent_state()

    def _poll_agent(self):
        """Периодически (раз в 2с) проверяет, жив ли агент, и обновляет кнопку."""
        if not self._is_agent_running():
            self._refresh_agent_state()
            return
        self.after(2000, self._poll_agent)

    # ------------------------------------------------------------------
    # Экран загрузки: агенту нужно 5–10 с (запуск процесса, импорт, подключение
    # к Gemini Live). Пока он не написал AGENT_READY_FILE — крутим анимацию.
    # ------------------------------------------------------------------
    def _show_loading(self):
        self._hide_loading()
        self._loading_started = time.monotonic()
        self._loading_wall_start = time.time()
        overlay = ctk.CTkFrame(self, fg_color=theme.COLOR_BG, corner_radius=0)
        overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
        box = ctk.CTkFrame(overlay, fg_color="transparent")
        box.place(relx=0.5, rely=0.45, anchor="center")
        self._spinner = theme.LoadingSpinner(box, size=130)
        self._spinner.pack(pady=(0, 22))
        self._spinner.start()
        ctk.CTkLabel(
            box, text=_loc("loading_title", self._lang, name=self.data.get("assistant_name", "Pixie")),
            font=theme.FONT_TITLE, text_color=theme.COLOR_TEXT,
        ).pack()
        self._loading_step = ctk.CTkLabel(
            box, text=_loc("loading_step1", self._lang), font=theme.FONT_SUBTITLE,
            text_color=theme.COLOR_TEXT_DIM, wraplength=420, justify="center",
        )
        self._loading_step.pack(pady=(8, 24))
        ctk.CTkButton(
            box, text=_loc("stop_btn", self._lang), width=200, height=36, font=theme.FONT_SMALL,
            corner_radius=theme.RADIUS, fg_color="transparent", border_width=1,
            border_color=theme.COLOR_BORDER, text_color=theme.COLOR_TEXT_DIM, hover_color=theme.COLOR_ENTRY,
            command=self._stop_agent,
        ).pack()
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
        # Файл удаляется перед запуском, поэтому достаточно, что он появился после
        # старта. PID не сравниваем: при запуске из исходников через venv на Windows
        # python.exe — это перенаправитель, и PID агента отличается от Popen.pid.
        try:
            return AGENT_READY_FILE.stat().st_mtime >= self._loading_wall_start - 1
        except OSError:
            return False

    def _poll_loading(self):
        if self._loading is None:
            return
        if not self._is_agent_running():
            # Агент завершился, не успев подключиться (нет ключа, нет сети…).
            self._hide_loading()
            self._refresh_agent_state()
            self.subtitle_label.configure(text=_loc("agent_failed", self._lang))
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
        # Если агент запущен — останавливаем перед настройками
        if self._is_agent_running():
            self._stop_agent()
        self.destroy()
        try:
            from onboarding import run_onboarding
            run_onboarding(edit_mode=True)
        except Exception:
            pass
        # После настроек снова показываем дашборд (рекурсивно, через run_dashboard).
        self.action = "settings_done"

    def _on_exit(self):
        """Закрытие через крестик: убиваем ВСЕ процессы агента и выходим."""
        # Жёстко убиваем все процессы Pixie-агента (включая дерево дочерних)
        _kill_all_pixie_agents()

        # Если агент запущен этим дашбордом — дополнительно добиваем его PID
        if self._agent_pid:
            _kill_agent_tree(self._agent_pid)
            self._agent_proc = None
            self._agent_pid = None

        self.action = "exit"
        self.destroy()


def run_dashboard() -> str:
    """Показывает домашний экран. Возвращает 'start' или 'exit'.

    Если пользователь открыл Settings — после закрытия wizard'а дашборд
    показывается снова (без перезапуска процесса).
    """
    while True:
        dash = Dashboard()
        dash.mainloop()
        if dash.action == "settings_done":
            continue
        return dash.action


def run_agent_from_dashboard() -> None:
    """Точка входа для дочернего процесса-агента (запуск с --agent).

    Вызывается из main.py, когда процесс запущен с флагом --agent:
    пропускает дашборд и сразу выполняет основную логику агента.
    """
    from main import main as agent_main
    agent_main()


if __name__ == "__main__":
    print(run_dashboard())
