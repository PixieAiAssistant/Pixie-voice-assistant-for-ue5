"""Regression tests for the UE 5.9 live stress run (Pixie 1.7.5, 74 scenarios): F1-F10 and the prompt rules.

Covers: character bounds inflated by DrawFrustum/CameraProxy (character lifted to z=940), relative placement and
scale changes breaking floor contact, transform "properties" noise, the string rotator speed alias, the shipped
plugin re-compiled in a C++ project (outdated/locked loop), the banned-MSVC build message, the script library
config path, app discovery without Start-menu entries (Chrome opened in a browser) and the misleading name match
('Word' -> Microsoft To Do).
"""

import _boot  # noqa: F401

import json
import os
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import plugin_builder as pb
import ue58_core
import ue_bp_templates as T
import ue_bridge
import ue_script_library as usl
import ue_tools
import ue_versions as uv
import win_apps


class _Vector:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z


class _ActorBase:
    pass


def _make_unreal():
    mod = types.ModuleType("unreal")
    mod.Vector = _Vector
    mod.Actor = _ActorBase
    mod.Color = type("Color", (), {})
    mod.Rotator = type("Rotator", (), {"__init__": lambda self, pitch=0.0, yaw=0.0, roll=0.0:
                                       self.__dict__.update(pitch=pitch, yaw=yaw, roll=roll)})
    mod.LinearColor = type("LinearColor", (), {})
    mod.Text = str

    class SceneComponent:
        pass

    class MeshComponent(SceneComponent):
        pass

    class StaticMeshComponent(MeshComponent):
        pass

    class SkeletalMeshComponent(MeshComponent):
        pass

    mod.SceneComponent = SceneComponent
    mod.MeshComponent = MeshComponent
    mod.StaticMeshComponent = StaticMeshComponent
    mod.SkeletalMeshComponent = SkeletalMeshComponent

    class SystemLibrary:
        @staticmethod
        def get_component_bounds(comp):
            return comp._bounds

    mod.SystemLibrary = SystemLibrary
    return mod


def _comp(unreal, cls_name, origin, extent):
    """A component instance of the fake unreal class matching its class name."""
    base = unreal.SceneComponent
    low = cls_name.lower()
    if low == "staticmeshcomponent":
        base = unreal.StaticMeshComponent
    elif low == "skeletalmeshcomponent":
        base = unreal.SkeletalMeshComponent

    class _C(base):
        def get_class(self):
            return SimpleNamespace(get_name=lambda: cls_name)

        def get_editor_property(self, name):
            return object()   # a mesh/asset is assigned

    comp = _C()
    comp._bounds = (_Vector(*origin), _Vector(*extent), max(extent))
    return comp


class _Actor(_ActorBase):
    def __init__(self, name, label, loc=(0, 0, 0), comps=(), colliding=None, all_bounds=None):
        self._name, self._label = name, label
        self._loc = _Vector(*loc)
        self._comps = list(comps)
        self._colliding = colliding if colliding is not None else (_Vector(*loc), _Vector(0.0, 0.0, 0.0))
        self._all_bounds = all_bounds if all_bounds is not None else (_Vector(*loc), _Vector(1000.0, 1000.0, 1000.0))

    def get_name(self):
        return self._name

    def get_actor_label(self):
        return self._label

    def get_class(self):
        return SimpleNamespace(get_name=lambda: "FakeActor")

    def get_actor_location(self):
        return self._loc

    def set_actor_location(self, loc, *_):
        self._loc = loc

    def get_actor_bounds(self, only_colliding=False):
        return self._colliding if only_colliding else self._all_bounds

    def get_components_by_class(self, cls):
        return [c for c in self._comps if isinstance(c, cls)]

    def get_component_by_class(self, cls):
        got = self.get_components_by_class(cls)
        return got[0] if got else None


