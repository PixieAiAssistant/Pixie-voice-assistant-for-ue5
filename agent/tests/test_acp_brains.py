import json
import queue
from types import SimpleNamespace
from unittest.mock import Mock, patch

import acp_brains as acp


class Pipe:
    def __init__(self): self.q=queue.Queue()
    def __iter__(self): return self
    def __next__(self):
        x=self.q.get(timeout=3)
        if x is None: raise StopIteration
        return json.dumps(x)+'\n'


class FakeProc:
    def __init__(self, *, approved=True, fail=False, incomplete=False):
        self.stdout=Pipe(); self.stderr=[]; self.stdin=self
        self.messages=[]; self.returncode=None; self.approved=approved
        self.fail=fail; self.incomplete=incomplete; self.prompt_count=0
        self.model='model'; self.effort='default'
    def write(self,line):
        msg=json.loads(line); self.messages.append(msg)
        response={'jsonrpc':'2.0','id':msg.get('id')}
        method=msg.get('method')
        if method=='initialize':
            response['result']={'protocolVersion':1,'agentCapabilities':{'mcpCapabilities':{'http':True},'loadSession':True,'sessionCapabilities':{'additionalDirectories':{},'close':{},'delete':{}}}}
        elif method in ('session/new','session/load'):
            response['result']={'sessionId':'session','configOptions':self.options()}
        elif method=='session/set_config_option':
            setattr(self,msg['params']['configId'],msg['params']['value'])
            response['result']={'configOptions':self.options()}
        elif method in ('session/close','session/delete'): response['result']={}
        elif method=='session/prompt':
            self.prompt_count+=1; self.prompt_id=msg['id']
            self.stdout.q.put({'jsonrpc':'2.0','id':'native-perm','method':'session/request_permission','params':{'sessionId':'session','toolCall':{'title':'Write file','rawInput':{'path':'x'}},'options':[{'optionId':'one','kind':'allow_once'},{'optionId':'always','kind':'allow_always'},{'optionId':'deny','kind':'reject_once'}]}})
            return
        elif msg.get('id')=='native-perm':
            self.stdout.q.put({'jsonrpc':'2.0','method':'session/update','params':{'sessionId':'session','update':{'sessionUpdate':'agent_message_chunk','content':{'type':'text','text':'done'}}}})
            if self.incomplete:
                self.stdout.q.put(None); return
            response['id']=self.prompt_id
            response['result']={'stopReason':'max_tokens' if self.fail else 'end_turn'}
        else: return
        self.stdout.q.put(response)
    def options(self):
        out=[{'id':'model','currentValue':self.model,'options':[{'value':'model','name':'Model'},{'value':'plain','name':'Plain'}]}]
        if self.model=='model':
            out.append({'id':'effort','currentValue':self.effort,'options':[{'value':'default','name':'Default'},{'value':'none','name':'None'},{'value':'xhigh','name':'Extra high'}]})
        return out
    def flush(self): pass
    def close(self): self.stdout.q.put(None); self.returncode=0
    def wait(self,timeout): self.returncode=0
    def poll(self): return self.returncode


def run(tmp_path,provider,choice,**kwargs):
    p=FakeProc(**kwargs)
    job=SimpleNamespace(id=1,meta={},cancel_requested=False,add_event=Mock(),add_progress=Mock(),final_messages=Mock(return_value=[]))
    launcher=Mock(return_value=p)
    cfg={f'{provider}_model':'model'}
    with patch.object(acp,'_gemini_flag',return_value='--acp'), patch('brain_approvals.request',return_value=choice) as ask:
        result=acp.run_task(job,provider,'fake.exe','prompt',cfg,str(tmp_path),{'url':'http://localhost:9000','token':'secret'},popen=launcher)
    return result,p,job,ask,launcher


def test_native_approvals_and_mcp(tmp_path):
    for provider in ('gemini','opencode'):
        result,p,job,ask,launcher=run(tmp_path,provider,'one')
        assert result==(True,'done')
        assert job.meta['session_id']=='session'
        assert ask.call_args.args[3]=={'one':'allow_once','deny':'deny'}
        reply=next(m for m in p.messages if m.get('id')=='native-perm')
        assert reply['result']['outcome']['optionId']=='one'
        request=next(m for m in p.messages if m.get('method')=='session/new')
        assert request['params']['mcpServers'][0]['headers'][0]['value']=='Bearer secret'
        assert '--auto' not in launcher.call_args.args[0] and 'yolo' not in launcher.call_args.args[0]


def test_invalid_or_expired_permission_denies(tmp_path):
    for answer in (None,'always','bogus'):
        _,p,*_=run(tmp_path,'opencode',answer)
        reply=next(m for m in p.messages if m.get('id')=='native-perm')
        assert reply['result']['outcome']['optionId']=='deny'


