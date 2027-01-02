"""V3 production routing and CPU stage regression; never starts GPU models."""
import json
from pathlib import Path
from unittest.mock import Mock,patch
import pytest


def _fake_result(cmd,cwd):
    """Simulated workers write final artifacts, as production workers must."""
    script=next(Path(x).name for x in map(str,cmd) if x.endswith(".py"))
    cmd=list(map(str,cmd))
    cwd=Path(cwd)
    if script=="v3_tile.py" and "--output" not in cmd:
        (cwd/"Static.glb").write_bytes(b"fixture final mesh")
    elif script=="v3_material.py" and "package" in cmd:
        (cwd/"Static.glb").write_bytes(b"fixture final mesh")
    elif script=="view_pipeline.py" and "surface" in cmd:
        for role in ("Roughness","Metallic"):
            (cwd/"surface"/("T_Surface_"+role+".png")).write_bytes(b"fixture map")
    elif script=="view_pipeline.py" and "combine" in cmd:
        (cwd/"Static.glb").write_bytes(b"fixture final mesh")


def test_v3_runtime_requires_managed_install(tmp_path):
    import local_assets as la
    with patch("v3_install.ready",return_value=False):
        with pytest.raises(ValueError,match="complete local asset installation"):
            la.v3_runtime(tmp_path,True)
    with patch("v3_install.ready",return_value=True):
        with pytest.raises(ValueError,match="Incomplete"):
            la.v3_runtime(tmp_path,True)


