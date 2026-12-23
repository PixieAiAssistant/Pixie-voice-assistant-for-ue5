"""Voice editing of materials: the material node graph and Material Instances.

Same principle as for Blueprints (ue_blueprint_tools.py):
* only real names: node class, input, output, property and material output are checked against the live
  engine BEFORE any change; on error the real options are returned;
* an edit is one atomic batch of ops: the whole batch is checked first, then applied; if something
  breaks midway, the created nodes are deleted and the editor transaction rolls back the rest;
* the whole batch is one undoable edit ("Pixie #N: …", undo by voice/button/Ctrl+Z).
Materials do not need the PixieBridge plugin: everything is done by the standard MaterialEditingLibrary (UE 5.x).
"""

from __future__ import annotations

import json
from typing import Any, Callable

import licensing
from ue_blueprint_tools import _json_value, _run, _s

_HELPERS = r'''
MEL = unreal.MaterialEditingLibrary

_MAT_OUTPUTS = {
    "basecolor": "MP_BASE_COLOR", "metallic": "MP_METALLIC", "specular": "MP_SPECULAR",
    "roughness": "MP_ROUGHNESS", "anisotropy": "MP_ANISOTROPY", "emissive": "MP_EMISSIVE_COLOR",
    "emissivecolor": "MP_EMISSIVE_COLOR", "opacity": "MP_OPACITY", "opacitymask": "MP_OPACITY_MASK",
    "normal": "MP_NORMAL", "tangent": "MP_TANGENT", "worldpositionoffset": "MP_WORLD_POSITION_OFFSET",
    "subsurfacecolor": "MP_SUBSURFACE_COLOR", "ambientocclusion": "MP_AMBIENT_OCCLUSION",
    "refraction": "MP_REFRACTION", "materialattributes": "MP_MATERIAL_ATTRIBUTES",
}
_MAT_OUTPUT_NAMES = ["BaseColor", "Metallic", "Specular", "Roughness", "Anisotropy", "EmissiveColor", "Opacity",
                     "OpacityMask", "Normal", "Tangent", "WorldPositionOffset", "SubsurfaceColor",
                     "AmbientOcclusion", "Refraction", "MaterialAttributes"]


def _mnorm(text):
    return re.sub(r"[\s_\-.]", "", str(text or "")).lower()


def _close(name, pool, n=8):
    import difflib
    low = _mnorm(name)
    hits = [p for p in pool if low and (low in _mnorm(p) or _mnorm(p) in low)]
    hits.sort(key=lambda p: (abs(len(p) - len(name)), p))
    for p in difflib.get_close_matches(name, pool, n=n, cutoff=0.55):
        if p not in hits:
            hits.insert(0, p)
    return hits[:n]


def _expr_classes():
    out = {}
    for name in dir(unreal):
        if name.startswith("MaterialExpression") and len(name) > len("MaterialExpression"):
            obj = getattr(unreal, name, None)
            if isinstance(obj, type):
                out[name[len("MaterialExpression"):]] = obj
    return out


def _expr_class(kind):
    classes = _expr_classes()
    key = str(kind or "").strip()
    if key.startswith("MaterialExpression"):
        key = key[len("MaterialExpression"):]
    for short, cls in classes.items():
        if _mnorm(short) == _mnorm(key):
            return short, cls, None
    return None, None, _close(key, list(classes))


def _load_material(path):
    p = _normalize_game_path(path)
    if not unreal.EditorAssetLibrary.does_asset_exist(p):
        return None
    return unreal.EditorAssetLibrary.load_asset(p)


def _node_id(expr):
    name = expr.get_name()
    return name[len("MaterialExpression"):] if name.startswith("MaterialExpression") else name


def _editor_props(cls):
    """Names of a node's editable properties from the class documentation (lines ``name`` (type))."""
    doc = getattr(cls, "__doc__", "") or ""
    return sorted(set(re.findall(r"- ``([a-z0-9_]+)`` \(", doc)))


def _plain(value):
    if isinstance(value, (bool, int, float, str)) or value is None:
        return value
    for attrs in (("r", "g", "b", "a"), ("x", "y", "z", "w"), ("x", "y", "z"), ("x", "y")):
        if all(hasattr(value, a) for a in attrs):
            try:
                return [round(float(getattr(value, a)), 4) for a in attrs]
            except Exception:
                break
    if isinstance(value, unreal.Object):
        return value.get_path_name()
    if isinstance(value, unreal.Name) or isinstance(value, unreal.Text):
        return str(value)
    return str(value)


_INTERESTING = ("parameter_name", "default_value", "r", "constant", "const_a", "const_b", "texture",
                "group", "desc", "coordinate_index", "u_tiling", "v_tiling", "sampler_type", "code",
                "input_name", "output_type", "function")


def _expr_info(material, expr):
    info = {"id": _node_id(expr), "kind": expr.get_class().get_name().replace("MaterialExpression", "")}
    try:
        info["pos"] = list(MEL.get_material_expression_node_position(expr))
    except Exception:
        pass
    props = {}
    for prop in _INTERESTING:
        try:
            props[prop] = _plain(expr.get_editor_property(prop))
        except Exception:
            pass
    if props:
        info["props"] = props
    try:
        names = _mel_input_names(material, expr)
        if names is not None:
            sources = MEL.get_inputs_for_material_expression(material, expr)
            inputs = []
            for i, name in enumerate(names):
                src = sources[i] if i < len(sources) else None
                row = {"name": name}
                if src is not None:
                    out_name = ""
                    try:
                        out_name = str(MEL.get_input_node_output_name_for_material_expression(expr, src) or "")
                    except Exception:
                        pass
                    row["from"] = _node_id(src) + ("." + out_name if out_name else "")
                inputs.append(row)
            info["inputs"] = inputs
    except Exception:
        pass
    try:
        outs = _mel_output_names(expr)
        if outs and outs != [""]:
            info["outputs"] = outs
    except Exception:
        pass
    return info


def _mi_params(mi, with_values=True):
    """Material Instance parameters: {name: {type, value}}. Explicit calls per type: iterating over engine functions
    in a dict while suppressing exceptions crashed the 5.8 editor during garbage collection."""
    out = {}
    for name in MEL.get_scalar_parameter_names(mi):
        value = round(float(MEL.get_material_instance_scalar_parameter_value(mi, name)), 4) if with_values else None
        out[str(name)] = {"type": "scalar", "value": value}
    for name in MEL.get_vector_parameter_names(mi):
        value = None
        if with_values:
            c = MEL.get_material_instance_vector_parameter_value(mi, name)
            value = [round(c.r, 4), round(c.g, 4), round(c.b, 4), round(c.a, 4)]
        out[str(name)] = {"type": "vector", "value": value}
    for name in MEL.get_texture_parameter_names(mi):
        value = None
        if with_values:
            tex = MEL.get_material_instance_texture_parameter_value(mi, name)
            value = tex.get_path_name().split(".")[0] if tex else None
        out[str(name)] = {"type": "texture", "value": value}
    for name in MEL.get_static_switch_parameter_names(mi):
        value = bool(MEL.get_material_instance_static_switch_parameter_value(mi, name)) if with_values else None
        out[str(name)] = {"type": "switch", "value": value}
    return out


def _mel_expressions(material):
    """Every expression node of a material. UE 5.8+ has MaterialEditingLibrary.get_material_expressions; UE 5.7
    does not (AttributeError: type object 'MaterialEditingLibrary' has no attribute 'get_material_expressions'),
    so walk the graph from the material outputs through the input connections instead."""
    fn = getattr(MEL, "get_material_expressions", None)
    if fn is not None:
        try:
            return list(fn(material))
        except Exception:
            pass
    nodes, seen, stack = [], set(), []
    for attr in _MAT_OUTPUTS.values():
        prop = getattr(unreal.MaterialProperty, attr, None)
        if prop is None:
            continue
        try:
            node = MEL.get_material_property_input_node(material, prop)
        except Exception:
            node = None
        if node is not None:
            stack.append(node)
    while stack:
        expr = stack.pop()
        try:
            key = expr.get_path_name()
        except Exception:
            key = expr.get_name()
        if key in seen:
            continue
        seen.add(key)
        nodes.append(expr)
        try:
            sources = MEL.get_inputs_for_material_expression(material, expr)
        except Exception:
            sources = []
        for src in (sources or []):
            if src is not None:
                stack.append(src)
    _add_unwired_expressions(material, nodes, seen)
    return nodes


_COMMON_EXPR = ("VectorParameter", "ScalarParameter", "Constant", "Constant3Vector", "Constant4Vector",
                "Constant2Vector", "TextureSampleParameter2D", "TextureSample", "TextureCoordinate", "Multiply",
                "Add", "Subtract", "Divide", "LinearInterpolate", "OneMinus", "Power", "Fresnel", "Time", "Panner",
                "ComponentMask", "AppendVector", "StaticSwitchParameter", "Clamp", "Saturate", "Desaturation")


def _add_unwired_expressions(material, nodes, seen):
    """The walk from the outputs cannot see a node that is not wired to an output yet (a parameter created in one
    ue_material_edit call and connected in the next one was 'unknown node', and the read under-counted, so the model
    created duplicates it could never remove). Expressions are sub-objects of the material named
    MaterialExpression<Class>_<N>: find them by name until the engine's own node count is reached."""
    try:
        total = int(MEL.get_num_material_expressions(material))
    except Exception:
        return
    if total <= len(nodes):
        return
    classes = list(_COMMON_EXPR) + sorted(c for c in _expr_classes() if c not in _COMMON_EXPR)
    for short in classes:
        misses, index = 0, 0
        while misses < 3 and index < 200:
            obj = unreal.find_object(material, "MaterialExpression%s_%d" % (short, index))
            index += 1
            if obj is None:
                misses += 1
                continue
            misses = 0
            try:
                key = obj.get_path_name()
            except Exception:
                key = obj.get_name()
            if key not in seen and isinstance(obj, unreal.MaterialExpression):
                seen.add(key)
                nodes.append(obj)
        if len(nodes) >= total:
            return


def _mel_output_names(expr):
    """Output pin names of a node. UE 5.7 has no get_material_expression_output_names -> the default output ''."""
    fn = getattr(MEL, "get_material_expression_output_names", None)
    if fn is None:
        return [""]
    try:
        return [str(n) for n in fn(expr)]
    except Exception:
        return [""]


def _mel_input_names(material, expr):
    """Input pin names of a node. UE 5.3+ has get_material_expression_input_names; 5.0-5.2 do not, so ask
    PixieBridge (C++ UMaterialExpression::GetInputName) when the plugin is loaded. None = no way to list them."""
    fn = getattr(MEL, "get_material_expression_input_names", None)
    if fn is not None:
        try:
            return [str(n) for n in fn(expr)]
        except Exception:
            pass
    try:
        if _pixie_lib() is not None:
            data = _pixie_exec({"cmd": "materialexpr", "material": material.get_path_name(),
                                "expression": expr.get_path_name(), "name": expr.get_name()})
            if data.get("ok") and "inputs" in data:
                return [str(n) for n in data.get("inputs", [])]
    except Exception:
        pass
    return None


def _mel_can_disconnect():
    """disconnect_material_property / disconnect_material_expressions exist only from UE 5.8 on."""
    return hasattr(MEL, "disconnect_material_property") and hasattr(MEL, "disconnect_material_expressions")


def _mel_engine_mm():
    """The running engine's major.minor (e.g. '5.6') for user-facing messages — never a hardcoded version."""
    try:
        text = str(unreal.SystemLibrary.get_engine_version() or "")
        parts = text.split("-")[0].split(".")
        return ".".join(p for p in parts[:2] if p)
    except Exception:
        return ""


def _material_outputs(material):
    out = {}
    for name in _MAT_OUTPUT_NAMES:
        prop = getattr(unreal.MaterialProperty, _MAT_OUTPUTS[_mnorm(name)], None)
        if prop is None:
            continue
        try:
            node = MEL.get_material_property_input_node(material, prop)
        except Exception:
            node = None
        if node is not None:
            pin = ""
            try:
                pin = str(MEL.get_material_property_input_node_output_name(material, prop) or "")
            except Exception:
                pass
            out[name] = _node_id(node) + ("." + pin if pin else "")
    return out


_BLEND = {"opaque": "BLEND_OPAQUE", "masked": "BLEND_MASKED", "translucent": "BLEND_TRANSLUCENT",
          "transparent": "BLEND_TRANSLUCENT", "additive": "BLEND_ADDITIVE", "modulate": "BLEND_MODULATE"}
_SHADING = {"default_lit": "MSM_DEFAULT_LIT", "defaultlit": "MSM_DEFAULT_LIT", "lit": "MSM_DEFAULT_LIT",
            "unlit": "MSM_UNLIT", "subsurface": "MSM_SUBSURFACE", "clear_coat": "MSM_CLEAR_COAT",
            "clearcoat": "MSM_CLEAR_COAT", "thin_translucent": "MSM_THIN_TRANSLUCENT",
            "two_sided_foliage": "MSM_TWO_SIDED_FOLIAGE", "foliage": "MSM_TWO_SIDED_FOLIAGE"}
_SETTING_KEYS = ("blend_mode", "shading_model", "two_sided", "opacity_mask_clip_value")


def _material_setting(key, raw):
    # (editor property, value) for op=set_material; raises ValueError with the real choices.
    if key == "blend_mode":
        name = _BLEND.get(str(raw).strip().lower().replace(" ", "_"))
        enum = getattr(unreal, "BlendMode", None)
        if name is None or enum is None or not hasattr(enum, name):
            raise ValueError("blend_mode must be one of: opaque, masked, translucent, additive, modulate")
        return "blend_mode", getattr(enum, name)
    if key == "shading_model":
        name = _SHADING.get(str(raw).strip().lower().replace(" ", "_"))
        enum = getattr(unreal, "MaterialShadingModel", None)
        if name is None or enum is None or not hasattr(enum, name):
            raise ValueError("shading_model must be one of: default_lit, unlit, subsurface, clear_coat, "
                             "thin_translucent, two_sided_foliage")
        return "shading_model", getattr(enum, name)
    if key == "two_sided":
        return "two_sided", raw if isinstance(raw, bool) else str(raw).strip().lower() in ("1", "true", "yes", "on")
    if key == "opacity_mask_clip_value":
        return "opacity_mask_clip_value", float(raw)
    raise ValueError("set_material accepts only: " + ", ".join(_SETTING_KEYS))


def _material_settings(material):
    out = {}
    for key in _SETTING_KEYS:
        try:
            val = material.get_editor_property(key)
        except Exception:
            continue
        if isinstance(val, (bool, float)):
            out[key] = round(val, 4) if isinstance(val, float) else val
        else:
            name = str(getattr(val, "name", "") or val).split(".")[-1].split(":")[0].strip("<> ").lower()
            out[key] = name.replace("blend_", "").replace("msm_", "")
    return out



def _convert(current, raw):
    """Value from the model -> the type of the current property (color, vector, asset, number, name)."""
    if isinstance(raw, str) and raw.startswith("/"):
        asset = unreal.EditorAssetLibrary.load_asset(_normalize_game_path(raw))
        if asset is None:
            raise ValueError("asset not found: " + raw)
        return asset
    if isinstance(current, unreal.LinearColor) and isinstance(raw, (list, tuple)):
        vals = [float(v) for v in raw] + [1.0] * (4 - len(raw))
        return unreal.LinearColor(*vals[:4])
    if isinstance(current, unreal.Vector) and isinstance(raw, (list, tuple)):
        return unreal.Vector(*[float(v) for v in raw][:3])
    if isinstance(current, bool):
        return bool(raw) if not isinstance(raw, str) else raw.strip().lower() in ("1", "true", "yes", "on")
    if isinstance(current, float):
        return float(raw)
    if isinstance(current, int) and not isinstance(current, bool):
        return int(raw)
    if isinstance(current, unreal.Name):
        return unreal.Name(str(raw))
    if isinstance(current, (unreal.EnumBase,)) and isinstance(raw, str):
        member = getattr(type(current), raw.upper(), None)
        if member is None:
            raise ValueError("enum value %s not found. Real: %s" % (raw, ", ".join(
                n for n in dir(type(current)) if n.isupper())))
        return member
    return raw


def _set_props(expr, props):
    cls = type(expr)
    for name, raw in (props or {}).items():
        try:
            current = expr.get_editor_property(name)
        except Exception:
            raise ValueError("node %s has no property '%s'. Real properties: %s"
                             % (_node_id(expr), name, ", ".join(_close(name, _editor_props(cls)) or _editor_props(cls)[:25])))
        expr.set_editor_property(name, _convert(current, raw))
'''

