import _boot

import asyncio
import concurrent.futures
import threading
import time
from pathlib import Path
from unittest import mock
from types import SimpleNamespace

import pytest
import claude_tools as ct
import openrouter_agent as orr
import openrouter_setup as setup
import claude_agent as ca
import cli_brains
import pixie_files
from job_manager import Job, JobManager
from resource_locks import LockManager
from tool_router import ToolRouter
from test_openrouter import FakeHttp, chat_reply, tool_call


def test_old_queued_tool_cannot_run_after_cancel_and_resume():
    async def scenario():
        locks=LockManager()
        jm=JobManager(locks)
        r=ToolRouter(lock_manager=locks, job_manager=jm)
        calls=[]
        r.register("ue_delete_actor", lambda args: calls.append(args) or "done")
        pool=concurrent.futures.ThreadPoolExecutor(max_workers=1)
        loop=asyncio.get_running_loop()
        loop.set_default_executor(pool)
        blocked=threading.Event()
        end=threading.Event()
        occupying=loop.run_in_executor(None, blocked.wait)
        job=jm.submit("codex","old",lambda j: (False,"stopped") if not end.wait(3) else (False,"stopped"))
        owner=job.owner
        queued=asyncio.create_task(r.dispatch("ue_delete_actor",{"actor":"A"},owner))
        try:
            for _ in range(100):
                if r._inflight:
                    break
                await asyncio.sleep(.01)
            assert r._inflight
            jm.cancel(job.id)
            end.set()
            assert jm.wait(job.id,2).state=="cancelled"
            ready=threading.Event()
            jm.resume(job.id,lambda j: (ready.wait(3),"new"))
            assert job.owner!=owner and not jm.is_active_owner(owner)
            blocked.set()
            result=await asyncio.wait_for(queued,3)
            assert result.startswith("\u274c"), result
            assert calls==[]
            ready.set()
            jm.wait(job.id,2)
        finally:
            blocked.set()
            end.set()
            jm.shutdown(timeout=1)
            await occupying
            pool.shutdown(wait=True)
    asyncio.run(scenario())


@pytest.mark.parametrize("name,args",[
    ("execute_unreal_python",{"script":"edit()"}),
    ("ue_import",{"source":"test.fbx"}),
    ("unreal_mcp",{"action":"call","tool":"test"}),
    ("ue_bp_components",{"action":"add","blueprint_path":"/Game/BP"}),
])
def test_all_background_tools_merge_identical_inflight_timeout(name,args):
    locks=LockManager()
    jm=JobManager(locks)
    r=ToolRouter(lock_manager=locks,job_manager=jm)
    jm.is_active_owner=lambda owner: True
    entered=threading.Event()
    release=threading.Event()
    calls=[]
    def slow(args):
        calls.append(args)
        entered.set()
        release.wait(5)
        return "\u274c editor failed"
    r.register(name,slow)
    loop=asyncio.new_event_loop()
    thread=threading.Thread(target=loop.run_forever,daemon=True)
    thread.start()
    timer=None
    try:
        assert "no reply" in r.call_from_thread(loop,name,args,"codex:21",timeout=.1)
        assert entered.wait(1)
        timer=threading.Timer(.2,release.set)
        timer.start()
        response=r.call_from_thread(loop,name,args,"codex:21",timeout=3)
        assert response.startswith("\u274c DUPLICATE FAILED")
        assert len(calls)==1
    finally:
        release.set()
        if timer: timer.join(1)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(3)
        loop.close()


def test_shutdown_reason_does_not_schedule_queued_job():
    jm=JobManager(LockManager())
    seen=[]
    def run(job):
        deadline=time.monotonic()+2
        while not job.cancel_requested and time.monotonic()<deadline:
            time.sleep(.005)
        seen.append(job.cancel_reason)
        return False,"Resume ID abc"
    first=jm.submit("codex","first",run)
    second=jm.submit("codex","second",lambda job: seen.append("ran") or (True,"x"))
    jm.shutdown(timeout=3)
    assert seen==["shutdown"]
    assert first.state=="failed" and first.result=="Resume ID abc"
    assert second.state=="failed" and second.cancel_reason=="shutdown"


