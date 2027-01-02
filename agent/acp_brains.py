"""ACP v1 bidirectional client for Gemini CLI and OpenCode. No auto-approval fallback.

Native permission requests are correlated by their JSON-RPC id; provider options
are returned only after the Pixie approval UI produces an explicit selection.
"""
from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import brain_settings
import claude_agent


class ProtocolError(RuntimeError):
    pass


class Cancelled(ProtocolError):
    pass


def _short(value, limit=12000):
    return (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))[:limit]


def _gemini_flag(cli, env):
    rc, help_text = claude_agent._run_quick([cli, '--help'], env, 15.0)
    import re
    if rc == 0:
        if re.search(r'(?<![\w-])--acp\b', help_text):
            return '--acp'
        if '--experimental-acp' in help_text:
            return '--experimental-acp'
    raise ProtocolError('Gemini CLI does not advertise ACP; update the CLI to use interactive approvals.')


def _permission(job, params, session, timeout=300, cancel=None, allow_shell=True, readonly=()):
    """Use only decisions offered by native ACP server. Never infer approval from text."""
    from brain_approvals import request
    options = {}
    reject = None
    if params.get('sessionId') != session:
        return {'outcome': {'outcome': 'cancelled'}}
    for item in params.get('options', []):
        if not isinstance(item, dict) or not isinstance(item.get('optionId'), str):
            continue
        oid, kind = item['optionId'], item.get('kind')
        if kind == 'allow_once':
            options[oid] = 'allow_once'
        elif kind == 'allow_always':
            # ACP's always may persist beyond a Pixie run. Do not mislabel it as
            # session-only. We intentionally omit this option until scoped support exists.
            continue
        elif kind == 'reject_once':
            options[oid] = 'deny'
            reject = oid
    call = params.get('toolCall') or {}
    title = str(call.get('title') or 'Tool permission')
    info = {key: call[key] for key in ('kind', 'rawInput', 'locations', 'content') if key in call}
    # Never include protocol metadata (it may contain authentication details).
    # The approval card is scrollable and receives the complete details, not a
    # clipped prefix; excessive/opaque requests are denied, not summarized.
    details=json.dumps(info,ensure_ascii=False,indent=2)
    kind=str(call.get('kind') or '').lower()
    raw=call.get('rawInput')
    shell_like=(kind=='execute' or (isinstance(raw,dict) and any(k in raw for k in ('command','commands','cmd')))
                or bool(re.search(r'\b(?:shell|bash|powershell|run[_ ](?:shell[_ ])?command|terminal)\b',title,re.I)))
    mentions_readonly=any(str(path).replace('\\','/').lower() in (title+' '+details).replace('\\\\','/').replace('\\','/').lower() for path in readonly)
    mutating=kind in ('edit','delete','move','execute') or bool(re.search(r'\b(?:write|edit|delete|move|patch|rename)\b',title,re.I))
    blocked=(not allow_shell and shell_like) or (mentions_readonly and mutating) or len(details)>12000 or len(title)>1000 or not info
    try:
        choice = request(job, title, details, options or None, timeout=timeout, cancel=cancel) if options and not blocked else None
    except Exception:
        choice = None
    if getattr(job, 'cancel_requested', False) or (cancel and cancel()):
        return {'outcome': {'outcome': 'cancelled'}}
    if choice not in options:
        choice = reject
    return {'outcome': ({'outcome': 'selected', 'optionId': choice} if choice else {'outcome': 'cancelled'})}


