"""Voice editing of Blueprints: creation, components, variables, functions, graph logic.

Architecture (why it works this way instead of through execute_unreal_python):

* Asset structure (creating a BP, components, reparent) is done with UE's standard Python API:
  it works without the plugin, on any UE5 version.
* Everything standard Python cannot do (Event Graph nodes and links, deleting/renaming
  variables, function parameters, dispatchers, interfaces, a detailed compile log) is done
  by the PixieBridge editor plugin (the ue_plugin/ folder). It has ONE stable entry point:
  unreal.PixieBlueprintLibrary.execute(json) -> json. Differences between engine versions are hidden
  in C++ behind #if, and the JSON protocol is the same for all versions.
* Hallucination protection: the plugin checks EVERY name (class, function, event, pin,
  variable, macro) against the engine's real reflection and on error returns the list of options that
  actually exist. Graph edits are one transaction: if even one operation in the batch
  fails, the whole batch is rolled back and no "half-logic" is left in the Blueprint.
"""

from __future__ import annotations

import json
from typing import Any, Callable

import licensing
from ue_bridge import UNDO_TITLE, _needs_plain_run, _normalize_ue_output, _payload_error_from_text, format_failure, get_bridge
from ue_tools import _prepare_script

_OUTPUT_LIMIT = 20000
PLUGIN_NAME = "PixieBridge"

PLUGIN_MISSING = (
    "Плагин PixieBridge не установлен или не включён в этом проекте UE. Без него доступны только "
    "создание Blueprint, компоненты и свойства. Для логики графов, переменных и функций нужен плагин: "
    "кнопка «Установить плагин» на главном экране Pixie (или ue_bp_manage action=install_plugin), "
    "затем перезапуск редактора UE."
)

# ---------------------------------------------------------------------------
# Scripts that run INSIDE Unreal (on top of PIXIE_COMMON_HELPERS from ue58_core)
# ---------------------------------------------------------------------------

_BP_HELPERS = r'''
_PIXIE_MISSING = PLUGIN_MISSING_TEXT

def _pixie_lib():
    return getattr(unreal, "PixieBlueprintLibrary", None)

def _pixie_exec(req):
    lib = _pixie_lib()
    if lib is None:
        return {"ok": False, "error": _PIXIE_MISSING, "plugin_missing": True}
    raw = lib.execute(json.dumps(req, ensure_ascii=False))
    try:
        return json.loads(raw)
    except Exception:
        return {"ok": False, "error": "PixieBridge вернул некорректный JSON: " + str(raw)[:300]}

def _pixie_save(path):
    pkg = _normalize_game_path(path).split(".")[0]
    return bool(unreal.EditorAssetLibrary.save_asset(pkg, only_if_is_dirty=False))

def _pixie_emit(data):
    data = dict(data)
    if not data.get("ok", True):
        msg = str(data.get("error") or "неизвестная ошибка")
        hints = data.get("hints") or []
        if hints:
            msg += " | реальные варианты: " + "; ".join(str(h) for h in hints[:15])
        data["error"] = msg
    _output(data)

def _pixie_norm(text):
    return re.sub(r"[\s_\-]", "", str(text or "")).lower()

def _pixie_class(name, base=None):
    name = (name or "").strip()
    if not name:
        return None
    cls = None
    if name.startswith("/"):
        pkg = name.split(".")[0]
        if name.startswith("/Script/"):
            try:
                cls = unreal.load_class(None, name)
            except Exception:
                cls = None
        elif unreal.EditorAssetLibrary.does_asset_exist(pkg):
            asset = unreal.EditorAssetLibrary.load_asset(pkg)
            if isinstance(asset, unreal.Blueprint):
                cls = asset.generated_class()
    else:
        variants = [name]
        if len(name) > 1 and name[0] in "AU" and name[1].isupper():
            variants.append(name[1:])
        for cand in variants:
            obj = getattr(unreal, cand, None)
            if isinstance(obj, type) and issubclass(obj, unreal.Object):
                try:
                    cls = obj.static_class()
                    break
                except Exception:
                    pass
        if cls is None:
            for module in ("Engine", "CoreUObject", "UMG", "AIModule", "NavigationSystem", "EnhancedInput",
                           "Niagara", "PhysicsCore", "GameplayAbilities", "CinematicCamera"):
                for cand in variants:
                    try:
                        cls = unreal.load_class(None, "/Script/%s.%s" % (module, cand))
                    except Exception:
                        cls = None
                    if cls:
                        break
                if cls:
                    break
    if cls is not None and base is not None:
        try:
            if not unreal.MathLibrary.class_is_child_of(cls, base):
                return None
        except Exception:
            pass
    return cls
'''


def _helpers() -> str:
    return _BP_HELPERS.replace("PLUGIN_MISSING_TEXT", json.dumps(PLUGIN_MISSING, ensure_ascii=False))


# Generic plugin call: request_json -> plugin -> (optional) save the asset.
PLUGIN_CALL_SCRIPT = r'''
request = json.loads(request_json)
data = _pixie_exec(request)
if data.get("ok") and save_after and request.get("blueprint"):
    try:
        data["saved"] = _pixie_save(request["blueprint"])
    except Exception as exc:
        data["save_warning"] = str(exc)
_pixie_emit(data)
'''

