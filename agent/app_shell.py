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
WINDOW_SIZE = "540x640"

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
        theme.apply_theme(self.data.get("theme", "light"))

        # --- Состояние агента ---
        self._agent_proc: subprocess.Popen | None = None
        self._agent_pid: int | None = None
        self._loading: ctk.CTkFrame | None = None
        self._loading_started = 0.0
        self._loading_wall_start = 0.0

        self.title(_loc("window_title", self._lang, name=self.data.get("assistant_name", "Pixie")))
        self.geometry(WINDOW_SIZE)
        self.minsize(480, 640)
        self.configure(fg_color=theme.COLOR_BG)
        self.protocol("WM_DELETE_WINDOW", self._on_exit)

        self._build_ui()
        self._refresh_agent_state()

    def _build_ui(self):
        outer = ctk.CTkFrame(self, fg_color="transparent")
        outer.pack(fill="both", expand=True, padx=26, pady=22)
        name = self.data.get("assistant_name", "Pixie")

        # --- Шапка-остров: точка состояния (как на панели), имя, статус, тема ---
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

        # --- Остров статуса: тариф и профиль ассистента ---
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

        # --- Главная кнопка Запуск/Остановка ---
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

    # ------------------------------------------------------------------
    # Unreal Engine: версия + плагин PixieBridge (Blueprint-логика)
    # ------------------------------------------------------------------
    def _build_ue_card(self, outer):
        """Остров «Unreal Engine»: выбор версии и установка плагина одной кнопкой.

        Версия определяет, какие справки/рецепты/плагин использует Pixie (ue_versions/<версия>).
        Если версия ещё не выбрана — берём её из .uproject проекта, указанного в настройках.
        """
        if self.data.get("project_type") == "no_ue":
            return  # пользователь работает без Unreal — карточка не нужна
        card = theme.card(outer)
        card.pack(fill="x", pady=(0, 14))

        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(12, 2))
        theme.section_title(row, _loc("ue_card_title", self._lang)).pack(side="left")

        versions = ue_versions.available_versions()
        uproject = ue_versions.find_uproject(self.data.get("ue_project_path"))
        project_version = ue_versions.project_engine_version(uproject)
        if not self.data.get("ue_version") and project_version in versions:
            # Автовыбор по проекту, один раз: дальше пользователь меняет сам.
            self.data = update_config(ue_version=project_version)
        self.ue_version_var = ctk.StringVar(value=ue_versions.selected_version(self.data))
        theme.option_menu(
            row, values=[f"UE {v}" for v in versions], width=110,
            variable=ctk.StringVar(value=f"UE {self.ue_version_var.get()}"),
            command=self._on_ue_version_pick,
        ).pack(side="right")
        ctk.CTkLabel(row, text=_loc("ue_version_label", self._lang), font=theme.FONT_BODY,
                     text_color=theme.COLOR_TEXT_DIM).pack(side="right", padx=(0, 8))

        self.ue_status_label = ctk.CTkLabel(
            card, text="", font=theme.FONT_BODY, text_color=theme.COLOR_TEXT_DIM,
            justify="left", anchor="w", wraplength=460,
        )
        self.ue_status_label.pack(fill="x", padx=16, pady=(4, 4))
        self.ue_install_btn = theme.button(card, _loc("ue_install_btn", self._lang), "primary", height=34,
                                           command=self._on_install_plugin)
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
        if state.can_install:
            key = "ue_install_btn" if state.code == "not_installed" else "ue_update_btn"
            self.ue_install_btn.configure(text=_loc(key, self._lang), state="normal")
            self.ue_status_label.pack_configure(pady=(4, 4))
            self.ue_install_btn.pack(fill="x", padx=16, pady=(4, 14))
        else:
            self.ue_status_label.pack_configure(pady=(4, 14))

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
        """Выбранная тема подсвечена в переключателе-пилюле."""
        selected = self.data.get("theme", "light")
        self.theme_switch.set(self._theme_labels.get(selected, self._theme_labels["light"]))
        if hasattr(self, "orb"):
            self.orb.set_state(self.orb._state)   # перекрасить фон точки под тему

    # ------------------------------------------------------------------
    # Управление агентом (Start/Stop)
    # ------------------------------------------------------------------
    def _refresh_agent_state(self):
        """Обновляет кнопку и подпись в соответствии с состоянием агента."""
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
        self.orb.set_state("starting")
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