@pytest.mark.parametrize("tile",[False,True])
@pytest.mark.parametrize("use_live",[False,True])
@pytest.mark.parametrize("approve",[False,True,None])
def test_v3_pipeline_routes_no_legacy_workers(tmp_path,tile,use_live,approve):
    import sys
    import local_assets as la
    import content_tools as ct
    python=Path(sys.executable)
    root=tmp_path/"pack";root.mkdir()
    (root/".pixie-local-v1").write_text("sg")
    v3root=root/"v3"
    v3python=v3root/"runtime/python.exe"
    blend=tmp_path/"Blender"/"blender.exe"
    calls=[]
    class Proc:
        returncode=0
        def __init__(self,cmd,**kwargs):
            calls.append(tuple(map(str,cmd)))
            _fake_result(cmd,kwargs["cwd"])
            if any(str(x).endswith("v3_reference.py") for x in cmd):
                (Path(kwargs["cwd"])/"reference-original.png").write_bytes(b"fixture preview")
                (Path(kwargs["cwd"])/"cut.png").write_bytes(b"fixture cutout")
            if "--output" in calls[-1]:
                path=Path(calls[-1][calls[-1].index("--output")+1])
                path.write_text(json.dumps({"route":"tile" if tile else "unique",
                                            "material_brief":"uniform stone" if tile else None}))
        def poll(self):return self.returncode
        def __enter__(self):return self
        def __exit__(self,*args):pass

    def approve_reference(image,prompt,check,kind='object'):
        assert image.name=="reference-original.png"
        assert len(calls)==1 and any(x.endswith("v3_reference.py") for x in calls[0])
        if approve is None:
            raise ValueError("Reference approval timed out; generation not started")
        return approve

    with patch("licensing.is_pro_active",return_value=True), \
         patch("local_materials.enabled",return_value=True), \
         patch.object(la,"runtime",return_value=(python,root,root/"sd.exe")), \
         patch.object(la,"v3_runtime",return_value=(v3root,v3python)), \
         patch("blender_runtime.resolve_blender",return_value=blend), \
         patch("v3_tile.resolve_tile_policy",return_value="dielectric"), \
         patch("asset_preview.BROKER.wait",side_effect=approve_reference) as preview, \
         patch("live_texture_route.BROKER.request",return_value=("one" if tile else "multiple") if use_live else None), \
         patch.object(ct,"_project_dir",return_value=tmp_path), \
         patch("ml_install.gpu_info",return_value=dict(free=10000,available=6000,commit_free=7500)), \
         patch.object(la.subprocess,"Popen",Proc), \
         patch.object(la.jobs,"attach_process",return_value=True), \
         patch.object(la.jobs,"submit",return_value=Mock(id=42)) as submit:
        result=la.submit(dict(prompt="test",surface="stone",import_to_ue=False))
        assert "#42" in result
        runner=submit.call_args.args[2]
        import time
        job=Mock(cancel_requested=False,created=time.time())
        ok,summary=runner(job)
        assert preview.call_count==1
        if approve is None:
            assert not ok and "timed out" in summary and "Resume ID" in summary
            retained=next((tmp_path/"Saved/PixieGenerated/LocalAssets").iterdir())
            assert (retained/"completed.json").exists()
            assert la._cache_state(retained)["state"]=="failed"
            assert len(calls)==1
            return
        if not approve:
            assert not ok and "Reference rejected" in summary
            assert len(calls)==1
            assert not list((tmp_path/"Saved/PixieGenerated/LocalAssets").iterdir())
            return
        assert ok,summary
        scripts=[next(Path(x).name for x in c if x.endswith(".py")) for c in calls]
        assert "v3_geometry.py" in scripts and "v3_blender_uv.py" in scripts
        assert "gameasset_worker.py" not in scripts
        assert "prepare_static.py" not in scripts
        assert ("v3_albedo.py" in scripts) != tile
        assert scripts.count("v3_tile.py")==int(tile)+int(not use_live)
        if "v3_tile.py" in scripts:
            assert scripts.index("v3_reference.py")<scripts.index("v3_tile.py")
        request=next((tmp_path/"Saved/PixieGenerated/LocalAssets").glob("*/request.json"))
        assert json.loads(request.read_text())["pipeline"]=="v3-adaptive-v2"
        assert json.loads((request.parent/"texture-route.json").read_text())["route"]==("tile" if tile else "unique")
        if use_live:assert json.loads((request.parent/"texture-route.json").read_text())["source"]=="gemini_live"
        gpu=next(c for c in calls if any(x.endswith("v3_geometry.py") for x in c))
        assert Path(gpu[0])==v3python
        blender=next(c for c in calls if any(x.endswith("v3_blender_uv.py") for x in c))
        assert Path(blender[0])==blend and "--factory-startup" in blender
        assert (request.parent/"preview-approved.json").is_file()
        prior_calls=len(calls)
        la.submit(dict(prompt="test",surface="stone",import_to_ue=False,resume=request.parent.name))
        resumed=submit.call_args.args[2]
        ok,summary=resumed(job)
        assert ok,summary
        assert preview.call_count==1 and len(calls)==prior_calls
        if not tile and not use_live:
            # Populate the exact completed stage artifacts then remove the
            # final mesh. The resume must run only the final package stage.
            names=["raw.npz","raw-clean.glb","master.glb","moderate.npz","high-clean.npz",
                  "low.npz","high.npz","uv-input.npz","uv-packed.npz","uv-packed.json","UV.glb",
                  "alignment.json","albedo/Atlas2K.png"]
            names += [f"views/{role}_{i}.png" for role in ("color","normal") for i in range(6)]
            names += [f"views/iid_{i}/T_Surface_{role}.png" for role in ("Roughness","Metallic") for i in range(6)]
            for name in names:
                path=request.parent/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b"cached")
            (request.parent/"Static.glb").unlink()
            la.submit(dict(prompt="test",surface="stone",import_to_ue=False,resume=request.parent.name))
            ok,summary=submit.call_args.args[2](job)
            assert ok,summary
            assert len(calls)==prior_calls+1 and any(x.endswith("v3_material.py") for x in calls[-1]) and "package" in calls[-1]
            assert (request.parent/"Static.glb").is_file()
            # Same-size edits are detected by the recorded content digest.
            asset=request.parent/"Static.glb"
            asset.write_bytes(b"x"*asset.stat().st_size)
            la.submit(dict(prompt="test",surface="stone",import_to_ue=False,resume=request.parent.name))
            ok,summary=submit.call_args.args[2](job)
            assert ok,summary
            assert len(calls)==prior_calls+2
            assert preview.call_count==1
        (request.parent/"cut.png").write_bytes(b"changed")
        la.submit(dict(prompt="test",surface="stone",import_to_ue=False,resume=request.parent.name))
        ok,summary=submit.call_args.args[2](job)
        assert not ok and "Approved reference changed" in summary