def _bounds_ns(actors, unreal):
    class EAS:
        def get_all_level_actors(self):
            return list(actors)

    ns = {"unreal": unreal, "json": json}
    exec(compile(ue58_core.PIXIE_COMMON_HELPERS, "<helpers>", "exec"), ns)
    exec(compile(ue_tools.PLACE_HELPER, "<place>", "exec"), ns)
    ns["_eas"] = lambda: EAS()
    ns["_safe_label"] = lambda a: a.get_actor_label()
    ns["_split_actor_identifier"] = lambda s: (s or "", "")
    ns["_pixie_in_pie"] = lambda: False
    ns["_pixie_ambiguous"] = lambda ident: []
    ns["_pixie_not_found"] = lambda ident, kind="Actor": {"error": "not found"}
    ns["_pixie_view_axes"] = lambda: ((1.0, 0.0), (0.0, 1.0))
    return ns


class BoundsAndFloorTests(unittest.TestCase):
    """F1: DrawFrustumComponent (1000 cm) and CameraProxyMeshComponent inflated the actor bounds to 1010 cm."""

    def setUp(self):
        self.unreal = _make_unreal()

    def _character(self):
        return _Actor("BP_ThirdPersonCharacter_1", "Hero", loc=(0, 0, 0),
                      comps=[_comp(self.unreal, "CapsuleComponent", (0, 0, 96), (34, 34, 96)),
                             _comp(self.unreal, "SkeletalMeshComponent", (0, 0, 90), (40, 40, 90)),
                             _comp(self.unreal, "DrawFrustumComponent", (0, 0, 0), (1000, 1000, 1000)),
                             _comp(self.unreal, "CameraProxyMeshComponent", (0, 0, 0), (200, 200, 200)),
                             _comp(self.unreal, "ArrowComponent", (100, 0, 0), (100, 0, 0))],
                      colliding=(_Vector(0, 0, 0), _Vector(0, 0, 0)),
                      all_bounds=(_Vector(0, 0, 10), _Vector(1010, 1010, 1010)))

    def _floor(self, z=-25):
        return _Actor("Floor_1", "Floor", loc=(0, 0, z),
                      comps=[_comp(self.unreal, "StaticMeshComponent", (0, 0, z), (2000, 2000, 25))],
                      colliding=(_Vector(0, 0, z), _Vector(2000, 2000, 25)))

    def test_bounds_ignore_debug_and_icon_components(self):
        char, floor = self._character(), self._floor()
        ns = _bounds_ns([char, floor], self.unreal)
        origin, extent = ns["_pixie_actor_bounds"](char)
        self.assertLess(extent.z, 150, "DrawFrustum (1000 cm) must not be the character's bounds")
        self.assertLess(extent.x, 100, "ArrowComponent (100 cm) must not be in the bounds")
        self.assertEqual(extent.z, 96.0, "the capsule/mesh height")
        self.assertAlmostEqual(origin.z - extent.z, 0.0, msg="the feet are at z=0")

    def test_character_spawned_at_zero_stays_on_floor(self):
        char, floor = self._character(), self._floor()
        ns = _bounds_ns([char, floor], self.unreal)
        loc, info = ns["_pixie_snap_to_surface"](char)
        self.assertEqual((loc, info), (None, None), "already standing on the floor: no 940 cm lift")

    def test_absurd_lift_is_refused_with_a_reason(self):
        floor = self._floor()
        huge = _Actor("Huge", "Huge", loc=(0, 0, 0),
                      comps=[_comp(self.unreal, "StaticMeshComponent", (0, 0, 0), (1000, 1000, 1000))],
                      colliding=(_Vector(0, 0, 0), _Vector(1010, 1010, 1010)))
        ns = _bounds_ns([floor, huge], self.unreal)
        loc, info = ns["_pixie_snap_to_surface"](huge)
        self.assertIsNone(loc, "a 1010 cm lift must not happen")
        self.assertEqual(info["lifted_by"], 1010.0)
        self.assertIn("refused", info)
        self.assertIn("cm", info["refused"])

    def test_light_has_no_inflated_billboard_bounds(self):
        table = _Actor("Table", "Table", loc=(0, 0, 50),
                       comps=[_comp(self.unreal, "StaticMeshComponent", (0, 0, 50), (50, 50, 50))],
                       colliding=(_Vector(0, 0, 50), _Vector(50, 50, 50)))
        lamp = _Actor("Lamp", "Lamp", loc=(0, 0, 0),
                      comps=[_comp(self.unreal, "PointLightComponent", (0, 0, 0), (0, 0, 0)),
                             _comp(self.unreal, "BillboardComponent", (0, 0, 0), (128, 128, 128))],
                      all_bounds=(_Vector(0, 0, 0), _Vector(128, 128, 128)))
        ns = _bounds_ns([table, lamp], self.unreal)
        origin, extent = ns["_pixie_actor_bounds"](lamp)
        self.assertEqual((extent.x, extent.y, extent.z), (0.0, 0.0, 0.0))
        placed = ns["_pixie_placed_location"](lamp, table, "above", 0.0)
        self.assertEqual(placed.z, 100.0, "the lamp sits ON the table top (z=100), not 128 cm above it")

    def test_relative_side_placement_stands_on_the_floor(self):
        floor = self._floor()
        # a 100 cm cube resting on a 100 cm platform: its bottom is at z=100, not on the floor
        raised = _Actor("Raised", "Raised", loc=(0, 0, 150),
                        comps=[_comp(self.unreal, "StaticMeshComponent", (0, 0, 150), (50, 50, 50))],
                        colliding=(_Vector(0, 0, 150), _Vector(50, 50, 50)))
        new = _Actor("New", "New", loc=(0, 0, 0),
                     comps=[_comp(self.unreal, "StaticMeshComponent", (0, 0, 0), (50, 50, 50))],
                     colliding=(_Vector(0, 0, 0), _Vector(50, 50, 50)))
        ns = _bounds_ns([floor, raised, new], self.unreal)
        placed = ns["_pixie_placed_location"](new, raised, "right", 10.0)
        self.assertEqual(placed.y, 110.0, "beside the reference (bounds + gap)")
        self.assertEqual(placed.z, 50.0, "bottom rests on the floor (z=0), not at the raised actor's level")


