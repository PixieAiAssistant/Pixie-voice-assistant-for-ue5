"""Regression tests for the solo-mode live stress test (novice stress test, 51 scenarios).

Covers: FColor silently zeroed by ToolsetLibrary, material assignment, template params, Character mesh,
floor snapping, unique labels, ambiguity/not-found details, api_lookup with spaces, void/UWP windows,
file paths, console decoding, Remote Execution handshake retry, MessageBox in --agent mode and prompts.
"""

import _boot  # noqa: F401

import json
import os
import types
import unittest
from types import SimpleNamespace
from unittest import mock

import resource_locks
import ue58_core
import ue_bp_templates as T
import ue_bridge
import ue_material_tools
import ue_python_guard
import ue_tools
import win_apps


class _Color:
    def __init__(self, r=0, g=0, b=0, a=255):
        self.r, self.g, self.b, self.a = int(r), int(g), int(b), int(a)


class _Vector:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z


class _Rotator:
    def __init__(self, roll=0.0, pitch=0.0, yaw=0.0):
        self.roll, self.pitch, self.yaw = roll, pitch, yaw


class _LinearColor:
    def __init__(self, r=0.0, g=0.0, b=0.0, a=1.0):
        self.r, self.g, self.b, self.a = r, g, b, a


class _ActorBase:
    pass


def _fake_unreal():
    mod = types.ModuleType("unreal")
    mod.Color, mod.Vector, mod.Rotator, mod.LinearColor, mod.Text = _Color, _Vector, _Rotator, _LinearColor, str
    mod.Actor = _ActorBase
    return mod


def _helpers_ns():
    ns = {"unreal": _fake_unreal(), "json": json}
    exec(compile(ue58_core.PIXIE_COMMON_HELPERS, "<helpers>", "exec"), ns)
    return ns


class _PropObj:
    def __init__(self, value, ignore_set=False):
        self.value = value
        self.ignore_set = ignore_set
        self.modified = False

    def get_class(self):
        return SimpleNamespace(get_name=lambda: "PointLightComponent")

    def modify(self):
        self.modified = True

    def get_editor_property(self, name):
        if name.lower() in ("light_color", "lightcolor"):
            return self.value
        raise Exception("Failed to find property '%s'" % name)

    def set_editor_property(self, name, value):
        if not self.ignore_set:
            self.value = value


class ColorFixTest(unittest.TestCase):
    def test_color_is_converted_serialized_and_verified(self):
        ns = _helpers_ns()
        obj = _PropObj(_Color(255, 255, 255, 255))
        got = ns["_apply_property"](obj, "LightColor", "[255, 200, 100]")
        self.assertEqual((got.r, got.g, got.b, got.a), (255, 200, 100, 255))
        self.assertEqual(ns["_serialize"](got), [255, 200, 100, 255])

    def test_normalized_color_and_dict(self):
        ns = _helpers_ns()
        obj = _PropObj(_Color())
        self.assertEqual(ns["_serialize"](ns["_apply_property"](obj, "LightColor", "[1, 0, 0]")), [255, 0, 0, 255])
        self.assertEqual(ns["_serialize"](ns["_apply_property"](obj, "LightColor", '{"r": 10, "g": 20, "b": 30}')),
                         [10, 20, 30, 255])

    def test_bad_color_is_an_error_not_silent(self):
        ns = _helpers_ns()
        obj = _PropObj(_Color())
        with self.assertRaises(Exception) as ctx:
            ns["_apply_property"](obj, "LightColor", "very red")
        self.assertIn("[r, g, b]", str(ctx.exception))

    def test_ignored_set_raises_instead_of_reporting_success(self):
        ns = _helpers_ns()
        obj = _PropObj(_Color(0, 0, 0, 0), ignore_set=True)
        with self.assertRaises(RuntimeError) as ctx:
            ns["_apply_property"](obj, "LightColor", "[255, 200, 100]")
        self.assertIn("Unreal kept", str(ctx.exception))

    def test_toolset_path_does_not_zero_lightcolor(self):
        """unreal.ToolsetLibrary.set_object_properties returned True but wrote [0,0,0] for FColor."""
        ns = _helpers_ns()

        class Toolset:
            called = []

            @staticmethod
            def set_object_properties(obj, values_json):
                Toolset.called.append(values_json)
                data = json.loads(values_json)
                if "LightColor" in data:
                    obj.set_editor_property("LightColor", _Color(0, 0, 0, 0))
                return True

        ns["unreal"].ToolsetLibrary = Toolset
        obj = _PropObj(_Color(255, 255, 255, 255))
        ok = ns["_toolset_set_properties"](obj, json.dumps({"LightColor": [255, 200, 100]}))
        self.assertTrue(ok)
        self.assertEqual((obj.value.r, obj.value.g, obj.value.b), (255, 200, 100))
        self.assertEqual(Toolset.called, [], "a typed struct must bypass ToolsetLibrary")

    def test_special_props_read_as_methods(self):
        ns = _helpers_ns()

        class Actor(_ActorBase):
            def get_actor_label(self):
                return "Cube"

            def get_folder_path(self):
                return "Props"

            def get_editor_property(self, name):
                return False

        rows = ns["_toolset_get_properties"](Actor(), ["bHidden", "ActorLabel", "FolderPath"])
        self.assertEqual(rows.get("ActorLabel"), "Cube")
        self.assertEqual(rows.get("FolderPath"), "Props")
        self.assertNotIn("<error", json.dumps(rows))

