import _boot
import json, os
from types import SimpleNamespace
from unittest import mock
import claude_agent as ca


def catalog_output():
    return json.dumps({"type":"control_response","response":{"request_id":"pixie-model-catalog","subtype":"success","response":{"claude_code_version":"2.1.348","models":[
        {"value":"default","resolvedModel":"claude-opus-5-5","displayName":"Default", "supportsEffort":True,"supportedEffortLevels":["low","high","max"],"supportsThinkingOff":False},
        {"value":"opus","resolvedModel":"claude-opus-5-5","displayName":"Opus", "supportsEffort":True,"supportedEffortLevels":["high","max"]},
        {"value":"haiku","resolvedModel":"claude-haiku-4-5","displayName":"Haiku", "supportsEffort":False,"supportedEffortLevels":["high"]},
        {"value":"unknown","displayName":"missing resolved model"}
    ]}}})


def test_catalog_discovery_only_initializes_and_caches_native_model_capabilities():
    calls=[]
    def fake(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return SimpleNamespace(returncode=0,stdout=catalog_output())
    catalog=ca.refresh_model_catalog({},"C:/fake/claude.exe",runner=fake)
    assert catalog is ca.cached_model_catalog({},"C:/fake/claude.exe")
    assert catalog.version=="2.1.348"
    assert catalog.model_options()==[("","brain_model_default","Default (account)"),("opus",None,"Claude Opus 5.5"),("haiku",None,"Claude Haiku 4.5")]
    assert catalog.reasoning_options("")==("","low","high","max")
    assert catalog.reasoning_options("haiku")==("",)
    assert catalog.reasoning_options("claude-opus-5-5")==("","high","max")
    cmd,kwargs=calls[0]
    assert "--no-session-persistence" in cmd and "--safe-mode" in cmd
    assert cmd[cmd.index("--tools")+1]==""
    assert [json.loads(line)["request"]["subtype"] for line in kwargs["input"].splitlines()]==["initialize"]
    assert not ca.validate_model_selection({"claude_model":"opus","claude_reasoning":"high"},catalog)
    assert ca.validate_model_selection({"claude_model":"opus","claude_reasoning":"low"},catalog)
    assert ca.validate_model_selection({"claude_model":"fake"},catalog)
    assert ca.validate_model_selection({"claude_model":"haiku","claude_reasoning":"high"},catalog)
    ca.forget_status()
    assert not ca.cached_model_catalog({},"C:/fake/claude.exe")


def test_explicit_effort_overrides_environment_but_blank_preserves_it():
    with mock.patch.dict(os.environ,{"CLAUDE_CODE_EFFORT_LEVEL":"max"}):
        assert ca.child_env({})["CLAUDE_CODE_EFFORT_LEVEL"]=="max"
        assert "CLAUDE_CODE_EFFORT_LEVEL" not in ca.child_env({"claude_reasoning":"low"})
        cmd=ca.build_command("claude",{"claude_model":"opus","claude_reasoning":"low"},None,"s.md")
        assert cmd[cmd.index("--effort")+1]=="low"


def test_native_init_records_resolved_model_not_alias():
    p=ca.StreamParser()
    assert p.feed(json.dumps({"type":"system","subtype":"init","model":"claude-opus-5-5"}))=="started"
    assert p.resolved_model=="claude-opus-5-5"


def test_native_runtime_fails_before_launch_if_catalog_unavailable_or_pair_invalid():
    from job_manager import Job
    job=Job(999,"claude","test",[])
    with mock.patch.object(ca,"cached_model_catalog",return_value=None),mock.patch.object(ca.os.path,"isfile",return_value=True),mock.patch.object(ca,"refresh_model_catalog",return_value=None) as refresh:
        ok,msg=ca.run_task(job,"C:/fake/claude.exe","prompt",{"claude_model":"opus"},"",None)
        assert not ok and "Could not verify" in msg
        refresh.assert_called_once()
    catalog=ca.parse_model_catalog(catalog_output())
    with mock.patch.object(ca,"cached_model_catalog",return_value=catalog):
        ok,msg=ca.run_task(job,"C:/fake/claude.exe","prompt",{"claude_model":"haiku","claude_reasoning":"high"},"",None)
        assert not ok and "does not offer effort" in msg
