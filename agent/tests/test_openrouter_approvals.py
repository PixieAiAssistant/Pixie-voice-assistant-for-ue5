import _boot

import json
import threading
import time
from unittest import mock

import brain_approvals as approvals
import openrouter_agent as orr
from job_manager import Job
from test_openrouter import chat_reply, FakeHttp, tool_call


def box_and_job(tmp_path):
    job = Job(812, "openrouter", "approval", [], state="running")
    return orr.Toolbox(str(tmp_path), job=job), job


def wait_pending(job):
    for _ in range(100):
        pending = approvals.pending(job)
        if pending:
            return pending[0]
        time.sleep(.02)
    raise AssertionError("Approval was not displayed")


def test_delete_denied_and_approved_in_distinct_requests(tmp_path):
    box, job = box_and_job(tmp_path)
    target = tmp_path / "sample.txt"
    target.write_text("keep", encoding="utf8")
    results = []
    def run():
        results.append(box.call("delete_path", {"path":str(target)}))
    for choice in ("deny", "allow"):
        worker = threading.Thread(target=run)
        worker.start()
        req = wait_pending(job)
        assert json.loads(req.details)["path"] == str(target) and target.exists()
        assert approvals.resolve(req.id, job.id, job.run_number, choice)
        worker.join(2)
        assert not worker.is_alive()
        assert not approvals.resolve(req.id, job.id, job.run_number, choice)
        if choice == "deny":
            assert target.exists() and "Permission not granted" in results[-1]
        else:
            assert not target.exists()


def test_shell_waits_and_cancelled_permission_never_launches(tmp_path):
    box, job = box_and_job(tmp_path)
    out = []
    with mock.patch.object(orr.subprocess,"Popen") as launch:
        worker = threading.Thread(target=lambda:out.append(box.call("run_command", {"command":"echo test"})))
        worker.start()
        req = wait_pending(job)
        assert "echo test" in req.details
        launch.assert_not_called()
        job.cancel_requested = True
        worker.join(2)
        assert not worker.is_alive()
        assert not approvals.resolve(req.id,job.id,job.run_number,"allow")
        launch.assert_not_called()
    assert "Permission not granted" in out[0]


def test_outside_write_and_arbitrary_mcp_are_denied_without_approval(tmp_path):
    project = tmp_path/"project"; project.mkdir()
    box,job = box_and_job(project)
    target=tmp_path/"outside.txt"
    box.mcp=mock.Mock(tool_names={"execute_unreal_python"})
    with mock.patch.object(approvals,"request",return_value="deny") as ask:
        assert "Permission not granted" in box.call("write_file",{"path":str(target),"content":"test"})
        assert "Permission not granted" in box.call("execute_unreal_python",{"script":"print(1)"})
        assert ask.call_count==2
    assert not target.exists()
    box.mcp.call_tool.assert_not_called()
    assert "Permission not granted" in orr.Toolbox(str(project)).call("run_command",{"command":"echo no"})


def test_first_response_over_budget_no_tool_and_no_claimed_success(tmp_path):
    for response in (
        chat_reply(None,tool_calls=[tool_call("write_file",{"path":"x.txt","content":"x"})],usage={"cost":1.0}),
        chat_reply("Done", usage={"cost":1.0}),
    ):
        job=Job(2,"openrouter","task",[],state="running")
        http=FakeHttp(response)
        with mock.patch.object(orr,"_urlopen",http), mock.patch.object(orr.Toolbox,"call") as tool:
            ok,text=orr.run_task(job,"m/x","TASK",{"openrouter_api_key":"fake-test-key","openrouter_max_cost_usd":.5},str(tmp_path),None)
        assert not ok and "cost limit" in text
        tool.assert_not_called()
        assert len(http.requests)==1


def test_budget_preserved_on_automatic_followup_same_run(tmp_path):
    job=Job(2,"openrouter","task",[],state="running")
    cfg={"openrouter_api_key":"fake-test-key","openrouter_max_cost_usd":.5}
    http=FakeHttp(chat_reply("One",usage={"cost":.3}),chat_reply("Two",usage={"cost":.3}))
    with mock.patch.object(orr,"_urlopen",http):
        assert orr.run_task(job,"m/x","first",cfg,str(tmp_path),None)[0]
        ok,text=orr.run_task(job,"m/x","second",cfg,str(tmp_path),None,history=job.meta["_messages"])
    assert not ok and "cost limit" in text


def test_nonzero_shell_exit_marked_failed(tmp_path):
    box,job=box_and_job(tmp_path)
    with mock.patch.object(approvals,"request",return_value="allow"):
        text=box.call("run_command",{"command":"exit /b 7"})
    assert text.startswith("\u274c") and "exit code 7" in text
