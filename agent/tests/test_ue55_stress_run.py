"""Regression tests for the UE 5.5 stress run of Pixie 1.8.5 (REPORT_pixie_ue55_stress_1.8.5) and for what the
analysis of its defects reproduced live on UE 5.8 (ue_plugin/Tests: pixie_live_tests.py, tests ue55_*).

Covered here (host side): close_opened closing windows Pixie only focused (E3.7), web versions of installed programs
opened in the browser, Start-menu programs lost when Get-StartApps fails, browser-installed web apps, misheard
folder names with the real folder on the Desktop (E2.1), the fall-damage template's fixed amount and update of
already applied logic (B3.3/B3.5), undo after a command that changed nothing (B2.7), undo after a deleted asset
(D1.6/D2.3) and component lists without duplicates (B2.1).
"""

import _boot  # noqa: F401

import json
import os
import tempfile
import unittest
from unittest import mock

import action_journal
import ue_blueprint_tools as bt
import ue_bp_templates as T
import ue_undo
import win_apps


class CloseOpenedKeepsFocusedWindowsTest(unittest.TestCase):
    def setUp(self):
        win_apps._recent_windows.clear()
        win_apps._opened_docs.clear()
        win_apps._launchers_started.clear()
        win_apps._preexisting.clear()

    def tearDown(self):
        win_apps._preexisting.clear()
        win_apps._recent_windows.clear()
        win_apps._opened_docs.clear()

    def test_focused_unreal_is_not_closed(self):
        """E3.7: 'открой анрил' focused the running editor; 'закрой всё, что мы открывали' closed it."""
        with mock.patch.object(win_apps, "_unreal_window", return_value=(77, "MyProject55 - Unreal Editor")), \
                mock.patch.object(win_apps, "force_foreground", return_value=True):
            res = win_apps._open_unreal("Unreal")
        self.assertIn("already open", res)
        win_apps._recent_windows["calculator"] = (5.0, 21, "Калькулятор")
        with mock.patch.object(win_apps, "_window_alive", return_value=True), \
                mock.patch.object(win_apps, "window_pid", return_value=5), \
                mock.patch.object(win_apps, "_exe", return_value="x.exe"), \
                mock.patch.object(win_apps, "_title", side_effect=lambda h: {21: "Калькулятор",
                                                                            77: "MyProject55 - Unreal Editor"}[h]), \
                mock.patch.object(win_apps, "close_windows", return_value="✅ Closed «Калькулятор»") as close:
            res = win_apps.close_opened()
        self.assertEqual(close.call_count, 1)
        self.assertEqual(close.call_args[0][0][0][0], 21)
        self.assertIn("Left open", res)
        self.assertIn("Unreal Editor", res)

    def test_reactivated_window_of_a_running_program_is_kept_but_a_new_one_is_closed(self):
        app = {"name": "Calculator", "target": "calc.exe"}
        for hwnd, existed in ((31, True), (32, False)):
            before = [(31, "Калькулятор")] if existed else []
            with mock.patch.object(win_apps, "top_windows", return_value=before), \
                    mock.patch.object(win_apps, "_launch"), \
                    mock.patch.object(win_apps, "_wait_window", return_value=(hwnd, "Калькулятор")), \
                    mock.patch.object(win_apps, "_is_shell_error", return_value=False), \
                    mock.patch.object(win_apps, "_exe_stem_of", return_value="calculatorapp"), \
                    mock.patch.object(win_apps, "force_foreground", return_value=True), \
                    mock.patch.object(win_apps.user32, "GetForegroundWindow", return_value=0):
                win_apps._start_and_wait(app, "калькулятор")
            self.assertEqual(hwnd in win_apps._preexisting, existed)

    def test_a_reused_notepad_window_is_preexisting_and_its_new_tab_is_remembered(self):
        """Notepad was already open: the window is the user's (close_opened leaves it), the TAB Pixie added is
        remembered, so close_opened can close that tab while it is the one on screen."""
        app = {"name": "Notepad", "target": "notepad.exe"}
        with mock.patch.object(win_apps, "top_windows", return_value=[(41, "doc — Блокнот")]), \
                mock.patch.object(win_apps, "_launch"), \
                mock.patch.object(win_apps, "_wait_window", return_value=(41, "Без имени — Блокнот")), \
                mock.patch.object(win_apps, "_is_shell_error", return_value=False), \
                mock.patch.object(win_apps, "_exe_stem_of", return_value="notepad"), \
                mock.patch.object(win_apps, "_ensure_fresh_notepad_tab", return_value="Без имени — Блокнот"), \
                mock.patch.object(win_apps, "force_foreground", return_value=True), \
                mock.patch.object(win_apps.user32, "GetForegroundWindow", return_value=0):
            win_apps._start_and_wait(app, "блокнот")
        self.assertIn(41, win_apps._preexisting)
        self.assertEqual(win_apps._opened_docs.get(41), "Без имени — Блокнот")


