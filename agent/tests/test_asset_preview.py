from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import time
import pytest
import asset_preview as ap


def wait_request(broker):
    end=time.monotonic()+2
    while time.monotonic()<end:
        req=broker.pending()
        if req is not None:
            return req
        time.sleep(.005)
    raise AssertionError("preview was not requested")


@pytest.mark.parametrize("decision",[True,False])
def test_review_waits_for_visible_explicit_decision(tmp_path,decision):
    broker=ap.Broker()
    with ThreadPoolExecutor() as pool:
        future=pool.submit(broker.wait,tmp_path/"preview.png","chair",lambda:None,
                           display_timeout=2,answer_timeout=2)
        req=wait_request(broker)
        assert not broker.answer(req,True)
        assert not future.done()
        assert broker.announcement() is None
        assert broker.mark_shown(req)
        assert broker.announcement() is req
        assert broker.announcement() is None
        assert broker.answer(req,decision)
        assert future.result(timeout=3) is decision
        assert broker.pending() is None
        assert not broker.answer(req,True)


def test_voice_only_actual_scoped_full_response(tmp_path):
    broker=ap.Broker()
    with ThreadPoolExecutor() as pool:
        future=pool.submit(broker.wait,tmp_path/"preview.png","chair",lambda:None,
                           display_timeout=2,answer_timeout=2)
        req=wait_request(broker)
        broker.mark_shown(req)
        broker.announcement()
        assert not broker.answer_text(req,"yes, but change the legs")
        assert not broker.answer_text(req,"yes")
        assert not broker.answer_text(None,"confirm generation")
        assert not future.done()
        assert broker.answer_text(req,"confirm generation")
        assert future.result(timeout=3) is True


def test_preview_timeout_fails_closed(tmp_path):
    broker=ap.Broker()
    with pytest.raises(ValueError,match="not started"):
        broker.wait(tmp_path/"preview.png","chair",lambda:None,display_timeout=.01)
    assert broker.pending() is None
    with ThreadPoolExecutor() as pool:
        future=pool.submit(broker.wait,tmp_path/"preview.png","chair",lambda:None,
                           display_timeout=2,answer_timeout=.01)
        broker.mark_shown(wait_request(broker))
        with pytest.raises(ValueError,match="timed out"):
            future.result(timeout=3)
    assert broker.pending() is None


def test_cancel_removes_pending_preview(tmp_path):
    from threading import Event
    broker=ap.Broker()
    cancel=Event()
    def check():
        if cancel.is_set():
            raise ValueError("cancelled")
    with ThreadPoolExecutor() as pool:
        future=pool.submit(broker.wait,tmp_path/"preview.png","chair",check)
        req=wait_request(broker)
        broker.mark_shown(req)
        cancel.set()
        with pytest.raises(ValueError,match="cancelled"):
            future.result(timeout=3)
        assert not broker.answer(req,True)


def test_identity_binds_both_preview_and_cutout(tmp_path):
    preview=tmp_path/"reference-original.png"
    cut=tmp_path/"cut.png"
    preview.write_bytes(b"preview")
    cut.write_bytes(b"cut")
    path,first=ap.reference_identity(tmp_path)
    assert path==preview
    cut.write_bytes(b"other cut")
    assert ap.reference_identity(tmp_path)[1]!=first
    preview.write_bytes(b"other preview")
    assert ap.reference_identity(tmp_path)[1]["sha256"]!=first["sha256"]

@pytest.mark.parametrize("kind",["object","texture"])
def test_iterative_review_edits_the_current_image_and_only_commits_approval(tmp_path,monkeypatch,kind):
    root=tmp_path/"job"
    target=root if kind=="object" else root/"surface"
    target.mkdir(parents=True)
    visible="reference-original.png" if kind=="object" else "T_Surface_BaseColor.png"
    other="cut.png" if kind=="object" else "reference.png"
    (target/visible).write_bytes(b"version0")
    (target/other).write_bytes(b"companion0")
    decisions=iter([ap.Revision("remove beard"),ap.Revision("make material darker"),True])
    shown=[]
    def wait(image,prompt,check,**kw):
        assert kw["kind"]==kind
        shown.append(image.read_bytes())
        assert (target/visible).read_bytes()==b"version0"
        return next(decisions)
    monkeypatch.setattr(ap.BROKER,"wait",wait)
    edits=[]
    def revise(image,destination,instruction):
        edits.append((image.read_bytes(),instruction))
        destination.mkdir(parents=True,exist_ok=True)
        n=len(edits)
        (destination/visible).write_bytes(f"version{n}".encode())
        (destination/other).write_bytes(f"companion{n}".encode())
    def write(path,data):
        import json
        path.write_text(json.dumps(data))
    result=ap.review_loop(root,target,"fixture",kind,revise,lambda:None,write,lambda _:None)
    assert shown==[b"version0",b"version1",b"version2"]
    assert edits==[(b"version0","remove beard"),(b"version1","make material darker")]
    assert result==["remove beard","make material darker"]
    assert (target/visible).read_bytes()==b"version2"
    assert (target/other).read_bytes()==b"companion2"
    assert ap.review_loop(root,target,"fixture",kind,revise,lambda:None,write,lambda _:None,downstream_started=True)==result
    assert len(edits)==2 and len(shown)==3