PLUGIN_STATUS_SCRIPT = r'''
lib = _pixie_lib()
info = {}
if lib is not None:
    try:
        info = json.loads(lib.get_api_info())
    except Exception as exc:
        info = {"error_reading_info": str(exc)}
try:
    engine = unreal.SystemLibrary.get_engine_version()
except Exception:
    engine = "unknown"
_output({
    "plugin_installed": lib is not None,
    "plugin": info,
    "engine_version": engine,
    "project_dir": unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()),
    "project_file": unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path()),
})
'''

CREATE_BLUEPRINT_SCRIPT = r'''
path = _normalize_game_path(asset_path)
if "/" not in path.strip("/"):
    _output({"error": "Укажи путь вида /Game/Папка/BP_Имя"})
elif unreal.EditorAssetLibrary.does_asset_exist(path):
    _output({"error": "Ассет уже существует: " + path + ". Выбери другое имя или редактируй существующий."})
else:
    cls = _pixie_class(parent_class or "Actor")
    if cls is None:
        _output({"error": "Родительский класс не найден: %s. Примеры: Actor, Pawn, Character, PlayerController, GameModeBase, ActorComponent, SceneComponent или путь /Game/.../BP_Base" % parent_class})
    else:
        folder, name = path.rsplit("/", 1)
        factory = unreal.BlueprintFactory()
        factory.set_editor_property("parent_class", cls)
        bp = unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, folder, unreal.Blueprint, factory)
        if bp is None:
            _output({"error": "UE не смог создать Blueprint " + path})
        else:
            _compile_and_save_blueprint(bp)
            if open_editor:
                try:
                    unreal.get_editor_subsystem(unreal.AssetEditorSubsystem).open_editor_for_assets([bp])
                except Exception:
                    pass
            _output({"created": path, "parent": cls.get_name(), "plugin_installed": _pixie_lib() is not None})
'''

DESCRIBE_FALLBACK_SCRIPT = r'''
bp = _load_blueprint(blueprint_path)
if not bp:
    _output({"error": "Blueprint не найден: " + _normalize_game_path(blueprint_path) + " (найди точный путь через ue_find_assets)"})
else:
    comps = []
    for comp, display in _list_components(_get_blueprint_cdo(bp), blueprint=bp):
        comps.append({"name": display or comp.get_name(), "class": comp.get_class().get_name()})
    parent = None
    try:
        parent = bp.get_editor_property("parent_class").get_name()
    except Exception:
        pass
    _output({
        "blueprint": _normalize_game_path(blueprint_path),
        "parent": parent,
        "components": comps,
        "plugin_installed": False,
        "note": _PIXIE_MISSING,
    })
'''

COMPONENTS_SCRIPT = r'''
bp = _load_blueprint(blueprint_path)
SDL = unreal.SubobjectDataBlueprintFunctionLibrary

def _call(fn_name, *args, default=None):
    fn = getattr(SDL, fn_name, None)
    if fn is None:
        return default
    try:
        return fn(*args)
    except Exception:
        return default

def _info(handle):
    data = SDL.get_data(handle)
    obj = _call("get_object", data) or _call("get_associated_object", data)
    var = _call("get_variable_name", data)
    disp = _call("get_display_name", data)
    name = str(var) if var and str(var) != "None" else str(disp or (obj.get_name() if obj else "?"))
    return {
        "handle": handle,
        "name": name,
        "class": obj.get_class().get_name() if obj else "?",
        "is_actor": bool(_call("is_actor", data, default=False)),
        "root": bool(_call("is_root_component", data, default=False)),
        "inherited": bool(_call("is_inherited_component", data, default=False)),
        "scene": bool(_call("is_scene_component", data, default=False)),
    }

def _find(items, name):
    key = _pixie_norm(name)
    for it in items:
        if not it["is_actor"] and _pixie_norm(it["name"]) == key:
            return it
    return None

if not bp:
    _output({"error": "Blueprint не найден: " + _normalize_game_path(blueprint_path) + " (найди точный путь через ue_find_assets)"})
else:
    sds = _sds()
    handles = list(sds.k2_gather_subobject_data_for_blueprint(bp))
    items = [_info(h) for h in handles]
    names = [it["name"] for it in items if not it["is_actor"]]
    act = (action or "list").strip().lower()
    result = None
    changed = False

    if act == "list":
        result = {"components": [{k: v for k, v in it.items() if k not in ("handle", "is_actor", "scene") and v not in (False, None)}
                                 for it in items if not it["is_actor"]]}
    elif act == "add":
        comp_cls = _pixie_class(component_class, unreal.ActorComponent.static_class())
        if comp_cls is None:
            result = {"error": "Класс компонента не найден: %s. Примеры: StaticMeshComponent, SkeletalMeshComponent, BoxComponent, SphereComponent, CapsuleComponent, PointLightComponent, SpotLightComponent, AudioComponent, SpringArmComponent, CameraComponent, ArrowComponent, WidgetComponent, NiagaraComponent" % component_class}
        else:
            parent = None
            if parent_name:
                parent = _find(items, parent_name)
                if parent is None:
                    result = {"error": "Родительский компонент не найден: %s. Есть: %s" % (parent_name, ", ".join(names))}
            if result is None:
                if parent is None:
                    parent = next((it for it in items if it["root"]), None) or items[0]
                params = unreal.AddNewSubobjectParams(parent_handle=parent["handle"], new_class=comp_cls, blueprint_context=bp)
                res = sds.add_new_subobject(params)
                new_handle, fail = (res if isinstance(res, tuple) else (res, None))
                if not SDL.is_handle_valid(new_handle):
                    result = {"error": "Не удалось добавить компонент: " + str(fail or "")}
                else:
                    if component_name:
                        sds.rename_subobject(new_handle, unreal.Text(component_name))
                    info = _info(new_handle)
                    result = {"added": info["name"], "class": info["class"], "parent": parent["name"]}
                    changed = True
    elif act in ("remove", "rename", "attach"):
        target = _find(items, component_name)
        if target is None:
            result = {"error": "Компонент не найден: %s. Есть: %s" % (component_name, ", ".join(names))}
        elif target["inherited"]:
            result = {"error": "Компонент %s унаследован от родительского класса — его нельзя удалить/переименовать здесь" % target["name"]}
        elif act == "remove":
            sds.delete_subobject(handles[0], target["handle"], bp)
            result = {"removed": target["name"]}
            changed = True
        elif act == "rename":
            if not new_name:
                result = {"error": "Нужен new_name"}
            else:
                ok = sds.rename_subobject(target["handle"], unreal.Text(new_name))
                result = {"renamed": target["name"], "to": new_name} if ok else {"error": "UE отклонил переименование (имя занято?)"}
                changed = bool(ok)
        else:
            parent = _find(items, parent_name)
            if parent is None:
                result = {"error": "Новый родитель не найден: %s. Есть: %s" % (parent_name, ", ".join(names))}
            else:
                ok = sds.attach_subobject(parent["handle"], target["handle"])
                result = {"attached": target["name"], "to": parent["name"]} if ok else {"error": "UE отклонил прикрепление (родитель должен быть SceneComponent)"}
                changed = bool(ok)
    else:
        result = {"error": "action: list | add | remove | rename | attach"}

    if changed:
        _compile_and_save_blueprint(bp)
        items = [_info(h) for h in sds.k2_gather_subobject_data_for_blueprint(bp)]
        result["components_now"] = [it["name"] for it in items if not it["is_actor"]]
    _output(result)
'''

