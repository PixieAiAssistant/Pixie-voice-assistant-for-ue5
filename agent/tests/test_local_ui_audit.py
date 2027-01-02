"""Independent audit 26, 35, 36: exact-preview decisions, 8-language states and panel geometry."""
import _boot
import ast
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import Mock,MagicMock,patch

import pytest
import asset_preview
import localization as loc
import pixie_chat
import pill_files

LANGS=("en","ru","uk","es","zh","hi","fr","de")


def test_all_generation_stage_ids_and_locales():
    source=(Path(pill_files.__file__).parent/"local_assets.py").read_text(encoding="utf8")
    calls=[]
    for n in ast.walk(ast.parse(source)):
        if not isinstance(n,ast.Call) or not n.args or not isinstance(n.args[0],ast.Constant) or not isinstance(n.args[0].value,str):continue
        if isinstance(n.func,ast.Name) and n.func.id in ("stage","run_worker") or isinstance(n.func,ast.Attribute) and n.func.attr=="add_progress":
            calls.append(n.args[0].value)
    assert len(set(calls))>=36
    for stage in calls:
        key=pill_files._STAGE_KEYS[stage]
        for lang in LANGS:
            assert key in loc.UI_LOCALIZATION[lang]
            label,pct=pill_files.stage_label(stage,"local_asset",lang)
            assert label==loc._(key,lang)
            assert pct is None
            if lang!="en":
                assert label!=loc._(key,"en"),(stage,lang)


@pytest.mark.parametrize("lang",LANGS)
def test_stage_progress_phase_and_attachment_warnings(lang):
    label,pct=pill_files.stage_label("Direct3D-V3 geometry 50% / 1024 / ~11s","local_asset",lang)
    assert label.startswith(loc._("asset_stage_refine",lang))
    assert pct==50 and "50%" in label and "1024" in label
    assert loc._("asset_stage_seconds",lang,seconds=11) in label
    assert pill_files.stage_label("Importing /Game/Secret","material",lang)[0]==loc._("asset_stage_import",lang)
    assert pill_files.stage_label("C:/some/private/command","local_asset",lang)[0]==loc._("asset_job_working",lang)
    assert pill_files.stage_label("Direct3D-V3 geometry 50%","local_asset",lang,cancelled=True)==(loc._("asset_job_cancel",lang),None)
    assert pill_files.attachment_error(ValueError("Maximum 8 files"),lang)==loc._("attach_limit",lang)


@pytest.mark.parametrize("lang",LANGS)
def test_actual_local_model_card_and_consent_paths_are_localized(lang,tmp_path):
    import local_assets_ui as ui
    root=tmp_path/"eco"
    shell=SimpleNamespace(_lang=lang,data={"local_model_root":str(root)})
    with patch.object(ui,"ctk") as ctk, patch.object(ui,"tk") as tk, patch.object(ui,"theme") as theme, patch("ue_versions.find_uproject",return_value=None), patch.object(ui.ml,"gpu_info",return_value={"profile":"eco"}), patch.object(ui.ml,"ready",return_value=False), patch.object(ui.ml,"resolve_blender",return_value=None), patch.object(ui.ml,"sizes",return_value=(2_000_000_000,4_000_000_000)):
        theme.card_head.return_value=(Mock(),Mock())
        theme._work_area.return_value=(0,0,1920,1080)
        ctk.BooleanVar.return_value.get.return_value=True
        parent=ctk.CTkFrame.return_value.winfo_toplevel.return_value
        parent.winfo_rootx.return_value=100
        parent.winfo_rooty.return_value=100
        parent.winfo_width.return_value=800
        parent.winfo_height.return_value=700
        win=tk.Toplevel.return_value
        win.winfo_reqwidth.return_value=420
        win.winfo_reqheight.return_value=620
        ui.build(MagicMock(),shell)
        assert theme.card_head.call_args.args[2]==loc._("local_asset_title",lang)
        assert ctk.StringVar.call_args_list[0].kwargs["value"]==loc._("local_asset_description",lang)
        theme.switch.call_args.args[2]()
        text=[c.kwargs.get("value","") for c in tk.StringVar.call_args_list]
        assert any(loc._("local_asset_sizes",lang,download="2.00",required="4.00") in v for v in text)
        assert any(loc._("local_asset_eco",lang) in v for v in text)
        assert any(loc._("local_asset_blender_install",lang) in v for v in text)
        labels=[c.kwargs.get("text") for c in ctk.CTkLabel.call_args_list]
        assert loc._("local_asset_terms",lang) in labels
        assert loc._("local_asset_all_terms",lang) in labels
        buttons=[c.args[1] for c in theme.button.call_args_list]
        assert loc._("local_asset_install",lang) in buttons
        assert loc._("local_asset_not_now",lang) in buttons
        assert loc._("local_asset_folder",lang) in buttons
    assert ui.install_progress("12/20 TripoSG 43.2%",lang)=="12/20  "+loc._("local_asset_download",lang,component="TripoSG",percent="43.2")
    assert ui.install_progress("Blender extraction 29%",lang)==loc._("local_asset_unpack",lang,percent="29")
    assert ui.install_progress("local_asset_paused",lang)==loc._("local_asset_paused",lang)


