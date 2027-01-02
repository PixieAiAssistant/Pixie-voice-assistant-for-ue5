import asyncio
from pathlib import Path
import pytest
import hashlib
import json
import threading
import time
from types import SimpleNamespace as NS
from unittest.mock import Mock, MagicMock, patch

import local_assets as la
import ml_install as ml
import resource_locks
import tool_router


def test_nested_editor_and_private_status():
    locks=resource_locks.LockManager()
    parent="openrouter:1"
    child=NS(title="fixture",owner="local_asset:2",kind="local_asset",meta={"parent":parent},
             state="done",result="ok",active=False,id=2,progress=[],created=time.time())
    jobs=Mock(locks=locks)
    jobs.get.return_value=jobs.wait.return_value=child
    jobs.is_cancelled_owner.return_value=False
    router=tool_router.ToolRouter(lock_manager=locks,job_manager=jobs)
    router.register("local_asset_status",la.status)
    assert locks.acquire(parent,["ue:editor"]) is None
    with patch.object(la,"jobs",jobs):
        assert la._editor_lock(child,parent) is None
        assert locks.covers(child.owner,["ue:editor"])
        assert locks.acquire("claude:7",["ue:editor"])
        assert locks.acquire(parent,["ue:editor"])
        locks.release(child.owner)
        assert locks.acquire("claude:7",["ue:editor"])
        assert la._editor_lock(child,"claude:7")
        def read(owner):
            return asyncio.run(router.dispatch("local_asset_status",{"job_id":2,"parent":parent},owner))
        assert json.loads(read(parent))["result"]=="ok"
        assert "Unknown" in read("claude:7")
        assert la._parent() is None


def test_space_verified_and_partial(tmp_path):
    data=b"abcd"
    entry=(4,hashlib.sha256(data).hexdigest())
    manifest={"fixture":dict(url="offline",files={"a":entry,"b":entry})}
    with patch.object(ml,"MANIFEST",manifest),patch.object(ml,"plan",return_value=["fixture"]),patch.object(ml,"BLOCK",2),patch("blender_runtime.required_space",return_value=0),patch("v3_install.ready",return_value=True):
        (tmp_path/"a").write_bytes(data)
        (tmp_path/"b.pixie-0").write_bytes(data[:2])
        assert ml.remaining_space(tmp_path,"sg",threading.Event())==8*1024**3+2
        (tmp_path/"a").write_bytes(b"oops")
        assert ml.remaining_space(tmp_path,"sg",threading.Event())==8*1024**3+6


def test_rebuild_while_installing():
    import local_assets_ui as ui
    shell=NS(_lang="en",data={})
    state=ui._install_state(shell)
    state.update(busy=True,message="Checking",root="fixture")
    with patch.object(ui,"ctk") as tk,patch.object(ui,"theme") as theme,patch.object(ui,"update_config") as save:
        theme.card_head.return_value=(Mock(),Mock())
        tk.StringVar.side_effect=[Mock(),Mock()]
        ui.build(Mock(),shell)
        stale=tk.CTkFrame.return_value.after.call_args.args[1]
        shell.data={"language":"ru"}
        ui.build(Mock(),shell)
        fresh=tk.CTkFrame.return_value.after.call_args.args[1]
        state["events"].put(("done","Ready"))
        stale()
        save.assert_not_called()
        fresh()
        save.assert_called_once_with(local_materials=True,local_model_root="fixture")
        assert not state["busy"]