class _FakeBpTools:
    PLUGIN_MISSING = "plugin missing"

    def __init__(self):
        self.calls = []

    def ue_bp_describe(self, args):
        return "✅ UE5:\n" + json.dumps({"plugin_installed": True, "variables": [], "components": []})

    def ue_bp_variables(self, args):
        self.calls.append("var")

    def ue_bp_components(self, args):
        self.calls.append("comp")

    def ue_bp_graph_edit(self, args):
        self.calls.append(("graph", json.loads(args["ops"])))
        return '✅ UE5:\n{"ok": true}'


class RotatorAliasTests(unittest.TestCase):
    """F5: rotation_speed "0,0,100" silently became 90°/s (the default) instead of 100°/s on Yaw."""

    def test_string_vector_speed_is_parsed(self):
        tools = _FakeBpTools()
        res = T.ue_bp_template({"template": "rotator", "blueprint_path": "/Game/BP_Button",
                                "params": {"rotation_speed": "0,0,100"}}, tools)
        self.assertTrue(res.startswith("✅"), res)
        self.assertIn("100°/s", res)
        self.assertIn("Yaw", res)
        self.assertIn("speed_deg_per_sec=100.0", res)
        ops = next(c[1] for c in tools.calls if isinstance(c, tuple))
        self.assertTrue(any(o.get("to") == "mr.Yaw" for o in ops))

    def test_bracketed_and_dict_forms(self):
        for raw in ("[0, 0, 180]", "(0 0 180)", {"z": 180}, "180"):
            with self.subTest(raw=raw):
                params, unknown, renamed = T._normalize_params("rotator", {"rotation_speed": raw})
                self.assertEqual(params["speed_deg_per_sec"], 180.0)
                self.assertEqual(params.get("axis", "yaw"), "yaw")

    def test_unreadable_speed_is_refused_not_defaulted(self):
        tools = _FakeBpTools()
        res = T.ue_bp_template({"template": "rotator", "blueprint_path": "/Game/BP_Button",
                                "params": {"rotation_speed": "как волчок"}}, tools)
        self.assertTrue(res.startswith("❌"), res)
        self.assertIn("not applied (nothing was changed)", res)
        self.assertIn("rotation_speed", res)
        self.assertEqual(tools.calls, [], "nothing may be touched on an unreadable value")