def test_finished_report_is_removed_even_if_requeued_and_console_is_private():
    jm=JobManager(LockManager())
    direct=jm.submit("codex","private",lambda j:(True,"private payload"),announce=False,meta={"direct":True})
    jm.wait(direct.id)
    assert jm.take_announcements()==[] and jm.take_notes()==[]
    voice=jm.submit("claude","public",lambda j:(True,"voice payload"))
    jm.wait(voice.id)
    notes=jm.take_announcements()
    assert len(notes)==1 and "voice payload" in notes[0]
    jm.delete(voice.id)
    jm.requeue_announcements(notes)
    assert jm.take_announcements()==[]
    silent=jm.submit("shell","silent",lambda j:(True,"silent payload"),announce=False)
    jm.wait(silent.id)
    jm.delete(silent.id)
    assert jm.take_notes()==[]


def test_openrouter_key_unchanged_after_tool_failure(tmp_path):
    cfg={"openrouter_api_key":"synthetic-key","openrouter_model":"model"}
    http=FakeHttp(chat_reply(None,tool_calls=[tool_call("read_file",{"path":"missing.txt"})]),chat_reply("done"))
    job=Job(2,"openrouter","test",[])
    with mock.patch.dict("os.environ",{"OPENROUTER_API_KEY":""}), mock.patch.object(orr,"_urlopen",http), mock.patch.object(orr.Toolbox,"call",return_value="\u274c read failed"):
        ok,text=orr.run_task(job,"model","task",cfg,str(tmp_path),None)
    assert ok,text
    assert len(http.requests)==2 and http.auth(0)==http.auth(1)=="Bearer synthetic-key"


def test_openrouter_closes_all_tool_ids_when_batch_stops(tmp_path):
    cfg={"openrouter_api_key":"synthetic-key","openrouter_model":"model"}
    http=FakeHttp(chat_reply(None,tool_calls=[tool_call("generate_asset",{},"first"),tool_call("ue_delete_actor",{},"second")]))
    job=Job(2,"openrouter","test",[])
    with mock.patch.dict("os.environ",{"OPENROUTER_API_KEY":""}), mock.patch.object(orr,"_urlopen",http), mock.patch.object(orr.Toolbox,"call",return_value="\u274c error") as call:
        ok,text=orr.run_task(job,"model","task",cfg,str(tmp_path),None)
    assert not ok and call.call_count==1
    history=job.meta["_messages"]
    assert [m["tool_call_id"] for m in history if m["role"]=="tool"]==["first","second"]
    assert "Not executed" in history[-1]["content"]


@pytest.mark.parametrize("reason,content",[("error",None),("content_filter",None),("length","partial"),("stop",None)])
def test_openrouter_unfinished_or_empty_is_not_success(tmp_path,reason,content):
    cfg={"openrouter_api_key":"synthetic-key","openrouter_model":"model"}
    http=FakeHttp(chat_reply(content,finish_reason=reason))
    with mock.patch.dict("os.environ",{"OPENROUTER_API_KEY":""}), mock.patch.object(orr,"_urlopen",http):
        ok,text=orr.run_task(Job(2,"openrouter","test",[]),"model","task",cfg,str(tmp_path),None)
    assert not ok and "Incomplete result" in text


def test_console_resume_refreshes_key_and_limit_and_does_not_store_key():
    jm=JobManager(LockManager())
    config={"heavy_provider":"openrouter","openrouter_api_key":"first-key","openrouter_max_cost_usd":1.5}
    calls=[]
    def runner(job,model,prompt,cfg,cwd,endpoint,dirs,history=None):
        calls.append((cfg["openrouter_api_key"],cfg["openrouter_max_cost_usd"]))
        job.meta["_messages"]=[{"role":"user","content":"task"}]
        return True,"done"
    with mock.patch.dict(ct._console,clear=True):
        ct.configure_console(config=lambda:config,jobs=jm,context=lambda:{},mcp=lambda:None)
        with mock.patch.object(ct,"_status",return_value=(SimpleNamespace(model="m",code="ready"),None)),mock.patch.object(orr,"run_task",runner):
            ok,_,job=ct.console_send("go",provider="openrouter")
            assert ok
            jm.wait(job.id)
            assert "first-key" not in repr(job.meta)
            config.update(openrouter_api_key="second-key",openrouter_max_cost_usd=.1)
            assert ct.console_send("continue",job.id)[0]
            jm.wait(job.id)
    assert calls==[("first-key",1.5),("second-key",.1)]
    assert "second-key" not in repr(job.meta)


