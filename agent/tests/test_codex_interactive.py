import json
import queue
import time
from unittest.mock import patch

import codex_interactive as adapter
from job_manager import Job


class Pipe:
    def __init__(self):
        self.q = queue.Queue()
    def __iter__(self):
        return self
    def __next__(self):
        value = self.q.get(timeout=5)
        if value is None:
            raise StopIteration
        return json.dumps(value) + '\n'


class Writer:
    def __init__(self, process):
        self.process = process
    def write(self, text):
        self.process.on_send(json.loads(text))
    def flush(self):
        pass
    def close(self):
        self.process.close()


class Server:
    def __init__(self, scenario='normal'):
        self.stdout = Pipe()
        self.stderr = Pipe()
        self.stdin = Writer(self)
        self.scenario = scenario
        self.sent = []
        self.returncode = None
        self.approved = None
    def emit(self, method, params):
        self.stdout.q.put({'method': method, 'params': params})
    def reply(self, request, result):
        self.stdout.q.put({'id': request['id'], 'result': result})
    def close(self):
        self.returncode = 0
        self.stdout.q.put(None)
        self.stderr.q.put(None)
    def wait(self, timeout=None):
        return self.returncode
    def poll(self):
        return self.returncode
    def final(self):
        self.emit('item/completed', {'threadId': 'thread-1', 'turnId': 'turn-1', 'item': {'id': 'msg', 'type': 'agentMessage', 'text': 'done'}})
        if self.scenario == 'eof':
            self.close()
        else:
            self.emit('turn/completed', {'threadId': 'thread-1', 'turn': {'id': 'turn-1', 'status': 'failed' if self.scenario == 'failed' else 'completed'}})
    def on_send(self, request):
        self.sent.append(request)
        method = request.get('method')
        params = request.get('params', {})
        if method == 'initialize':
            self.reply(request, {'userAgent': 'fake'})
        elif method == 'account/read':
            self.reply(request, {'account': {'type': 'chatgpt', 'planType': 'plus' if self.scenario == 'plus' else 'pro'}})
        elif method == 'model/list':
            self.reply(request, {'data': [{'id':'gpt-test','model':'gpt-test','displayName':'Test model','isDefault':True,
                                          'supportedReasoningEfforts':[{'reasoningEffort':'high'}]+([{'reasoningEffort':'ultra'}] if self.scenario == 'plus' else [])}], 'nextCursor':None})
        elif method in {'thread/start', 'thread/resume'}:
            self.reply(request, {'thread': {'id': 'thread-1'}, 'model': 'gpt-test', 'approvalPolicy': 'on-request', 'approvalsReviewer': 'auto_review' if self.scenario == 'unsafe' else 'user', 'sandbox': {'type': 'workspaceWrite'}})
        elif method == 'turn/start':
            self.reply(request, {'turn': {'id': 'turn-1'}})
            if self.scenario in {'eof', 'failed'}:
                self.final()
            else:
                self.emit('item/started', {'threadId': 'thread-1', 'turnId': 'turn-1', 'item': {'id': 'command', 'type': 'commandExecution', 'command': 'echo hello', 'cwd':'C:/project'}})
                self.stdout.q.put({'method': 'item/commandExecution/requestApproval', 'id': 'native-1', 'params': {'threadId':'thread-1','turnId':'turn-1','itemId':'command','availableDecisions':['accept','decline']}})
            if self.scenario == 'resolved':
                self.emit('serverRequest/resolved', {'threadId': 'thread-1', 'requestId': 'native-1'})
                self.final()
        elif request.get('id') == 'native-1':
            self.approved = request.get('result', {}).get('decision')
            self.final()


def run(server, ask, tmp_path, **config):
    job = Job(1, 'claude', 'test', [], state='running')
    with patch('brain_approvals.request', side_effect=ask):
        result = adapter.run_task(job, 'codex.exe', 'hello', config, str(tmp_path), None,
                                  popen=lambda *a, **k: server, resume=config.get('resume', ''))
    return result, job


def test_native_permission_approval_round_trip_and_resume(tmp_path):
    calls = []
    def ask(job, title, details, options, timeout, cancel):
        assert not cancel()
        calls.append((title, details, options))
        return 'accept'
    server = Server()
    result, job = run(server, ask, tmp_path, resume='thread-1', codex_model='gpt-test', codex_reasoning='high')
    assert result == (True, 'done') and job.meta['session_id'] == 'thread-1'
    assert server.approved == 'accept' and calls and 'echo hello' in calls[0][1]
    assert calls[0][2] == {'accept':'allow_once','decline':'deny'}
    resume = next(x for x in server.sent if x.get('method') == 'thread/resume')
    turn = next(x for x in server.sent if x.get('method') == 'turn/start')
    assert resume['params']['threadId'] == 'thread-1'
    assert turn['params']['model'] == 'gpt-test' and turn['params']['effort'] == 'high'
    assert turn['params']['approvalPolicy'] == 'on-request' and turn['params']['approvalsReviewer'] == 'user'
    assert turn['params']['sandboxPolicy']['writableRoots'] == [str(tmp_path)]


