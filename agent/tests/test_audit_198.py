"""Audit after the Windows stress run: programs, settings and files the user must not lose."""

from __future__ import annotations

import _boot  # noqa: F401  (first)

import ast
import json
import os
import unittest
from pathlib import Path
from unittest import mock

import config_loader
import licensing
import openrouter_agent
import tool_router
import ue_versions
import win_apps
import win_system

AGENT = Path(_boot.AGENT_DIR)


def _from_main(*names):
    """Functions/constants of main.py without importing it (it needs the hardware libraries)."""
    tree = ast.parse((AGENT / "main.py").read_text(encoding="utf-8"))
    body = [n for n in tree.body
            if getattr(n, "name", None) in names
            or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) in names)]
    space = {}
    exec("from __future__ import annotations", space)
    exec(compile(ast.Module(body=body, type_ignores=[]), "main.py", "exec"), space)
    return space


class ProcessTreeTest(unittest.TestCase):
    TABLE = {10: (1, "pixie.exe"), 20: (10, "pixie.exe"), 30: (20, "unrealeditor.exe"), 31: (30, "shadercompile.exe"),
             32: (30, "cmd.exe"), 40: (20, "claude.exe"), 41: (40, "node.exe"), 42: (40, "rg.exe"),
             50: (20, "notepad.exe"), 60: (20, "powershell.exe"), 70: (20, "cmd.exe"), 80: (1, "explorer.exe")}

    def test_programs_opened_for_the_user_survive_stop(self):
        found = win_apps.own_process_tree(20, table=self.TABLE, with_windows={30, 50, 60})
        self.assertEqual(sorted(found), [20, 40, 41, 42, 70])

    def test_an_app_without_a_window_yet_survives_too(self):
        found = win_apps.own_process_tree(20, table=self.TABLE, with_windows=set())
        self.assertFalse({30, 31, 32, 50} & set(found), found)

    def test_venv_launcher_and_its_real_python_are_one_agent(self):
        table = {1: (0, "x.exe"), 5: (1, "python.exe"), 6: (5, "python.exe"), 7: (6, "calc.exe"), 8: (6, "git.exe")}
        self.assertEqual(sorted(win_apps.own_process_tree(5, table=table, with_windows={6, 7})), [5, 6, 8])

    def test_never_ourselves(self):
        me = os.getpid()
        self.assertNotIn(me, win_apps.own_process_tree(5, table={5: (1, "pixie.exe"), me: (5, "pixie.exe")},
                                                       with_windows=set()))

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_real_table_knows_this_process(self):
        self.assertEqual(win_apps.process_table()[os.getpid()][0], os.getppid())

    def test_dashboard_does_not_kill_the_whole_tree(self):
        src = (AGENT / "app_shell.py").read_text(encoding="utf-8")
        self.assertNotIn('"/T"', src)
        self.assertNotIn('"wmic"', src)


