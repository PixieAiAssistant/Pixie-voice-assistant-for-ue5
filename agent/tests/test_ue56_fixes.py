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

