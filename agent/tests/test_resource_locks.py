import _boot  # noqa: F401

import threading
import unittest

import resource_locks as rl
from resource_locks import BUILD, EDITOR, LEVEL, LockManager


class KeysTest(unittest.TestCase):
    def test_file_key_normalizes(self):
        self.assertEqual(rl.file_key(r"D:\Proj\Source\\"), "file:d:/proj/source")
        self.assertEqual(rl.file_key('"D:\\Proj\\A.cpp"'), "file:d:/proj/a.cpp")
        self.assertEqual(rl.file_key(""), "")

    def test_asset_key_variants(self):
        self.assertEqual(rl.asset_key("/Game/BP/BP_Hero.BP_Hero_C"), "asset:/game/bp/bp_hero")
        self.assertEqual(rl.asset_key("Blueprint'/Game/BP/BP_Hero.BP_Hero'"), "asset:/game/bp/bp_hero")
        self.assertEqual(rl.asset_key("BP/BP_Hero"), "asset:/game/bp/bp_hero")
        self.assertEqual(rl.asset_key("/Game/BP/"), "asset:/game/bp")
        self.assertEqual(rl.asset_key(None), "")

    def test_normalize_loose_names(self):
        self.assertEqual(rl.normalize("level"), LEVEL)
        self.assertEqual(rl.normalize("Live Coding"), BUILD)
        self.assertEqual(rl.normalize("editor"), EDITOR)
        self.assertEqual(rl.normalize("UE:Level"), LEVEL)
        self.assertEqual(rl.normalize("/Game/X"), "asset:/game/x")
        self.assertTrue(rl.normalize(r"C:\x\y").startswith("file:c:/x/y"))
        self.assertEqual(rl.normalize("  "), "")


class OverlapTest(unittest.TestCase):
    def test_paths(self):
        self.assertTrue(rl.overlaps("file:d:/p/source", "file:d:/p/source/a.cpp"))
        self.assertTrue(rl.overlaps("file:d:/p/source/a.cpp", "file:d:/p/source"))
        self.assertFalse(rl.overlaps("file:d:/p/src", "file:d:/p/source"))
        self.assertFalse(rl.overlaps("file:d:/p/source", "file:d:/p/sources/a.cpp"))
        self.assertTrue(rl.overlaps("asset:/game/bp", "asset:/game/bp/bp_hero"))
        self.assertFalse(rl.overlaps("asset:/game/bp", "file:/game/bp"))

    def test_editor(self):
        self.assertTrue(rl.overlaps(EDITOR, LEVEL))
        self.assertTrue(rl.overlaps(LEVEL, EDITOR))
        self.assertTrue(rl.overlaps(EDITOR, "asset:/game/x"))
        self.assertTrue(rl.overlaps(EDITOR, EDITOR))
        self.assertFalse(rl.overlaps(EDITOR, BUILD), "compiling C++ must not block editor work")
        self.assertFalse(rl.overlaps(BUILD, EDITOR))
        self.assertFalse(rl.overlaps(EDITOR, "file:d:/p/a.cpp"))
        self.assertFalse(rl.overlaps("", LEVEL))


