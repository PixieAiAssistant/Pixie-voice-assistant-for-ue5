import _boot

import json
import os
import shutil
import unittest
from pathlib import Path
from unittest import mock

import config_loader as cl
import ue_versions as uv


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.path = _boot.tmpdir("cfg") / "config.json"
        self._p = mock.patch.object(cl, "CONFIG_PATH", self.path)
        self._p.start()
        os.environ.pop("GEMINI_API_KEY", None)

    def tearDown(self):
        self._p.stop()

    def write(self, data):
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def stored(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def test_first_run_defaults(self):
        cfg = cl.load_config()
        self.assertEqual(cfg["live_model"], "gemini-live-1")
        self.assertTrue(cfg["claude_enabled"])
        self.assertEqual(cfg["claude_auth"], "subscription")
        self.assertTrue(self.path.exists())
        self.assertEqual(self.stored()["config_version"], cl.CONFIG_VERSION)

    def test_old_default_model_migrates(self):
        self.write({"live_model": "gemini-3.1-flash-live-preview"})
        self.assertEqual(cl.load_config()["live_model"], "gemini-live-1")
        self.assertEqual(self.stored()["config_version"], cl.CONFIG_VERSION)
        self.write({"live_model": "gemini-4-live", "config_version": 3})
        self.assertEqual(cl.load_config()["live_model"], "gemini-live-1", "the 1.8.2 default moves to live-1")

    def test_user_choice_kept(self):
        self.write({"live_model": "gemini-4-live", "live_model_user_set": True, "config_version": 3})
        self.assertEqual(cl.load_config()["live_model"], "gemini-4-live", "a hand-picked 4-live stays")
        self.write({"live_model": "gemini-3.8-live", "live_model_user_set": True, "config_version": 3})
        self.assertEqual(cl.load_config()["live_model"], "gemini-live-1", "a removed model is not kept")
        self.write({"live_model": "gemini-4-live", "config_version": 4})
        self.assertEqual(cl.load_config()["live_model"], "gemini-4-live", "migrates only once")

    def test_resolve_and_fallback(self):
        self.assertEqual(cl.LIVE_MODELS, ("gemini-live-1", "gemini-4-live"))
        self.assertEqual(cl.resolve_live_model("bogus"), "gemini-live-1")
        self.assertEqual(cl.resolve_live_model("gemini-3.8-live"), "gemini-live-1")
        self.assertEqual(cl.resolve_live_model(" gemini-4-live "), "gemini-4-live")
        self.assertEqual(cl.resolve_live_model("gemini-4-live  · предыдущая"), "gemini-4-live")
        self.assertEqual(cl.fallback_live_model("gemini-live-1", {"gemini-live-1"}), "gemini-4-live")
        self.assertIsNone(cl.fallback_live_model("x", set(cl.LIVE_MODELS)))

    def test_picker_marks_the_recommended_model(self):
        import localization
        self.assertEqual(localization.live_model_choice("gemini-live-1", "ru"),
                         "gemini-live-1  ★ рекомендуется · бесплатно")
        self.assertIn("предыдущая", localization.live_model_choice("gemini-4-live", "ru"))
        for lang in ("en", "ru", "uk", "es", "zh", "hi", "fr", "de"):
            label = localization.live_model_choice("gemini-live-1", lang)
            self.assertIn("★", label, lang)
            self.assertIn(localization._("live_model_free", lang), label, lang)   # the Gemini key costs nothing
            self.assertEqual(cl.resolve_live_model(label), "gemini-live-1", lang)
            self.assertIn("gemini-live-1", localization._("live_model_hint", lang), lang)

    def test_model_error_classification(self):
        yes = ["models/gemini-4-live is not found for API version v1alpha, or is not supported for bidiGenerateContent",
               "404 NOT_FOUND", "received 1008 (policy violation) model not found"]
        no = ["received 1007 User location is not supported for the API use.", "timed out during opening handshake",
              "429 RESOURCE_EXHAUSTED: quota exceeded for models/gemini-4-live", "API key not valid. models/x 404",
              "[Errno 11001] getaddrinfo failed", "1008 Location is not supported"]
        for text in yes:
            self.assertTrue(cl.is_model_unavailable_error(text), text)
        for text in no:
            self.assertFalse(cl.is_model_unavailable_error(text), text)

    @unittest.skipUnless(os.name == "nt", "DPAPI is Windows-only")
    def test_key_encrypted_at_rest(self):
        secret = "AIzaTEST_not_a_real_key_1234567890"
        cl.save_config({**cl.DEFAULTS, "gemini_api_key": secret})
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn(secret, raw, "the key must never be stored in plain text")
        self.assertEqual(self.stored()["gemini_api_key"], "")
        self.assertTrue(self.stored()["gemini_api_key_dpapi"])
        self.assertEqual(cl.load_config()["gemini_api_key"], secret)
        self.assertNotIn("gemini_api_key_dpapi", cl.load_config(), "the encrypted field is internal")

    @unittest.skipUnless(os.name == "nt", "DPAPI is Windows-only")
    def test_encryption_failure_never_writes_plaintext_or_overwrites_existing_key(self):
        old="old-test-key"
        new="new-test-key"
        cl.save_config({**cl.DEFAULTS,"gemini_api_key":old})
        before=self.path.read_bytes()
        with mock.patch.object(cl,"protect_secret",return_value=None):
            cl.update_config(gemini_api_key=new)
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(cl.load_config()["gemini_api_key"],old)
        self.assertNotIn(new,self.path.read_text(encoding="utf-8"))

    @unittest.skipUnless(os.name == "nt", "DPAPI is Windows-only")
    def test_legacy_plain_key_reencrypted(self):
        self.write({"gemini_api_key": "AIzaLEGACY_key\nsecond line", "config_version": 2})
        cfg = cl.load_config()
        self.assertEqual(cfg["gemini_api_key"], "AIzaLEGACY_key")
        self.assertNotIn("AIzaLEGACY", self.path.read_text(encoding="utf-8"))

    def test_undecryptable_token_kept(self):
        self.write({"gemini_api_key_dpapi": "bm90LWEtZHBhcGktYmxvYg==", "config_version": 2})
        cfg = cl.load_config()
        self.assertEqual(cfg["gemini_api_key"], "")
        cl.save_config(cfg)  # saving without a key must not destroy the token of another Windows user
        self.assertEqual(self.stored().get("gemini_api_key_dpapi"), "bm90LWEtZHBhcGktYmxvYg==")

    def test_env_key_wins(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": " env-key \n"}):
            self.assertEqual(cl.api_key({"gemini_api_key": "stored"}), "env-key")
        self.assertEqual(cl.api_key({"gemini_api_key": "stored"}), "stored")

    def test_broken_file_and_atomic_save(self):
        self.path.write_text("{not json", encoding="utf-8")
        cfg = cl.load_config()
        self.assertEqual(cfg["live_model"], "gemini-live-1")
        cl.update_config(language="ru")
        self.assertEqual(cl.load_config()["language"], "ru")
        self.assertFalse(self.path.with_name("config.json.tmp").exists())


def make_project(root: Path, engine="5.8", plugin_version=None, plugin_engine="5.8") -> Path:
    proj = root / "MyProject"
    proj.mkdir(parents=True)
    (proj / "MyProject.uproject").write_text(json.dumps({"EngineAssociation": engine}), encoding="utf-8")
    if plugin_version:
        pl = proj / "Plugins" / "PixieBridge"
        pl.mkdir(parents=True)
        (pl / "PixieBridge.uplugin").write_text(json.dumps({"VersionName": plugin_version, "EngineVersion": plugin_engine}),
                                                encoding="utf-8")
    return proj


def make_package(versions_dir: Path, version="5.8", plugin_version="1.1.0"):
    pkg = versions_dir / version / "plugin" / "PixieBridge"
    (pkg / "Binaries" / "Win64").mkdir(parents=True)
    (pkg / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll").write_bytes(b"dll")
    (pkg / "PixieBridge.uplugin").write_text(json.dumps({"VersionName": plugin_version, "EngineVersion": version + ".0"}),
                                             encoding="utf-8")
    (pkg / "Intermediate").mkdir()
    (versions_dir / version / "cheatsheet.md").write_text("x", encoding="utf-8")


class EnsurePluginTest(unittest.TestCase):
    def setUp(self):
        self.root = _boot.tmpdir("ue")
        self.versions = self.root / "versions"
        self.versions.mkdir()
        make_package(self.versions)
        self._p = mock.patch.object(uv, "VERSIONS_DIR", self.versions)
        self._p.start()

    def tearDown(self):
        self._p.stop()

    def test_no_project(self):
        self.assertEqual(uv.ensure_plugin("", "5.8").code, "no_project")
        self.assertEqual(uv.ensure_plugin(self.root / "nothing", "5.8").code, "no_project")

    def test_installs_then_up_to_date(self):
        proj = make_project(self.root)
        res = uv.ensure_plugin(proj, "5.8")
        self.assertEqual(res.code, "installed_now", res.detail)
        self.assertTrue(res.ok)
        target = proj / "Plugins" / "PixieBridge"
        self.assertTrue((target / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll").exists())
        self.assertFalse((target / "Intermediate").exists(), "build leftovers are not copied")
        self.assertFalse((proj / "Plugins" / "PixieBridge.pixie_new").exists())
        self.assertEqual(uv.ensure_plugin(proj / "MyProject.uproject", "5.8").code, "up_to_date")

    def test_outdated_updates(self):
        proj = make_project(self.root, plugin_version="1.0.0")
        self.assertEqual(uv.ensure_plugin(proj, "5.8").code, "installed_now")
        info = json.loads((proj / "Plugins" / "PixieBridge" / "PixieBridge.uplugin").read_text())
        self.assertEqual(info["VersionName"], "1.1.0")

    def test_version_mismatch_never_installs(self):
        proj = make_project(self.root, engine="5.6")
        calls = []
        res = uv.ensure_plugin(proj, "5.8", install=lambda *a: calls.append(a) or (True, "installed", ""))
        self.assertEqual((res.code, res.detail), ("version_mismatch", "5.6"))
        self.assertEqual(calls, [])

    def test_no_package_for_version(self):
        proj = make_project(self.root, engine="5.7")
        res = uv.ensure_plugin(proj, "5.7")
        self.assertEqual(res.code, "no_package")
        self.assertFalse(res.ok)

    def test_locked(self):
        proj = make_project(self.root, plugin_version="1.0.0")
        res = uv.ensure_plugin(proj, "5.8", install=lambda *a: (False, "locked", "WinError 32"))
        self.assertEqual(res.code, "locked")
        res = uv.ensure_plugin(proj, "5.8", install=lambda *a: (False, "weird", "?"))
        self.assertEqual(res.code, "error")

    def test_real_lock_keeps_old_plugin(self):
        """A running editor locks the DLL: the rename fails and the old plugin must stay intact."""
        proj = make_project(self.root, plugin_version="1.0.0")
        old_dll = proj / "Plugins" / "PixieBridge" / "Binaries"
        old_dll.mkdir(parents=True)
        (old_dll / "old.dll").write_bytes(b"old")
        real_rename = Path.rename

        def locked_rename(self_path, target):
            if self_path.name == "PixieBridge":
                raise PermissionError(32, "The process cannot access the file")
            return real_rename(self_path, target)

        with mock.patch.object(Path, "rename", locked_rename):
            res = uv.ensure_plugin(proj, "5.8")
        self.assertEqual(res.code, "locked")
        self.assertTrue((old_dll / "old.dll").exists())
        self.assertFalse((proj / "Plugins" / "PixieBridge.pixie_new").exists(), "staging cleaned up")

    def test_best_version(self):
        self.assertEqual(uv.best_version_for_project(make_project(self.root / "a")), "5.8")
        self.assertEqual(uv.best_version_for_project(make_project(self.root / "b", engine="5.6")), "")
        self.assertEqual(uv.best_version_for_project(None), "")

    def test_real_package_shape(self):
        """Every shipped PixieBridge package (5.0-5.9) has binaries and a .uplugin stamped for its engine."""
        for version in uv.available_versions():
            with self.subTest(version=version):
                real = Path(_boot.AGENT_DIR) / "ue_versions" / version / "plugin" / "PixieBridge"
                self.assertTrue((real / "PixieBridge.uplugin").exists(), real)
                self.assertTrue(any(p.is_file() for p in (real / "Binaries").rglob("*")), f"{version}: no binaries")
                stamp = json.loads((real / "PixieBridge.uplugin").read_text(encoding="utf-8-sig"))
                self.assertEqual(stamp.get("EngineVersion"), f"{version}.0")
                self.assertTrue(stamp.get("Installed"), f"{version}: Installed must be true")
                self.assertTrue((real / "Binaries" / "Win64" / "UnrealEditor.modules").is_file(),
                                f"{version}: UnrealEditor.modules is missing")
                with mock.patch.object(uv, "VERSIONS_DIR", Path(_boot.AGENT_DIR) / "ue_versions"):
                    self.assertEqual(uv.shipped_package(version), real,
                                     "the shipped build is what ensure_plugin installs")


if __name__ == "__main__":
    unittest.main()