def test_timeout_or_invalid_permission_never_approved(tmp_path):
    for invalid in [None, 'acceptForSession', 'garbage']:
        server = Server()
        result, job = run(server, lambda *a, **k: invalid, tmp_path)
        assert server.approved == 'decline'
        assert result == (True, 'done')


def test_shell_disabled_denies_even_if_user_would_approve(tmp_path):
    server = Server()
    result, job = run(server, lambda *a, **k: (_ for _ in ()).throw(AssertionError('unexpected prompt')), tmp_path, claude_allow_shell=False)
    assert server.approved == 'decline'
    turn = next(x for x in server.sent if x.get('method') == 'turn/start')
    assert turn['params']['sandboxPolicy']['type'] == 'readOnly'


def test_partial_output_is_not_success(tmp_path):
    for scenario in ['eof', 'failed', 'unsafe']:
        result, job = run(Server(scenario), lambda *a, **k:None, tmp_path)
        assert result[0] is False and result[1]


def test_permissions_shape_and_opaque_requests():
    ask = lambda *a, **k:'turn'
    grant = adapter.approval_response(None, 'item/permissions/requestApproval', {'permissions':{'network':{'enabled':True},'fileSystem':None}}, {}, ask)
    assert grant == {'permissions':{'network':{'enabled':True}}, 'scope':'turn'}
    for method, params, item in [
        ('item/fileChange/requestApproval', {'grantRoot':'C:/'}, {}),
        ('item/commandExecution/requestApproval', {'reason':'trust me'}, {}),
        ('item/commandExecution/requestApproval', {'command':'x'*13000}, {}),
        ('item/commandExecution/requestApproval', {'kind':'writeStdin'}, {'command':'old terminal command'}),
    ]:
        assert adapter.approval_response(None, method, params, item, lambda *a,**k:'accept') == {'decision':'decline'}
    assert adapter.approval_response(None, 'item/commandExecution/requestApproval', {'kind':'humanCommand','command':'x'}, {}, lambda *a,**k:'acceptForSession') == {'decision':'decline'}


def test_native_launch_no_bypass_and_token_not_in_arguments(tmp_path):
    args = adapter.command('codex.exe', {}, {'url':'http://127.0.0.1:1234/mcp','token':'TOP_SECRET'}, [str(tmp_path)])
    joined = ' '.join(args)
    assert 'danger' not in joined and 'never' not in joined and 'TOP_SECRET' not in joined
    assert 'approvals_reviewer="user"' in joined and 'app-server' in args and 'forced_login_method="chatgpt"' in joined
    assert 'writable_roots' not in joined and 'PIXIE_MCP_TOKEN' in joined


def test_native_resolved_during_prompt_cannot_send_late_grant(tmp_path):
    seen = []
    def ask(job, title, details, options, timeout, cancel):
        deadline = time.monotonic() + 1
        while not cancel() and time.monotonic() < deadline:
            time.sleep(.005)
        seen.append(cancel())
        return 'accept'
    server = Server('resolved')
    result, job = run(server, ask, tmp_path)
    assert result == (True, 'done') and server.approved is None
    assert not any(x.get('id') == 'native-1' for x in server.sent)


def test_deny_defaults_to_native_cancel_when_decline_not_available():
    result = adapter.approval_response(None, 'item/commandExecution/requestApproval',
        {'command':'echo x','availableDecisions':['accept','cancel']},{},lambda *a,**k:None)
    assert result == {'decision':'cancel'}


def test_unsupported_model_reasoning_never_starts_turn(tmp_path):
    server = Server()
    result, job = run(server, lambda *a, **k:None, tmp_path, codex_model='gpt-test', codex_reasoning='ultra')
    assert result[0] is False and "does not advertise" in result[1]
    assert not any(x.get('method') == 'turn/start' for x in server.sent)


def test_plus_catalog_advertises_ultra_but_never_starts_turn(tmp_path):
    server = Server('plus')
    result, job = run(server, lambda *a, **k:None, tmp_path, codex_model='gpt-test', codex_reasoning='ultra')
    assert result[0] is False and 'Plus plan' in result[1]
    assert not any(x.get('method') == 'turn/start' for x in server.sent)