def test_partial_output_never_success(tmp_path):
    for flag in ('fail','incomplete'):
        result,*_=run(tmp_path,'gemini','one',**{flag:True})
        assert not result[0]


def test_wrong_session_cancels_without_asking():
    with patch('brain_approvals.request') as ask:
        result=acp._permission(Mock(),{'sessionId':'wrong','options':[]},'right')
    assert result=={'outcome':{'outcome':'cancelled'}}
    ask.assert_not_called()


def test_native_cancel_never_grants_even_after_explicit_selection():
    p={'sessionId':'session','toolCall':{'title':'Write'},'options':[{'optionId':'one','kind':'allow_once'}]}
    with patch('brain_approvals.request',return_value='one'):
        result=acp._permission(SimpleNamespace(cancel_requested=False),p,'session',cancel=lambda:True)
    assert result=={'outcome':{'outcome':'cancelled'}}


def test_pending_user_message_continues_same_session(tmp_path):
    p=FakeProc(); launcher=Mock(return_value=p)
    job=SimpleNamespace(id=1,meta={},cancel_requested=False,add_event=Mock(),add_progress=Mock(),final_messages=Mock(side_effect=[['another instruction'],[]]))
    with patch('brain_approvals.request',return_value='one'):
        result=acp.run_task(job,'opencode','fake.exe','first',{},str(tmp_path),None,popen=launcher)
    assert result==(True,'done')
    requests=[m for m in p.messages if m.get('method')=='session/prompt']
    assert len(requests)==2 and all(r['params']['sessionId']=='session' for r in requests)
    assert requests[1]['params']['prompt'][0]['text']=='another instruction'


def test_shell_disabled_denies_native_execute_even_if_broker_would_allow():
    p={'sessionId':'session','toolCall':{'title':'Run','kind':'execute','rawInput':{'command':'whoami'}},'options':[{'optionId':'one','kind':'allow_once'},{'optionId':'deny','kind':'reject_once'}]}
    with patch('brain_approvals.request',return_value='one') as ask:
        result=acp._permission(SimpleNamespace(cancel_requested=False),p,'session',allow_shell=False)
    assert result['outcome']['optionId']=='deny'
    ask.assert_not_called()


def test_oversized_and_readonly_permissions_deny_without_offer():
    for call in ({'title':'Write','kind':'edit','rawInput':{'path':r'E:\Engine\Source\file.cpp'}},
                 {'title':'Write','rawInput':{'content':'a'*13000}}, {'title':'Do something'}):
        p={'sessionId':'session','toolCall':call,'options':[{'optionId':'one','kind':'allow_once'},{'optionId':'deny','kind':'reject_once'}]}
        with patch('brain_approvals.request',return_value='one') as ask:
            result=acp._permission(SimpleNamespace(cancel_requested=False),p,'session',readonly=[r'E:\Engine'])
        assert result['outcome']['optionId']=='deny'
        ask.assert_not_called()


def test_native_config_does_not_grant_engine_directory(tmp_path):
    reference=tmp_path/'Engine'; reference.mkdir()
    p=FakeProc(); launcher=Mock(return_value=p)
    job=SimpleNamespace(id=1,meta={},cancel_requested=False,add_event=Mock(),add_progress=Mock(),final_messages=Mock(return_value=[]))
    with patch('brain_approvals.request',return_value='one'), patch('cli_brains.opencode_version_major',return_value=2):
        assert acp.run_task(job,'opencode','fake.exe','first',{'claude_allow_shell':False},str(tmp_path),None,[str(reference)],popen=launcher)[0]
    request=next(m for m in p.messages if m.get('method')=='session/new')
    assert request['params']['additionalDirectories']==[]
    config=json.loads(launcher.call_args.kwargs['env']['OPENCODE_CONFIG_CONTENT'])
    assert {'action':'tool.use','resource':'shell:*','effect':'deny'} in config['policies']
    assert any(x['resource'].endswith('/Engine/*') for x in config['policies'])


def test_exact_model_effort_is_validated_and_provider_confirmed(tmp_path):
    for variant,ok in (('none',True),('xhigh',True),('max',False),('unknown',False)):
        p=FakeProc(); launcher=Mock(return_value=p)
        job=SimpleNamespace(id=1,meta={},cancel_requested=False,add_event=Mock(),add_progress=Mock(),final_messages=Mock(return_value=[]))
        with patch('brain_approvals.request',return_value='one'):
            result=acp.run_task(job,'opencode','fake.exe','first',{'opencode_model':'model','opencode_reasoning':variant},str(tmp_path),None,popen=launcher)
        assert result[0]==ok
        requests=[m for m in p.messages if m.get('method')=='session/set_config_option' and m['params']['configId']=='effort']
        assert len(requests)==int(ok)
        if ok: assert requests[0]['params']['value']==variant
        else: assert not p.prompt_count


