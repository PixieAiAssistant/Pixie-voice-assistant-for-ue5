"""Tests for the GDD cache and the memory/document prompt wiring in main.py."""

import _boot  # noqa: F401

import os
import unittest
from pathlib import Path
from unittest import mock

import gdd


class GddCacheTest(unittest.TestCase):
    def setUp(self):
        gdd._TEXT = ""
        gdd._CHUNKS = []
        gdd._CACHE.update(path="", mtime_ns=0, size=0)
        self.tmp = _boot.tmpdir("gdd")

    def test_short_document_goes_into_the_prompt_whole(self):
        path = self.tmp / "short.txt"
        path.write_text("Mechanics: jump with Space. Health is 100.", encoding="utf-8")
        text = gdd.load([str(path)])
        self.assertIn("Health is 100", text)
        self.assertFalse(gdd.is_large())
        self.assertIn("Health is 100", gdd.prompt_block())
        self.assertIn("Health is 100", gdd.search("health"))

    def test_large_document_uses_outline_and_search(self):
        body = "\n".join(f"Enemy type {i} has health {i * 10} and speed {i}." for i in range(600))
        path = self.tmp / "big.txt"
        path.write_text("GAME DESIGN\n1. Enemies\n" + body + "\n2. Weapons\nSword damage 25.", encoding="utf-8")
        text = gdd.load([str(path)])
        self.assertGreater(len(text), gdd.INLINE_LIMIT)
        self.assertTrue(gdd.is_large())
        block = gdd.prompt_block()
        self.assertIn("gdd_search", block)
        self.assertIn("1. Enemies", block)
        self.assertNotIn("Enemy type 599", block)
        result = gdd.search("enemy health 300")
        self.assertTrue(result.startswith("✅ GDD:"), result)
        self.assertIn("Enemy type 30", result)

    def test_reconnect_reuses_parsed_text_until_the_file_changes(self):
        path = self.tmp / "doc.txt"
        path.write_text("Version one: health 100", encoding="utf-8")
        with mock.patch.object(gdd, "_split", wraps=gdd._split) as split:
            first = gdd.load([str(path)])
            second = gdd.load([str(path)])
            self.assertEqual(first, second)
            self.assertEqual(split.call_count, 1, "an unchanged GDD is not parsed again")
            stat = os.stat(path)
            path.write_text("Version two: health 200!", encoding="utf-8")
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
            third = gdd.load([str(path)])
            self.assertIn("health 200", third)
            self.assertEqual(split.call_count, 2)


    def test_missing_selected_document_clears_previous_context(self):
        path=self.tmp/"old.txt"
        path.write_text("Old project health 100",encoding="utf8")
        self.assertTrue(gdd.load([str(path)]))
        self.assertEqual(gdd.load([str(self.tmp/"missing.txt")]),"")
        self.assertEqual(gdd.prompt_block(),"")
        self.assertIn("No GDD loaded",gdd.search("health"))


class MemoryWiringTest(unittest.TestCase):
    @property
    def main_src(self) -> str:
        return (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")

    def test_main_wires_memory_and_prompts(self):
        src = self.main_src
        for needle in ("pixie_memory.record(", "pixie_memory.record_tool(", "pixie_memory.configure(",
                       "pixie_memory.MEMORY_PROMPT", 'r.register("memory_search"', 'r.register("memory_remember"',
                       'name="memory_recall"', "RETOLD / REPHRASED TEXT"):
            self.assertIn(needle, src)

    def test_defaults_have_memory_settings(self):
        import config_loader
        for key in ("memory_enabled", "memory_long_term", "memory_short_term", "memory_max_mb"):
            self.assertIn(key, config_loader.DEFAULTS)

    def test_tool_prompt_describes_desktop_documents(self):
        src = self.main_src
        self.assertIn("OPEN THE USER'S DOCUMENTS", src)
        self.assertIn("open_app(files=[", src)
        self.assertIn("WRITING A NEW TEXT IN NOTEPAD", src)


if __name__ == "__main__":
    unittest.main()