def test_detached_shell_cleanup_only_removes_hidden():
    pytest.importorskip("embreex")
    pytest.importorskip("xatlas")
    import trimesh
    from v3_mesh import remove_hidden_shells
    exterior=trimesh.creation.box(extents=[2,2,2])
    hidden=trimesh.creation.box(extents=[.5,.5,.5])
    separate=trimesh.creation.box(extents=[.3,.3,.3])
    separate.apply_translation([3,0,0])
    mesh=trimesh.util.concatenate([exterior,hidden,separate])
    cleaned,stats=remove_hidden_shells(mesh)
    assert len(cleaned.faces)==len(exterior.faces)+len(separate.faces)
    assert stats["removed_components"]==1
    assert stats["holdout_hits"]>0


def test_old_installed_pack_never_silently_delegates():
    import content_tools as ct
    import local_assets as la
    with patch("local_materials.enabled",return_value=True),patch.object(la,"runtime",return_value=None), \
         patch("licensing.is_pro_active",return_value=True):
        assert "generate_asset" in la.schemas()
        assert "first call generate_asset" in ct.live_content_prompt()
        with pytest.raises(ValueError,match="installation/update is incomplete"):
            la.submit(dict(prompt="chair",surface="oak"))
    with patch("local_materials.enabled",return_value=False):
        assert "generate_asset" not in la.schemas()


