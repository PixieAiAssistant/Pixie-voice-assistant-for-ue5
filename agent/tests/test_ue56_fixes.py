"""Regression tests for the UE 5.6 live stress run (Pixie 1.8.0, 136 scenarios): fixes found on 5.6.

Covers: the material 'disconnect' plan error names the real engine version (it said 5.7 on a 5.6 engine);
ue_list_assets no longer aborts when EditorAssetLibrary fails on a broken template asset (falls back to the asset
registry and reads the class without loading); manage_file gained rename/delete (the model copied a file and wrote
REMOVED_FILE into the old one to fake a rename); prompt rules from the model slips; ue_find_actors is declared with
name_part/label_part/class_part.
"""

import _boot  # noqa: F401

import json
import os
import re
import subprocess
import sys
import types
import unittest
from pathlib import Path

import ue_material_tools as mt
import ue_tools as ut

HELPER = Path(__file__).with_name("main_smoke_helper.py")


class Material56VersionMessageTest(unittest.TestCase):
    def _helpers(self, engine_version="5.6.1-44394996+++UE5+Release-5.6"):
        unreal = types.SimpleNamespace(
            MaterialEditingLibrary=types.SimpleNamespace(),
            MaterialProperty=types.SimpleNamespace(),
            SystemLibrary=types.SimpleNamespace(get_engine_version=lambda: engine_version),
        )
        ns = {"unreal": unreal, "re": re, "json": json}
        exec(mt._HELPERS, ns)
        return ns

    def test_message_uses_the_running_engine_version(self):
        self.assertNotIn("(5.7)", mt.EDIT_SCRIPT, "the disconnect refusal must not hardcode a version")
        self.assertIn("_mel_engine_mm()", mt.EDIT_SCRIPT)
        self.assertIn("cannot disconnect material links from Python", mt.EDIT_SCRIPT)
        self.assertIn("remove_node", mt.EDIT_SCRIPT)
        self.assertEqual(self._helpers()["_mel_engine_mm"](), "5.6")

    def test_engine_mm_falls_back_without_system_library(self):
        unreal = types.SimpleNamespace(MaterialEditingLibrary=types.SimpleNamespace(),
                                       MaterialProperty=types.SimpleNamespace())
        ns = {"unreal": unreal, "re": re, "json": json}
        exec(mt._HELPERS, ns)
        self.assertEqual(ns["_mel_engine_mm"](), "")


