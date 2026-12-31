"""UE 5.5-5.9 support without those engines installed: the per-version notes, Python 3.9 compatibility of every script
Pixie sends to the editor, the version guards in the PixieBridge C++ source, engine discovery and the on-PC plugin build."""

import _boot

import ast
import importlib
import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import plugin_builder as pb
import ue_versions as uv

ALL = ["5.9", "5.8", "5.7", "5.6", "5.5"]
DROPPED = ["5.4", "5.3", "5.2", "5.1", "5.0"]   # support ended in 1.9.0: no notes, no shipped plugin
REPO = Path(_boot.AGENT_DIR).parent
PLUGIN_SRC = REPO / "ue_plugin" / "PixieBridge" / "Source"
SHIPPED_SRC = {v: Path(_boot.AGENT_DIR) / "ue_versions" / v / "plugin" / "PixieBridge" / "Source" for v in ALL}
SCRIPT_MODULES = ("ue58_core", "ue_tools", "ue_bridge", "ue_blueprint_tools", "ue_material_tools", "ue_input_tools",
                  "ue_undo", "ue_bp_templates", "ue_python_guard", "ue_script_library")


def py39_problems(src: str) -> list[str]:
    """Syntax the Python 3.9 of UE 5.0-5.3 rejects, plus runtime-only 3.10+ constructs the parser accepts."""
    try:
        tree = ast.parse(src, feature_version=(3, 9))
    except SyntaxError as exc:
        return [f"syntax: {exc.msg} (line {exc.lineno})"]
    found = []

    def union(node):
        return any(isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr) for n in ast.walk(node))

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            anns = [a.annotation for a in node.args.args + node.args.kwonlyargs if a.annotation]
            if node.returns is not None:
                anns.append(node.returns)
            if any(union(a) for a in anns):
                found.append(f"X | Y annotation in {node.name}()")
        elif isinstance(node, ast.AnnAssign) and union(node.annotation):
            found.append("X | Y variable annotation")
        elif isinstance(node, ast.Call):
            name = getattr(node.func, "id", "") or getattr(node.func, "attr", "")
            if name in ("isinstance", "issubclass") and len(node.args) == 2 and union(node.args[1]):
                found.append(f"{name}(x, A | B)")
            if name == "zip" and any(k.arg == "strict" for k in node.keywords):
                found.append("zip(strict=)")
    return found


def editor_scripts():
    """(label, source) of every script template Pixie sends to Unreal, the recipes and the shared helpers."""
    for module_name in SCRIPT_MODULES:
        module = importlib.import_module(module_name)
        for name, value in vars(module).items():
            if name.startswith("__"):
                continue
            values = value.items() if isinstance(value, dict) else [(None, value)]
            for key, text in values:
                if isinstance(text, str) and "\n" in text and ("unreal." in text or "_output(" in text):
                    yield (f"{module_name}.{name}" + (f"[{key}]" if key else ""), text)
    recipes = Path(_boot.AGENT_DIR) / "ue_versions"
    for path in recipes.rglob("*"):
        if path.suffix == ".md":
            for i, block in enumerate(re.findall(r"```python\n(.*?)```", path.read_text(encoding="utf-8"), re.S)):
                yield (f"{path.relative_to(recipes)}#{i}", block)
        elif path.suffix == ".py" and "plugin" not in path.parts:
            yield (str(path.relative_to(recipes)), path.read_text(encoding="utf-8"))