class _FakeActor:
    def __init__(self, name, label, cls="StaticMeshActor", loc=(0, 0, 0), bounds=None, mesh=True):
        self._name, self._label = name, label
        self._cls = cls
        self._loc = _Vector(*loc)
        self._bounds = bounds
        self._mesh = mesh

    def get_name(self):
        return self._name

    def get_actor_label(self):
        return self._label

    def get_class(self):
        return SimpleNamespace(get_name=lambda: self._cls)

    def get_actor_location(self):
        return self._loc

    def set_actor_location(self, loc, *_):
        self._loc = loc

    def get_actor_bounds(self, _non_zero):
        if self._bounds is None:
            raise Exception("no bounds")
        return self._bounds

    def get_components_by_class(self, _cls):
        return [SimpleNamespace(get_editor_property=lambda p: object())] if self._mesh else []


def _scene_ns(actors):
    class EAS:
        def get_all_level_actors(self):
            return list(actors)

    ns = _helpers_ns()
    ns["_eas"] = lambda: EAS()
    ns["_safe_label"] = lambda a: a.get_actor_label()
    ns["_split_actor_identifier"] = lambda s: (s or "", "")
    ns["_pixie_in_pie"] = lambda: False
    return ns


class AmbiguityAndNotFoundTest(unittest.TestCase):
    def test_ambiguous_error_lists_class_and_location(self):
        actors = [_FakeActor("Cube_A", "Cube", loc=(10, 20, 50)), _FakeActor("Cube_B", "Cube", loc=(110, 20, 50))]
        ns = _scene_ns(actors)
        err = ns["_pixie_ambiguous_error"]("Cube", ["Cube", "Cube"])
        self.assertIn("matches 2 actors", err["error"])
        self.assertIn("StaticMeshActor", err["error"])
        self.assertIn("10, 20, 50", err["error"])
        self.assertEqual(len(err["candidates_detail"]), 2)
        self.assertEqual(err["candidates_detail"][0]["name"], "Cube_A")

    def test_not_found_gives_similar_names(self):
        actors = [_FakeActor("Floor", "Floor"), _FakeActor("Wall_North", "Wall_North"), _FakeActor("Table", "Table")]
        ns = _scene_ns(actors)
        err = ns["_pixie_not_found"]("Пол")
        self.assertIn("Actor not found", err["error"])
        self.assertIn("hint", err)
        self.assertIn("Floor", err.get("available", []))
        self.assertIn("Real labels here", err["hint"])
        err2 = ns["_pixie_not_found"]("Tablee")
        self.assertIn("Table", err2.get("similar", []))


