"""Tests for the OpenRouter second brain: config, status, models, tools, agent loop, delegation, localization."""

import _boot

import io
import json
import os
import re
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import claude_tools
import config_loader as cl
import localization as loc
import openrouter_agent as orr
from job_manager import Job, JobManager
from resource_locks import LockManager


class _Response:
    def __init__(self, payload):
        self._data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeHttp:
    """Stand-in for openrouter_agent._urlopen: serves scripted answers and records every request."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        if not self.responses:
            raise AssertionError("unexpected request: " + str(request.full_url))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], int) and item[0] >= 400:
            code, payload = item
            raise urllib.error.HTTPError(request.full_url, code, "error", {}, io.BytesIO(json.dumps(payload).encode()))
        return _Response(item)

    def body(self, index=-1):
        return json.loads(self.requests[index].data.decode("utf-8"))

    def url(self, index=-1):
        return self.requests[index].full_url

    def auth(self, index=-1):
        return self.requests[index].headers.get("Authorization")


def chat_reply(content=None, tool_calls=None, usage=None, finish_reason="stop"):
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    reply = {"choices": [{"message": message, "finish_reason": finish_reason}]}
    if usage is not None:
        reply["usage"] = usage
    return reply


def tool_call(name, args, call_id="call_1"):
    arguments = args if isinstance(args, str) else json.dumps(args)
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.path = _boot.tmpdir("orcfg") / "config.json"
        self._p = mock.patch.object(cl, "CONFIG_PATH", self.path)
        self._p.start()
        os.environ.pop("OPENROUTER_API_KEY", None)

    def tearDown(self):
        self._p.stop()

    def test_defaults(self):
        cfg = cl.load_config()
        self.assertEqual(cfg["heavy_provider"], "opencode")
        self.assertTrue(cfg["openrouter_enabled"])
        self.assertEqual(cfg["openrouter_model"], "")
        self.assertEqual(cfg["openrouter_max_cost_usd"], 0.5)
        self.assertEqual(cfg["openrouter_max_turns"], 100)

    @unittest.skipUnless(os.name == "nt", "DPAPI is Windows-only")
    def test_openrouter_key_encrypted_at_rest(self):
        secret = "sk-or-v1-TEST_not_a_real_key_0123456789"
        cl.save_config({**cl.DEFAULTS, "gemini_api_key": "AIzaGEM", "openrouter_api_key": secret})
        self.assertNotIn(secret, self.path.read_text(encoding="utf-8"))
        cfg = cl.load_config()
        self.assertEqual(cfg["openrouter_api_key"], secret)
        self.assertEqual(cfg["gemini_api_key"], "AIzaGEM")
        self.assertNotIn("openrouter_api_key_dpapi", cfg)

    @unittest.skipUnless(os.name == "nt", "DPAPI is Windows-only")
    def test_replace_key_drops_old_token(self):
        cl.save_config({**cl.DEFAULTS, "openrouter_api_key": "sk-or-old"})
        cl.save_config({**cl.DEFAULTS, "openrouter_api_key": "sk-or-new"})
        self.assertEqual(cl.load_config()["openrouter_api_key"], "sk-or-new")


class StatusTest(unittest.TestCase):
    def tearDown(self):
        orr.forget_status()
        os.environ.pop("OPENROUTER_API_KEY", None)

    def test_api_key_env_wins(self):
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": " sk-or-env \n"}):
            self.assertEqual(orr.api_key_from({"openrouter_api_key": "stored"}), "sk-or-env")
        self.assertEqual(orr.api_key_from({"openrouter_api_key": "stored"}), "stored")
        self.assertEqual(orr.api_key_from({}), "")

    def test_mask_key(self):
        self.assertEqual(orr.mask_key("sk-or-v1-abcdefgh"), "••••efgh")
        self.assertEqual(orr.mask_key("short"), "••••")
        self.assertEqual(orr.mask_key(""), "")

    def test_status_codes(self):
        orr.forget_status()
        self.assertEqual(orr.check_status({"openrouter_enabled": False}).code, "disabled")
        self.assertEqual(orr.check_status({}).code, "no_key")
        cfg = {"openrouter_api_key": "sk-or-key-1111", "openrouter_enabled": True}
        self.assertEqual(orr.check_status(cfg, validate=lambda k: {"label": "x"}).code, "no_model")
        ready = orr.check_status({**cfg, "openrouter_model": "deepseek/deepseek-chat"},
                                 validate=lambda k: {"label": "x"})
        self.assertEqual((ready.code, ready.model, ready.ready), ("ready", "deepseek/deepseek-chat", True))
        self.assertEqual(ready.key_tail, "••••1111")

    def test_bad_key_and_network(self):
        orr.forget_status()
        cfg = {"openrouter_api_key": "sk-or-bad", "openrouter_enabled": True}
        http = FakeHttp((401, {"error": {"message": "No auth credentials found"}}))
        with mock.patch.object(orr, "_urlopen", http):
            self.assertEqual(orr.check_status(cfg, use_cache=False).code, "invalid_key")
        orr.forget_status()
        http = FakeHttp(urllib.error.URLError("getaddrinfo failed"), urllib.error.URLError("getaddrinfo failed"))
        with mock.patch.object(orr, "_urlopen", http):
            self.assertEqual(orr.check_status(cfg, use_cache=False).code, "network")

    def test_status_checks_the_key_endpoint(self):
        orr.forget_status()
        http = FakeHttp({"data": {"label": "sk-or-…"}})
        with mock.patch.object(orr, "_urlopen", http):
            orr.check_status({"openrouter_api_key": "sk-or-good", "openrouter_model": "m/x"}, use_cache=False)
        self.assertTrue(http.url().endswith("/api/v1/key"))
        self.assertEqual(http.auth(), "Bearer sk-or-good")


class ModelsTest(unittest.TestCase):
    def test_parse_models(self):
        models = orr.parse_models({"data": [
            {"id": "deepseek/deepseek-chat", "name": "DeepSeek Chat",
             "supported_parameters": ["tools", "temperature"],
             "context_length": 131072, "pricing": {"prompt": "0.00000027", "completion": "0.0000011"}},
            {"id": "plain/chat", "name": "Plain", "supported_parameters": ["temperature"]},
            {"id": "", "name": "broken"},
            "junk",
        ]})
        self.assertEqual(len(models), 2)
        first = models[0]
        self.assertTrue(first["tools"])
        self.assertAlmostEqual(first["prompt_price"], 0.27)
        self.assertAlmostEqual(first["completion_price"], 1.1)
        self.assertEqual(first["context_length"], 131072)
        self.assertFalse(models[1]["tools"])
        self.assertIsNone(models[1]["prompt_price"])

    def test_list_models_tools_only(self):
        http = FakeHttp({"data": [
            {"id": "a/tool", "name": "A", "supported_parameters": ["tools"]},
            {"id": "b/chat", "name": "B", "supported_parameters": []},
        ]})
        with mock.patch.object(orr, "_urlopen", http):
            models = orr.list_models(api_key="sk-or-x", tools_only=True)
        self.assertEqual([m["id"] for m in models], ["a/tool"])
        self.assertTrue(http.url().endswith("/api/v1/models"))

    def test_resolve_model(self):
        models = orr.parse_models({"data": [
            {"id": "x/other", "name": "Other", "supported_parameters": ["tools"]},
            {"id": "deepseek/deepseek-chat", "name": "DS", "supported_parameters": ["tools"]},
        ]})
        self.assertEqual(orr.resolve_model("x/other", models), "x/other")
        self.assertEqual(orr.resolve_model("", models), "deepseek/deepseek-chat")
        self.assertEqual(orr.resolve_model("", []), orr.PREFERRED_MODELS[0])
        self.assertEqual(orr.resolve_model("retired/model", models), "deepseek/deepseek-chat",
                         "a model that vanished from the list falls back to the first preferred one")


class ModelsSyncTest(unittest.TestCase):
    """Prices are real (GET /models) and kept in sync: disk cache + refresh on the timeline."""

    def setUp(self):
        self.dir = _boot.tmpdir("ormodels")
        self._p = mock.patch.object(orr, "models_cache_path", lambda: self.dir / orr.MODELS_CACHE_FILE)
        self._p.start()

    def tearDown(self):
        self._p.stop()

    def payload(self, prompt="0.00000027"):
        return {"data": [
            {"id": "deepseek/deepseek-chat", "name": "DeepSeek Chat", "supported_parameters": ["tools"],
             "context_length": 131072, "pricing": {"prompt": prompt, "completion": "0.0000011"}},
            {"id": "plain/chat", "name": "Plain", "supported_parameters": []},
        ]}

    def test_first_sync_downloads_then_the_cache_answers(self):
        http = FakeHttp(self.payload())
        with mock.patch.object(orr, "_urlopen", http):
            models, fetched = orr.sync_models(api_key="sk-or-x")
        self.assertEqual(len(models), 2)
        self.assertGreater(fetched, 0)
        self.assertTrue(http.url().endswith("/api/v1/models"))

        def no_network(*a, **k):
            raise AssertionError("GET /models must not be called again inside the timeline")

        with mock.patch.object(orr, "_urlopen", no_network):
            again, fetched_again = orr.sync_models()
        self.assertEqual(fetched_again, fetched)
        self.assertAlmostEqual(again[0]["prompt_price"], 0.27, places=6)
        self.assertEqual([m["id"] for m in orr.tools_models(again)], ["deepseek/deepseek-chat"])

    def test_stale_cache_is_refreshed_on_the_next_start(self):
        orr.save_models_cache(orr.parse_models(self.payload()), time.time() - orr.MODELS_MAX_AGE - 60)
        http = FakeHttp(self.payload("0.00000050"))
        with mock.patch.object(orr, "_urlopen", http):
            models, _fetched = orr.sync_models()
        self.assertEqual(len(http.requests), 1)
        self.assertAlmostEqual(models[0]["prompt_price"], 0.5, places=6)

    def test_force_resync_reads_the_new_prices_right_away(self):
        with mock.patch.object(orr, "_urlopen", FakeHttp(self.payload("0.00000027"))):
            orr.sync_models()
        http = FakeHttp(self.payload("0.00000050"))
        with mock.patch.object(orr, "_urlopen", http):
            models, _fetched = orr.sync_models(force=True)
        self.assertEqual(len(http.requests), 1)
        self.assertAlmostEqual(models[0]["prompt_price"], 0.5, places=6)

    def test_offline_keeps_the_last_synced_prices(self):
        with mock.patch.object(orr, "_urlopen", FakeHttp(self.payload())):
            first, _fetched = orr.sync_models()
        offline = FakeHttp(urllib.error.URLError("getaddrinfo failed"), urllib.error.URLError("getaddrinfo failed"))
        with mock.patch.object(orr, "_urlopen", offline):
            models, fetched = orr.sync_models(force=True)
        self.assertEqual([m["id"] for m in models], [m["id"] for m in first])
        self.assertGreater(fetched, 0)

    def test_empty_cache_and_offline_raises(self):
        self.assertEqual(orr.load_models_cache(), ([], 0.0))
        offline = FakeHttp(urllib.error.URLError("offline"), urllib.error.URLError("offline"))
        with mock.patch.object(orr, "_urlopen", offline):
            with self.assertRaises(Exception):
                orr.sync_models()


class PickerTest(unittest.TestCase):
    def test_search_matches_name_or_id_by_every_word(self):
        names = {
            "deepseek/deepseek-v4.1-flash-1214": "DeepSeek: DeepSeek V4.1 Flash 1214",
            "anthropic/claude-opus-5": "Anthropic: Claude Opus 5",
            "qwen/qwen3-coder": "Qwen: Qwen3 Coder 480B",
        }
        self.assertEqual(orr.filter_models(names, ""), list(names))
        self.assertEqual(orr.filter_models(names, "deepseek"), ["deepseek/deepseek-v4.1-flash-1214"])
        self.assertEqual(orr.filter_models(names, "DEEPSEEK flash"), ["deepseek/deepseek-v4.1-flash-1214"])
        self.assertEqual(orr.filter_models(names, "qwen3-coder"), ["qwen/qwen3-coder"])
        self.assertEqual(orr.filter_models(names, "opus"), ["anthropic/claude-opus-5"])
        self.assertEqual(orr.filter_models(names, "gpt-6"), [])
        self.assertEqual(orr.filter_models(names, "  "), list(names))


class SetupPageSourceTest(unittest.TestCase):
    """Regressions from the 1.3.13 field test of the OpenRouter page (back button, huge dropdown)."""

    def setUp(self):
        agent = Path(__file__).resolve().parent.parent
        self.page = (agent / "openrouter_setup.py").read_text(encoding="utf-8")
        self.shell = (agent / "app_shell.py").read_text(encoding="utf-8")

    def test_back_and_done_restore_the_home_screen(self):
        # Both used to call _close_setup_page: the page was destroyed and the home cards never came
        # back, so the window stayed empty. They must call _close_setup (close + repack the home).
        # Three pages now: Claude, OpenRouter and Codex/Gemini CLI (cli_setup.py).
        self.assertEqual(self.shell.count("on_back=self._close_setup,"), 3)
        self.assertIn("cli_setup.CliSetupPage", self.shell)
        self.assertNotIn("on_back=self._close_setup_page", self.shell)

    def test_no_dropdown_taller_than_the_window(self):
        # A CTkOptionMenu with 400+ models opened a list over the whole screen; the picker is a
        # searchable pop-up (ModelPickerPopup, used by the home card's "Model" row since 1.9.7).
        self.assertNotIn("option_menu", self.page)
        self.assertIn("class ModelPickerPopup", self.page)
        for key in ("openrouter_setup_pick_search", "openrouter_setup_pick_count",
                    "openrouter_setup_pick_sync_btn"):
            self.assertIn(key, self.page)

    def test_home_screen_syncs_prices_on_every_launch(self):
        self.assertIn("openrouter_agent.sync_models()", self.shell)
        self.assertIn("_sync_openrouter_prices", self.shell)


class ToolboxTest(unittest.TestCase):
    def setUp(self):
        self.root = _boot.tmpdir("proj")
        (self.root / "Source").mkdir()
        (self.root / "Source" / "Hero.cpp").write_text("void A();\nvoid B();\n", encoding="utf-8")
        (self.root / "bin.dat").write_bytes(b"\x00\x01binary")
        self.engine = _boot.tmpdir("engine")
        (self.engine / "Engine.h").write_text("engine header", encoding="utf-8")

    def box(self, task_files=None, allow_shell=True):
        return orr.Toolbox(str(self.root), config={"openrouter_allow_shell": allow_shell},
                           add_dirs=[str(self.engine)], task_files=task_files)

    def test_list_and_read(self):
        box = self.box()
        listing = box.call("list_dir", {})
        self.assertIn("Source/", listing)
        self.assertIn("bin.dat", listing)
        self.assertEqual(box.call("read_file", {"path": "Source/Hero.cpp"}), "void A();\nvoid B();")
        self.assertIn("engine header", box.call("read_file", {"path": str(self.engine / "Engine.h")}),
                      "the read-only engine folder is readable")
        self.assertTrue(box.call("read_file", {"path": str(_boot.tmpdir("other") / "x.txt")}).startswith("❌"))

    def test_write_edit_and_zone(self):
        box = self.box(task_files=["Source"])
        self.assertTrue(box.call("write_file", {"path": "Source/New.h", "content": "int x = 1;"}).startswith("✅"))
        self.assertTrue(box.call("edit_file", {"path": "Source/New.h", "old_text": "1", "new_text": "2"}).startswith("✅"))
        self.assertIn("int x = 2;", (self.root / "Source" / "New.h").read_text(encoding="utf-8"))
        self.assertTrue(box.call("edit_file", {"path": "Source/New.h", "old_text": "missing",
                                               "new_text": "x"}).startswith("❌"))
        zone = box.call("write_file", {"path": "Config/Default.ini", "content": "x"})
        self.assertTrue(zone.startswith("❌") and "zone" in zone, zone)
        engine = box.call("write_file", {"path": str(self.engine / "Engine.h"), "content": "x"})
        self.assertTrue(engine.startswith("❌") and "read-only" in engine, engine)
        outside = box.call("write_file", {"path": str(_boot.tmpdir("out") / "x.txt"), "content": "x"})
        self.assertTrue(outside.startswith("❌"))

    def test_search_skips_binaries(self):
        box = self.box()
        self.assertIn("Source/Hero.cpp:2", box.call("search_files", {"query": r"void\s+B"}))
        self.assertEqual(box.call("search_files", {"query": "zzzz-not-there"}), "No matches.")

    def test_explicit_task_file_outside_project(self):
        explicit = _boot.tmpdir("explicit") / "Note.txt"
        box = orr.Toolbox(str(self.root), config={}, task_files=[str(explicit)],job=Job(7,"openrouter","test",[],state="running"))
        with mock.patch("brain_approvals.request",return_value="allow"):
            self.assertTrue(box.call("write_file", {"path": str(explicit), "content": "x"}).startswith("✅"))
        self.assertEqual(box.call("read_file", {"path": str(explicit)}), "x")
        stray = _boot.tmpdir("stray") / "other.txt"
        self.assertTrue(box.call("read_file", {"path": str(stray)}).startswith("❌"),
                        "a path that is neither the project nor the task's files stays unreadable")

    def test_unknown_tool_and_shell(self):
        off = self.box(allow_shell=False)
        self.assertIn("disabled", off.call("run_command", {"command": "echo hi"}))
        self.assertTrue(off.call("some_tool", {}).startswith("❌ Unknown tool"))
        on = self.box(allow_shell=True)
        on.job = Job(7, "openrouter", "test", [], state="running")
        with mock.patch("brain_approvals.request",return_value="allow"):
            out = on.call("run_command", {"command": "echo pixie-shell-test"})
        self.assertIn("exit code 0", out)
        self.assertIn("pixie-shell-test", out)


class McpClientTest(unittest.TestCase):
    def test_connect_and_call(self):
        http = FakeHttp(
            {"jsonrpc": "2.0", "id": 1, "result": {"serverInfo": {"name": "pixie"}}},
            b"",
            {"jsonrpc": "2.0", "id": 2, "result": {"tools": [
                {"name": "ue_list_actors", "description": "List actors",
                 "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}}}]}},
            {"jsonrpc": "2.0", "id": 3, "result": {"content": [{"type": "text", "text": "✅ 3 actors"}]}},
        )
        client = orr.McpClient("http://127.0.0.1:9/mcp", "tok-1")
        with mock.patch.object(orr, "_urlopen", http):
            tools = client.connect()
            text = client.call_tool("ue_list_actors", {"query": "x"})
        self.assertEqual(tools[0]["function"]["name"], "ue_list_actors")
        self.assertEqual(tools[0]["function"]["parameters"]["type"], "object")
        self.assertEqual(client.tool_names, {"ue_list_actors"})
        self.assertEqual(text, "✅ 3 actors")
        self.assertEqual(http.auth(0), "Bearer tok-1")
        self.assertEqual(http.body(2)["method"], "tools/list")
        self.assertEqual(http.body(3)["params"]["name"], "ue_list_actors")

    def test_error_and_refusal(self):
        client = orr.McpClient("http://127.0.0.1:9/mcp", "tok-1")
        with mock.patch.object(orr, "_urlopen", FakeHttp({"jsonrpc": "2.0", "id": 1,
                                                          "error": {"code": -32601, "message": "Method not found"}})):
            with self.assertRaises(orr.OpenRouterError) as ctx:
                client.connect()
        self.assertEqual(ctx.exception.code, "mcp")
        with mock.patch.object(orr, "_urlopen", FakeHttp(
                {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "not allowed"}],
                                                        "isError": True}})):
            client._next_id = 0
            text = client.call_tool("ue_undo", {})
        self.assertEqual(text, "❌ not allowed")


class RunTaskTest(unittest.TestCase):
    def setUp(self):
        orr.forget_status()
        os.environ.pop("OPENROUTER_API_KEY", None)
        self.root = _boot.tmpdir("task")
        self.cfg = {"openrouter_api_key": "sk-or-test-key", "openrouter_model": "deepseek/deepseek-chat",
                    "openrouter_max_turns": 10, "openrouter_max_cost_usd": 0.5, "openrouter_timeout_min": 5}

    def job(self):
        return Job(7, "openrouter", "task", [])

    def test_repeated_observations_end_with_partial_result(self):
        http=FakeHttp(*(chat_reply(None,tool_calls=[tool_call("list_dir",{},str(i))]) for i in range(3)))
        with mock.patch.object(orr,"_urlopen",http):
            ok,text=orr.run_task(self.job(),"m/x","task",self.cfg,str(self.root),None)
        self.assertFalse(ok)
        self.assertIn("Partial result",text)

    def test_local_failure_is_terminal(self):
        http=FakeHttp(chat_reply(None,tool_calls=[tool_call("generate_asset",{"prompt":"cabinet"})]))
        with mock.patch.object(orr,"_urlopen",http), mock.patch.object(orr.Toolbox,"call",return_value="❌ GameAsset-Tex exit 74") as call:
            ok,text=orr.run_task(self.job(),self.cfg["openrouter_model"],"test",self.cfg,str(self.root),None)
        self.assertFalse(ok)
        self.assertIn("GameAsset-Tex",text)
        call.assert_called_once()

    def test_tool_call_then_final_answer(self):
        http = FakeHttp(
            chat_reply(None, tool_calls=[tool_call("write_file", {"path": "Source/New.h", "content": "int x;"})],
                       usage={"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.02}),
            chat_reply("Created Source/New.h.", usage={"prompt_tokens": 4, "completion_tokens": 3, "cost": 0.01}),
        )
        job = self.job()
        with mock.patch.object(orr, "_urlopen", http):
            ok, text = orr.run_task(job, self.cfg["openrouter_model"], "TASK: add a header", self.cfg,
                                    str(self.root), None)
        self.assertTrue(ok)
        self.assertEqual(text, "Created Source/New.h.")
        self.assertEqual((self.root / "Source" / "New.h").read_text(encoding="utf-8"), "int x;")
        self.assertEqual(job.meta["turns"], 2)
        self.assertAlmostEqual(job.meta["cost_usd"], 0.03)
        self.assertEqual(job.meta["model"], "deepseek/deepseek-chat")
        self.assertTrue(job.progress and "write_file" in job.progress[-1], job.progress)
        first = http.body(0)
        self.assertEqual(first["model"], "deepseek/deepseek-chat")
        names = [t["function"]["name"] for t in first["tools"]]
        self.assertIn("write_file", names)
        self.assertIn("run_command", names)
        second = http.body(1)["messages"]
        self.assertEqual(second[-1]["role"], "tool")
        self.assertIn("Wrote", second[-1]["content"])
        self.assertIn("OpenRouter task #7", second[0]["content"])

    def test_cost_limit_stops_the_task(self):
        cfg = dict(self.cfg, openrouter_max_cost_usd=0.5)
        http = FakeHttp(chat_reply(None, tool_calls=[tool_call("list_dir", {}, "c1")], usage={"cost": 1.25}),
                        chat_reply(None, tool_calls=[tool_call("list_dir", {}, "c2")], usage={"cost": 1.25}))
        with mock.patch.object(orr, "_urlopen", http):
            ok, text = orr.run_task(self.job(), "m/x", "TASK", cfg, str(self.root), None)
        self.assertFalse(ok)
        self.assertIn("cost limit", text)
        self.assertEqual(len(http.requests), 1, "no further request after the limit is hit")

    def test_step_limit_stops_the_task(self):
        cfg = dict(self.cfg, openrouter_max_turns=2)
        http = FakeHttp(chat_reply(None, tool_calls=[tool_call("list_dir", {}, "c1")]),
                        chat_reply(None, tool_calls=[tool_call("list_dir", {}, "c2")]))
        with mock.patch.object(orr, "_urlopen", http):
            ok, text = orr.run_task(self.job(), "m/x", "TASK", cfg, str(self.root), None)
        self.assertFalse(ok)
        self.assertIn("2 steps", text)
        self.assertEqual(len(http.requests), 2)

    def test_auth_error_is_explained(self):
        http = FakeHttp((401, {"error": {"message": "No auth credentials found"}}),
                        (401, {"error": {"message": "No auth credentials found"}}))
        with mock.patch.object(orr, "_urlopen", http):
            ok, text = orr.run_task(self.job(), "m/x", "TASK", self.cfg, str(self.root), None)
        self.assertFalse(ok)
        self.assertIn("did not accept the API key", text)

    def test_early_cancel_makes_no_requests(self):
        job = self.job()
        job.cancel_requested = True
        http = FakeHttp()
        with mock.patch.object(orr, "_urlopen", http):
            ok, text = orr.run_task(job, "m/x", "TASK", self.cfg, str(self.root), None)
        self.assertFalse(ok)
        self.assertIn("cancelled", text)
        self.assertEqual(http.requests, [])

    def test_missing_key_or_model(self):
        ok, text = orr.run_task(self.job(), "m/x", "TASK", {"openrouter_api_key": ""}, str(self.root), None)
        self.assertFalse(ok)
        self.assertIn("API key", text)
        ok, text = orr.run_task(self.job(), "", "TASK", {"openrouter_api_key": "sk-or-test-key"}, str(self.root), None)
        self.assertFalse(ok)
        self.assertIn("no model", text)


class RunTaskMcpTest(unittest.TestCase):
    def setUp(self):
        orr.forget_status()
        os.environ.pop("OPENROUTER_API_KEY", None)
        self.root = _boot.tmpdir("taskmcp")
        self.cfg = {"openrouter_api_key": "sk-or-test-key", "openrouter_model": "deepseek/deepseek-chat",
                    "openrouter_max_turns": 10, "openrouter_max_cost_usd": 0.5, "openrouter_timeout_min": 5}

    def job(self):
        return Job(3, "openrouter", "task", [])

    def test_unreal_tools_through_mcp(self):
        mcp = {"url": "http://127.0.0.1:9/mcp", "token": "tok-9"}
        http = FakeHttp(
            {"jsonrpc": "2.0", "id": 1, "result": {}},
            b"",
            {"jsonrpc": "2.0", "id": 2, "result": {"tools": [
                {"name": "ue_list_actors", "description": "List actors",
                 "inputSchema": {"type": "object", "properties": {}}}]}},
            chat_reply(None, tool_calls=[tool_call("ue_list_actors", {})]),
            {"jsonrpc": "2.0", "id": 3, "result": {"content": [{"type": "text", "text": "✅ actors listed"}]}},
            chat_reply("Listed the actors."),
        )
        with mock.patch.object(orr, "_urlopen", http):
            ok, text = orr.run_task(self.job(), "m/x", "TASK", self.cfg, str(self.root), mcp)
        self.assertTrue(ok)
        self.assertEqual(text, "Listed the actors.")
        self.assertIn("ue_list_actors", [t["function"]["name"] for t in http.body(3)["tools"]])
        self.assertEqual(http.body(4)["params"]["name"], "ue_list_actors")
        self.assertIn("✅ actors listed", http.body(5)["messages"][-1]["content"])

    def test_mcp_down_is_noted_but_the_task_runs(self):
        mcp = {"url": "http://127.0.0.1:9/mcp", "token": "tok-9"}
        http = FakeHttp(urllib.error.URLError("refused"), chat_reply("Done without the editor."))
        with mock.patch.object(orr, "_urlopen", http):
            ok, text = orr.run_task(self.job(), "m/x", "TASK", self.cfg, str(self.root), mcp)
        self.assertTrue(ok)
        self.assertIn("Done without the editor.", text)
        self.assertIn("Unreal tools were not available", text)
        self.assertIn("Unreal editor tools are not available", http.body(1)["messages"][1]["content"])


class DelegateTest(unittest.TestCase):
    READY = orr.OpenRouterStatus("ready", model="deepseek/deepseek-chat")

    def setUp(self):
        self.jm = JobManager(LockManager())
        self.ctx = lambda: {"project_dir": "D:/Proj", "engine_dir": "", "reply_language": "Russian"}

    def tearDown(self):
        self.jm.shutdown()

    def test_provider_for(self):
        self.assertEqual(claude_tools.provider_for({"provider": "openrouter"}, {"heavy_provider": "claude"}),
                         "openrouter")
        self.assertEqual(claude_tools.provider_for({}, {"heavy_provider": "openrouter"}), "openrouter")
        self.assertEqual(claude_tools.provider_for({"provider": "auto"}, {"heavy_provider": "openrouter"}),
                         "openrouter")
        self.assertEqual(claude_tools.provider_for({}, {}), "opencode")

    def test_config_provider_picks_openrouter_runner(self):
        seen = {}

        def runner(job, model, prompt, cfg, cwd, endpoint, add_dirs):
            seen.update(model=model, prompt=prompt, cfg=cfg, cwd=cwd, endpoint=endpoint)
            return True, "Added it."

        res = claude_tools.delegate({"task": "Add a health component to the hero class please."},
                                    config={"heavy_provider": "openrouter", "openrouter_max_cost_usd": 0.5},
                                    jobs=self.jm, context=self.ctx, runner=runner,
                                    openrouter_status_check=lambda c: self.READY)
        self.assertTrue(res.startswith("✅ OpenRouter (deepseek/deepseek-chat) started background task #1"), res)
        job = self.jm.wait(1, 5)
        self.assertEqual(job.kind, "openrouter")
        self.assertEqual(seen["model"], "deepseek/deepseek-chat")
        self.assertEqual(seen["cfg"]["task_files"], [])
        ann = self.jm.take_announcements()
        self.assertIn("for OpenRouter", ann[0])

    def test_explicit_provider_wins(self):
        res = claude_tools.delegate({"task": "Add a health component to the hero class please.",
                                     "provider": "openrouter"},
                                    config={"heavy_provider": "claude", "openrouter_max_cost_usd": 0.5},
                                    jobs=self.jm, context=self.ctx,
                                    runner=lambda *a: (True, "ok"),
                                    openrouter_status_check=lambda c: self.READY)
        self.assertIn("OpenRouter", res)

    def test_not_ready_message(self):
        for code in ("disabled", "no_key", "invalid_key", "no_model", "network", "error"):
            res = claude_tools.delegate({"task": "Add a health component to the hero class please.",
                                         "provider": "openrouter"},
                                        config={}, jobs=self.jm, context=self.ctx,
                                        openrouter_status_check=lambda c, code=code: orr.OpenRouterStatus(code))
            self.assertTrue(res.startswith("❌ OpenRouter is not connected"), res)
            self.assertIn("Second brain for heavy tasks", res)
        self.assertEqual(self.jm.list(), [])


class LocalizationTest(unittest.TestCase):
    LANGS = ("en", "ru", "uk", "es", "zh", "hi", "fr", "de")

    def assert_table(self, table: dict):
        en = table["en"]
        self.assertTrue(en)
        for lang in self.LANGS:
            texts = table.get(lang) or {}
            self.assertTrue(texts, f"no texts for {lang}")
            for key, english in en.items():
                self.assertTrue(str(texts.get(key, "")).strip(), f"{lang}.{key} is missing")
                self.assertEqual(set(re.findall(r"\{(\w+)\}", english)),
                                 set(re.findall(r"\{(\w+)\}", texts[key])),
                                 f"{lang}.{key}: format fields differ from English")
                self.assertEqual(loc.UI_LOCALIZATION[lang][key], texts[key], f"{lang}.{key} is not merged")

    def test_card_and_setup_texts(self):
        self.assert_table(loc._OPENROUTER_CARD)
        self.assert_table(loc._OPENROUTER_SETUP)

    def test_heavy_card_title(self):
        for lang in self.LANGS:
            self.assertTrue(str(loc._("heavy_card_title", lang)).strip())
            self.assertNotEqual(loc._("heavy_card_title", lang), "heavy_card_title")
        self.assertNotIn("claude_card_title", loc.UI_LOCALIZATION["en"])

    def test_page_keys_exist(self):
        agent = Path(__file__).resolve().parent.parent
        setup_keys = set(re.findall(r'"(openrouter_setup_[\w]+)"',
                                    (agent / "openrouter_setup.py").read_text(encoding="utf-8")))
        self.assertTrue(setup_keys)
        self.assertEqual(sorted(k for k in setup_keys if k not in loc._OPENROUTER_SETUP["en"]), [])
        card_keys = set(re.findall(r'"(openrouter_[\w]+)"',
                                   (agent / "app_shell.py").read_text(encoding="utf-8")))
        known = set(loc._OPENROUTER_CARD["en"]) | {"openrouter_setup", "openrouter_enabled"}
        self.assertEqual(sorted(k for k in card_keys if k not in known), [])


if __name__ == "__main__":
    unittest.main()


class TestOpenRouterSetupCallbacks(unittest.TestCase):
    def test_api_key_failure_callback_outlives_exception_handler(self):
        import openrouter_setup as setup
        from types import SimpleNamespace
        for error, code, detail in (
                (orr.OpenRouterError("auth","Invalid key"),"auth","Invalid key"),
                (RuntimeError("Connection failed"),"default","Connection failed")):
            with self.subTest(code=code):
                queued=[]
                page=SimpleNamespace(_checking=False,_key_value="test-key",
                    _key_error="",_key_detail="",_config={},_render=mock.Mock(),
                    _ui=queued.append,_key_check_failed=mock.Mock())
                def launch(*args,**kwargs):
                    return SimpleNamespace(start=kwargs["target"])
                with mock.patch.object(setup.threading,"Thread",side_effect=launch), \
                     mock.patch.object(orr,"validate_key",side_effect=error):
                    setup.OpenRouterSetupPage._start_check_key(page)
                self.assertEqual(len(queued),1)
                queued[0]()  # Tk executes after the exception variable is cleared
                page._key_check_failed.assert_called_once_with(code,detail)


    def test_api_key_not_reported_saved_when_config_write_fails(self):
        import openrouter_setup as setup
        from types import SimpleNamespace
        page=SimpleNamespace(_checking=True,_config={},_key_form_open=True,
                             _key_check_failed=mock.Mock(),_apply_status=mock.Mock())
        with mock.patch.object(setup,"update_config",return_value={"openrouter_api_key":"new-key"}), \
             mock.patch.object(setup,"load_config",return_value={"openrouter_api_key":"old-key"}), \
             mock.patch.object(orr,"forget_status") as forget:
            setup.OpenRouterSetupPage._key_check_done(page,"new-key",{}, {})
        page._key_check_failed.assert_called_once_with("default")
        page._apply_status.assert_not_called()
        forget.assert_not_called()
        self.assertNotIn("openrouter_api_key",page._config)
        self.assertTrue(page._key_form_open)