class VersionNotesTest(unittest.TestCase):
    def test_all_versions_listed(self):
        self.assertEqual(uv.available_versions(), ALL)
        self.assertNotIn("_shared", uv.available_versions())

    def test_cheatsheets_compose_version_notes_and_shared_rules(self):
        for v in ALL:
            sheet, errors = uv.cheatsheet(v), uv.error_catalog(v)
            self.assertTrue(sheet.startswith(f"UNREAL ENGINE {v} — CRITICAL API RULES"), v)
            self.assertIn(f"UE {v} SPECIFICS:", sheet)
            self.assertIn("RULES FOR EVERY UE 5 VERSION:", sheet)
            self.assertIn("UnrealEditorSubsystem", sheet)
            self.assertLess(sheet.index("SPECIFICS"), sheet.index("RULES FOR EVERY"), "version notes come first")
            self.assertTrue(errors.startswith(f"COMMON UE {v} PYTHON MISTAKES"), v)

    def test_version_facts(self):
        for v in ALL:
            self.assertIn("Python 3.11", uv.cheatsheet(v), v)
        for v in DROPPED:
            self.assertNotIn(v, uv.available_versions(), "UE 5.0 - 5.4 are no longer supported")
        for v in ALL:
            self.assertIn("asset_class_path", uv.cheatsheet(v))
            self.assertIn("Enhanced Input is the default", uv.cheatsheet(v))
        self.assertIn("REMOVED in 5.8", uv.cheatsheet("5.8"))
        self.assertIn("5.9 API drift", uv.cheatsheet("5.9"))
        self.assertIn("ships with Pixie", uv.cheatsheet("5.9"), "UE 5.9 ships a prebuilt PixieBridge like 5.8")
        self.assertIn("ships with Pixie", uv.cheatsheet("5.7"), "UE 5.7 ships a prebuilt PixieBridge like 5.8")
        self.assertIn("ue_api_lookup", uv.error_catalog("5.9"))
        self.assertEqual(uv.DEFAULT_VERSION, "5.9", "the newest supported version is the fallback")

    def test_recipes_shared_and_overridable(self):
        for v in ALL:
            self.assertEqual(uv.recipes_dir(v), uv.shared_dir() / "recipes")
        self.assertGreaterEqual(len(list((uv.shared_dir() / "recipes").glob("*.md"))), 10)
        root = _boot.tmpdir("versions")
        (root / "5.6" / "recipes").mkdir(parents=True)
        (root / "5.6" / "cheatsheet.md").write_text("x", encoding="utf-8")
        with mock.patch.object(uv, "VERSIONS_DIR", root):
            self.assertEqual(uv.recipes_dir("5.6"), root / "_shared" / "recipes", "an empty folder does not count")
            (root / "5.6" / "recipes" / "a.md").write_text("# a", encoding="utf-8")
            self.assertEqual(uv.recipes_dir("5.6"), root / "5.6" / "recipes")

    def test_old_layout_still_reads(self):
        root = _boot.tmpdir("versions")
        (root / "5.8").mkdir(parents=True)
        (root / "5.8" / "cheatsheet.md").write_text("WHOLE SHEET", encoding="utf-8")
        with mock.patch.object(uv, "VERSIONS_DIR", root):
            self.assertEqual(uv.cheatsheet("5.8"), "WHOLE SHEET")

    def test_helpers_serve_every_version(self):
        for v in ALL:
            self.assertEqual(uv.helpers_module(v), "ue58_core")
        self.assertIn("_get_editor_world", uv.common_helpers("5.0"))


class Python39Test(unittest.TestCase):
    """UE 5.0-5.3 run Python 3.9: everything Pixie sends to the editor must be 3.9 code."""

    def test_every_editor_script_is_python_39(self):
        scripts = list(editor_scripts())
        self.assertGreater(len(scripts), 60, "the scan must find the tool scripts")
        bad = {label: problems for label, text in scripts if (problems := py39_problems(text))}
        self.assertEqual(bad, {})

    def test_full_remote_script_is_python_39(self):
        import ue_bridge
        script = ue_bridge.build_remote_script("_output({'ok': True})", transact=True)
        self.assertEqual(py39_problems(script), [])

    def test_checker_catches_newer_syntax(self):
        self.assertTrue(py39_problems("match x:\n    case 1:\n        pass\n"))
        self.assertTrue(py39_problems("def f(a: int | None): pass\n"))
        self.assertTrue(py39_problems("isinstance(a, int | str)\n"))
        self.assertEqual(py39_problems("x = {'a': 1} | {'b': 2}\n"), [], "dict union is 3.9")