READ_SCRIPT = r'''
material = _load_material(material_path)
if material is None:
    _output({"error": "Material not found: " + _normalize_game_path(material_path) + " (find the path with ue_find_assets class_filter=Material)"})
elif isinstance(material, unreal.MaterialInstance):
    params = _mi_params(material)
    parent = material.get_editor_property("parent")
    _output({"instance": material.get_path_name().split(".")[0], "parent": parent.get_path_name().split(".")[0] if parent else None,
             "parameters": params})
else:
    exprs = _mel_expressions(material)
    nodes = [_expr_info(material, e) for e in exprs]
    _output({"material": material.get_path_name().split(".")[0], "node_count": len(nodes),
             "outputs": _material_outputs(material), "settings": _material_settings(material), "nodes": nodes[int(offset):int(offset) + int(limit)]})
'''

FIND_SCRIPT = r'''
classes = _expr_classes()
q = _mnorm(query)
words = [_mnorm(w) for w in str(query or "").split() if w.strip()]
rows = []
for short, cls in classes.items():
    n = _mnorm(short)
    if all(w in n for w in words) or (q and q in n):
        rows.append((0 if n == q else 1, len(short), short, cls))
rows.sort()
out = []
for _, _, short, cls in rows[:int(limit)]:
    item = {"kind": short, "properties": _editor_props(cls)[:12]}
    doc = " ".join((cls.__doc__ or "").split())[:140]
    if doc:
        item["doc"] = doc
    out.append(item)
if not out:
    _output({"error": "No material nodes for '%s'. Similar: %s" % (query, ", ".join(_close(query, list(classes))))})
else:
    _output({"nodes": out, "material_outputs": _MAT_OUTPUT_NAMES,
             "note": "inputs of a node are listed by ue_material_read after it is created"})
'''

