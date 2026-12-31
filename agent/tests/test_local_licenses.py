"""Local model release license/manifest tests; no weights or network."""
from pathlib import Path
from threading import Event
from unittest.mock import patch
import hashlib
import ml_install as ml


def test_approved_source_only():
    spec=ml.MANIFEST["TripoSG-code"]
    assert "url" not in spec and "raw.githubusercontent.com" in spec["source_base"]
    paths=spec["files"]
    assert {"LICENSE","NOTICE","triposg/pipelines/pipeline_triposg.py","triposg/inference_utils.py"} <= set(paths)
    assert all(not any(x in path.lower() for x in ("flashvdm","diso","rmbg","scripts/","scribble",".zip")) for path in paths)
    assert all(path in {"LICENSE","NOTICE"} or path.startswith("triposg/") and path.endswith(".py") for path in paths)
    assert all(len(digest)==64 and size>0 for size,digest in paths.values())
    for profile in ml.PROFILES:
        assert "TripoSG-code" in ml.plan(profile)


def test_source_reuses_existing_verified_file(tmp_path):
    data=b"source text"
    spec={"source_dir":"meshSG/source", "source_base":"https://invalid.example/", "license":"MIT","files":{"LICENSE":[len(data),hashlib.sha256(data).hexdigest()]}}
    with patch.dict(ml.MANIFEST,{"TripoSG-code":spec}), patch.object(ml.subprocess,"Popen") as fetch:
        target=ml.file_path(tmp_path,"TripoSG-code","LICENSE")
        target.parent.mkdir(parents=True)
        target.write_bytes(data)
        ml.install(tmp_path,"TripoSG-code",Event())
        fetch.assert_not_called()


def test_offline_license_delivery(tmp_path):
    root=Path(ml.__file__).parent/"third_party/local_licenses"
    assert hashlib.sha256((root/"Marigold-OpenRAIL++-M.txt").read_bytes()).hexdigest()=="e514164be7f2ca2c0fb39e7283b01ab4a06d802837eaf171aa4645cfd7ee1157"
    # The exact DINO license as it was already supplied by the existing pack.
    data=(root/"DINOv3-LICENSE.md").read_bytes()
    assert hashlib.sha1(f"blob {len(data)}\0".encode()+data).hexdigest()=="f531b1e6b5ab2318957bbf8ad1bda9f800a23e17"
    (tmp_path/"runtime").mkdir()
    ml.install_workers(tmp_path/"runtime")
    for p in root.iterdir():
        assert (tmp_path/"third_party_licenses"/p.name).read_bytes()==p.read_bytes()
    assert (tmp_path/"runtime/workers/v3_blender_uv.py").read_text().startswith("# SPDX-License-Identifier: GPL-3.0-or-later")
