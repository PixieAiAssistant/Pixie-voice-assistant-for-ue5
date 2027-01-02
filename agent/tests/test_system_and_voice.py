"""Second brain on the whole Windows PC, session deletion, voice input modes and speech-flow tuning."""

import _boot  # noqa: F401

import os
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import audio_control
import claude_agent as ca
import claude_tools as ct
import hotkeys
import localization as loc
import openrouter_agent as orr
import voice_flow
import win_system
from job_manager import Job, JobManager
from resource_locks import LockManager


def _reset_audio_state(mode: str = "free"):
    """Puts audio_control back to a known state between tests (it is a process-wide singleton)."""
    audio_control.set_voice_mode(mode)
    if mode != "toggle":
        audio_control.set_mic_muted(False)
    audio_control.set_ptt_held(False)


# ---------------------------------------------------------------------------
# Voice input modes: free talk / mic on-off button / push-to-talk
# ---------------------------------------------------------------------------

class VoiceModesTest(unittest.TestCase):
    def tearDown(self):
        _reset_audio_state("free")

    def test_normalize_and_defaults(self):
        self.assertEqual(audio_control.normalize_mic_mode("PTT"), "ptt")
        self.assertEqual(audio_control.normalize_mic_mode("nonsense"), "free")
        self.assertEqual(audio_control.normalize_mic_mode(None), "free")
        self.assertEqual(audio_control.MIC_MODES, ("free", "toggle", "ptt"))
        self.assertEqual(audio_control.DEFAULT_PTT_HOTKEY, "ctrl+shift+space")
        with mock.patch.object(audio_control, "load_config", return_value={}):
            self.assertEqual(audio_control.hotkeys()["ptt"], "ctrl+shift+space")

    def test_free_mode(self):
        _reset_audio_state("free")
        self.assertTrue(audio_control.listening())
        self.assertFalse(audio_control.mic_muted())
        audio_control.toggle_mic()
        self.assertFalse(audio_control.listening())
        self.assertTrue(audio_control.snapshot()["mic_muted"])
        audio_control.toggle_mic()
        self.assertTrue(audio_control.listening())

    def test_toggle_mode_starts_off_and_key_switches(self):
        _reset_audio_state("toggle")
        self.assertFalse(audio_control.listening(), "toggle mode: the mic starts off until the key is pressed")
        self.assertTrue(audio_control.snapshot()["mic_muted"])
        audio_control.toggle_mic()
        self.assertTrue(audio_control.listening(), "first press switches the mic on")
        audio_control.toggle_mic()
        self.assertFalse(audio_control.listening(), "second press switches it off")

    def test_push_to_talk_listens_only_while_held(self):
        _reset_audio_state("ptt")
        self.assertFalse(audio_control.listening(), "ptt idle: microphone is off")
        audio_control.set_ptt_held(True)
        self.assertTrue(audio_control.listening(), "ptt held: listening")
        self.assertTrue(audio_control.snapshot()["ptt_held"])
        audio_control.set_ptt_held(False)
        self.assertFalse(audio_control.listening(), "ptt released: off again")
        self.assertFalse(audio_control.snapshot()["ptt_held"])
        # holding the key again resumes (the manual mute is cleared by the hold itself)
        audio_control.set_ptt_held(True)
        audio_control.set_mic_muted(True)
        self.assertFalse(audio_control.listening(), "manual mute suspends ptt")
        audio_control.set_ptt_held(False)
        audio_control.set_ptt_held(True)
        self.assertTrue(audio_control.listening())

    def test_mode_is_reread_from_config(self):
        _reset_audio_state("free")
        with mock.patch.object(audio_control, "load_config", return_value={"mic_mode": "ptt"}):
            audio_control._mode_cache.update(at=0.0, mode=None)
            self.assertEqual(audio_control.voice_mode(), "ptt")
            self.assertFalse(audio_control.listening())
        audio_control.set_voice_mode("free")

    def test_ptt_hotkey_detection(self):
        self.assertIsNotNone(hotkeys.parse("ctrl+shift+space"))
        down = {0x11, 0x10, 0x20}
        self.assertTrue(hotkeys.ptt_is_down("ctrl+shift+space", lambda vk: vk in down))
        down.discard(0x10)
        self.assertFalse(hotkeys.ptt_is_down("ctrl+shift+space", lambda vk: vk in down),
                         "a missing modifier means the shortcut is not held")
        self.assertTrue(hotkeys.ptt_is_down("ctrl+space", lambda vk: vk in down))
        self.assertFalse(hotkeys.ptt_is_down("ctrl+shift+m", lambda vk: vk in down))
        self.assertFalse(hotkeys.ptt_is_down("garbage", lambda vk: True))


        self.assertFalse(hotkeys.ptt_is_down("garbage", lambda vk: True))