class ListAssetsFallbackTest(unittest.TestCase):
    def _run(self, list_error=False, registry=True, load_error=False):
        out = {}

        def _output(value):
            out["value"] = value

        class _Acp:
            def __init__(self, name):
                self.asset_name = name

        class _Data:
            def __init__(self, pkg, cls):
                self.package_name = pkg
                self.asset_class_path = _Acp(cls)

        class _Registry:
            def get_assets_by_path(self, root, deep):
                return [_Data("/Game/Mannequins/Anims/Death/MM_Death_Back_01", "AnimSequence"),
                        _Data("/Game/Blueprints/BP_Door", "Blueprint")]

            def get_assets_by_package_name(self, pkg, search):
                for d in self.get_assets_by_path("", True):
                    if str(d.package_name).split(".")[0] == pkg:
                        return [d]
                return []

        class _EAL:
            @staticmethod
            def list_assets(root, deep):
                if list_error:
                    raise RuntimeError("EditorAssetLibrary: /Game/Mannequins/Anims/Death/MM_Death_Back_01 : "
                                       "Invalid USkeleton supplied")
                return ["/Game/Blueprints/BP_Door.BP_Door"]

            @staticmethod
            def load_asset(path):
                if load_error:
                    raise RuntimeError("Unable to retrieve target USkeleton")
                return types.SimpleNamespace(get_class=lambda: types.SimpleNamespace(get_name=lambda: "Blueprint"))

        registry_ref = _Registry() if registry else None
        unreal = types.SimpleNamespace(
            EditorAssetLibrary=_EAL,
            AssetRegistryHelpers=types.SimpleNamespace(get_asset_registry=lambda: registry_ref),
        )
        ns = {"unreal": unreal, "json": json, "_output": _output,
              "_normalize_game_path": lambda p: p if str(p).startswith("/Game") else "/Game",
              "_pixie_in_pie": lambda: False,
              "folder_path": "/Game", "query": "", "class_filter": "", "recursive": True, "limit": 60}
        exec(ut.LIST_ASSETS_SCRIPT, ns)
        return out.get("value") or {}

    def test_registry_fallback_when_list_assets_raises(self):
        self.assertIn("_pixie_asset_paths(folder, recursive)", ut.LIST_ASSETS_SCRIPT)
        self.assertIn("get_assets_by_path", ut.LIST_ASSETS_SCRIPT,
                      "a failed list_assets falls back to the asset registry")
        self.assertNotIn("unreal.EditorAssetLibrary.list_assets(folder, recursive)", ut.LIST_ASSETS_SCRIPT,
                         "the listing goes through the safe helper")
        res = self._run(list_error=True)
        self.assertEqual(res.get("count"), 2, res)
        self.assertEqual(sorted(a["class"] for a in res["assets"]), ["AnimSequence", "Blueprint"])
        self.assertEqual(res.get("folder"), "/Game")

    def test_normal_listing_uses_the_registry_class(self):
        res = self._run(list_error=False)
        self.assertEqual(res.get("count"), 1, res)
        self.assertEqual(res["assets"][0]["class"], "Blueprint")

    def test_broken_asset_does_not_crash_without_registry(self):
        res = self._run(list_error=False, registry=False, load_error=True)
        self.assertEqual(res.get("count"), 1, "an asset with an unknown class is still listed")
        self.assertEqual(res["assets"][0]["class"], "")


class PromptAndManageFile56Test(unittest.TestCase):
    """main.py is imported in a helper process (it installs global hooks): see main_smoke_helper.py."""

    @classmethod
    def setUpClass(cls):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        env.pop("GEMINI_API_KEY", None)
        proc = subprocess.run([sys.executable, str(HELPER)], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=180, cwd=str(HELPER.parent), env=env)
        marker = "@@REPORT@@"
        if marker not in proc.stdout:
            raise AssertionError(f"no report from the helper:\n{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}")
        cls.report = json.loads(proc.stdout.split(marker, 1)[1].strip().splitlines()[0])

    def test_prompt_rules_from_the_56_run(self):
        rules = self.report.get("prompt_rules_56") or {}
        self.assertTrue(rules, "the helper reports the 5.6 prompt markers")
        for marker, present in rules.items():
            self.assertTrue(present, marker)

    def test_manage_file_rename_and_delete(self):
        info = self.report.get("manage_file_56") or {}
        self.assertTrue(info.get("rename_ok"), info)
        self.assertTrue(info.get("renamed"), "the new name exists")
        self.assertTrue(info.get("old_gone"), "the old name disappears")
        self.assertIn("Already exists", info.get("rename_existing", ""))
        self.assertTrue(info.get("kept_source"), "a failed rename leaves the source in place")
        self.assertIn("No such file", info.get("rename_missing", ""))
        self.assertTrue(info.get("delete_ok"), info)
        self.assertTrue(info.get("delete_dir_ok"), "delete removes a folder with its files")
        self.assertTrue(info.get("delete_missing", "").startswith("❌"))

    def test_declarations(self):
        self.assertIn("rename", self.report.get("manage_file_action_desc", ""))
        self.assertIn("delete", self.report.get("manage_file_action_desc", ""))
        self.assertIn("new_path", self.report.get("manage_file_new_path_desc", ""))
        self.assertTrue(self.report.get("find_actors_declared"), "ue_find_actors is declared to the model")
        self.assertEqual(self.report.get("find_actors_props"), ["class_part", "label_part", "name_part"])
        self.assertIn("ue_list_actors", self.report.get("find_actors_desc", ""),
                      "the description points out that query/class_filter belong to ue_list_actors")


if __name__ == "__main__":
    unittest.main()