class Connection:
    def __init__(self, job, proc, deadline, allow_shell=True, readonly=()):
        self.job, self.proc, self.deadline = job, proc, deadline
        self.allow_shell = allow_shell
        self.readonly = readonly
        self.session = ''
        self.pending = queue.Queue()
        self.serial = 0
        self.reply = []
        self.thought = []
        self.stderr = []
        self.replaying = False
        self.tools = {}
        self.last_text = ''
        self.cancelled_requests = set()
        self.requests_lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read(self):
        try:
            for line in self.proc.stdout:
                if line.strip():
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        self.pending.put(ProtocolError('Invalid ACP stdout; unsupported CLI protocol.'))
                        return
                    if isinstance(msg,dict) and msg.get('method') == '$/cancel_request':
                        cancelled=(msg.get('params') or {}).get('requestId')
                        if isinstance(cancelled,(str,int)):
                            with self.requests_lock:
                                self.cancelled_requests.add(cancelled)
                    self.pending.put(msg)
        except (OSError, ValueError):
            pass
        finally:
            self.pending.put(None)

    def _read_err(self):
        try:
            for line in self.proc.stderr:
                self.stderr.append(line.rstrip())
                del self.stderr[:-20]
        except (OSError, ValueError):
            pass

    def send(self, payload):
        self.proc.stdin.write(json.dumps({'jsonrpc':'2.0', **payload}, ensure_ascii=False) + '\n')
        self.proc.stdin.flush()

    def check(self):
        if getattr(self.job, 'cancel_requested', False):
            raise Cancelled('cancelled by the user')
        if time.monotonic() >= self.deadline:
            raise ProtocolError('ACP task timed out.')

    def call(self, method, params, timeout=None):
        self.check()
        self.serial += 1
        id_ = self.serial
        self.send({'id':id_, 'method':method, 'params':params})
        limit = min(self.deadline, time.monotonic() + timeout) if timeout else self.deadline
        while True:
            self.check()
            if time.monotonic() >= limit:
                raise ProtocolError(f'ACP {method} timed out.')
            try:
                msg = self.pending.get(timeout=.1)
            except queue.Empty:
                continue
            if isinstance(msg, Exception):
                raise msg
            if msg is None:
                raise ProtocolError('ACP process exited before replying. ' + ' '.join(self.stderr[-3:])[:500])
            if not isinstance(msg, dict) or msg.get('jsonrpc') != '2.0':
                raise ProtocolError('Invalid ACP message.')
            if 'method' in msg:
                self.handle(msg)
            elif msg.get('id') == id_:
                if 'error' in msg:
                    raise ProtocolError(str(msg['error'].get('message') or msg['error'])[:500])
                result = msg.get('result')
                if not isinstance(result, dict):
                    raise ProtocolError(f'Unexpected ACP response to {method}.')
                return result
            else:
                raise ProtocolError('Unexpected ACP response id.')

    def permission_cancelled(self, request_id):
        with self.requests_lock:
            cancelled=request_id in self.cancelled_requests
        return cancelled or self.proc.poll() is not None or time.monotonic()>=self.deadline

    def handle(self, msg):
        params = msg.get('params') or {}
        method = msg['method']
        if 'id' in msg:
            # No client file/terminal capabilities are advertised; unsupported
            # callbacks fail closed, and no shell is executed by this adapter.
            if method == 'session/request_permission':
                result = _permission(self.job, params, self.session,
                                     timeout=min(300,max(0,self.deadline-time.monotonic())),
                                     cancel=lambda: self.permission_cancelled(msg['id']),
                                     allow_shell=self.allow_shell,readonly=self.readonly)
                if self.permission_cancelled(msg['id']):
                    result={'outcome':{'outcome':'cancelled'}}
                self.send({'id':msg['id'], 'result':result})
            else:
                self.send({'id':msg['id'], 'error':{'code':-32601,'message':'Unsupported client method'}})
            return
        if method != 'session/update' or self.replaying or not self.session or params.get('sessionId') != self.session:
            return
        upd = params.get('update') or {}
        kind = upd.get('sessionUpdate')
        if kind in ('agent_message_chunk','agent_thought_chunk'):
            content = upd.get('content') or {}
            chunk = content.get('text') if content.get('type') == 'text' else ''
            if chunk:
                (self.reply if kind == 'agent_message_chunk' else self.thought).append(str(chunk))
        elif kind == 'tool_call':
            self.flush()
            title = str(upd.get('title') or upd.get('kind') or 'tool')
            self.tools[upd.get('toolCallId')] = title
            claude_agent._event(self.job,'tool',title,name=title,args=_short(upd.get('rawInput') or {}),tool_id=upd.get('toolCallId'))
            self.job.add_progress(title)
        elif kind == 'tool_call_update':
            status = upd.get('status')
            if status in ('completed','failed'):
                title = self.tools.get(upd.get('toolCallId'), 'tool')
                claude_agent._event(self.job,'tool_result',_short(upd.get('rawOutput') or upd.get('content') or status),error=status=='failed',tool_id=upd.get('toolCallId'))
        elif kind == 'usage_update':
            cost = upd.get('cost') or {}
            if cost.get('currency') == 'USD' and isinstance(cost.get('amount'),(int,float)):
                self.job.meta['cost_usd'] = cost['amount']

    def flush(self):
        if self.thought:
            claude_agent._event(self.job, 'thinking', ''.join(self.thought))
            self.thought.clear()
        if self.reply:
            text = ''.join(self.reply)
            claude_agent._event(self.job,'assistant',text)
            self.reply.clear()
            self.last_text = text
            return text
        return ''