# Without the plugin: only what the standard BlueprintEditorLibrary can do.
VARIABLES_FALLBACK_SCRIPT = r'''
bp = _load_blueprint(blueprint_path)
BEL = unreal.BlueprintEditorLibrary
if not bp:
    _output({"error": "Blueprint не найден: " + _normalize_game_path(blueprint_path)})
elif (action or "").lower() != "add" or not hasattr(BEL, "add_member_variable") or not hasattr(BEL, "get_basic_type_by_name"):
    _output({"error": _PIXIE_MISSING})
else:
    t = (var_type or "").strip().lower()
    basic = {"bool": "bool", "boolean": "bool", "int": "int", "integer": "int", "int64": "int64", "float": "real",
             "double": "real", "real": "real", "byte": "byte", "name": "name", "string": "string", "text": "text"}
    structs = {"vector": unreal.Vector, "rotator": unreal.Rotator, "transform": unreal.Transform,
               "linearcolor": unreal.LinearColor, "vector2d": unreal.Vector2D}
    pin = None
    if t in basic:
        pin = BEL.get_basic_type_by_name(basic[t])
    elif t in structs and hasattr(BEL, "get_struct_type"):
        pin = BEL.get_struct_type(structs[t].static_struct())
    if pin is None:
        _output({"error": "Без PixieBridge можно добавить только простые типы (bool, int, float, string, name, text, vector, rotator, transform). " + _PIXIE_MISSING})
    else:
        ok = BEL.add_member_variable(bp, unreal.Name(name), pin)
        _compile_and_save_blueprint(bp)
        _output({"added": name, "type": t} if ok else {"error": "UE отклонил переменную (имя занято?)"})
'''

FUNCTIONS_FALLBACK_SCRIPT = r'''
bp = _load_blueprint(blueprint_path)
BEL = unreal.BlueprintEditorLibrary
act = (action or "").lower()
if not bp:
    _output({"error": "Blueprint не найден: " + _normalize_game_path(blueprint_path)})
elif act == "add" and hasattr(BEL, "add_function_graph"):
    g = BEL.add_function_graph(bp, name)
    _compile_and_save_blueprint(bp)
    _output({"added_function": g.get_name() if g else name, "note": "параметры и логику функции можно задать только с PixieBridge"})
elif act == "remove" and hasattr(BEL, "remove_function_graph"):
    BEL.remove_function_graph(bp, unreal.Name(name))
    _compile_and_save_blueprint(bp)
    _output({"removed_function": name})
elif act == "rename" and hasattr(BEL, "find_graph") and hasattr(BEL, "rename_graph"):
    g = BEL.find_graph(bp, name)
    if g is None:
        _output({"error": "Функция не найдена: " + name})
    else:
        BEL.rename_graph(g, new_name)
        _compile_and_save_blueprint(bp)
        _output({"renamed": name, "to": new_name})
else:
    _output({"error": _PIXIE_MISSING})
'''

