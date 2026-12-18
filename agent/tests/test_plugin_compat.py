"""Regression tests for the review of the 1.7.6 UE 5.9 release.

Covers: a prebuilt PixieBridge only fits the exact engine BuildId it was compiled for (FModuleManager skips a module
built for another build/hotfix), a matching build is chosen or built on the PC instead; an editor rebuild of the
current package stays installed while a newer package with the same VersionName is still delivered (no stale
Intermediate/Build freeze); real property read errors keep the '<error: …>' marker; ue_get_actor_info scans the level
once for the support lookup and its ring probes; the shipped 5.9 DLL is not linked by the banned MSVC 14.51.
"""

import _boot

import json
import os
import struct
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import ue58_core
import ue_bridge
import ue_versions as uv


def _make_engine(root: Path, version="5.9", build_id="61469031") -> Path:
    engine = root / f"UE_{version}"
    (engine / "Engine" / "Build").mkdir(parents=True, exist_ok=True)
    (engine / "Engine" / "Binaries" / "Win64").mkdir(parents=True, exist_ok=True)
    (engine / "Engine" / "Build" / "Build.version").write_text(json.dumps({
        "MajorVersion": int(version.split(".")[0]), "MinorVersion": int(version.split(".")[1])}), encoding="utf-8")
    (engine / "Engine" / "Binaries" / "Win64" / "UnrealEditor.modules").write_text(
        json.dumps({"BuildId": build_id, "Modules": {}}), encoding="utf-8")
    return engine