def _mcp_servers(mcp, caps):
    if not mcp:
        return []
    if not caps.get('mcpCapabilities', {}).get('http'):
        raise ProtocolError('This ACP version cannot connect Pixie HTTP MCP tools; update the CLI.')
    return [{'type':'http','name':'pixie','url':mcp['url'],
             'headers':[{'name':'Authorization','value':f"Bearer {mcp['token']}"}]}]


def _config_options(info):
    return {x.get('id'):x for x in (info.get('configOptions') or []) if isinstance(x,dict)}


def _choices(option):
    """ACP permits flat and grouped select options. Keep exact provider IDs."""
    out=[]
    for item in (option.get('options') or []):
        if not isinstance(item,dict):
            continue
        if isinstance(item.get('value'),str):
            out.append((item['value'],str(item.get('name') or item['value'])))
        elif item.get('options'):
            out.extend(_choices(item))
    return out


def _set_config(conn, options, key, value):
    opt=options.get(key)
    if not opt or value not in dict(_choices(opt)):
        raise ProtocolError(f'OpenCode does not advertise {key} {value!r} for this session/model.')
    response=conn.call('session/set_config_option',{'sessionId':conn.session,'configId':key,'value':value},30)
    updated=_config_options(response)
    # The returned model-dependent options are authoritative: selecting a new
    # model can remove the effort selector entirely.
    if updated:
        actual=updated.get(key,{}).get('currentValue')
        if actual != value:
            raise ProtocolError(f'OpenCode returned a different {key} than requested.')
        return updated
    raise ProtocolError(f'OpenCode did not confirm the requested {key}.')


def _config(conn, provider, session_info, config):
    if provider!='opencode':
        return
    model=str(config.get('opencode_model') or '').strip()
    options=_config_options(session_info)
    if model:
        if 'model' in options:
            options=_set_config(conn,options,'model',model)
        elif session_info.get('models'):
            conn.call('session/set_model',{'sessionId':conn.session,'modelId':model},30)
        else:
            raise ProtocolError('OpenCode ACP does not support selecting the configured model.')
    # No universal reasoning enum: the selected provider/model determines it.
    variant=str(config.get('opencode_reasoning') or '').strip()
    if variant and variant!='default':
        options=_set_config(conn,options,'effort',variant)
    actual=options.get('model',{}).get('currentValue') or model or (session_info.get('models') or {}).get('currentModelId')
    if actual and getattr(conn,'job',None) is not None:
        conn.job.meta['model']=actual