def test_assignment_and_default_spawn(tmp_path):
    file=tmp_path/"test.uproject"
    file.touch()
    ue=MagicMock()
    ue.Paths.convert_relative_path_to_full=str
    ue.Paths.get_project_file_path.return_value=str(file)
    ue.Paths.project_dir.return_value=str(tmp_path)
    ue.StaticMesh=ue.MaterialInterface=object
    actors,actor,component,level=Mock(),Mock(),Mock(),Mock()
    actors.get_selected_level_actors.return_value=[actor]
    actor.get_components_by_class.return_value=[component]
    component.get_num_materials.return_value=2
    level.get_current_level.return_value.get_path_name.return_value="map"
    env=dict(unreal=ue,_eas=lambda:actors,_les=lambda:level,expected_project=str(tmp_path),
             expected_file=str(file),target_label="@selected",assignment=True,slot=1,
             expected_level="map",transaction_title="Undo",mesh_path="M",_output=Mock())
    exec(la.IDENTIFY,env)
    env["expected_identity"]=env["identity"]
    material=ue.EditorAssetLibrary.load_asset.return_value
    component.set_material.side_effect=lambda i,m:setattr(component.get_material,"return_value",m)
    exec(la.ASSIGN,env)
    component.set_material.assert_called_once_with(1,material)
    component.modify.assert_called_once()
    ue.ScopedEditorTransaction.assert_called_once_with("Undo")
    with pytest.raises(RuntimeError):
        exec(la.ASSIGN,env)
    component.set_material.assert_called_once()
    ue.get_editor_subsystem.return_value.get_level_viewport_camera_info.return_value=(10,0)
    ue.MathLibrary.get_forward_vector.return_value=1
    actors.spawn_actor_from_object.return_value.static_mesh_component.static_mesh=material
    env.update(target_label="",_pixie_mark_created=Mock())
    exec(la.PLACE,env)
    actors.spawn_actor_from_object.assert_called_once_with(material,310)
    actors.destroy_actor.assert_not_called()




@pytest.mark.parametrize("import_only,fail_placement",[(False,False),(True,False),(False,True)])
def test_parent_waits_through_import(tmp_path,monkeypatch,import_only,fail_placement):
    import content_tools as ct
    import job_manager
    import sys
    from pathlib import Path
    jobs=job_manager.JobManager(resource_locks.LockManager())
    router=tool_router.ToolRouter(lock_manager=jobs.locks,job_manager=jobs)
    router.register("generate_asset",la.submit)
    router.register("local_asset_status",la.status)
    monkeypatch.setattr(la,"jobs",jobs)
    monkeypatch.setattr("licensing.is_pro_active",lambda:True)
    monkeypatch.setattr("local_materials.enabled",lambda:True)
    monkeypatch.setattr(la,"runtime",lambda:(Path(sys.executable),tmp_path,tmp_path))
    monkeypatch.setattr(ct,"_project_dir",lambda:tmp_path)
    monkeypatch.setattr("ue_tools.ue_get_project_context",lambda:'✅ {"current_map_path":"Map"}')
    monkeypatch.setattr("ue_bridge.follow_editor",lambda data:tmp_path/"Fixture.uproject")
    monkeypatch.setattr(ml,"gpu_info",lambda:dict(free=10000,available=5000,commit_free=7000))
    monkeypatch.setattr(jobs,"attach_process",lambda *a:True)
    worker=MagicMock()
    worker.__enter__.return_value=worker
    worker.poll.return_value=worker.returncode=0
    def start_worker(cmd,**kwargs):
        if "combine" in cmd:
            (kwargs["cwd"]/"Static.glb").write_bytes(b"fixture final GLB")
        return worker
    monkeypatch.setattr(la.subprocess,"Popen",start_worker)
    def imported(*a,**kw):
        assert jobs.locks.covers("local_asset:2",["ue:editor"])
        assert jobs.locks.acquire("claude:7",["ue:editor"])
        source=Path(a[0]["files"][0])
        source.write_bytes(b"fixture final GLB")
        (source.parent/"SG1024.pt").write_bytes(b"scratch")
        (source.parent/"views").mkdir()
        (source.parent/"views"/"render.png").write_bytes(b"scratch")
        (source.parent/"preview-revisions").mkdir()
        (source.parent/"preview-revisions"/"reference.png").write_bytes(b"scratch")
        (source.parent/"photo-input.png").write_bytes(b"scratch")
        (source.parent/"original-texture").mkdir()
        (source.parent/"original-texture"/"reference.png").write_bytes(b"scratch")
        (source.parent/"T_Pixie_NativeNormal.png").write_bytes(b"reimport source")
        return '✅\n{"imported":[{"asset":"/Game/Prop"}]}'
    monkeypatch.setattr(ct,"ue_import",imported)
    monkeypatch.setattr(la,"verified_mesh",lambda *a:"/Game/Prop")
    monkeypatch.setattr("asset_ledger.note",Mock())
    monkeypatch.setattr("action_journal.journal",Mock())
    place=Mock(return_value="fixture placement failed" if fail_placement else '✅ {"placed":"Prop"}')
    monkeypatch.setattr("ue_blueprint_tools._run",place)
    def parent(job):
        def call(name,args):
            return asyncio.run(router.dispatch(name,args,job.owner))
        args=dict(prompt="cabinet",surface="oak")
        if import_only:
            args["import_only"]=True
        queued=call("generate_asset",args)
        assert "Queued #2" in queued,queued
        result=json.loads(call("local_asset_status",dict(job_id=2)))
        assert "Imported" in result["result"],result
        folder=next((tmp_path/"Saved/PixieGenerated/LocalAssets").iterdir())
        assert (folder/"Static.glb").read_bytes()==b"fixture final GLB"
        assert (folder/"T_Pixie_NativeNormal.png").is_file()
        assert (folder/"request.json").is_file()
        assert (folder/"import.json").is_file()
        assert (folder/"SG1024.pt").exists()==fail_placement
        assert (folder/"views").exists()==fail_placement
        assert (folder/"preview-revisions").exists()==fail_placement
        assert (folder/"photo-input.png").exists()==fail_placement
        assert (folder/"original-texture").exists()==fail_placement
        if fail_placement:
            assert "placement failed" in result["result"], result
        else:
            assert ("placed" in result["result"])!=import_only,result
        return True,"verified"
    task=jobs.submit("openrouter","fixture",parent,resources=["ue:editor"])
    assert jobs.wait(task.id,5).result=="verified",task.result
    if import_only:
        place.assert_not_called()
    else:
        assert place.call_args.kwargs["target_label"]==""
    assert not jobs.locks.any_held()


