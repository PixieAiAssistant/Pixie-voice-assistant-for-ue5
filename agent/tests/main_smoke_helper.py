"""Imports main.py with stand-ins for the hardware/cloud libraries and prints a JSON report.

Run by test_main_smoke in a separate process (main.py installs global hooks at import).
Third-party modules that are not installed are replaced by permissive stubs; google.genai.types gets
small record classes so the tool declarations keep their names and schemas.
"""

import ctypes
import importlib.abc
import importlib.machinery
import json
import sys
import types
from unittest import mock

import _boot  # noqa: F401  (agent on sys.path, config.json redirected, licensing offline)

# A finished setup in the TEMP config: main.py must never open the real onboarding window (it would when
# customtkinter is installed), and the fake key never leaves this process.
import os  # noqa: E402

os.environ["GEMINI_API_KEY"] = "AIzaTEST_not_a_real_key_0000000000000000"
_boot.config_loader.CONFIG_PATH.write_text(json.dumps({"onboarding_complete": True, "config_version": 2}),
                                           encoding="utf-8")
_onboarding = types.ModuleType("onboarding")
_onboarding.run_onboarding = lambda *a, **k: _boot.config_loader.load_config()
sys.modules["onboarding"] = _onboarding

try:
    ctypes.windll.user32.MessageBoxW = lambda *a, **k: 0  # never block the test on an error dialog
except Exception:
    pass


class _Record:
    def __init__(self, *args, **kwargs):
        self.__dict__.update(kwargs)

    def __getattr__(self, name):
        return None

    @classmethod
    def from_text(cls, text=""):
        return cls(text=text)


genai_types = types.ModuleType("google.genai.types")
genai_types.__getattr__ = lambda name: type(name, (_Record,), {})
genai = types.ModuleType("google.genai")
genai.types = genai_types
genai.Client = mock.MagicMock()
google = types.ModuleType("google")
google.__path__ = []
google.genai = genai
sys.modules.update({"google": google, "google.genai": genai, "google.genai.types": genai_types})


class _StubModule(types.ModuleType):
    __path__ = []

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        value = mock.MagicMock(name=f"{self.__name__}.{name}")
        setattr(self, name, value)
        return value


