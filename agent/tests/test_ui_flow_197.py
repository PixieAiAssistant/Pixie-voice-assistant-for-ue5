"""1.9.7 UI fixes: settings as a page of the home window, no window blinking or slow page builds,
the compact second-brain card and the OpenRouter model chosen on the home screen."""

import _boot  # noqa: F401

import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import localization as loc

AGENT = Path(__file__).resolve().parent.parent
LANGS = ("en", "ru", "uk", "es", "zh", "hi", "fr", "de")


def _src(name: str) -> str:
    return (AGENT / name).read_text(encoding="utf-8")


def _method(src: str, name: str) -> str:
    start = src.index(f"    def {name}(")
    nxt = src.find("\n    def ", start + 10)
    return src[start:nxt if nxt != -1 else len(src)]


class SettingsPageSourceTest(unittest.TestCase):
    def test_settings_open_inside_the_home_window(self):
        shell = _src("app_shell.py")
        body = _method(shell, "_on_settings")
        # It used to destroy the home window and run a second Tk window (the "app reopens" blink).
        self.assertNotIn("self.destroy()", body)
        self.assertNotIn("run_onboarding", body)
        self.assertIn("QuickSettingsPage(", body)
        self.assertIn("pad=SETTINGS_PAD", body)

    def test_settings_page_has_back_arrow_and_save_returns_home(self):
        ob = _src("onboarding.py")
        self.assertIn("class QuickSettingsPage(ctk.CTkFrame)", ob)
        init = ob[ob.index("class QuickSettingsPage"):ob.index("def _t(self, key: str, **kwargs)")]
        self.assertIn('L("back_btn")', init)
        self.assertNotIn('L("close_btn")', init)
        save = _method(ob, "_save")
        self.assertIn("self._on_saved_cb(", save)
        shell = _src("app_shell.py")
        self.assertIn("on_saved=self._settings_saved", shell)
        saved = _method(shell, "_settings_saved")
        self.assertIn("_rebuild_home()", saved)

    def test_unsaved_theme_is_rolled_back_on_back(self):
        ob = _src("onboarding.py")
        close = _method(ob[ob.index("class QuickSettingsPage"):], "_on_close")
        self.assertIn("theme.apply_theme(_saved_theme(load_config()))", close)

    def test_hidden_cached_page_ignores_ctrl_s(self):
        ctrl = _method(_src("onboarding.py"), "_on_ctrl_key")
        self.assertIn("winfo_ismapped", ctrl)


class SmoothPagesSourceTest(unittest.TestCase):
    def test_pages_swap_under_one_paint(self):
        shell = _src("app_shell.py")
        for name in ("_open_setup", "_close_setup", "_close_settings", "_settings_saved", "_on_theme_pick"):
            self.assertIn("theme.freeze_redraw(self)", _method(shell, name), name)

    def test_window_is_shown_only_when_built(self):
        shell = _src("app_shell.py")
        init = shell[shell.index("class Dashboard(ctk.CTk):"):shell.index("def _sync_openrouter_prices")]
        self.assertLess(init.index("self.withdraw()"), init.index("self._build_ui()"))
        self.assertLess(init.index("self._fit_height()"), init.index("self.deiconify()"))
        build = _method(shell, "_build_ui")
        self.assertEqual(build.count("self._home.pack("), 1)
        self.assertGreater(build.index("self._home.pack("), build.index("self._build_heavy_card(outer)"))


class ThemeRuntimeTest(unittest.TestCase):
    def setUp(self):
        try:
            import customtkinter  # noqa: F401
            import ui_theme
        except Exception as exc:      # the CI unit-test step runs before customtkinter is installed
            self.skipTest(f"needs the GUI dependencies: {exc}")
        self.ctk = customtkinter
        self.theme = ui_theme

    def test_ctk_title_bar_blink_is_off(self):
        self.assertTrue(self.ctk.CTk._deactivate_windows_window_header_manipulation)
        self.assertTrue(self.ctk.CTkToplevel._deactivate_windows_window_header_manipulation)

    def test_draw_skips_the_app_wide_idle_flush(self):
        for cls in (self.ctk.CTkOptionMenu, self.ctk.CTkScrollbar):
            self.assertTrue(getattr(cls._draw, "_pixie_no_flush", False), cls.__name__)
        calls = []

        class FakeCanvas:            # like tk.Canvas: update_idletasks is a method of the class
            def update_idletasks(self):
                calls.append("flush")

        canvas = FakeCanvas()

        def fake_draw(widget, no_color_updates=False):
            widget._canvas.update_idletasks()

        fake = SimpleNamespace(_canvas=canvas)
        # the wrapper takes the wrapped original as a keyword default: run it around a stand-in
        self.ctk.CTkScrollbar._draw(fake, _original=fake_draw)
        self.assertEqual(calls, [], "the flush inside _draw must be a no-op")
        canvas.update_idletasks()
        self.assertEqual(calls, ["flush"], "the canvas' own method is restored after _draw")


