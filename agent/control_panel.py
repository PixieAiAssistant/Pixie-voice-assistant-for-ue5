"""control_panel.py — панель управления Pixie (СТАРТ/СТОП/ВЫХОД).

Отображается на протяжении всей работы агента.
Позволяет остановить сессию (STOP) или завершить приложение (EXIT).
Запускается в отдельном потоке. Команды передаются через queue.Queue.
"""

from __future__ import annotations

import queue
import customtkinter as ctk
import ui_theme as theme

# Версия приложения (синхронизирована с main.py)
APP_VERSION = "1.2.7"


class ControlPanel(ctk.CTk):
    """Окно управления Pixie.

    command_queue: queue.Queue — очередь для передачи команд в main():
        "START" — запустить сессию
        "STOP"  — остановить сессию
        "EXIT"  — завершить приложение
    """

    def __init__(self, command_queue: queue.Queue, title: str = "Pixie"):
        super().__init__()
        self.cmd_queue = command_queue
        self._is_running = False

        theme.apply_theme("dark")
        self.title(f"Pixie AI v{APP_VERSION} — Control")
        self.geometry("360x300")
        self.minsize(320, 260)
        self.configure(fg_color=theme.COLOR_BG)
        self.protocol("WM_DELETE_WINDOW", self._on_exit)

        self._build_ui()

    def _build_ui(self):
        outer = ctk.CTkFrame(self, fg_color="transparent")
        outer.pack(fill="both", expand=True, padx=24, pady=20)

        # Статус
        self.status_label = ctk.CTkLabel(
            outer, text="⚡ Status: Idle",
            font=theme.FONT_TITLE, text_color=theme.COLOR_TEXT,
        )
        self.status_label.pack(pady=(0, 4))

        self.status_detail = ctk.CTkLabel(
            outer, text="Initializing...",
            font=theme.FONT_BODY, text_color=theme.COLOR_TEXT_DIM,
        )
        self.status_detail.pack(pady=(0, 24))

        # START
        self.start_btn = ctk.CTkButton(
            outer, text="▶  START", height=44, font=theme.FONT_LABEL,
            corner_radius=theme.RADIUS, fg_color=theme.ACCENT,
            hover_color=theme.ACCENT_HOVER,
            command=self._on_start, state="disabled",
        )
        self.start_btn.pack(fill="x", pady=(0, 8))

        # STOP
        self.stop_btn = ctk.CTkButton(
            outer, text="⏹  STOP", height=44, font=theme.FONT_LABEL,
            corner_radius=theme.RADIUS, fg_color="transparent",
            border_width=1, border_color=theme.COLOR_BORDER,
            text_color=theme.COLOR_TEXT, hover_color=theme.COLOR_ENTRY,
            command=self._on_stop, state="disabled",
        )
        self.stop_btn.pack(fill="x", pady=(0, 8))

        # EXIT
        ctk.CTkButton(
            outer, text="⏻  EXIT", height=36, font=theme.FONT_SMALL,
            corner_radius=theme.RADIUS, fg_color="transparent",
            text_color=theme.COLOR_TEXT_DIM, hover_color=theme.COLOR_ENTRY,
            command=self._on_exit,
        ).pack(fill="x", pady=(16, 0))

    # --- Public API для обновления статуса из main() ---
    def set_running(self, running: bool):
        """Обновляет UI в соответствии с состоянием агента (thread-safe)."""
        self.after(0, self._set_running, running)

    def set_status(self, text: str, detail: str = ""):
        """Обновляет текст статуса (thread-safe)."""
        self.after(0, self._update_status, text, detail)

    # --- Internal ---
    def _set_running(self, running: bool):
        self._is_running = running
        if running:
            self.status_label.configure(text="⚡ Status: Active")
            self.status_detail.configure(text="Listening and controlling...")
            self.start_btn.configure(state="disabled")
            self.stop_btn.configure(state="normal")
        else:
            self.status_label.configure(text="⚡ Status: Idle")
            self.status_detail.configure(text="Session stopped. Click START to resume.")
            self.start_btn.configure(state="normal")
            self.stop_btn.configure(state="disabled")

    def _update_status(self, text: str, detail: str):
        self.status_label.configure(text=text)
        self.status_detail.configure(text=detail)

    def _on_start(self):
        self.cmd_queue.put("START")
        self._set_running(True)

    def _on_stop(self):
        self.cmd_queue.put("STOP")
        self._set_running(False)

    def _on_exit(self):
        self.cmd_queue.put("EXIT")
        self.after(100, self._safe_destroy)

    def _safe_destroy(self):
        try:
            self.destroy()
        except Exception:
            pass


def run_control_panel(command_queue: queue.Queue, title: str = "Pixie") -> None:
    """Запускает окно управления (блокирующий вызов) в отдельном потоке."""
    panel = ControlPanel(command_queue, title)
    panel.mainloop()