CREATE_SCRIPT = r'''
path = _normalize_game_path(asset_path)
if unreal.EditorAssetLibrary.does_asset_exist(path):
    _output({"error": "Asset already exists: " + path})
elif "/" not in path.strip("/"):
    _output({"error": "Give a path like /Game/Materials/M_Name"})
else:
    folder, name = path.rsplit("/", 1)
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    if parent_path:
        parent = _load_material(parent_path)
        if parent is None or not isinstance(parent, unreal.MaterialInterface):
            _output({"error": "Parent material not found: " + str(parent_path)})
        else:
            factory = unreal.MaterialInstanceConstantFactoryNew()
            mi = tools.create_asset(name, folder, unreal.MaterialInstanceConstant, factory)
            MEL.set_material_instance_parent(mi, parent)
            MEL.update_material_instance(mi)
            unreal.EditorAssetLibrary.save_asset(path, only_if_is_dirty=False)
            _output({"created_instance": path, "parent": parent.get_path_name().split(".")[0]})
    else:
        m = tools.create_asset(name, folder, unreal.Material, unreal.MaterialFactoryNew())
        unreal.EditorAssetLibrary.save_asset(path, only_if_is_dirty=False)
        _output({"created_material": path, "hint": "a new material is EMPTY (0 nodes): add its nodes with ue_material_edit "
                                                     "ops (one compact JSON array with double quotes) before calling it a "
                                                     "coloured material"})
'''