# ---------------------------------------------------------------------------
# Speech flow: server VAD tuning + local hold of a reply while the user speaks
# ---------------------------------------------------------------------------

class VoiceFlowTest(unittest.TestCase):
    def test_vad_settings_defaults_and_clamps(self):
        self.assertEqual(voice_flow.vad_settings({}), (1150, 300, "low", "high"))
        self.assertEqual(voice_flow.vad_settings({"vad_silence_ms": 99999}), (4000, 300, "low", "high"))
        self.assertEqual(voice_flow.vad_settings({"vad_silence_ms": 1}), (300, 300, "low", "high"))
        self.assertEqual(voice_flow.vad_settings({"vad_end_sensitivity": "HIGH", "vad_prefix_ms": 120}),
                         (1150, 120, "high", "high"))
        kw = voice_flow.activity_detection_kwargs(voice_flow.vad_settings({}))
        self.assertEqual(kw["end_of_speech_sensitivity"], "END_SENSITIVITY_LOW")
        self.assertEqual(kw["start_of_speech_sensitivity"], "START_SENSITIVITY_HIGH")
        self.assertEqual(kw["silence_duration_ms"], 1150)
        self.assertFalse(kw["disabled"])

    def test_hold_seconds(self):
        self.assertAlmostEqual(voice_flow.hold_seconds({}), 0.45)
        self.assertEqual(voice_flow.hold_seconds({"voice_hold_ms": 0}), 0.0)
        self.assertAlmostEqual(voice_flow.hold_seconds({"voice_hold_ms": 9000}), 3.0)

    def test_voice_activity_ignores_steady_noise(self):
        va = voice_flow.VoiceActivity()
        self.assertFalse(va.update(100, 1.0))
        self.assertFalse(va.update(120, 1.1))
        self.assertFalse(va.update(280, 1.2), "quiet room noise is not voice")
        self.assertTrue(va.update(800, 2.0), "speech is voice")
        self.assertAlmostEqual(va.last_voice, 2.0)
        self.assertAlmostEqual(va.quiet_for(2.4), 0.4)
        for i in range(200):                     # a quiet constant background lifts the floor
            va.update(200, 3.0 + i * 0.01)
        self.assertGreater(va.floor, 180)
        self.assertFalse(va.update(400, 6.0), "after the floor rose, 400 is background, not speech")
        self.assertTrue(va.update(800, 6.1))

    def test_hold_wait(self):
        self.assertEqual(voice_flow.hold_wait(10.0, 0.0, 0.45, 10.0), 0.0, "no voice yet -> ready at once")
        self.assertAlmostEqual(voice_flow.hold_wait(10.0, 10.3, 0.45, 10.0), 0.3)
        self.assertEqual(voice_flow.hold_wait(10.5, 10.3, 0.45, 10.0), 0.0, "voice ended -> ready")
        self.assertEqual(voice_flow.hold_wait(12.0, 99.0, 0.45, 10.0, max_hold=2.0), 0.0,
                         "the wait is bounded by max_hold")


# ---------------------------------------------------------------------------
# Deleting sessions (the second-brain window)
# ---------------------------------------------------------------------------