def test_atomic_checkpoint_retries_windows_sharing_lock(tmp_path):
    from pathlib import Path
    from unittest.mock import patch,Mock
    target=tmp_path/"completed.json"
    target.write_text("[]",encoding="utf8")
    real_replace=Path.replace
    calls=[]
    def replace(src,dest):
        calls.append(dest)
        if len(calls)==1:
            error=PermissionError("temporary lock")
            error.winerror=5
            raise error
        return real_replace(src,dest)
    with patch.object(Path,"replace",replace),patch.object(la.time,"sleep") as sleep:
        la._write_checkpoint(target,["FLUX reference"],Mock())
    assert json.loads(target.read_text())==["FLUX reference"]
    assert len(calls)==2
    sleep.assert_called_once()
    error=PermissionError("permanent denial")
    error.winerror=5
    with patch.object(Path,"replace",side_effect=error),patch.object(la.time,"sleep"):
        with pytest.raises(PermissionError):
            la._write_checkpoint(target,["new"],Mock(),attempts=2)
    assert json.loads(target.read_text())==["FLUX reference"]

def test_cleanup_standalone_material_retains_import_sources_and_other_jobs(tmp_path):
    cache=tmp_path/"LocalAssets"
    folder=cache/("a"*32)
    sibling=cache/("b"*32)
    surface=folder/"surface"
    (surface/"iid").mkdir(parents=True)
    sibling.mkdir()
    (sibling/"SG1024.pt").write_bytes(b"not this job")
    files={}
    for role in ("BaseColor","Roughness","Metallic"):
        source=surface/f"T_Surface_{role}.png"
        source.write_bytes(b"source")
        files[role]=str(source)
    (surface/"iid"/"scratch.png").write_bytes(b"intermediate")
    (surface/"reference.png").write_bytes(b"intermediate")
    (folder/"request.json").write_text("{}")
    (folder/"user_notes.txt").write_text("leave unrelated root files")
    assert la._cleanup_import_cache(cache,folder,files)
    assert sorted(p.name for p in surface.iterdir())==sorted(Path(p).name for p in files.values())
    assert (folder/"request.json").is_file()
    assert (folder/"user_notes.txt").is_file()
    assert (sibling/"SG1024.pt").is_file()


def test_cleanup_preserves_scratch_if_final_source_missing_or_job_outside_cache(tmp_path):
    cache=tmp_path/"LocalAssets"
    folder=cache/("a"*32)
    folder.mkdir(parents=True)
    scratch=folder/"SG1024.pt"
    scratch.write_bytes(b"scratch")
    assert not la._cleanup_import_cache(cache,folder,{"mesh":str(folder/"Static.glb")})
    assert scratch.exists()
    outside=tmp_path/("b"*32)
    outside.mkdir()
    (outside/"SG1024.pt").write_bytes(b"unsafe")
    (outside/"Static.glb").write_bytes(b"mesh")
    assert not la._cleanup_import_cache(cache,outside,{"mesh":str(outside/"Static.glb")})
    assert (outside/"SG1024.pt").exists()