EDIT_SCRIPT = r'''
material = _load_material(material_path)
ops = json.loads(ops_json)
if material is None:
    _output({"error": "Material not found: " + _normalize_game_path(material_path)})
elif isinstance(material, unreal.MaterialInstance):
    # Instance: parameters only.
    errors, done = [], []
    names = {n: p["type"] for n, p in _mi_params(material, with_values=False).items()}
    params = {}
    for op in ops:
        if op.get("op") != "set_param":
            errors.append("Material Instance accepts only op=set_param {name, value}")
        else:
            params[str(op.get("name"))] = op.get("value")
    for name, value in params.items():
        if name not in names:
            errors.append("parameter '%s' not found. Real parameters: %s" % (name, ", ".join(names) or "(none: add parameter nodes to the parent material)"))
            continue
        # Every value is turned into its type before anything is written: a wrong one used to stop half-way, a
        # missing texture emptied the parameter, and "false" switched a switch on.
        kind = names[name]
        try:
            if kind == "scalar":
                params[name] = float(value)
            elif kind == "vector":
                value = _parse_value(value) if isinstance(value, str) else value
                vals = [float(v) for v in value]
                if len(vals) not in (3, 4):
                    raise ValueError("give [r, g, b] or [r, g, b, a]")
                params[name] = unreal.LinearColor(*(vals + [1.0])[:4])
            elif kind == "texture":
                params[name] = unreal.EditorAssetLibrary.load_asset(_normalize_game_path(value))
                if not isinstance(params[name], unreal.Texture):
                    raise ValueError("texture not found: %s" % value)
            else:
                params[name] = value if isinstance(value, bool) else str(value).strip().lower() in ("1", "true", "yes", "on")
        except Exception as exc:
            errors.append("parameter '%s' (%s): %s" % (name, kind, exc))
    if errors:
        _output({"error": "Nothing changed: " + " | ".join(errors)})
    else:
        material.modify()   # without this the edit does not get into the undo history
        for name, value in params.items():
            kind = names[name]
            if kind == "scalar":
                MEL.set_material_instance_scalar_parameter_value(material, name, value)
            elif kind == "vector":
                MEL.set_material_instance_vector_parameter_value(material, name, value)
            elif kind == "texture":
                MEL.set_material_instance_texture_parameter_value(material, name, value)
            else:
                MEL.set_material_instance_static_switch_parameter_value(material, name, value)
            done.append(name)
        MEL.update_material_instance(material)
        saved = unreal.EditorAssetLibrary.save_asset(material.get_path_name().split(".")[0], only_if_is_dirty=False)
        _output({"instance": material.get_path_name().split(".")[0], "set": done, "saved": bool(saved)})
else:
    existing = {_node_id(e): e for e in _mel_expressions(material)}
    refs = {}
    plan_errors = []

    # ---- 1. check the whole batch before any change ----
    def node_ref(text):
        text = str(text or "").strip()
        base = text.split(".", 1)[0]
        return base, (text.split(".", 1)[1] if "." in text else "")

    planned = set(existing)
    for i, op in enumerate(ops):
        kind = op.get("op")
        if kind == "add_node":
            short, cls, hints = _expr_class(op.get("kind"))
            if cls is None:
                plan_errors.append("op %d: no material node '%s'. Real: %s" % (i, op.get("kind"), ", ".join(hints)))
            else:
                op["_cls"] = cls
                ref = str(op.get("ref") or short)
                planned.add(ref)
                for prop in (op.get("props") or {}):
                    real = _editor_props(cls)
                    if real and prop not in real:
                        plan_errors.append("op %d: %s has no property '%s'. Real: %s" % (i, short, prop, ", ".join(_close(prop, real) or real[:20])))
        elif kind == "set_material":
            # Blend mode / shading model / two sided are MATERIAL settings, not nodes: «как стекло» needs
            # blend_mode=translucent, and Opacity on an Opaque material silently did nothing (UE 5.5 run C2.2).
            settings = op.get("props") if isinstance(op.get("props"), dict) else {
                k: v for k, v in op.items() if k in _SETTING_KEYS}
            if not settings:
                plan_errors.append("op %d: set_material needs props {%s}" % (i, ", ".join(_SETTING_KEYS)))
            for key, raw in settings.items():
                try:
                    _material_setting(str(key).strip().lower(), raw)
                except (ValueError, TypeError) as exc:
                    plan_errors.append("op %d: %s" % (i, exc))
            op["_settings"] = settings
        elif kind in ("connect", "disconnect", "set_props", "remove_node", "move_node"):
            if kind == "disconnect" and not _mel_can_disconnect():
                plan_errors.append("op %d: this UE version (%s) cannot disconnect material links from Python — "
                                   "remove the node (remove_node) or connect that input to another node instead"
                                   % (i, _mel_engine_mm() or "with no 5.8 material API"))
                continue
            for key in ("from", "to", "node"):
                if key in op:
                    base, _ = node_ref(op[key])
                    if key == "to" and base.lower() == "material":
                        continue
                    if base not in planned:
                        plan_errors.append("op %d: unknown node '%s' (existing ids: %s)" % (i, base, ", ".join(sorted(planned)[:30])))
            to = str(op.get("to", ""))
            if to.lower().startswith("material."):
                if _mnorm(to.split(".", 1)[1]) not in _MAT_OUTPUTS:
                    plan_errors.append("op %d: material has no output '%s'. Real: %s" % (i, to.split(".", 1)[1], ", ".join(_MAT_OUTPUT_NAMES)))
        else:
            plan_errors.append("op %d: unknown op '%s' (add_node, connect, disconnect, set_props, remove_node, move_node, "
                               "set_material)" % (i, kind))
    if plan_errors:
        _output({"error": "Nothing changed: " + " | ".join(plan_errors[:8])})
    else:
        # ---- 2. apply ----
        created = []
        applied = 0
        # Without modify() new nodes and wires do not get into the undo history (verified on 5.8).
        material.modify()
        try:
            material.get_editor_property("editor_only_data").modify()
        except Exception:
            pass
        try:
            def get(text):
                base, pin = node_ref(text)
                return (refs.get(base) or existing.get(base)), pin
            x0 = -400 - 260 * (len(existing) // 6)
            for i, op in enumerate(ops):
                kind = op.get("op")
                if kind == "add_node":
                    pos = op.get("pos") or [x0 - 260 * (len(created) % 3), 220 * (len(created) // 3)]
                    expr = MEL.create_material_expression(material, op["_cls"], int(pos[0]), int(pos[1]))
                    if expr is None:
                        raise ValueError("op %d: UE refused to create %s" % (i, op.get("kind")))
                    created.append(expr)
                    refs[str(op.get("ref") or _node_id(expr))] = expr
                    _set_props(expr, op.get("props"))
                elif kind == "connect":
                    src, out_pin = get(op["from"])
                    to = str(op["to"])
                    outs = _mel_output_names(src)
                    if out_pin and out_pin not in outs:
                        # «ScalarParameter.Scalar», «Constant.Value»: a node with ONE output takes any name for it;
                        # otherwise match the name ignoring case/spaces (UE 5.9 run C2.4: 'Scalar' failed the batch).
                        same = [o for o in outs if _mnorm(o) == _mnorm(out_pin)]
                        if same:
                            out_pin = same[0]
                        elif len(outs) == 1:
                            out_pin = outs[0]
                    if out_pin and out_pin not in outs:
                        raise ValueError("op %d: node %s has no output '%s'. Real outputs: %s" % (i, _node_id(src), out_pin, ", ".join(o or "(default)" for o in outs)))
                    if to.lower().startswith("material."):
                        prop = getattr(unreal.MaterialProperty, _MAT_OUTPUTS[_mnorm(to.split(".", 1)[1])])
                        if not MEL.connect_material_property(src, out_pin, prop):
                            raise ValueError("op %d: could not connect %s to %s" % (i, op["from"], to))
                    else:
                        dst, in_pin = get(to)
                        ins = _mel_input_names(material, dst)
                        if ins is None:
                            # No way to list input names (UE < 5.3 without the plugin): let UE try the given name.
                            ins = [in_pin]
                        match = [n for n in ins if _mnorm(n) == _mnorm(in_pin)]
                        if not match:
                            raise ValueError("op %d: node %s has no input '%s'. Real inputs: %s" % (i, _node_id(dst), in_pin, ", ".join(ins) or "(none)"))
                        if not MEL.connect_material_expressions(src, out_pin, dst, match[0]):
                            raise ValueError("op %d: UE refused to connect %s -> %s" % (i, op["from"], to))
                elif kind == "disconnect":
                    to = str(op["to"])
                    if to.lower().startswith("material."):
                        prop = getattr(unreal.MaterialProperty, _MAT_OUTPUTS[_mnorm(to.split(".", 1)[1])])
                        MEL.disconnect_material_property(material, prop)
                    else:
                        dst, in_pin = get(to)
                        src, out_pin = get(op["from"]) if op.get("from") else (None, "")
                        if src is None:
                            raise ValueError("op %d: disconnect needs from and to" % i)
                        MEL.disconnect_material_expressions(src, out_pin, dst, in_pin)
                elif kind == "set_props":
                    expr, _ = get(op["node"])
                    _set_props(expr, op.get("props"))
                elif kind == "set_material":
                    for key, raw in op["_settings"].items():
                        prop, value = _material_setting(str(key).strip().lower(), raw)
                        material.set_editor_property(prop, value)
                        if material.get_editor_property(prop) != value:
                            raise ValueError("op %d: Unreal kept %s = %s" % (i, prop, material.get_editor_property(prop)))
                elif kind == "move_node":
                    expr, _ = get(op["node"])
                    pos = op.get("pos") or [0, 0]
                    expr.set_editor_property("material_expression_editor_x", int(pos[0]))
                    expr.set_editor_property("material_expression_editor_y", int(pos[1]))
                elif kind == "remove_node":
                    expr, _ = get(op["node"])
                    MEL.delete_material_expression(material, expr)
                applied += 1
        except Exception as exc:
            for expr in created:
                try:
                    MEL.delete_material_expression(material, expr)
                except Exception:
                    pass
            raise RuntimeError("material edit failed, rolled back: %s" % exc)
        MEL.recompile_material(material)
        try:
            MEL.refresh_material_editor(material)
        except Exception:
            pass
        saved = unreal.EditorAssetLibrary.save_asset(material.get_path_name().split(".")[0], only_if_is_dirty=False)
        _res = {"material": material.get_path_name().split(".")[0], "applied": applied,
                "new_nodes": {ref: _expr_info(material, e) for ref, e in refs.items()},
                "outputs": _material_outputs(material), "settings": _material_settings(material), "saved": bool(saved)}
        _blend = _res["settings"].get("blend_mode", "")
        if "Opacity" in _res["outputs"] and str(_blend) == "opaque":
            _res["warning"] = ("Opacity is wired but the material is Opaque, so it has NO effect: add "
                               "{\"op\":\"set_material\",\"props\":{\"blend_mode\":\"translucent\"}} for see-through "
                               "(glass, ice, water) or masked for cut-out holes.")
        _output(_res)
'''