class DeleteSessionTest(unittest.TestCase):
    def setUp(self):
        self.jm = JobManager(LockManager())
        ct._console.clear()

    def tearDown(self):
        ct._console.clear()
        self.jm.shutdown()

    def test_delete_finished_job(self):
        job = self.jm.submit("openrouter", "t", lambda j: (True, "done"))
        self.jm.wait(job.id, 5)
        self.assertIn("deleted", self.jm.delete(job.id))
        self.assertIsNone(self.jm.get(job.id))
        self.assertEqual(self.jm.list(), [])
        self.assertIn("❌", self.jm.delete(job.id))

    def test_delete_running_job_hides_session_but_keeps_lock_until_worker_exits(self):
        gate = threading.Event()
        job = self.jm.submit("claude", "busy", lambda j: (gate.wait(5), "x"), resources=["ue:editor"])
        try:
            self.assertEqual(job.state, "running")
            self.assertTrue(self.jm.locks.held_by(job.owner))
            self.assertIn("deleted", self.jm.delete(job.id))
            self.assertIsNone(self.jm.get(job.id))
            self.assertNotIn(job,self.jm.list())
            self.assertTrue(job.cancel_requested)
            # A network/tool call that was already started can still mutate
            # the editor. Do not start a different task on that same resource.
            self.assertTrue(self.jm.locks.held_by(job.owner))
            self.assertTrue(self.jm.is_cancelled_owner(job.owner))
            next_job=self.jm.submit("openrouter","next",lambda j:(True,"ok"),resources=["ue:editor"])
            self.assertEqual(next_job.state,"queued")
        finally:
            gate.set()
        self.jm.wait(next_job.id,5)
        self.assertEqual(next_job.state,"done")
        self.assertEqual(job.state,"cancelled")
        self.assertFalse(self.jm.locks.held_by(job.owner))
        self.assertFalse(self.jm.is_active_owner(job.owner))
        self.assertFalse(any("busy" in text for text in self.jm.take_notes()))
        self.assertFalse(any("busy" in text for text in self.jm.take_announcements()))

    def test_console_delete_and_clear_finished(self):
        ct.configure_console(config=lambda: {}, jobs=self.jm, context=lambda: {}, mcp=lambda: None)
        done = self.jm.submit("openrouter", "done", lambda j: (True, "ok"))
        self.jm.wait(done.id, 5)
        gate = threading.Event()
        running = self.jm.submit("claude", "running", lambda j: (gate.wait(5), (True, ""))[1])
        time.sleep(0.1)
        ok, text = ct.console_delete(done.id)
        self.assertTrue(ok, text)
        self.assertIsNone(self.jm.get(done.id))
        self.assertEqual(ct.heavy_jobs(self.jm), [running])
        ok, text, removed = ct.console_clear_finished()
        self.assertTrue(ok)
        self.assertEqual(removed, 0, "a running session is kept")
        self.assertIsNotNone(self.jm.get(running.id))
        ok, text = ct.console_delete(999)
        self.assertFalse(ok)
        ok, text = ct.console_delete(running.id)
        self.assertTrue(ok, text)
        self.assertIsNone(self.jm.get(running.id))
        gate.set()


# ---------------------------------------------------------------------------
# System-level Windows tools (the second brain across the whole PC)
# ---------------------------------------------------------------------------

class WinSystemTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(_boot.tmpdir("sysroot"))
        (self.root / "Folder").mkdir()
        (self.root / "Folder" / "note.txt").write_text("alpha\nbeta\n", encoding="utf-8")

    def test_safety_guards(self):
        self.assertTrue(win_system.write_block_reason(r"C:\Windows\System32\drivers\etc\hosts"))
        self.assertTrue(win_system.write_block_reason(r"C:\Windows"))
        self.assertTrue(win_system.write_block_reason("C:\\"))
        self.assertTrue(win_system.write_block_reason(os.path.expanduser("~")),
                        "the user profile folder itself is never a write target")
        allowed = str(self.root / "out" / "file.txt")
        self.assertEqual(win_system.write_block_reason(allowed), "")
        self.assertEqual(win_system.write_block_reason(str(self.root / "new.txt")), "")
        self.assertIsNotNone(win_system.blocked_terminal_reason("format c:"))
        self.assertIsNotNone(win_system.blocked_terminal_reason("diskpart"))
        self.assertIsNotNone(win_system.blocked_terminal_reason("del /s C:\\Windows\\x"))
        self.assertIsNone(win_system.blocked_terminal_reason("echo hello"))
        self.assertIsNone(win_system.blocked_terminal_reason("Get-ChildItem C:\\Users"))

    def test_resolve_path(self):
        self.assertEqual(win_system.resolve_path("~"), os.path.expanduser("~"))
        self.assertEqual(win_system.resolve_path("sub/x.txt", str(self.root)),
                         os.path.normpath(os.path.join(str(self.root), "sub", "x.txt")))

    def test_file_operations_anywhere(self):
        target = str(self.root / "Folder" / "created.txt")
        self.assertTrue(win_system.write_file(target, "first\nsecond").startswith("✅"))
        self.assertEqual(win_system.read_file(target), "first\nsecond")
        self.assertEqual(win_system.read_file(target, 2, 2), "second")
        self.assertIn("✅", win_system.edit_file(target, "second", "third"))
        self.assertIn("third", win_system.read_file(target))
        self.assertIn("note.txt", win_system.list_dir(str(self.root / "Folder")))
        self.assertIn("third", win_system.search_files("third", str(self.root)))
        self.assertIn("created.txt", win_system.find_files("**/*.txt", str(self.root)))
        self.assertIn("✅", win_system.delete_path(target))
        self.assertFalse(os.path.exists(target))

    def test_mcp_tool_table(self):
        self.assertEqual({t["name"] for t in win_system.SYSTEM_TOOLS}, win_system.TOOL_NAMES)
        for tool in win_system.SYSTEM_TOOLS:
            self.assertEqual(tool["inputSchema"]["type"], "object", tool["name"])
            self.assertTrue(tool["description"].strip())
        self.assertTrue(win_system.call("kill_process", {"pid": os.getpid()}).startswith("❌"),
                        "Pixie never kills its own process")
        self.assertTrue(win_system.call("no_such_tool").startswith("❌"))


class SecondBrainSystemTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(_boot.tmpdir("project"))
        self.engine = Path(_boot.tmpdir("engine"))
        self.outside = Path(_boot.tmpdir("outside"))
        (self.root / "Source").mkdir()
        (self.root / "Source" / "Hero.cpp").write_text("void A();\n", encoding="utf-8")
        (self.outside / "notes.txt").write_text("outside the project", encoding="utf-8")

    def test_toolbox_works_across_the_pc(self):
        box = orr.Toolbox(str(self.root), config={})
        self.assertEqual(box.call("read_file", {"path": str(self.outside / "notes.txt")}),
                         "outside the project")
        from job_manager import Job
        from unittest import mock
        box.job = Job(7,"openrouter","test",[],state="running")
        target = self.outside / "new" / "plan.txt"
        with mock.patch("brain_approvals.request",return_value="allow"):
            self.assertTrue(box.call("write_file", {"path": str(target), "content": "plan"}).startswith("✅"))
            self.assertEqual(target.read_text(encoding="utf-8"), "plan")
            self.assertTrue(box.call("delete_path", {"path": str(target)}).startswith("✅"))
        self.assertFalse(target.exists())
        protected = box.call("write_file", {"path": r"C:\Windows\pixie_test.txt", "content": "x"})
        self.assertTrue(protected.startswith("❌") and "blocked" in protected, protected)
        blocked = box.call("run_command", {"command": "format c:"})
        self.assertTrue(blocked.startswith("❌") and "blocked" in blocked, blocked)

    def test_engine_folder_stays_read_only(self):
        box = orr.Toolbox(str(self.root), config={}, add_dirs=[str(self.engine)])
        self.assertTrue(box.call("write_file", {"path": str(self.engine / "E.h"), "content": "x"})
                        .startswith("❌"))

    def test_explicit_zone_still_locks_writes(self):
        box = orr.Toolbox(str(self.root), config={}, task_files=["Source"])
        self.assertTrue(box.call("write_file", {"path": "Source/Ok.cpp", "content": "x"}).startswith("✅"))
        zone = box.call("write_file", {"path": str(self.outside / "x.txt"), "content": "y"})
        self.assertTrue(zone.startswith("❌") and "zone" in zone, zone)

    def test_command_runs_without_a_project_folder(self):
        from job_manager import Job
        from unittest import mock
        box = orr.Toolbox("", config={},job=Job(7,"openrouter","test",[],state="running"))
        with mock.patch("brain_approvals.request",return_value="allow"):
            out = box.call("run_command", {"command": "echo hello-from-anywhere", "cwd": str(self.outside)})
        self.assertIn("exit code 0", out)
        self.assertIn("hello-from-anywhere", out)

    def test_claude_windows_task_has_no_ue_zone(self):
        self.assertEqual(ca.default_zone("windows", "D:/P"), [])
        self.assertEqual(ca.default_zone("system", "D:/P"), [])
        self.assertEqual(ca.default_zone("analysis", "D:/P"), [])
        zone = ct.zone_for({"kind": "windows", "files": r"C:\Tools\script.ps1"}, "D:/P")
        self.assertEqual(zone, ["file:c:/tools/script.ps1"], "no build/editor lock for a Windows task")
        self.assertEqual(ct.zone_for({"kind": "windows"}, "D:/P"), [])

    def test_delegate_windows_task_message(self):
        jm = JobManager(LockManager())
        ready = ca.ClaudeStatus("ready", cli="claude", method="claude.ai")
        try:
            res = ct.delegate({"task": "Install the missing tool and verify it works", "kind": "windows"},
                              config={}, jobs=jm, context=lambda: {"project_dir": "", "profile_dir": ""},
                              runner=lambda *a: (True, "ok"), status_check=lambda c: ready)
            self.assertIn("whole-PC task", res)
            self.assertEqual(jm.get(1).resources, [], "a whole-PC Windows task locks no Unreal zone")
            jm.wait(1, 5)
        finally:
            jm.shutdown()

    def test_claude_system_access_args_and_prompt(self):
        cmd = ca.build_command("claude", {}, None, "s.md", open_dirs=[str(self.outside)])
        self.assertIn("--add-dir", cmd)
        self.assertIn(str(self.outside), cmd)
        self.assertNotIn("--disallowedTools", cmd, "open dirs are writable, unlike the read-only engine dir")
        self.assertEqual(ca.system_open_dirs({"claude_system_access": False}), [])
        self.assertIn("WHOLE Windows PC", ca.system_text("English", 1))
        prompt = ca.build_prompt("TASK", {"windows_os": "Windows 11 (build 26100)",
                                          "profile_dir": r"C:\Users\me", "downloads_dir": r"C:\Users\me\Downloads"})
        self.assertIn("Windows 11", prompt)
        self.assertIn("Downloads", prompt)

    def test_prompts_teach_windows_delegation(self):
        self.assertIn("windows", ct.DELEGATION_PROMPT.lower())
        self.assertIn("claude_delegate", ct.DELEGATION_PROMPT)
        self.assertIn("WHOLE Windows PC", ct.DELEGATION_PROMPT)
        self.assertIn("WHOLE Windows PC", orr.SYSTEM_PROMPT)
        for tool in ("delete_path", "run_command", "list_dir", "read_file", "write_file"):
            self.assertIn(tool, orr.SYSTEM_PROMPT)


