import _boot  # noqa: F401

import asyncio
import http.client
import json
import threading
import time
import unittest
from types import SimpleNamespace

from job_manager import JobManager
from pixie_mcp_http import McpServer, declaration_to_tool, schema_to_json
from resource_locks import LockManager
from tool_router import ToolRouter

TOOLS = [{"name": "ue_spawn_actor", "description": "spawn", "inputSchema": {"type": "object", "properties": {}}},
         {"name": "ue_list_actors", "description": "list", "inputSchema": {"type": "object", "properties": {}}}]


def post(port, body, token=None, origin=None, raw=None, path="/mcp", method="POST"):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if origin:
        headers["Origin"] = origin
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
    conn.request(method, path, body=data, headers=headers)
    resp = conn.getresponse()
    payload = resp.read()
    conn.close()
    return resp.status, (json.loads(payload) if payload else None)


class SchemaTest(unittest.TestCase):
    def test_schema_conversion(self):
        Enum = SimpleNamespace(value="STRING")
        sub = SimpleNamespace(type=Enum, description="d", enum=["a", "b"], properties=None, required=None, items=None)
        obj = SimpleNamespace(type="Type.OBJECT", description=None, enum=None, properties={"x": sub},
                              required=["x"], items=None)
        self.assertEqual(schema_to_json(obj), {"type": "object", "properties": {
            "x": {"type": "string", "description": "d", "enum": ["a", "b"]}}, "required": ["x"]})
        self.assertEqual(schema_to_json(None), {"type": "object", "properties": {}})
        decl = SimpleNamespace(name="t", description="desc", parameters=None)
        self.assertEqual(declaration_to_tool(decl)["inputSchema"]["type"], "object")


class McpServerTest(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def call_tool(name, args, owner):
            self.calls.append((name, args, owner))
            if args.get("boom"):
                raise RuntimeError("bad")
            return "⛔ BLOCKED" if args.get("blocked") else "✅ fine"

        self.srv = McpServer(call_tool, lambda: TOOLS, "9.9")
        self.srv.start()
        self.token = self.srv.issue_token("claude:3")

    def tearDown(self):
        self.srv.stop()

    def test_auth_and_origin(self):
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        self.assertEqual(post(self.srv.port, ping)[0], 401)
        self.assertEqual(post(self.srv.port, ping, token="wrong")[0], 401)
        self.assertEqual(post(self.srv.port, ping, token=self.token, origin="https://evil.example")[0], 403)
        self.assertEqual(post(self.srv.port, ping, token=self.token, origin="http://localhost:3000")[0], 200)
        self.srv.revoke(self.token)
        self.assertEqual(post(self.srv.port, ping, token=self.token)[0], 401, "revoked token")

    def test_methods_and_paths(self):
        self.assertEqual(post(self.srv.port, None, token=self.token, method="GET")[0], 405)
        self.assertEqual(post(self.srv.port, {}, token=self.token, path="/other")[0], 404)
        self.assertEqual(post(self.srv.port, None, token=self.token, raw=b"{bad")[0], 400)

    def test_initialize_list_call(self):
        st, init = post(self.srv.port, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                        "params": {"protocolVersion": "2025-03-26"}}, token=self.token)
        self.assertEqual(st, 200)
        self.assertEqual(init["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(init["result"]["serverInfo"], {"name": "pixie", "version": "9.9"})
        st, init = post(self.srv.port, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                        "params": {"protocolVersion": "1999-01-01"}}, token=self.token)
        self.assertEqual(init["result"]["protocolVersion"], "2025-06-18", "unknown version → latest")
        st, body = post(self.srv.port, {"jsonrpc": "2.0", "method": "notifications/initialized"}, token=self.token)
        self.assertEqual((st, body), (202, None))
        _, lst = post(self.srv.port, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, token=self.token)
        self.assertEqual([t["name"] for t in lst["result"]["tools"]], ["ue_spawn_actor", "ue_list_actors"])
        _, res = post(self.srv.port, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                      "params": {"name": "ue_spawn_actor", "arguments": {"a": 1}}}, token=self.token)
        self.assertEqual(res["result"], {"content": [{"type": "text", "text": "✅ fine"}], "isError": False})
        self.assertEqual(self.calls[-1], ("ue_spawn_actor", {"a": 1}, "claude:3"), "owner comes from the token")
        _, res = post(self.srv.port, {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                      "params": {"name": "ue_spawn_actor", "arguments": {"blocked": 1}}}, token=self.token)
        self.assertTrue(res["result"]["isError"])
        _, res = post(self.srv.port, {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                                      "params": {"name": "ue_spawn_actor", "arguments": {"boom": 1}}}, token=self.token)
        self.assertTrue(res["result"]["isError"])
        self.assertIn("bad", res["result"]["content"][0]["text"])
        _, res = post(self.srv.port, {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                                      "params": {"name": "execute_terminal_command"}}, token=self.token)
        self.assertTrue(res["result"]["isError"], "tools outside the list are refused")
        self.assertEqual(len(self.calls), 3)
        _, res = post(self.srv.port, {"jsonrpc": "2.0", "id": 7, "method": "resources/list"}, token=self.token)
        self.assertEqual(res["error"]["code"], -32601)
        _, res = post(self.srv.port, {"id": 8, "method": "ping"}, token=self.token)
        self.assertEqual(res["error"]["code"], -32600)

    def test_malformed_params_return_json_rpc_errors_not_dropped_connections(self):
        for params in ("bad",42,["bad"]):
            with self.subTest(params=params):
                st,res=post(self.srv.port,{"jsonrpc":"2.0","id":9,"method":"tools/call","params":params},token=self.token)
                self.assertEqual(st,200)
                self.assertEqual(res["error"]["code"],-32602)
        for arguments in ("bad",[],42):
            st,res=post(self.srv.port,{"jsonrpc":"2.0","id":10,"method":"tools/call",
                "params":{"name":"ue_spawn_actor","arguments":arguments}},token=self.token)
            self.assertEqual(st,200)
            self.assertEqual(res["error"]["code"],-32602)
        self.assertEqual(self.calls,[])

    def test_bad_origin_and_non_ascii_token_do_not_crash_handler(self):
        ping={"jsonrpc":"2.0","id":1,"method":"ping"}
        self.assertEqual(post(self.srv.port,ping,token="é")[0],401)
        self.assertEqual(post(self.srv.port,ping,token=self.token,origin="http://[bad")[0],403)

    def test_batch(self):
        st, res = post(self.srv.port, [{"jsonrpc": "2.0", "id": 1, "method": "ping"},
                                       {"jsonrpc": "2.0", "method": "notifications/initialized"},
                                       {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}], token=self.token)
        self.assertEqual(st, 200)
        self.assertEqual([r["id"] for r in res], [1, 2])
        st, res = post(self.srv.port, [{"jsonrpc": "2.0", "method": "notifications/x"}], token=self.token)
        self.assertEqual(st, 202)

    def test_parallel_requests(self):
        results = []

        def worker(i):
            _, res = post(self.srv.port, {"jsonrpc": "2.0", "id": i, "method": "tools/call",
                                          "params": {"name": "ue_list_actors", "arguments": {"i": i}}}, token=self.token)
            results.append(res["id"])

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results), list(range(20)))