def opencode_catalog(cli, config=None, cwd=None, model='', all_models=False, popen=subprocess.Popen):
    """Read real provider model/effort choices, without submitting any prompt.

    Call in a background worker; only a new temporary native session is created,
    never load or change an existing user session. The caller should cache this
    per CLI/account/project and refresh on model or account change.
    """
    from cli_brains import child_env, CREATE_NO_WINDOW
    from types import SimpleNamespace
    job=SimpleNamespace(meta={},cancel_requested=False,add_event=lambda *a,**kw:None,add_progress=lambda *a:None)
    with tempfile.TemporaryDirectory(prefix='pixie_opencode_catalog_') as tmp:
        directory=os.path.abspath(cwd) if cwd and os.path.isdir(cwd) else tmp
        env=child_env('opencode',config or {})
        proc=popen([cli,'acp'],cwd=directory,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                   stderr=subprocess.PIPE,text=True,encoding='utf8',errors='replace',creationflags=CREATE_NO_WINDOW)
        conn=Connection(job,proc,time.monotonic()+120)
        caps={}
        try:
            init=conn.call('initialize',{'protocolVersion':1,'clientCapabilities':{},'clientInfo':{'name':'Pixie','version':'1.0'}},20)
            if init.get('protocolVersion')!=1:
                raise ProtocolError('Unsupported OpenCode ACP version.')
            caps=(init.get('agentCapabilities') or {}).get('sessionCapabilities') or {}
            if 'delete' not in caps:
                raise ProtocolError('OpenCode does not support deleting an isolated catalog session.')
            info=conn.call('session/new',{'cwd':directory,'mcpServers':[]},30)
            conn.session=info.get('sessionId') or ''
            if not conn.session:
                raise ProtocolError('OpenCode did not return a catalog session ID.')
            opts=_config_options(info)
            models=_choices(opts.get('model',{}))
            current=opts.get('model',{}).get('currentValue') or ''
            if not models or not current:
                raise ProtocolError('OpenCode did not advertise model choices.')
            matrix={}
            chosen=model or current
            targets=[x[0] for x in models] if all_models else ([chosen] if chosen in dict(models) else [])
            for target in targets:
                if opts.get('model',{}).get('currentValue')!=target:
                    opts=_set_config(conn,opts,'model',target)
                matrix[target]=_choices(opts.get('effort',{}))
            return {'version':str((init.get('agentInfo') or {}).get('version') or ''),'default_model':current,
                    'models':models,'efforts':matrix,'unavailable_model':chosen if chosen not in dict(models) else ''}
        finally:
            try:
                if conn.session:
                    try:
                        if 'close' in caps:
                            conn.call('session/close',{'sessionId':conn.session},10)
                    finally:
                        conn.call('session/delete',{'sessionId':conn.session},10)
            finally:
                try: proc.stdin.close()
                except (OSError,ValueError): pass
                try: proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    from job_manager import kill_tree
                    kill_tree(proc)


