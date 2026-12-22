"""Simple Notepad tab handling (2026-12-22 runs).

The «Pixie's own tab» protection was removed: it refused to type after Notepad renamed the tab from text the USER
had pasted, answered «open a new one with open_app» (a second Notepad), hunted for its tab with Ctrl+Tab and closed
the wrong one when the user said «закрой важно». Now:
  * `type_text` writes into the ACTIVE tab of the window it is given — no ownership bookkeeping;
  * «закрой важно» (a document name) closes that document's tab (Ctrl+W, the shown tab) and keeps the other tabs;
  * «закрой блокнот» (a program name) closes the Notepad window;
  * `close_opened` closes the windows Pixie opened and the tab it added to an already open Notepad."""

import _boot  # noqa: F401

import os
import unittest
from pathlib import Path
from unittest import mock

import win_apps

AGENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class CloseByNameTests(unittest.TestCase):
    def setUp(self):
        win_apps._recent_windows.clear()
        win_apps._opened_docs.clear()
        win_apps._preexisting.clear()

    def _hit(self, hwnd=901, title="*важно.md — Блокнот", exe="Notepad"):
        return [(hwnd, title, 7, exe)]

    def test_document_name_closes_that_tab_not_the_window(self):
        with mock.patch.object(win_apps, "_windows_matching", return_value=self._hit()), \
                mock.patch.object(win_apps, "_window_alive", return_value=True), \
                mock.patch.object(win_apps, "window_pid", return_value=7), \
                mock.patch.object(win_apps, "_title", return_value="*важно.md — Блокнот"), \
                mock.patch.object(win_apps, "_exe", return_value="Notepad.exe"), \
                mock.patch.object(win_apps, "_exe_stem_of", return_value="notepad"), \
                mock.patch.object(win_apps, "close_notepad_tab", return_value="✅ Closed «важно.md»") as tab, \
                mock.patch.object(win_apps, "close_windows") as win:
            res = win_apps.close_by_name("важно")
        tab.assert_called_once_with(901, force=False)
        win.assert_not_called()
        self.assertIn("важно.md", res)

    def test_program_name_closes_the_notepad_window(self):
        with mock.patch.object(win_apps, "_windows_matching", return_value=self._hit()), \
                mock.patch.object(win_apps, "_window_alive", return_value=True), \
                mock.patch.object(win_apps, "window_pid", return_value=7), \
                mock.patch.object(win_apps, "_title", return_value="важно.md — Блокнот"), \
                mock.patch.object(win_apps, "_exe", return_value="Notepad.exe"), \
                mock.patch.object(win_apps, "_exe_stem_of", return_value="notepad"), \
                mock.patch.object(win_apps, "close_notepad_tab") as tab, \
                mock.patch.object(win_apps, "close_windows", return_value="✅ Closed «важно.md — Блокнот»") as win:
            res = win_apps.close_by_name("блокнот")
        win.assert_called_once()
        tab.assert_not_called()
        self.assertTrue(res.startswith("✅"), res)

    def test_missing_document_says_it_may_be_an_inactive_tab(self):
        with mock.patch.object(win_apps, "_windows_matching", return_value=[]), \
                mock.patch.object(win_apps, "_window_alive", return_value=True), \
                mock.patch.object(win_apps, "_kill_processes_by_name", return_value=""):
            res = win_apps.close_by_name("важно")
        self.assertTrue(res.startswith("❌"), res)
        self.assertIn("INACTIVE tab", res)


