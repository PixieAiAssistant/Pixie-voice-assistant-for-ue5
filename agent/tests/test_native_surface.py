"""Offline checks for the project-bound normal bake and optional runtime."""
import hashlib
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

import content_tools
import ml_install
import ue_versions
from ue_surface_bake import NATIVE_BAKE


class OptionalBake(unittest.TestCase):
    def test_adapter_fallback(self):
        for minor in range(5, 10):
            version = f"5.{minor}"
            self.assertIn(version, ue_versions.available_versions())
            module = SimpleNamespace(SystemLibrary=SimpleNamespace(get_engine_version=lambda: version + ".1"))
            env = dict(unreal=module, pixie_native_versions=ue_versions.available_versions())
            exec(NATIVE_BAKE, env)
            self.assertEqual(env["_pixie_native_normal"](None, None, None, None, None),
                             "external:geometry_script_unavailable")

    def test_only_internal_bound_glb(self):
        with tempfile.TemporaryDirectory() as root, patch("licensing.is_pro_active", return_value=True),                 patch("ue_blueprint_tools._run",return_value="ok") as run:
            source = Path(root)/"Static.pxh"
            source.touch()
            args = dict(files=[str(source.with_suffix(".glb"))],native_source=str(source))
            content_tools.ue_import(args)
            self.assertFalse(run.call_args.kwargs["pixie_native_source"])
            content_tools.ue_import(args,expected_project=root,native_source=str(source))
            self.assertEqual(run.call_args.kwargs["pixie_native_source"],str(source))
            compile(run.call_args.args[0], "UE import", "exec")
            for override in (dict(replace=True), dict(files=["other.glb"])):
                content_tools.ue_import({**args,**override},expected_project=root,native_source=str(source))
                self.assertFalse(run.call_args.kwargs["pixie_native_source"])

    def test_packaged_workers_no_download(self):
        with tempfile.TemporaryDirectory() as root:
            ml_install.install_workers(Path(root))
            workers=Path(root)/"workers"
            self.assertTrue((workers/"surface_reduce.py").is_file())
            vendor=workers/"third_party/meshoptimizer"
            digest=hashlib.sha256((vendor/"normopt.dll").read_bytes()).hexdigest()
            self.assertIn(digest,(workers/"surface_reduce.py").read_text(encoding="utf-8-sig"))
            self.assertIn("Arseny Kapoulkine",(vendor/"LICENSE.txt").read_text())

    def test_prompt_routes_offline(self):
        with patch("local_assets.schemas",return_value={"generate_asset": True}):
            prompt=content_tools.live_content_prompt()
            for rule in ("generate_asset directly", "reuse a suitable project material",
                         "surface_only", "delegate the whole request", "Never auto-delegate"):
                self.assertIn(rule,prompt)
