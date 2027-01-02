import _boot

import json
from string import Formatter
from unittest import mock

import brain_approvals
import brain_settings as settings
import codex_model_catalog
import acp_brains
import claude_agent
import openrouter_agent as orr
import localization as loc
from job_manager import Job,JobManager
from resource_locks import LockManager
from test_openrouter import chat_reply,FakeHttp,tool_call


def test_codex_plus_dynamic_menu_per_model():
    payload=[{"id":"astra","model":"astra","displayName":"Astra","isDefault":True,"supportedReasoningEfforts":[{"reasoningEffort":v} for v in ("low","max","ultra","persistent")]}, {"id":"luna","model":"luna","displayName":"Luna","supportedReasoningEfforts":[{"reasoningEffort":"low"},{"reasoningEffort":"max"}]}]
    catalog=codex_model_catalog.parse_catalog(payload)
    import dataclasses
    catalog=dataclasses.replace(catalog,plan_type="plus")
    with mock.patch.object(codex_model_catalog,"cached",return_value=catalog):
        assert [x[0] for x in settings.model_choices("codex",{})]==["","astra","luna"]
        values={v:k for v,k,_ in settings.reasoning_choices("codex",{"codex_model":"astra"})}
        assert set(values)=={"","low","max","persistent"} and values["persistent"]=="brain_reasoning_persistent_conditional"
        assert [v for v,_,_ in settings.reasoning_choices("codex",{"codex_model":"luna"})]==["","low","max"]


def test_dynamic_models_never_use_guess_when_metadata_missing():
    with mock.patch.object(codex_model_catalog,"cached",return_value=None),mock.patch.object(claude_agent,"cached_model_catalog",return_value=None),mock.patch.object(acp_brains,"cached",return_value=None),mock.patch.object(acp_brains,"gemini_cached",return_value=None):
        for p in ("codex","claude","opencode","gemini"):
            assert [v for v,_,_ in settings.model_choices(p,{})]==[""]
            assert [v for v,_,_ in settings.reasoning_choices(p,{})]==[""]


def test_native_opencode_and_gemini_model_specific():
    op={"models":[("deepseek","DeepSeek"),("basic","Basic")],"default_model":"basic","efforts":{"deepseek":[("low","Low"),("high","High"),("max","Max")],"basic":[]}}
    gem={"models":[("gemini-3.1-pro-preview","Pro")],"default_model":"","efforts":{"gemini-3.1-pro-preview":[("low","Low"),("medium","Medium"),("high","High")]}}
    with mock.patch.object(acp_brains,"cached",return_value=op),mock.patch.object(acp_brains,"gemini_cached",return_value=gem):
        assert [v for v,_,_ in settings.reasoning_choices("opencode",{"opencode_model":"deepseek"})]==["","low","high","max"]
        assert [v for v,_,_ in settings.reasoning_choices("opencode",{})]==[""]
        assert [v for v,_,_ in settings.reasoning_choices("gemini",{"gemini_model":"gemini-3.1-pro-preview"})]==["","low","medium","high"]
        assert [v for v,_,_ in settings.reasoning_choices("gemini",{})]==[""]


def test_openrouter_catalog_respects_mandatory_and_exact_efforts():
    rows=orr.parse_models({"data":[{"id":"deepseek","reasoning":{"mandatory":False,"supported_efforts":["max","high","low","none"]}},{"id":"gemini","reasoning":{"mandatory":True,"supported_efforts":["high","medium","low","minimal"]}},{"id":"router"}]})
    assert orr.model_reasoning_options("deepseek",rows=rows)==("off","low","high","max")
    assert orr.model_reasoning_options("gemini",rows=rows)==("minimal","low","medium","high")
    assert not orr.model_reasoning_options("router",rows=rows)
    with mock.patch.object(orr,"model_reasoning_options",return_value=("off","low","high","max")):
        assert [v for v,_,_ in settings.reasoning_choices("openrouter",{"openrouter_model":"deepseek"})]==["","off","low","high","max"]