class WebVersionOfInstalledProgramTest(unittest.TestCase):
    APPS = [{"name": "Telegram Desktop", "target": r"C:\Users\u\AppData\Roaming\Telegram Desktop\Telegram.exe"},
            {"name": "Discord", "app_id": "com.squirrel.Discord.Discord"}]

    def test_web_telegram_start_page_opens_the_desktop_program(self):
        with mock.patch.object(win_apps, "installed_apps", return_value=self.APPS), \
                mock.patch.object(win_apps, "open_app", return_value="✅ Opened «Telegram Desktop»") as app, \
                mock.patch.object(win_apps.os, "startfile", create=True) as start:
            res = win_apps.open_url("https://web.telegram.org/a/")
        app.assert_called_once_with("Telegram Desktop")
        start.assert_not_called()
        self.assertIn("web_version=true", res)

    def test_explicit_web_version_opens_the_browser(self):
        with mock.patch.object(win_apps, "installed_apps", return_value=self.APPS), \
                mock.patch.object(win_apps, "open_app") as app, \
                mock.patch.object(win_apps.os, "startfile", create=True) as start:
            res = win_apps.open_url("https://web.telegram.org", web_version=True)
        app.assert_not_called()
        start.assert_called_once()
        self.assertTrue(res.startswith("✅ Opened in the default browser"), res)

    def test_a_specific_page_or_a_missing_program_stays_a_website(self):
        with mock.patch.object(win_apps, "installed_apps", return_value=self.APPS), \
                mock.patch.object(win_apps, "open_app") as app, \
                mock.patch.object(win_apps.os, "startfile", create=True) as start:
            win_apps.open_url("https://discord.com/channels/123/456")      # a channel link
            win_apps.open_url("https://open.spotify.com")                   # Spotify is not installed
            win_apps.open_url("https://www.youtube.com/results?search_query=x")
        app.assert_not_called()
        self.assertEqual(start.call_count, 3)

    def test_discord_app_page_opens_discord(self):
        with mock.patch.object(win_apps, "installed_apps", return_value=self.APPS), \
                mock.patch.object(win_apps, "open_app", return_value="✅ Opened «Discord»") as app, \
                mock.patch.object(win_apps.os, "startfile", create=True):
            win_apps.open_url("discord.com/app")
        app.assert_called_once_with("Discord")


class InstalledAppsFallbackTest(unittest.TestCase):
    def test_start_menu_folders_are_read_when_get_startapps_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            progs = os.path.join(tmp, "Microsoft", "Windows", "Start Menu", "Programs", "Telegram Desktop")
            os.makedirs(progs)
            open(os.path.join(progs, "Telegram.lnk"), "w").close()
            env = {"ProgramData": tmp, "APPDATA": os.path.join(tmp, "none")}
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(win_apps.subprocess, "run", side_effect=OSError("powershell missing")), \
                    mock.patch.object(win_apps, "_shortcut_apps", return_value=[]), \
                    mock.patch.object(win_apps, "_registry_app_paths", return_value=[]), \
                    mock.patch.object(win_apps, "_steam_library_apps", return_value=[]), \
                    mock.patch.object(win_apps, "_epic_library_apps", return_value=[]):
                apps = win_apps.installed_apps(refresh=True)
            self.assertIn("Telegram", [a["name"] for a in apps])
            # a failed scan is retried soon, not kept for the whole cache period
            self.assertLess(win_apps._apps_cache["time"], win_apps.time.time() - win_apps._CACHE_TTL + 120)
        win_apps._apps_cache.update(time=0.0, apps=[])

    def test_browser_web_app_loses_to_the_desktop_program(self):
        apps = [win_apps._mark_browser_app({"name": "Spotify", "app_id": "Chrome._crx_" + "a" * 32}),
                win_apps._mark_browser_app({"name": "Spotify", "app_id": "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"})]
        self.assertTrue(apps[0].get("browser_app"))
        self.assertFalse(apps[1].get("browser_app"))
        best = win_apps.match_apps("спотифай", apps) or win_apps.match_apps("Spotify", apps)
        self.assertEqual(best[0][1]["app_id"], apps[1]["app_id"])