MANAGE_SCRIPT = r'''
bp = _load_blueprint(blueprint_path)
act = (action or "").lower()
if not bp:
    _output({"error": "Blueprint не найден: " + _normalize_game_path(blueprint_path)})
elif act == "reparent":
    cls = _pixie_class(parent_class)
    if cls is None:
        _output({"error": "Новый родительский класс не найден: " + str(parent_class)})
    else:
        unreal.BlueprintEditorLibrary.reparent_blueprint(bp, cls)
        _compile_and_save_blueprint(bp)
        _output({"reparented": _normalize_game_path(blueprint_path), "parent": cls.get_name()})
elif act == "duplicate":
    dst = _normalize_game_path(new_path)
    if not new_path or unreal.EditorAssetLibrary.does_asset_exist(dst):
        _output({"error": "Укажи свободный new_path вида /Game/Папка/BP_Копия"})
    else:
        copy = unreal.EditorAssetLibrary.duplicate_asset(_normalize_game_path(blueprint_path), dst)
        if copy:
            unreal.EditorAssetLibrary.save_asset(dst, only_if_is_dirty=False)
        _output({"duplicated_to": dst} if copy else {"error": "UE не смог дублировать ассет"})
elif act == "open":
    unreal.get_editor_subsystem(unreal.AssetEditorSubsystem).open_editor_for_assets([bp])
    _output({"opened": _normalize_game_path(blueprint_path)})
elif act in ("add_interface", "remove_interface", "list_interfaces"):
    data = _pixie_exec({"cmd": "interfaces", "blueprint": blueprint_path,
                        "action": {"add_interface": "add", "remove_interface": "remove"}.get(act, "list"),
                        "interface": interface or ""})
    if data.get("ok") and act != "list_interfaces":
        _compile_and_save_blueprint(bp)
    _pixie_emit(data)
else:
    _output({"error": "action: reparent | duplicate | open | add_interface | remove_interface | list_interfaces | plugin_status | install_plugin"})
'''

# ---------------------------------------------------------------------------
# Host side
# ---------------------------------------------------------------------------


def _run(script: str, _transact: bool = True, **kwargs: Any) -> str:
    """Runs a script in UE and formats the reply (with a higher limit than the general tools).

    _transact=False is for plugin calls: the plugin opens its own undoable transaction
    titled undo_title and does not need an outer wrapper.
    """
    prepared = _prepare_script(_helpers() + "\n" + script, kwargs)
    # Decide by the script itself: the shared helpers contain save_asset, but they are not always called.
    transact = _transact and not _needs_plain_run(script)
    try:
        data = get_bridge().run(prepared, transact=transact)
    except Exception as exc:
        return f"❌ Ошибка UE5: {exc}"
    if not data.get("success", True):
        return format_failure(data, _OUTPUT_LIMIT)

    text = _normalize_ue_output(data.get("output") if data.get("output") is not None else data.get("result", ""))
    if not text:
        return "OK (без вывода)"
    payload_error = _payload_error_from_text(text)
    if payload_error:
        return f"❌ UE5: {payload_error[:_OUTPUT_LIMIT]}"

    prefix = "✅ UE5:\n"
    compile_errors = _compile_errors(text)
    if compile_errors:
        prefix = (
            "⚠️ UE5: изменения применены, но Blueprint НЕ компилируется. Исправь ошибки "
            "(следующим ue_bp_graph_edit) и не сообщай пользователю об успехе, пока их нет:\n"
        )
    if len(text) > _OUTPUT_LIMIT:
        text = text[:_OUTPUT_LIMIT] + "\n… (вывод обрезан — используй offset/limit или node)"
    return prefix + text


def _compile_errors(text: str) -> list[str]:
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            continue
        comp = obj.get("compile") if isinstance(obj, dict) else None
        if isinstance(comp, dict):
            return list(comp.get("errors") or [])
    return []


def _plugin(request: dict[str, Any], save_after: bool = False) -> str:
    title = UNDO_TITLE.get()
    if title and "undo_title" not in request:
        request = {**request, "undo_title": title}
    return _run(PLUGIN_CALL_SCRIPT, _transact=False, request_json=json.dumps(request, ensure_ascii=False),
                save_after=save_after)


def _s(args: dict, key: str, default: str = "") -> str:
    value = args.get(key, default)
    return default if value is None else str(value).strip()


def _flag(args: dict, key: str) -> bool | None:
    if key not in args or args[key] is None or args[key] == "":
        return None
    value = args[key]
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on", "да")


def _json_value(raw: Any) -> Any:
    """Turns a string from the model into a JSON value: '5' -> 5, '[1,2,3]' -> list, 'true' -> True."""
    if not isinstance(raw, str):
        return raw
    text = raw.strip()
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return raw


def _split_top_level(text: str, sep: str = ",") -> list[str]:
    parts, depth, cur = [], 0, []
    for ch in text:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return [p.strip() for p in parts if p.strip()]