def test_cleanup_lock_does_not_remove_reimport_sources_or_stop_other_cleanup(tmp_path,monkeypatch):
    cache=tmp_path/"LocalAssets"
    folder=cache/("a"*32)
    folder.mkdir(parents=True)
    source=folder/"Static.glb"
    locked=folder/"SG1024.pt"
    other=folder/"raw.npz"
    for p in (source,locked,other):
        p.write_bytes(b"fixture")
    real_unlink=Path.unlink
    def unlink(path,*a,**kw):
        if path==locked:
            raise PermissionError("locked by another process")
        return real_unlink(path,*a,**kw)
    monkeypatch.setattr(Path,"unlink",unlink)
    assert not la._cleanup_import_cache(cache,folder,{"mesh":str(source)})
    assert locked.exists() and source.exists()
    assert not other.exists()


def test_cache_retention_only_evicts_old_and_over_budget_failed_jobs(tmp_path):
    import time
    cache=tmp_path/"LocalAssets"
    now=time.time()
    def entry(letter,state,age,size=20):
        folder=cache/(letter*32)
        folder.mkdir(parents=True)
        (folder/"request.json").write_text("{}")
        (folder/"completed.json").write_text("[]")
        (folder/"scratch.bin").write_bytes(b"x"*size)
        if state:
            (folder/la._CACHE_STATE).write_text(json.dumps({"state":state,"updated":now-age}))
        return folder
    old=entry("a","failed",8*86400)
    over=entry("b","failed",2*86400,2000)
    recent=entry("c","failed",1)
    active=entry("d","working",9*86400)
    published=entry("e","protected",9*86400)
    unknown=entry("f",None,9*86400)
    current=entry("1","failed",10*86400)
    unsafe=entry("2","failed",10*86400)
    (unsafe/"import.json").write_text("{}")
    la._prune_failed_cache(cache,(current,),now=now,max_bytes=1024)
    assert not old.exists() and not over.exists()
    assert all(p.exists() for p in (recent,active,published,unknown,current,unsafe))
    assert not la._discard_cache(cache,published)
    assert la._discard_cache(cache,active)
    assert published.exists()


def test_cache_retention_does_not_follow_redirected_children(tmp_path):
    cache=tmp_path/"LocalAssets"
    folder=cache/("a"*32)
    folder.mkdir(parents=True)
    (folder/"request.json").write_text("{}")
    (folder/"completed.json").write_text("[]")
    la._cache_state(folder,"failed")
    outside=tmp_path/"unrelated"
    outside.mkdir()
    (outside/"keep.txt").write_text("keep")
    try:
        (folder/"redirect").symlink_to(outside,target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation unavailable")
    assert not la._discard_cache(cache,folder)
    assert (outside/"keep.txt").read_text()=="keep"


@pytest.mark.parametrize("side,cap,expected",[(512,2048,512),(900,2048,1024),(1536,2048,2048),(2300,2048,2048),(2300,512,512)])
def test_attached_texture_resolution(tmp_path,side,cap,expected):
    # Other application tests intentionally stub parts of Pillow. Use a
    # fresh interpreter to exercise the real standalone worker.
    import subprocess,sys
    probe=subprocess.run([sys.executable,"-B","-c","from PIL import PngImagePlugin"],capture_output=True,text=True)
    if probe.returncode:
        pytest.skip("PNG support unavailable in test interpreter")
    script = """
import sys
from pathlib import Path
from PIL import Image
from flux_worker import texture_photo
root=Path(sys.argv[1])
side,cap,expected=map(int,sys.argv[2:])
source=root/'source.png'
Image.new('RGB',(side+12,side),(115,93,76)).save(source)
folder=root/'tile'
texture_photo(source,folder,cap)
for name in ('reference.png','T_Surface_BaseColor.png'):
    with Image.open(folder/name) as image:
        assert image.size==(expected,expected)
        assert image.getpixel((0,0))==(115,93,76)
"""
    result=subprocess.run([sys.executable,"-B","-c",script,str(tmp_path),str(side),str(cap),str(expected)],
                          capture_output=True,text=True,cwd=Path(__file__).resolve().parents[1])
    if result.returncode and "ModuleNotFoundError" in result.stderr:
        pytest.skip("Optional worker dependencies unavailable")
    assert result.returncode==0,result.stderr