# API that exists only from some UE version on: every use must sit in a PIXIE_UE_AT_LEAST branch at least that new.
NEWER_API = {
    "ImportText_InContainer": (5, 1), "FindFirstObject": (5, 1), "EFindFirstObjectOptions": (5, 1),
    "GetClassPathName": (5, 1), "FTopLevelAssetPath": (5, 1), "PC_Real": (5, 0), "PC_Double": (5, 0),
}
OLDER_API = {"ANY_PACKAGE": (5, 1)}  # gone in 5.1+: only in the #else branch of a (5, 1) guard


def guard_violations(text: str) -> list[str]:
    stack: list[tuple[tuple[int, int] | None, bool]] = []   # (guard version or None, in the #else part)
    out = []
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        m = re.match(r"#\s*if\s+PIXIE_UE_AT_LEAST\(\s*(\d+)\s*,\s*(\d+)\s*\)", stripped)
        if m:
            stack.append(((int(m.group(1)), int(m.group(2))), False))
            continue
        if re.match(r"#\s*if", stripped):
            stack.append((None, False))
            continue
        if re.match(r"#\s*else", stripped) and stack:
            stack[-1] = (stack[-1][0], True)
            continue
        if re.match(r"#\s*endif", stripped) and stack:
            stack.pop()
            continue
        code = stripped.split("//", 1)[0]
        if not code or code.startswith("#define"):
            continue
        active = [g for g, in_else in stack if g is not None and not in_else]
        for name, needed in NEWER_API.items():
            if re.search(r"\b" + name + r"\b", code) and not any(g >= needed for g in active):
                out.append(f"line {number}: {name} needs a PIXIE_UE_AT_LEAST{needed} guard")
        for name, gone in OLDER_API.items():
            if re.search(r"\b" + name + r"\b", code) and not any(g == gone and e for g, e in stack):
                out.append(f"line {number}: {name} only exists before {gone}")
    return out


class PluginSourceTest(unittest.TestCase):
    def files(self):
        return sorted(p for p in PLUGIN_SRC.rglob("*") if p.suffix in (".cpp", ".h", ".cs"))

    def test_version_guards(self):
        files = self.files()
        self.assertGreater(len(files), 8)
        bad = {p.name: v for p in files if (v := guard_violations(p.read_text(encoding="utf-8")))}
        self.assertEqual(bad, {})

    def test_guard_checker_catches_missing_guard(self):
        self.assertTrue(guard_violations("Prop->ImportText_InContainer(a, b, c, PPF_None);"))
        self.assertTrue(guard_violations("#if PIXIE_UE_AT_LEAST(5, 0)\nFindFirstObject<T>(x);\n#endif"))
        self.assertEqual(guard_violations("#if PIXIE_UE_AT_LEAST(5, 1)\nFindFirstObject<T>(x);\n#else\n"
                                          "FindObject<T>(ANY_PACKAGE, x);\n#endif"), [])
        self.assertTrue(guard_violations("FindObject<T>(ANY_PACKAGE, x);"))

    def test_shipped_source_matches_the_plugin_project(self):
        mine = {p.relative_to(PLUGIN_SRC): p.read_bytes().replace(b"\r\n", b"\n") for p in self.files()}
        for version, shipped_src in SHIPPED_SRC.items():
            shipped = {p.relative_to(shipped_src): p.read_bytes().replace(b"\r\n", b"\n")
                       for p in shipped_src.rglob("*") if p.suffix in (".cpp", ".h", ".cs")}
            self.assertEqual(mine, shipped,
                             f"ue_plugin/PixieBridge and the shipped {version} source must be the same code")

    def test_plugin_source_is_found(self):
        source = uv.plugin_source()
        self.assertIsNotNone(source)
        self.assertTrue((source / "Source" / "PixieBridge" / "PixieBridge.Build.cs").exists())


def fake_engine(root: Path, version: str) -> Path:
    major, minor = version.split(".")
    engine = root / f"UE_{version}"
    (engine / "Engine" / "Build" / "BatchFiles").mkdir(parents=True)
    (engine / "Engine" / "Build" / "Build.version").write_text(
        json.dumps({"MajorVersion": int(major), "MinorVersion": int(minor), "PatchVersion": 2}), encoding="utf-8")
    (engine / "Engine" / "Build" / "BatchFiles" / "RunUAT.bat").write_text("@echo off\n", encoding="utf-8")
    return engine


class EngineDiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.root = _boot.tmpdir("engines")
        self.launcher = self.root / "LauncherInstalled.dat"

    def discover(self, registry=(), config=None, launcher=None):
        if launcher is not None:
            self.launcher.write_text(json.dumps({"InstallationList": launcher}), encoding="utf-8")
        with mock.patch.object(uv, "_LAUNCHER_DAT", self.launcher), \
                mock.patch.object(uv, "_registry_builds", lambda: [Path(p) for p in registry]), \
                mock.patch.object(uv, "_epic_dirs", lambda: []):
            return uv.installed_engines(config or {})

    def test_launcher_registry_and_config(self):
        a = fake_engine(self.root, "5.3")
        b = fake_engine(self.root / "src", "5.6")
        c = fake_engine(self.root / "copied", "5.1")
        found = self.discover(registry=[b], config={"ue_engine_path": str(c)},
                              launcher=[{"AppName": "UE_5.3", "InstallLocation": str(a)}])
        self.assertEqual(found.get("5.3"), a)
        self.assertEqual(found.get("5.6"), b, "an engine registered by the editor (source build / copy)")
        self.assertEqual(found.get("5.1"), c, "ue_engine_path from the config")

    def test_build_version_wins_over_folder_name(self):
        odd = fake_engine(self.root, "5.4").rename(self.root / "MyEngine")
        self.assertEqual(uv.engine_dir_version(odd), "5.4")
        self.assertEqual(uv.engine_dir_version(self.root / "missing"), "")
        self.assertEqual(self.discover(registry=[odd]).get("5.4"), odd)

    def test_launcher_entry_without_a_folder_is_ignored(self):
        empty = self.root / "not_an_engine"
        empty.mkdir()
        found = self.discover(launcher=[
            {"AppName": "UE_5.7", "InstallLocation": ""},
            {"AppName": "UE_5.6"},
            {"AppName": "UE_5.5", "InstallLocation": str(empty)},
        ])
        self.assertEqual(found, {}, "no empty / non-engine folder may become the configured engine")
        real = fake_engine(self.root, "5.8")
        found2 = self.discover(launcher=[{"AppName": "UE_5.8", "InstallLocation": str(real)}])
        self.assertEqual(found2.get("5.8"), real)


