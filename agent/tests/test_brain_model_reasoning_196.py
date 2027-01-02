"""Second brain model + reasoning settings (1.9.6): provider-specific options, CLI flags, OpenRouter payload,
Gemini thinking settings and the home/chat wiring."""

import _boot  # noqa: F401

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import brain_console
import brain_settings
import localization as loc

AGENT = Path(__file__).resolve().parent.parent


class OptionsTest(unittest.TestCase):
    def test_every_provider_has_model_and_reasoning_choices(self):
        for provider in brain_settings.PROVIDERS:
            self.assertIn(provider, brain_settings.REASONING_OPTIONS)
            if provider != "openrouter":
                self.assertTrue(brain_settings.MODEL_OPTIONS[provider], provider)
            self.assertEqual(brain_settings.REASONING_OPTIONS[provider][0][0], "",
                             f"{provider}: the first reasoning choice must be the safe default")
            first_model = (brain_settings.MODEL_OPTIONS.get(provider) or [("",)])[0]
            self.assertEqual(first_model[0], "",
                             f"{provider}: the first model choice must be the provider default")

    def test_reasoning_values_are_provider_specific_and_clamped(self):
        self.assertEqual(brain_settings.normalize_reasoning("claude", "xhigh"), "xhigh")
        self.assertEqual(brain_settings.normalize_reasoning("claude", "ultra"), "", "ultra is Codex-only")
        self.assertEqual(brain_settings.normalize_reasoning("codex", "ultra"), "ultra")
        self.assertEqual(brain_settings.normalize_reasoning("gemini", "max"), "", "Gemini has low/medium/high")
        self.assertEqual(brain_settings.normalize_reasoning("openrouter", "off"), "off")
        self.assertEqual(brain_settings.normalize_reasoning("openrouter", "bogus"), "")

    def test_all_new_localization_keys_exist_in_eight_languages(self):
        keys = ("brain_model_label", "brain_reasoning_label", "brain_model_default",
                "brain_model_gemini_auto", "brain_reasoning_default", "brain_reasoning_off",
                "brain_reasoning_low", "brain_reasoning_medium", "brain_reasoning_high",
                "brain_reasoning_xhigh", "brain_reasoning_max", "brain_reasoning_ultra",
                "brain_reasoning_note", "brain_gemini_orchestrator_note",
                "brain_reasoning_chip", "brain_gemini_orchestrator_short")
        self.assertEqual(set(loc._BRAIN_SETTINGS), {"en", "ru", "uk", "es", "zh", "hi", "fr", "de"})
        for lang, texts in loc._BRAIN_SETTINGS.items():
            for key in keys:
                self.assertTrue(str(texts.get(key) or "").strip(), f"{lang}.{key} is missing")
            self.assertLess(len(texts["brain_reasoning_chip"]), 60, f"{lang}: chip text is too long")
        for provider in brain_settings.PROVIDERS:
            for entry in brain_settings.MODEL_OPTIONS.get(provider, []) + brain_settings.REASONING_OPTIONS[provider]:
                for lang in loc._BRAIN_SETTINGS:
                    self.assertTrue(brain_settings.choice_label(entry, lang).strip())

    def test_openrouter_reasoning_payload(self):
        self.assertIsNone(brain_settings.openrouter_reasoning_payload({}))
        self.assertEqual(brain_settings.openrouter_reasoning_payload({"openrouter_reasoning": "off"}),
                         {"enabled": False})
        self.assertEqual(brain_settings.openrouter_reasoning_payload({"openrouter_reasoning": "high"}),
                         {"effort": "high"})
        self.assertIsNone(brain_settings.openrouter_reasoning_payload({"openrouter_reasoning": "nonsense"}))

    def test_gemini_thinking_settings(self):
        self.assertEqual(brain_settings.gemini_model_configs("", ""), {})
        self.assertEqual(brain_settings.gemini_model_configs("gemini-2.5-pro", "medium"),{})
        cfg3 = brain_settings.gemini_model_configs("gemini-3.1-pro-preview", "low")
        self.assertEqual(cfg3["overrides"][0]["modelConfig"]["generateContentConfig"]["thinkingConfig"],{"thinkingLevel":"LOW"})
        self.assertEqual(brain_settings.gemini_model_configs("", "high"),{})
        self.assertEqual(brain_settings.gemini_model_configs("gemini-3-pro-preview", "medium"),{})