def run_task(job, provider, cli, prompt, config, cwd, mcp, add_dirs=None, popen=subprocess.Popen, resume=''):
    from cli_brains import LABELS, child_env, CREATE_NO_WINDOW, _gemini_settings, opencode_version_major
    label = LABELS[provider]
    proc = conn = None
    turns = 0
    timeout = max(.05, float(config.get('claude_timeout_min') or 60))*60
    deadline = time.monotonic()+timeout
    language = str(config.get('claude_reply_language') or 'English')
    system = claude_agent.system_text(language, job.id, bool(config.get('_direct'))).replace('Claude task #',f'{label} task #')
    body = prompt if resume else f'<pixie_instructions>\n{system}\n</pixie_instructions>\n\n{prompt}'
    directory = os.path.abspath(cwd or os.getcwd())
    dirs = [os.path.abspath(x) for x in (add_dirs or []) if x and os.path.isdir(x)]
    allow_shell=bool(config.get('claude_allow_shell',True))
    if dirs:
        # Do not advertise additional write-capable roots. The reference locations
        # are available by absolute path only, subject to provider access rules.
        body='READ ONLY reference paths (never edit, write, move or delete): '+json.dumps(dirs,ensure_ascii=False)+'\n\n'+body
    with tempfile.TemporaryDirectory(prefix=f'pixie_{provider}_acp_') as tmp:
        try:
            extra = {'PIXIE_TASK_ID':job.id}
            if mcp:
                extra['PIXIE_MCP_TOKEN'] = mcp['token']
            env = child_env(provider,config,extra)
            if provider == 'gemini':
                flag = _gemini_flag(cli,env)
                cmd = [cli,flag,'--approval-mode','default']
                model = str(config.get('gemini_model') or '').strip()
                effort=str(config.get('gemini_reasoning') or '').strip().lower()
                if effort and effort!='default' and effort not in gemini_levels(model):
                    raise ProtocolError(f'Gemini model {model or "Auto"} does not have confirmed thinkingLevel {effort!r}; use model default.')
                if model:
                    cmd += ['--model',model]
                settings = _gemini_settings(tmp,None,config)
                if not settings:
                    settings=str(Path(tmp)/'pixie_gemini_settings.json')
                data=json.loads(Path(settings).read_text(encoding='utf8')) if Path(settings).exists() else {}
                if effort and effort!='default':
                    # Confirmed Gemini 3 concrete model: exact SDK thinkingLevel,
                    # not a guessed budget or universal alias override.
                    data['modelConfigs']={'overrides':[{'match':{'model':model},'modelConfig':{'generateContentConfig':{'thinkingConfig':{'thinkingLevel':effort.upper()}}}}]}
                data.setdefault('security',{}).update(disableYoloMode=True,disableAlwaysAllow=True)
                if not allow_shell:
                    data.setdefault('tools',{})['exclude']=['run_shell_command','mcp_pixie_run_command','mcp__pixie__run_command']
                Path(settings).write_text(json.dumps(data),encoding='utf8')
                env['GEMINI_CLI_SYSTEM_SETTINGS_PATH'] = settings
                if mcp:
                    cmd += ['--allowed-mcp-server-names','pixie']
            else:
                cmd = [cli,'acp']
                # Request native approval for changes, shell, external access and MCP calls.
                # Provider/organization hard-deny policy still takes precedence.
                major=opencode_version_major(cli)
                actions=('shell','edit','external_directory','pixie_*') if major>=2 else ('bash','edit','external_directory','pixie_*')
                payload=json.loads(env.get('OPENCODE_CONFIG_CONTENT') or '{}')
                if major>=2:
                    existing=payload.get('permissions') or []
                    if not isinstance(existing,list):
                        raise ProtocolError('Unsupported OpenCode permission configuration.')
                    payload['permissions']=[{'action':a,'resource':'*','effect':'ask'} for a in actions]+existing
                    # Hard deny rules cannot be overridden by saved approvals.
                    denies=[]
                    if not allow_shell:
                        denies += ['shell:*','pixie_run_command:*']
                    for d in dirs:
                        d=d.replace('\\','/').rstrip('/')
                        denies += ['edit:'+d,'edit:'+d+'/*']
                    if denies:
                        payload['policies']=(payload.get('policies') or [])+[{'action':'tool.use','resource':x,'effect':'deny'} for x in denies]
                else:
                    existing=payload.get('permission') or {}
                    if not isinstance(existing,dict):
                        raise ProtocolError('Unsupported OpenCode permission configuration.')
                    payload['permission']={**{a:'ask' for a in actions},**existing}
                    if not allow_shell:
                        payload['permission'].update(bash='deny',pixie_run_command='deny')
                    if dirs:
                        old=payload['permission'].get('edit','ask')
                        rules={'*':old} if isinstance(old,str) else dict(old)
                        for d in dirs:
                            d=d.replace('\\','/').rstrip('/')
                            rules[d]=rules[d+'/*']='deny'
                        payload['permission']['edit']=rules
                env['OPENCODE_CONFIG_CONTENT']=json.dumps(payload,ensure_ascii=False)
            if getattr(job,'cancel_requested',False):
                raise Cancelled('cancelled by the user')
            proc = popen(cmd,cwd=directory,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                         text=True,encoding='utf-8',errors='replace',creationflags=CREATE_NO_WINDOW)
            job.proc = proc
            conn = Connection(job,proc,deadline,allow_shell,dirs)
            claude_agent._event(job,'system',f'{label} · ACP approval mode')
            initialize = conn.call('initialize',{'protocolVersion':1,'clientCapabilities':{},'clientInfo':{'name':'Pixie','version':'1.0'}},30)
            if initialize.get('protocolVersion') != 1:
                raise ProtocolError('Unsupported ACP protocol version.')
            caps = initialize.get('agentCapabilities') or {}
            params = {'cwd':directory,'mcpServers':_mcp_servers(mcp,caps)}
            if provider=='opencode' and 'additionalDirectories' in caps.get('sessionCapabilities',{}):
                # Explicitly revoke prior grants on resumed ACP sessions.
                params['additionalDirectories']=[]
            if resume:
                params['sessionId']=resume
                conn.session=resume
                conn.replaying=True
                method = 'session/resume' if 'resume' in caps.get('sessionCapabilities',{}) else 'session/load'
                if method=='session/load' and not caps.get('loadSession'):
                    raise ProtocolError('CLI cannot resume this ACP session.')
                info=conn.call(method,params,60)
                conn.replaying=False
            else:
                info=conn.call('session/new',params,60)
                conn.session=info.get('sessionId') or ''
                if not conn.session:
                    raise ProtocolError('ACP session did not return an ID.')
            job.meta['session_id']=conn.session
            _config(conn,provider,info,config)
            # Some Gemini versions report mode state; explicitly reject a non-default mode.
            if provider=='gemini':
                choices=_config_options(info).get('model',{})
                legacy=info.get('models') or {}
                advertised={v for v,_name in _choices(choices)} or {x.get('modelId') for x in legacy.get('availableModels',[]) if isinstance(x,dict)}
                if model and model not in advertised:
                    raise ProtocolError(f'Gemini CLI does not confirm requested model {model!r}; use model default or update the CLI.')
                actual=choices.get('currentValue') or legacy.get('currentModelId')
                if actual:
                    job.meta['model']=actual
                if model and model not in ('auto','auto-gemini-3','auto-gemini-2.5','pro','flash','flash-lite') and actual and actual!=model:
                    raise ProtocolError(f'Gemini CLI selected {actual!r} instead of requested {model!r}.')
                current=(info.get('modes') or {}).get('currentModeId')
                if current and current not in ('default','ask'):
                    conn.call('session/set_mode',{'sessionId':conn.session,'modeId':'default'},30)
            last=''
            while True:
                response=conn.call('session/prompt',{'sessionId':conn.session,'prompt':[{'type':'text','text':body}]})
                turns+=1
                last=conn.flush() or conn.last_text
                conn.last_text=''
                reason=response.get('stopReason')
                if reason!='end_turn':
                    return False,f'{label} stopped: {reason or "unknown reason"}. {last}'.strip()
                final=getattr(job,'final_messages',None)
                pending=final(True) if callable(final) else []
                if not pending:
                    return (True,last) if last else (False,f'{label} returned no answer.')
                body='\n\n'.join(pending)
        except Cancelled as exc:
            return False,str(exc)
        except (OSError, ValueError, TypeError, ProtocolError) as exc:
            return False,f'{label} ACP: {exc}'
        finally:
            job.meta['turns']=turns
            job.meta['timed_out']=time.monotonic()>=deadline
            if proc:
                if conn and conn.session and getattr(job,'cancel_requested',False):
                    try: conn.send({'method':'session/cancel','params':{'sessionId':conn.session}})
                    except (OSError,ValueError): pass
                try: proc.stdin.close()
                except (OSError,ValueError): pass
                try: proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    from job_manager import kill_tree
                    kill_tree(proc)