ASSIGN_SCRIPT = r'''
material = _load_material(material_path)
if material is None:
    _output({"error": "Material not found: " + _normalize_game_path(material_path) + " (find it with ue_find_assets class_filter=Material)"})
elif not isinstance(material, unreal.MaterialInterface):
    _output({"error": "Not a material: " + _normalize_game_path(material_path) + " (" + material.get_class().get_name() + ")"})
else:
    def _slot_indices(comp, wanted):
        names = []
        try:
            for n in comp.get_material_slot_names():
                names.append(str(n))
        except Exception:
            names = []
        num = 0
        try:
            num = int(comp.get_num_materials())
        except Exception:
            num = 0
        if num <= 0 and names:
            num = len(names)
        wanted = str(wanted or "").strip()
        if not wanted:
            return list(range(num)) if num > 0 else [0]
        try:
            return [int(wanted)]
        except ValueError:
            pass
        low = wanted.lower()
        for i, n in enumerate(names):
            if n.lower() == low or low in n.lower():
                return [i]
        return None

    def _assign(comp):
        slots = _slot_indices(comp, slot)
        if slots is None:
            avail = []
            try:
                avail = [str(n) for n in comp.get_material_slot_names()]
            except Exception:
                pass
            raise ValueError("no material slot '%s'. Slots: %s" % (slot, ", ".join(avail) or "(use an index like 0)"))
        done = []
        for i in slots:
            comp.set_material(int(i), material)
            got = None
            try:
                got = comp.get_material(int(i))
            except Exception:
                got = None
            done.append({"slot": int(i), "material": got.get_name() if got is not None else None})
        if done and all(d["material"] is None for d in done):
            raise ValueError("UE did not keep the material on %s (slot(s) %s)" % (
                comp.get_name(), ", ".join(str(d["slot"]) for d in done)))
        return done

    _target = (target or "").strip()
    if not _target:
        _output({"error": "Give target: an actor name/label in the level or a Blueprint path /Game/.../BP_Name"})
    elif _target.startswith("/Game") or _target.startswith("Game/"):
        bp = _load_blueprint(_target)
        if not bp:
            _output({"error": "Blueprint not found: " + _normalize_game_path(_target) + " (find the path with ue_find_assets class_filter=Blueprint)"})
        else:
            cdo = _get_blueprint_cdo(bp)
            comp, display = (None, None)
            if cdo is not None:
                if (component_name or "").strip():
                    comp, display = _find_component(cdo, component_name)
                if comp is None:
                    for cls in (unreal.SkeletalMeshComponent, unreal.StaticMeshComponent):
                        try:
                            comps = list(cdo.get_components_by_class(cls))
                        except Exception:
                            comps = []
                        if comps:
                            comp, display = comps[0], comps[0].get_name()
                            break
            if comp is None:
                _output({"error": "No mesh component found in %s%s. Add one with ue_bp_components or pass component_name." % (
                    bp.get_name(), (" matching '%s'" % component_name) if (component_name or "").strip() else "")})
            elif not isinstance(comp, unreal.MeshComponent):
                _output({"error": "Component %s is %s, not a mesh component" % (display or comp.get_name(), comp.get_class().get_name())})
            else:
                try:
                    comp.modify()
                    slots = _assign(comp)
                    _compile_and_save_blueprint(bp)
                    _output({"blueprint": _normalize_game_path(_target), "component": display or comp.get_name(),
                             "material": material.get_name(), "slots": slots, "saved": True})
                except Exception as exc:
                    _output({"error": str(exc)})
'''
ASSIGN_SCRIPT += r'''
    else:
        _amb = _pixie_ambiguous(_target)
        if _pixie_is_selection_word(_target):
            _sel = list(_eas().get_selected_level_actors())
            actor = _sel[0] if _sel else None
        else:
            actor = None if _amb else _find_actor(_target)
        if _amb:
            _output(_pixie_ambiguous_error(_target, _amb))
        elif actor is None:
            _output(_pixie_not_found(_target))
        else:
            comp, display = (None, None)
            if (component_name or "").strip():
                comp, display = _find_component(actor, component_name)
            if comp is None:
                best = None
                try:
                    comps = list(actor.get_components_by_class(unreal.MeshComponent))
                except Exception:
                    comps = []
                for c in comps:
                    try:
                        has = False
                        if isinstance(c, unreal.SkeletalMeshComponent):
                            has = _pixie_skel_mesh(c) is not None
                        elif isinstance(c, unreal.StaticMeshComponent):
                            has = c.get_editor_property("static_mesh") is not None
                        if has:
                            best = c
                            break
                        if best is None:
                            best = c
                    except Exception:
                        if best is None:
                            best = c
                if best is not None:
                    comp, display = best, best.get_name()
            if comp is None:
                try:
                    names = [c.get_name() for c, _d in _list_components(actor)]
                except Exception:
                    names = []
                _output({"error": "No mesh component on %s%s. Components: %s" % (
                    _safe_label(actor) or actor.get_name(),
                    (" matching '%s'" % component_name) if (component_name or "").strip() else "",
                    ", ".join(names) or "none")})
            elif not isinstance(comp, unreal.MeshComponent):
                _output({"error": "Component %s is %s, not a mesh component" % (display or comp.get_name(), comp.get_class().get_name())})
            else:
                try:
                    actor.modify()
                    comp.modify()
                    slots = _assign(comp)
                    _output({"actor": actor.get_name(), "label": _safe_label(actor), "component": display or comp.get_name(),
                             "material": material.get_name(), "slots": slots})
                except Exception as exc:
                    _output({"error": str(exc)})
'''