def test_openrouter_replays_native_reasoning_unchanged(tmp_path):
    data=chat_reply(None,tool_calls=[tool_call("list_dir",{},"c1")]); blocks=[{"type":"reasoning.encrypted","data":"opaque-abc","id":"r1"},{"type":"reasoning.summary","summary":"summary","id":"r2"}]
    data["choices"][0]["message"]["reasoning_details"]=blocks
    http=FakeHttp(data,chat_reply("Done")); job=Job(2,"openrouter","task",[])
    with mock.patch.object(orr,"_urlopen",http):
        ok,text=orr.run_task(job,"m/x","TASK",{"openrouter_api_key":"fake-test"},str(tmp_path),None)
    assert ok,text
    messages=http.body(1)["messages"]
    assert next(m for m in messages if m.get("tool_calls"))["reasoning_details"]==blocks


def test_all_eight_localizations_and_raw_approval_inputs():
    langs=("en","ru","uk","es","zh","hi","fr","de")
    allkeys=set(loc.UI_LOCALIZATION["en"])
    for lang in langs:
        assert set(loc.UI_LOCALIZATION[lang])==allkeys
        for row in (*loc._BRAIN_APPROVAL_ROWS,*loc._BRAIN_APPROVAL_DESCRIPTORS,*loc._BRAIN_CATALOG_ROWS,*loc._BRAIN_ENTITLEMENT_ROWS):
            key=row[0]; text=loc.UI_LOCALIZATION[lang][key]
            assert str(text).strip() and text!=key
            fields=lambda s:{field for _,field,_,_ in Formatter().parse(s) if field}
            assert fields(text)==fields(loc.UI_LOCALIZATION["en"][key])
        raw=json.dumps({"command":"python -m pytest -q","cwd":"C:/Projects/Pixie"})
        display=brain_approvals.display_details("run_command",raw,lang)
        assert "python -m pytest -q" in display and "C:/Projects/Pixie" in display
        assert loc._("brain_field_command",lang) in display
        assert brain_approvals.display_title("Codex: network access",lang)=="Codex: "+loc._("brain_action_network",lang)
    assert brain_approvals.display_title("provider-supplied arbitrary title","ru")=="provider-supplied arbitrary title"


def test_codex_free_go_show_only_documented_luna_selection():
    payload=[{"id":"gpt-6.3-astra","model":"gpt-6.3-astra","displayName":"Astra","supportedReasoningEfforts":[{"reasoningEffort":"max"}]},{"id":"gpt-6-luna","model":"gpt-6-luna","displayName":"Luna","isDefault":True,"supportedReasoningEfforts":[{"reasoningEffort":"max"}]}]
    for plan in ("free","go"):
        c=codex_model_catalog.parse_catalog(payload,plan_type=plan)
        assert [x[0] for x in c.model_options()]==["","gpt-6-luna"]
        assert c.validate("gpt-6-luna","max")=="max"
        import pytest
        with pytest.raises(ValueError,match="documented"):
            c.validate("gpt-6.3-astra","max")


def test_resuming_openrouter_session_pins_model_but_refreshes_credentials(tmp_path):
    import claude_tools as ct
    config={"heavy_provider":"openrouter","openrouter_model":"old-model","openrouter_api_key":"old-key"}
    seen=[]
    jm=JobManager(LockManager())
    def run(job,model,prompt,cfg,cwd,endpoint,dirs,history=None):
        seen.append((model,cfg.get("openrouter_api_key")))
        job.meta["_messages"]=[{"role":"assistant","content":"first"}]
        job.meta["model"]=model
        return True,"done"
    def status(provider,cfg,*a,**kw):
        return orr.OpenRouterStatus("ready",model=cfg["openrouter_model"]),None
    saved=dict(ct._console)
    try:
        ct.configure_console(config=lambda:config,jobs=jm,context=lambda:{"project_dir":str(tmp_path)},mcp=lambda:None)
        with mock.patch.object(ct,"_status",side_effect=status),mock.patch.object(orr,"run_task",side_effect=run):
            ok,_,job=ct.console_send("one",provider="openrouter")
            assert ok and jm.wait(job.id,2).state=="done"
            config.update(openrouter_model="new-model",openrouter_api_key="new-key")
            assert ct.console_send("two",job.id)[0]
            assert jm.wait(job.id,2).state=="done"
        assert seen==[("old-model","old-key"),("old-model","new-key")]
    finally:
        jm.shutdown();ct._console.clear();ct._console.update(saved)