def test_reference_background_preserves_enclosed_white(tmp_path):
    pytest.importorskip("scipy")
    pytest.importorskip("psutil")
    pytest.importorskip("PIL")
    from PIL import Image,ImageDraw
    from flux_worker import photo
    source=tmp_path/"pale.png"
    img=Image.new("RGB",(128,128),"white")
    d=ImageDraw.Draw(img)
    d.rectangle((24,24,103,103),outline=(150,150,150),width=4)
    d.rectangle((28,28,99,99),fill=(255,255,255))
    img.save(source)
    photo(source,tmp_path/"cutout")
    alpha=Image.open(tmp_path/"cutout/cut.png").getchannel("A")
    assert alpha.getpixel((alpha.width//2,alpha.height//2))==255
    assert alpha.getpixel((0,0))==0

@pytest.mark.parametrize("kind",["object","texture"])
def test_edit_pipeline_reuses_exact_image_before_any_heavy_stage(tmp_path,monkeypatch,kind):
    import time,sys
    import local_assets as la
    import content_tools as ct
    import asset_preview as ap
    root=tmp_path/"pack";root.mkdir()
    (root/".pixie-local-v1").write_text("sg")
    calls=[]
    class Proc:
        returncode=0
        def __init__(self,cmd,**kwargs):
            cmd=list(map(str,cmd))
            script=next(Path(x).name for x in cmd if x.endswith(".py"))
            calls.append((script,cmd))
            _fake_result(cmd,kwargs["cwd"])
            if script=="v3_reference.py" or (script=="flux_worker.py" and "--surface" in cmd):
                out=Path(cmd[cmd.index(str(root/"models"))+1])
                out.mkdir(parents=True,exist_ok=True)
                if "--edit" in cmd:
                    image=Path(cmd[cmd.index("--edit")+1])
                    assert image.read_bytes()==b"first image"
                    value=b"revised image"
                else:
                    value=b"first image"
                if script=="v3_reference.py":
                    (out/"reference-original.png").write_bytes(value)
                    (out/"cut.png").write_bytes(value)
                else:
                    (out/"reference.png").write_bytes(value)
                    (out/"T_Surface_BaseColor.png").write_bytes(value)
            if "--output" in cmd:
                Path(cmd[cmd.index("--output")+1]).write_text(json.dumps({"route":"unique","material_brief":None}))
        def poll(self):return self.returncode
        def __enter__(self):return self
        def __exit__(self,*args):pass
    seen=[]
    def preview(image,prompt,check,**kw):
        seen.append(image.read_bytes())
        assert kw["kind"]==kind
        assert all(script in {"flux_worker.py","v3_reference.py"} for script,_ in calls)
        return ap.Revision("replace metal with matte plastic" if kind=="texture" else "make it darker") if len(seen)==1 else True
    monkeypatch.setattr("licensing.is_pro_active",lambda:True)
    monkeypatch.setattr("local_materials.enabled",lambda:True)
    monkeypatch.setattr(la,"runtime",lambda:(Path(sys.executable),root,root/"sd"))
    monkeypatch.setattr(la,"v3_runtime",lambda *a:(root/"v3",Path(sys.executable)))
    monkeypatch.setattr("blender_runtime.resolve_blender",lambda *a:root/"Blender")
    monkeypatch.setattr("live_texture_route.BROKER.request",lambda *a:None)
    monkeypatch.setattr("asset_preview.BROKER.wait",preview)
    monkeypatch.setattr(ct,"_project_dir",lambda:tmp_path)
    monkeypatch.setattr("ml_install.gpu_info",lambda:dict(free=10000,available=6000,commit_free=7500))
    monkeypatch.setattr(la.subprocess,"Popen",Proc)
    monkeypatch.setattr(la.jobs,"attach_process",lambda *a:True)
    submit=Mock(return_value=Mock(id=42))
    monkeypatch.setattr(la.jobs,"submit",submit)
    la.submit(dict(prompt="fixture",surface="bare steel" if kind=="texture" else "stone",bare_metal=kind=="texture",surface_only=kind=="texture",import_to_ue=False))
    result=submit.call_args.args[2](Mock(cancel_requested=False,created=time.time()))
    assert result[0],result
    assert seen==[b"first image",b"revised image"]
    scripts=[script for script,_ in calls]
    if kind=="texture":
        assert scripts[:3]==["flux_worker.py","flux_worker.py","marigold_worker.py"]
        assert "--surface" in calls[1][1] and "--edit" in calls[1][1]
        assert calls[-1][1][-1]=="dielectric"
    else:
        assert scripts[:3]==["v3_reference.py","v3_reference.py","v3_tile.py"]
        assert "make it darker" in " ".join(calls[2][1])

@pytest.mark.parametrize("answer,route",[
    ("one","tile"),("multiple","unique"),("uncertain","unique"),(None,"tile"),(None,"unique")
])
@pytest.mark.parametrize("edit,complex_bg",[(False,False),(False,True),(True,True)])
def test_attached_photo_approved_then_classified_before_mesh(tmp_path,monkeypatch,answer,route,edit,complex_bg):
    import time,sys
    import local_assets as la
    import content_tools as ct
    python=Path(sys.executable)
    root=tmp_path/"pack";root.mkdir()
    (root/".pixie-local-v1").write_text("sg")
    source=tmp_path/"attached.png";source.write_bytes(b"attached exact image")
    calls=[]
    class Proc:
        returncode=0
        def __init__(self,cmd,**kwargs):
            cmd=list(map(str,cmd))
            script=next(Path(x).name for x in cmd if x.endswith(".py"))
            calls.append((script,cmd))
            _fake_result(cmd,kwargs["cwd"])
            if "--prepare-photo" in cmd:
                path=Path(cmd[cmd.index("--prepare-photo")+2])
                path.mkdir(parents=True,exist_ok=True)
                assert Path(cmd[cmd.index("--prepare-photo")+1])==source
                (path/"photo-preparation.json").write_text(json.dumps({"needs_flux":complex_bg}))
                if complex_bg:
                    (path/"photo-input.png").write_bytes(b"prepared approved photo")
                else:
                    (path/"reference.png").write_bytes(b"prepared approved photo")
                    (path/"cut.png").write_bytes(b"prepared cutout")
            if "--normalize-photo" in cmd:
                path=Path(cmd[cmd.index("--normalize-photo")+2])
                path.parent.mkdir(parents=True,exist_ok=True)
                assert Path(cmd[cmd.index("--normalize-photo")+1])==source
                path.write_bytes(b"prepared approved photo")
            if script=="v3_reference.py":
                assert (edit or complex_bg) and "--edit" in cmd
                path=Path(cmd[cmd.index(str(root/"models"))+1])
                assert Path(cmd[cmd.index("--edit")+1]).read_bytes()==b"prepared approved photo"
                (path/"reference-original.png").write_bytes(b"edited approved photo")
                (path/"cut.png").write_bytes(b"edited cutout")
            if "--output" in cmd:
                assert "--photo" not in cmd  # no forced unique in local fallback
                path=Path(cmd[cmd.index("--output")+1])
                path.write_text(json.dumps({"route":route,"material_brief":"uniform white marble" if route=="tile" else None}))
        def poll(self):return self.returncode
        def __enter__(self):return self
        def __exit__(self,*args):pass
    flux=edit or complex_bg
    approved=b"edited approved photo" if flux else b"prepared approved photo"
    def approve(image,prompt,check,**kw):
        assert image.read_bytes()==approved
        assert len(calls)==1+int(flux)
        assert ("--normalize-photo" if edit else "--prepare-photo") in calls[0][1]
        return True
    def classify(image,check):
        assert image.read_bytes()==approved
        assert len(calls)==1+int(flux)
        return answer
    monkeypatch.setattr("licensing.is_pro_active",lambda:True)
    monkeypatch.setattr("local_materials.enabled",lambda:True)
    monkeypatch.setattr(la,"runtime",lambda:(python,root,root/"sd"))
    monkeypatch.setattr(la,"v3_runtime",lambda *a:(root/"v3",python))
    monkeypatch.setattr("blender_runtime.resolve_blender",lambda *a:root/"Blender")
    monkeypatch.setattr("pixie_files.reference",lambda _:source)
    monkeypatch.setattr("asset_preview.BROKER.wait",approve)
    classifier=Mock(side_effect=classify)
    monkeypatch.setattr("live_texture_route.BROKER.request",classifier)
    monkeypatch.setattr(ct,"_project_dir",lambda:tmp_path)
    monkeypatch.setattr("ml_install.gpu_info",lambda:dict(free=10000,available=6000,commit_free=7500))
    monkeypatch.setattr(la.subprocess,"Popen",Proc)
    monkeypatch.setattr(la.jobs,"attach_process",lambda *a:True)
    submit=Mock(return_value=Mock(id=42))
    monkeypatch.setattr(la.jobs,"submit",submit)
    la.submit(dict(prompt="statue from my photo",surface="uniform white marble",reference="attached",edit_reference=edit,import_to_ue=False))
    result=submit.call_args.args[2](Mock(cancel_requested=False,created=time.time()))
    assert result[0],result
    classifier.assert_called_once()
    scripts=[script for script,_ in calls]
    assert any(script=="v3_tile.py" and "assess" in cmd for script,cmd in calls) == (answer is None)
    assert scripts.count("v3_reference.py")==int(flux) # only edits or complex-background fallback
    tile_calls=[(i,cmd) for i,(script,cmd) in enumerate(calls) if script=="flux_worker.py" and "--surface" in cmd]
    if route=="tile":
        assert len(tile_calls)==1
        i,cmd=tile_calls[0]
        assert "--edit" in cmd and Path(cmd[cmd.index("--edit")+1]).read_bytes()==approved
        assert "swatch" in cmd[-1]
        assert i<next(i for i,(_,cmd) in enumerate(calls) if "--mesh" in cmd)
        assert "v3_albedo.py" not in scripts
    else:
        assert not tile_calls and "v3_albedo.py" in scripts

@pytest.mark.parametrize("edit",[False,True])
def test_attached_texture_preserved_unless_explicit_edit(tmp_path,monkeypatch,edit):
    import time,sys
    import local_assets as la
    import content_tools as ct
    python=Path(sys.executable)
    root=tmp_path/"pack";root.mkdir()
    (root/".pixie-local-v1").write_text("sg")
    source=tmp_path/"brick.png";source.write_bytes(b"attached brick image")
    calls=[]
    class Proc:
        returncode=0
        def __init__(self,cmd,**kwargs):
            cmd=list(map(str,cmd))
            script=next(Path(x).name for x in cmd if x.endswith(".py"))
            calls.append((script,cmd))
            _fake_result(cmd,kwargs["cwd"])
            if "--texture-photo" in cmd:
                path=Path(cmd[cmd.index("--texture-photo")+2])
                assert Path(cmd[cmd.index("--texture-photo")+1])==source
                path.mkdir(parents=True,exist_ok=True)
                (path/"reference.png").write_bytes(b"direct brick sample")
                (path/"T_Surface_BaseColor.png").write_bytes(b"direct seamless tile")
            if "--surface" in cmd and "--edit" in cmd:
                path=Path(cmd[cmd.index(str(root/"models"))+1])
                assert Path(cmd[cmd.index("--edit")+1]).read_bytes()==b"direct brick sample"
                path.mkdir(parents=True,exist_ok=True)
                (path/"reference.png").write_bytes(b"edited brick sample")
                (path/"T_Surface_BaseColor.png").write_bytes(b"edited seamless tile")
        def poll(self):return self.returncode
        def __enter__(self):return self
        def __exit__(self,*args):pass
    def approve(image,prompt,check,**kw):
        assert image.name=="T_Surface_BaseColor.png" and kw["kind"]=="texture"
        assert image.read_bytes()==(b"edited seamless tile" if edit else b"direct seamless tile")
        assert len(calls)==1+int(edit)
        return True
    monkeypatch.setattr("licensing.is_pro_active",lambda:True)
    monkeypatch.setattr("local_materials.enabled",lambda:True)
    monkeypatch.setattr(la,"runtime",lambda:(python,root,root/"sd"))
    monkeypatch.setattr("pixie_files.reference",lambda _:source)
    gate=Mock(side_effect=approve)
    monkeypatch.setattr("asset_preview.BROKER.wait",gate)
    monkeypatch.setattr(ct,"_project_dir",lambda:tmp_path)
    monkeypatch.setattr("ml_install.gpu_info",lambda:dict(free=10000,available=6000,commit_free=7500))
    monkeypatch.setattr(la.subprocess,"Popen",Proc)
    monkeypatch.setattr(la.jobs,"attach_process",lambda *a:True)
    submit=Mock(return_value=Mock(id=42))
    monkeypatch.setattr(la.jobs,"submit",submit)
    la.submit(dict(prompt="brick wall",surface="red brick",reference="attached",surface_only=True,edit_reference=edit,import_to_ue=False))
    result=submit.call_args.args[2](Mock(cancel_requested=False,created=time.time()))
    assert result[0],result
    gate.assert_called_once()
    scripts=[script for script,_ in calls]
    assert scripts==["flux_worker.py"]*(1+int(edit))+["marigold_worker.py","view_pipeline.py"]
    assert sum("--edit" in cmd for _,cmd in calls)==int(edit)
    assert (root/"runtime/workers/flux_worker.py").is_file()