def _mrun(script: str, **kwargs: Any) -> str:
    return _run(_HELPERS + "\n" + script, **kwargs)


def _require(args: dict) -> str | None:
    if not _s(args, "material_path"):
        return "❌ Give material_path (/Game/.../M_Name). Do not know the path? ue_find_assets(query, class_filter='Material')."
    return None


@licensing.requires_pro("UE material tools")
def ue_material_create(args: dict) -> str:
    if not _s(args, "asset_path"):
        return "❌ Give asset_path, e.g. /Game/Materials/M_Wall (for an instance: MI_Wall and parent_path)."
    return _mrun(CREATE_SCRIPT, asset_path=_s(args, "asset_path"), parent_path=_s(args, "parent_path"))


@licensing.requires_pro("UE material tools")
def ue_material_read(args: dict) -> str:
    if err := _require(args):
        return err
    return _mrun(READ_SCRIPT, material_path=_s(args, "material_path"),
                 offset=int(args.get("offset") or 0), limit=int(args.get("limit") or 60))


@licensing.requires_pro("UE material tools")
def ue_material_find_nodes(args: dict) -> str:
    if not _s(args, "query"):
        return "❌ Give the query in English: multiply, texture sample, scalar parameter, lerp, fresnel…"
    return _mrun(FIND_SCRIPT, query=_s(args, "query"), limit=int(args.get("limit") or 12))