class KeysTest(unittest.TestCase):
    def test_parse_keys(self):
        parse = _from_main("_parse_keys", "KEY_ALIASES", "SCANCODES")["_parse_keys"]
        self.assertEqual(parse("Ctrl+S"), (["ctrl", "s"], []))
        self.assertEqual(parse("ctrl++"), (["ctrl", "shift", "="], []))
        self.assertEqual(parse("ctrl+banana"), (["ctrl"], ["banana"]))


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.path = _boot.tmpdir("cfg") / "config.json"
        for patch in (mock.patch.object(config_loader, "CONFIG_PATH", self.path),
                      mock.patch.object(config_loader.time, "sleep")):
            patch.start()
            self.addCleanup(patch.stop)

    def test_locked_file_is_never_replaced_with_defaults(self):
        config_loader.save_config({**config_loader.DEFAULTS, "assistant_name": "Zoya"})
        before = self.path.read_bytes()
        with mock.patch.object(Path, "read_text", side_effect=PermissionError), \
                mock.patch.object(Path, "read_bytes", side_effect=PermissionError):
            config_loader.update_config(pixie_volume=5)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(config_loader.load_config()["assistant_name"], "Zoya")
        with mock.patch.object(Path, "read_text", side_effect=PermissionError):
            self.assertEqual(config_loader.load_config()["assistant_name"], "Zoya", "the last good copy")

    def test_unreadable_config_with_cached_copy_is_not_overwritten(self):
        config_loader.save_config({**config_loader.DEFAULTS,"assistant_name":"Old"})
        config_loader.load_config()
        self.path.write_text(json.dumps({**config_loader.DEFAULTS,"assistant_name":"New"}),encoding="utf-8")
        before=self.path.read_bytes()
        with mock.patch.object(Path,"read_text",side_effect=PermissionError), \
             mock.patch.object(Path,"read_bytes",side_effect=PermissionError):
            config_loader.update_config(pixie_volume=5)
        self.assertEqual(self.path.read_bytes(),before)

    @unittest.skipUnless(os.name=="nt","Windows cross-process config mutex")
    def test_two_processes_preserve_independent_settings(self):
        import subprocess,sys,time
        config_loader.save_config({**config_loader.DEFAULTS,"assistant_name":"Before","pixie_volume":50})
        script = """
import sys,time
from pathlib import Path
import config_loader as c
c.CONFIG_PATH=Path(sys.argv[1])
flag=c.CONFIG_PATH.with_suffix(".first")
second=c.CONFIG_PATH.with_suffix(".second")
if sys.argv[2]=="first":
    original=c.save_config
    def delayed(data):
        flag.touch()
        deadline=time.monotonic()+5
        while not second.exists() and time.monotonic()<deadline: time.sleep(.01)
        time.sleep(.7)
        original(data)
    c.save_config=delayed
    c.update_config(assistant_name="First")
else:
    second.touch()
    c.update_config(pixie_volume=17)
"""
        proc=subprocess.Popen([sys.executable,"-B","-c",script,str(self.path),"first"],cwd=AGENT)
        try:
            # config_loader.time.sleep is mocked by setUp, use a real wait here.
            import threading
            deadline=time.monotonic()+5
            while not self.path.with_suffix(".first").exists() and time.monotonic()<deadline:
                threading.Event().wait(.01)
            self.assertTrue(self.path.with_suffix(".first").exists())
            result=subprocess.run([sys.executable,"-B","-c",script,str(self.path),"second"],cwd=AGENT,timeout=10)
            self.assertEqual(result.returncode,0)
            self.assertEqual(proc.wait(10),0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        cfg=config_loader.load_config()
        self.assertEqual(cfg["assistant_name"],"First")
        self.assertEqual(cfg["pixie_volume"],17)

    def test_damaged_file_is_kept(self):
        self.path.write_text('{"assistant_name": "Zo', encoding="utf-8")
        config_loader.load_config()
        self.assertIn("Zo", self.path.with_name("config.json.broken").read_text(encoding="utf-8"))

    def test_missing_provider_of_an_old_config_stays_claude(self):
        self.path.write_text(json.dumps({"config_version": 4}), encoding="utf-8")
        self.assertEqual(config_loader.load_config()["heavy_provider"], "claude")

    def test_no_temp_files_left(self):
        config_loader.update_config(pixie_volume=7)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["config.json"])


class LicenseTest(unittest.TestCase):
    def test_busy_config_is_not_overwritten_by_the_key(self):
        path = _boot.tmpdir("lic") / "config.json"
        path.write_text('{"language": "ru"}', encoding="utf-8")
        with mock.patch.object(licensing.time, "sleep"), \
                mock.patch.object(Path, "read_text", side_effect=PermissionError):
            with self.assertRaises(OSError):
                licensing._save_license_key("a.b", path)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"language": "ru"})
        licensing._save_license_key("a.b", path)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"language": "ru", "license_key": "a.b"})

    def test_unreachable_server_is_asked_once(self):
        with mock.patch.object(licensing, "_read_state", return_value={}), \
                mock.patch.dict(licensing._REVOCATION_FAILED, clear=True), \
                mock.patch.object(licensing, "_check_revocation_detail", return_value=None) as ask:
            for _ in range(5):
                self.assertIsNone(licensing._revocation_reason("k", allow_network=True))
            self.assertEqual(ask.call_count, 1)
            licensing._revocation_reason("k", allow_network=True, force=True)
            self.assertEqual(ask.call_count, 2)