def test_explicit_provider_never_uses_stand_in():
    jm=JobManager(LockManager())
    with mock.patch.object(ct,"start_task",return_value="not ready") as start, mock.patch.object(ct,"_status",return_value=(SimpleNamespace(code="ready"),None)):
        result=ct.delegate({"provider":"claude","task":"Use Claude, do not switch providers."},config={"heavy_provider":"claude"},jobs=jm,context=lambda:{})
    assert result=="not ready" and start.call_count==1


def test_cancelling_job_refuses_console_message():
    jm=JobManager(LockManager())
    stop=threading.Event()
    job=jm.submit("codex","cancelled",lambda j:(stop.wait(3),"done"))
    try:
        jm.cancel(job.id)
        with mock.patch.dict(ct._console,clear=True):
            ct.configure_console(config=lambda:{},jobs=jm,context=lambda:{},mcp=lambda:None)
            ok,info,_=ct.console_send("do it",job.id)
        assert not ok and "stopping" in info and not job.inbox
    finally:
        stop.set()
        jm.wait(job.id,3)


def test_saved_openrouter_key_never_validates_different_effective_key():
    page=SimpleNamespace(_checking=True,_config={},_key_form_open=True,
                         _key_check_failed=mock.Mock(),_apply_status=mock.Mock(),
                         _render=mock.Mock(),_refresh_status=mock.Mock())
    with mock.patch.dict("os.environ",{"OPENROUTER_API_KEY":"environment-key"}), mock.patch.object(setup,"update_config"), mock.patch.object(setup,"load_config",return_value={"openrouter_api_key":"new-key"}), mock.patch.object(orr,"check_status") as check:
        setup.OpenRouterSetupPage._key_check_done(page,"new-key",{}, {})
    page._refresh_status.assert_called_once()
    check.assert_not_called()


@pytest.mark.parametrize("text",[
    "Send Codex only brief.md",
    "\u041e\u0442\u043f\u0440\u0430\u0432\u044c Codex \u0442\u043e\u043b\u044c\u043a\u043e brief.md",
    "\u041d\u0430\u0434\u0456\u0448\u043b\u0438 Codex \u043b\u0438\u0448\u0435 brief.md",
    "Env\u00eda a Codex solo brief.md",
    "\u53d1\u9001\u7ed9Codex\u53ea\u6709 brief.md",
    "Codex \u0915\u094b \u0915\u0947\u0935\u0932 brief.md \u092d\u0947\u091c\u094b",
    "Envoie \u00e0 Codex seulement brief.md",
    "Sende Codex nur brief.md",
])
def test_attachments_exact_subset_in_supported_languages(tmp_path,text):
    brief=tmp_path/"brief.md"; brief.write_text("test")
    budget=tmp_path/"budget.pdf"; budget.write_text("test")
    with pixie_files.live_request(((brief,budget),text)):
        handoff=pixie_files.handoff("codex","inspect selected file")
    assert str(brief).replace("\\","\\\\") in handoff
    assert "budget.pdf" not in handoff


@pytest.mark.parametrize("text",[
    "Send Codex only the text of the task, keep attachments local",
    "Send this to Codex",
    "Send all files to Codex, do not send budget.pdf",
])
def test_ambiguous_or_excluded_attachments_not_shared(tmp_path,text):
    brief=tmp_path/"brief.md"; brief.write_text("test")
    budget=tmp_path/"budget.pdf"; budget.write_text("test")
    with pixie_files.live_request(((brief,budget),text)), pytest.raises(ValueError):
        pixie_files.handoff("codex","inspect")


def test_timeout_kill_does_not_mark_another_process():
    old=mock.Mock(); old.poll.return_value=None
    new=mock.Mock(); job=Job(1,"codex","test",[]); job.proc=new
    finished=threading.Event()
    with mock.patch("job_manager.kill_tree") as kill:
        ca._timeout_kill(job,old,finished)
    assert not finished.is_set()
    kill.assert_not_called()