def test_failed_revision_resumes_same_input_and_cancel_does_not_commit(tmp_path,monkeypatch):
    folder=tmp_path/"job";folder.mkdir()
    (folder/"reference-original.png").write_bytes(b"original")
    (folder/"cut.png").write_bytes(b"cut")
    monkeypatch.setattr(ap.BROKER,"wait",lambda *a,**k:ap.Revision("remove beard"))
    def write(path,data):
        import json
        path.write_text(json.dumps(data))
    def fail(image,destination,instruction):
        assert image.read_bytes()==b"original"
        destination.mkdir(parents=True,exist_ok=True)
        (destination/"reference-original.png").write_bytes(b"partial")
        raise ValueError("fixture failed")
    with pytest.raises(ValueError,match="fixture failed"):
        ap.review_loop(folder,folder,"David","object",fail,lambda:None,write,lambda _:None)
    assert (folder/"reference-original.png").read_bytes()==b"original"
    def success(image,destination,instruction):
        assert image.read_bytes()==b"original" and instruction=="remove beard"
        (destination/"reference-original.png").write_bytes(b"revised")
        (destination/"cut.png").write_bytes(b"new-cut")
    monkeypatch.setattr(ap.BROKER,"wait",lambda *a,**k:False)
    with pytest.raises(ValueError,match="Reference rejected"):
        ap.review_loop(folder,folder,"David","object",success,lambda:None,write,lambda _:None)
    assert (folder/"reference-original.png").read_bytes()==b"original"
    assert not (folder/"preview-approved.json").exists()


def test_voice_revision_requires_actual_input_for_current_visible_preview(tmp_path):
    broker=ap.Broker()
    with ThreadPoolExecutor() as pool:
        future=pool.submit(broker.wait,tmp_path/"preview.png","David",lambda:None,display_timeout=2,answer_timeout=2)
        req=wait_request(broker)
        broker.mark_shown(req)
        assert not broker.revise_voice("remove the beard")
        assert not broker.answer_text(req,"There is a beard; please remove it")
        assert broker.revise_voice("Remove the beard, retain the pose.")
        assert future.result(timeout=3)==ap.Revision("Remove the beard, retain the pose.")
        assert not broker.revise_voice("change again")

def test_all_review_strings_use_project_localization():
    import localization as loc
    languages=set(loc.UI_LOCALIZATION)
    assert languages==set(loc._ASSET_PREVIEW)
    keys=set(loc._ASSET_PREVIEW["en"])
    assert {"asset_preview_object_title","asset_preview_texture_title","asset_preview_hint",
            "asset_preview_placeholder","asset_preview_revise","asset_preview_cancel",
            "asset_preview_generate","asset_preview_apply","asset_preview_wait"}<=keys
    for language in languages:
        assert set(loc._ASSET_PREVIEW[language])==keys
        for key in keys:
            value=loc._(key,language)
            assert value==loc._ASSET_PREVIEW[language][key] and value.strip()
            assert value!=key


@pytest.mark.parametrize("language",["en","ru","uk","es","zh","hi","fr","de"])
@pytest.mark.parametrize("decision",[True,False])
def test_localized_explicit_preview_voice_decisions(tmp_path,language,decision):
    from localization import _
    broker=ap.Broker()
    with ThreadPoolExecutor() as pool:
        future=pool.submit(broker.wait,tmp_path/"preview.png","fixture",lambda:None,
                           display_timeout=2,answer_timeout=2)
        req=wait_request(broker)
        broker.mark_shown(req)
        key="asset_preview_voice_confirm" if decision else "asset_preview_voice_cancel"
        assert broker.answer_text(req,_(key,language))
        assert future.result(timeout=3) is decision


def test_stale_preview_text_cannot_approve_revised_image(tmp_path):
    broker=ap.Broker()
    with ThreadPoolExecutor() as pool:
        first=pool.submit(broker.wait,tmp_path/"a.png","chair",lambda:None,
                          display_timeout=2,answer_timeout=2)
        a=wait_request(broker);broker.mark_shown(a)
        assert broker.revise(a,"make the legs shorter")
        assert first.result(timeout=3)==ap.Revision("make the legs shorter")
        second=pool.submit(broker.wait,tmp_path/"b.png","chair",lambda:None,
                           display_timeout=2,answer_timeout=2)
        b=wait_request(broker);broker.mark_shown(b)
        assert b is not a
        assert not broker.answer_text(a,"confirm generation")
        assert not second.done()
        assert broker.answer_text(b,"confirm generation")
        assert second.result(timeout=3) is True
