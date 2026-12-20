"""Tests for Pixie's memory (long-term JSONL + short session notes)."""

import _boot  # noqa: F401

import os
import unittest
from unittest import mock

import pixie_memory as mem


class MemoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _boot.tmpdir("memory")
        self.env = mock.patch.dict(os.environ, {"PIXIE_MEMORY_DIR": str(self.tmp)})
        self.env.start()
        mem.configure({})
        mem.clear_all()

    def tearDown(self):
        mem.flush(1.0)
        mem.clear_all()
        mem.configure({})
        self.env.stop()

    def test_records_are_written_and_searched(self):
        mem.record("user", "Пиксель, давай сделаем спавн куба на платформе")
        mem.record("pixie", "Хорошо, соберу спавн куба через SpawnActor и MakeTransform")
        mem.record_tool("ue_bp_graph_edit", {"blueprint_path": "/Game/BP_SpawnCube"}, "✅ edited")
        self.assertTrue(mem.flush(2.0))
        path = mem.long_term_path()
        self.assertTrue(path.is_file())
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(lines), 3)
        found = mem.search("спавн куба")
        self.assertTrue(found.startswith("✅"), found)
        self.assertIn("User", found)
        self.assertIn("платформе", found)
        tool_found = mem.search("ue_bp_graph_edit edited")
        self.assertIn("Tool", tool_found)
        latest = mem.recent(2)
        self.assertIn("ue_bp_graph_edit", latest)
        self.assertIn("Nothing in long-term memory", mem.search("несуществующее-слово-xyz"))

    def test_empty_memory_answers_cleanly(self):
        self.assertIn("empty", mem.search("что угодно"))
        self.assertIn("empty", mem.recent(5))

    def test_pruning_removes_oldest_records(self):
        mem.configure({"memory_max_mb": 0.5})
        mem._state["max_mb"] = 0.002      # ~2 KB limit for a fast test
        for i in range(80):
            mem.record("user", f"record-{i:03d} " + ("x" * 180))
        self.assertTrue(mem.flush(4.0))
        path = mem.long_term_path()
        text = path.read_text(encoding="utf-8")
        self.assertLessEqual(len(text.encode("utf-8")), int(0.002 * 1024 * 1024) + 500)
        self.assertIn("record-079", text)
        self.assertNotIn("record-000", text)

    def test_disabled_memory_writes_nothing(self):
        mem.configure({"memory_enabled": False})
        mem.record("user", "это не должно записаться")
        mem.flush(1.0)
        self.assertFalse(mem.long_term_path().exists())
        self.assertIn("switched off", mem.remember("запомни это"))
        mem.configure({"memory_enabled": True, "memory_short_term": False})
        self.assertIn("switched off", mem.remember("запомни это"))

    def test_short_term_notes(self):
        self.assertIn("no notes", mem.recall())
        self.assertIn("Remembered", mem.remember("Переформулируй: куб стоит на платформе, высота 2 метра"))
        self.assertIn("Already remembered", mem.remember("Переформулируй: куб стоит на платформе, высота 2 метра"))
        mem.remember("второе: покажи список")
        recalled = mem.recall()
        self.assertIn("куб стоит на платформе", recalled)
        self.assertIn("второе", recalled)
        self.assertIn("Forgot 1", mem.forget("платформе"))
        self.assertNotIn("платформе", mem.recall())
        self.assertIn("Forgot 1", mem.forget())
        self.assertIn("no notes", mem.recall())

    def test_short_term_notes_are_capped(self):
        for i in range(40):
            mem.remember(f"note-{i}")
        notes = mem.short_notes()
        self.assertEqual(len(notes), mem.MAX_SHORT_NOTES)
        self.assertNotIn("note-0", [n["text"] for n in notes])
        self.assertIn("note-39", [n["text"] for n in notes])


if __name__ == "__main__":
    unittest.main()