# ---------------------------------------------------------------------------
# Settings texts: the new Voice input card and session deletion in every language
# ---------------------------------------------------------------------------

class NewTextsTest(unittest.TestCase):
    def test_voice_input_texts_in_every_language(self):
        keys = set(loc._VOICE_INPUT["en"])
        self.assertIn("voice_input_section", keys)
        self.assertIn("voice_mode_ptt_hint", keys)
        self.assertEqual(set(loc._VOICE_INPUT), {"en", "ru", "uk", "es", "zh", "hi", "fr", "de"})
        for lang, texts in loc._VOICE_INPUT.items():
            self.assertEqual(set(texts), keys, f"{lang}: missing or extra voice-input texts")
            for key, value in texts.items():
                self.assertTrue(value.strip(), f"{lang}.{key} is empty")
            for merged_key in ("voice_input_section", "voice_mode_ptt", "voice_ptt_hotkey_label"):
                self.assertEqual(loc.UI_LOCALIZATION[lang][merged_key], texts[merged_key])
            # The segmented control has equal columns: short mode labels never get clipped by the widget.
            for mode_key in ("voice_mode_free", "voice_mode_toggle", "voice_mode_ptt"):
                self.assertLessEqual(len(texts[mode_key]), 18, f"{lang}.{mode_key} is too long for the switch")

    def test_brain_delete_texts(self):
        for lang, texts in loc._BRAIN.items():
            for key in ("brain_delete_title", "brain_delete_active", "brain_clear_finished"):
                self.assertTrue(texts.get(key, "").strip(), f"{lang}.{key} is missing")
        self.assertIn("{title}", loc._BRAIN["en"]["brain_delete_active"])


if __name__ == "__main__":
    unittest.main()
