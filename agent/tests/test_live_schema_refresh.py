import asyncio
from unittest.mock import Mock,AsyncMock
import pytest
from turn_state import ReplyTracker
import live_schema_refresh as refresh


@pytest.mark.parametrize('busy',[
    {'listening':True}, {'jobs_active':True}, {'audio_empty':False},
    {'outgoing_pending':True}, {'assembly_pending':True},
])
def test_idle_defers_while_user_or_background_active(busy):
    reply=ReplyTracker(clock=lambda:20.)
    options=dict(listening=False,jobs_active=False,audio_empty=True,outgoing_pending=False,assembly_pending=False,now=20.)
    options.update(busy)
    assert not refresh.idle({},reply,**options)


def test_idle_requires_completed_quiet_turn_and_no_pending_system_input():
    reply=ReplyTracker(clock=lambda:100.)
    options=dict(listening=False,jobs_active=False,audio_empty=True,outgoing_pending=False,now=100.)
    reply.voice(80.)
    assert not refresh.idle({},reply,**options)
    reply.turn_complete(90.)
    assert refresh.idle({},reply,**options)
    assert not refresh.idle({'system_input_at':95.},reply,**options)
    for key in ('generating','tool_busy','turn_playing','suppress'):
        assert not refresh.idle({key:True},reply,**options)
    assert not refresh.idle({'speaking_until':99.},reply,**options)
    reply.tool_finished('x','ok',now=99.)
    assert not refresh.idle({},reply,**options)
    reply.turn_complete(99.5)
    assert not refresh.idle({},reply,**options)


def test_idle_watch_debounces_and_does_not_close_until_quiet():
    async def case():
        session=Mock(close=AsyncMock())
        stop=asyncio.Event();state={}
        enabled=True; idle_values=iter((False,True,False,True,True,True))
        def quiet():
            value=next(idle_values)
            if not value:
                session.close.assert_not_awaited()
            return value
        result=await refresh.watch(session,stop,state,False,lambda:enabled,quiet,interval=.001)
        assert result and stop.is_set()
        assert state=={'reconnect':True,'reason':'local_schema'}
        session.close.assert_awaited_once()
    asyncio.run(case())


def test_normal_stop_does_not_close_or_change_reconnect_reason():
    async def case():
        session=Mock(close=AsyncMock());stop=asyncio.Event();state={'reason':'go_away'}
        async def natural_stop():
            await asyncio.sleep(.005)
            stop.set()
        result,_=await asyncio.gather(refresh.watch(session,stop,state,True,lambda:True,lambda:True,interval=.001),natural_stop())
        assert not result and state=={'reason':'go_away'}
        session.close.assert_not_awaited()
    asyncio.run(case())


def test_drive_keeps_normal_session_and_drains_only_intentional_refresh():
    async def case():
        stop=asyncio.Event();state={};session=Mock(close=AsyncMock());finished=[]
        async def worker():
            await stop.wait()
            finished.append(True)
        await refresh.drive((worker(),),refresh.watch(session,stop,state,False,lambda:True,lambda:True,interval=.001),drain_timeout=.05)
        assert state['reason']=='local_schema' and finished==[True]
        # Natural completion leaves the watcher cancelled, not another reconnect.
        stop.clear();state.clear();session.close.reset_mock()
        async def normal():
            stop.set()
        await refresh.drive((normal(),),refresh.watch(session,stop,state,False,lambda:True,lambda:True,interval=.001),drain_timeout=.05)
        assert not state
        session.close.assert_not_awaited()
    asyncio.run(case())


def test_proactive_refresh_does_not_discard_conversation_without_current_handle():
    reply=ReplyTracker(clock=lambda:20.)
    assert refresh.context_safe({},reply,{})
    reply.typed(10.)
    reply.turn_complete(12.)
    assert not refresh.context_safe({},reply,{})
    assert not refresh.context_safe({'handle':'old','resumable_now':True,'handle_at':9.},reply,{})
    assert not refresh.context_safe({'handle':'old','resumable_now':False,'handle_at':12.},reply,{})
    assert refresh.context_safe({'handle':'new','resumable_now':True,'handle_at':12.1},reply,{})


def test_assembly_summary_without_remaining_parts_releases_refresh():
    from promise_watch import PromiseWatch
    watch=PromiseWatch()
    watch.user_spoke("Build a cabinet from cubes",typed=True)
    watch.tool_called()
    watch.tool_result("ue_spawn_actor","\u2705 panel")
    assert watch.assembly_pending()
    assert watch.turn_complete()  # preserve first automatic continuation
    assert watch.assembly_pending()
    watch.pixie_said("The cabinet is complete.")
    assert watch.turn_complete() is None  # no new confirmed progress
    assert not watch.assembly_pending()
    # A later successful tool can re-arm, rather than suppress real work.
    watch.tool_called()
    watch.tool_result("ue_spawn_actor","\u2705 door")
    assert watch.assembly_pending()
    assert watch.turn_complete()


def test_assembly_continuation_cap_releases_refresh():
    from promise_watch import PromiseWatch
    watch=PromiseWatch()
    watch.user_spoke("Build a cabinet from cubes",typed=True)
    for i in range(9):
        watch.tool_called()
        watch.tool_result("ue_spawn_actor",f"\u2705 panel {i}")
        assert watch.assembly_pending()
        assert bool(watch.turn_complete()) == (i<8)
    assert not watch.assembly_pending()
