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