class FloorSnapTest(unittest.TestCase):
    def _ns(self, actors):
        class MeshComponent:
            pass

        class StaticMeshComponent(MeshComponent):
            pass

        class SkeletalMeshComponent(MeshComponent):
            pass

        fake = _fake_unreal()
        fake.MeshComponent, fake.StaticMeshComponent, fake.SkeletalMeshComponent = (
            MeshComponent, StaticMeshComponent, SkeletalMeshComponent)
        ns = {"unreal": fake, "json": json}
        exec(compile(ue58_core.PIXIE_COMMON_HELPERS, "<helpers>", "exec"), ns)
        exec(compile(ue_tools.PLACE_HELPER, "<place>", "exec"), ns)

        class Comp(StaticMeshComponent):
            def __init__(self, has_mesh=True):
                self._has = has_mesh

            def get_editor_property(self, name):
                return object() if self._has else None

        class CompActor(_FakeActor):
            def __init__(self, *a, has_mesh=True, **kw):
                super().__init__(*a, **kw)
                self._has_mesh = has_mesh

            def get_components_by_class(self, cls):
                return [Comp(self._has_mesh)] if cls is MeshComponent else []

        class EAS:
            def get_all_level_actors(self):
                return list(actors)

        ns["_eas"] = lambda: EAS()
        ns["_safe_label"] = lambda a: a.get_actor_label()
        return ns, CompActor

    def test_cube_at_zero_is_lifted_onto_floor(self):
        actors = []
        ns, CompActor = self._ns(actors)
        floor = CompActor("Floor", "Floor", bounds=(_Vector(0, 0, -25), _Vector(2000, 2000, 25)))
        cube = CompActor("Cube", "Cube", bounds=(_Vector(0, 0, 0), _Vector(50, 50, 50)))
        actors += [floor, cube]
        loc, info = ns["_pixie_snap_to_surface"](cube)
        self.assertIsNotNone(loc)
        self.assertEqual(loc.z, 50.0)
        self.assertEqual(info["surface_z"], 0.0)
        self.assertEqual(info["lifted_by"], 50.0)

    def test_actor_already_on_floor_or_above_is_untouched(self):
        actors = []
        ns, CompActor = self._ns(actors)
        floor = CompActor("Floor", "Floor", bounds=(_Vector(0, 0, -25), _Vector(2000, 2000, 25)))
        on_floor = CompActor("OnFloor", "OnFloor", bounds=(_Vector(0, 0, 50), _Vector(50, 50, 50)))
        high = CompActor("High", "High", bounds=(_Vector(0, 0, 300), _Vector(50, 50, 50)))
        actors += [floor, on_floor, high]
        self.assertEqual(ns["_pixie_snap_to_surface"](on_floor), (None, None))
        self.assertEqual(ns["_pixie_snap_to_surface"](high), (None, None))

    def test_lights_are_not_floor(self):
        actors = []
        ns, CompActor = self._ns(actors)
        light = _FakeActor("PointLight", "WarmLight", cls="PointLight", bounds=(_Vector(0, 0, 0), _Vector(50, 50, 50)),
                           mesh=False)
        cube = CompActor("Cube", "Cube", bounds=(_Vector(0, 0, 0), _Vector(50, 50, 50)))
        actors += [light, cube]
        self.assertEqual(ns["_pixie_snap_to_surface"](cube), (None, None))

    def test_unique_label(self):
        actors = []
        ns, CompActor = self._ns(actors)
        actors += [CompActor("Floor", "Floor"), CompActor("Floor_1", "Floor (1)")]
        new = CompActor("NewActor", "NewActor")
        actors.append(new)
        self.assertEqual(ns["_pixie_unique_label"](new, "Floor"), ("Floor (2)", "Floor"))
        self.assertEqual(ns["_pixie_unique_label"](new, "Table"), ("Table", None))


