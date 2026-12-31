import io
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

import ml_install
import v3_install as v3


class V3InstallerTests(unittest.TestCase):
    def test_pinned_model_and_runtime(self):
        for profile in ml_install.PROFILES:
            plans = ml_install.plan(profile)
            self.assertTrue(set(v3.COMPONENTS).issubset(plans))
            self.assertNotIn('GameAsset-Tex-4B', plans)
            self.assertNotIn('UltraTex', plans)
            self.assertFalse(any('qwen' in k.lower() or 'nvdiffrast' in k.lower() for k in plans))
        for name, spec in v3.MANIFEST.items():
            for path, (size, digest) in spec['files'].items():
                self.assertGreater(size, 0)
                self.assertIn(len(digest), (40, 64))
                self.assertTrue(all(c in '0123456789abcdef' for c in digest))
                self.assertTrue(ml_install.file_path(Path('test-root'), name, path).is_relative_to(Path('test-root')))
        self.assertIn('DINOv3 License', v3.MANIFEST['v3/encoder']['license'])
        self.assertEqual(len(v3.NATIVE), 2)

    def test_wheel_extract_and_pause_traversal(self):
        def wheel(filename):
            b = io.BytesIO()
            with zipfile.ZipFile(b, 'w') as z:
                z.writestr(filename, 'data')
            b.seek(0)
            return b
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            dest = root / 'libs'
            stop = threading.Event()
            v3._extract_wheel(wheel('abc/__init__.py'), dest, root, stop)
            self.assertEqual((dest/'abc/__init__.py').read_text(), 'data')
            with self.assertRaises(ValueError):
                v3._extract_wheel(wheel('../../escape.py'), dest, root, stop)
            stop.set()
            with self.assertRaises(InterruptedError):
                v3._extract_wheel(wheel('cancelled.py'), dest, root, stop)
            self.assertFalse((dest/'cancelled.py').exists())

    def test_managed_corrupt_artifact_is_quarantined_then_repaired(self):
        from unittest.mock import patch
        import hashlib
        payload=b"good data"
        name="v3-test-artifact"
        digest=hashlib.sha256(payload).hexdigest()
        class Download:
            def __init__(self,args,**kwargs):
                Path(args[args.index("-o")+1]).write_bytes(payload)
                self.returncode=0
            def __enter__(self): return self
            def __exit__(self,*args): return False
            def poll(self): return 0
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            target=root/"v3"/"test.bin"
            target.parent.mkdir()
            target.write_bytes(b"corrupt!!")
            foreign=root/"do-not-touch.txt"
            foreign.write_text("user")
            manifest={name:dict(url="https://example.invalid/test.bin",files={"v3/test.bin":[len(payload),digest]})}
            with patch.dict(ml_install.MANIFEST,manifest), patch.dict(ml_install.PROFILES,{"sg":(name,)}), patch("ml_install.subprocess.Popen",Download):
                with self.assertRaises(ValueError):
                    ml_install.install(root,name,threading.Event())
                (root/".pixie-local-v1").write_text("sg")
                ml_install.install(root,name,threading.Event(),lambda _:None)
            self.assertEqual(target.read_bytes(),payload)
            saved=list(target.parent.glob("test.bin.pixie-corrupt-*"))
            self.assertEqual(len(saved),1)
            self.assertEqual(saved[0].read_bytes(),b"corrupt!!")
            self.assertEqual(foreign.read_text(),"user")

    def test_upgrade_reuses_existing_primary_pack(self):
        import json
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/".pixie-local-v1").write_text("sg")
            critical=("runtime/python.exe","runtime/python313.zip","runtime/python313._pth",
                      "runtime/Lib/site-packages/torch/__init__.py","sd/sd-cli.exe","meshSG/weights/vae/config.json")
            for name in critical:
                path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.touch()
            spec=dict(url="https://example.invalid/x.zip",files={"packages/x.zip":[1,"0"*64]})
            (root/"packages").mkdir();(root/"packages/x.zip").write_bytes(b"x")
            (root/"installed.json").write_text(json.dumps({"profile":"sg","versions":{"base":spec}}))
            with patch.dict(ml_install.MANIFEST,{"base":spec}), patch("ml_install.plan",return_value=["base",*v3.COMPONENTS]):
                self.assertTrue(ml_install.primary_ready(root,"sg"))
                self.assertFalse(ml_install.models_ready(root))
                (root/"runtime/python313.zip").unlink()
                self.assertFalse(ml_install.primary_ready(root,"sg"))

    def test_ready_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertFalse(v3.ready(folder))


if __name__ == '__main__':
    unittest.main()
