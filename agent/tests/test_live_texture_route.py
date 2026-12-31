import asyncio
import time
from types import SimpleNamespace as NS
from unittest.mock import Mock
import pytest
import live_texture_route as lr


def test_answer_is_authoritative_and_unknown_is_conservative():
    assert lr.route_from_answer("one","polished white marble")["route"] == "tile"
    assert lr.route_from_answer("multiple","single stone")["route"] == "unique"
    assert lr.route_from_answer("uncertain","stone")["route"] == "unique"
    assert lr.route_from_answer("not an answer","stone") is None
    assert lr.route_from_answer(None,"stone") is None


def test_idle_prioritizes_user_and_except_own_status():
    reply=Mock();reply.activity_times.return_value=(7.,8.)
    kwargs=dict(audio_empty=True,outgoing_pending=False,now=10.)
    assert lr.dialogue_idle({},reply,**kwargs)
    assert not lr.dialogue_idle({"user_voice_until":10.},reply,**kwargs)
    assert not lr.dialogue_idle({"generating":True},reply,**kwargs)
    assert not lr.dialogue_idle({"tool_busy":1},reply,**kwargs)
    assert not lr.dialogue_idle({"tool_busy":2,"asset_status_busy":1},reply,**kwargs)
    assert lr.dialogue_idle({"tool_busy":1,"asset_status_busy":1},reply,**kwargs)
    assert not lr.dialogue_idle({},reply,audio_empty=False,outgoing_pending=False,now=10.)
    assert not lr.dialogue_idle({},reply,audio_empty=True,outgoing_pending=True,now=10.)
    reply.activity_times.return_value=(9.5,8.)
    assert not lr.dialogue_idle({},reply,**kwargs)


def test_wait_until_dialog_finishes_then_answer():
    async def run():
        start=time.monotonic();calls=[]
        async def classify(image):calls.append(image);return "one"
        answer=await lr.when_idle("x",lambda:time.monotonic()-start>.025,classify,lambda:True,timeout=.2,interval=.005)
        assert answer=="one" and calls==["x"]
    asyncio.run(run())


def test_busy_or_unresponsive_falls_back_and_cancels():
    async def run():
        calls=[];cancelled=[]
        async def classify(image):
            calls.append(image)
            try:await asyncio.sleep(10)
            finally:cancelled.append(True)
        assert await lr.when_idle("x",lambda:False,classify,lambda:True,timeout=.04,interval=.005) is None
        assert not calls
        assert await lr.when_idle("x",lambda:True,classify,lambda:True,timeout=.04,interval=.005) is None
        assert calls==["x"] and cancelled==[True]
        start=time.monotonic()
        assert await lr.when_idle("y",lambda:time.monotonic()-start<.015,classify,lambda:True,timeout=.04,interval=.005) is None
        assert calls==["x","y"] and cancelled==[True,True]
    asyncio.run(run())


def test_broker_cancellation_and_deadline():
    async def run():
        b=lr.Broker();loop=asyncio.get_running_loop()
        async def okay(image,timeout):return "multiple"
        t=b.register(loop,okay)
        assert await asyncio.to_thread(b.request,"x",lambda:None,timeout=.2)=="multiple"
        b.unregister(t)
        assert await asyncio.to_thread(b.request,"x",lambda:None,timeout=.2) is None
        b.expect_live()
        started=time.monotonic()
        assert await asyncio.to_thread(b.request,"x",lambda:None,timeout=.03) is None
        assert time.monotonic()-started>=.028
        async def stuck(image,timeout):await asyncio.sleep(10)
        t=b.register(loop,stuck)
        assert await asyncio.to_thread(b.request,"x",lambda:None,timeout=.03) is None
        def cancelled():raise ValueError("Cancelled")
        with pytest.raises(ValueError,match="Cancelled"):
            await asyncio.to_thread(b.request,"x",cancelled,timeout=.2)
        b.unregister(t)
    asyncio.run(run())


def test_live_uses_one_isolated_tool_call(tmp_path):
    path=tmp_path/"generated.png";path.write_bytes(b"\x89PNG\r\n\x1a\n"+b"fixture")
    sent=[];opened=[]
    class Session:
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def send_client_content(self,**kwargs):sent.append(kwargs)
        async def receive(self):
            yield NS(tool_call=NS(function_calls=[NS(name="record_texture",args={"answer":"one"})]))
    class Live:
        def connect(self,**kwargs):opened.append(kwargs);return Session()
    client=NS(aio=NS(live=Live()))
    assert asyncio.run(lr.classify_live(client,"gemini-live-1",path))=="one"
    assert len(opened)==len(sent)==1 and opened[0]["model"]=="gemini-live-1"
    assert sent[0]["turn_complete"] is True
    assert sent[0]["turns"].parts[0].inline_data.data==path.read_bytes()
    assert sent[0]["turns"].parts[1].text==lr.QUESTION