class _FakeBpTools:
    PLUGIN_MISSING = "plugin missing"

    def __init__(self, variables=(), components=(), plugin=True):
        self.variables = [{"name": v} for v in variables]
        self.components = [{"name": c} for c in components]
        self.plugin = plugin
        self.calls = []

    def ue_bp_describe(self, args):
        self.calls.append(("describe", args))
        return "✅ UE5:\n" + json.dumps({"plugin_installed": self.plugin, "variables": self.variables,
                                        "components": self.components})

    def ue_bp_variables(self, args):
        self.calls.append(("var_" + args["action"], args.get("name")))
        return "✅ ok"

    def ue_bp_components(self, args):
        self.calls.append(("comp_" + args["action"], args.get("component_name")))
        return "✅ ok"

    def ue_bp_graph_edit(self, args):
        self.calls.append(("graph", json.loads(args["ops"])))
        return "✅ UE5:\n{\"ok\": true}"


class TemplateParamsTest(unittest.TestCase):
    def test_print_message_accepts_message_alias(self):
        tools = _FakeBpTools()
        res = T.ue_bp_template({"template": "print_message", "blueprint_path": "/Game/BP_Hero",
                                "params": {"message": "Я на месте!"}}, tools)
        self.assertTrue(res.startswith("✅"), res)
        self.assertIn("Я на месте!", res)
        self.assertNotIn("Hello from Pixie!", res)
        self.assertIn("Understood: message -> text", res)
        self.assertIn("Params used: text=Я на месте!", res)
        ops = next(c[1] for c in tools.calls if c[0] == "graph")
        self.assertEqual(ops[1]["pins"]["InString"], "Я на месте!")

    def test_rotator_vector_speed_and_axis(self):
        tools = _FakeBpTools()
        res = T.ue_bp_template({"template": "rotator", "blueprint_path": "/Game/BP_Hero",
                                "params": {"rotation_speed": [0, 0, 180]}}, tools)
        self.assertTrue(res.startswith("✅"), res)
        self.assertIn("180°/s", res)
        self.assertIn("Yaw", res)
        self.assertIn("speed_deg_per_sec=180.0", res)
        ops = next(c[1] for c in tools.calls if c[0] == "graph")
        self.assertTrue(any(o.get("to") == "mr.Yaw" for o in ops))
        self.assertIn("RotationSpeed", res)

    def test_unknown_param_is_refused_before_any_change(self):
        tools = _FakeBpTools()
        res = T.ue_bp_template({"template": "print_message", "blueprint_path": "/Game/BP_Hero",
                                "params": {"mesage": "hi"}}, tools)
        self.assertTrue(res.startswith("❌"), res)
        self.assertIn("unknown parameter", res)
        self.assertIn("text", res)
        self.assertEqual(tools.calls, [], "nothing may be touched on a bad param")

    def test_fall_damage_aliases(self):
        tools = _FakeBpTools()
        res = T.ue_bp_template({"template": "fall_damage", "blueprint_path": "/Game/BP_Hero",
                                "params": {"height": 5, "damage": 2}}, tools)
        self.assertTrue(res.startswith("✅"), res)
        self.assertIn("5 m", res)
        self.assertIn("2 HP", res)
        self.assertIn("height -> min_height_m", res)


class ApiLookupScriptTest(unittest.TestCase):
    def _run(self, query):
        mod = types.ModuleType("unreal")

        class SkeletalMeshComponent:
            def set_material(self):
                pass

            def get_material(self):
                pass

        class EditorAssetLibrary:
            def delete_asset(self):
                pass

        class SystemLibrary:
            @staticmethod
            def get_engine_version():
                return "5.8.0"

        mod.SkeletalMeshComponent = SkeletalMeshComponent
        mod.EditorAssetLibrary = EditorAssetLibrary
        mod.SystemLibrary = SystemLibrary
        out = []
        ns = {"unreal": mod, "json": json, "query": query, "limit": 12, "_output": out.append}
        exec(compile(ue_python_guard._LOOKUP, "<lookup>", "exec"), ns)
        return out[-1]

    def test_class_and_method_with_space(self):
        res = self._run("SkeletalMeshComponent set_material")
        self.assertEqual(res.get("class"), "SkeletalMeshComponent")
        names = [m["name"] for m in res.get("members", [])]
        self.assertIn("set_material", names)

    def test_class_lowercase_and_delete_asset(self):
        res = self._run("EditorAssetLibrary delete_asset")
        self.assertEqual(res.get("class"), "EditorAssetLibrary")
        self.assertIn("delete_asset", [m["name"] for m in res.get("members", [])])
        res2 = self._run("editorassetlibrary.delete_asset")
        self.assertEqual(res2.get("class"), "EditorAssetLibrary")

    def test_unknown_method_lists_real_members(self):
        res = self._run("SkeletalMeshComponent no_such_method")
        self.assertEqual(res.get("members"), [])
        self.assertIn("No member matches", res.get("note", ""))
        self.assertIn("get_material", res.get("note", ""))

