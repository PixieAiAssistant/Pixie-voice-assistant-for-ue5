import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

import content_tools as ct
import local_materials as lm


class LocalMaterials(unittest.TestCase):
    def test_disabled(self):
        with patch.object(lm, "enabled", return_value=False), patch("licensing.is_pro_active", return_value=True):
            self.assertNotIn("generate_material", ct._schemas())
            self.assertIn("disabled", ct.run_tool("generate_material", {"pattern": "wood"}))

    def test_job(self):
        with tempfile.TemporaryDirectory() as root, patch.object(lm, "enabled", return_value=True),                 patch("licensing.is_pro_active", return_value=True), patch.object(ct, "output_dir", return_value=Path(root)):
            self.assertIn("generate_material", ct._schemas())
            reply = ct.run_tool("generate_material", {"pattern": "metal", "import_to_ue": False})
            job = lm.jobs.wait(int(re.search(r"#([0-9]+)", reply)[1]), timeout=30)
            self.assertEqual(job.state, "done", job.result)
            files = json.loads(job.result)["files"]
            self.assertEqual(set(files), {"normal", "basecolor", "roughness", "metallic"})
            for file in files.values():
                self.assertTrue(Path(file).read_bytes().startswith(b"\x89PNG"))

    def test_incomplete(self):
        for result in ("❌ import", '✅ UE5:\n{"material":"M","imported":[]}'):
            with self.assertRaises(ValueError):
                lm.validate_import(result, {"normal"})

class LocalAssets(unittest.TestCase):
    def test_enabled_without_runtime_reports_update(self):
        with patch("local_assets.runtime", return_value=None), patch.object(lm,"enabled",return_value=True), patch("licensing.is_pro_active",return_value=True):
            self.assertIn("generate_asset",ct._schemas())
            self.assertIn("first call generate_asset",ct.live_content_prompt())
            self.assertIn("installation/update is incomplete",ct.run_tool("generate_asset", {"prompt":"chair","surface":"oak"}))

    def test_reuse_traversal(self):
        with patch("local_assets.runtime",return_value=(Path("python"),Path("runtime"),Path("sd"))), patch.object(lm,"enabled",return_value=True),                 patch("licensing.is_pro_active",return_value=True):
            self.assertIn("generate_asset",ct._schemas())
            self.assertIn("Invalid geometry",ct.run_tool("generate_asset",{"reuse":"../x","import_to_ue":False}))

    def test_change_project(self):
        with tempfile.TemporaryDirectory() as root, patch("local_assets.runtime",return_value=(Path("python"),Path("runtime"),Path("sd"))),                 patch.object(lm,"enabled",return_value=True), patch("licensing.is_pro_active",return_value=True),                 patch.object(ct,"output_dir",return_value=Path(root)),                 patch.object(ct,"_project_dir",side_effect=[Path(root),Path("B")]), \
                patch("ue_tools.ue_get_project_context",return_value='✅ UE5: {"current_map_path":"Map"}'), \
                patch("ue_bridge.follow_editor",return_value=Path(root)/"A.uproject"), patch.object(ct,"ue_import") as ue:
            reply=ct.run_tool("generate_asset",{"prompt":"pot","surface":"glaze"})
            job=lm.jobs.wait(int(re.search(r"#([0-9]+)",reply)[1]))
            self.assertEqual(job.state,"failed")
            self.assertIn("changed project",job.result)
            ue.assert_not_called()
    def test_import_metadata(self):
        import local_assets as la
        items = [dict(asset="/Game/Mesh",material="/Game/M",lods=3,collision=1,**{"class":"StaticMesh"}),
                 dict(role="basecolor",srgb=True),dict(role="normal",srgb=False),dict(role="data",srgb=False)]
        def reply():
            return "✅ UE5:\nImporter message\n"+json.dumps({"imported":items})
        self.assertEqual(la.verified_mesh(reply(),True,True),"/Game/Mesh")
        items[-1]["srgb"]=True
        with self.assertRaises(ValueError):
            la.verified_mesh(reply(),True,True)

class ProfileTests(unittest.TestCase):
    def test_sg_only(self):
        import ml_install as ml
        for profile in ml.PROFILES:
            self.assertIn("TripoSG",ml.plan(profile))
            self.assertIn("runtime-omegaconf",ml.plan(profile))
            self.assertIn("v3/model",ml.plan(profile))
            self.assertIn("v3/albedo-research",ml.plan(profile))
            self.assertIn("v3/encoder",ml.plan(profile))
            self.assertNotIn("GameAsset-Tex-4B",ml.plan(profile))

    def test_wrong_hash_and_pause(self):
        import ml_install as ml
        import threading
        with tempfile.TemporaryDirectory() as folder:
            f=Path(folder)/"test"
            f.write_bytes(b"bad")
            self.assertFalse(ml.valid(f,3,"0"*64))
            stop=threading.Event()
            stop.set()
            with self.assertRaises(InterruptedError):
                ml.install(folder,"TripoSG",stop)
            with self.assertRaises(ValueError):
                ml.provision(folder,"sg",stop,print)
            self.assertEqual(f.read_bytes(),b"bad")

    def test_undo_project_change(self):
        from action_journal import Journal
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/"config.json"
            with patch("config_loader.CONFIG_PATH",p):
                p.write_text(json.dumps({"ue_project_path":"A"}))
                j=Journal()
                entry=j.begin("ue_spawn_actor",{})
                j.finish(entry,"ok")
                self.assertEqual(j.undo_group(),[entry])
                import os
                stamp=p.stat().st_mtime_ns
                p.write_text(json.dumps({"ue_project_path":"B"}))
                os.utime(p,ns=(stamp,stamp))  # deliberately identical mtime and size
                self.assertEqual(stamp,p.stat().st_mtime_ns)
                j.check_project()
                self.assertFalse(j.undo_group())
                self.assertFalse(j.redo_group())