class CloseOpenedTests(unittest.TestCase):
    def setUp(self):
        win_apps._recent_windows.clear()
        win_apps._opened_docs.clear()
        win_apps._preexisting.clear()
        win_apps._launchers_started.clear()

    def test_renamed_tab_is_left_as_it_is(self):
        # The note Pixie added was renamed by its first line: the screen shows another title now, so close_opened
        # does not guess with Ctrl+W — it reports the window as left open.
        win_apps._remember_window("Notepad", 901, "Без имени — Блокнот")
        win_apps._preexisting.add(901)
        win_apps._opened_docs[901] = "Без имени — Блокнот"
        with mock.patch.object(win_apps, "_window_alive", return_value=True), \
                mock.patch.object(win_apps, "_title", return_value="*1. — Блокнот"), \
                mock.patch.object(win_apps, "_exe_stem_of", return_value="notepad"), \
                mock.patch.object(win_apps, "close_notepad_tab") as tab, \
                mock.patch.object(win_apps, "close_windows") as win:
            res = win_apps.close_opened()
        tab.assert_not_called()
        win.assert_not_called()
        self.assertIn("1. — Блокнот", res)

    def test_tab_added_to_an_already_open_notepad_is_closed_by_its_title(self):
        win_apps._remember_window("Notepad", 901, "Без имени — Блокнот")
        win_apps._preexisting.add(901)
        win_apps._opened_docs[901] = "Без имени — Блокнот"
        with mock.patch.object(win_apps, "_window_alive", return_value=True), \
                mock.patch.object(win_apps, "_title", return_value="Без имени — Блокнот"), \
                mock.patch.object(win_apps, "_exe_stem_of", return_value="notepad"), \
                mock.patch.object(win_apps, "close_notepad_tab", return_value="✅ Closed «Без имени — Блокнот»") as tab:
            res = win_apps.close_opened()
        tab.assert_called_once_with(901, force=False)
        self.assertIn("Closed", res)

    def test_a_window_pixie_opened_is_closed_by_wm_close(self):
        win_apps._remember_window("Notepad", 902, "Без имени — Блокнот")
        win_apps._opened_docs[902] = "Без имени — Блокнот"
        with mock.patch.object(win_apps, "_window_alive", return_value=True), \
                mock.patch.object(win_apps, "_title", return_value="Без имени — Блокнот"), \
                mock.patch.object(win_apps, "_exe_stem_of", return_value="notepad"), \
                mock.patch.object(win_apps, "window_pid", return_value=7), \
                mock.patch.object(win_apps, "_exe", return_value="Notepad.exe"), \
                mock.patch.object(win_apps, "close_windows", return_value="✅ Closed «Без имени — Блокнот»") as win, \
                mock.patch.object(win_apps, "close_notepad_tab") as tab:
            win_apps.close_opened()
        win.assert_called_once()
        tab.assert_not_called()


class FocusOrderTests(unittest.TestCase):
    def setUp(self):
        win_apps._recent_windows.clear()

    def test_window_in_front_wins_over_the_last_opened_one(self):
        win_apps._remember_window("Блокнот", 501, "Без имени — Блокнот")
        with mock.patch.object(win_apps, "_window_alive", return_value=True), \
                mock.patch.object(win_apps, "_title", side_effect=lambda h: {
                    502: "важно.md — Блокнот", 501: "Без имени — Блокнот"}[h]), \
                mock.patch.object(win_apps.user32, "GetForegroundWindow", return_value=502), \
                mock.patch.object(win_apps, "top_windows", return_value=[]):
            self.assertEqual(win_apps.find_window("Блокнот"), (502, "важно.md — Блокнот"))

    def test_program_name_matches_the_window_in_front(self):
        win_apps._remember_window("Notepad", 501, "Без имени — Блокнот")
        with mock.patch.object(win_apps, "_window_alive", return_value=True), \
                mock.patch.object(win_apps, "_title", side_effect=lambda h: {
                    502: "notes.txt — Блокнот", 501: "other — Блокнот"}[h]), \
                mock.patch.object(win_apps.user32, "GetForegroundWindow", return_value=502), \
                mock.patch.object(win_apps, "window_pid", return_value=7), \
                mock.patch.object(win_apps, "_exe", return_value="Notepad.exe"), \
                mock.patch.object(win_apps, "top_windows", return_value=[]):
            self.assertEqual(win_apps.find_window("Notepad"), (502, "notes.txt — Блокнот"))


class WiringTests(unittest.TestCase):
    def test_type_text_has_no_own_tab_gate_any_more(self):
        src = Path(AGENT, "main.py").read_text(encoding="utf-8")
        self.assertNotIn("own_tab_meta", src)
        self.assertNotIn("activate_own_tab", src)
        self.assertNotIn("note_own_tab_typed", src)
        self.assertNotIn("Pixie's own tab", src.replace("«Pixie's own tab» bookkeeping", ""))

    def test_close_active_closes_the_notepad_tab(self):
        src = Path(AGENT, "main.py").read_text(encoding="utf-8")
        self.assertIn('if exe.lower() == "notepad":\n            return win_apps.close_notepad_tab(hwnd, force=force)', src)

    def test_prompt_describes_active_tab_semantics(self):
        src = Path(AGENT, "main.py").read_text(encoding="utf-8")
        self.assertNotIn("Pixie checks its own tab is active", src)
        self.assertNotIn("never type into the user's existing tab", src)
        self.assertIn("WRITING A NEW TEXT IN NOTEPAD", src)
        self.assertIn("writes into the ACTIVE tab", src)
        self.assertIn("closes the tab that shows that document", src)

    def test_read_screen_text_tool_is_declared_and_routed(self):
        src = Path(AGENT, "main.py").read_text(encoding="utf-8")
        self.assertIn('name="read_screen_text"', src)
        self.assertIn('r.register("read_screen_text"', src)
        self.assertIn('def read_screen_text(', src)
        self.assertIn("READING TEXT THAT CANNOT BE COPIED", src)


if __name__ == "__main__":
    unittest.main()


