"""Logic of the home window and the settings page without a screen: the GUI libraries are replaced by stand-ins."""

from __future__ import annotations

import _boot  # noqa: F401  (first)

import importlib
import sys
import types
import unittest
from contextlib import nullcontext
from unittest import mock

import config_loader


class _Widget:
    def __init__(self, *a, **k):
        pass


def _import_with_stubs(name: str):
    ctk = mock.MagicMock()
    for cls in ("CTk", "CTkFrame", "CTkToplevel", "CTkScrollableFrame", "CTkLabel", "CTkEntry", "CTkButton"):
        setattr(ctk, cls, type(cls, (_Widget,), {}))
    fakes = {"customtkinter": ctk, "ui_theme": mock.MagicMock(), "PIL": mock.MagicMock()}
    for module in ("claude_setup", "cli_setup", "openrouter_setup", "opencode_setup"):
        fakes[module] = mock.MagicMock()
    before = set(sys.modules)
    with mock.patch.dict(sys.modules, fakes):
        for module in ("app_shell", "onboarding"):
            sys.modules.pop(module, None)
        loaded = importlib.import_module(name)
    for module in set(sys.modules) - before:
        if module in ("app_shell", "onboarding"):
            del sys.modules[module]
    return loaded


try:
    app_shell, onboarding = _import_with_stubs("app_shell"), _import_with_stubs("onboarding")
except ImportError as exc:       # e.g. no tkinter on this machine
    app_shell = onboarding = None
    _WHY = str(exc)
else:
    _WHY = ""


def _home(running: bool):
    home = mock.MagicMock()
    home._is_agent_running.return_value = running
    home._agent_expected = True
    home._lang = "en"
    return home


@unittest.skipIf(app_shell is None, _WHY)
class HomeWindowTest(unittest.TestCase):
    def test_a_dead_agent_is_reported(self):
        home = _home(False)
        app_shell.Dashboard._poll_agent(home)
        home.orb.set_state.assert_called_with("error")
        home.after.assert_not_called()

    def test_stop_by_the_user_is_not_a_failure(self):
        home = _home(False)
        home._agent_expected = False
        app_shell.Dashboard._poll_agent(home)
        home.orb.set_state.assert_not_called()

    def _saved(self, change):
        home = _home(True)
        home.data = dict(config_loader.DEFAULTS)
        with mock.patch.object(app_shell, "load_config", return_value={**config_loader.DEFAULTS, **change}), \
                mock.patch.object(app_shell.theme, "freeze_redraw", return_value=nullcontext()):
            app_shell.Dashboard._settings_saved(home, {}, False)
        return home._restart_agent

    def test_save_restarts_pixie_only_when_needed(self):
        self._saved({"theme": "dark", "mic_mode": "ptt"}).assert_not_called()
        self._saved({"voice_name": "Another"}).assert_called_once()

    def test_restart_waits_for_the_old_process(self):
        home = _home(False)
        old = home._agent_proc
        old.poll.side_effect = [None, 1]
        home.after.side_effect = lambda _ms, fn: fn()
        app_shell.Dashboard._restart_agent(home)
        home._stop_agent.assert_called_once()
        self.assertEqual(old.poll.call_count, 2)
        home._start_agent.assert_called_once()

    def test_stop_retains_owned_handle_until_child_exits(self):
        home=_home(False)
        proc=home._agent_proc
        proc.poll.return_value=None
        home._stopping_agent=None
        with mock.patch.object(app_shell.threading,"Thread") as thread:
            app_shell.Dashboard._stop_agent(home)
            app_shell.Dashboard._stop_agent(home)
        self.assertIs(home._agent_proc,proc)
        thread.assert_called_once()

    def test_opening_settings_does_not_stop_pixie(self):
        home = _home(True)
        home._setup_page = None
        app_shell.Dashboard._on_settings(home)
        home._stop_agent.assert_not_called()
        home._open_setup.assert_called_once()