# UI cache. The key is scoped to executable, billing mode, project, and model;
# refresh may run only in a worker. No static guesses on cache miss.
_catalog_lock=threading.RLock()
_catalog_cache={}
_CATALOG_TTL=300.0


def _catalog_key(config=None,cli=None):
    from cli_brains import find_cli, auth_mode
    cfg=config or {}
    exe=cli or find_cli('opencode',cfg) or ''
    folder=claude_agent.project_dir(cfg) or ''
    model=str(cfg.get('opencode_model') or '').strip()
    return (exe,auth_mode('opencode',cfg),folder,model)


def cached(config=None,cli=None):
    """No subprocess/network access. Returns None on unavailable/stale data."""
    key=_catalog_key(config,cli)
    with _catalog_lock:
        hit=_catalog_cache.get(key)
        if hit and time.monotonic()-hit[0]<_CATALOG_TTL:
            return hit[1]
    return None


def refresh(config=None,cli=None):
    """Worker-only refresh of the selected model's exact native choices."""
    key=_catalog_key(config,cli)
    if not key[0]:
        raise ProtocolError('OpenCode CLI is not installed.')
    try:
        result=opencode_catalog(key[0],config,cwd=key[2],model=key[3])
    except Exception:
        with _catalog_lock:
            _catalog_cache.pop(key,None)
        raise
    with _catalog_lock:
        _catalog_cache[key]=(time.monotonic(),result)
    return result