class WinAppsTest(unittest.TestCase):
    def setUp(self):
        win_apps._recent_windows.clear()

    def test_aliases_and_web_entries(self):
        apps = [
            {"name": "Telegram Desktop", "app_id": "Telegram.TelegramDesktop_abc!App"},
            {"name": "Google Chrome", "app_id": "{x}\\Google\\Chrome\\Application\\chrome.exe"},
            {"name": "Some Portal", "app_id": "https://portal.example.com", "web": True},
        ]
        res = win_apps.match_apps("телеграм", apps)
        self.assertTrue(res)
        self.assertEqual(res[0][1]["name"], "Telegram Desktop")
        res2 = win_apps.match_apps("хром", apps)
        self.assertEqual(res2[0][1]["name"], "Google Chrome")
        self.assertEqual(win_apps.match_apps("Portal", apps), [], "a web shortcut is never an installed program")

    def test_open_app_refuses_web_request(self):
        res = win_apps.open_app("Discord Web")
        self.assertTrue(res.startswith("❌"), res)
        self.assertIn("open_url", res)

    def test_remembered_window_is_found_by_app_name(self):
        win_apps._remember_window("Calculator", 4242, "Калькулятор")
        with mock.patch.object(win_apps, "_window_alive", return_value=True), \
                mock.patch.object(win_apps.user32, "GetForegroundWindow", return_value=0), \
                mock.patch.object(win_apps, "top_windows", return_value=[]), \
                mock.patch.object(win_apps, "_title", return_value="Калькулятор"):
            hit = win_apps.find_window("Calculator")
        self.assertEqual(hit, (4242, "Калькулятор"))

    def test_close_by_name_no_window_is_not_success(self):
        with mock.patch.object(win_apps, "_windows_matching", return_value=[]), \
                mock.patch.object(win_apps, "_kill_processes_by_name", return_value=""):
            res = win_apps.close_by_name("Calculator")
        self.assertTrue(res.startswith("❌"), res)
        self.assertIn("nothing was closed", res)

    def test_close_by_name_closes_politely_and_verifies(self):
        hit = [(111, "Калькулятор", 222, "CalculatorApp")]
        with mock.patch.object(win_apps, "_windows_matching", return_value=hit), \
                mock.patch.object(win_apps._u32e, "PostMessageW") as post, \
                mock.patch.object(win_apps, "kill_pid_verified") as kill, \
                mock.patch.object(win_apps, "_window_alive", return_value=False):
            res = win_apps.close_by_name("Calculator")
        self.assertTrue(res.startswith("✅"), res)
        self.assertIn("verified", res)
        post.assert_called_once_with(111, win_apps.WM_CLOSE, 0, 0)
        kill.assert_not_called()

    def test_paths_decode_and_system_info(self):
        home = os.path.expanduser("~")
        self.assertEqual(win_apps.resolve_file_path("~/Downloads/plan.txt"),
                         os.path.normpath(os.path.join(home, "Downloads", "plan.txt")))
        self.assertEqual(win_apps.resolve_file_path("Downloads/plan.txt"),
                         os.path.normpath(os.path.join(home, "Downloads", "plan.txt")))
        self.assertEqual(win_apps.resolve_file_path("%USERPROFILE%/Desktop/a.txt"),
                         os.path.normpath(os.path.join(home, "Desktop", "a.txt")))
        self.assertEqual(win_apps.resolve_file_path(""), "")
        self.assertEqual(win_apps.decode_console_output("Привет".encode("utf-8")), "Привет")
        info = win_apps.windows_info()
        self.assertIn("Downloads", info["downloads"])
        self.assertTrue(info["os"].startswith("Windows"))


