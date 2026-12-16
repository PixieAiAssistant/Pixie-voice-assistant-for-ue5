"""Tests for the update banner, the Pro guard on ue_spawn_actor, the level guard of ue_bp_create
and safe boolean parsing (BUG-2, BUG-5, BUG-6 of the 1.3.5 audit)."""

import _boot  # noqa: F401

import json
import unittest
from pathlib import Path
from unittest import mock

import licensing
import localization as loc
import resource_locks as rl
import ue_bp_templates
import ue_blueprint_tools as bpt
import ue_input_tools
import ue_material_tools
import ue_tools
import ue_versions as uv
import updates

LANGS = ("en", "ru", "uk", "es", "zh", "hi", "fr", "de")
UPDATE_KEYS = (
    "update_title_app", "update_title_plugin", "update_title_both",
    "update_desc_app", "update_desc_plugin", "update_desc_both",
    "update_app_btn", "update_plugin_btn", "update_app_opened",
    "update_status_locked", "update_status_failed",
    "update_now_btn", "update_page_btn", "update_cancel_btn", "update_progress", "update_progress_unknown",
    "update_installing", "update_download_failed", "update_start_failed",
)


def write_plugin(folder: Path, version: str, dll: bytes = b"dll", engine: str = "5.8.0"):
    (folder / "Binaries" / "Win64").mkdir(parents=True, exist_ok=True)
    (folder / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll").write_bytes(dll)
    (folder / "PixieBridge.uplugin").write_text(
        json.dumps({"VersionName": version, "EngineVersion": engine}), encoding="utf-8")


def make_project(root: Path, engine: str = "5.8") -> Path:
    proj = root / "MyProject"
    proj.mkdir(parents=True)
    (proj / "MyProject.uproject").write_text(json.dumps({"EngineAssociation": engine}), encoding="utf-8")
    return proj


def release(tag: str, url: str = "https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/tag/x"):
    return lambda *a, **k: {"tag_name": tag, "html_url": url}


class UpdateCheckFixtures(unittest.TestCase):
    """A temp ue_versions dir with a packaged PixieBridge 1.2.0."""

    def setUp(self):
        self.root = _boot.tmpdir("upd")
        self.versions = self.root / "versions"
        self.versions.mkdir()
        (self.versions / "5.8").mkdir()
        (self.versions / "5.8" / "cheatsheet.md").write_text("x", encoding="utf-8")
        write_plugin(self.versions / "5.8" / "plugin" / "PixieBridge", "1.2.0", b"new-dll")
        self._p = mock.patch.object(uv, "VERSIONS_DIR", self.versions)
        self._p.start()

    def tearDown(self):
        self._p.stop()

    def cfg(self, project: Path | None, **extra) -> dict:
        data = {"ue_project_path": str(project) if project else "", "ue_version": "5.8"}
        data.update(extra)
        return data


class UpdateBannerTest(UpdateCheckFixtures):
    def test_app_update_shows_banner(self):
        proj = make_project(self.root / "a")
        self.assertEqual(uv.ensure_plugin(proj, "5.8").code, "installed_now")
        info = updates.collect_update_info(self.cfg(proj), "1.3.5", fetch=release("v1.3.6"))
        self.assertEqual(info.kind, "app")
        self.assertTrue(info.has_update)
        self.assertEqual(info.app_latest, "1.3.6")
        self.assertEqual(info.plugin_latest, "")
        view = updates.banner_view(info, "en", "1.3.5")
        self.assertEqual(view["buttons"], ["app"])
        self.assertIn("1.3.6", view["desc"])
        self.assertIn("1.3.5", view["desc"])
        self.assertIn("releases/tag/x", view["app_url"])

    def test_plugin_update_alone_shows_banner(self):
        proj = make_project(self.root / "b")
        write_plugin(proj / "Plugins" / "PixieBridge", "1.1.0", b"old-dll")
        info = updates.collect_update_info(self.cfg(proj), "1.3.5", fetch=release("v1.3.5"))
        self.assertEqual(info.kind, "plugin")
        self.assertTrue(info.plugin_outdated)
        self.assertEqual((info.app_latest, info.plugin_latest), ("", "1.2.0"))
        self.assertEqual(info.plugin_installed, "1.1.0")
        self.assertEqual(info.plugin_project, "MyProject")
        view = updates.banner_view(info, "en", "1.3.5")
        self.assertEqual(view["buttons"], ["plugin"])
        self.assertIn("1.2.0", view["desc"])
        self.assertIn("MyProject", view["desc"])

    def test_no_banner_when_everything_is_current(self):
        proj = make_project(self.root / "c")
        self.assertEqual(uv.ensure_plugin(proj, "5.8").code, "installed_now")
        info = updates.collect_update_info(self.cfg(proj), "1.3.5", fetch=release("v1.3.5"))
        self.assertEqual(info.kind, "none")
        self.assertFalse(info.has_update)
        self.assertIsNone(updates.banner_view(info, "en", "1.3.5"))

    def test_older_release_is_not_an_update(self):
        proj = make_project(self.root / "d")
        uv.ensure_plugin(proj, "5.8")
        info = updates.collect_update_info(self.cfg(proj), "1.3.5", fetch=release("v1.3.4"))
        self.assertEqual(info.kind, "none")

    def test_both_updates_show_one_banner_with_two_buttons(self):
        proj = make_project(self.root / "e")
        write_plugin(proj / "Plugins" / "PixieBridge", "1.1.0", b"old-dll")
        info = updates.collect_update_info(self.cfg(proj), "1.3.5", fetch=release("v1.4.0"))
        self.assertEqual(info.kind, "both")
        view = updates.banner_view(info, "en", "1.3.5")
        self.assertEqual(view["buttons"], ["app", "plugin"])
        self.assertIn("1.4.0", view["desc"])
        self.assertIn("1.2.0", view["desc"])

    def test_network_error_is_silent(self):
        proj = make_project(self.root / "f")
        uv.ensure_plugin(proj, "5.8")

        def boom(*a, **k):
            raise OSError("offline")

        info = updates.collect_update_info(self.cfg(proj), "1.3.5", fetch=boom)
        self.assertEqual(info.kind, "none")
        self.assertIsNone(updates.banner_view(info, "en", "1.3.5"))

    def test_cached_app_check_skips_the_network(self):
        proj = make_project(self.root / "g")
        uv.ensure_plugin(proj, "5.8")

        def boom(*a, **k):
            raise AssertionError("GitHub must not be asked again")

        info = updates.collect_update_info(self.cfg(proj), "1.3.5", fetch=boom, app=("1.4.0", "u"))
        self.assertEqual((info.kind, info.app_latest, info.app_url), ("app", "1.4.0", "u"))


    def test_same_version_with_a_new_build_is_an_update(self):
        proj = make_project(self.root / "h")
        write_plugin(proj / "Plugins" / "PixieBridge", "1.2.0", b"old-dll")
        self.assertEqual(uv.plugin_state(proj, "5.8").code, "outdated")
        info = updates.collect_update_info(self.cfg(proj), "1.3.5", fetch=release("v1.3.5"))
        self.assertEqual(info.kind, "plugin")
        self.assertEqual(info.plugin_latest, "1.2.0")

    def test_newer_installed_plugin_is_not_downgraded(self):
        proj = make_project(self.root / "i")
        write_plugin(proj / "Plugins" / "PixieBridge", "1.3.0", b"future-dll")
        self.assertEqual(uv.plugin_state(proj, "5.8").code, "installed")
        info = updates.collect_update_info(self.cfg(proj), "1.3.5", fetch=release("v1.3.5"))
        self.assertEqual(info.kind, "none")

    def test_engine_mismatch_is_not_a_plugin_update(self):
        proj = make_project(self.root / "j", engine="5.6")
        write_plugin(proj / "Plugins" / "PixieBridge", "1.1.0", b"old-dll")
        info = updates.collect_update_info(self.cfg(proj), "1.3.5", fetch=release("v1.3.5"))
        self.assertEqual(info.kind, "none")
        self.assertFalse(info.plugin_outdated)

    def test_no_ue_project_type_has_no_plugin_banner(self):
        proj = make_project(self.root / "k")
        write_plugin(proj / "Plugins" / "PixieBridge", "1.1.0", b"old-dll")
        info = updates.collect_update_info(self.cfg(proj, project_type="no_ue"), "1.3.5",
                                           fetch=release("v1.3.5"))
        self.assertEqual(info.kind, "none")

    def test_version_helpers(self):
        self.assertEqual(updates.parse_version("v1.3.6"), (1, 3, 6))
        self.assertEqual(updates.parse_version("Release 1.4.0"), (1, 4, 0))
        self.assertEqual(updates.parse_version("nightly"), (0,))
        self.assertTrue(updates.is_newer("1.3.10", "1.3.9"))
        self.assertTrue(updates.is_newer("v1.4", "1.3.9"))
        self.assertFalse(updates.is_newer("1.3.5", "1.3.5"))
        version, url = updates.fetch_latest_release(fetch=release("Release v1.507"))
        self.assertEqual(version, "1.507")
        self.assertIn("releases/tag/x", url)
        self.assertEqual(updates.fetch_latest_release(fetch=lambda *a: {"tag_name": "v1.5.0"})[1],
                         updates.RELEASES_PAGE)
        self.assertEqual(updates.fetch_latest_release(fetch=lambda *a: {"name": "no version"}), ("", ""))
        self.assertEqual(updates.check_app_update("", release("v9.9.9")), ("", ""))

    def test_banner_view_returns_none_for_no_update(self):
        self.assertIsNone(updates.banner_view(updates.UpdateInfo(), "ru", "1.3.5"))

    def test_api_rate_limit_falls_back_to_the_releases_page(self):
        """A 403 from api.github.com (60 anonymous requests per hour per IP) must not hide the banner."""
        proj = make_project(self.root / "l")
        self.assertEqual(uv.ensure_plugin(proj, "5.8").code, "installed_now")
        tag_url = f"https://github.com/{updates.GITHUB_REPO}/releases/tag/v1.3.6"

        def api_limited(*a, **k):
            raise OSError("HTTP Error 403: rate limit exceeded")

        def web_tag(url, timeout=updates.CHECK_TIMEOUT):
            return tag_url

        self.assertEqual(updates.fetch_latest_release(fetch=api_limited, web_fetch=web_tag), ("1.3.6", tag_url))
        info = updates.collect_update_info(self.cfg(proj), "1.3.5", fetch=api_limited, web_fetch=web_tag)
        self.assertEqual((info.kind, info.app_latest, info.app_url), ("app", "1.3.6", tag_url))
        self.assertEqual(updates.check_app_update("1.3.5", api_limited, web_tag), ("1.3.6", tag_url))
        self.assertEqual(updates.check_app_update("1.3.6", api_limited, web_tag), ("", ""))
        self.assertEqual(updates.fetch_latest_release(fetch=lambda *a: {"name": "no version"},
                                                      web_fetch=web_tag), ("1.3.6", tag_url))

    def test_web_fallback_rejects_anything_that_is_not_a_version_tag(self):
        self.assertEqual(updates._web_latest_release(get_url=lambda *a: f"https://github.com/{updates.GITHUB_REPO}/releases"), ("", ""))
        self.assertEqual(updates._web_latest_release(get_url=lambda *a: ""), ("", ""))
        self.assertEqual(updates._web_latest_release(get_url=lambda *a: "https://github.com/x/y/releases/tag/nightly"), ("", ""))

        def offline(*a, **k):
            raise OSError("offline")

        self.assertEqual(updates._web_latest_release(get_url=offline), ("", ""))

    def test_redirect_target_comes_from_the_location_header(self):
        import io
        import urllib.error
        import urllib.request

        def opener(code, location=""):
            class FakeOpener:
                def open(self, request, timeout=0):
                    raise urllib.error.HTTPError(request.full_url, code, "moved",
                                                 {"Location": location}, io.BytesIO(b""))

            return FakeOpener()

        target = f"https://github.com/{updates.GITHUB_REPO}/releases/tag/v1.3.6"
        with mock.patch.object(urllib.request, "build_opener", lambda *a, **k: opener(302, target)):
            self.assertEqual(updates._http_redirect_target(updates.RELEASES_PAGE), target)
        with mock.patch.object(urllib.request, "build_opener", lambda *a, **k: opener(302, "/releases/tag/v1.3.7")):
            self.assertEqual(updates._http_redirect_target(updates.RELEASES_PAGE), "https://github.com/releases/tag/v1.3.7")
        with mock.patch.object(urllib.request, "build_opener", lambda *a, **k: opener(403)):
            with self.assertRaises(urllib.error.HTTPError):
                updates._http_redirect_target(updates.RELEASES_PAGE)

    def test_injected_api_stub_never_touches_the_network(self):
        # No web_fetch given and fetch injected (tests): the github.com fallback must stay unused.
        self.assertEqual(updates.fetch_latest_release(fetch=lambda *a: {"name": "no version"}), ("", ""))
        self.assertEqual(updates.check_app_update("1.3.5", fetch=lambda *a: {}), ("", ""))


class UpdateLocalizationTest(unittest.TestCase):
    def test_all_keys_exist_in_all_languages(self):
        for lang in LANGS:
            table = loc.UI_LOCALIZATION.get(lang, {})
            for key in UPDATE_KEYS:
                self.assertIn(key, table, f"{lang}: missing {key}")
                self.assertTrue(str(table[key]).strip(), f"{lang}: empty {key}")
                self.assertNotEqual(loc._(key, lang), key, f"{lang}: {key} is not translated")

    def test_placeholders_are_filled(self):
        for lang in LANGS:
            app = loc._("update_desc_app", lang, version="9.9.9", current="1.3.5")
            self.assertIn("9.9.9", app, lang)
            self.assertIn("1.3.5", app, lang)
            self.assertNotIn("{", app, lang)
            plugin = loc._("update_desc_plugin", lang, version="1.2.0", project="MyProject")
            self.assertIn("1.2.0", plugin, lang)
            self.assertIn("MyProject", plugin, lang)
            self.assertNotIn("{", plugin, lang)
            both = loc._("update_desc_both", lang, version="9.9.9", plugin="1.2.0")
            self.assertIn("9.9.9", both, lang)
            self.assertIn("1.2.0", both, lang)
            self.assertNotIn("{", both, lang)

    def test_banner_view_is_localised(self):
        info = updates.UpdateInfo(app_latest="9.9.9", app_url="", plugin_latest="1.2.0", plugin_project="MyProject")
        for lang in LANGS:
            view = updates.banner_view(info, lang, "1.3.5")
            for field in ("title", "desc"):
                self.assertNotIn(view[field], UPDATE_KEYS, f"{lang}: {field} is a raw key")
                self.assertNotIn("{", view[field], f"{lang}: {field} has an unfilled placeholder")
            self.assertIn("9.9.9", view["desc"], lang)
            self.assertIn("1.2.0", view["desc"], lang)
            self.assertEqual(view["buttons"], ["app", "plugin"])


PRO_MODULES = (ue_tools, bpt, ue_material_tools, ue_input_tools, ue_bp_templates)


class ProGuardTest(unittest.TestCase):
    def test_spawn_actor_requires_pro(self):
        with mock.patch.object(licensing, "is_pro_active", return_value=False), \
                mock.patch.object(ue_tools, "_run") as run:
            for kwargs in ({}, {"relative_to": "selection", "placement": "left"}):
                res = ue_tools.ue_spawn_actor("cube", **kwargs)
                self.assertTrue(res.startswith("❌"), res)
                self.assertIn("Pixie Pro", res)
            run.assert_not_called()

    def test_spawn_actor_works_with_pro(self):
        with mock.patch.object(licensing, "is_pro_active", return_value=True), \
                mock.patch.object(ue_tools, "_run", return_value="✅ spawned") as run:
            res = ue_tools.ue_spawn_actor("cube", relative_to="selection", placement="left")
            self.assertEqual(res, "✅ spawned")
            self.assertEqual(run.call_args.kwargs["gap"], 10.0)

    def test_default_gap_is_not_protected(self):
        with mock.patch.object(licensing, "is_pro_active", return_value=False):
            self.assertEqual(ue_tools._default_gap("above", None), 0.0)
            self.assertEqual(ue_tools._default_gap("left", 5), 5.0)
            self.assertEqual(ue_tools._default_gap("below", None), 10.0)

    def test_every_public_ue_function_is_guarded(self):
        for module in PRO_MODULES:
            for name, value in vars(module).items():
                if not name.startswith("ue_") or not callable(value) or isinstance(value, type):
                    continue
                self.assertTrue(hasattr(value, "__wrapped__"),
                                f"{module.__name__}.{name} lost @licensing.requires_pro")

    def test_every_pro_tool_blocks_without_pro(self):
        bp_args = {"blueprint_path": "/Game/BP", "template": "list", "query": "x",
                   "ops": "[]", "action": "list"}
        mat_args = {"material_path": "/Game/M", "asset_path": "/Game/M", "query": "x",
                    "ops": "[]", "action": "list"}
        with mock.patch.object(licensing, "is_pro_active", return_value=False):
            calls = [
                lambda: ue_tools.ue_get_project_context(),
                lambda: ue_tools.ue_list_assets(),
                lambda: ue_tools.ue_find_assets("BP"),
                lambda: ue_tools.ue_list_actor_components("Cube"),
                lambda: ue_tools.ue_get_blueprint_info("/Game/BP"),
                lambda: ue_tools.ue_set_blueprint_property("/Game/BP", "X", "1"),
                lambda: ue_tools.ue_configure_camera("Cube"),
                lambda: ue_tools.ue_compile_blueprint("/Game/BP"),
                lambda: ue_tools.ue_open_asset("/Game/BP"),
                lambda: ue_tools.ue_run_console("stat fps"),
                lambda: ue_tools.ue_set_component_property("Cube", "X", "1"),
                lambda: ue_tools.ue_inspect_properties("Cube", "X"),
                lambda: ue_tools.ue_load_level("/Game/Maps/A"),
                lambda: ue_tools.ue_teleport_actor("Cube"),
                lambda: ue_tools.ue_spawn_actor("cube"),
                lambda: ue_tools.ue_delete_actor("Cube"),
                lambda: ue_tools.ue_duplicate_actor("Cube"),
                lambda: ue_tools.ue_save_level(),
                lambda: ue_tools.ue_play_in_editor(),
                lambda: ue_tools.ue_stop_play_in_editor(),
                lambda: ue_tools.ue_set_actor_label("Cube", "Box"),
                lambda: ue_tools.ue_attach_actor("A", "B"),
                lambda: ue_tools.ue_add_brush("box"),
                lambda: ue_input_tools.ue_input({"action": "create_action", "asset_path": "/Game/IA"}),
                lambda: ue_bp_templates.ue_bp_template({"template": "list"}),
            ]
            calls += [lambda fn=fn: fn(bp_args) for fn in bpt.HANDLERS.values()]
            calls += [lambda fn=fn: fn(mat_args) for fn in ue_material_tools.HANDLERS.values()]
            for call in calls:
                res = str(call())
                self.assertTrue(res.startswith("❌"), res)
                self.assertIn("Pixie Pro", res)


class BpCreateLevelGuardTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(bpt, "_run", return_value="✅ created")
        self._run = patcher.start()
        self.addCleanup(patcher.stop)

    def test_level_paths_are_refused(self):
        blocked = [
            {"asset_path": "/Game/Levels/Lvl_Arena"},
            {"asset_path": "/Game/Levels/Arena"},
            {"asset_path": "/Game/Maps/BP_Spawner"},
            {"asset_path": "/Game/FirstPerson/Maps/Lvl_NewArena"},
            {"asset_path": "/Game/Combat/Level_01"},
            {"asset_path": "/Game/Combat/Map_Start"},
            {"asset_path": "/Game/Combat/Arena.umap"},
            {"asset_path": "/Game/Blueprints/Arena.UMAP"},
            {"asset_path": "/Game/Blueprints/BP_Arena", "parent_class": "World"},
            {"asset_path": "/Game/Blueprints/BP_Arena", "parent_class": "Level"},
            {"asset_path": "/Game/Blueprints/BP_Arena", "parent_class": "WorldSettings"},
        ]
        for args in blocked:
            res = bpt.ue_bp_create(args)
            self.assertTrue(res.startswith("❌"), f"{args}: {res}")
            self.assertIn("ue_load_level", res, args)
            self.assertIn("create=true", res, args)
        self._run.assert_not_called()

    def test_blueprint_paths_still_create(self):
        allowed = [
            {"asset_path": "/Game/Blueprints/BP_Door"},
            {"asset_path": "/Game/ThirdPerson/Blueprints/BP_ThirdPersonCharacter"},
            {"asset_path": "/Game/Blueprints/BP_MapController"},
            {"asset_path": "/Game/Blueprints/BP_LevelLoader"},
            {"asset_path": "/Game/Blueprints/BP_Arena", "parent_class": "Pawn"},
        ]
        for args in allowed:
            res = bpt.ue_bp_create(args)
            self.assertEqual(res, "✅ created", f"{args}: {res}")
        self.assertEqual(self._run.call_count, len(allowed))

    def test_open_editor_flag_is_parsed_safely(self):
        bpt.ue_bp_create({"asset_path": "/Game/Blueprints/BP_Door", "open_editor": "false"})
        self.assertIs(self._run.call_args.kwargs["open_editor"], False)
        bpt.ue_bp_create({"asset_path": "/Game/Blueprints/BP_Door", "open_editor": "true"})
        self.assertIs(self._run.call_args.kwargs["open_editor"], True)


class SafeBoolParsingTest(unittest.TestCase):
    def test_truthy(self):
        for value in (True, 1, "1", "true", "TRUE", " true ", "yes", "on", "да"):
            self.assertTrue(rl.truthy(value), repr(value))
        for value in (False, 0, None, "", "0", "false", "False", "no", "off", "нет", "maybe"):
            self.assertFalse(rl.truthy(value), repr(value))

    def test_bp_flag(self):
        self.assertIs(bpt._flag({"atomic": "false"}, "atomic"), False)
        self.assertIs(bpt._flag({"atomic": "0"}, "atomic"), False)
        self.assertIs(bpt._flag({"atomic": False}, "atomic"), False)
        self.assertIs(bpt._flag({"atomic": "true"}, "atomic"), True)
        self.assertIs(bpt._flag({"atomic": True}, "atomic"), True)
        self.assertIsNone(bpt._flag({"atomic": None}, "atomic"))
        self.assertIsNone(bpt._flag({"atomic": ""}, "atomic"))
        self.assertIsNone(bpt._flag({}, "atomic"))

    def test_tool_boolean_arguments(self):
        with mock.patch.object(licensing, "is_pro_active", return_value=True), \
                mock.patch.object(ue_tools, "_run", return_value="✅ ok") as run:
            ue_tools.ue_load_level("/Game/Maps/A", create="false")
            self.assertIs(run.call_args.kwargs["create"], False)
            ue_tools.ue_load_level("/Game/Maps/A", create="true")
            self.assertIs(run.call_args.kwargs["create"], True)
            ue_tools.ue_load_level("/Game/Maps/A", create="0")
            self.assertIs(run.call_args.kwargs["create"], False)
            ue_tools.ue_load_level("/Game/Maps/A", create=None)
            self.assertIs(run.call_args.kwargs["create"], False)
            ue_tools.ue_save_level(save_all="false")
            self.assertIs(run.call_args.kwargs["save_all"], False)
            ue_tools.ue_save_level(save_all="1")
            self.assertIs(run.call_args.kwargs["save_all"], True)
            ue_tools.ue_save_level(save_all=None)
            self.assertIs(run.call_args.kwargs["save_all"], False)
            ue_tools.ue_list_assets(recursive="false")
            self.assertIs(run.call_args.kwargs["recursive"], False)
            ue_tools.ue_list_assets()
            self.assertIs(run.call_args.kwargs["recursive"], True)


class _FakeResponse:
    def __init__(self, data: bytes, length=None):
        import io
        self._buf = io.BytesIO(data)
        self.headers = {"Content-Length": str(len(data) if length is None else length)}

    def read(self, n=-1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class OneClickUpdateTest(unittest.TestCase):
    """The banner's "Update now": download with progress, keep the user's files, silent install."""

    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp(prefix="pixie_upd_", dir=str(_boot.TMP_ROOT)))
        self.exe = b"MZ" + b"\0" * (updates.MIN_INSTALLER_BYTES + 10)

    def test_download_reports_progress_and_falls_back(self):
        calls, progress = [], []

        def opener(url):
            calls.append(url)
            if "/download/v9.9.9/" in url:
                raise OSError("404")
            return _FakeResponse(self.exe)

        dest = self.tmp / "PixieSetup.exe"
        path = updates.download_file(updates.installer_urls("9.9.9"), dest,
                                     lambda d, t: progress.append((d, t)), opener=opener)
        self.assertEqual(path, dest)
        self.assertEqual(dest.read_bytes(), self.exe)
        self.assertEqual(calls[-1], updates.LATEST_INSTALLER_URL)
        self.assertEqual(progress[-1], (len(self.exe), len(self.exe)))
        self.assertFalse((self.tmp / "PixieSetup.exe.part").exists())

    def test_download_rejects_html_and_truncated_files(self):
        dest = self.tmp / "bad.exe"
        with self.assertRaises(OSError):
            updates.download_file(["u"], dest, opener=lambda u: _FakeResponse(b"<html>" * 300000))
        with self.assertRaises(OSError):
            updates.download_file(["u"], dest, opener=lambda u: _FakeResponse(self.exe, length=len(self.exe) * 2))
        self.assertFalse(dest.exists())

    def test_download_can_be_cancelled(self):
        import threading
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(updates.DownloadCancelled):
            updates.download_file(["u"], self.tmp / "c.exe", cancel=cancel,
                                  opener=lambda u: _FakeResponse(self.exe))

    def test_backup_restores_only_missing_files_once(self):
        app, backup = self.tmp / "app", self.tmp / "backup"
        app.mkdir()
        (app / "config.json").write_text('{"api_key": "k"}', encoding="utf-8")
        (app / "pixie_license_state.json").write_text("{}", encoding="utf-8")
        copied = updates.backup_user_data(app, backup, "1.3.6", "1.3.7")
        self.assertEqual(set(copied), {"config.json", "pixie_license_state.json"})
        (app / "config.json").unlink()
        (app / "pixie_license_state.json").write_text('{"new": 1}', encoding="utf-8")
        restored = updates.restore_user_data(app, backup)
        self.assertEqual(restored, ["config.json"])
        self.assertIn("api_key", (app / "config.json").read_text(encoding="utf-8"))
        self.assertIn("new", (app / "pixie_license_state.json").read_text(encoding="utf-8"), "never overwritten")
        self.assertFalse(backup.exists(), "the backup is used once")

    def test_old_backup_is_dropped_unused(self):
        app, backup = self.tmp / "app2", self.tmp / "backup2"
        app.mkdir()
        (app / "config.json").write_text("{}", encoding="utf-8")
        updates.backup_user_data(app, backup)
        (app / "config.json").unlink()
        import time
        restored = updates.restore_user_data(app, backup, now=time.time() + updates.BACKUP_MAX_AGE_SEC + 60)
        self.assertEqual(restored, [])
        self.assertFalse((app / "config.json").exists())
        self.assertFalse(backup.exists())

    def test_installer_runs_silently_over_the_same_folder(self):
        cmd = updates.installer_command("C:\\t\\PixieSetup.exe", "C:\\Users\\u\\Pixie")
        for flag in ("/SILENT", "/RELAUNCH", "/SUPPRESSMSGBOXES", "/DIR=C:\\Users\\u\\Pixie"):
            self.assertIn(flag, cmd)
        iss = (Path(__file__).resolve().parents[2] / "installer" / "installer.iss").read_text(encoding="utf-8")
        self.assertIn("Check: IsRelaunch", iss)
        self.assertIn("config.json is NOT copied", iss, "the installer must never ship over the user's config")

    def test_progress_text_is_filled(self):
        for lang in LANGS:
            text = loc._("update_progress", lang, version="9.9.9", done="1.0", total="80.0", percent=1)
            self.assertNotIn("{", text, lang)
            self.assertIn("80.0", text, lang)
            claude = loc._("claude_setup_step1_progress", lang, done="10.0", total="302.3", percent=3)
            self.assertNotIn("{", claude, lang)
            self.assertIn("302.3", claude, lang)


if __name__ == "__main__":
    unittest.main()