class LockManagerTest(unittest.TestCase):
    def setUp(self):
        self.m = LockManager()

    def test_acquire_all_or_nothing(self):
        self.assertIsNone(self.m.acquire("claude:1", ["/Game/BP"], "bp task"))
        conflict = self.m.acquire("claude:2", ["/Game/Other", "/Game/BP/BP_Hero"])
        self.assertIsNotNone(conflict)
        self.assertEqual(conflict.owner, "claude:1")
        self.assertEqual(self.m.held_by("claude:2"), set(), "nothing may be taken on conflict")
        self.assertIn("bp task", conflict.describe())

    def test_reentrant_and_extend(self):
        self.m.acquire("claude:1", [LEVEL])
        self.assertIsNone(self.m.acquire("claude:1", [LEVEL, "/Game/A"]))
        self.assertEqual(self.m.held_by("claude:1"), {LEVEL, "asset:/game/a"})

    def test_release(self):
        self.m.acquire("claude:1", [BUILD])
        self.m.release("claude:1")
        self.assertFalse(self.m.any_held())
        self.assertIsNone(self.m.acquire("claude:2", [BUILD]))
        self.m.release("nobody")  # no error

    def test_family(self):
        self.m.hold("pixie:active:1", ["/Game/BP"], "Pixie")
        self.assertIsNone(self.m.conflict_for(["/Game/BP"], owner="pixie"), "Pixie never blocks herself")
        self.assertIsNotNone(self.m.conflict_for(["/Game/BP"], owner="claude:1"))
        self.m.acquire("claude:1", [LEVEL])
        self.assertIsNotNone(self.m.conflict_for([LEVEL], owner="claude:12"), "claude:12 is not claude:1")
        self.assertFalse(rl.same_family("claude:12", "claude:1"))
        self.assertTrue(rl.same_family("pixie:active:3", "pixie"))
        self.assertFalse(rl.same_family("pixie", None))

    def test_covers(self):
        self.m.acquire("claude:1", [EDITOR, "file:d:/p/source"])
        self.assertTrue(self.m.covers("claude:1", ["/Game/X", LEVEL, "file:d:/p/source/a.h"]))
        self.assertFalse(self.m.covers("claude:1", [BUILD]))
        self.assertFalse(self.m.covers("claude:1", ["file:d:/p/config"]))

    def test_snapshot(self):
        self.m.acquire("claude:1", [LEVEL], "t")
        snap = self.m.snapshot()
        self.assertEqual(snap[0]["owner"], "claude:1")
        self.assertEqual(snap[0]["resources"], [LEVEL])

    def test_concurrent_acquire_one_winner(self):
        winners = []
        barrier = threading.Barrier(16)

        def worker(i):
            barrier.wait()
            if self.m.acquire(f"claude:{i}", ["/Game/Shared"]) is None:
                winners.append(i)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(winners), 1)


class ToolResourcesTest(unittest.TestCase):
    def test_mapping(self):
        tr = rl.tool_resources
        self.assertEqual(tr("ue_spawn_actor", {}), [LEVEL])
        self.assertEqual(tr("ue_bp_graph_edit", {"blueprint_path": "/Game/BP/BP_A"}), ["asset:/game/bp/bp_a"])
        self.assertEqual(tr("ue_bp_graph_edit", {}), [EDITOR])
        self.assertEqual(tr("ue_bp_template", {"blueprint_path": "/Game/X", "template": "rotator"}), ["asset:/game/x"])
        self.assertEqual(tr("ue_bp_template", {"action": "list_templates"}), [])
        self.assertEqual(tr("ue_bp_manage", {"action": "install_plugin"}), [])
        self.assertEqual(sorted(tr("ue_bp_manage", {"action": "rename", "blueprint_path": "/Game/A", "new_path": "/Game/B"})),
                         ["asset:/game/a", "asset:/game/b"])
        self.assertEqual(tr("execute_unreal_python", {"code": "x"}), [EDITOR])
        self.assertEqual(tr("ue_undo", {"action": "history"}), [])
        self.assertEqual(tr("ue_undo", {}), [EDITOR])
        self.assertEqual(tr("ue_configure_camera", {"target": "/Game/BP/BP_C"}), [LEVEL, "asset:/game/bp/bp_c"])
        self.assertEqual(tr("ue_run_console", {"command": "LiveCoding.Compile"}), [BUILD])
        self.assertEqual(tr("ue_run_console", {"command": "stat fps"}), [])
        self.assertEqual(tr("manage_file", {"action": "read", "path": "x"}), [])
        self.assertTrue(tr("manage_file", {"action": "write", "path": r"D:\p\a.txt"})[0].startswith("file:d:/p/a.txt"))
        self.assertEqual(tr("open_app", {"name": "x"}), [])
        self.assertEqual(tr("ue_bp_describe", {"blueprint_path": "/Game/X"}), [])
        self.assertEqual(tr("ue_set_property", None), [LEVEL])

    def test_terminal_conflict(self):
        m = LockManager()
        m.acquire("claude:1", ["file:d:/proj/source"], "cpp")
        self.assertIsNotNone(rl.terminal_conflict(r"notepad D:\Proj\Source\A.cpp", manager=m))
        self.assertIsNone(rl.terminal_conflict("dir C:\\", manager=m))
        self.assertIsNone(rl.terminal_conflict("msbuild x.sln", manager=m), "build is not locked yet")
        m.acquire("claude:1", [BUILD])
        self.assertIsNotNone(rl.terminal_conflict("msbuild x.sln", manager=m))
        self.assertIsNotNone(rl.terminal_conflict(r"D:\UE\Engine\Build\BatchFiles\Build.bat Game Win64", manager=m))
        self.assertIsNone(rl.terminal_conflict("msbuild x.sln", owner="claude:1", manager=m), "own lock")
        self.assertIsNone(rl.terminal_conflict("echo rebuilt", manager=LockManager()))


if __name__ == "__main__":
    unittest.main()
