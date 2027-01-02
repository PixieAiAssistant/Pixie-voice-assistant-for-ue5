"""Ready-made Blueprint mechanics ("recipes you can say"): one voice command → working, compiled logic.

Every template is built from the same verified pieces as manual editing (ue_bp_variables, ue_bp_components,
ue_bp_graph_edit), so the PixieBridge plugin still checks every name against the engine and rolls the graph
batch back on any error. On top of that the template rolls back the variables/components IT created if the
graph step fails, so a failed template leaves the Blueprint exactly as it was.

Names used here were checked against the UE 5.8 headers (Character.h, Actor.h, KismetMathLibrary.h,
GameplayStatics.h, SceneComponent.h, NavMovementComponent.h).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

import licensing

M = "KismetMathLibrary."


@dataclass
class Plan:
    title: str                                   # what the Blueprint will do, in plain words (for the reply)
    variables: list[dict] = field(default_factory=list)     # {name, type, default, category, instance_editable}
    components: list[dict] = field(default_factory=list)    # {name, class, properties: {Prop: value}}
    ops: list[dict] = field(default_factory=list)
    graph: str = "EventGraph"
    needs_component: str = ""                    # template needs this existing component (checked first)
    applied: dict = field(default_factory=dict)  # the values actually used (echoed in the reply)
    # A variable only this template adds: when the Blueprint already has it, the template's logic is there and a second
    # apply would add a second copy of the events. Then only the `tunable` variables (name -> new default) are updated.
    signature: str = ""
    tunable: dict = field(default_factory=dict)


def _num(args: dict, key: str, default: float) -> float:
    try:
        value = args.get(key, default)
        return float(default if value in (None, "") else value)
    except (TypeError, ValueError):
        return float(default)


def _str(args: dict, key: str, default: str = "") -> str:
    value = args.get(key, default)
    return default if value is None else str(value).strip() or default


# Every template lists its real params plus the aliases models naturally invent ("message" for text,
# "rotation_speed" for the rotator). Unknown params are refused BEFORE anything is touched: silently falling back
# to defaults printed "Hello from Pixie!" when the user asked for «Я на месте!».
_PARAM_ALIASES: dict[str, dict[str, tuple[str, ...]]] = {
    "fall_damage": {
        "min_height_m": ("min_height_m", "min_height", "height_m", "height", "высота", "высота_м"),
        "damage_per_meter": ("damage_per_meter", "damage", "per_meter", "damage_per_m", "урон", "урон_за_метр"),
        # 'если падает больше двух метров, отнимай десять' = a FIXED amount (UE 5.5 run B3.3: flat_damage was refused,
        # the model then added an unconnected FlatFallDamage and set the per-metre damage to 0 — the fall did nothing).
        "flat_damage": ("flat_damage", "flat", "fixed_damage", "damage_flat", "flat_amount", "фиксированный_урон",
                        "ровно", "фикс"),
        "damage_mode": ("damage_mode", "mode", "режим"),
        "health_variable": ("health_variable", "health_var", "health", "переменная_здоровья"),
        "max_health": ("max_health", "max_hp", "hp", "здоровье"),
        "print_debug": ("print_debug", "debug", "print", "печать"),
    },
    "health_system": {
        "max_health": ("max_health", "max_hp", "hp", "health", "здоровье"),
        "destroy_on_death": ("destroy_on_death", "destroy", "уничтожить"),
    },
    "damage_zone": {
        "damage": ("damage", "damage_amount", "урон"),
        "component_name": ("component_name", "component", "name", "имя"),
        "box_extent": ("box_extent", "extent", "size", "размер"),
    },
    "rotator": {
        "speed_deg_per_sec": ("speed_deg_per_sec", "speed", "degrees_per_sec", "deg_per_sec", "rotation_speed",
                              "angular_speed", "скорость", "скорость_вращения"),
        "axis": ("axis", "ось"),
    },
    "key_toggle_visibility": {
        "key": ("key", "input_key", "клавиша", "кнопка"),
        "component_name": ("component_name", "component", "target", "имя"),
    },
    "print_message": {
        "text": ("text", "message", "msg", "string", "text_to_print", "in_string", "instring", "print_string",
                 "сообщение", "текст"),
    },
}
_AXIS_NAMES = ("roll", "pitch", "yaw")   # [x, y, z] vector -> UE rotation axis (Z is up = yaw)


def _pkey(name: Any) -> str:
    text = str(name or "").strip().lower().replace("-", "_").replace(" ", "_")
    return text.replace("ё", "е")


def _three_numbers(value):
    """[0, 0, 100] / "(0,0,100)" / "0,0,100" / "0 0 100" -> [0.0, 0.0, 100.0], else None."""
    if isinstance(value, (list, tuple)) and len(value) == 3:
        try:
            return [float(v) for v in value]
        except (TypeError, ValueError):
            return None
    if isinstance(value, str):
        text = value.strip().strip("()[] ")
        if not text:
            return None
        parts = [p for p in re.split(r"[,;\s]+", text) if p]
        if len(parts) == 3:
            try:
                return [float(p) for p in parts]
            except ValueError:
                return None
    return None


def _axis_name(value) -> str:
    """'Z' / 'z axis' / 'ось z' / 'yaw' -> roll|pitch|yaw ('' when unknown)."""
    key = _pkey(value).replace("ось", "").replace("axis", "").strip("_- ")
    return {"x": "roll", "y": "pitch", "z": "yaw", "roll": "roll", "pitch": "pitch", "yaw": "yaw"}.get(key, key)


def _normalize_rotator_speed(params: dict) -> tuple[dict, str]:
    """rotation_speed may be a number (deg/s), [x, y, z]/[pitch, yaw, roll] vector, "0,0,100" or {axis: deg}.
    Returns (params, error): an unreadable value is an error — it must never silently fall back to 90°/s (A9)."""
    speed = params.get("speed_deg_per_sec")
    axis = _axis_name(params.get("axis") or "")
    error = ""
    if isinstance(speed, dict):
        low = {_pkey(k): v for k, v in speed.items()}
        if "axis" in low and not axis:
            axis = _axis_name(low["axis"])
        picked = False
        for name in ("yaw", "pitch", "roll", "z", "y", "x"):
            if name in low and low[name] not in (None, ""):
                try:
                    params["speed_deg_per_sec"] = float(low[name])
                except (TypeError, ValueError):
                    error = f"could not read rotation_speed {speed!r}: give a number in degrees per second"
                    break
                axis = axis or {"z": "yaw", "y": "pitch", "x": "roll"}.get(name, name)
                picked = True
                break
        if not picked and not error:
            error = (f"could not read rotation_speed {speed!r}: give the axis, e.g. {{'z': 100}} or a vector "
                     "[0, 0, 100]")
    elif speed not in (None, ""):
        comps = _three_numbers(speed)
        if comps is not None:
            idx = 2 if not any(abs(c) > 0 for c in comps) else max(range(3), key=lambda i: abs(comps[i]))
            params["speed_deg_per_sec"] = abs(comps[idx])
            axis = axis or _AXIS_NAMES[idx]
        else:
            try:
                params["speed_deg_per_sec"] = float(str(speed).strip().replace(",", "."))
            except (TypeError, ValueError):
                error = (f"could not read rotation_speed {speed!r}: give a number in degrees per second (e.g. 100) "
                         "or an axis vector like [0, 0, 100]")
    if axis and axis not in ("pitch", "yaw", "roll"):
        error = error or (f"unknown rotation_speed axis {axis!r}: use yaw (Z), pitch (Y) or roll (X)")
    elif axis:
        params["axis"] = axis
    return params, error


_PRINT_COSMETIC = {"text_color", "textcolor", "color", "colour", "duration", "time", "print_to_screen",
                   "print_to_log", "key", "цвет", "длительность"}


def _normalize_params(template: str, params: dict) -> tuple[dict, list[str], dict]:
    """(canonical params, unknown keys, {given: canonical} for aliases actually used)."""
    aliases = _PARAM_ALIASES.get(template, {})
    lookup = {}
    for canonical, names in aliases.items():
        for alias in names:
            lookup[_pkey(alias)] = canonical
    out, unknown, renamed = {}, [], {}
    for key, value in params.items():
        canonical = lookup.get(_pkey(key))
        if canonical is None and template == "print_message" and _pkey(key) in _PRINT_COSMETIC:
            # PrintString's own look options (UE 5.6 run B1.3: {in_string, text_color} was refused as a whole).
            renamed[str(key)] = "(ignored: the template prints with the default look)"
            continue
        if canonical is None:
            unknown.append(str(key))
            continue
        out[canonical] = value
        if _pkey(key) != _pkey(canonical):
            renamed[str(key)] = canonical
    if template == "rotator":
        out, error = _normalize_rotator_speed(out)
        if error:
            raise ValueError(error)
    return out, unknown, renamed


def _var(name, vtype="float", default=None, category="Pixie", editable=True) -> dict:
    data = {"name": name, "type": vtype, "category": category, "instance_editable": editable}
    if default is not None:
        data["default"] = default
    return data


def add(ref, kind, pos, **extra) -> dict:
    return {"op": "add_node", "ref": ref, "kind": kind, "pos": list(pos), **extra}


def link(a, b) -> dict:
    return {"op": "connect", "from": a, "to": b}


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------

def _fall_amount_text(per_m: float, flat: float) -> str:
    if flat and per_m:
        return f"{flat:g} HP plus {per_m:g} HP per metre of the fall"
    if flat:
        return f"exactly {flat:g} HP (a fixed amount, whatever the height)"
    return f"{per_m:g} HP per metre of the fall"


def fall_damage(args: dict) -> Plan:
    """Character takes damage after falling from a height: flat_damage + metres × damage_per_meter HP."""
    min_m = max(0.0, _num(args, "min_height_m", 3))
    flat = max(0.0, _num(args, "flat_damage", 0))
    # A fixed amount alone means no per-metre part (unless both were asked).
    per_m = max(0.0, _num(args, "damage_per_meter", 0 if flat and "damage_per_meter" not in args else 1))
    mode = _str(args, "damage_mode", "health").lower()
    health = _str(args, "health_variable", "Health")
    plan = Plan(
        title=(f"when the character lands after falling at least {min_m:g} m, it loses {_fall_amount_text(per_m, flat)} "
               + ("(sent as Apply Damage, so Event AnyDamage handles it)" if mode == "apply_damage"
                  else f"(subtracted from the {health} variable, never below 0)")),
        variables=[
            _var("FallStartZ", "float", 0, "Fall Damage", False),
            _var("MinFallHeight", "float", round(min_m * 100, 3), "Fall Damage"),
            _var("FallDamagePerMeter", "float", per_m, "Fall Damage"),
            _var("FallDamageFlat", "float", flat, "Fall Damage"),
        ],
        signature="FallStartZ",
        tunable={"MinFallHeight": round(min_m * 100, 3), "FallDamagePerMeter": per_m, "FallDamageFlat": flat},
    )
    if mode != "apply_damage":
        plan.variables.append(_var(health, "float", _num(args, "max_health", 100), "Health"))
    ops = [
        # Remember the height where the fall starts.
        add("mm", "event", (0, 0), event="OnMovementModeChanged"),
        add("cm", "variable_get", (0, 200), variable="CharacterMovement"),
        add("isf", "call_function", (260, 200), function="CharacterMovementComponent.IsFalling"),
        add("br", "branch", (320, 0)),
        add("loc", "call_function", (320, 320), function="Actor.K2_GetActorLocation"),
        add("bv", "break_struct", (580, 320), struct="Vector"),
        add("setz", "variable_set", (640, 0), variable="FallStartZ"),
        link("mm.then", "br.execute"), link("cm.CharacterMovement", "isf.self"),
        link("isf.ReturnValue", "br.Condition"), link("br.then", "setz.execute"),
        link("loc.ReturnValue", "bv.InVec"), link("bv.Z", "setz.FallStartZ"),
        # On landing: drop = start Z − current Z (cm); damage if drop ≥ MinFallHeight.
        add("ld", "event", (0, 600), event="OnLanded"),
        add("loc2", "call_function", (0, 820), function="Actor.K2_GetActorLocation"),
        add("bv2", "break_struct", (260, 820), struct="Vector"),
        add("gz", "variable_get", (260, 980), variable="FallStartZ"),
        add("drop", "call_function", (520, 880), function=M + "Subtract_DoubleDouble"),
        add("gmin", "variable_get", (520, 1040), variable="MinFallHeight"),
        add("ge", "call_function", (780, 880), function=M + "GreaterEqual_DoubleDouble"),
        add("br2", "branch", (840, 600)),
        add("meters", "call_function", (780, 1080), function=M + "Divide_DoubleDouble", pins={"B": 100}),
        add("gdpm", "variable_get", (780, 1240), variable="FallDamagePerMeter"),
        add("perm", "call_function", (1040, 1080), function=M + "Multiply_DoubleDouble"),
        add("gflat", "variable_get", (1040, 1240), variable="FallDamageFlat"),
        # damage = FallDamageFlat + metres × FallDamagePerMeter (one formula for both kinds of request)
        add("dmg", "call_function", (1300, 1240), function=M + "Add_DoubleDouble"),
        link("ld.then", "br2.execute"),
        link("loc2.ReturnValue", "bv2.InVec"), link("gz.FallStartZ", "drop.A"), link("bv2.Z", "drop.B"),
        link("drop.ReturnValue", "ge.A"), link("gmin.MinFallHeight", "ge.B"), link("ge.ReturnValue", "br2.Condition"),
        link("drop.ReturnValue", "meters.A"), link("meters.ReturnValue", "perm.A"), link("gdpm.FallDamagePerMeter", "perm.B"),
        link("perm.ReturnValue", "dmg.A"), link("gflat.FallDamageFlat", "dmg.B"),
    ]
    if mode == "apply_damage":
        ops += [
            add("me", "self", (1040, 760)),
            add("apply", "call_function", (1300, 600), function="GameplayStatics.ApplyDamage"),
            link("br2.then", "apply.execute"), link("me.self", "apply.DamagedActor"), link("dmg.ReturnValue", "apply.BaseDamage"),
        ]
        last = "apply.then"
    else:
        ops += [
            add("gh", "variable_get", (1040, 1240), variable=health),
            add("left", "call_function", (1300, 1100), function=M + "Subtract_DoubleDouble"),
            add("floor", "call_function", (1560, 1100), function=M + "FMax", pins={"B": 0}),
            add("seth", "variable_set", (1300, 600), variable=health),
            link("gh." + health, "left.A"), link("dmg.ReturnValue", "left.B"), link("left.ReturnValue", "floor.A"),
            link("br2.then", "seth.execute"), link("floor.ReturnValue", "seth." + health),
        ]
        last = "seth.then"
    if str(args.get("print_debug", True)).strip().lower() not in ("false", "0", "no", "off"):
        ops += [add("pr", "call_function", (1600, 600), function="KismetSystemLibrary.PrintString",
                    pins={"InString": "Fall damage!"}), link(last, "pr.execute")]
    plan.applied = {"min_height_m": min_m, "damage_per_meter": per_m, "flat_damage": flat, "damage_mode": mode}
    plan.ops = ops
    return plan


def health_system(args: dict) -> Plan:
    """Health / MaxHealth, Event AnyDamage subtracts damage (clamped), death at 0."""
    max_hp = max(1.0, _num(args, "max_health", 100))
    destroy = str(args.get("destroy_on_death", False)).lower() in ("true", "1", "yes")
    plan = Plan(
        title=(f"the actor has Health (starts at {max_hp:g}, max {max_hp:g}); any damage (Apply Damage) lowers it, "
               f"never below 0, and at 0 it prints that it died" + (" and is destroyed" if destroy else "")),
        variables=[_var("Health", "float", max_hp, "Health"), _var("MaxHealth", "float", max_hp, "Health")],
    )
    ops = [
        add("ad", "event", (0, 0), event="AnyDamage"),
        add("gh", "variable_get", (0, 200), variable="Health"),
        add("sub", "call_function", (260, 200), function=M + "Subtract_DoubleDouble"),
        add("gmax", "variable_get", (260, 360), variable="MaxHealth"),
        add("cl", "call_function", (520, 200), function=M + "FClamp", pins={"Min": 0}),
        add("seth", "variable_set", (600, 0), variable="Health"),
        add("dead", "call_function", (780, 200), function=M + "LessEqual_DoubleDouble", pins={"B": 0}),
        add("br", "branch", (900, 0)),
        add("pr", "call_function", (1160, 0), function="KismetSystemLibrary.PrintString", pins={"InString": "Died"}),
        link("gh.Health", "sub.A"), link("ad.Damage", "sub.B"), link("sub.ReturnValue", "cl.Value"),
        link("gmax.MaxHealth", "cl.Max"), link("ad.then", "seth.execute"), link("cl.ReturnValue", "seth.Health"),
        link("cl.ReturnValue", "dead.A"), link("seth.then", "br.execute"), link("dead.ReturnValue", "br.Condition"),
        link("br.then", "pr.execute"),
    ]
    if destroy:
        ops += [add("ds", "call_function", (1420, 0), function="Actor.K2_DestroyActor"), link("pr.then", "ds.execute")]
    plan.applied = {"max_health": max_hp, "destroy_on_death": destroy}
    plan.ops = ops
    return plan


def damage_zone(args: dict) -> Plan:
    """A box that damages whatever enters it (lava, spikes, kill zone)."""
    damage = _num(args, "damage", 10)
    comp = _str(args, "component_name", "DamageZone")
    extent = args.get("box_extent") or [100, 100, 50]
    if isinstance(extent, str):
        try:
            extent = json.loads(extent)
        except json.JSONDecodeError:
            extent = [100, 100, 50]
    plan = Plan(
        title=f"anything that enters the {comp} box gets {damage:g} damage (Apply Damage)",
        components=[{"name": comp, "class": "BoxComponent", "properties": {"BoxExtent": extent}}],
    )
    plan.ops = [
        add("ov", "component_event", (0, 0), component=comp, event="OnComponentBeginOverlap"),
        add("me", "self", (0, 260)),
        add("apply", "call_function", (360, 0), function="GameplayStatics.ApplyDamage", pins={"BaseDamage": damage}),
        link("ov.then", "apply.execute"), link("ov.OtherActor", "apply.DamagedActor"), link("me.self", "apply.DamageCauser"),
    ]
    plan.applied = {"damage": damage, "component_name": comp, "box_extent": extent}
    return plan


def rotator(args: dict) -> Plan:
    """The actor spins around one axis (pickups, fans, platforms)."""
    speed = _num(args, "speed_deg_per_sec", 90)
    axis = _str(args, "axis", "yaw").lower()
    pin = {"yaw": "Yaw", "pitch": "Pitch", "roll": "Roll"}.get(axis, "Yaw")
    plan = Plan(title=f"the actor rotates around its {pin} axis at {speed:g}°/s (RotationSpeed is editable per instance)",
                variables=[_var("RotationSpeed", "float", speed, "Rotation")],
                signature="RotationSpeed", tunable={"RotationSpeed": speed})
    plan.applied = {"speed_deg_per_sec": speed, "axis": pin.lower()}
    plan.ops = [
        add("tk", "event", (0, 0), event="Tick"),
        add("spd", "variable_get", (0, 220), variable="RotationSpeed"),
        add("mul", "call_function", (260, 160), function=M + "Multiply_DoubleDouble"),
        add("mr", "call_function", (520, 160), function=M + "MakeRotator"),
        add("rot", "call_function", (780, 0), function="Actor.K2_AddActorLocalRotation"),
        link("tk.DeltaSeconds", "mul.A"), link("spd.RotationSpeed", "mul.B"), link("mul.ReturnValue", f"mr.{pin}"),
        link("mr.ReturnValue", "rot.DeltaRotation"), link("tk.then", "rot.execute"),
    ]
    return plan


def key_toggle_visibility(args: dict) -> Plan:
    """Pressing a key shows/hides a component (a lamp, a door mesh, a UI marker)."""
    key = _str(args, "key", "E")
    comp = _str(args, "component_name")
    plan = Plan(title=f"pressing {key} toggles the visibility of {comp or 'the light component'} (input is enabled on BeginPlay)",
                needs_component=comp or "*light*")
    plan.applied = {"key": key, "component_name": comp or "(light component of the Blueprint)"}
    plan.ops = [
        add("bp", "event", (0, 0), event="BeginPlay"),
        add("pc", "call_function", (0, 200), function="GameplayStatics.GetPlayerController", pins={"PlayerIndex": 0}),
        add("en", "call_function", (300, 0), function="Actor.EnableInput"),
        add("ik", "input_key", (0, 420), key=key),
        add("cg", "variable_get", (0, 620), variable="{component}"),
        add("tv", "call_function", (300, 420), function="SceneComponent.ToggleVisibility"),
        link("bp.then", "en.execute"), link("pc.ReturnValue", "en.PlayerController"),
        link("ik.Pressed", "tv.execute"), link("cg.{component}", "tv.self"),
    ]
    return plan


def print_message(args: dict) -> Plan:
    """Prints a message on screen when the game starts (quick check that logic works)."""
    text = _str(args, "text", "Hello from Pixie!")
    plan = Plan(title=f"when the game starts it prints \"{text}\" on screen")
    plan.applied = {"text": text}
    plan.ops = [
        add("bp", "event", (0, 0), event="BeginPlay"),
        add("pr", "call_function", (300, 0), function="KismetSystemLibrary.PrintString", pins={"InString": text}),
        link("bp.then", "pr.execute"),
    ]
    return plan


TEMPLATES: dict[str, tuple[Callable[[dict], Plan], str]] = {
    "fall_damage": (fall_damage, "Character: damage after a fall. params: min_height_m (3), damage_per_meter (1), "
                                 "damage_mode health|apply_damage, health_variable (Health), max_health (100), print_debug"),
    "health_system": (health_system, "Any actor: Health/MaxHealth + Event AnyDamage, death at 0. params: max_health, destroy_on_death"),
    "damage_zone": (damage_zone, "Actor: box trigger that applies damage on overlap. params: damage (10), component_name, box_extent [x,y,z]"),
    "rotator": (rotator, "Actor spins every frame. params: speed_deg_per_sec (90), axis yaw|pitch|roll"),
    "key_toggle_visibility": (key_toggle_visibility, "Key press toggles a component's visibility. params: key (E), component_name (a light by default)"),
    "print_message": (print_message, "Print text on BeginPlay. params: text"),
}


# ---------------------------------------------------------------------------
# Running a template
# ---------------------------------------------------------------------------

def _payload(result: str) -> dict:
    """'✅ UE5:\\n{json}' → dict ({} if there is no JSON)."""
    text = str(result or "")
    start = text.find("{")
    if start == -1:
        return {}
    try:
        return json.loads(text[start:text.rfind("}") + 1])
    except json.JSONDecodeError:
        return {}


def _failed(result: str) -> bool:
    return str(result or "").lstrip().startswith("❌")


def list_templates() -> str:
    lines = [f"- {name}: {desc}" for name, (_fn, desc) in TEMPLATES.items()]
    return "✅ Blueprint templates:\n" + "\n".join(lines)


_TUNE_PARAMS: dict[str, dict[str, tuple[str, ...]]] = {
    "fall_damage": {"MinFallHeight": ("min_height_m",),
                    "FallDamagePerMeter": ("damage_per_meter", "flat_damage"),
                    "FallDamageFlat": ("flat_damage", "damage_per_meter")},
    "rotator": {"RotationSpeed": ("speed_deg_per_sec",)},
}


def _update_applied(name: str, bp: str, plan: Plan, params: dict, existing_vars: set, renamed: dict,
                    tools: Any) -> str:
    """The template's logic is already in the Blueprint: change the values its graph reads instead of adding a second
    copy of the events (UE 5.5 run B3.3/B3.5: 'не десять, а двадцать' ended in an unconnected variable)."""
    # Only the values the request is about: a param left out must keep the value set earlier (min height 2 m must not
    # fall back to the default 3 m when the user only changes the damage). One kind of damage alone zeroes the other.
    triggers = _TUNE_PARAMS.get(name, {})
    wanted = {v: val for v, val in plan.tunable.items()
              if any(p in params for p in triggers.get(v, ())) or not triggers}
    if not wanted:
        return (f"❌ Template '{name}' is already applied to {bp} and no value to change was given (nothing was "
                f"changed). Values it reads: {', '.join(plan.tunable)}.")
    missing = [v for v in wanted if v.lower() not in existing_vars]
    changed = {v: val for v, val in wanted.items() if v.lower() in existing_vars}
    plan.tunable = wanted
    needed_missing = [v for v in missing if plan.tunable[v]]
    if needed_missing:
        return (f"❌ Template '{name}' is already applied to {bp}, but by an older Pixie whose graph has no "
                f"{', '.join(needed_missing)} — that value cannot be set without editing the graph (nothing was "
                "changed). Tell the user; to do it, read the graph (ue_bp_graph_read) and add the node with "
                "ue_bp_graph_edit, or remove the old logic first.")
    done, failed = [], []
    for var, value in changed.items():
        res = tools.ue_bp_variables({"blueprint_path": bp, "action": "update", "name": var, "default": value})
        (failed if _failed(res) else done).append(f"{var}={value:g}" if isinstance(value, (int, float)) else var)
    if failed:
        return (f"⚠️ Template '{name}' is already applied to {bp}; updated {', '.join(done) or 'nothing'}, but could NOT "
                f"set {', '.join(failed)}. Say which value is still the old one.")
    note = ""
    if name == "rotator" and "axis" in params:
        note = " The rotation axis stays as it was applied before (only the speed is a value)."
    if renamed:
        note += " Understood: " + ", ".join(f"{k} -> {v}" for k, v in renamed.items()) + "."
    return (f"✅ Template '{name}' was already applied to {bp}, so its existing logic was UPDATED (no second copy): "
            f"{', '.join(done)} (other values unchanged).{_tune_meaning(name, wanted)}{note} "
            "Compile the Blueprint (ue_compile_blueprint) before testing.")


def _tune_meaning(name: str, values: dict) -> str:
    if name == "fall_damage" and ("FallDamageFlat" in values or "FallDamagePerMeter" in values):
        return " A fall now costs " + _fall_amount_text(float(values.get("FallDamagePerMeter", 0)),
                                                       float(values.get("FallDamageFlat", 0))) + "."
    if name == "fall_damage" and "MinFallHeight" in values:
        return f" Damage starts from a fall of {float(values['MinFallHeight']) / 100:g} m."
    return ""


def _rotator_is_installed(tools: Any, bp: str, graph: str) -> bool:
    """A variable name by itself does not establish that the rotator template exists."""
    loader = getattr(tools, "_graph_nodes", None)
    if not callable(loader):
        return False
    try:
        nodes = loader(bp, graph)
    except Exception:
        return False
    if not nodes:
        return False

    def norm(s):
        return "".join(c for c in str(s or "").lower() if c not in " _-")

    def linked(src, dst, source_pin=None, target_pin=None):
        target = str(dst.get("id", "")).lower()
        for p in src.get("pins") or []:
            if p.get("d") != "out" or (source_pin and norm(p.get("n")) != norm(source_pin)):
                continue
            for connection in p.get("to") or []:
                nid, _, pin = str(connection).partition(".")
                if nid.lower() == target and (not target_pin or norm(pin) == norm(target_pin)):
                    return True
        return False

    def functions(name):
        return [n for n in nodes if norm(str(n.get("function") or "").rsplit(".", 1)[-1]) == norm(name)]

    ticks = [n for n in nodes if norm(n.get("event")) in ("tick", "receivetick")]
    speeds = [n for n in nodes if norm(n.get("variable")) == "rotationspeed" and norm(n.get("kind")) == "variableget"]
    muls, makers, rotates = (functions(f) for f in ("Multiply_DoubleDouble", "MakeRotator", "K2_AddActorLocalRotation"))
    # The Tick may have been attached to a protective Sequence because the user
    # already had logic. Traverse only Sequence nodes, not arbitrary event logic.
    seqs = [n for n in nodes if norm(n.get("kind")) in ("executionsequence", "sequence")]
    def reaches(tick, rotate):
        queue, visited = [tick], set()
        while queue:
            n = queue.pop()
            nid = n.get("id")
            if nid in visited:
                continue
            visited.add(nid)
            if linked(n, rotate, target_pin="execute"):
                return True
            queue.extend(seq for seq in seqs if linked(n, seq, target_pin="execute"))
        return False
    return any(linked(tick, mul, "DeltaSeconds", "A") and linked(speed, mul, target_pin="B")
               and any(linked(mul, maker, "ReturnValue", axis) for axis in ("Yaw", "Pitch", "Roll"))
               and linked(maker, rotate, "ReturnValue", "DeltaRotation") and reaches(tick, rotate)
               for tick in ticks for speed in speeds for mul in muls for maker in makers for rotate in rotates)


@licensing.requires_pro("UE Blueprint tools")
def ue_bp_template(args: dict, tools: Any = None) -> str:
    """tools: the module with ue_bp_* functions (ue_blueprint_tools); injectable for tests."""
    if tools is None:
        import ue_blueprint_tools as tools
    name = _str(args, "template").lower()
    if name in ("", "list", "help") or str(args.get("action") or "").lower() == "list_templates":
        return list_templates()
    if name not in TEMPLATES:
        return f"❌ Unknown template '{name}'. " + list_templates()
    bp = _str(args, "blueprint_path")
    if not bp:
        return "❌ Give blueprint_path (/Game/.../BP_Name). Do not know it? ue_find_assets first, or ue_bp_create."
    params = args.get("params") or {}
    if isinstance(params, str):
        try:
            params = json.loads(params) if params.strip() else {}
        except json.JSONDecodeError:
            return "❌ params must be a JSON object, e.g. {\"min_height_m\": 5}."
    if not isinstance(params, dict):
        return "❌ params must be a JSON object, e.g. {\"min_height_m\": 5}."
    try:
        clean_params, unknown, renamed = _normalize_params(name, dict(params))
    except ValueError as exc:
        return f"❌ Template '{name}' not applied (nothing was changed): {exc}"
    if unknown:
        allowed = ", ".join(sorted(_PARAM_ALIASES.get(name, {})))
        return (f"❌ Template '{name}' not applied (nothing was changed): unknown parameter(s) {', '.join(unknown)}. "
                f"Allowed params: {allowed or '(none)'} — common aliases like 'message' -> text and 'rotation_speed' "
                "are accepted. Call ue_bp_template template=list to see them.")
    plan = TEMPLATES[name][0](clean_params)

    desc = tools.ue_bp_describe({"blueprint_path": bp})
    if _failed(desc):
        return desc
    info = _payload(desc)
    if info.get("plugin_installed") is False:
        return "❌ " + tools.PLUGIN_MISSING
    existing_vars = {str(v.get("name", "")).lower() for v in info.get("variables") or [] if isinstance(v, dict)}
    existing_comps = [str(c.get("name", "")) for c in info.get("components") or [] if isinstance(c, dict)]

    if plan.signature and plan.signature.lower() in existing_vars:
        if name == "rotator" and not _rotator_is_installed(tools, bp, plan.graph):
            return ("\u274c RotationSpeed already exists, but Pixie could not verify the rotator template's connected graph. "
                    "This may be the user's own variable; nothing was changed. Inspect the graph before adding or editing rotation logic.")
        return _update_applied(name, bp, plan, clean_params, existing_vars, renamed, tools)

    ops = plan.ops
    if plan.needs_component:
        wanted = plan.needs_component
        if wanted.startswith("*"):
            match = next((c for c in existing_comps if wanted.strip("*") in c.lower()), "")
        else:
            match = next((c for c in existing_comps if c.lower() == wanted.lower()), "")
        if not match:
            return (f"❌ This template needs a component ({wanted.strip('*')}). Components of the Blueprint: "
                    f"{', '.join(existing_comps) or 'none'}. Pass component_name in params, or add one with ue_bp_components.")
        ops = json.loads(json.dumps(ops).replace("{component}", match))
        plan.title = plan.title.replace("the light component", match)

    created_vars: list[str] = []
    created_comps: list[str] = []
    warnings: list[str] = []

    def rollback() -> None:
        for var in reversed(created_vars):
            tools.ue_bp_variables({"blueprint_path": bp, "action": "remove", "name": var})
        for comp in reversed(created_comps):
            tools.ue_bp_components({"blueprint_path": bp, "action": "remove", "component_name": comp})

    for comp in plan.components:
        if comp["name"].lower() in {c.lower() for c in existing_comps}:
            continue
        res = tools.ue_bp_components({"blueprint_path": bp, "action": "add", "component_class": comp["class"],
                                      "component_name": comp["name"]})
        if _failed(res):
            rollback()
            return f"❌ Template '{name}' not applied (nothing changed): could not add component {comp['name']}: {res}"
        created_comps.append(comp["name"])
        for prop, value in (comp.get("properties") or {}).items():
            set_prop = getattr(tools, "set_component_default", None)
            if set_prop is not None:
                got = str(set_prop(bp, comp["name"], prop, value) or "")
                if _failed(got):
                    warnings.append(f"{comp['name']}.{prop} kept its default ({got[:160]})")

    for var in plan.variables:
        if var["name"].lower() in existing_vars:
            continue  # keep the user's variable and its value
        req = {"blueprint_path": bp, "action": "add", **var}
        res = tools.ue_bp_variables(req)
        if _failed(res):
            rollback()
            return f"❌ Template '{name}' not applied (nothing changed): could not add variable {var['name']}: {res}"
        created_vars.append(var["name"])

    res = tools.ue_bp_graph_edit({"blueprint_path": bp, "graph": plan.graph, "ops": json.dumps(ops)})
    if _failed(res):
        rollback()
        return (f"❌ Template '{name}' not applied, the Blueprint is unchanged (rolled back). Plugin said: {res}\n"
                "Fix: if a name is wrong for this Blueprint (e.g. it is not a Character), build the logic by hand with "
                "ue_bp_find_nodes + ue_bp_graph_edit, or delegate it.")
    head = "✅" if res.lstrip().startswith("✅") and not warnings else "⚠️"
    added = []
    if created_vars:
        added.append("variables " + ", ".join(created_vars))
    if created_comps:
        added.append("components " + ", ".join(created_comps))
    extra = f" Added {'; '.join(added)}." if added else ""
    if plan.applied:
        extra += " Params used: " + ", ".join(f"{k}={v}" for k, v in plan.applied.items()) + "."
    if renamed:
        extra += " Understood: " + ", ".join(f"{k} -> {v}" for k, v in renamed.items()) + "."
    if warnings:
        extra += " Not set: " + "; ".join(warnings) + "."
    if "not compile" in res.lower() or "does not compile" in res.lower():
        extra += (" The graph was added but the Blueprint does NOT compile yet: fix the reported node (or ue_undo once "
                  "to remove the graph part) before playing.")
    undo_steps = 1 + len(created_vars) + len(created_comps)
    if undo_steps > 1:
        extra += f" Voice undo removes it all at once; with Ctrl+Z in the editor it is {undo_steps} steps."
    return f"{head} Template '{name}' applied to {bp}: {plan.title}.{extra}\n{res}"
