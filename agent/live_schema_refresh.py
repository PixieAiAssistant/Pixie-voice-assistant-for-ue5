"""Conservative, process-local Live schema refresh; never restarts the agent.

Gemini Live describes tools at connection setup. The normal reconnect loop
already rebuilds those descriptions. We only accelerate that reconnect when
Pixie is muted and no voice/text/model/tool/background work is in flight.
"""
import asyncio
import time


QUIET_SECONDS = 8.0


def idle(playback, reply, *, listening, jobs_active, audio_empty, outgoing_pending,
         assembly_pending=False, now=None):
    now = time.monotonic() if now is None else now
    if (listening or jobs_active or not audio_empty or outgoing_pending or assembly_pending
            or playback.get("tool_busy") or playback.get("generating")
            or playback.get("turn_playing") or playback.get("suppress")
            or playback.get("voice_sending")):
        return False
    if now < max(playback.get("speaking_until",0)+1.2,playback.get("user_voice_until",0)):
        return False
    last, complete = reply.activity_times()
    last = max(last,playback.get("system_input_at",float("-inf")))
    return complete >= last and now-max(last,complete) >= QUIET_SECONDS



def context_safe(session_state, reply, playback):
    """Never voluntarily abandon a spoken/typed turn without a fresh resumable handle."""
    last,complete=reply.activity_times()
    last=max(last,playback.get("system_input_at",float("-inf")))
    if max(last,complete)==float("-inf"):
        return True  # no conversation yet
    return bool(session_state.get("handle") and session_state.get("resumable_now")
                and session_state.get("handle_at",float("-inf"))>=max(last,complete-.1))


async def watch(session, stop_event, session_state, initial_enabled, read_enabled,
                is_idle, *, interval=.5, stable_checks=3, close_timeout=5.0):
    """Debounced config change triggers only a quiet reconnect, never a new agent.

    Return True only for a deliberate local-schema refresh. Natural disconnects
    and config-read errors leave the existing reconnect behavior alone.
    """
    close=getattr(session,"close",None)
    if not callable(close):
        return False
    stable=0
    while not stop_event.is_set():
        await asyncio.sleep(interval)
        if stop_event.is_set():
            return False
        try:
            changed=read_enabled()!=initial_enabled
            quiet=changed and is_idle()
        except Exception:
            stable=0
            continue
        stable=stable+1 if quiet else 0
        if stable<stable_checks:
            continue
        # All checks and stop_event.set happen in the same asyncio tick. Input
        # senders preserve anything newly queued until the replacement session.
        session_state.update(reconnect=True,reason="local_schema")
        stop_event.set()
        try:
            await asyncio.wait_for(close(),timeout=close_timeout)
        except Exception:
            pass   # drive() ensures quiet tasks cannot hold the reconnect forever.
        return True
    return False


async def drive(coroutines, refresh_coroutine, *, drain_timeout=3.0):
    """Run the existing session tasks and accelerate only on a deliberate refresh."""
    group=asyncio.gather(*coroutines)
    watcher=asyncio.create_task(refresh_coroutine)
    try:
        done,_=await asyncio.wait((group,watcher),return_when=asyncio.FIRST_COMPLETED)
        if watcher in done and watcher.result():
            # The close normally ends the receive loop and all other tasks see
            # stop_event. A stuck close/receive cannot prevent the reconnect.
            try:
                await asyncio.wait_for(group,timeout=drain_timeout)
            except asyncio.TimeoutError:
                pass
        else:
            await group
    finally:
        if not watcher.done():
            watcher.cancel()
        await asyncio.gather(watcher,return_exceptions=True)