class EndToEndTest(unittest.TestCase):
    """MCP HTTP → ToolRouter on a running event loop → resource locks, as in main.py."""

    def test_claude_call_through_router(self):
        locks = LockManager()
        jobs = JobManager(locks)
        jobs.is_active_owner = lambda owner: True  # the calls come from a running Claude task
        router = ToolRouter(None, locks, jobs)
        router.register("ue_spawn_actor", lambda a: "✅ spawned " + str(a.get("n")))
        router.register("ue_list_actors", lambda a: "✅ [actors]")
        loop = asyncio.new_event_loop()
        thread = threading.Thread(target=loop.run_forever, daemon=True)
        thread.start()
        srv = McpServer(lambda n, a, o: router.call_from_thread(loop, n, a, o), lambda: TOOLS)
        srv.start()
        try:
            locks.acquire("claude:1", ["ue:level"], "first task")
            t1, t2 = srv.issue_token("claude:1"), srv.issue_token("claude:2")
            call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "ue_spawn_actor", "arguments": {"n": 1}}}
            _, ok = post(srv.port, call, token=t1)
            self.assertEqual(ok["result"]["content"][0]["text"], "✅ spawned 1")
            _, refused = post(srv.port, call, token=t2)
            self.assertTrue(refused["result"]["isError"])
            self.assertIn("first task", refused["result"]["content"][0]["text"])
            # Pixie is blocked from the level while claude:1 holds it.
            res = asyncio.run_coroutine_threadsafe(router.dispatch("ue_spawn_actor", {"n": 2}), loop).result(5)
            self.assertTrue(res.startswith("⛔ BLOCKED"))
            locks.release("claude:1")
            res = asyncio.run_coroutine_threadsafe(router.dispatch("ue_spawn_actor", {"n": 3}), loop).result(5)
            self.assertEqual(res, "✅ spawned 3")
        finally:
            srv.stop()
            loop.call_soon_threadsafe(loop.stop)
            thread.join(5)
            loop.close()


if __name__ == "__main__":
    unittest.main()
