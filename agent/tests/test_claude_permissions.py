import _boot
import json, subprocess, sys, threading, time
from unittest import mock
import brain_approvals as approvals
import claude_agent as ca
from job_manager import Job

PROVIDER = r'''
import json, sys, time
mode = sys.argv[1]
def send(d): print(json.dumps(d), flush=True)
def ask(rid, command):
    send(dict(type="control_request", request_id=rid, request=dict(subtype="can_use_tool", tool_name="Bash", input={"command":command}, permission_suggestions=[{"type":"setMode","mode":"bypassPermissions"}])))
assert json.loads(sys.stdin.readline())["type"] == "user"
send(dict(type="system", subtype="init", session_id="native-session"))
ask("first", "echo test")
if mode == "cancel":
    time.sleep(.6)
    send(dict(type="control_cancel_request", request_id="first"))
    ask("second", "echo second")
responses, texts = [], []
while True:
    line = sys.stdin.readline()
    if not line: break
    msg=json.loads(line)
    if msg["type"]=="control_response":
        responses.append(msg["response"])
        if mode not in ("interleaved","incomplete_followup") or texts: break
    elif msg["type"]=="user":
        texts.append(msg["message"]["content"][0]["text"])
        if responses: break
for _ in range(1 if mode=="incomplete_followup" else 1+len(texts)):
    send(dict(type="result", subtype="success", result=json.dumps([responses,texts]), session_id="native-session"))
'''

def wait_pending(job, count=1, timeout=5):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        p=approvals.pending(job)
        if len(p)==count: return p
        time.sleep(.025)
    raise AssertionError(f"pending approvals: {approvals.pending(job)}")

def start(mode):
    j=Job(605,"claude","test",[])
    j.state="running"
    result=[]
    def popen(cmd, **kw):
        assert cmd[cmd.index("--permission-prompt-tool")+1]=="stdio"
        assert "--allowedTools" not in cmd
        return subprocess.Popen([sys.executable,"-u","-c",PROVIDER,mode], **kw)
    t=threading.Thread(target=lambda: result.append(ca.run_task(j,"claude","prompt", {"claude_stream_input":False,"claude_timeout_min":.2},"",None,popen=popen)),daemon=True)
    t.start()
    return j,t,result

def finish(t,result):
    t.join(8)
    assert not t.is_alive(), "test provider hung waiting for native response"
    assert result[0][0], result
    return json.loads(result[0][1])

def test_native_permission_approve_once_and_interleaved_user_message():
    j,t,result=start("interleaved")
    p=wait_pending(j)[0]
    assert 'echo test' in p.details and dict(p.options)=={"allow":"allow_once","deny":"deny"}
    j.inbox.append("yes do it")
    time.sleep(.1)
    assert approvals.pending(j)[0].id==p.id
    assert approvals.resolve(p.id,j.id,j.run_number,"allow")
    assert not approvals.resolve(p.id,j.id,j.run_number,"deny")
    responses,texts=finish(t,result)
    assert responses==[{"request_id":"first","subtype":"success","response":{"behavior":"allow","updatedInput":{"command":"echo test"}}}]
    assert texts==["Message from the user (typed in the Pixie console): yes do it"]
    assert j.meta["session_id"]=="native-session"

def test_native_permission_explicit_denial():
    j,t,result=start("deny")
    p=wait_pending(j)[0]
    assert approvals.resolve(p.id,j.id,j.run_number,"deny")
    responses,_=finish(t,result)
    assert responses[0]["response"]["behavior"]=="deny"

def test_provider_cancel_rejects_stale_click_and_next_request_is_independent():
    j,t,result=start("cancel")
    first=wait_pending(j)[0]
    deadline=time.monotonic()+4
    while time.monotonic()<deadline:
        p=approvals.pending(j)
        if p and p[0].id!=first.id and len(p)==1: break
        time.sleep(.03)
    else: raise AssertionError("cancelled request did not disappear")
    assert "echo second" in p[0].details
    assert not approvals.resolve(first.id,j.id,j.run_number,"allow")
    assert approvals.resolve(p[0].id,j.id,j.run_number,"deny")
    responses,_=finish(t,result)
    assert len(responses)==1 and responses[0]["request_id"]=="second"
    assert responses[0]["response"]["behavior"]=="deny"

def test_broker_timeout_and_invalid_answer_fail_closed():
    for value in (None,"allow_session","yes"):
        with mock.patch.object(approvals,"request",return_value=value):
            j,t,result=start("deny")
            responses,_=finish(t,result)
            assert responses[0]["response"]["behavior"]=="deny"

def test_job_cancel_with_pending_permission_never_grants_late_click():
    from job_manager import kill_tree
    j,t,result=start("deny")
    p=wait_pending(j)[0]
    j.cancel_requested=True
    assert not approvals.resolve(p.id,j.id,j.run_number,"allow")
    kill_tree(j.proc)
    t.join(8)
    assert not t.is_alive()
    assert result==[(False,"cancelled by the user")]
    assert not approvals.pending(j)


def test_parallel_tool_results_carry_provider_tool_id():
    p=ca.StreamParser()
    p.feed(json.dumps({"type":"assistant","message":{"content":[
        {"type":"tool_use","id":"tool_A","name":"Read","input":{"file_path":"A"}},
        {"type":"tool_use","id":"tool_B","name":"Read","input":{"file_path":"B"}}]}}))
    p.feed(json.dumps({"type":"user","message":{"content":[
        {"type":"tool_result","tool_use_id":"tool_B","content":"B failed","is_error":True},
        {"type":"tool_result","tool_use_id":"tool_A","content":"A succeeded"}]}}))
    assert [(kind,extra["tool_id"]) for kind,_,extra in p.events]==[
        ("tool","tool_A"),("tool","tool_B"),("tool_result","tool_B"),("tool_result","tool_A")]
    assert p.events[2][2]["error"] and not p.events[3][2]["error"]

def test_result_only_native_success_is_success():
    p=ca.StreamParser()
    p.feed(json.dumps({"type":"result","result":"looks complete"}))
    assert p.is_error
    p.feed(json.dumps({"type":"result","subtype":"success","result":"finished"}))
    assert not p.is_error


def test_first_result_does_not_mask_missing_followup_result():
    j,t,result=start("incomplete_followup")
    p=wait_pending(j)[0]
    j.inbox.append("follow-up")
    assert approvals.resolve(p.id,j.id,j.run_number,"deny")
    t.join(8)
    assert not t.is_alive()
    assert not result[0][0] and "latest user message" in result[0][1]