class _StubFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Last resort: a module nobody else can import becomes a stub (pyaudio, mss, PIL, ...)."""
    stubbed = []

    def find_spec(self, fullname, path, target=None):
        if fullname.split(".")[0] in {"pyaudio", "mss", "pyperclip", "PIL", "pypdf", "pyautogui", "customtkinter",
                                      "keyboard", "pycaw", "comtypes", "win32gui", "win32con", "win32api", "psutil",
                                      "numpy", "dotenv", "requests", "pystray", "sounddevice", "websockets"}:
            return importlib.machinery.ModuleSpec(fullname, self)
        return None

    def create_module(self, spec):
        self.stubbed.append(spec.name)
        return _StubModule(spec.name)

    def exec_module(self, module):
        pass


def _really_missing(name):
    try:
        return importlib.util.find_spec(name) is None
    except (ImportError, ValueError):
        return True


import importlib.util  # noqa: E402

finder = _StubFinder()
sys.meta_path.append(finder)

report = {}
sys.argv = ["main.py", "--agent"]
try:
    import main  # noqa: E402
except SystemExit as exc:
    report["error"] = f"SystemExit {exc.code}"
except BaseException as exc:  # report everything
    import traceback
    report["error"] = "".join(traceback.format_exception(exc))
else:
    decls = main.tools_list[0].function_declarations
    names = [d.name for d in decls]
    report["declared"] = names
    report["duplicates"] = sorted({n for n in names if names.count(n) > 1})
    report["registered"] = sorted(main.ROUTER.names())
    report["missing_handler"] = sorted(set(names) - main.ROUTER.names())
    report["handler_without_declaration"] = sorted(main.ROUTER.names() - set(names)
                                                   - {"gdd_search"} - main.win_system.TOOL_NAMES)
    report["mcp_tools"] = [t["name"] for t in main.MCP_TOOLS]
    report["mcp_schema_types"] = sorted({t["inputSchema"].get("type", "?") for t in main.MCP_TOOLS})
    report["system_instruction_has_delegation"] = "claude_delegate" in main.SYSTEM_INSTRUCTION
    report["system_instruction_has_templates"] = "ue_bp_template" in main.SYSTEM_INSTRUCTION
    report["system_instruction_has_mouse"] = "mouse_control" in main.SYSTEM_INSTRUCTION
    report["system_instruction_has_see_screen"] = "see_screen" in main.SYSTEM_INSTRUCTION
    report["system_instruction_has_stream"] = "every 3 seconds" in main.SYSTEM_INSTRUCTION
    report["vision_tools_declared"] = [n for n in names if n in ("mouse_control", "see_screen")]
    low = main.SYSTEM_INSTRUCTION.lower()
    report["install_button_mentions"] = low.count("install plugin button") + low.count("press install plugin")
    report["model"] = main.load_config().get("live_model")
    import asyncio
    ctx = main._claude_context()
    report["claude_context_keys"] = sorted(ctx)
    res = asyncio.run(main.ROUTER.dispatch("background_tasks", {"action": "list"}))
    report["background_tasks_list"] = res
    res = asyncio.run(main.ROUTER.dispatch("ue_bp_template", {"template": "list"}))
    report["template_list_ok"] = res.startswith("✅ Blueprint templates")
    res = asyncio.run(main.ROUTER.dispatch("no_such_tool", {}))
    report["unknown"] = res

    # --- BUG-6: string booleans from the model must not turn into True in the router ---
    seen = {}
    orig_load, orig_save = main.ue_load_level, main.ue_save_level
    main.ue_load_level = lambda *args: (seen.setdefault("load", args), "✅ ok")[1]
    main.ue_save_level = lambda *args: (seen.setdefault("save", args), "✅ ok")[1]
    try:
        asyncio.run(main.ROUTER.dispatch("ue_load_level", {"level_path": "/Game/Maps/A", "create": "false"}))
        asyncio.run(main.ROUTER.dispatch("ue_save_level", {"save_all": "false"}))
    finally:
        main.ue_load_level, main.ue_save_level = orig_load, orig_save
    report["router_create_false"] = seen["load"][1] if "load" in seen else "not called"
    report["router_save_all_false"] = seen["save"][0] if "save" in seen else "not called"

    # --- F4 (UE 5.9 stress run): transform names are read from the top-level fields, never as properties ---
    report["transform_aliases"] = {name: main._transform_alias(name) for name in
                                   ("Location", "RelativeScale3D", "ActorLocation", "Rotation", "Scale")}
    _sent = {}
    _orig_rwa = main.run_with_args
    main.run_with_args = lambda template, **kw: (_sent.update(kw), "✅ ok")[1]
    try:
        main.ue_get_actor_info("Cube", "Location,RelativeScale3D,bHidden")
    finally:
        main.run_with_args = _orig_rwa
    report["info_props_sent"] = _sent.get("properties")
    report["info_transform_wanted"] = _sent.get("transform_wanted")

    # --- BUG-2: every guarded tool in main.py must refuse without an active Pro license ---
    orig_pro = main.licensing.is_pro_active
    main.licensing.is_pro_active = lambda *a, **k: False
    try:
        report["pro_guard_list_actors"] = asyncio.run(main.ROUTER.dispatch("ue_list_actors", {"query": "x"}))
        report["pro_guard_python"] = asyncio.run(main.ROUTER.dispatch(
            "execute_unreal_python", {"script_code": "print(1)"}))
        report["pro_guard_spawn"] = asyncio.run(main.ROUTER.dispatch("ue_spawn_actor", {"class_path": "cube"}))
        report["pro_guard_undo"] = asyncio.run(main.ROUTER.dispatch("ue_undo", {"action": "undo"}))
    finally:
        main.licensing.is_pro_active = orig_pro
# --- UE 5.7 stress run fixes: prompt rules, manage_file action=mkdir, declaration ---
_rules57 = ("WHEN A TOOL SAYS ❌ THE STEP IS NOT DONE", "MATERIALS: ue_material_create makes an EMPTY material",
            "do NOT call it ready", "do NOT refuse the wish", "A LIST IS NOT A CHECK",
            "ue_get_actor_info for the actors you", "includes the VERY FIRST objects you made",
            "manage_file action=mkdir")
report["prompt_rules_57"] = {m: (m in main.SYSTEM_INSTRUCTION) for m in _rules57}
import tempfile  # noqa: E402
_md = tempfile.mkdtemp(prefix="pixie_mk57_")
_folder = os.path.join(_md, "pixie_test_57")
_r1 = main.manage_file("mkdir", _folder)
_r2 = main.manage_file("write", _folder, "x")
_r3 = main.manage_file("write", os.path.join(_folder, "note.txt"), "привет")
_r4 = main.manage_file("mkdir", os.path.join(_folder, "note.txt"))
_file_body = ""
try:
    _file_body = open(os.path.join(_folder, "note.txt"), encoding="utf-8").read()
except OSError:
    pass
report["manage_file_57"] = {"mkdir_ok": _r1.startswith("✅"), "is_dir": os.path.isdir(_folder),
                            "write_on_folder": _r2[:90], "write_file_ok": _r3.startswith("✅"),
                            "file_body": _file_body, "mkdir_on_file": _r4[:90]}
_mf = [d for d in decls if getattr(d, "name", "") == "manage_file"]
report["manage_file_action_desc"] = str(_mf[0].parameters.properties["action"].description) if _mf else ""
report["stubbed"] = sorted(set(m.split(".")[0] for m in finder.stubbed))
sys.stdout.write("\n@@REPORT@@" + json.dumps(report, ensure_ascii=False) + "\n")
sys.stdout.flush()
import os  # noqa: E402
os._exit(0)  # skip main's atexit/threads
