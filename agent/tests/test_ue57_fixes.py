"""Regression tests for the UE 5.7 live stress run (Pixie 1.7.7, 135 scenario turns): 5.7-specific fixes.

UE 5.7's MaterialEditingLibrary has no get_material_expressions / get_material_expression_output_names /
disconnect_material_property / disconnect_material_expressions / refresh_material_editor (all added in 5.8), which
made ue_material_edit and ue_material_read fail with AttributeError. The tools now feature-detect: they walk the
graph from the material outputs through the input links on 5.7, use the default output pin '' when output names
cannot be listed, refuse a disconnect op with a clear plan error on 5.7, warn that a new material is empty, and the
prompt forbids calling an empty material ready, refusing a wish just because an asset is missing, reporting a
geometry check without ue_get_actor_info, and leaving the first objects behind in "delete everything we added".
manage_file gained action=mkdir (write on a folder path used to create a 0-byte file).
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

HELPER = Path(__file__).with_name("main_smoke_helper.py")


class Material57HelpersTest(unittest.TestCase):
    def _namespace(self, mel, material_property):
        unreal = types.SimpleNamespace(MaterialEditingLibrary=mel, MaterialProperty=material_property)
        ns = {"unreal": unreal, "re": re, "json": json}
        exec(mt._HELPERS, ns)
        return ns

    def _prop(self, attrs):
        return types.SimpleNamespace(**{a: a for a in attrs})

    def test_helpers_are_used_instead_of_the_5_8_api(self):
        helpers = mt._HELPERS
        self.assertIn("def _mel_expressions(material):", helpers)
        self.assertIn("def _mel_output_names(expr):", helpers)
        self.assertIn("def _mel_can_disconnect():", helpers)
        self.assertNotIn("MEL.get_material_expressions(", helpers, "goes through the feature-detected walker")
        self.assertNotIn("MEL.get_material_expression_output_names(", helpers)
        for script in (mt.READ_SCRIPT, mt.EDIT_SCRIPT):
            self.assertNotIn("MEL.get_material_expressions(", script)
        self.assertIn("_mel_expressions(material)", mt.READ_SCRIPT)
        self.assertIn("_mel_expressions(material)", mt.EDIT_SCRIPT)
        self.assertIn("_mel_output_names(src)", mt.EDIT_SCRIPT)
        self.assertIn("_mel_output_names(expr)", helpers)

    def test_walk_finds_every_node_without_get_material_expressions(self):
        class Node:
            def __init__(self, name, inputs=None):
                self._name = name
                self.inputs = list(inputs or [])

            def get_name(self):
                return self._name

            def get_path_name(self):
                return "/Game/M/M_Test.M_Test:" + self._name

        vector = Node("MaterialExpressionVectorParameter_0")
        scalar = Node("MaterialExpressionScalarParameter_0")
        multiply = Node("MaterialExpressionMultiply_0", [vector, scalar])

        class MEL57:
            """UE 5.7: no get_material_expressions / get_material_expression_output_names / disconnect_*."""
            def get_material_property_input_node(self, material, prop):
                return multiply if prop == "MP_BASE_COLOR" else None

            def get_inputs_for_material_expression(self, material, expr):
                return expr.inputs

        props = set(re.findall(r'"(MP_[A-Z_]+)"', mt._HELPERS))
        ns = self._namespace(MEL57(), self._prop(props))
        found = ns["_mel_expressions"](object())
        self.assertEqual({e.get_name() for e in found},
                         {"MaterialExpressionVectorParameter_0", "MaterialExpressionScalarParameter_0",
                          "MaterialExpressionMultiply_0"},
                         "the 5.7 walker reaches the BaseColor chain through the inputs")
        self.assertEqual(ns["_mel_output_names"](vector), [""], "5.7 has no output names: the default output ''")
        self.assertFalse(ns["_mel_can_disconnect"](), "5.7 cannot disconnect")


class Material58PathTest(unittest.TestCase):
    def _namespace(self, mel, names):
        unreal = types.SimpleNamespace(MaterialEditingLibrary=mel,
                                       MaterialProperty=types.SimpleNamespace(**{a: a for a in names}))
        ns = {"unreal": unreal, "re": re, "json": json}
        exec(mt._HELPERS, ns)
        return ns

    def test_58_library_keeps_the_direct_call(self):
        vector = types.SimpleNamespace(get_name=lambda: "MaterialExpressionVectorParameter_0",
                                       get_path_name=lambda: "/Game/M/M_Test.M_Test:V0")

        class MEL58:
            def get_material_expressions(self, material):
                return [vector]

            def get_material_expression_output_names(self, expr):
                return ["RGB"]

            def disconnect_material_property(self, material, prop):
                return True

            def disconnect_material_expressions(self, a, b, c, d):
                return True

        ns = self._namespace(MEL58(), {"MP_BASE_COLOR"})
        self.assertEqual(ns["_mel_expressions"](object()), [vector])
        self.assertEqual(ns["_mel_output_names"](vector), ["RGB"])
        self.assertTrue(ns["_mel_can_disconnect"]())

    def test_disconnect_is_a_plan_error_on_57_not_a_traceback(self):
        self.assertIn("_mel_can_disconnect()", mt.EDIT_SCRIPT)
        self.assertIn("cannot disconnect material links from Python", mt.EDIT_SCRIPT)
        self.assertIn("remove_node", mt.EDIT_SCRIPT)

    def test_created_material_says_it_is_empty(self):
        self.assertIn("created_material", mt.CREATE_SCRIPT)
        self.assertIn("EMPTY (0 nodes)", mt.CREATE_SCRIPT)


class PromptAndManageFile57Test(unittest.TestCase):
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

    def test_prompt_rules_from_the_57_run(self):
        rules = self.report.get("prompt_rules_57") or {}
        self.assertTrue(rules, "the helper reports the 5.7 prompt markers")
        for marker, present in rules.items():
            self.assertTrue(present, marker)

    def test_manage_file_mkdir_and_write_guard(self):
        info = self.report.get("manage_file_57") or {}
        self.assertTrue(info.get("mkdir_ok"), info)
        self.assertTrue(info.get("is_dir"), "action=mkdir makes a folder")
        self.assertIn("FOLDER", info.get("write_on_folder", ""), "write on a folder path must not make a file")
        self.assertTrue(info.get("write_file_ok"), info)
        self.assertEqual(info.get("file_body"), "привет")
        self.assertIn("FILE already exists", info.get("mkdir_on_file", ""))

    def test_declaration_offers_mkdir(self):
        self.assertIn("mkdir", self.report.get("manage_file_action_desc", ""))


if __name__ == "__main__":
    unittest.main()