@unittest.skipIf(onboarding is None, _WHY)
class SettingsSaveTest(unittest.TestCase):
    def setUp(self):
        path = _boot.tmpdir("settings") / "config.json"
        patch = mock.patch.object(config_loader, "CONFIG_PATH", path)
        patch.start()
        self.addCleanup(patch.stop)
        config_loader.update_config(pixie_volume=60, license_key="")

    def _page(self, typed="", tried=""):
        page = mock.MagicMock()
        page._closed = page._activating = False
        page._lang = "en"
        page._license_tried = tried
        page.SHOWN_KEYS = onboarding.QuickSettingsPage.SHOWN_KEYS
        page.data = config_loader.load_config()
        page.license_entry.get.return_value = typed
        page._collect.side_effect = lambda: {**page.data, "assistant_name": "Zoya"}
        return page

    def test_values_written_by_the_running_pixie_survive_save(self):
        page = self._page()
        config_loader.update_config(pixie_volume=15)      # the user moved the slider while Settings were open
        onboarding.QuickSettingsPage._save(page)
        saved = config_loader.load_config()
        self.assertEqual((saved["pixie_volume"], saved["assistant_name"]), (15, "Zoya"))

    def test_manual_project_selection_persists_both_keys(self):
        page=self._page()
        page._collect.side_effect=lambda:{**page.data,"ue_project_path":"E:/Selected","ue_project_manual":True}
        onboarding.QuickSettingsPage._save(page)
        saved=config_loader.load_config()
        self.assertEqual(saved["ue_project_path"],"E:/Selected")
        self.assertTrue(saved["ue_project_manual"])

    def test_failed_config_write_does_not_close_or_report_saved(self):
        page=self._page()
        with mock.patch.object(config_loader,"save_config",return_value=False):
            onboarding.QuickSettingsPage._save(page)
        self.assertFalse(page.saved)
        page._on_saved_cb.assert_not_called()
        self.assertNotEqual(config_loader.load_config()["assistant_name"],"Zoya")

    def test_gdd_copy_is_committed_only_on_success_and_preserves_old_copy(self):
        from pathlib import Path
        root=_boot.tmpdir("gdd-save")
        old=root/"gdd.pdf"
        old.write_bytes(b"OLD")
        source=root/"new.pdf"
        source.write_bytes(b"NEW")
        config_loader.update_config(gdd_path="./gdd.pdf")
        with mock.patch.object(onboarding,"BASE_DIR",root):
            with mock.patch.object(config_loader,"save_config",return_value=False):
                ok,_=onboarding._save_settings_delta({"gdd_path":str(source)})
            self.assertFalse(ok)
            self.assertEqual(list(root.glob("gdd.*")),[old])
            ok,data=onboarding._save_settings_delta({"gdd_path":str(source)})
        self.assertTrue(ok)
        self.assertEqual(old.read_bytes(),b"OLD")
        self.assertEqual((root/data["gdd_path"]).read_bytes(),b"NEW")
        self.assertEqual(config_loader.load_config()["gdd_path"],data["gdd_path"])
        self.assertEqual(config_loader.load_config()["gdd_display_name"],"new.pdf")

    def test_gdd_browse_does_not_modify_active_file(self):
        root=_boot.tmpdir("gdd-browse")
        old=root/"gdd.pdf"
        old.write_bytes(b"OLD")
        source=root/"new.pdf"
        source.write_bytes(b"NEW")
        page=self._page()
        page._gdd_path_value="./gdd.pdf"
        with mock.patch.object(onboarding,"BASE_DIR",root), mock.patch.object(onboarding.filedialog,"askopenfilename",return_value=str(source)):
            onboarding.QuickSettingsPage._browse_gdd(page)
        self.assertEqual(page._gdd_path_value,str(source.resolve()))
        self.assertEqual(old.read_bytes(),b"OLD")
        self.assertEqual(list(root.glob("gdd.*")),[old])

    def test_typed_key_is_activated_by_save(self):
        page = self._page(typed="abc.def")
        onboarding.QuickSettingsPage._save(page)
        page._on_activate_license.assert_called_once()
        page._collect.assert_not_called()

    def test_refused_key_does_not_block_saving(self):
        page = self._page(typed="abc.def", tried="abc.def")
        onboarding.QuickSettingsPage._save(page)
        self.assertEqual(config_loader.load_config()["assistant_name"], "Zoya")


if __name__ == "__main__":
    unittest.main()