def _intersects(a,b):
    x,y,w,h=a
    xx,yy,ww,hh=b
    return x<xx+ww and xx<x+w and y<yy+hh and yy<y+h


@pytest.mark.parametrize("scale",[1,1.25,1.5,2])
@pytest.mark.parametrize("bounds",[(0,0,1920,1040),(-1920,-80,0,960),(1920,1080,3840,2120)])
@pytest.mark.parametrize("anchor",["top","middle","bottom"])
@pytest.mark.parametrize("chat_open",[False,True])
def test_three_panel_surfaces_fit_without_overlap(scale,bounds,anchor,chat_open):
    left,top,right,bottom=bounds
    pw,ph=round(392*scale),round(52*scale)
    y={"top":top+16,"middle":(top+bottom-ph)//2,"bottom":bottom-ph-1}[anchor]
    pill=(left+30,y,pw,ph)
    chat=(round(420*scale),round(268*scale)) if chat_open else None
    island=(round(346*scale),round(55*scale))
    strip=(round(346*scale),round(34*scale))
    boxes=pill_files.compute_layout(pill,bounds,round(8*scale),chat=chat,strip=strip,island=island)
    assert "strip" in boxes
    if chat_open:assert "chat" in boxes
    elif chat is None:assert "chat" not in boxes
    assert "island" in boxes
    for x,yy,w,h in boxes.values():
        assert x>=left and yy>=top and x+w<=right and yy+h<=bottom
    rects=[pill,*boxes.values()]
    assert all(not _intersects(a,b) for i,a in enumerate(rects) for b in rects[i+1:])


def test_tiny_monitor_degrades_without_overlap():
    bounds=(0,0,640,360)
    pill=(100,160,392,52)
    boxes=pill_files.compute_layout(pill,bounds,8,chat=(420,268),island=(346,210),strip=(346,34))
    assert "chat" in boxes and "strip" in boxes and "island" not in boxes
    rects=[pill,*boxes.values()]
    assert all(not _intersects(a,b) for i,a in enumerate(rects) for b in rects[i+1:])
    for x,y,w,h in boxes.values():
        assert x>=0 and y>=0 and x+w<=640 and y+h<=360


def _wait_request(broker):
    end=time.monotonic()+2
    while time.monotonic()<end:
        req=broker.pending()
        if req:return req
        time.sleep(.005)
    raise AssertionError("preview was not requested")


def test_typed_preview_approval_bound_at_input_not_reconnect(tmp_path,monkeypatch):
    broker=asset_preview.Broker()
    monkeypatch.setattr(asset_preview,"BROKER",broker)
    pixie_chat.clear()
    pixie_chat.take_outgoing()
    try:
        # A typed message entered before any preview must never approve B.
        pixie_chat.submit("confirm generation")
        prior=pixie_chat.take_outgoing()
        assert prior[0].preview_request is None and not prior[0].preview_answered
        with ThreadPoolExecutor() as pool:
            future=pool.submit(broker.wait,tmp_path/"a.png","chair",lambda:None,
                               display_timeout=2,answer_timeout=2)
            a=_wait_request(broker)
            broker.mark_shown(a)
            pixie_chat.submit("confirm generation")
            assert future.result(timeout=3) is True
            queued=pixie_chat.take_outgoing()
            assert queued[0].preview_request is a and queued[0].preview_answered
            future=pool.submit(broker.wait,tmp_path/"b.png","table",lambda:None,
                               display_timeout=2,answer_timeout=2)
            b=_wait_request(broker)
            broker.mark_shown(b)
            pixie_chat.requeue(prior+queued)
            retried=pixie_chat.take_outgoing()
            assert retried[0] is prior[0] and retried[1] is queued[0]
            assert b.answer is None and broker.voice_request() is b
            assert not broker.answer_text(retried[1].preview_request,str(retried[1]))
            assert broker.answer(b,False)
            assert future.result(timeout=3) is False
    finally:
        pixie_chat.clear()
        pixie_chat.take_outgoing()
