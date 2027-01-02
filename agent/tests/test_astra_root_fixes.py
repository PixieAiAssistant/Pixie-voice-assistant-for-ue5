"""Regression tests for the independent audit's main-loop safety findings."""
import _boot
import asyncio
import logging
import time
import threading
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock,AsyncMock
from test_audit_198 import _from_main
import turn_state


def test_failed_level_switch_blocks_dependent_editor_commands():
    async def scenario():
        ns=_from_main("_dispatch_live_tools")
        tracker=turn_state.ReplyTracker()
        calls=[]
        async def dispatch(name,args):
            calls.append(name)
            return "⚠️ Unsaved changes: level not loaded" if name=="ue_load_level" else "✅ ok"
        promise=Mock(request_id=1)
        promise.blocked.return_value=False
        promise.tool_result.return_value=""
        session=SimpleNamespace(send_tool_response=AsyncMock())
        ns.update(PROMISE_WATCH=promise,REPLY=tracker,ROUTER=SimpleNamespace(dispatch=dispatch,new_request=Mock()),
                  logger=logging.getLogger("test"),_loggable=lambda *a:{},_PLAYBACK_STATE={},
                  pixie_files=SimpleNamespace(live_request=lambda _:nullcontext()),
                  journal=Mock(),pixie_memory=Mock(),types=SimpleNamespace(FunctionResponse=lambda **k:k),
                  turn_state=turn_state)
        batch=SimpleNamespace(function_calls=[SimpleNamespace(name=name,id=str(i),args={})
              for i,name in enumerate(("ue_load_level","ue_delete_actor","ue_save_level"))])
        await ns["_dispatch_live_tools"](session,batch,Mock(),((),""),1)
        assert calls==["ue_load_level"]
        out=session.send_tool_response.call_args.kwargs["function_responses"]
        assert len(out)==3 and all("NOT STARTED" in i["response"]["output"] for i in out[1:])
    asyncio.run(scenario())


def _audio_namespace():
    ns=_from_main("_drain_audio_queue","_enqueue_audio","audio_playback_worker")
    ns.update(asyncio=asyncio,time=time,logger=logging.getLogger("test"),
              _PLAYBACK_STATE={"epoch":0,"turn_playing":True,"flush":False,"suppress":False,"speaking_until":0},
              audio_control=SimpleNamespace(apply_volume=lambda d:d, report_speaking=lambda d:None),
              MODEL_AUDIO_RATE=24000)
    return ns


def test_dead_audio_device_drains_queue_and_limited_buffer():
    async def scenario():
        ns=_audio_namespace()
        q=asyncio.Queue(maxsize=3)
        for i in range(10):ns["_enqueue_audio"](q,b"ab")
        assert q.qsize()==3
        stream=SimpleNamespace(write=Mock(side_effect=OSError("disconnected")))
        await ns["audio_playback_worker"](q,stream,asyncio.Event())
        assert q.empty()
        await asyncio.wait_for(q.join(),1)
        assert stream.write.call_count==1
    asyncio.run(scenario())


def test_stop_waits_for_current_audio_write_before_closing():
    async def scenario():
        ns=_audio_namespace()
        q=asyncio.Queue()
        q.put_nowait(b"ab")
        started=threading.Event()
        release=threading.Event()
        ended=threading.Event()
        def write(data):
            started.set()
            release.wait(2)
            ended.set()
        task=asyncio.create_task(ns["audio_playback_worker"](q,SimpleNamespace(write=write),asyncio.Event()))
        assert await asyncio.to_thread(started.wait,1)
        task.cancel()
        await asyncio.sleep(.02)
        assert not task.done()
        release.set()
        await asyncio.wait_for(task,2)
        assert ended.is_set()
        await asyncio.wait_for(q.join(),1)
    asyncio.run(scenario())


def test_level_switch_barrier_applies_across_tool_batches_until_new_request():
    tracker=turn_state.ReplyTracker()
    tracker.tool_finished("ue_load_level","❌ Unsaved changes")
    assert tracker.editor_context_blocker("ue_delete_actor")=="ue_load_level"
    assert tracker.editor_context_blocker("ue_get_project_context")==""
    assert tracker.editor_context_blocker("ue_load_level")==""
    tracker.tool_finished("ue_load_level","✅ Loaded new map")
    assert tracker.editor_context_blocker("ue_delete_actor")==""