class BridgeRetryTest(unittest.TestCase):
    def test_handshake_is_retried_once(self):
        created = []

        class FakeRemote:
            def __init__(self):
                self.attempts = 0
                self.stopped = False
                self.nodes = [{"node_id": "node-1", "engine_version": "5.8.0", "project_root": "x"}]
                created.append(self)

            @property
            def remote_nodes(self):
                return self.nodes

            def start(self):
                pass

            def stop(self):
                self.stopped = True

            def has_command_connection(self):
                return False

            def open_command_connection(self, node_id):
                self.attempts += 1
                if len(created) == 1:
                    raise RuntimeError("Remote party failed to attempt the command socket connection!")

        with mock.patch.object(ue_bridge.remote_execution, "RemoteExecution", FakeRemote), \
                mock.patch.object(ue_bridge.time, "sleep", lambda *_: None):
            bridge = ue_bridge.UEBridge()
            remote, node_id = bridge._ensure_connected()
        self.assertEqual(node_id, "node-1")
        self.assertEqual(len(created), 2, "a second session is opened after the failed handshake")
        self.assertTrue(created[0].stopped)
        self.assertEqual(remote.attempts, 1)
        bridge.disconnect()

    def test_handshake_gives_up_after_second_failure(self):
        created = []

        class FakeRemote:
            def __init__(self):
                self.attempts = 0
                self.nodes = [{"node_id": "node-1", "engine_version": "5.8.0", "project_root": "x"}]
                created.append(self)

            @property
            def remote_nodes(self):
                return self.nodes

            def start(self):
                pass

            def stop(self):
                pass

            def has_command_connection(self):
                return False

            def open_command_connection(self, node_id):
                self.attempts += 1
                raise RuntimeError("Remote party failed to attempt the command socket connection!")

        with mock.patch.object(ue_bridge.remote_execution, "RemoteExecution", FakeRemote), \
                mock.patch.object(ue_bridge.time, "sleep", lambda *_: None):
            bridge = ue_bridge.UEBridge()
            with self.assertRaises(RuntimeError) as ctx:
                bridge._ensure_connected()
        self.assertIn("failed to attempt", str(ctx.exception))
        self.assertEqual(len(created), 2)
        self.assertIsNone(bridge._remote)

class ScriptsCompileTest(unittest.TestCase):
    def test_changed_scripts_compile(self):
        import ue_blueprint_tools as bpt_mod
        base = ue58_core.PIXIE_COMMON_HELPERS
        bodies = [
            base + "\n" + ue_tools.PLACE_HELPER + "\n" + ue_tools.SPAWN_ACTOR_SCRIPT,
            base + "\n" + ue_tools.PLACE_HELPER + "\n" + ue_tools.TELEPORT_ACTOR_SCRIPT,
            base + "\n" + ue_tools.DELETE_ACTOR_SCRIPT,
            base + "\n" + ue_tools.DUPLICATE_ACTOR_SCRIPT,
            base + "\n" + ue_tools.SET_ACTOR_LABEL_SCRIPT,
            base + "\n" + ue_tools.ATTACH_ACTOR_SCRIPT,
            base + "\n" + ue_tools.LIST_ACTOR_COMPONENTS_SCRIPT,
            base + "\n" + ue_tools.SET_COMPONENT_PROPERTY_SCRIPT,
            base + "\n" + ue_tools.ADD_BRUSH_SCRIPT,
            base + "\n" + ue_bridge.GET_ACTOR_INFO_SCRIPT,
            base + "\n" + ue_bridge.SET_PROPERTY_SCRIPT,
            base + "\n" + ue_material_tools._HELPERS + "\n" + ue_material_tools.ASSIGN_SCRIPT,
            base + "\n" + bpt_mod._helpers() + "\n" + bpt_mod.CREATE_BLUEPRINT_SCRIPT,
            base + "\n" + ue_python_guard._LOOKUP,
        ]
        for text in bodies:
            compile(text, "<pixie>", "exec")
        for body in (ue_tools.PLACE_HELPER + "\n" + ue_tools.SPAWN_ACTOR_SCRIPT,
                     ue_tools.PLACE_HELPER + "\n" + ue_tools.TELEPORT_ACTOR_SCRIPT,
                     ue_bridge.SET_PROPERTY_SCRIPT):
            compile(ue_bridge.build_remote_script(body), "<remote>", "exec")

    def test_material_tool_registered_and_declared(self):
        self.assertIn("ue_set_material", ue_material_tools.HANDLERS)

        class Schema:
            def __init__(self, **kw):
                self.__dict__.update(kw)

        class FD:
            def __init__(self, name=None, description=None, parameters=None):
                self.name = name

        class MiniTypes:
            pass

        MiniTypes.Schema = Schema
        MiniTypes.FunctionDeclaration = FD
        names = [d.name for d in ue_material_tools.build_declarations(MiniTypes)]
        self.assertIn("ue_set_material", names)

    def test_resource_locks_cover_set_material(self):
        self.assertEqual(
            resource_locks.tool_resources("ue_set_material", {"target": "Cube", "material_path": "/Game/M"}),
            [resource_locks.LEVEL])
        self.assertEqual(
            resource_locks.tool_resources("ue_set_material", {"target": "/Game/BP_Hero", "material_path": "/Game/M"}),
            ["asset:/game/bp_hero"])
        self.assertEqual(resource_locks.tool_resources("ue_set_material", {}), [])