class MisheardFolderTest(unittest.TestCase):
    def test_looks_like_squeezed_names(self):
        self.assertTrue(win_apps._looks_like("piki test", "pixie_test"))
        self.assertTrue(win_apps._looks_like("test", "pixie_test"))
        self.assertFalse(win_apps._looks_like("заметки", "pixie_test"))

    def test_profile_hint_names_the_desktop_folder(self):
        """E2.1: «pixie_test» heard as «test»: the hint must point at Desktop\\pixie_test, not the profile root."""
        with tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(home, "Desktop", "pixie_test"))
            with mock.patch.object(win_apps.os.path, "expanduser",
                                   side_effect=lambda p: p.replace("~", home, 1) if p.startswith("~") else p), \
                    mock.patch.dict(os.environ, {"OneDrive": ""}):
                why = win_apps.new_profile_folder_reason("test/заметки", os.path.join(home, "test", "заметки"))
            self.assertIn(os.path.join(home, "Desktop", "pixie_test"), why)
            self.assertIn("ASK", why)


class FallDamageTemplateTest(unittest.TestCase):
    class Tools:
        PLUGIN_MISSING = "plugin missing"

        def __init__(self, variables=()):
            self.variables = [{"name": v} for v in variables]
            self.calls = []

        def ue_bp_describe(self, args):
            return "✅ UE5:\n" + json.dumps({"plugin_installed": True, "variables": self.variables, "components": []})

        def ue_bp_variables(self, args):
            self.calls.append(("var_" + args["action"], args.get("name"), args.get("default")))
            return "✅ ok"

        def ue_bp_components(self, args):
            self.calls.append(("comp", args))
            return "✅ ok"

        def ue_bp_graph_edit(self, args):
            self.calls.append(("graph", json.loads(args["ops"])))
            return "✅ UE5:\n{\"ok\": true}"

    BP = "/Game/ThirdPerson/Blueprints/BP_ThirdPersonCharacter"

    def test_flat_damage_is_a_real_connected_value(self):
        """B3.3: 'если падает больше двух метров, отнимай десять' was refused (no flat_damage)."""
        plan = T.fall_damage({"min_height_m": 2, "flat_damage": 10})
        self.assertEqual(plan.applied["flat_damage"], 10)
        self.assertEqual(plan.applied["damage_per_meter"], 0)
        self.assertIn("exactly 10 HP", plan.title)
        names = {v["name"]: v.get("default") for v in plan.variables}
        self.assertEqual(names["FallDamageFlat"], 10)
        links = [(op["from"], op["to"]) for op in plan.ops if op["op"] == "connect"]
        self.assertIn(("gflat.FallDamageFlat", "dmg.B"), links)
        self.assertIn(("dmg.ReturnValue", "left.B"), links)

    def test_alias_and_apply(self):
        tools = self.Tools(["Health"])
        res = T.ue_bp_template({"template": "fall_damage", "blueprint_path": self.BP,
                                "params": {"min_height_m": 2, "flat": 10}}, tools)
        self.assertTrue(res.startswith("✅"), res)
        self.assertIn("flat_damage=10", res)

    def test_second_apply_updates_the_existing_logic(self):
        """B3.5: 'не десять, а двадцать' must change the value the graph reads, without a second set of events."""
        tools = self.Tools(["Health", "FallStartZ", "MinFallHeight", "FallDamagePerMeter", "FallDamageFlat"])
        res = T.ue_bp_template({"template": "fall_damage", "blueprint_path": self.BP,
                                "params": {"flat_damage": 20}}, tools)
        self.assertTrue(res.startswith("✅"), res)
        self.assertIn("UPDATED", res)
        self.assertIn("exactly 20 HP", res)
        self.assertNotIn("graph", [c[0] for c in tools.calls])
        updates = {c[1]: c[2] for c in tools.calls if c[0] == "var_update"}
        self.assertEqual(updates, {"FallDamageFlat": 20.0, "FallDamagePerMeter": 0.0})   # min height is kept

    def test_old_graph_without_flat_refuses_honestly(self):
        tools = self.Tools(["Health", "FallStartZ", "MinFallHeight", "FallDamagePerMeter"])
        res = T.ue_bp_template({"template": "fall_damage", "blueprint_path": self.BP,
                                "params": {"flat_damage": 20}}, tools)
        self.assertTrue(res.startswith("❌"), res)
        self.assertIn("FallDamageFlat", res)
        self.assertEqual([c for c in tools.calls if c[0] != "describe"], [])