@licensing.requires_pro("UE material tools")
def ue_material_edit(args: dict) -> str:
    if err := _require(args):
        return err
    ops = _json_value(args.get("ops"))
    if isinstance(ops, dict):
        ops = [ops]
    if not isinstance(ops, list) or not ops:
        return "❌ ops is a JSON array of operations, for example " + _OPS_EXAMPLE
    mpath = _s(args, "material_path")
    ops = _resolve_old_refs(mpath, ops)
    result = _mrun(EDIT_SCRIPT, material_path=mpath, ops_json=json.dumps(ops, ensure_ascii=False))
    _remember_refs(mpath, result)
    return result


# ref → real node id of nodes made by earlier ue_material_edit calls, per material. The model names a node «tint» in
# one call and connects «tint» in the next; the editor only knows MaterialExpressionVectorParameter_3, so the second
# call failed with «unknown node 'tint'» (UE 5.9 run C2.5, F1.6).
_REFS: dict[str, dict[str, str]] = {}


def _ref_key(path: str) -> str:
    return str(path or "").strip().split(".", 1)[0].lower()


def _resolve_old_refs(path: str, ops: list) -> list:
    known = _REFS.get(_ref_key(path))
    if not known:
        return ops
    fresh = {str(op.get("ref")) for op in ops if isinstance(op, dict) and op.get("op") == "add_node" and op.get("ref")}
    out = []
    for op in ops:
        if not isinstance(op, dict):
            out.append(op)
            continue
        op = dict(op)
        for key in ("from", "to", "node"):
            if key not in op:
                continue
            text = str(op[key])
            base, dot, pin = text.partition(".")
            if base not in fresh and base in known:
                op[key] = known[base] + dot + pin
        out.append(op)
    return out


def _remember_refs(path: str, result: str) -> None:
    text = str(result or "")
    if text.lstrip().startswith("❌"):
        return
    start = text.find("{")
    try:
        data = json.loads(text[start:text.rfind("}") + 1]) if start != -1 else {}
    except (json.JSONDecodeError, ValueError):
        return
    new = data.get("new_nodes") if isinstance(data, dict) else None
    if not isinstance(new, dict):
        return
    table = _REFS.setdefault(_ref_key(path), {})
    for ref, info in new.items():
        if isinstance(info, dict) and info.get("id") and str(ref) != str(info["id"]):
            table[str(ref)] = str(info["id"])


@licensing.requires_pro("UE material tools")
def ue_set_material(args: dict) -> str:
    """Assign a material to an actor in the level or a component of a Blueprint (mesh slot)."""
    target = _s(args, "target") or _s(args, "identifier")
    material = _s(args, "material_path") or _s(args, "material")
    if not target:
        return "❌ Give target: an actor name/label in the level or a Blueprint path /Game/.../BP_Name."
    if not material:
        return "❌ Give material_path (/Game/.../M_Name). Find it with ue_find_assets class_filter=Material."
    return _mrun(ASSIGN_SCRIPT, target=target, material_path=material,
                 component_name=_s(args, "component_name"), slot=_s(args, "slot"))


_OPS_EXAMPLE = ('[{"op":"add_node","ref":"tint","kind":"VectorParameter","props":{"parameter_name":"Tint",'
                '"default_value":[1,0.2,0.2,1]}},{"op":"add_node","ref":"r","kind":"ScalarParameter",'
                '"props":{"parameter_name":"Roughness","default_value":0.4}},'
                '{"op":"connect","from":"tint","to":"material.BaseColor"},{"op":"connect","from":"r","to":"material.Roughness"}]')