class ActorInfoTests(unittest.TestCase):
    """F4: Location/RelativeScale3D came back as <error: Failed to find property ...> on every call."""

    def _ns(self):
        unreal = _make_unreal()

        class Actor(_ActorBase):
            def __init__(self):
                self._loc = _Vector(0, 0, 50)

            def get_actor_location(self):
                return self._loc

            def get_actor_rotation(self):
                return SimpleNamespace(pitch=0.0, yaw=0.0, roll=0.0)

            def get_actor_scale3d(self):
                return _Vector(4, 4, 0.2)

            def get_editor_property(self, name):
                raise Exception("StaticMeshActor: Failed to find property '%s' on 'StaticMeshActor'" % name)

            def get_class(self):
                return SimpleNamespace(get_name=lambda: "StaticMeshActor")

        ns = {"unreal": unreal, "json": json, "Actor": Actor}
        exec(compile(ue58_core.PIXIE_COMMON_HELPERS, "<helpers>", "exec"), ns)
        return ns, Actor()

    def test_actor_transform_names_read_as_top_level_values(self):
        ns, actor = self._ns()
        for name in ("Location", "RelativeScale3D", "ActorLocation", "scale"):
            handled, value = ns["_pixie_special_prop"](actor, name)
            self.assertTrue(handled, name)
            self.assertIsNotNone(value, name)
        rows = ns["_toolset_get_properties"](actor, ["Location", "RelativeScale3D"])
        self.assertEqual(rows["Location"], [0.0, 0.0, 50.0])
        self.assertEqual(rows["RelativeScale3D"], [4.0, 4.0, 0.2])
        self.assertNotIn("<error", json.dumps(rows))

    def test_unknown_property_is_a_hint_not_an_error_string(self):
        ns, actor = self._ns()
        rows = ns["_toolset_get_properties"](actor, ["Nope"])
        self.assertNotIn("<error", str(rows["Nope"]))
        self.assertIn("no property", str(rows["Nope"]).lower())

    def test_main_drops_transform_properties_and_adds_a_note(self):
        src = (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")
        for alias in ('"relativescale3d": "scale"', '"location": "location"', '"rotation": "rotation"'):
            self.assertIn(alias, src)
        self.assertIn("transform_wanted=transform_wanted", src)
        self.assertIn('info["note"] = ("location, rotation and scale are not actor properties',
                      ue_bridge.GET_ACTOR_INFO_SCRIPT)
        self.assertNotIn('f"<error: {exc}>"', ue_bridge.GET_ACTOR_INFO_SCRIPT)


class ScriptAndPromptMarkerTests(unittest.TestCase):
    """The 5.9 fixes live in scripts sent to Unreal and in the prompt: keep the markers that make them work."""

    def test_snap_refusal_bottom_z_and_scale_keep(self):
        self.assertIn("_PIXIE_MAX_SNAP_LIFT", ue58_core.PIXIE_COMMON_HELPERS)
        self.assertIn('"refused":', ue58_core.PIXIE_COMMON_HELPERS)
        self.assertIn('_result["bottom_z"] = _bottom', ue_tools.SPAWN_ACTOR_SCRIPT)
        self.assertIn('_result["snap_skipped"]', ue_tools.SPAWN_ACTOR_SCRIPT)
        self.assertIn('result["snap_skipped"]', ue_tools.TELEPORT_ACTOR_SCRIPT)
        self.assertIn("_pixie_actor_bounds", ue_tools.PLACE_HELPER)
        self.assertIn("_pixie_support_surface(actor, _cx, _cy", ue_tools.PLACE_HELPER)
        self.assertIn("kept_on_surface", ue_bridge.SET_PROPERTY_SCRIPT)
        self.assertIn("_rest_surface", ue_bridge.SET_PROPERTY_SCRIPT)
        self.assertIn("_prop_key", ue_bridge.SET_PROPERTY_SCRIPT)
        self.assertIn("NO mesh component", ue_tools.SPAWN_ACTOR_SCRIPT)
        self.assertIn('"bottom_z": _bottom', ue_bridge.GET_ACTOR_INFO_SCRIPT)
        for marker in ('"support_z"', '"gap_to_surface"', '"floating_above_surface"', '"sunk_into_surface"'):
            self.assertIn(marker, ue_bridge.GET_ACTOR_INFO_SCRIPT)
        self.assertIn("label_adjusted_from", ue_tools.SPAWN_ACTOR_SCRIPT)
        self.assertIn("in every follow-up call", ue_tools.SPAWN_ACTOR_SCRIPT)

    def test_prompt_states_the_new_honesty_rules(self):
        src = (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")
        for marker in ("bottom_z", "snap_skipped", "Params used", "Vague words with no default",
                       "actors YOU spawned in this conversation", "never call close_by_name on a browser",
                       "never a silent fallback", "floating_above_surface", "sunk_into_surface",
                       "label_adjusted_from", "compare that ue_list_actors reply"):
            self.assertIn(marker, src)
        bpt_src = (Path(__file__).resolve().parent.parent / "ue_blueprint_tools.py").read_text(encoding="utf-8")
        self.assertIn("/Game/Blueprints/BP_Name", bpt_src)
        self.assertIn("existing_same_class", bpt_src)
        self.assertIn("A StaticMeshComponent without a StaticMesh is INVISIBLE", bpt_src)

    def test_all_editor_scripts_still_compile(self):
        base = ue58_core.PIXIE_COMMON_HELPERS
        bodies = [base + "\n" + ue_tools.PLACE_HELPER + "\n" + ue_tools.SPAWN_ACTOR_SCRIPT,
                  base + "\n" + ue_tools.PLACE_HELPER + "\n" + ue_tools.TELEPORT_ACTOR_SCRIPT,
                  base + "\n" + ue_bridge.SET_PROPERTY_SCRIPT,
                  base + "\n" + ue_bridge.GET_ACTOR_INFO_SCRIPT]
        for text in bodies:
            compile(text, "<pixie>", "exec")
        for body in (ue_tools.PLACE_HELPER + "\n" + ue_tools.SPAWN_ACTOR_SCRIPT,
                     ue_tools.PLACE_HELPER + "\n" + ue_tools.TELEPORT_ACTOR_SCRIPT,
                     ue_bridge.SET_PROPERTY_SCRIPT, ue_bridge.GET_ACTOR_INFO_SCRIPT):
            compile(ue_bridge.build_remote_script(body), "<remote>", "exec")


class _FakeRegKey:
    def __init__(self, entries, base=False, name=""):
        self.entries, self.base, self.name = entries, base, name

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeWinreg(types.ModuleType):
    HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER = 1, 2
    KEY_READ, KEY_WOW64_64KEY, KEY_WOW64_32KEY = 1, 0x100, 0x200

    def __init__(self, entries):
        super().__init__("winreg")
        self._entries = entries

    def OpenKey(self, root, path, reserved=0, access=0):
        if path.upper().endswith("APP PATHS"):
            return _FakeRegKey(self._entries, base=True)
        return _FakeRegKey(self._entries, name=path)

    def CloseKey(self, key):
        pass

    def EnumKey(self, key, index):
        names = list(key.entries)
        if index >= len(names):
            raise OSError("no more data")
        return names[index]

    def QueryValueEx(self, key, name):
        return key.entries[key.name], 1


class AppDiscoveryTests(unittest.TestCase):
    """Apps without a Start-menu entry (Chrome) were 'not installed', so the model fell back to the browser;
    'Word' matched 'Microsoft To Do' by the shared vendor word."""

    def test_name_score_does_not_match_unrelated_microsoft_apps(self):
        apps = [{"name": "Microsoft To Do", "app_id": "Microsoft.Todos_8wekyb3d8bbwe!App"}]
        self.assertTrue(all(score < 0.75 for score, _ in win_apps.match_apps("Word", apps)))

    def test_chrome_found_and_yandex_beats_yandex_music(self):
        apps = [{"name": "Google Chrome", "target": r"C:\Program Files\Google\Chrome\Application\chrome.exe"},
                {"name": "Яндекс Музыка", "app_id": "ru.yandex.desktop.music"},
                {"name": "Yandex", "app_id": "Yandex.ZC3DMMTDD5KQZB6FDUSQQQLYIE"}]
        self.assertEqual(win_apps.match_apps("Chrome", apps)[0][1]["name"], "Google Chrome")
        self.assertGreaterEqual(win_apps.match_apps("хром", apps)[0][0], 0.9)
        self.assertEqual(win_apps.match_apps("Яндекс", apps)[0][1]["name"], "Yandex")
        self.assertEqual(win_apps.match_apps("Yandex", apps)[0][1]["name"], "Yandex")

    def test_registry_app_paths_are_added_without_windowsapps(self):
        root = _boot.tmpdir("apppaths")
        chrome = root / "chrome.exe"
        chrome.write_bytes(b"")
        winapps_dir = root / "WindowsApps" / "Notepad"
        winapps_dir.mkdir(parents=True)
        store_exe = winapps_dir / "Notepad.exe"
        store_exe.write_bytes(b"")
        fake = _FakeWinreg({"chrome.exe": str(chrome), "Notepad.exe": str(store_exe),
                            "Gone.exe": str(root / "missing.exe")})
        with mock.patch.dict(sys.modules, {"winreg": fake}):
            got = win_apps._registry_app_paths()
        self.assertEqual(got, [{"name": "Google Chrome", "target": str(chrome), "exe": "chrome"}],
                         "ACL-protected Store paths and missing files are skipped")

    def test_installed_apps_include_registry_programs(self):
        with mock.patch.object(win_apps, "_registry_app_paths",
                               return_value=[{"name": "Google Chrome", "target": "C:/x/chrome.exe"}]):
            win_apps._apps_cache.update(time=0.0, apps=[])
            apps = win_apps.installed_apps(refresh=True)
        self.assertTrue(any(a.get("name") == "Google Chrome" for a in apps))


class PluginInstall59Tests(unittest.TestCase):
    """F6: a C++ project compiled the shipped plugin from Source, the fingerprint changed -> 'outdated' +
    a locked re-install on every start."""

    def setUp(self):
        self.root = _boot.tmpdir("plugin59")
        self.versions = self.root / "versions"
        pkg = self.versions / "5.8" / "plugin" / "PixieBridge"
        (pkg / "Binaries" / "Win64").mkdir(parents=True)
        (pkg / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll").write_bytes(b"dll")
        (pkg / "Source").mkdir()
        (pkg / "Source" / "PixieCommon.cpp").write_text("// src", encoding="utf-8")
        (pkg / "PixieBridge.uplugin").write_text(json.dumps({"VersionName": "1.2.0", "EngineVersion": "5.8.0",
                                                              "Installed": True}), encoding="utf-8")
        (self.versions / "5.8" / "cheatsheet.md").write_text("x", encoding="utf-8")
        self.proj = self.root / "MyProject"
        self.proj.mkdir()
        (self.proj / "MyProject.uproject").write_text(json.dumps({"EngineAssociation": "5.8"}), encoding="utf-8")
        self.patches = [mock.patch.object(uv, "VERSIONS_DIR", self.versions),
                        mock.patch.object(uv, "LOCAL_BUILDS_DIR", self.root / "builds")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_install_copies_no_source_and_marks_it_installed(self):
        res = uv.ensure_plugin(self.proj, "5.8")
        self.assertEqual(res.code, "installed_now", res.detail)
        target = self.proj / "Plugins" / "PixieBridge"
        self.assertFalse((target / "Source").exists(), "Source in the project makes UBT recompile the plugin")
        self.assertTrue((target / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll").exists())
        info = json.loads((target / "PixieBridge.uplugin").read_text(encoding="utf-8"))
        self.assertTrue(info.get("Installed"), "a prebuilt plugin without source loads only when marked Installed")
        self.assertEqual(uv.ensure_plugin(self.proj, "5.8").code, "up_to_date")

    def test_editor_rebuild_is_not_outdated(self):
        uv.ensure_plugin(self.proj, "5.8")
        target = self.proj / "Plugins" / "PixieBridge"
        (target / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll").write_bytes(b"recompiled by UE")
        (target / "Intermediate" / "Build" / "Win64").mkdir(parents=True)
        self.assertEqual(uv.plugin_state(self.proj, "5.8").code, "installed",
                         "the editor's own rebuild of the same version is not an older plugin")
        self.assertEqual(uv.ensure_plugin(self.proj, "5.8").code, "up_to_date")

    def test_different_shipped_build_is_still_outdated(self):
        uv.ensure_plugin(self.proj, "5.8")
        target = self.proj / "Plugins" / "PixieBridge"
        (target / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll").write_bytes(b"older dll")
        self.assertEqual(uv.plugin_state(self.proj, "5.8").code, "outdated",
                         "a clean install with a different shipped DLL must still be updated")


class ToolchainMessageTests(unittest.TestCase):
    """F7: a banned MSVC toolchain showed only 'BUILD FAILED'."""

    LOG = ("noise\nVisual Studio is installed, but is out of date or missing a valid C++ toolchain (minimum 14.38, "
           "preferred 14.50)\nUnrealBuildTool has banned the MSVC 14.51.0-14.51.99999 toolchains.\nBUILD FAILED\n")

    def test_banned_msvc_is_explained(self):
        text = pb.summarize_log(self.LOG)
        self.assertIn("BANNED the MSVC 14.51.0-14.51.99999", text)
        self.assertIn("14.50", text, "the preferred toolchain is named")
        self.assertNotEqual(text.strip(), "BUILD FAILED")

    def test_old_toolchain_is_explained(self):
        text = pb.toolchain_problem("Visual Studio is installed, but is out of date or missing a valid C++ toolchain")
        self.assertIn("C++ toolchain", text)
        self.assertEqual(pb.toolchain_problem("Module.cpp(1): error C1083: foo\nBUILD FAILED"), "")

    def test_plain_compiler_log_unchanged(self):
        log = "noise\nModule.cpp(1): error C1083: Cannot open include file\nBUILD FAILED\n"
        self.assertEqual(pb.summarize_log(log), "Module.cpp(1): error C1083: Cannot open include file\nBUILD FAILED")


class ScriptLibraryConfigTests(unittest.TestCase):
    """F8: ue_script_library read BASE_DIR/config.json and ignored PIXIE_CONFIG_PATH."""

    def test_app_config_follows_config_loader(self):
        root = _boot.tmpdir("libcfg")
        cfg = root / "config.json"
        cfg.write_text(json.dumps({"ue_version": "5.9"}), encoding="utf-8")
        with mock.patch("config_loader.CONFIG_PATH", cfg), \
                mock.patch.object(usl, "_CONFIG_PATH", root / "missing_pixie_config.json"), \
                mock.patch.object(uv, "installed_engines", return_value={}):
            self.assertEqual(usl._app_config_path(), cfg)
            loaded = usl._load_config()
        self.assertEqual(loaded["engine_version"], "5.9", "the index is built for the configured version")
        self.assertEqual(loaded["recipes_dir"], str(uv.recipes_dir("5.9")))


if __name__ == "__main__":
    unittest.main()