def _make_package(versions: Path, version="5.9", build_id="61469031", dll=b"shipped dll"):
    pkg = versions / version / "plugin" / "PixieBridge"
    (pkg / "Binaries" / "Win64").mkdir(parents=True)
    (pkg / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll").write_bytes(dll)
    (pkg / "Binaries" / "Win64" / "UnrealEditor.modules").write_text(
        json.dumps({"BuildId": build_id, "Modules": {"PixieBridge": "UnrealEditor-PixieBridge.dll"}}),
        encoding="utf-8")
    (pkg / "PixieBridge.uplugin").write_text(json.dumps({
        "VersionName": "1.2.0", "EngineVersion": version + ".0", "Installed": True}), encoding="utf-8")
    (pkg / "Source" / "PixieBridge").mkdir(parents=True)
    (pkg / "Source" / "PixieBridge" / "PixieBridge.Build.cs").write_text("//", encoding="utf-8")
    (versions / version / "cheatsheet.md").write_text("x", encoding="utf-8")
    return pkg


def _make_local_build(root: Path, version: str, build_id: str, dll=b"local dll") -> Path:
    local = root / "builds" / version / "PixieBridge"
    (local / "Binaries" / "Win64").mkdir(parents=True)
    (local / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll").write_bytes(dll)
    (local / "Binaries" / "Win64" / "UnrealEditor.modules").write_text(
        json.dumps({"BuildId": build_id, "Modules": {"PixieBridge": "UnrealEditor-PixieBridge.dll"}}),
        encoding="utf-8")
    (local / "PixieBridge.uplugin").write_text(json.dumps({
        "VersionName": "1.2.0", "EngineVersion": version + ".0"}), encoding="utf-8")
    return local


def _make_project(root: Path, version="5.9", name="MyProject") -> Path:
    proj = root / name
    proj.mkdir(parents=True)
    (proj / f"{name}.uproject").write_text(json.dumps({"EngineAssociation": version}), encoding="utf-8")
    return proj

class _CompatBase(unittest.TestCase):
    def setUp(self):
        self.root = _boot.tmpdir("compat")
        self.versions = self.root / "versions"
        self.engine = _make_engine(self.root / "engine", "5.9", "61469031")
        self.pkg = _make_package(self.versions)
        self.patches = [
            mock.patch.object(uv, "VERSIONS_DIR", self.versions),
            mock.patch.object(uv, "LOCAL_BUILDS_DIR", self.root / "builds"),
            mock.patch.object(uv, "installed_engines", lambda config=None: {"5.9": self.engine}),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()


class PluginBuildIdTests(_CompatBase):
    """A DLL compiled for another engine BuildId is skipped by Unreal (FModuleManager::IsManifestFromCurrentBuild):
    a hotfix engine or a source build must get a plugin built for its own build, not the shipped DLL."""

    def test_matching_build_id_installs_the_shipped_package(self):
        proj = _make_project(self.root)
        self.assertEqual(uv.engine_build_id(self.engine), "61469031")
        self.assertEqual(uv.shipped_package("5.9"), self.pkg)
        self.assertEqual(uv.ensure_plugin(proj, "5.9").code, "installed_now")
        self.assertEqual(uv.plugin_state(proj, "5.9").code, "installed")
        self.assertEqual(uv.ensure_plugin(proj, "5.9").code, "up_to_date")

    def test_shipped_dll_for_another_engine_build_needs_a_local_build(self):
        self.engine = _make_engine(self.root / "engine_hotfix", "5.9", "79999999")
        proj = _make_project(self.root)
        self.assertIsNone(uv.shipped_package("5.9"),
                          "a prebuilt DLL for another engine build would be skipped by Unreal")
        self.assertIsNone(uv.plugin_package("5.9"))
        self.assertEqual(uv.ensure_plugin(proj, "5.9").code, "needs_build")
        local = _make_local_build(self.root, "5.9", "79999999")
        self.assertEqual(uv.plugin_package("5.9"), local)
        self.assertEqual(uv.ensure_plugin(proj, "5.9").code, "installed_now")
        installed = proj / "Plugins" / "PixieBridge" / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll"
        self.assertEqual(installed.read_bytes(), b"local dll")

    def test_local_build_for_another_engine_build_is_stale(self):
        self.engine = _make_engine(self.root / "engine_hotfix", "5.9", "79999999")
        _make_local_build(self.root, "5.9", "61469031")            # built before the engine was updated
        self.assertIsNone(uv.local_package("5.9"))
        self.assertEqual(uv.ensure_plugin(_make_project(self.root), "5.9").code, "needs_build")

    def test_installed_dll_for_another_engine_build_is_replaced(self):
        proj = _make_project(self.root)
        self.assertEqual(uv.ensure_plugin(proj, "5.9").code, "installed_now")
        installed = proj / "Plugins" / "PixieBridge" / "Binaries" / "Win64"
        (installed / "UnrealEditor.modules").write_text(
            json.dumps({"BuildId": "11111111", "Modules": {}}), encoding="utf-8")
        self.engine = _make_engine(self.root / "engine_hotfix", "5.9", "79999999")
        self.assertEqual(uv.ensure_plugin(proj, "5.9").code, "needs_build",
                         "the installed DLL for another engine build must not count as up to date")
        _make_local_build(self.root, "5.9", "79999999")
        res = uv.ensure_plugin(proj, "5.9")
        self.assertEqual(res.code, "installed_now", res.detail)
        modules = json.loads((installed / "UnrealEditor.modules").read_text(encoding="utf-8"))
        self.assertEqual(modules["BuildId"], "79999999")



class EditorRebuildTests(_CompatBase):
    """A leftover Intermediate/Build from an older install used to hide a newer DLL with the same VersionName."""

    def setUp(self):
        super().setUp()
        self.proj = _make_project(self.root)

    def _editor_rebuild(self, target: Path, dll=b"recompiled by UE"):
        (target / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll").write_bytes(dll)
        (target / "Intermediate" / "Build" / "Win64").mkdir(parents=True, exist_ok=True)

    def test_install_writes_the_marker(self):
        uv.ensure_plugin(self.proj, "5.9")
        target = self.proj / "Plugins" / "PixieBridge"
        marker = json.loads((target / uv.INSTALL_MARKER).read_text(encoding="utf-8"))
        self.assertEqual(marker["package_fingerprint"], uv.plugin_fingerprint(self.pkg))
        self.assertEqual(marker["build_id"], "61469031")

    def test_editor_rebuild_of_the_current_package_stays_installed(self):
        uv.ensure_plugin(self.proj, "5.9")
        target = self.proj / "Plugins" / "PixieBridge"
        self._editor_rebuild(target)
        self.assertEqual(uv.plugin_state(self.proj, "5.9").code, "installed")
        self.assertEqual(uv.ensure_plugin(self.proj, "5.9").code, "up_to_date")

    def test_new_package_with_the_same_version_is_installed_over_an_editor_rebuild(self):
        uv.ensure_plugin(self.proj, "5.9")
        target = self.proj / "Plugins" / "PixieBridge"
        self._editor_rebuild(target)
        (self.pkg / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll").write_bytes(b"new shipped dll")
        self.assertEqual(uv.plugin_state(self.proj, "5.9").code, "outdated")
        self.assertEqual(uv.ensure_plugin(self.proj, "5.9").code, "installed_now")
        self.assertEqual((target / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll").read_bytes(),
                         b"new shipped dll")
        self.assertFalse((target / "Intermediate").exists(), "the re-install drops the old build leftovers")

    def test_legacy_install_without_a_marker_is_judged_by_time(self):
        # an install made by Pixie 1.7.5 (no marker) that the editor recompiled from Source
        target = self.proj / "Plugins" / "PixieBridge"
        (target / "Binaries" / "Win64").mkdir(parents=True)
        dll = target / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll"
        dll.write_bytes(b"built by the editor long ago")
        (target / "PixieBridge.uplugin").write_text(json.dumps({
            "VersionName": "1.2.0", "EngineVersion": "5.9.0", "Installed": True}), encoding="utf-8")
        (target / "Intermediate" / "Build" / "Win64").mkdir(parents=True)
        old = 1_700_000_000.0
        package_dll = self.pkg / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll"
        os.utime(package_dll, (old, old))
        os.utime(dll, (old + 500, old + 500))        # the editor recompiled it after the install
        self.assertEqual(uv.plugin_state(self.proj, "5.9").code, "installed")
        os.utime(package_dll, (old + 900, old + 900))  # a new shipped DLL with the same VersionName
        self.assertEqual(uv.plugin_state(self.proj, "5.9").code, "outdated")


class _Vector:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z


class _ActorBase:
    pass


class PropertyErrorMarkerTests(unittest.TestCase):
    """Review of 1.7.6: read errors were plain strings, indistinguishable from a value."""

    def _ns(self):
        mod = types.ModuleType("unreal")
        mod.Actor = _ActorBase
        mod.Text = str
        ns = {"unreal": mod, "json": json}
        exec(compile(ue58_core.PIXIE_COMMON_HELPERS, "<helpers>", "exec"), ns)
        return ns

    def test_real_read_failure_is_marked(self):
        ns = self._ns()

        class Obj:
            def __init__(self):
                self.calls = 0

            def get_class(self):
                return SimpleNamespace(get_name=lambda: "FooActor")

            def get_editor_property(self, name):
                self.calls += 1
                if self.calls == 1:
                    return 1          # _resolve_prop_name finds the property
                raise Exception("Failed to read property: access denied")

        rows = ns["_toolset_get_properties"](Obj(), ["Secret"])
        self.assertTrue(str(rows["Secret"]).startswith("<error: "), rows)

    def test_unknown_property_stays_a_hint(self):
        ns = self._ns()

        class Missing:
            def get_class(self):
                return SimpleNamespace(get_name=lambda: "FooActor")

            def get_editor_property(self, name):
                raise Exception("FooActor: Failed to find property '%s' on 'FooActor'" % name)

        rows = ns["_toolset_get_properties"](Missing(), ["Nope"])
        self.assertNotIn("<error", str(rows["Nope"]))
        self.assertIn("no property", str(rows["Nope"]).lower())



class _SurfaceActor:
    def __init__(self, name, origin, extent, solid=True):
        self._name = name
        self.origin, self.extent = origin, extent
        self.solid = solid

    def get_name(self):
        return self._name


class _EA:
    def __init__(self, actors):
        self.actors = actors
        self.calls = 0

    def get_all_level_actors(self):
        self.calls += 1
        return list(self.actors)


class SurfaceScanTests(unittest.TestCase):
    """Review of 1.7.6: ue_get_actor_info walked every actor of the level up to 5 times (1 support + 4 ring probes)."""

    def _ns(self, actors):
        mod = types.ModuleType("unreal")
        mod.Vector = _Vector
        ns = {"unreal": mod, "json": json}
        exec(compile(ue58_core.PIXIE_COMMON_HELPERS, "<helpers>", "exec"), ns)
        eas = _EA(actors)
        ns["_eas"] = lambda: eas
        ns["_pixie_has_solid_mesh"] = lambda a: a.solid
        ns["_pixie_actor_bounds"] = lambda a: (SimpleNamespace(x=a.origin[0], y=a.origin[1], z=a.origin[2]),
                                               SimpleNamespace(x=a.extent[0], y=a.extent[1], z=a.extent[2]))
        return ns, eas

    def test_several_probes_reuse_one_scan(self):
        hero = _SurfaceActor("Hero", (0, 0, 0), (10, 10, 10), solid=False)
        floor = _SurfaceActor("Floor", (0, 0, -25), (2000, 2000, 25))
        table = _SurfaceActor("Table", (0, 0, 50), (50, 50, 50))
        ns, eas = self._ns([hero, floor, table])
        candidates = ns["_pixie_surface_candidates"](hero)
        self.assertEqual(eas.calls, 1)
        support = ns["_pixie_support_surface"]
        self.assertEqual(support(hero, 0, 0, 0, candidates), 0.0)
        self.assertEqual(support(hero, 0, 0, 100, candidates), 100.0)
        self.assertEqual(support(hero, 5000, 0, 100, candidates), None)
        self.assertEqual(eas.calls, 1, "reused candidates must not scan the level again")
        self.assertEqual(support(hero, 0, 0, 0), 0.0)
        self.assertEqual(eas.calls, 2, "a direct call without candidates still scans once")

    def test_actor_info_shares_one_scan_between_the_lookup_and_the_ring(self):
        script = ue_bridge.GET_ACTOR_INFO_SCRIPT
        self.assertIn("_candidates = _pixie_surface_candidates(actor)", script)
        self.assertEqual(script.count(", _candidates)"), 2,
                         "the support lookup and the ring probe use the same candidate scan")


def _pe_linker_version(path: Path) -> tuple[int, int]:
    data = path.read_bytes()[:4096]
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    magic = struct.unpack_from("<H", data, pe + 24)[0]
    if data[pe:pe + 4] != b"PE\0\0" or magic != 0x20B:
        raise ValueError("not a PE32+ image: %s" % path)
    return data[pe + 26], data[pe + 27]


class ShippedToolchainTests(unittest.TestCase):
    """Every shipped DLL must be linked by an MSVC toolset its engine allows and prefers (5.0-5.9).
    UE 5.9 bans 14.51 ("Optimizer miscompile causes memory corruption"), 5.8/5.7 allow only 14.50/14.44, 5.4-5.6
    want 14.38, 5.2-5.3 want 14.34, 5.0-5.1 want 14.29; all packages are built with those preferred toolsets."""

    EXPECTED_LINKER = {
        "5.0": (14, 29), "5.1": (14, 29), "5.2": (14, 34), "5.3": (14, 34), "5.4": (14, 38),
        "5.5": (14, 38), "5.6": (14, 38), "5.7": (14, 44), "5.8": (14, 50), "5.9": (14, 50),
    }
    BANNED = {
        "5.0": {(14, 32), (14, 33)}, "5.3": {(14, 30), (14, 31), (14, 32), (14, 33)},
        "5.4": {(14, 39)}, "5.5": {(14, 39), (14, 40)}, "5.6": {(14, 39), (14, 40)},
        "5.7": {(14, 39), (14, 40), (14, 41), (14, 42), (14, 43)},
        "5.8": {(14, 39), (14, 40), (14, 41), (14, 42), (14, 43)}, "5.9": {(14, 39), (14, 40), (14, 41), (14, 42), (14, 43), (14, 51)},
    }

    def test_shipped_dlls_are_linked_by_an_allowed_toolchain(self):
        base = Path(_boot.AGENT_DIR) / "ue_versions"
        for version in uv.available_versions():
            dll = base / version / "plugin" / "PixieBridge" / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll"
            with self.subTest(version=version):
                self.assertIn(version, self.EXPECTED_LINKER, f"add the toolchain of UE {version} to EXPECTED_LINKER")
                self.assertTrue(dll.is_file(), dll)
                major, minor = _pe_linker_version(dll)
                self.assertEqual(major, 14, "an MSVC toolset is expected")
                self.assertNotIn((major, minor), self.BANNED.get(version, set()),
                                 f"UE {version} bans MSVC {major}.{minor}")
                self.assertEqual((major, minor), self.EXPECTED_LINKER[version],
                                 f"UE {version} should be built with its preferred toolset")


if __name__ == "__main__":
    unittest.main()