class PromptAndSourceTest(unittest.TestCase):
    def test_main_source_markers(self):
        from pathlib import Path
        src = (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")
        self.assertIn("def _is_background_agent", src)
        self.assertIn("if _is_background_agent():", src)
        self.assertIn("TRUTHFUL REPORTING", src)
        self.assertIn("WINDOWS SYSTEM", src)
        self.assertIn("ue_set_material", src)
        self.assertIn("never invent a user name", src)
        self.assertIn("win_apps.close_by_name", src)
        self.assertIn("decode_console_output", src)

    def test_win_apps_source_has_no_url_shortcuts_and_never_falls_back_to_browser(self):
        from pathlib import Path
        src = (Path(__file__).resolve().parent.parent / "win_apps.py").read_text(encoding="utf-8")
        # Desktop .url shortcuts are read, but only non-web schemes (steam://...) count as programs.
        self.assertTrue(win_apps._classify({"name": "Site", "target": "https://example.com"}).get("web"))
        self.assertTrue(win_apps._classify({"name": "Dota 2", "target": "steam://rungameid/570"}).get("protocol"))
        self.assertIn("Do NOT open a website or browser yourself", src)
        self.assertIn("nothing was closed", src)


class PayloadErrorTest(unittest.TestCase):
    def test_error_details_survive_the_bridge(self):
        payload = json.dumps({"error": "Actor not found", "similar": ["Floor", "Table"],
                              "available": ["Floor", "Table"], "hint": "use similar"})
        text = ue_bridge._payload_error_from_text("✅ UE5:\n" + payload)
        self.assertIn("Actor not found", text)
        self.assertIn("similar", text)
        self.assertIn("Floor", text)
        self.assertIn("hint: use similar", text)

    def test_plain_error_unchanged(self):
        self.assertEqual(ue_bridge._payload_error_from_text('{"error": "boom"}'), "boom")
        self.assertIsNone(ue_bridge._payload_error_from_text('{"ok": true}'))

    def test_warning_payload_marks_result(self):
        bridge = ue_bridge.UEBridge()
        bridge.run = lambda *a, **k: {"success": True, "output": json.dumps({"spawned": True, "warning": "invisible"})}
        res = bridge.run_and_format("script")
        self.assertTrue(res.startswith("⚠️"), res)
        self.assertIn("invisible", res)
        bridge.run = lambda *a, **k: {"success": True, "output": json.dumps({"spawned": True})}
        self.assertTrue(bridge.run_and_format("script").startswith("✅"))


if __name__ == "__main__":
    unittest.main()