def _params(raw: Any) -> list[dict[str, str]] | None:
    """'Damage:float, Target:object:Actor' or JSON [{"name","type"}] -> [{"name","type"}]."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, list):
        return raw
    text = str(raw).strip()
    if text.startswith("["):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
    out = []
    for part in _split_top_level(text):
        name, _, typ = part.partition(":")
        out.append({"name": name.strip(), "type": typ.strip() or "float"})
    return out


def _require_bp(args: dict) -> str | None:
    if not _s(args, "blueprint_path"):
        return "❌ Укажи blueprint_path (/Game/.../BP_Имя). Не знаешь путь — сначала ue_find_assets."
    return None


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_create(args: dict) -> str:
    if not _s(args, "asset_path"):
        return "❌ Укажи asset_path, например /Game/Blueprints/BP_Door."
    return _run(
        CREATE_BLUEPRINT_SCRIPT,
        asset_path=_s(args, "asset_path"),
        parent_class=_s(args, "parent_class", "Actor"),
        open_editor=bool(_flag(args, "open_editor")),
    )


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_describe(args: dict) -> str:
    if err := _require_bp(args):
        return err
    path = _s(args, "blueprint_path")
    result = _plugin({"cmd": "describe", "blueprint": path})
    if PLUGIN_MISSING[:40] in result:
        return _run(DESCRIBE_FALLBACK_SCRIPT, blueprint_path=path)
    return result


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_components(args: dict) -> str:
    if err := _require_bp(args):
        return err
    return _run(
        COMPONENTS_SCRIPT,
        blueprint_path=_s(args, "blueprint_path"),
        action=_s(args, "action", "list").lower(),
        component_name=_s(args, "component_name"),
        component_class=_s(args, "component_class"),
        parent_name=_s(args, "parent"),
        new_name=_s(args, "new_name"),
    )


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_variables(args: dict) -> str:
    if err := _require_bp(args):
        return err
    action = _s(args, "action", "list").lower()
    req: dict[str, Any] = {"cmd": "variables", "blueprint": _s(args, "blueprint_path"), "action": action}
    for key in ("name", "type", "new_name", "category", "tooltip"):
        if _s(args, key):
            req[key] = _s(args, key)
    for key in ("instance_editable", "expose_on_spawn", "read_only", "replicated"):
        flag = _flag(args, key)
        if flag is not None:
            req[key] = flag
    if "default" in args and args["default"] not in (None, ""):
        req["default"] = _json_value(args["default"])
    if action != "list" and not req.get("name"):
        return "❌ Укажи name переменной."
    result = _plugin(req, save_after=action != "list")
    if PLUGIN_MISSING[:40] in result:
        return _run(VARIABLES_FALLBACK_SCRIPT, blueprint_path=req["blueprint"], action=action,
                    name=req.get("name", ""), var_type=req.get("type", ""))
    return result


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_functions(args: dict) -> str:
    if err := _require_bp(args):
        return err
    action = _s(args, "action", "list").lower()
    req: dict[str, Any] = {"cmd": "functions", "blueprint": _s(args, "blueprint_path"), "action": action}
    for key in ("name", "new_name", "param", "type", "direction", "category", "description"):
        if _s(args, key):
            req[key] = _s(args, key)
    for key in ("inputs", "outputs"):
        parsed = _params(args.get(key))
        if parsed:
            req[key] = parsed
    pure = _flag(args, "pure")
    if pure is not None:
        req["pure"] = pure
    if action != "list" and not req.get("name"):
        return "❌ Укажи name функции/диспетчера/графа."
    result = _plugin(req, save_after=action != "list")
    if PLUGIN_MISSING[:40] in result:
        return _run(FUNCTIONS_FALLBACK_SCRIPT, blueprint_path=req["blueprint"], action=action,
                    name=req.get("name", ""), new_name=req.get("new_name", ""))
    return result


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_find_nodes(args: dict) -> str:
    query = _s(args, "query")
    if not query:
        return "❌ Укажи query на английском: 'print string', 'set timer', 'line trace', 'overlap', 'delay'."
    req: dict[str, Any] = {"cmd": "find_nodes", "query": query, "limit": int(args.get("limit") or 15)}
    for src, dst in (("blueprint_path", "blueprint"), ("kind", "kind"), ("target_class", "target_class")):
        if _s(args, src):
            req[dst] = _s(args, src)
    return _plugin(req)


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_graph_read(args: dict) -> str:
    if err := _require_bp(args):
        return err
    req: dict[str, Any] = {
        "cmd": "read_graph",
        "blueprint": _s(args, "blueprint_path"),
        "graph": _s(args, "graph", "EventGraph"),
        "offset": int(args.get("offset") or 0),
        "limit": int(args.get("limit") or 40),
    }
    if _s(args, "node"):
        req["node"] = _s(args, "node")
    return _plugin(req)


_OPS_EXAMPLE = (
    '[{"op":"add_node","ref":"ev","kind":"event","event":"BeginPlay"},'
    '{"op":"add_node","ref":"p","kind":"call_function","function":"KismetSystemLibrary.PrintString","pins":{"InString":"Hello"}},'
    '{"op":"connect","from":"ev.then","to":"p.execute"}]'
)


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_graph_edit(args: dict) -> str:
    if err := _require_bp(args):
        return err
    raw = args.get("ops")
    ops = raw
    if isinstance(raw, str):
        try:
            ops = json.loads(raw)
        except json.JSONDecodeError as exc:
            return f"❌ ops — невалидный JSON ({exc}). Пример: {_OPS_EXAMPLE}"
    if isinstance(ops, dict):
        ops = [ops]
    if not isinstance(ops, list) or not ops:
        return f"❌ ops должен быть JSON-массивом операций. Пример: {_OPS_EXAMPLE}"
    req = {
        "cmd": "edit_graph",
        "blueprint": _s(args, "blueprint_path"),
        "graph": _s(args, "graph", "EventGraph"),
        "ops": ops,
        "atomic": _flag(args, "atomic") is not False,
        "compile": _flag(args, "compile") is not False,
    }
    return _plugin(req, save_after=True)


def _install_plugin() -> str:
    """Voice version of the "Install plugin" button: the project and engine version come from the running UE."""
    import ue_versions

    status_text = _run(PLUGIN_STATUS_SCRIPT)
    try:
        status = json.loads(status_text.split("\n", 1)[1])
    except (IndexError, json.JSONDecodeError):
        return f"❌ Не удалось получить данные проекта из UE: {status_text}"
    if status.get("plugin_installed"):
        return f"✅ PixieBridge уже работает в этом проекте: {json.dumps(status.get('plugin'), ensure_ascii=False)}"
    engine = ue_versions.major_minor(str(status.get("engine_version", "")))
    project = status.get("project_file") or status.get("project_dir") or ""
    ok, code, detail = ue_versions.install_plugin(project, engine)
    if ok:
        return (
            f"✅ PixieBridge скопирован в {detail}. Перезапусти Unreal Editor (сохрани работу!) — после перезапуска "
            "станут доступны логика графов, переменные, функции и диспетчеры."
        )
    if code == "no_package":
        return (
            f"❌ В этой сборке Pixie нет PixieBridge для UE {engine}. Поддерживаемые версии: "
            f"{', '.join(ue_versions.available_versions())}. Скажи пользователю, что для UE {engine} плагин ещё не выпущен."
        )
    if code == "locked":
        return (
            "❌ Файлы плагина заняты запущенным Unreal Editor. Попроси пользователя закрыть редактор и нажать "
            "«Установить плагин» на главном экране Pixie."
        )
    if code == "no_project":
        return f"❌ Не найден .uproject проекта ({project})."
    return f"❌ Не удалось скопировать плагин: {detail}"


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_manage(args: dict) -> str:
    action = _s(args, "action").lower()
    if action == "plugin_status":
        return _run(PLUGIN_STATUS_SCRIPT)
    if action == "install_plugin":
        return _install_plugin()
    if err := _require_bp(args):
        return err
    return _run(
        MANAGE_SCRIPT,
        blueprint_path=_s(args, "blueprint_path"),
        action=action,
        parent_class=_s(args, "parent_class"),
        new_path=_s(args, "new_path"),
        interface=_s(args, "interface"),
    )


HANDLERS: dict[str, Callable[[dict], str]] = {
    "ue_bp_create": ue_bp_create,
    "ue_bp_describe": ue_bp_describe,
    "ue_bp_components": ue_bp_components,
    "ue_bp_variables": ue_bp_variables,
    "ue_bp_functions": ue_bp_functions,
    "ue_bp_find_nodes": ue_bp_find_nodes,
    "ue_bp_graph_read": ue_bp_graph_read,
    "ue_bp_graph_edit": ue_bp_graph_edit,
    "ue_bp_manage": ue_bp_manage,
}


def run_tool(name: str, args: dict | None) -> str:
    handler = HANDLERS.get(name)
    if handler is None:
        return f"Неизвестный инструмент: {name}"
    try:
        return handler(dict(args or {}))
    except Exception as exc:  # a tool must not crash the Gemini session
        return f"❌ {name}: внутренняя ошибка Pixie: {exc}"


# ---------------------------------------------------------------------------
# Tool descriptions for Gemini (enums restrict the model to real actions)
# ---------------------------------------------------------------------------


def build_declarations(types: Any) -> list:
    S = types.Schema

    def string(desc: str = "", enum: list[str] | None = None):
        if enum:
            return S(type="STRING", format="enum", enum=enum, description=desc)
        return S(type="STRING", description=desc)

    def boolean(desc: str = ""):
        return S(type="BOOLEAN", description=desc)

    def integer(desc: str = ""):
        return S(type="INTEGER", description=desc)

    bp = string("Путь Blueprint /Game/.../BP_Имя — только реальный путь из ue_find_assets/ue_list_assets/ue_bp_create")
    F = types.FunctionDeclaration
    return [
        F(
            name="ue_bp_create",
            description="Создать НОВЫЙ Blueprint-ассет. parent_class: Actor, Pawn, Character, PlayerController, GameModeBase, ActorComponent, SceneComponent или путь /Game/... другого BP.",
            parameters=S(type="OBJECT", properties={
                "asset_path": string("/Game/Папка/BP_Имя"),
                "parent_class": string("Родительский класс, по умолчанию Actor"),
                "open_editor": boolean("Открыть в редакторе после создания"),
            }, required=["asset_path"]),
        ),
        F(
            name="ue_bp_describe",
            description="Полная структура Blueprint: родитель, компоненты, переменные (тип, значение), функции (параметры), диспетчеры, графы и id событий, интерфейсы, статус компиляции. Вызывай ПЕРЕД любой правкой BP.",
            parameters=S(type="OBJECT", properties={"blueprint_path": bp}, required=["blueprint_path"]),
        ),
        F(
            name="ue_bp_components",
            description="Компоненты Blueprint (дерево Components). add: component_class + опционально component_name и parent. Свойства компонента меняй через ue_set_blueprint_property.",
            parameters=S(type="OBJECT", properties={
                "blueprint_path": bp,
                "action": string("", ["list", "add", "remove", "rename", "attach"]),
                "component_class": string("Для add: StaticMeshComponent, BoxComponent, PointLightComponent, ..."),
                "component_name": string("Имя нового или существующего компонента"),
                "parent": string("Родительский компонент (add/attach)"),
                "new_name": string("Для rename"),
            }, required=["blueprint_path", "action"]),
        ),
        F(
            name="ue_bp_variables",
            description="Переменные Blueprint. Типы: bool, int, float, string, name, text, vector, rotator, transform, object:<Class>, class:<Class>, struct:<Struct>, enum:<Enum>, array<T>, set<T>, map<K,V>. default — значение по умолчанию (число, true/false, [x,y,z], текст).",
            parameters=S(type="OBJECT", properties={
                "blueprint_path": bp,
                "action": string("update = поменять флаги/категорию/значение", ["list", "add", "remove", "rename", "set_type", "update"]),
                "name": string("Имя переменной"),
                "type": string("Тип (для add/set_type)"),
                "new_name": string("Для rename"),
                "default": string("Значение по умолчанию"),
                "instance_editable": boolean("Видна/редактируема в Details на уровне"),
                "expose_on_spawn": boolean("Пин при Spawn Actor"),
                "read_only": boolean("Blueprint Read Only"),
                "replicated": boolean("Реплицируется по сети"),
                "category": string("Категория в My Blueprint"),
                "tooltip": string("Подсказка"),
            }, required=["blueprint_path", "action"]),
        ),
        F(
            name="ue_bp_functions",
            description="Функции, переопределения, параметры, Event Dispatchers и дополнительные Event Graph. inputs/outputs: 'Damage:float, Target:object:Actor'. override — переопределить функцию родителя с возвращаемым значением (события без результата ставь как event-ноду в ue_bp_graph_edit). Логику внутри функции строй через ue_bp_graph_edit с graph=<имя функции>.",
            parameters=S(type="OBJECT", properties={
                "blueprint_path": bp,
                "action": string("", ["list", "add", "override", "remove", "rename", "add_param", "remove_param", "update",
                                      "add_dispatcher", "remove_dispatcher", "add_event_graph"]),
                "name": string("Имя функции / диспетчера / графа"),
                "new_name": string("Для rename"),
                "inputs": string("Входные параметры (add, add_dispatcher)"),
                "outputs": string("Выходные параметры (add)"),
                "param": string("Имя параметра для add_param/remove_param"),
                "type": string("Тип параметра для add_param"),
                "direction": string("Для add_param", ["input", "output"]),
                "pure": boolean("Pure-функция (без exec-пинов)"),
                "category": string("Категория"),
                "description": string("Описание/tooltip"),
            }, required=["blueprint_path", "action"]),
        ),
        F(
            name="ue_bp_find_nodes",
            description="Поиск РЕАЛЬНЫХ нод движка: функции (с сигнатурой), события родителя, события компонентов, макросы (циклы, DoOnce, Gate), спец-ноды. ОБЯЗАТЕЛЬНО перед добавлением call_function/event/macro — бери значения function/event/macro только отсюда. query — на английском.",
            parameters=S(type="OBJECT", properties={
                "query": string("Напр. 'print string', 'delay', 'set timer by event', 'line trace', 'begin overlap', 'add impulse'"),
                "blueprint_path": string("Для событий и переменных этого BP (рекомендуется)"),
                "kind": string("Фильтр", ["call_function", "event", "component_event", "macro", "override_function"]),
                "target_class": string("Только функции, вызываемые на этом классе, напр. CharacterMovementComponent"),
                "limit": integer("По умолчанию 15"),
            }, required=["query"]),
        ),
        F(
            name="ue_bp_graph_read",
            description="Прочитать граф: ноды (id, заголовок, позиция), пины (имя, направление, тип, значение) и связи. node — показать одну ноду и её соседей. Вызывай перед правкой существующей логики и чтобы объяснить пользователю, что делает Blueprint.",
            parameters=S(type="OBJECT", properties={
                "blueprint_path": bp,
                "graph": string("EventGraph (по умолчанию), имя функции, UserConstructionScript"),
                "node": string("id ноды (8 символов) из прошлого ответа"),
                "offset": integer(""),
                "limit": integer("По умолчанию 40"),
            }, required=["blueprint_path"]),
        ),
        F(
            name="ue_bp_graph_edit",
            description=(
                "Строит/меняет логику графа ОДНИМ атомарным пакетом. ops — JSON-массив операций:\n"
                "add_node {ref, kind, ...}: kind=call_function{function:'Class.Func' из ue_bp_find_nodes} | event{event} | "
                "custom_event{name, params:[{name,type}]} | component_event{component, event} | variable_get/variable_set{variable} | "
                "branch | sequence | cast{class} | macro{macro} | self | make_struct/break_struct{struct} | input_key{key} | "
                "spawn_actor{class} | call_dispatcher/bind_dispatcher{dispatcher} | comment{text, nodes:[refs]}; "
                "опц. pins:{ИмяПина: значение}, pos:[x,y].\n"
                "connect {from:'ref.Pin', to:'ref.Pin'} (exec: then→execute; ветки Branch: then/else), "
                "disconnect {pin} или {from,to}, set_pin {pin:'ref.Pin', value}, remove_node {node}, move_node {node,pos}, set_comment {node,text}.\n"
                "Существующие ноды адресуй по id из ue_bp_graph_read. При ошибке весь пакет откатывается — исправь указанную операцию и пришли пакет заново. "
                "Результат содержит реальные пины новых нод и блок compile."
            ),
            parameters=S(type="OBJECT", properties={
                "blueprint_path": bp,
                "graph": string("EventGraph (по умолчанию) или имя функции"),
                "ops": string("JSON-массив операций, напр. " + _OPS_EXAMPLE),
                "atomic": boolean("По умолчанию true: при ошибке откатывается весь пакет. Не передавай false без просьбы пользователя"),
                "compile": boolean("Компилировать после правки (по умолчанию true)"),
            }, required=["blueprint_path", "ops"]),
        ),
        F(
            name="ue_bp_manage",
            description="Прочее: reparent (сменить родителя), duplicate (new_path), open (открыть в редакторе), интерфейсы, plugin_status (есть ли PixieBridge), install_plugin (скопировать PixieBridge в проект).",
            parameters=S(type="OBJECT", properties={
                "action": string("", ["reparent", "duplicate", "open", "add_interface", "remove_interface",
                                      "list_interfaces", "plugin_status", "install_plugin"]),
                "blueprint_path": bp,
                "parent_class": string("Для reparent"),
                "new_path": string("Для duplicate"),
                "interface": string("Для интерфейсов: имя или путь /Game/.../BPI_Имя"),
            }, required=["action"]),
        ),
    ]


BLUEPRINT_PROMPT = """
🧩 BLUEPRINTS — FULL VOICE EDITING (ue_bp_* tools):
You can create and change Blueprints completely: assets, components, variables, functions, event dispatchers,
interfaces AND the Event Graph logic itself (nodes + wires). Work only through the ue_bp_* tools.
STRICT WORKFLOW — never skip a step, never act from memory:
1. Locate: an existing Blueprint → `ue_find_assets` / `ue_list_assets` (never invent /Game paths). A new one → `ue_bp_create`.
2. Inspect: `ue_bp_describe` before ANY change. It is the only truth about components, variables, functions, graphs and event ids.
3. Structure: `ue_bp_components` (components), `ue_bp_variables`, `ue_bp_functions` (functions, params, overrides, dispatchers),
   `ue_bp_manage` (reparent, interfaces). Component/Class Defaults property values → `ue_set_blueprint_property`.