class CommandTest(unittest.TestCase):
    def test_claude_model_and_effort_flags(self):
        import claude_agent as ca
        cmd = ca.build_command("claude", {"claude_model": "opus", "claude_reasoning": "high"}, None, "s.md")
        self.assertEqual(cmd[cmd.index("--model") + 1], "opus")
        self.assertEqual(cmd[cmd.index("--effort") + 1], "high")
        default = ca.build_command("claude", {}, None, "s.md")
        self.assertNotIn("--effort", default)
        self.assertNotIn("--model", default)
        bad = ca.build_command("claude", {"claude_reasoning": "ultra"}, None, "s.md")
        self.assertNotIn("--effort", bad, "a value the CLI does not support is never passed")
        interactive = ca.interactive_command("claude", "m.json", "", "sonnet", "low")
        self.assertIn("--model", interactive)
        self.assertEqual(interactive[interactive.index("--effort") + 1], "low")

    def test_codex_model_and_reasoning_config(self):
        import cli_brains
        cmd = cli_brains.build_command("codex", "codex",
                                       {"codex_model": "gpt-6.2-sol", "codex_reasoning": "xhigh"}, "D:/P", None)
        self.assertEqual(cmd[cmd.index("--model") + 1], "gpt-6.2-sol")
        self.assertIn('model_reasoning_effort="xhigh"', cmd)
        default = cli_brains.build_command("codex", "codex", {}, "D:/P", None)
        self.assertFalse(any("model_reasoning_effort" in str(a) for a in default))
        bad = cli_brains.build_command("codex", "codex", {"codex_reasoning": "max"}, "D:/P", None)
        self.assertIn('model_reasoning_effort="max"', bad)

    def test_gemini_settings_file_has_mcp_and_thinking(self):
        import cli_brains
        folder = tempfile.mkdtemp(prefix="gemini_cfg_")
        path = cli_brains._gemini_settings(folder, {"url":"http://127.0.0.1:9/mcp","token":"tok"},
                                           {"gemini_model":"gemini-3.1-pro-preview","gemini_reasoning":"low"})
        data=json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertEqual(data["mcpServers"]["pixie"]["headers"]["Authorization"],"Bearer tok")
        self.assertEqual(data["modelConfigs"]["overrides"][0]["modelConfig"]["generateContentConfig"]["thinkingConfig"],{"thinkingLevel":"LOW"})
        self.assertEqual(cli_brains._gemini_settings(folder,None,{"gemini_reasoning":"high"}),"")
        self.assertEqual(cli_brains._gemini_settings(folder,None,{}),"")

    def test_gemini_command_model_flag(self):
        import cli_brains
        cmd = cli_brains.build_command("gemini", "gemini", {"gemini_model": "auto-gemini-3"}, "D:/P", None)
        self.assertEqual(cmd[cmd.index("--model") + 1], "auto-gemini-3")
        default = cli_brains.build_command("gemini", "gemini", {}, "D:/P", None)
        self.assertNotIn("--model", default, "empty model = Gemini CLI Auto (orchestrator)")


class _Resp:
    def __init__(self, payload):
        self._data = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._data

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class OpenRouterPayloadTest(unittest.TestCase):
    def _body(self, config):
        import openrouter_agent as orr
        from job_manager import Job
        seen = []

        class Http:
            def __call__(self, request, timeout):
                seen.append(json.loads(request.data.decode("utf-8")))
                payload = {"choices": [{"message": {"role": "assistant", "content": "ok"},
                                        "finish_reason": "stop"}], "usage": {"cost": 0.001}}
                return _Resp(payload)

        root = tempfile.mkdtemp(prefix="or_reason_")
        cfg = {"openrouter_api_key": "sk-test", "openrouter_model": "m/x", "openrouter_max_turns": 2,
               "openrouter_max_cost_usd": 1.0, "openrouter_timeout_min": 5, **config}
        job = Job(9, "openrouter", "t", [])
        rows=[{"id":"m/x","reasoning_metadata":True,"reasoning":{"supported_efforts":["high","none"],"mandatory":False}}]
        with mock.patch.object(orr, "_urlopen", Http()),mock.patch.object(orr,"load_models_cache",return_value=(rows,0)):
            ok, text = orr.run_task(job, "m/x", "TASK", cfg, root, None)
        self.assertTrue(ok, text)
        return seen[0]

    def test_reasoning_is_sent_only_when_selected(self):
        self.assertNotIn("reasoning", self._body({}))
        self.assertEqual(self._body({"openrouter_reasoning": "high"})["reasoning"], {"effort": "high"})
        self.assertEqual(self._body({"openrouter_reasoning": "off"})["reasoning"], {"enabled": False})