class FilesTest(unittest.TestCase):
    def setUp(self):
        self.dir = _boot.tmpdir("files")
        codecs = mock.patch.object(win_system, "ANSI_CODECS", ("cp1251",))     # CI runs on an English Windows
        codecs.start()
        self.addCleanup(codecs.stop)
        self.box = openrouter_agent.Toolbox(str(self.dir))

    def test_edit_keeps_cp1251_and_crlf(self):
        path = self.dir / "a.txt"
        for edit in (lambda: win_system.edit_file(str(path), "один", "два"),
                     lambda: self.box.call("edit_file", {"path": "a.txt", "old_text": "один", "new_text": "два"})):
            path.write_bytes("привет\r\nодин\r\n".encode("cp1251"))
            self.assertTrue(edit().startswith("✅"))
            self.assertEqual(path.read_bytes(), "привет\r\nдва\r\n".encode("cp1251"))

    def test_long_file_says_where_to_continue(self):
        (self.dir / "big.txt").write_text("\n".join(f"line {i}" for i in range(1, 5001)), encoding="utf-8")
        text = self.box.call("read_file", {"path": "big.txt"})
        self.assertLessEqual(len(text), openrouter_agent.TOOL_RESULT_LIMIT)
        start = int(text.rsplit("start_line=", 1)[1].rstrip(")"))
        self.assertIn(f"line {start - 1}\n", text)
        self.assertTrue(self.box.call("read_file", {"path": "big.txt", "start_line": start}).startswith(f"line {start}\n"))

    def test_partial_search_is_not_called_no_matches(self):
        for i in range(5):
            (self.dir / f"{i}.txt").write_text("x", encoding="utf-8")
        with mock.patch.object(openrouter_agent, "SEARCH_FILE_LIMIT", 3):
            self.assertIn("NOT searched", self.box.call("search_files", {"query": "needle"}))
        self.assertEqual(self.box.call("search_files", {"query": "needle"}), "No matches.")

    def test_gdd_in_cp1251(self):
        import gdd
        path = self.dir / "gdd.txt"
        path.write_bytes("Герой прыгает и стреляет".encode("cp1251"))
        self.assertEqual(gdd.load([str(path)]), "Герой прыгает и стреляет")

    def test_utf16_ini(self):
        path = self.dir / "Engine.ini"
        path.write_bytes(b"\xff\xfe" + "[A]\r\nPath=D:/Игра\r\n".encode("utf-16-le"))
        self.assertTrue(ue_versions.set_ini_key(path, "B", "k", "1"))
        self.assertEqual(path.read_bytes().decode("utf-16"), "[A]\r\nPath=D:/Игра\r\n\r\n[B]\r\nk=1\r\n")
        self.assertFalse(ue_versions.set_ini_key(path, "B", "k", "1"))

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_system_folder(self):
        windir = os.environ["WINDIR"]
        self.assertTrue(win_system.in_system_folder(windir + r"\System32\x.dll"))
        self.assertFalse(win_system.in_system_folder(windir + r"Stuff\x.txt"))


class WindowMatchTest(unittest.TestCase):
    def test_browser_is_not_closed_for_a_page_title(self):
        hit = (1, "Telegram Web - Google Chrome", 2, "chrome")
        self.assertTrue(win_apps._only_a_browser_tab("telegram", hit))
        self.assertFalse(win_apps._only_a_browser_tab("chrome", hit))

    def test_program_beats_a_browser_title(self):
        windows = [(1, "Notepad tips - Google Chrome"), (2, "a.txt - Notepad")]
        exes = {1: "chrome.exe", 2: "notepad.exe"}
        with mock.patch.object(win_apps, "top_windows", return_value=windows), \
                mock.patch.object(win_apps, "window_pid", side_effect=lambda h: h), \
                mock.patch.object(win_apps, "_pid", side_effect=lambda h: h), \
                mock.patch.object(win_apps, "_exe", side_effect=lambda p: exes[p]), \
                mock.patch.object(win_apps, "_title", side_effect=lambda h: dict(windows)[h]), \
                mock.patch.object(win_apps.user32, "GetForegroundWindow", return_value=0):
            self.assertEqual(win_apps.find_window("notepad")[0], 2)


class RouterTest(unittest.TestCase):
    def test_new_request_forgets_finished_calls_of_pixie_only(self):
        router = tool_router.ToolRouter()
        router._recent = {tool_router.PIXIE + "|a": 1, "claude:1|a": 2}
        router.new_request()
        self.assertEqual(router._recent, {"claude:1|a": 2})


class ShortcutSourceTest(unittest.TestCase):
    def test_num_lock_is_not_alt(self):
        for name in ("onboarding.py", "control_pill.py"):
            self.assertNotIn("e.state & 0x8:", (AGENT / name).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
