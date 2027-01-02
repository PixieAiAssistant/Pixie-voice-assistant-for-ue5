import _boot
import threading
import time
from unittest.mock import patch, Mock
import pytest
import brain_approvals as approvals
import brain_console as console
from job_manager import Job


def start(job, **kw):
    out = []
    t = threading.Thread(target=lambda: out.append(approvals.request(job, 'Provider permission', 'Full command details', **kw)))
    t.start()
    end=time.monotonic()+2
    while not approvals.pending(job) and time.monotonic()<end:
        time.sleep(.005)
    return t,out


def j(i):
    return Job(i,'claude','Test',[],state='running')


def test_exact_request_and_independent_jobs():
    a,b=j(1),j(2)
    t1,o1=start(a); t2,o2=start(b, options={'custom':'allow_session','reject':'deny'})
    r1,r2=approvals.pending(a)[0],approvals.pending(b)[0]
    assert not approvals.resolve(r1.id,b.id,r1.run_number,'allow')
    assert not approvals.resolve(r1.id,a.id,r1.run_number+1,'allow')
    assert not approvals.resolve(r1.id,a.id,r1.run_number,'fake')
    assert approvals.resolve(r2.id,b.id,r2.run_number,'custom')
    assert approvals.resolve(r1.id,a.id,r1.run_number,'deny')
    assert not approvals.resolve(r1.id,a.id,r1.run_number,'allow')
    t1.join(2);t2.join(2)
    assert o1==['deny'] and o2==['custom']
    assert [ev['kind'] for ev in a.events]==['approval_request','approval_result']


@pytest.mark.parametrize('why',['cancel','delete','finished','resume','predicate','timeout'])
def test_no_permission_on_lifecycle_change(why):
    job=j(5); cancel=threading.Event()
    t,out=start(job,timeout=.25 if why=='timeout' else 2,cancel=cancel.is_set)
    req=approvals.pending(job)[0]
    if why=='cancel':job.cancel_requested=True
    elif why=='delete':job.meta['_deleted']=True
    elif why=='finished':job.state='done'
    elif why=='resume':job.run_number+=1
    elif why=='predicate':cancel.set()
    else: time.sleep(.30)
    assert not approvals.resolve(req.id,req.job_id,req.run_number,'allow')
    t.join(2)
    assert out==[None]
    assert not approvals.pending(job)


def test_hidden_native_card_and_drafts():
    import tkinter as tk
    try:
        root=tk.Tk()
    except tk.TclError:
        pytest.skip("Native Tk display unavailable")
    root.withdraw(); a,b=j(101),j(102)
    # Never open an actual user window, invoke providers or load real job data.
    with patch.object(console.BrainConsole,'_jobs',return_value=[a,b]), patch.object(console.status,'refresh'), patch.object(console,'lamp_state',return_value='queued'):
        c=console.BrainConsole(root,'en')
        t,out=start(a)
        c.select(a.id); root.update_idletasks()
        assert c._job_state_key(a)=='approval'
        assert c.approval_details.get('1.0','end-1c')=='Full command details'
        old_button=c.approval_options.winfo_children()[0]
        assert old_button.cget('text')=='Allow once'
        # Tk Canvas defaults to a large requested height. The details container
        # must stay fixed so a minimum-size window cannot hide decision buttons.
        assert not c.approval_details.master.pack_propagate()
        assert int(c.approval_details.master.cget('height')) <= c.px(90)
        assert str(old_button.cget('takefocus')) in ('1','True','true')
        assert old_button.cget('relief')=='flat'
        c.select(b.id)
        # A stale programmatic event from A cannot approve B; A still waits.
        assert approvals.pending(a)
        c._sent(False,'error',None,'message to A',a.id,0)
        assert 'message to A' not in c.input.get('1.0','end')
        c.select(a.id)
        assert 'message to A' in c.input.get('1.0','end')
        c.approval_options.winfo_children()[0].invoke(); t.join(2)
        assert out==['allow']
        c._refresh();assert not c.approval_options.winfo_children()
        assert not c.approval_card.winfo_manager()
        # Rollover while viewing existing transcript: new final entry still rendered.
        a.MAX_EVENTS=3
        a.events.clear(); c.select(a.id)
        for i in range(3):a.add_event('system',f'entry {i}')
        c._render_events(a)
        a.add_event('system','final new event')
        assert len(a.events)==3
        c._render_events(a)
        assert 'final new event' in c.text.get('1.0','end')
        c.win.destroy()
    root.destroy()


def test_translations():
    from localization import UI_LOCALIZATION
    for lang in UI_LOCALIZATION:
        for k in ('brain_state_approval','brain_approval_heading','brain_approval_result','brain_approval_allow_once','brain_approval_allow_session','brain_approval_deny','brain_approval_cancel','brain_approval_expired','brain_approval_send_failed'):
            assert UI_LOCALIZATION[lang][k]


def test_parallel_tool_dots_and_run_boundaries():
    from types import SimpleNamespace
    class Text:
        def __init__(self):self.colors={};self.tags=set()
        def insert(self, _where, _text, tags):
            if isinstance(tags, tuple):self.tags.update(tags)
        def tag_configure(self,tag,**kw):self.colors[tag]=kw['foreground']
        def tag_ranges(self,tag):return tag in self.tags
    c=object.__new__(console.BrainConsole)
    c.text=Text();c._dots=0;c._tool_dots={};c._last_tool_dots={}
    job=SimpleNamespace(run_number=2)
    def put(kind,tool_id=None,run=1,error=False):
        ev={'kind':kind,'text':'test','run_number':run,'error':error}
        if tool_id is not None:ev['tool_id']=tool_id
        c._put_event(job,ev)
    put('tool','A');put('tool','B')
    put('tool_result','A')
    assert c.text.colors['dot1']==console.GREEN and c.text.colors['dot2']==console.VIOLET
    put('tool_result','B',error=True)
    assert c.text.colors['dot2']==console.RED
    put('tool','A',run=2)
    put('tool_result','A',run=1,error=True)
    assert c.text.colors['dot3']==console.VIOLET
    assert c.text.colors['dot1']==console.RED
    put('tool_result','unknown',run=2)
    assert c.text.colors['dot3']==console.VIOLET
    put('tool_result','A',run=2)
    assert c.text.colors['dot3']==console.GREEN
    put('tool',run=2);put('tool_result',run=2,error=True)
    assert c.text.colors['dot4']==console.RED
    # On a transcript rebuild reusing a tag name, pending color is reset.
    c._dots=0;c._tool_dots={};c._last_tool_dots={}
    put('tool','new',run=3)
    assert c.text.colors['dot1']==console.VIOLET
    put('tool_result','A',run=1)
    assert c.text.colors['dot1']==console.VIOLET