class FakeUat:
    """Stands in for RunUAT.bat BuildPlugin: records the command and writes a package (or fails)."""

    def __init__(self, fail=False):
        self.fail, self.calls = fail, []
        self.pid = os.getpid()

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        package = Path(next(a for a in cmd if a.startswith("-Package=")).split("=", 1)[1])
        plugin = Path(next(a for a in cmd if a.startswith("-Plugin=")).split("=", 1)[1])
        self.uplugin = json.loads(plugin.read_text(encoding="utf-8"))
        if self.fail:
            self.stdout = iter([b"Building PixieBridge...\n",
                                b"PixieCommon.cpp(42): error C2039: 'ImportText_InContainer': is not a member of 'FProperty'\n",
                                b"BUILD FAILED\n"])
            self.rc = 5
        else:
            (package / "Binaries" / "Win64").mkdir(parents=True)
            (package / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll").write_bytes(b"dll")
            (package / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.pdb").write_bytes(b"pdb")
            (package / "Intermediate").mkdir()
            (package / "PixieBridge.uplugin").write_text(json.dumps(self.uplugin), encoding="utf-8")
            self.stdout = iter([b"Building PixieBridge...\n", b"BUILD SUCCESSFUL\n"])
            self.rc = 0
        return self

    def wait(self):
        return self.rc


VS2022 = [{"path": "C:/VS", "major": 17, "name": "Visual Studio Community 2022"}]


class PluginBuilderTest(unittest.TestCase):
    def setUp(self):
        self.root = _boot.tmpdir("builder")
        self.builds = self.root / "builds"
        self.engine = fake_engine(self.root, "5.6")
        self.engines = {"5.6": self.engine}
        # A versions folder WITHOUT a prebuilt package for 5.6 (the real repo ships one since 1.8.0): these tests
        # cover the on-PC build fallback (a hotfix engine / no shipped build), so only the source is provided.
        self.versions = self.root / "versions"
        real = Path(_boot.AGENT_DIR) / "ue_versions" / "5.6"
        pkg = self.versions / "5.6" / "plugin" / "PixieBridge"
        shutil.copytree(real / "plugin" / "PixieBridge" / "Source", pkg / "Source")
        shutil.copy2(real / "plugin" / "PixieBridge" / "PixieBridge.uplugin", pkg / "PixieBridge.uplugin")
        (self.versions / "5.6" / "cheatsheet.md").write_text("x", encoding="utf-8")
        self.patches = [mock.patch.object(uv, "LOCAL_BUILDS_DIR", self.builds),
                        mock.patch.object(uv, "VERSIONS_DIR", self.versions),
                        mock.patch.object(pb, "_work_root", lambda v: self.root / "work" / v)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def ready(self, compilers=VS2022, version="5.6"):
        return pb.readiness(version, {}, engines=self.engines, compilers=compilers)

    def test_readiness(self):
        self.assertEqual(self.ready().code, "ready")
        self.assertEqual(self.ready().note, "")
        self.assertEqual(self.ready(compilers=[]).code, "no_compiler")
        self.assertIn("Visual Studio 2022", self.ready(compilers=[]).note)
        self.assertEqual(pb.readiness("5.5", {}, engines=self.engines, compilers=VS2022).code, "no_engine")
        self.engines["5.2"] = fake_engine(self.root / "old", "5.2")
        only_2026 = [{"path": "C:/VS18", "major": 18, "name": "Visual Studio 2026"}]
        check = pb.readiness("5.2", {}, engines=self.engines, compilers=only_2026)
        self.assertEqual(check.code, "ready", "another Visual Studio is still tried")
        self.assertIn("Visual Studio 2019 or Visual Studio 2022", check.note)
        with mock.patch.object(uv, "plugin_source", return_value=None):
            self.assertEqual(self.ready().code, "no_source")

    def test_find_visual_studio(self):
        exe = self.root / "vswhere.exe"
        exe.write_bytes(b"")
        out = json.dumps([{"installationPath": "C:\\VS", "installationVersion": "17.14.3", "displayName": "VS 2022"}])
        run = mock.Mock(return_value=mock.Mock(stdout=out.encode()))
        self.assertEqual(pb.find_visual_studio(run=run, vswhere=exe), [{"path": "C:\\VS", "major": 17, "name": "VS 2022"}])
        self.assertIn("Microsoft.VisualStudio.Component.VC.Tools.x86.x64", run.call_args[0][0])
        self.assertEqual(pb.find_visual_studio(run=run, vswhere=self.root / "missing.exe"), [])

    def test_successful_build(self):
        uat = FakeUat()
        ok, code, detail = pb.build("5.6", {}, popen=uat, ready=self.ready())
        self.assertTrue(ok, detail)
        self.assertEqual(code, "built")
        cmd, kw = uat.calls[0]
        self.assertTrue(cmd[0].endswith("RunUAT.bat"))
        self.assertEqual(cmd[1], "BuildPlugin")
        self.assertIn("-TargetPlatforms=Win64", cmd)
        self.assertEqual(uat.uplugin["EngineVersion"], "5.6.0", "the source is stamped for the target engine")
        self.assertNotIn("Installed", uat.uplugin)
        self.assertNotIn("GEMINI_API_KEY", kw["env"])
        built = self.builds / "5.6" / "PixieBridge"
        self.assertTrue((built / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll").exists())
        self.assertFalse(list(built.rglob("*.pdb")), "debug files are dropped")
        self.assertFalse((built / "Intermediate").exists())
        self.assertFalse((self.root / "work" / "5.6").exists(), "the work folder is removed")
        self.assertEqual(pb.status("5.6")["state"], "done")
        self.assertEqual(uv.local_package("5.6"), built)
        self.assertEqual(uv.plugin_package("5.6"), built)
        self.assertIn("BUILD SUCCESSFUL", pb.log_path("5.6").read_text(encoding="utf-8"))

    def test_project_gets_the_local_build(self):
        proj = self.root / "Game"
        proj.mkdir()
        (proj / "Game.uproject").write_text(json.dumps({"EngineAssociation": "5.6"}), encoding="utf-8")
        self.assertEqual(uv.ensure_plugin(proj, "5.6").code, "needs_build")
        self.assertTrue(pb.build("5.6", {}, popen=FakeUat(), ready=self.ready())[0])
        res = uv.ensure_plugin(proj, "5.6")
        self.assertEqual(res.code, "installed_now", res.detail)
        installed = json.loads((proj / "Plugins" / "PixieBridge" / "PixieBridge.uplugin").read_text(encoding="utf-8"))
        self.assertEqual(installed["EngineVersion"], "5.6.0")
        self.assertEqual(uv.ensure_plugin(proj, "5.6").code, "up_to_date")

    def test_outdated_local_build_is_rebuilt(self):
        self.assertTrue(pb.build("5.6", {}, popen=FakeUat(), ready=self.ready())[0])
        uplugin = self.builds / "5.6" / "PixieBridge" / "PixieBridge.uplugin"
        data = json.loads(uplugin.read_text(encoding="utf-8"))
        data["VersionName"] = "0.0.1"
        uplugin.write_text(json.dumps(data), encoding="utf-8")
        self.assertIsNone(uv.local_package("5.6"), "a build from an older Pixie source does not count")

    def test_changed_source_with_same_version_rebuilds(self):
        self.assertTrue(pb.build("5.6", {}, popen=FakeUat(), ready=self.ready())[0])
        built = uv.local_package("5.6")
        self.assertIsNotNone(built)
        status_file = self.builds / "5.6" / pb.STATUS_FILE
        data = json.loads(status_file.read_text(encoding="utf-8"))
        self.assertTrue(data.get("source_fingerprint"), "the build records the source it was made from")
        self.assertEqual(data["source_fingerprint"], uv.source_fingerprint(uv.plugin_source()))
        data["source_fingerprint"] = "0000000000000000"
        status_file.write_text(json.dumps(data), encoding="utf-8")
        self.assertIsNone(uv.local_package("5.6"), "a build from older source code (same VersionName) is rebuilt")

    def test_package_with_empty_binaries_is_not_a_build(self):
        folder = self.builds / "5.6" / "PixieBridge"
        (folder / "Binaries" / "Win64").mkdir(parents=True)
        (folder / "PixieBridge.uplugin").write_text(json.dumps({"VersionName": "1.0.0"}), encoding="utf-8")
        self.assertIsNone(uv.local_package("5.6"))
        (folder / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll").write_bytes(b"dll")
        self.assertTrue(uv._has_build(folder))

    def test_staged_plugin_install_retries_transient_windows_lock(self):
        proj = self.root / "Game"
        proj.mkdir()
        (proj / "Game.uproject").write_text(json.dumps({"EngineAssociation": "5.6"}), encoding="utf-8")
        self.assertTrue(pb.build("5.6", {}, popen=FakeUat(), ready=self.ready())[0])
        original_rename = Path.rename
        calls = []
        def transient(self, target):
            if self.name.endswith(".pixie_new"):
                calls.append(self)
                if len(calls)==1:
                    error=PermissionError("temporary lock")
                    error.winerror=5
                    raise error
            return original_rename(self,target)
        with mock.patch.object(Path,"rename",transient),mock.patch("time.sleep"):
            ok,code,detail=uv.install_plugin(proj,"5.6")
        self.assertTrue(ok,detail)
        self.assertEqual(code,"installed")
        self.assertEqual(len(calls),2)

    def test_failed_install_restores_the_previous_plugin(self):
        proj = self.root / "Game"
        (proj / "Plugins" / "PixieBridge" / "Binaries" / "Win64").mkdir(parents=True)
        (proj / "Game.uproject").write_text(json.dumps({"EngineAssociation": "5.6"}), encoding="utf-8")
        old_file = proj / "Plugins" / "PixieBridge" / "PixieBridge.uplugin"
        old_file.write_text(json.dumps({"VersionName": "0.9.0", "EngineVersion": "5.6.0"}), encoding="utf-8")
        (proj / "Plugins" / "PixieBridge" / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll").write_bytes(b"old")
        self.assertTrue(pb.build("5.6", {}, popen=FakeUat(), ready=self.ready())[0])
        original_rename = Path.rename

        def failing_rename(self, target):
            if self.name.endswith(".pixie_new"):
                raise PermissionError("the editor holds the DLL")
            return original_rename(self, target)

        with mock.patch.object(Path, "rename", failing_rename):
            ok, code, _detail = uv.install_plugin(proj, "5.6")
        self.assertFalse(ok)
        self.assertEqual(code, "locked")
        self.assertTrue(old_file.is_file(), "the previous plugin is put back when the swap fails")
        self.assertEqual(json.loads(old_file.read_text(encoding="utf-8"))["VersionName"], "0.9.0")
        self.assertFalse((proj / "Plugins" / "PixieBridge.pixie_old").exists())
        self.assertFalse((proj / "Plugins" / "PixieBridge.pixie_new").exists())

    def test_failed_build_reports_compiler_errors(self):
        ok, code, detail = pb.build("5.6", {}, popen=FakeUat(fail=True), ready=self.ready())
        self.assertFalse(ok)
        self.assertEqual(code, "build_failed")
        self.assertIn("error C2039", detail)
        st = pb.status("5.6")
        self.assertEqual((st["state"], st["code"]), ("failed", "build_failed"))
        self.assertIsNone(uv.local_package("5.6"))
        self.assertFalse((self.builds / "5.6" / pb.LOCK_FILE).exists(), "the lock is released")

    def test_not_ready_is_recorded(self):
        ok, code, _ = pb.build("5.6", {}, popen=FakeUat(), ready=self.ready(compilers=[]))
        self.assertEqual((ok, code), (False, "no_compiler"))
        self.assertEqual(pb.status("5.6")["code"], "no_compiler")

    def test_lock_prevents_a_second_build(self):
        self.assertTrue(pb._acquire_lock("5.6"))
        try:
            self.assertEqual(pb.build("5.6", {}, popen=FakeUat(), ready=self.ready())[1], "building")
        finally:
            pb._release_lock("5.6")

    def test_stale_lock_and_interrupted_build(self):
        folder = self.builds / "5.6"
        folder.mkdir(parents=True)
        (folder / pb.LOCK_FILE).write_text(json.dumps({"pid": 999999, "time": 0}), encoding="utf-8")
        with mock.patch.object(pb, "_pid_alive", return_value=False):
            self.assertTrue(pb._acquire_lock("5.6"), "a lock left by a dead process is taken over")
            pb._release_lock("5.6")
            pb._write_status("5.6", state="building", pid=999999, started=1.0)
            self.assertEqual(pb.status("5.6")["state"], "failed")
            self.assertEqual(pb.status("5.6")["code"], "interrupted")

    def test_start_runs_in_background(self):
        done = []
        with mock.patch.object(uv, "installed_engines", return_value=self.engines), \
                mock.patch.object(pb, "find_visual_studio", return_value=VS2022):
            self.assertEqual(pb.start("5.6", {}, on_done=lambda *r: done.append(r), popen=FakeUat()), "started")
            pb._threads["5.6"].join(10)
        self.assertEqual(done[0][:2], (True, "built"))
        with mock.patch.object(uv, "installed_engines", return_value={}):
            self.assertEqual(pb.start("5.5", {}), "no_engine")

    def test_summarize_log(self):
        log = "noise\nModule.cpp(1): error C1083: Cannot open include file\nmore noise\nBUILD FAILED\n"
        self.assertEqual(pb.summarize_log(log), "Module.cpp(1): error C1083: Cannot open include file\nBUILD FAILED")
        self.assertEqual(pb.summarize_log("a\nb\nc"), "a\nb\nc")

    def test_work_root_avoids_non_ascii_paths(self):
        for p in self.patches[1:]:
            p.stop()
        try:
            with mock.patch.object(uv, "LOCAL_BUILDS_DIR", Path("C:/Users/Пользователь/AppData/Local/Programs/Pixie/plugin_builds")):
                root = pb._work_root("5.6")
            self.assertTrue(str(root).isascii())
            self.assertTrue(str(root).endswith("5.6"))
            with mock.patch.object(uv, "LOCAL_BUILDS_DIR", Path("C:/Pixie/plugin_builds")):
                self.assertEqual(pb._work_root("5.6"), Path("C:/Pixie/plugin_builds/5.6/work"))
        finally:
            self.patches[1].start()

    def test_bundled_dotnet_is_added_to_the_build_environment(self):
        """UE 5.0-5.3 installed builds call `dotnet` from PATH without setting their bundled SDK."""
        engine = self.root / "dotnet_engine"
        dotnet = engine / "Engine" / "Binaries" / "ThirdParty" / "DotNet" / "6.0.302" / "windows"
        dotnet.mkdir(parents=True)
        (dotnet / "dotnet.exe").write_bytes(b"")
        env = pb._child_env(engine)
        self.assertEqual(env.get("DOTNET_ROOT"), str(dotnet))
        self.assertTrue(env.get("PATH", "").startswith(str(dotnet)))
        self.assertNotEqual(pb._child_env(engine / "missing").get("DOTNET_ROOT"), str(dotnet))
        self.assertNotEqual(pb._child_env(None).get("DOTNET_ROOT"), str(dotnet))

    def test_expected_vs(self):
        self.assertEqual(pb.expected_vs("5.0"), (16, 17))
        self.assertEqual(pb.expected_vs("5.2"), (16, 17))
        self.assertEqual(pb.expected_vs("5.3.2"), (17,), "5.3 moved to C++20 / Visual Studio 2022")
        self.assertEqual(pb.expected_vs("5.6"), (17, 18))
        self.assertEqual(pb.expected_vs("5.9"), (17, 18))


@unittest.skipUnless(os.name == "nt", "runs a real .bat through cmd.exe")
class RealBatTest(unittest.TestCase):
    """The real subprocess path: RunUAT.bat is a batch file in a folder with spaces."""

    def test_bat_runs(self):
        root = _boot.tmpdir("bat")
        engine = fake_engine(root / "Epic Games", "5.4")
        bat = engine / "Engine" / "Build" / "BatchFiles" / "RunUAT.bat"
        bat.write_text("@echo off\r\nfor %%a in (%*) do (\r\n  echo arg %%a\r\n)\r\n"
                       "set P=%~3\r\nset P=%P:~9%\r\nmkdir \"%P%\\Binaries\\Win64\"\r\n"
                       "echo dll> \"%P%\\Binaries\\Win64\\UnrealEditor-PixieBridge.dll\"\r\n"
                       "echo {\"VersionName\": \"x\"}> \"%P%\\PixieBridge.uplugin\"\r\nexit /b 0\r\n", encoding="utf-8")
        builds = root / "my builds"
        with mock.patch.object(uv, "LOCAL_BUILDS_DIR", builds), \
                mock.patch.object(pb, "_work_root", lambda v: root / "work dir" / v):
            ready = pb.readiness("5.4", {}, engines={"5.4": engine}, compilers=VS2022)
            ok, code, detail = pb.build("5.4", {}, ready=ready, timeout=120)
            log = pb.log_path("5.4").read_text(encoding="utf-8")
        self.assertTrue(ok, f"{code}: {detail}\n{log}")
        self.assertIn("BuildPlugin", log)
        self.assertTrue((builds / "5.4" / "PixieBridge" / "Binaries" / "Win64" / "UnrealEditor-PixieBridge.dll").exists())


if __name__ == "__main__":
    unittest.main()