HANDLERS: dict[str, Callable[[dict], str]] = {
    "ue_material_create": ue_material_create,
    "ue_material_read": ue_material_read,
    "ue_material_find_nodes": ue_material_find_nodes,
    "ue_material_edit": ue_material_edit,
    "ue_set_material": ue_set_material,
}


def run_tool(name: str, args: dict | None) -> str:
    handler = HANDLERS.get(name)
    if handler is None:
        return f"Unknown tool: {name}"
    try:
        return handler(dict(args or {}))
    except Exception as exc:
        return f"❌ {name}: Pixie internal error: {exc}"


def build_declarations(types: Any) -> list:
    S = types.Schema
    F = types.FunctionDeclaration
    mat = S(type="STRING", description="Material or Material Instance path /Game/.../M_Name: a real path only")
    return [
        F(name="ue_material_create",
          description="Create a new material (asset_path) or a Material Instance (asset_path + parent_path of the parent material).",
          parameters=S(type="OBJECT", properties={
              "asset_path": S(type="STRING", description="/Game/Materials/M_Name or /Game/Materials/MI_Name"),
              "parent_path": S(type="STRING", description="Instance only: the parent material"),
          }, required=["asset_path"])),
        F(name="ue_material_read",
          description="Read a material: nodes (id, type, properties, inputs and where they are wired from) and what is wired to the outputs "
                      "(BaseColor, Roughness…). For a Material Instance: the parent and the parameters. Call it before editing.",
          parameters=S(type="OBJECT", properties={
              "material_path": mat,
              "offset": S(type="INTEGER", description=""), "limit": S(type="INTEGER", description="Default 60"),
          }, required=["material_path"])),
        F(name="ue_material_find_nodes",
          description="Search the REAL material node types (Multiply, Lerp, TextureSample, ScalarParameter, Fresnel…) and their properties. "
                      "Take kind for add_node only from here or from ue_material_read. The query is in English.",
          parameters=S(type="OBJECT", properties={
              "query": S(type="STRING", description="E.g. 'multiply', 'texture sample', 'vector parameter', 'lerp'"),
              "limit": S(type="INTEGER", description="Default 12"),
          }, required=["query"])),
        F(name="ue_material_edit",
          description=(
              "Changes the material graph in ONE atomic batch (an error in any operation changes nothing). ops is a JSON array:\n"
              "add_node {ref, kind (from ue_material_find_nodes), props:{property: value}, pos:[x,y]}; "
              "connect {from:'ref' or 'ref.Output', to:'ref.Input' or 'material.BaseColor|Metallic|Roughness|EmissiveColor|Normal|Opacity|…'}; "
              "disconnect {from, to} or {to:'material.X'}; set_props {node, props}; move_node {node, pos}; remove_node {node};\n"
              "set_material {props:{blend_mode: opaque|masked|translucent|additive|modulate, shading_model: default_lit|unlit|"
              "subsurface|clear_coat|thin_translucent, two_sided: true|false, opacity_mask_clip_value}} — material settings: "
              "glass/ice/water = blend_mode translucent + a value on material.Opacity (0.2–0.5); Opacity does nothing on Opaque.\n"
              "Existing nodes by id from ue_material_read. Colors are [r,g,b,a] 0..1, textures are /Game/... paths.\n"
              "For a Material Instance: ops=[{op:'set_param', name, value}] (parameter names come from ue_material_read). "
              "The material is compiled and saved."),
          parameters=S(type="OBJECT", properties={
              "material_path": mat,
              "ops": S(type="STRING", description="JSON array of operations, e.g. " + _OPS_EXAMPLE),
          }, required=["material_path", "ops"])),
        F(name="ue_set_material",
          description=(
              "Assign a material to a mesh in ONE call: an actor in the level (target = its name/label, or 'selection') "
              "or a Blueprint component (target = /Game/.../BP_Name, component_name optional — the first mesh component by "
              "default). Use this for every 'make it red / assign the material' request; never set Material/OverrideMaterials "
              "through ue_set_property/ue_set_blueprint_property. slot: optional index or slot name (default: every slot)."
          ),
          parameters=S(type="OBJECT", properties={
              "target": S(type="STRING", description="Actor name/label in the level, 'selection', or a Blueprint path /Game/.../BP_Name"),
              "material_path": S(type="STRING", description="Material or Material Instance path /Game/.../M_Name"),
              "component_name": S(type="STRING", description="Optional: component name (e.g. CharacterMesh0, StaticMeshComponent0)"),
              "slot": S(type="STRING", description="Optional: material slot index or name; default all slots"),
          }, required=["target", "material_path"])),
    ]


MATERIAL_PROMPT = """
🎨 MATERIALS (ue_material_* tools): create materials and instances, build the node graph, set parameters.
1. Find the material (`ue_find_assets` class_filter=Material / MaterialInstanceConstant) or create it (`ue_material_create`).
2. `ue_material_read` before changing an existing material (node ids, real inputs, what feeds BaseColor/Roughness...).
3. `ue_material_find_nodes` for every node type you place; never invent node kinds, inputs or property names.
4. `ue_material_edit`: all nodes and wires of one change in ONE call. If it fails, nothing changed: fix the op from the
   real alternatives in the error and resend (at most twice). Prefer Parameter nodes (ScalarParameter, VectorParameter,
   TextureSampleParameter2D) so the user can tweak values in instances later.
5. To tweak an existing look without touching the parent, create a Material Instance and use set_param.
6. ASSIGN a material to an actor in the level or to a Blueprint component with `ue_set_material(target=..., material_path=...,
   component_name=optional, slot=optional)` — one call, verified by reading the material back. Never pass
   Material/OverrideMaterials through ue_set_property / ue_set_blueprint_property (they are not plain properties).
"""