class UndoNoOpAndDeletedAssetTest(unittest.TestCase):
    def setUp(self):
        self.journal = action_journal.Journal()
        self._patch = mock.patch.object(ue_undo, "journal", self.journal)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()

    def _done(self, tool, args, result="✅ UE5: ok"):
        entry = self.journal.begin(tool, args)
        self.journal.finish(entry, result)
        return entry

    def test_command_that_changed_nothing(self):
        """B2.7: the last command's transaction was not kept by Unreal (no change); the top was Pixie's #1."""
        first = self._done("ue_bp_components", {"blueprint_path": "/Game/BP_SmartLamp", "action": "add"})
        self.journal.end_turn()
        self._done("ue_set_property", {"identifier": "BP_SmartLamp"})
        self.journal.end_turn()
        with mock.patch.object(ue_undo, "_run", return_value={"done": [], "top": first.title, "blocker": first.title,
                                                              "stepped_over_selection": []}):
            res = ue_undo.undo_last()
        self.assertTrue(res.startswith("✅"), res)
        self.assertNotIn("another edit", res)
        self.assertIn("changed nothing", res)
        self.assertEqual(first.state, "done")          # the earlier command stays

    def test_a_real_user_edit_still_blocks(self):
        self._done("ue_set_property", {"identifier": "Lamp"})
        self.journal.end_turn()
        with mock.patch.object(ue_undo, "_run", return_value={"done": [], "top": "Move Actors",
                                                              "blocker": "Move Actors", "stepped_over_selection": []}):
            res = ue_undo.undo_last()
        self.assertTrue(res.startswith("❌"), res)
        self.assertIn("Move Actors", res)

    def test_failed_own_steps_are_passed_as_skippable(self):
        self._done("ue_add_brush", {"label": "Cut"}, "❌ UE5: nothing to cut")
        self._done("ue_spawn_actor", {"label": "Cube"})
        self.journal.end_turn()
        with mock.patch.object(ue_undo, "_run", return_value={"done": ["x"], "top": "x"}) as run:
            ue_undo.undo_last()
        skippable = run.call_args.kwargs["selection_titles"]
        self.assertTrue(any(t.startswith("Pixie #1:") for t in skippable), skippable)

    def test_undo_refuses_to_bring_back_a_mapping_to_a_deleted_input_action(self):
        """D1.6: 'unmap Q + delete IA_Dash' then undo restored Q -> the deleted IA_Dash."""
        self._done("ue_input", {"action": "unmap_key", "action_path": "/Game/Input/Actions/IA_Dash"})
        self._done("ue_delete_asset", {"paths": "/Game/Input/Actions/IA_Dash"},
                   "✅ UE5:\n{\"deleted\": [\"/Game/Input/Actions/IA_Dash\"]}")
        self.journal.end_turn()
        with mock.patch.object(ue_undo, "_run") as run:
            res = ue_undo.undo_last()
        run.assert_not_called()
        self.assertTrue(res.startswith("❌"), res)
        self.assertIn("IA_Dash", res)
        self.assertIn("deleted", res)

    def test_undo_of_actors_with_a_deleted_material_warns(self):
        self._done("ue_delete_actor", {"identifier": "Cube"})
        self._done("ue_delete_asset", {"paths": "/Game/M_Red"}, "✅ UE5:\n{\"deleted\": [\"/Game/M_Red\"]}")
        self.journal.end_turn()
        group = self.journal.undo_group()
        with mock.patch.object(ue_undo, "_run", return_value={"done": [group[0].title], "top": group[0].title}):
            res = ue_undo.undo_last()
        self.assertTrue(res.startswith("✅"), res)
        self.assertIn("M_Red", res)
        self.assertIn("NOT restored", res)


class ComponentListDedupTest(unittest.TestCase):
    def test_components_now_without_duplicates(self):
        text = ('✅ UE5:\n{"ok": true, "added": "TriggerBox", "components_now": ["DefaultSceneRoot", "LampLight", '
                '"LampLight", "TriggerBox", "TriggerBox"]}')
        out = bt._dedupe_component_lists(text)
        data = json.loads(out[out.index("{"):])
        self.assertEqual(data["components_now"], ["DefaultSceneRoot", "LampLight", "TriggerBox"])


if __name__ == "__main__":
    unittest.main()
