"""Blender installed anywhere is found (23 Dec 2026: Blender 5.3 in D:\\ was "not on this PC")."""

from __future__ import annotations

import _boot  # noqa: F401  (first)

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import content_tools


class FakeWinreg:
    HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE = "HKCU", "HKLM"

    def __init__(self, keys):
        self.keys = keys            # {(hive, key): {name: value}}

    def OpenKey(self, hive, key):
        if (hive, key) not in self.keys and not any(h == hive and k.startswith(key + "\\") for h, k in self.keys):
            raise OSError
        return mock.MagicMock(__enter__=lambda _s: (hive, key), __exit__=lambda *a: False)

    def QueryValueEx(self, handle, name):
        try:
            return self.keys[handle][name], 1
        except KeyError:
            raise OSError from None

    def EnumKey(self, handle, index):
        hive, key = handle
        names = sorted({k[len(key) + 1:].split("\\")[0] for h, k in self.keys if h == hive and k.startswith(key + "\\")})
        if index >= len(names):
            raise OSError
        return names[index]


@unittest.skipUnless(os.name == "nt", "Windows paths")
class FindBlenderTest(unittest.TestCase):
    def setUp(self):
        self.dir = _boot.tmpdir("blender")
        self.exe = self.dir / "blender.exe"
        self.exe.write_bytes(b"")
        for name, value in (("which", None),):
            patch = mock.patch.object(content_tools.shutil, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)

    def find(self, keys=None, folders=(), config=None):
        with mock.patch.dict(sys.modules, winreg=FakeWinreg(keys or {})), \
                mock.patch.object(content_tools, "_blender_from_folders", return_value=list(folders)):
            return content_tools.find_blender(config or {})

    def test_blender_5_file_type(self):
        launcher = str(self.dir / "blender-launcher.exe")
        keys = {("HKLM", r"SOFTWARE\Classes\.blend"): {"": "blender.5.3"},
                ("HKLM", r"SOFTWARE\Classes\blender.5.3\shell\open\command"): {"": f'"{launcher}" "%1"'}}
        self.assertEqual(Path(self.find(keys)), self.exe)

    def test_installed_programs(self):
        base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
        keys = {("HKLM", base + r"\{1}"): {"DisplayName": "Other"},
                ("HKLM", base + r"\{2}"): {"DisplayName": "Blender", "InstallLocation": str(self.dir)}}
        self.assertEqual(Path(self.find(keys)), self.exe)

    def test_stale_registry_falls_back_to_folders(self):
        keys = {("HKLM", r"SOFTWARE\Classes\blendfile\shell\open\command"): {"": r'"Q:\gone\blender.exe" "%1"'}}
        self.assertEqual(Path(self.find(keys, folders=[self.exe])), self.exe)
        self.assertEqual(self.find(keys), "")

    def test_config_accepts_exe_or_folder(self):
        for value in (str(self.exe), str(self.dir), f'"{self.exe}"'):
            self.assertEqual(Path(self.find(config={"blender_path": value})), self.exe)

    def test_unpacked_zip_newest_first(self):
        for version in ("blender-4.5.1-windows-x64", "blender-5.10.0-windows-x64", "blender-5.3.0-windows-x64"):
            (self.dir / version).mkdir()
            (self.dir / version / "blender.exe").write_bytes(b"")
        self.exe.unlink()
        with mock.patch.object(content_tools, "_local_drives", return_value=[self.dir]):
            found = [p for p in content_tools._blender_from_folders() if self.dir in p.parents and p.is_file()]
        self.assertIn("5.10.0", str(found[0]))

    def test_no_advice_about_a_setting_that_does_not_exist(self):
        with mock.patch.object(content_tools, "find_blender", return_value=""):
            text = content_tools._tool_blender({"action": "status"})
        self.assertTrue(text.startswith("❌"))
        self.assertNotIn("Settings", text)


if __name__ == "__main__":
    unittest.main()
