"""Content tools (procedural textures/sounds, Google images, Blender, ue_import), the UE 5.9 Unreal MCP proxy, and the
Codex / Gemini CLI second brains — all without Unreal, Blender, the network or the CLIs installed."""

import _boot  # noqa: F401

import io
import json
import struct
import subprocess
import threading
import time
import unittest
import wave
import zlib
from pathlib import Path
from unittest import mock

import cli_brains
import claude_tools as ct
import content_tools as cont
import resource_locks as rl
import unreal_mcp as um
from job_manager import JobManager
from resource_locks import LockManager


def read_png(path: Path) -> tuple[int, int, int, bytes]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    i, idat, w, h, ct_ = 8, b"", 0, 0, 0
    while i < len(data):
        n = struct.unpack(">I", data[i:i + 4])[0]
        tag, body = data[i + 4:i + 8], data[i + 8:i + 8 + n]
        crc = struct.unpack(">I", data[i + 8 + n:i + 12 + n])[0]
        assert crc == zlib.crc32(tag + body) & 0xFFFFFFFF, "bad CRC"
        if tag == b"IHDR":
            w, h = struct.unpack(">II", body[:8])
            ct_ = body[9]
        elif tag == b"IDAT":
            idat += body
        i += 12 + n
    return w, h, ct_, zlib.decompress(idat)


class ProceduralTextureTest(unittest.TestCase):
    def setUp(self):
        self.out = _boot.tmpdir("tex")

    def test_every_pattern_makes_a_valid_png(self):
        for pattern in cont.PATTERNS:
            info = cont.make_texture(pattern, size=32, seed=1, folder=str(self.out))
            w, h, ctype, raw = read_png(Path(info["files"]["basecolor"]))
            self.assertEqual((w, h, ctype), (32, 32, 2), pattern)
            self.assertEqual(len(raw), 32 * (32 * 3 + 1), pattern)

    def test_pbr_set_and_power_of_two(self):
        info = cont.make_texture("bricks", name="Wall", size=100, maps="all", seed=3, folder=str(self.out))
        self.assertEqual(info["size"], 128, "rounded up to a power of two")
        self.assertEqual(set(info["files"]), {"basecolor", "normal", "roughness"})
        self.assertTrue(info["files"]["normal"].endswith("T_Wall_Normal.png"))
        self.assertEqual(read_png(Path(info["files"]["roughness"]))[2], 0, "roughness is greyscale")

    def test_seed_is_deterministic_and_aliases_work(self):
        a = cont.make_texture("stone", size=32, seed=9, folder=str(self.out), name="A")
        b = cont.make_texture("rock", size=32, seed=9, folder=str(self.out), name="B")
        self.assertEqual(a["pattern"], "rock")
        self.assertEqual(Path(a["files"]["basecolor"]).read_bytes(), Path(b["files"]["basecolor"]).read_bytes())

    def test_tileable_edges(self):
        info = cont.make_texture("noise", size=64, seed=5, folder=str(self.out))
        w, h, _, raw = read_png(Path(info["files"]["basecolor"]))
        row = lambda y: raw[y * (w * 3 + 1) + 1:(y + 1) * (w * 3 + 1)]
        first, last = row(0), row(h - 1)
        diff = sum(abs(a - b) for a, b in zip(first, last)) / len(first)
        self.assertLess(diff, 25, "top and bottom rows continue each other (seamless)")

    def test_unknown_pattern_and_colors(self):
        with self.assertRaises(ValueError):
            cont.make_texture("unicorn", size=16, folder=str(self.out))
        self.assertEqual(cont.parse_color("#ff0000", (0, 0, 0)), (255, 0, 0))
        self.assertEqual(cont.parse_color("red", (0, 0, 0)), (198, 40, 40))
        self.assertEqual(cont.parse_color("1, 0.5, 0", (0, 0, 0)), (255, 127, 0))
        self.assertEqual(cont.parse_color("nonsense", (1, 2, 3)), (1, 2, 3))