class WiringTest(unittest.TestCase):
    def test_home_card_has_model_reasoning_rows_and_codex_slider(self):
        src = (AGENT / "app_shell.py").read_text(encoding="utf-8")
        self.assertIn("_render_brain_settings", src)
        self.assertIn("brain_settings.model_choices", src)
        self.assertIn("brain_settings.reasoning_choices", src)
        self.assertIn("CTkSlider", src)
        self.assertIn("brain_model_label", src)
        self.assertIn("brain_reasoning_label", src)
        self.assertIn("brain_gemini_orchestrator_note", src)

    def test_chat_window_shows_reasoning_and_gemini_orchestrator(self):
        src = (AGENT / "brain_console.py").read_text(encoding="utf-8")
        self.assertIn("_reasoning_chip_text", src)
        self.assertIn("_open_reason_menu", src)
        self.assertIn("brain_gemini_orchestrator_short", src)
        self.assertIn("brain_reasoning_chip", src)
        stop_hover = src[src.index("def _stop_hover"):src.index("def _reason_hover")]
        self.assertNotIn("_draw_composer", stop_hover)
        self.assertIn("itemconfigure", stop_hover)

    def test_config_has_new_keys_with_safe_defaults(self):
        import config_loader as cl
        for key in ("claude_reasoning", "codex_reasoning", "gemini_reasoning", "openrouter_reasoning"):
            self.assertIn(key, cl.DEFAULTS)
            self.assertEqual(cl.DEFAULTS[key], "")

    def test_home_pick_callbacks_save_the_provider_specific_values(self):
        try:
            import app_shell
        except Exception as exc:
            self.skipTest(f"app_shell needs the GUI dependencies: {exc}")
        d=object.__new__(app_shell.Dashboard);d._lang="en";d.data={"claude_reasoning":"high"};d._refresh_heavy=lambda **_:None
        model_choices=[("","brain_model_default","Default"),("gpt-6.2-sol",None,"GPT-6.2 Sol")]
        efforts=[("","brain_reasoning_default","Default"),("high","brain_reasoning_high","High")]
        with mock.patch.object(app_shell,"update_config",side_effect=lambda **kw:{**d.data,**kw}),mock.patch.object(brain_settings,"model_choices",return_value=model_choices),mock.patch.object(brain_settings,"reasoning_choices",return_value=efforts):
            app_shell.Dashboard._on_brain_model_pick(d,"codex","GPT-6.2 Sol")
            self.assertEqual(d.data["codex_model"],"gpt-6.2-sol")
            app_shell.Dashboard._on_brain_reasoning_pick(d,"codex","High")
            self.assertEqual(d.data["codex_reasoning"],"high")
            app_shell.Dashboard._save_brain_reasoning(d,"codex","ultra")
            self.assertEqual(d.data["codex_reasoning"],"high","unsupported choice must never be saved")

    def test_chat_who_shows_gemini_orchestrator_and_model(self):
        brain_console._LANG = "en"
        d = object.__new__(brain_console.BrainConsole)
        auto = brain_console.BrainConsole._composer_who(d, "gemini", {"gemini_model": ""})
        self.assertIn("Gemini CLI", auto)
        self.assertIn("orchestrator", auto.lower())
        specific = brain_console.BrainConsole._composer_who(d, "gemini", {"gemini_model": "gemini-2.5-pro"})
        self.assertIn("Gemini 2.5 Pro", specific)
        self.assertNotIn("orchestrator", specific.lower())

    def test_chat_reasoning_choice_updates_only_the_selected_idle_session(self):
        import config_loader as cl
        d=object.__new__(brain_console.BrainConsole);d._close_reason_menu=lambda:None;d._refresh=lambda:None;d._flash=lambda _text:None;d._cfg_cache=(0,{})
        d._brain_config=lambda:{"openrouter_model":"m/x"}
        job=SimpleNamespace(meta={"requested_model":"m/x","reasoning_requested":"low"},active=False,kind="openrouter")
        d._job=lambda:job
        choices=[("","brain_reasoning_default","Default"),("high","brain_reasoning_high","High")]
        with mock.patch.object(cl,"update_config") as upd,mock.patch.object(brain_settings,"reasoning_choices",return_value=choices):
            brain_console.BrainConsole._set_reasoning(d,"openrouter","high")
            self.assertEqual(job.meta["next_reasoning"],"high")
            job.active=True
            brain_console.BrainConsole._set_reasoning(d,"openrouter","")
            self.assertEqual(job.meta["next_reasoning"],"high")
        upd.assert_not_called()


if __name__ == "__main__":
    unittest.main()