def test_catalog_reads_native_model_specific_choices_and_cleans_probe(tmp_path):
    p=FakeProc(); launcher=Mock(return_value=p)
    result=acp.opencode_catalog('fake.exe',cwd=str(tmp_path),model='plain',popen=launcher)
    assert result['models']==[('model','Model'),('plain','Plain')]
    assert result['efforts']=={'plain':[]}
    assert not p.prompt_count
    assert [m.get('method') for m in p.messages][-2:]==['session/close','session/delete']
    p=FakeProc()
    result=acp.opencode_catalog('fake.exe',cwd=str(tmp_path),model='gone',popen=Mock(return_value=p))
    assert result['unavailable_model']=='gone' and result['models'] and not result['efforts']


def test_catalog_cache_miss_never_guesses(tmp_path):
    config={'opencode_model':'model'}
    acp.forget_catalog()
    assert acp.cached(config,'fake.exe') is None
    fixture={'models':[('model','Model')],'efforts':{'model':[('none','None')]}}
    with patch.object(acp,'opencode_catalog',return_value=fixture) as read:
        assert acp.refresh(config,'fake.exe')==fixture
        assert acp.cached(config,'fake.exe')==fixture
        assert acp.cached({'opencode_model':'other'},'fake.exe') is None
        read.assert_called_once()
    acp.forget_catalog()
    assert acp.cached(config,'fake.exe') is None


def test_gemini_catalog_only_advertised_models_and_confirmed_levels():
    data=[{'modelId':'gemini-3-pro-preview','displayName':'Gemini Pro'}, {'modelId':'gemini-3.5-flash','displayName':'Flash'}, {'modelId':'auto'}, {'modelId':'gemini-2.5-pro'}, {'modelId':'new-unknown'}]
    runner=Mock(side_effect=[(0,'--list-models'),(0,json.dumps(data))])
    result=acp.gemini_catalog('gemini.exe',runner=runner)
    assert result['models'][0]==('gemini-3-pro-preview','Gemini Pro')
    assert result['efforts']['gemini-3-pro-preview']==[('low','Low'),('high','High')]
    assert result['efforts']['gemini-3.5-flash'][0]==('minimal','Minimal')
    assert all(not result['efforts'][m] for m in ('auto','gemini-2.5-pro','new-unknown'))
    assert runner.call_args.args[0]==['gemini.exe','--list-models','-o','json']


def test_gemini_catalog_old_version_no_fallback_to_prompt():
    import pytest
    runner=Mock(return_value=(0,'--prompt'))
    with pytest.raises(acp.ProtocolError): acp.gemini_catalog('gemini.exe',runner=runner)
    runner.assert_called_once()


def test_gemini_execution_uses_exact_confirmed_thinking_level(tmp_path):
    p=FakeProc(); observed={}
    def launch(*args,**kwargs):
        from pathlib import Path
        path=kwargs['env']['GEMINI_CLI_SYSTEM_SETTINGS_PATH']
        observed.update(json.loads(Path(path).read_text(encoding='utf8')))
        # Simulate actual ACP metadata confirming the concrete model.
        p.options=lambda:[{'id':'model','currentValue':'gemini-3.5-flash','options':[{'value':'gemini-3.5-flash'}]}]
        return p
    job=SimpleNamespace(id=1,meta={},cancel_requested=False,add_event=Mock(),add_progress=Mock(),final_messages=Mock(return_value=[]))
    with patch.object(acp,'_gemini_flag',return_value='--acp'), patch('brain_approvals.request',return_value='one'):
        result=acp.run_task(job,'gemini','fake.exe','prompt',{'gemini_model':'gemini-3.5-flash','gemini_reasoning':'minimal'},str(tmp_path),None,popen=launch)
    assert result[0]
    override=observed['modelConfigs']['overrides'][0]
    assert override['match']['model']=='gemini-3.5-flash'
    assert override['modelConfig']['generateContentConfig']['thinkingConfig']=={'thinkingLevel':'MINIMAL'}
    launcher=Mock()
    with patch.object(acp,'_gemini_flag',return_value='--acp'):
        result=acp.run_task(job,'gemini','fake.exe','prompt',{'gemini_model':'gemini-3-pro-preview','gemini_reasoning':'medium'},str(tmp_path),None,popen=launcher)
    assert not result[0]
    launcher.assert_not_called()