class ProceduralSoundTest(unittest.TestCase):
    def test_every_sound_is_a_valid_wav(self):
        out = _boot.tmpdir("snd")
        for kind in cont.SOUNDS:
            info = cont.make_sound(kind, duration=0.1, seed=2, folder=str(out))
            with wave.open(info["file"]) as w:
                self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate()), (1, 2, cont.SAMPLE_RATE))
                frames = w.readframes(w.getnframes())
            self.assertGreater(max(abs(v) for v in struct.unpack("<%dh" % (len(frames) // 2), frames)), 1000, kind)

    def test_aliases_and_limits(self):
        out = _boot.tmpdir("snd")
        self.assertEqual(cont.make_sound("pickup", folder=str(out))["kind"], "coin")
        self.assertEqual(cont.make_sound("wind", duration=999, folder=str(out))["seconds"], cont.MAX_SOUND_SECONDS)
        with self.assertRaises(ValueError):
            cont.make_sound("dragon_roar_of_doom", folder=str(out))


class ImageGenerationTest(unittest.TestCase):
    def test_off_by_default_never_calls_google(self):
        called = []
        with self.assertRaises(RuntimeError) as ctx:
            cont.generate_image("a brick wall", client_factory=lambda: called.append(1), config={})
        self.assertIn("turned off", str(ctx.exception))
        self.assertEqual(called, [])
        self.assertIn("❌", cont.run_tool("generate_image", {"prompt": "x"}))

    def test_saves_image_and_reports_quota(self):
        png = b"\x89PNG fake"

        class Part:
            inline_data = type("D", (), {"data": png, "mime_type": "image/png"})()

        class Resp:
            candidates = [type("C", (), {"content": type("X", (), {"parts": [Part()]})()})()]

        class Models:
            def __init__(self, error=None):
                self.error = error
                self.models = []

            def generate_content(self, model, contents, config):
                self.models.append(model)
                if self.error:
                    raise RuntimeError(self.error)
                return Resp()

        out = _boot.tmpdir("img")
        models = Models()
        with mock.patch.object(cont, "output_dir", return_value=out):
            info = cont.generate_image("poster", name="T_Poster", seamless=True,
                                       client_factory=lambda: type("Cl", (), {"models": models})(),
                                       config={"image_generation_enabled": True})
        self.assertEqual(Path(info["file"]).read_bytes(), png)
        self.assertEqual(models.models[0], cont.IMAGE_MODELS[0])
        quota = Models("429 RESOURCE_EXHAUSTED: quota")
        with self.assertRaises(RuntimeError) as ctx:
            cont.generate_image("poster", client_factory=lambda: type("Cl", (), {"models": quota})(),
                                config={"image_generation_enabled": True})
        self.assertIn("no image quota", str(ctx.exception))


class BlenderTest(unittest.TestCase):
    def test_runs_headless_with_prelude_and_export(self):
        out = _boot.tmpdir("bl") / "SM_Box.fbx"
        seen = {}

        def runner(cmd, **kw):
            seen["cmd"], seen["env"] = cmd, kw["env"]
            script = Path(cmd[cmd.index("--python") + 1]).read_text(encoding="utf-8")
            seen["script"] = script
            out.write_bytes(b"fbx")
            return subprocess.CompletedProcess(cmd, 0, "PIXIE_EXPORTED " + str(out) + "\n", "")

        with mock.patch.object(cont, "find_blender", return_value="C:/Blender/blender.exe"):
            info = cont.run_blender("bpy.ops.mesh.primitive_cube_add()", output=str(out), runner=runner, config={})
        self.assertEqual(info["file"], str(out))
        self.assertIn("--background", seen["cmd"])
        self.assertIn("def pixie_export", seen["script"])
        self.assertTrue(seen["script"].rstrip().endswith("pixie_export()"), "export added when the script forgot it")
        self.assertNotIn("GEMINI_API_KEY", seen["env"])

    def test_no_blender_and_failures(self):
        with mock.patch.object(cont, "find_blender", return_value=""):
            self.assertIn("Blender was not found", cont.run_tool("blender", {"script": "x"}))
        fail = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 3, "", "Traceback\nNameError: oops")
        with mock.patch.object(cont, "find_blender", return_value="b.exe"):
            with self.assertRaises(RuntimeError) as ctx:
                cont.run_blender("oops()", output=str(_boot.tmpdir("bl") / "x.fbx"), runner=fail, config={})
        self.assertIn("NameError", str(ctx.exception))


class ImportAndWiringTest(unittest.TestCase):
    def test_ue_import_sends_files_and_flags(self):
        sent = {}

        def fake_run(script, _transact=True, **kw):
            sent.update(kw, script=script, transact=_transact)
            return "✅ UE5: {}"

        with mock.patch("ue_blueprint_tools._run", fake_run):
            res = cont.ue_import({"files": "C:/a/T_Wall_BaseColor.png; C:/a/T_Wall_Normal.png",
                                  "destination": "/Game/Walls", "make_material": "true"})
        self.assertTrue(res.startswith("✅"))
        files = json.loads(sent["files_json"])
        self.assertEqual(len(files), 2)
        self.assertTrue(sent["make_material"])
        self.assertIn("AssetImportTask", sent["script"])
        compile(sent["script"].replace("_output", "print"), "import_script", "exec")

    def test_generate_with_import_to_imports(self):
        calls = []
        with mock.patch.object(cont, "ue_import", lambda a: calls.append(a) or "✅ imported"), \
                mock.patch.object(cont, "output_dir", return_value=_boot.tmpdir("gen")):
            res = cont.run_tool("generate_texture", {"pattern": "tiles", "size": 16, "maps": "all",
                                                     "import_to": "/Game/Tiles"})
        self.assertIn("✅ imported", res)
        self.assertEqual(calls[0]["destination"], "/Game/Tiles")
        self.assertTrue(calls[0]["make_material"], "a texture set builds a material")

    def test_locks_and_declarations(self):
        self.assertEqual(rl.tool_resources("ue_import", {"destination": "/Game/A"}), [rl.asset_key("/Game/A")])
        self.assertEqual(rl.tool_resources("generate_sound", {"kind": "coin"}), [])
        self.assertEqual(rl.tool_resources("generate_sound", {"import_to": "/Game/S"}), [rl.asset_key("/Game/S")])
        self.assertEqual(rl.tool_resources("unreal_mcp", {"action": "call"}), [rl.EDITOR])
        self.assertEqual(rl.tool_resources("unreal_mcp", {"action": "list_toolsets"}), [])
        names = {t["name"] for t in cont.mcp_tools()}
        self.assertTrue({"generate_texture", "generate_sound", "generate_image", "blender", "ue_import"} <= names)
        class FakeTypes:
            class Schema:
                def __init__(self, **kw):
                    self.kw = kw

            class FunctionDeclaration:
                def __init__(self, name, description, parameters):
                    self.name, self.description, self.parameters = name, description, parameters

        voice = {d.name for d in cont.build_declarations(FakeTypes)}
        self.assertEqual(voice, set(cont.VOICE_TOOLS))
        prompt = cont.brain_prompt("5.8", "")
        self.assertIn("generate_texture", prompt)
        self.assertIn("need UE 5.9+", prompt)
        self.assertIn("list_toolsets", cont.brain_prompt("5.9", ""))


# ---------------------------------------------------------------------------------------------- Unreal MCP
class FakeResp(io.BytesIO):
    def __init__(self, body: str, headers: dict):
        super().__init__(body.encode("utf-8"))
        self.headers = headers

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeServer:
    """Answers like UE 5.9's server: initialize gives a session id; replies come as SSE."""

    def __init__(self):
        self.calls = []

    def __call__(self, req, timeout=0):
        body = json.loads(req.data.decode("utf-8"))
        self.calls.append((body, dict(req.headers)))
        if "id" not in body:
            return FakeResp("", {})
        if body["method"] == "initialize":
            result = {"protocolVersion": um.PROTOCOL_VERSION, "capabilities": {}}
        else:
            name, args = body["params"]["name"], body["params"]["arguments"]
            if name == "list_toolsets":
                payload = {"toolsets": [{"name": "CommonUIToolset"}, {"name": "ShellToolset"}, {"name": "NiagaraToolsets"}]}
            else:
                payload = {"called": name, "args": args}
            result = {"content": [{"type": "text", "text": json.dumps(payload)}]}
        msg = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result})
        return FakeResp(f"event: message\ndata: {msg}\n\n", {"Content-Type": "text/event-stream",
                                                              "Mcp-Session-Id": "S1"})


class UnrealMcpTest(unittest.TestCase):
    def client(self):
        self.server = FakeServer()
        return um.Client("http://127.0.0.1:8000/mcp", opener=self.server)

    def test_not_available_before_59(self):
        res = um.call_tool({"action": "list_toolsets"}, client=self.client(), version="5.8", starter=lambda: "")
        self.assertIn("5.9+", res)
        self.assertEqual(self.server.calls, [])

    def test_list_hides_refused_toolsets(self):
        res = um.call_tool({"action": "list_toolsets"}, client=self.client(), version="5.9", starter=lambda: "")
        self.assertIn("CommonUIToolset", res)
        self.assertNotIn("ShellToolset", res)
        headers = self.server.calls[-1][1]
        self.assertEqual({k.lower(): v for k, v in headers.items()}.get("mcp-session-id"), "S1")

    def test_call_routes_through_call_tool_and_refuses_shell(self):
        c = self.client()
        res = um.call_tool({"action": "call", "toolset": "NiagaraToolsets", "tool": "SpawnSystem",
                            "arguments": '{"name": "Fire"}'}, client=c, version="5.9", starter=lambda: "")
        self.assertTrue(res.startswith("✅"), res)
        sent = self.server.calls[-1][0]["params"]
        self.assertEqual(sent["name"], "call_tool")
        self.assertEqual(sent["arguments"], {"tool_name": "SpawnSystem", "arguments": {"name": "Fire"},
                                             "toolset_name": "NiagaraToolsets"})
        refused = um.call_tool({"action": "call", "toolset": "ShellToolset", "tool": "Run"}, client=c, version="5.9",
                               starter=lambda: "")
        self.assertTrue(refused.startswith("⛔"))
        self.assertIn("FileSystem", "".join(um.BLOCKED_TOOLSETS.pattern) and "FileSystemToolset")
        self.assertTrue(um._blocked("FileSystemToolset") and um._blocked("MCPClientToolset"))
        self.assertFalse(um._blocked("PCGToolset"))

    def test_markdown_listing_is_compacted_and_filtered(self):
        listing = ("- Engine.LogSubsystem: Logs.\nmore text\n- ShellToolset.ShellToolset: Runs commands.\n"
                   "- NiagaraToolsets.NiagaraToolset: Effects " + "x" * 300 + "\n- Node\n- Pin\n")
        out = um._compact_listing(listing)
        self.assertIn("2 toolsets", out)
        self.assertIn("- Engine.LogSubsystem: Logs.", out)
        self.assertNotIn("Shell", out)
        self.assertNotIn("more text", out)
        self.assertLess(len(out.splitlines()[-1]), 200)

    def test_full_tool_name_and_slow_task_wait(self):
        c = self.client()
        um.call_tool({"action": "call", "tool": "Engine.LogSubsystem.GetVerbosity", "arguments": {}}, client=c,
                     version="5.9", starter=lambda: "")
        self.assertEqual(self.server.calls[-1][0]["params"]["arguments"]["toolset_name"], "Engine.LogSubsystem")
        busy = {"content": [{"type": "text", "text": "Not run: the Unreal Editor is running a slow task."}]}
        fake = type("C", (), {"session": "s", "url": "u", "call": lambda self, n, a: busy})()
        with mock.patch.object(um, "SLOW_TASK_WAIT", 0.0), mock.patch.object(um, "_sleep", lambda s: None):
            res = um.call_tool({"action": "list_toolsets"}, client=fake, version="5.9", starter=lambda: "")
        self.assertTrue(res.startswith("⏳"), res)

    def test_picking_a_59_project_turns_the_server_on(self):
        import ue_versions as uv
        proj = _boot.tmpdir("p59")
        (proj / "Game.uproject").write_text('{"EngineAssociation": "5.9"}', encoding="utf-8")
        uv.ensure_plugin(str(proj / "Game.uproject"), "5.9", install=lambda *a, **k: (False, "no_package", ""))
        self.assertIn("bAutoStartServer=True", um.user_settings_file(proj).read_text(encoding="utf-8"))
        old = _boot.tmpdir("p58")
        (old / "Game.uproject").write_text('{"EngineAssociation": "5.8"}', encoding="utf-8")
        uv.ensure_plugin(str(old / "Game.uproject"), "5.8", install=lambda *a, **k: (False, "no_package", ""))
        self.assertFalse(um.user_settings_file(old).exists(), "nothing written for 5.8")

    def test_down_server_tries_to_start_it(self):
        started = []

        def dead(req, timeout=0):
            raise OSError("connection refused")

        c = um.Client("http://127.0.0.1:1/mcp", opener=dead)
        res = um.call_tool({"action": "status"}, client=c, version="5.9", starter=lambda: started.append(1) or "")
        self.assertEqual(started, [1])
        self.assertIn("not answering", res)

    def test_enable_autostart_keeps_other_settings(self):
        proj = _boot.tmpdir("proj")
        ini = um.user_settings_file(proj)
        ini.parent.mkdir(parents=True)
        ini.write_text("[/Script/UnrealEd.EditorStyleSettings]\nbUseGrid=True\n\n"
                       f"[{um.SETTINGS_SECTION}]\nServerPortNumber=8123\nbAutoStartServer=False\n", encoding="utf-8")
        self.assertIn("enabled", um.enable_autostart(proj, "5.9"))
        text = ini.read_text(encoding="utf-8")
        self.assertIn("bUseGrid=True", text)
        self.assertIn("bAutoStartServer=True", text)
        self.assertNotIn("bAutoStartServer=False", text)
        self.assertEqual(um.endpoint(proj), "http://127.0.0.1:8123/mcp")
        self.assertEqual(um.enable_autostart(proj, "5.9"), "", "nothing to change the second time")
        self.assertEqual(um.enable_autostart(_boot.tmpdir("old"), "5.8"), "", "5.8 has no server")
        fresh = _boot.tmpdir("fresh")
        um.enable_autostart(fresh, "5.10")
        self.assertIn(f"[{um.SETTINGS_SECTION}]\nbAutoStartServer=True", um.user_settings_file(fresh).read_text())


# ---------------------------------------------------------------------------------------------- Codex / Gemini
CODEX_LINES = [
    '{"type":"thread.started","thread_id":"th-1"}',
    '{"type":"turn.started"}',
    '{"type":"item.started","item":{"id":"1","type":"command_execution","command":"dir","status":"in_progress"}}',
    '{"type":"item.completed","item":{"id":"1","type":"command_execution","command":"dir","aggregated_output":"a.txt","exit_code":0}}',
    '{"type":"item.started","item":{"id":"2","type":"mcp_tool_call","server":"pixie","tool":"generate_texture","arguments":{"pattern":"bricks"}}}',
    '{"type":"item.completed","item":{"id":"2","type":"mcp_tool_call","server":"pixie","tool":"generate_texture","status":"completed","result":"ok"}}',
    '{"type":"item.completed","item":{"id":"3","type":"agent_message","text":"Done: bricks imported."}}',
    '{"type":"turn.completed","usage":{"input_tokens":10}}',
]
GEMINI_LINES = [
    '{"type":"init","session_id":"g-7","model":"gemini-2.5-pro"}',
    '{"type":"message","role":"user","content":"task"}',
    '{"type":"tool_use","tool_name":"mcp__pixie__ue_import","tool_id":"t1","parameters":{"files":"a.png"}}',
    '{"type":"tool_result","tool_id":"t1","status":"success","output":"imported"}',
    '{"type":"message","role":"assistant","content":"All ","delta":true}',
    '{"type":"message","role":"assistant","content":"done.","delta":true}',
    '{"type":"result","status":"success","stats":{}}',
]


class KeepStdin(io.StringIO):
    def close(self):
        self.kept = self.getvalue()


class FakeProc:
    def __init__(self, lines, rc=0):
        self.stdin = KeepStdin()
        self.stdout = iter([ln + "\n" for ln in lines])
        self.stderr = iter([])
        self.returncode = rc

    def wait(self):
        return self.returncode

    def poll(self):
        return self.returncode


class FakeJob:
    id = 4
    cancel_requested = False

    def __init__(self):
        self.meta, self.progress, self.events = {}, [], []

    def add_progress(self, text):
        self.progress.append(text)

    def add_event(self, kind, text="", **extra):
        self.events.append((kind, text))


class CliBrainsTest(unittest.TestCase):
    def run_one(self, provider, lines, rc=0, mcp=None):
        seen = {}

        def popen(cmd, **kw):
            seen.update(cmd=cmd, env=kw["env"])
            seen["proc"] = FakeProc(lines, rc)
            if provider == "gemini" and mcp:
                seen["settings"] = json.loads(Path(kw["env"]["GEMINI_CLI_SYSTEM_SETTINGS_PATH"]).read_text())
            return seen["proc"]

        job = FakeJob()
        ok, text = cli_brains.run_task(job, provider, provider + ".cmd", "TASK BODY", {}, "", mcp, popen=popen)
        return ok, text, job, seen

    def test_codex_run(self):
        mcp = {"url": "http://127.0.0.1:5/mcp", "token": "tok"}
        ok, text, job, seen = self.run_one("codex", CODEX_LINES, mcp=mcp)
        self.assertTrue(ok)
        self.assertEqual(text, "Done: bricks imported.")
        self.assertEqual(job.meta["session_id"], "th-1")
        self.assertEqual(seen["cmd"][:3], ["codex.cmd", "exec", "--json"])
        self.assertEqual(seen["cmd"][-1], "-")
        self.assertIn('mcp_servers.pixie.url="http://127.0.0.1:5/mcp"', seen["cmd"])
        self.assertEqual(seen["env"]["PIXIE_MCP_TOKEN"], "tok")
        self.assertIn("<pixie_instructions>", seen["proc"].stdin.kept)
        self.assertIn("TASK BODY", seen["proc"].stdin.kept)
        kinds = [k for k, _ in job.events]
        self.assertIn("tool", kinds)
        self.assertIn("tool_result", kinds)
        self.assertIn("generate_texture", job.progress)

    def test_codex_resume_and_api_keys_hidden(self):
        with mock.patch.dict("os.environ", {"OPENAI_API_KEY": "sk-x", "GEMINI_API_KEY": "g"}):
            env = cli_brains.child_env("codex", {})
            self.assertNotIn("OPENAI_API_KEY", env)
            self.assertNotIn("GEMINI_API_KEY", env)
            self.assertIn("OPENAI_API_KEY", cli_brains.child_env("codex", {"codex_auth": "api_key"}))
        cmd = cli_brains.build_command("codex", "codex", {}, "D:/P", None, resume="th-1")
        self.assertEqual(cmd[-3:], ["resume", "th-1", "-"])

    def test_codex_limit_and_failure(self):
        lines = ['{"type":"thread.started","thread_id":"t"}',
                 '{"type":"turn.failed","error":{"message":"You\'ve hit your usage limit."}}']
        ok, text, _, _ = self.run_one("codex", lines, rc=1)
        self.assertFalse(ok)
        self.assertIn("limit", text)

    def test_gemini_run(self):
        mcp = {"url": "http://127.0.0.1:5/mcp", "token": "tok"}
        ok, text, job, seen = self.run_one("gemini", GEMINI_LINES, mcp=mcp)
        self.assertTrue(ok)
        self.assertEqual(text, "All done.")
        self.assertEqual(job.meta["session_id"], "g-7")
        self.assertIn("--output-format", seen["cmd"])
        self.assertIn("yolo", seen["cmd"])
        self.assertEqual(seen["settings"]["mcpServers"]["pixie"]["headers"]["Authorization"], "Bearer tok")
        self.assertIn("ue_import a.png", job.progress)

    def test_status_parsing(self):
        self.assertEqual(cli_brains.parse_codex_login(0, "Logged in using ChatGPT"), (True, "chatgpt"))
        self.assertEqual(cli_brains.parse_codex_login(0, "Logged in using an API key - sk-***"), (True, "api_key"))
        self.assertEqual(cli_brains.parse_codex_login(1, "Not logged in"), (False, ""))
        with mock.patch.object(cli_brains, "find_cli", return_value=None):
            self.assertEqual(cli_brains.check_status("codex", {}).code, "not_installed")
        self.assertEqual(cli_brains.check_status("gemini", {"gemini_enabled": False}).code, "disabled")
        with mock.patch.object(cli_brains, "find_cli", return_value="codex.cmd"):
            st = cli_brains.check_status("codex", {}, use_cache=False, runner=lambda c, e, t: (0, "Logged in using ChatGPT"))
        self.assertTrue(st.ready)
        self.assertEqual(st.code, "ready")
        home = _boot.tmpdir("home")
        (home / ".gemini").mkdir()
        with mock.patch.object(cli_brains, "_home", return_value=home):
            self.assertEqual(cli_brains.gemini_login_state(), (False, ""))
            (home / ".gemini" / "oauth_creds.json").write_text("{}")
            self.assertEqual(cli_brains.gemini_login_state(), (True, "google"))

    def test_install_needs_node(self):
        with mock.patch.object(cli_brains, "find_npm", return_value=None):
            self.assertEqual(cli_brains.install("codex", popen=lambda *a, **k: None), "no_node")
        opened = []
        with mock.patch.object(cli_brains, "find_npm", return_value="C:/node/npm.cmd"):
            self.assertEqual(cli_brains.install("gemini", popen=lambda cmd, **k: opened.append(cmd)), "")
        self.assertIn("@google/gemini-cli", str(opened[0]))


class DelegationProvidersTest(unittest.TestCase):
    def setUp(self):
        self.jm = JobManager(LockManager())
        self.ctx = lambda: {"project_dir": "", "engine_dir": "", "reply_language": "English"}

    def tearDown(self):
        self.jm.shutdown()

    def test_provider_aliases(self):
        self.assertEqual(ct.provider_for({"provider": "chatgpt"}, {}), "codex")
        self.assertEqual(ct.provider_for({"provider": "gemini"}, {}), "gemini")
        self.assertEqual(ct.provider_for({}, {"heavy_provider": "codex"}), "codex")
        self.assertEqual(ct.provider_for({}, {"heavy_provider": "nonsense"}), "opencode")

    def test_codex_task_runs_and_reports(self):
        ready = cli_brains.CliStatus("ready", cli="codex.cmd", provider="codex")
        done = threading.Event()

        def runner(job, cli, prompt, cfg, cwd, endpoint, dirs, **kw):
            job.meta["session_id"] = "th-9"
            done.set()
            return True, "ok"

        res = ct.delegate({"task": "Build a barrel model in Blender and import it.", "provider": "codex", "kind": "analysis"},
                          config={}, jobs=self.jm, context=self.ctx, runner=runner, status_check=lambda c: ready)
        self.assertIn("Codex started background task", res)
        self.assertTrue(done.wait(5))

    def test_not_ready_text(self):
        res = ct.delegate({"task": "Build a barrel model in Blender and import it.", "provider": "gemini"},
                          config={}, jobs=self.jm, context=self.ctx,
                          status_check=lambda c: cli_brains.CliStatus("not_installed", provider="gemini"))
        self.assertIn("Gemini CLI is not ready", res)


if __name__ == "__main__":
    unittest.main()