class HeavyCardTest(unittest.TestCase):
    def setUp(self):
        try:
            import app_shell
        except Exception as exc:
            self.skipTest(f"app_shell needs the GUI dependencies: {exc}")
        self.app_shell = app_shell

    def test_brief_status_keeps_the_first_clause(self):
        brief = self.app_shell.Dashboard._brief
        self.assertEqual(brief("✅ Connected through your Claude subscription. Pixie takes the routine on herself."),
                         "✅ Connected through your Claude subscription")
        ru = loc._("openrouter_status_no_key", "ru")
        short = brief(ru)
        self.assertLessEqual(len(short), 56)
        self.assertTrue(short)
        self.assertEqual(brief("短句。第二句。"), "短句")
        self.assertEqual(brief("Model: deepseek/deepseek-v4.1-flash."), "Model: deepseek/deepseek-v4.1-flash")

    def test_no_model_button_opens_the_home_drop_down(self):
        src = _src("app_shell.py")
        show = _method(src, "_show_openrouter")
        self.assertIn('"no_model": ("openrouter_choose_model_btn", self._on_openrouter_model_click)', show)

    def test_picking_a_model_saves_it_and_shows_ready(self):
        d = object.__new__(self.app_shell.Dashboard)
        d.data = {"openrouter_api_key": "sk-or-test", "openrouter_model": ""}
        d._openrouter_state = SimpleNamespace(code="no_model", model="", key_tail="…t")
        shown = []
        d._show_openrouter = shown.append
        status = self.app_shell.openrouter_agent.OpenRouterStatus("ready", model="m/x", key_tail="…t")
        with mock.patch.object(self.app_shell, "update_config", side_effect=lambda **kw: {**d.data, **kw}), \
                mock.patch.object(self.app_shell.openrouter_agent, "check_status", return_value=status):
            self.app_shell.Dashboard._on_openrouter_model_pick(d, "m/x")
        self.assertEqual(d.data["openrouter_model"], "m/x")
        self.assertEqual(shown[0].code, "ready")

    def test_rerender_closes_an_open_picker(self):
        src = _src("app_shell.py")
        render = _method(src, "_render_brain_settings")
        self.assertLess(render.index("self._close_model_picker()"), render.index("child.destroy()"))
        self.assertIn("self._close_model_picker()", _method(src, "_rebuild_home"))


class OpenRouterPageTest(unittest.TestCase):
    def test_model_is_no_longer_chosen_on_the_connection_page(self):
        page = _src("openrouter_setup.py")
        cls = page[page.index("class OpenRouterSetupPage"):page.index("class ModelPickerPopup")]
        self.assertNotIn("_render_step2", cls)
        self.assertNotIn("_save_model", cls)
        self.assertIn("openrouter_setup_model_on_home", cls)

    def test_new_texts_exist_in_eight_languages(self):
        for lang in LANGS:
            for key in ("image_gen_short", "brain_model_openrouter_need_key", "openrouter_setup_model_on_home"):
                text = loc._(key, lang)
                self.assertTrue(text.strip() and text != key, f"{lang}.{key}")
            no_model = loc._("openrouter_status_no_model", lang)
            self.assertNotIn("connection page", no_model.lower())
        self.assertNotIn("странице подключения", loc._("openrouter_status_no_model", "ru"))

    def test_ordered_models_put_preferred_first_and_disambiguate_names(self):
        try:
            import openrouter_setup
        except Exception as exc:
            self.skipTest(f"needs the GUI dependencies: {exc}")
        models = [{"id": "z/same", "name": "Same", "tools": True},
                  {"id": "a/same", "name": "Same", "tools": True},
                  {"id": "x/notools", "name": "No tools", "tools": False},
                  {"id": "qwen/qwen3-coder", "name": "Qwen3 Coder", "tools": True}]
        ordered, names = openrouter_setup.ordered_models(models)
        self.assertEqual(ordered[0]["id"], "qwen/qwen3-coder")
        self.assertNotIn("x/notools", names)
        self.assertEqual(names["a/same"], "Same · a/same")
        self.assertEqual(openrouter_setup.short_price({"prompt_price": 0, "completion_price": 0}, "en"),
                         loc._("openrouter_setup_free", "en"))
        self.assertEqual(openrouter_setup.short_price({"prompt_price": 0.15, "completion_price": 0.6}, "en"),
                         "$0.15 / $0.60")
        self.assertTrue(re.match(r"^\$0\.00\d$", openrouter_setup.format_price(0.004, "en")))


if __name__ == "__main__":
    unittest.main()
