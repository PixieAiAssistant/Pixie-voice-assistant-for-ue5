from unittest.mock import Mock,patch

import pytest

from local_assets import _wait_for_stage


def test_recover_at_measured_floor(tmp_path):
    for i in range(6):
        (tmp_path/f"normal_{i}.png").touch()
    progress=Mock()
    def sample(commit,ram=4000):
        return dict(commit_free=commit,available=ram,free=9200)
    args=("GameAsset-Tex","gameasset_worker.py",[tmp_path],7800,Mock(),progress)
    with patch("ml_install.gpu_info",side_effect=[sample(3164),sample(3900,2200),sample(3900)]),patch("local_assets.time.sleep"):
        assert _wait_for_stage(*args)
        assert [c.args[0] for c in progress.call_args_list]==["Waiting for memory","GameAsset-Tex"]
    for i in range(6,10):
        (tmp_path/f"normal_{i}.png").touch()
    with patch("ml_install.gpu_info",return_value=sample(3900)):
        with pytest.raises(ValueError,match="3900/4096"):
            _wait_for_stage(*args,timeout=0)
        check=Mock(side_effect=[None,ValueError("Cancelled")])
        with pytest.raises(ValueError,match="Cancelled"):
            _wait_for_stage(*args[:4],check,progress)


def test_resume_at_interrupted_stage(monkeypatch):
    from pathlib import Path
    from tempfile import TemporaryDirectory
    with TemporaryDirectory(dir=Path.cwd()) as root:
        _resume(Path(root),monkeypatch)


def _resume(tmp_path,monkeypatch):
    import content_tools as ct
    import local_assets as la
    import json,re,sys
    from pathlib import Path
    calls=[]
    class Worker:
        def __init__(self,cmd,**kwargs):
            calls.append(Path(cmd[3]).name)
            self.returncode=0
            if calls[-1]=="view_pipeline.py" and "combine" in cmd:
                (kwargs["cwd"]/"Static.glb").write_bytes(b"fixture final mesh")
            if calls[-1]=="gameasset_worker.py" and calls.count(calls[-1])==1:
                self.returncode=74
                kwargs["stderr"].write(b"System reserve: pack")
                assert json.loads((kwargs["cwd"]/"completed.json").read_text())[-1]=="Visibility"
        def poll(self):return self.returncode
        def __enter__(self):return self
        def __exit__(self,*args):pass
    monkeypatch.setattr("licensing.is_pro_active",lambda:True)
    monkeypatch.setattr("local_materials.enabled",lambda:True)
    monkeypatch.setattr(ct,"_project_dir",lambda:tmp_path)
    monkeypatch.setattr(la,"runtime",lambda:(Path(sys.executable),tmp_path,tmp_path))
    monkeypatch.setattr("ml_install.gpu_info",lambda:dict(free=9000,available=4400,commit_free=5500))
    monkeypatch.setattr(la.subprocess,"Popen",Worker)
    monkeypatch.setattr(la.jobs,"attach_process",lambda *a:True)
    monkeypatch.setattr(la.time,"sleep",lambda s:None)
    result=la.submit(dict(prompt="test",surface="oak",import_to_ue=False))
    job=la.jobs.wait(int(re.search(r"#([0-9]+)",result)[1]))
    assert job.state=="done",job.result
    assert calls.count("gameasset_worker.py")==2
    assert calls.count("flux_worker.py")==2
    assert calls.count("prepare_static.py")==1


@pytest.mark.parametrize("cause",["user","shutdown","gpu_timeout"])
def test_cancel_reason_and_gpu_timeout_preserve_checkpoint(tmp_path,monkeypatch,cause):
    import content_tools as ct
    import local_assets as la
    import json,sys,time,subprocess
    from pathlib import Path
    from collections import deque
    from types import SimpleNamespace
    calls=[]
    progress=deque()
    job=SimpleNamespace(cancel_requested=False,cancel_reason="",created=time.time(),
                        progress=progress,add_progress=progress.append)
    class Worker:
        returncode=0
        def __init__(self,cmd,**kwargs):
            calls.append(tuple(cmd))
            if len(calls)==2:
                job.cancel_requested=True
                job.cancel_reason=cause
        def poll(self):return self.returncode
        def __enter__(self):return self
        def __exit__(self,*args):pass
    def gpu():
        if cause=="gpu_timeout" and calls:
            raise subprocess.TimeoutExpired(["nvidia-smi"],6)
        return dict(free=10000,available=6000,commit_free=7500)
    monkeypatch.setattr("licensing.is_pro_active",lambda:True)
    monkeypatch.setattr("local_materials.enabled",lambda:True)
    monkeypatch.setattr(ct,"_project_dir",lambda:tmp_path)
    monkeypatch.setattr(la,"runtime",lambda:(Path(sys.executable),tmp_path,tmp_path))
    monkeypatch.setattr("ml_install.gpu_info",gpu)
    monkeypatch.setattr(la.subprocess,"Popen",Worker)
    monkeypatch.setattr(la.jobs,"attach_process",lambda *a:True)
    submit=Mock(return_value=Mock(id=42))
    monkeypatch.setattr(la.jobs,"submit",submit)
    la.submit(dict(prompt="test",surface="oak",import_to_ue=False))
    ok,summary=submit.call_args.args[2](job)
    assert not ok
    cache=tmp_path/"Saved/PixieGenerated/LocalAssets"
    if cause=="user":
        assert summary=="Cancelled by user"
        assert not list(cache.iterdir())
    else:
        folder=next(cache.iterdir())
        assert "Resume ID "+folder.name in summary
        assert json.loads((folder/"completed.json").read_text())==["FLUX reference"]
        assert la._cache_state(folder)["state"]=="failed"
        assert ("Interrupted" in summary)==(cause=="shutdown")