4. Logic (Event Graph or a function graph):
   a. `ue_bp_find_nodes` for EVERY function / event / macro you plan to place, with blueprint_path set. Copy the exact
      `function` / `event` / `macro` value it returns. A name that did not come from ue_bp_find_nodes, ue_bp_describe or
      ue_bp_graph_read is FORBIDDEN.
   b. `ue_bp_graph_read` when you connect to or change existing nodes (use their 8-char ids and real pin names).
   c. `ue_bp_graph_edit`: put ALL nodes and wires of one logical change into ONE call. Give new nodes a short `ref`
      and wire them as "ref.Pin". Exec flow: "then" → "execute"; Branch outputs: "then" (True) / "else" (False).
      Events that already exist are reused automatically (BeginPlay, Tick...).
   d. The batch is atomic. If it fails, NOTHING was changed (the error says "rolled back"): read the error and the
      real alternatives it lists, fix only that op and resend the whole batch — at most twice, then explain the
      problem to the user. If the error says "ROLLBACK FAILED", call ue_bp_graph_read before doing anything else.
   e. Check the `compile` block of the result. Compile errors = the task is NOT done: fix them or explain honestly.
5. Report to the user in plain words what the Blueprint now does (event → condition → action), never ids or JSON.
6. Before removing components, variables, functions or nodes the user did not name explicitly — ask first.
   Every edit is undoable in the editor with Ctrl+Z; mention it if the user is unhappy with a result.
7. If a tool says the PixieBridge plugin is missing: tell the user once that graph logic, variables and functions need
   the PixieBridge editor plugin, which installs with the "Install plugin" button on the Pixie home screen
   (or offer `ue_bp_manage` action=install_plugin); either way the editor must be restarted afterwards,
   and meanwhile do only what works without it (create BP, components, properties). NEVER try to build nodes with
   `execute_unreal_python` — the stock Python API cannot create graph nodes.
Example — "print Hello when the game starts" in BP_Door:
  ue_bp_find_nodes(query="print string", blueprint_path=...) → KismetSystemLibrary.PrintString
  ue_bp_graph_edit(ops=[{"op":"add_node","ref":"ev","kind":"event","event":"ReceiveBeginPlay"},
    {"op":"add_node","ref":"p","kind":"call_function","function":"KismetSystemLibrary.PrintString","pins":{"InString":"Hello"}},
    {"op":"connect","from":"ev.then","to":"p.execute"}])
"""