def forget_catalog():
    with _catalog_lock:
        _catalog_cache.clear()

# Documented GenerateContent thinkingLevel availability, not guessed settings.
# Auto/aliases, Gemini 2.5 (numeric budget), and unknown future IDs are default-only.
_GEMINI_LEVELS={
    'gemini-3-pro-preview':('low','high'),
    'gemini-3.1-pro-preview':('low','medium','high'),
    'gemini-3-flash-preview':('minimal','low','medium','high'),
    'gemini-3.5-flash':('minimal','low','medium','high'),
    'gemini-3.5-flash-lite':('minimal','low','medium','high'),
    'gemini-3.6-flash':('minimal','low','medium','high'),
    'gemini-3.7-flash':('low','medium','high'),
    'gemini-3.8-flash':('low','medium','high'),
}


def gemini_levels(model):
    return _GEMINI_LEVELS.get(str(model or ''),())


def gemini_catalog(cli,config=None,runner=None):
    """Use Gemini CLI's native structured listing (v0.67+), never a prompt.

    This is the CLI's advertised catalog, not proof of account entitlement:
    upstream can fall back to a default catalog if its auth refresh fails.
    """
    from cli_brains import child_env
    run=runner or claude_agent._run_quick
    env=child_env('gemini',config or {})
    rc,help_text=run([cli,'--help'],env,15)
    if rc!=0 or '--list-models' not in help_text:
        raise ProtocolError('Gemini CLI does not offer a structured model catalog; update the CLI.')
    rc,raw=run([cli,'--list-models','-o','json'],env,25)
    if rc!=0:
        raise ProtocolError('Gemini CLI model catalog unavailable.')
    try:
        data=json.loads(raw)
    except (ValueError,TypeError) as exc:
        raise ProtocolError('Gemini CLI model catalog did not return valid JSON.') from exc
    if not isinstance(data,list):
        raise ProtocolError('Gemini CLI model catalog shape unsupported.')
    models=[]; matrix={}
    for item in data:
        if not isinstance(item,dict):
            continue
        model=item.get('modelId') or item.get('id')
        if not isinstance(model,str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,128}',model) or model in matrix:
            continue
        models.append((model,str(item.get('displayName') or item.get('name') or model)))
        matrix[model]=[(v,v.capitalize()) for v in gemini_levels(model)]
    if not models:
        raise ProtocolError('Gemini CLI returned no valid model IDs.')
    return {'version':'','default_model':'','models':models,'efforts':matrix}


def _gemini_key(config=None,cli=None):
    from cli_brains import find_cli,auth_mode
    cfg=config or {}
    return ('gemini',cli or find_cli('gemini',cfg) or '',auth_mode('gemini',cfg),claude_agent.project_dir(cfg) or '')


def gemini_cached(config=None,cli=None):
    key=_gemini_key(config,cli)
    with _catalog_lock:
        hit=_catalog_cache.get(key)
        if hit and time.monotonic()-hit[0]<_CATALOG_TTL:
            return hit[1]
    return None


def gemini_refresh(config=None,cli=None):
    key=_gemini_key(config,cli)
    if not key[1]:
        raise ProtocolError('Gemini CLI is not installed.')
    try:
        result=gemini_catalog(key[1],config)
    except Exception:
        with _catalog_lock:
            _catalog_cache.pop(key,None)
        raise
    with _catalog_lock:
        _catalog_cache[key]=(time.monotonic(),result)
    return result
