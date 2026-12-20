"""Shared Python helpers for Unreal Engine 5.0-5.8 (Remote Execution). Version differences are feature-detected
(hasattr checks) inside the helpers, so one module serves every supported version."""

PIXIE_COMMON_HELPERS = '''
_PIXIE_CREATED_TAG = "PixieCreated"


def _pixie_mark_created(actor):
    # Tag what Pixie put on the level: 'убери всё, что мы добавили' finds every one of them, also the first
    # objects of a long conversation (the model's memory and the 40-row actor list lost them).
    try:
        session = globals().get("_PIXIE_SESSION_TAG") or "PixieSession"
        tags = list(actor.get_editor_property("tags") or [])
        have = set(str(t) for t in tags)
        for tag in (_PIXIE_CREATED_TAG, session):
            if tag not in have:
                tags.append(unreal.Name(tag))
        actor.set_editor_property("tags", tags)
    except Exception:
        pass


def _pixie_created_here(actor):
    # True for an actor Pixie created in THIS agent session.
    try:
        session = globals().get("_PIXIE_SESSION_TAG") or "PixieSession"
        return session in set(str(t) for t in (actor.get_editor_property("tags") or []))
    except Exception:
        return False


def _pixie_skel_mesh(comp):
    """The skeletal mesh of a SkeletalMeshComponent: 'skeletal_mesh_asset' from UE 5.1, 'skeletal_mesh' on UE 5.0."""
    for prop in ("skeletal_mesh_asset", "skeletal_mesh"):
        try:
            return comp.get_editor_property(prop)
        except Exception:
            continue
    return None


def _pixie_set_skel_mesh(comp, mesh):
    for fn in ("set_skeletal_mesh_asset", "set_skeletal_mesh"):
        if hasattr(comp, fn):
            try:
                getattr(comp, fn)(mesh)
                return True
            except Exception:
                pass
    for prop in ("skeletal_mesh_asset", "skeletal_mesh"):
        try:
            comp.set_editor_property(prop, mesh)
            return True
        except Exception:
            continue
    return False


import ast
import math
import re

def _camel_to_snake(name):
    """TargetArmLength -> target_arm_length"""
    s = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\\1_\\2", name)
    s = re.sub(r"([a-z0-9])([A-Z])", r"\\1_\\2", s)
    return s.lower()

# Properties that use snake_case in UE 5.8 (not all of them! bUsePawnControlRotation is CamelCase)
_KNOWN_SNAKE_PROPS = {
    "target_arm_length", "relative_rotation", "relative_location",
    "field_of_view", "actor_label", "folder_path", "default_game_mode",
    "default_pawn_class", "blueprint_variable_category",
    "blueprint_variable_replication", "component_name", "component_template",
    "package_paths", "recursive_paths", "asset_name", "package_name",
    "object_path", "asset_class", "asset_class_path",
}

def _normalize_prop_name(name):
    lowered = name.lower()
    if lowered in _KNOWN_SNAKE_PROPS:
        return lowered
    snaked = _camel_to_snake(name)
    if snaked != name.lower() and snaked in _KNOWN_SNAKE_PROPS:
        return snaked
    # Fall back to original name (supports both CamelCase and snake_case)
    return name

def _text(value):
    """unreal.Text -> str, str -> str"""
    if isinstance(value, unreal.Text):
        return str(value)
    return value if isinstance(value, str) else str(value) if value is not None else ""

def _output(obj):
    """Safe JSON output. Converts unreal.Text to str."""
    try:
        print(json.dumps(obj, default=str, ensure_ascii=False))
    except Exception:
        print(json.dumps(obj, default=lambda o: _text(o) if isinstance(o, unreal.Text) else str(o), ensure_ascii=False))

def _serialize(value):
    if isinstance(value, (bool, int, float, str)) or value is None:
        return value
    if isinstance(value, unreal.Text):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_serialize(v) for v in value]
    if isinstance(value, unreal.Vector):
        return [round(value.x, 3), round(value.y, 3), round(value.z, 3)]
    if isinstance(value, unreal.Rotator):
        return [round(value.pitch, 3), round(value.yaw, 3), round(value.roll, 3)]
    _color_cls = getattr(unreal, "Color", None)
    if _color_cls is not None and isinstance(value, _color_cls):
        return [int(value.r), int(value.g), int(value.b), int(value.a)]
    _linear_cls = getattr(unreal, "LinearColor", None)
    if _linear_cls is not None and isinstance(value, _linear_cls):
        return [round(value.r, 4), round(value.g, 4), round(value.b, 4), round(value.a, 4)]
    if hasattr(value, "get_name"):
        try:
            return value.get_name()
        except Exception:
            pass
    return str(value)

def _parse_value(raw):
    if isinstance(raw, (bool, int, float)):
        return raw
    text = str(raw).strip()
    if not text:
        return ""
    try:
        return json.loads(text)
    except Exception:
        pass
    try:
        return ast.literal_eval(text)
    except Exception:
        return text

def _ues():
    return unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)

def _eas():
    return unreal.get_editor_subsystem(unreal.EditorActorSubsystem)

def _les():
    return unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)

def _sds():
    return unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)

def _get_editor_world():
    ues = _ues()
    return ues.get_editor_world() if ues else None

def _get_active_world():
    ues = _ues()
    if not ues:
        return None
    game = ues.get_game_world()
    return game if game else ues.get_editor_world()

_PIXIE_MOUNT_CACHE = {}

def _pixie_is_mount_root(root):
    """True for a content root that is not under /Game: /Engine, /Script, a plugin's /Niagara... UE 5.9 run C2.3/F1.2:
    «/Engine/BasicShapes/BasicShapeMaterial» became «/Game/Engine/...» and could never be found."""
    key = (root or "").strip("/").lower()
    if not key or key == "game":
        return False
    if key in ("engine", "script", "temp", "memory", "enginedata"):
        return True
    if key in _PIXIE_MOUNT_CACHE:
        return _PIXIE_MOUNT_CACHE[key]
    found = False
    try:
        eal = unreal.EditorAssetLibrary
        found = bool(eal.does_directory_exist("/" + root.strip("/"))) and not bool(
            eal.does_directory_exist("/Game/" + root.strip("/")))
    except Exception:
        found = False
    _PIXIE_MOUNT_CACHE[key] = found
    return found

def _normalize_game_path(path):
    path = (path or "").strip().replace("\\\\", "/")
    if not path:
        return ""
    if not path.startswith("/Game"):
        if path.startswith("Game/"):
            path = "/" + path
        elif path.startswith("/") and _pixie_is_mount_root(path.lstrip("/").split("/", 1)[0]):
            return path
        else:
            path = "/Game/" + path.lstrip("/")
    return path

def _pixie_load(path):
    """Loads an asset by its path. EditorAssetLibrary returns nothing while Play In Editor runs, so it falls back to
    unreal.load_asset (works in both states)."""
    path = (path or "").strip()
    if not path:
        return None
    asset = None
    try:
        if unreal.EditorAssetLibrary.does_asset_exist(path.split(".")[0]):
            asset = unreal.EditorAssetLibrary.load_asset(path)
    except Exception:
        asset = None
    if asset is None:
        try:
            asset = unreal.load_asset(path)
        except Exception:
            asset = None
    return asset

def _pixie_in_pie():
    """True while Play In Editor / Simulate runs: the editor level cannot be edited then."""
    try:
        if _les().is_in_play_in_editor():
            return True
    except Exception:
        pass
    try:
        return _ues().get_game_world() is not None
    except Exception:
        return False

_PIXIE_AXES = {"vector": ("x", "y", "z"), "rotator": ("pitch", "yaw", "roll")}

def _pixie_vec3(raw, kind="vector"):
    """[1,2,3] | "1, 2, 3" | {"x":..} / {"yaw":..} | "(X=1,Y=2,Z=3)" / "(Pitch=0,Yaw=90,Roll=0)" -> [a, b, c] or None.
    A rotator dict/UE text may give only some axes (missing ones are 0)."""
    if raw is None:
        return None
    if isinstance(raw, (unreal.Vector,)):
        return [raw.x, raw.y, raw.z]
    if isinstance(raw, (unreal.Rotator,)):
        return [raw.pitch, raw.yaw, raw.roll]
    val = raw
    if isinstance(val, str):
        text = val.strip()
        if not text:
            return None
        named = re.findall(r"([A-Za-z]+)\\s*[=:]\\s*(-?[0-9.]+(?:e-?[0-9]+)?)", text)
        if named:
            val = {k.lower(): v for k, v in named}
        else:
            val = _parse_value(text)
            if isinstance(val, str):
                parts = [x for x in re.split(r"[,;\\s]+", val.strip("()[] ")) if x]
                val = parts
    if isinstance(val, dict):
        low = {str(k).lower(): v for k, v in val.items()}
        axes = _PIXIE_AXES.get(kind, _PIXIE_AXES["vector"])
        if not any(a in low for a in axes):
            return None
        try:
            return [float(low.get(a, 0.0)) for a in axes]
        except (TypeError, ValueError):
            return None
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return [float(val)] * 3 if kind == "scale" else None
    if isinstance(val, (list, tuple)) and len(val) == 3:
        try:
            return [float(v) for v in val]
        except (TypeError, ValueError):
            return None
    return None

PIXIE_PIE_ERROR = ("Play In Editor is running: the editor level cannot be changed while the game is playing, so nothing "
                   "was done. Tell the user to stop the game (or call ue_play action=stop) and then repeat the request.")

def _load_asset(path):
    path = _normalize_game_path(path)
    if not path:
        return None
    return _pixie_load(path)

def _load_blueprint(path):
    asset = _load_asset(path)
    if asset and isinstance(asset, unreal.Blueprint):
        return asset
    return None

def _get_blueprint_cdo(bp):
    if not bp:
        return None
    gen = bp.generated_class()
    return unreal.get_default_object(gen) if gen else None

def _safe_label(actor):
    """actor.get_actor_label() -> str (converts unreal.Text)"""
    try:
        label = actor.get_actor_label()
        return str(label) if isinstance(label, unreal.Text) else label
    except Exception:
        try:
            return actor.get_name()
        except:
            return ""

def _split_actor_identifier(identifier):
    """'BP_Hero.Camera' -> ('BP_Hero', 'Camera'); no dot -> (identifier, '')."""
    text = (identifier or "").strip()
    if "." in text:
        actor_part, comp_part = text.rsplit(".", 1)
        return actor_part.strip(), comp_part.strip()
    return text, ""

# 'selection' (and the Russian words for it) = what the user has selected in the editor right now. Deleting or
# copying "the selected one" by a guessed name removed the wrong button in the UE 5.8 live test.
_PIXIE_SELECTION_WORDS = ("selection", "selected", "выделенный", "выделение", "выделенное", "выделенные",
                          "выделенная", "выбранный", "выбранное", "выбранные", "выбранная")


def _pixie_is_selection_word(identifier):
    return str(identifier or "").strip().lower() in _PIXIE_SELECTION_WORDS


def _pixie_selected_actors():
    try:
        return list(_eas().get_selected_level_actors() or [])
    except Exception:
        return []


def _find_actor(identifier):
    if not identifier:
        return None
    if _pixie_is_selection_word(identifier):
        _sel = _pixie_selected_actors()
        return _sel[0] if _sel else None
    actor_part, _ = _split_actor_identifier(identifier)
    ident = actor_part.lower().strip()
    best = None
    for actor in _eas().get_all_level_actors():
        name = actor.get_name().lower()
        try:
            label = _safe_label(actor).lower()
        except Exception:
            label = ""
        if ident == name or ident == label:
            return actor
        if ident in name or ident in label:
            best = best or actor
    return best

def _pixie_ambiguous(identifier):
    """Labels of the actors a partial name matches when there is NO exact match and more than one partial one.
    _find_actor would silently take the first of them: for deleting/moving that is the wrong actor half the time.
    Several actors with exactly the same label are ambiguous too."""
    actor_part, _ = _split_actor_identifier(identifier or "")
    ident = actor_part.lower().strip()
    if not ident or ident in _PIXIE_SELECTION_WORDS:
        return []
    exact, hits = [], []
    for actor in _eas().get_all_level_actors():
        name = actor.get_name().lower()
        try:
            raw_label = _safe_label(actor)
            label = raw_label.lower()
        except Exception:
            raw_label, label = "", ""
        shown = raw_label or actor.get_name()
        if ident == name or ident == label:
            exact.append(shown)
        if ident in name or ident in label:
            hits.append(shown)
    if len(exact) > 1:
        return exact
    if exact:
        return []
    return hits if len(hits) > 1 else []

def _pixie_ambiguous_details(identifier):
    """Actors behind an ambiguous name with the details needed to choose: label, name, class, location."""
    actor_part, _ = _split_actor_identifier(identifier or "")
    ident = actor_part.lower().strip()
    if not ident or ident in _PIXIE_SELECTION_WORDS:
        return []
    exact, hits = [], []
    for actor in _eas().get_all_level_actors():
        name = actor.get_name().lower()
        try:
            raw_label = _safe_label(actor)
            label = raw_label.lower()
        except Exception:
            raw_label, label = "", ""
        if ident == name or ident == label:
            exact.append(actor)
        if ident in name or ident in label:
            hits.append(actor)
    chosen = exact if len(exact) > 1 else (hits if not exact and len(hits) > 1 else [])
    rows = []
    for actor in chosen[:30]:
        try:
            loc = actor.get_actor_location()
            pos = [round(loc.x, 1), round(loc.y, 1), round(loc.z, 1)]
        except Exception:
            pos = None
        rows.append({
            "label": _safe_label(actor) or actor.get_name(),
            "name": actor.get_name(),
            "class": actor.get_class().get_name() if actor.get_class() else "",
            "location": pos,
        })
    return rows


def _pixie_ambiguous_error(identifier, hits):
    details = []
    try:
        details = _pixie_ambiguous_details(identifier)
    except Exception:
        details = []
    if details:
        parts = []
        for d in details[:6]:
            where = ""
            if d.get("location"):
                where = " at %.0f, %.0f, %.0f" % tuple(d["location"])
            parts.append(f"{d['label']} [{d['class'] or 'actor'}{where}]")
        shown = "; ".join(parts) + (" …" if len(details) > 6 else "")
    else:
        shown = ", ".join(hits[:12]) + (" …" if len(hits) > 12 else "")
    return {"error": f"'{identifier}' matches {len(hits)} actors ({shown}), so nothing was done. Ask the user which one "
                     "or pick by the details above; for several at once, call the tool once per exact name/label "
                     "(duplicate labels can be made unique with ue_set_actor_label).",
            "candidates": hits[:30], "candidates_detail": details}


def _pixie_not_found(identifier, kind="Actor"):
    """Error payload for a missing actor plus the closest real names, so the model can recover after undo/rename."""
    import difflib
    pool = []
    try:
        for actor in _eas().get_all_level_actors():
            label = _safe_label(actor) or actor.get_name()
            pool.append(str(label))
            if actor.get_name() not in pool:
                pool.append(str(actor.get_name()))
    except Exception:
        pass
    wanted = str(identifier or "").strip()
    close = []
    if wanted and pool:
        close = difflib.get_close_matches(wanted, pool, n=6, cutoff=0.45)
        low = wanted.lower()
        for name in pool:
            if name and (low in name.lower() or name.lower() in low) and name not in close:
                close.append(name)
        close = close[:8]
    if _pixie_is_selection_word(wanted) and not _pixie_in_pie():
        return {"error": "Nothing is selected in the editor", "identifier": identifier,
                "hint": "ask the user to click the object in the viewport or the Outliner, or name it"}
    res = {"error": PIXIE_PIE_ERROR if _pixie_in_pie() else f"{kind} not found", "identifier": identifier}
    if pool:
        res["available"] = pool[:10]
    if close:
        res["similar"] = close
        res["hint"] = ("No actor has this exact name/label (it may have been renamed or its label reverted by undo). "
                       "Use an exact name from 'similar'/'available' or ue_list_actors; call the tool once per actor.")
    else:
        res["hint"] = ("No close names on this level. Real labels here: " + ", ".join(pool[:8]) + "."
                       if pool else "No actors on this level.")
    return res


def _pixie_bounds_ignored(comp):
    """Editor-only visuals whose bounds are not the actor's geometry: a DrawFrustumComponent reports 1000 cm
    (FrustumEndDist), CameraProxyMeshComponent is a camera preview mesh, billboard/sprite/arrow icons are huge
    compared to the actor. BP_ThirdPersonCharacter carried them, so get_actor_bounds(False) returned extent 1010
    and the floor-snap lifted a character spawned at z=0 to z=940 (UE 5.9 stress run, C10)."""
    try:
        cname = comp.get_class().get_name().lower()
    except Exception:
        return True
    for word in ("drawfrustum", "cameraproxy", "billboard", "sprite", "arrowcomponent", "textrender"):
        if word in cname:
            return True
    return False

def _pixie_actor_bounds(actor):
    """(origin, extent) of the actor's real geometry, ignoring editor-only visuals.
    1) colliding components only (DrawFrustum / CameraProxy declare NoCollision);
    2) union of the component bounds without the debug/icon components (lights keep extent 0 instead of a
       128 cm billboard); 3) plain engine bounds as the last resort."""
    try:
        _o, _e = actor.get_actor_bounds(True)
        if _e.x > 0 and _e.y > 0 and _e.z > 0:
            return _o, _e
    except Exception:
        pass
    _scene = getattr(unreal, "SceneComponent", None)
    _sys = getattr(unreal, "SystemLibrary", None)
    _fn = getattr(_sys, "get_component_bounds", None) if _sys is not None else None
    if _scene is not None and _fn is not None:
        try:
            lo = [None, None, None]
            hi = [None, None, None]
            for comp in actor.get_components_by_class(_scene):
                if _pixie_bounds_ignored(comp):
                    continue
                try:
                    _co, _ce, _cr = _fn(comp)
                except Exception:
                    continue
                for i in range(3):
                    c = (_co.x, _co.y, _co.z)[i]
                    e = (_ce.x, _ce.y, _ce.z)[i]
                    if e <= 0:
                        continue
                    low, high = c - e, c + e
                    lo[i] = low if lo[i] is None else min(lo[i], low)
                    hi[i] = high if hi[i] is None else max(hi[i], high)
            if lo[0] is not None:
                return (unreal.Vector((lo[0] + hi[0]) / 2.0, (lo[1] + hi[1]) / 2.0, (lo[2] + hi[2]) / 2.0),
                        unreal.Vector((hi[0] - lo[0]) / 2.0, (hi[1] - lo[1]) / 2.0, (hi[2] - lo[2]) / 2.0))
            # Nothing contributed bounds (a light, a trigger): zero extent at the actor location.
            _loc = actor.get_actor_location()
            return unreal.Vector(_loc.x, _loc.y, _loc.z), unreal.Vector(0.0, 0.0, 0.0)
        except Exception:
            pass
    return actor.get_actor_bounds(False)

def _pixie_has_solid_mesh(actor):
    # True when the actor draws a real Static/Skeletal mesh (lights, triggers and markers are not floors).
    try:
        comps = list(actor.get_components_by_class(unreal.MeshComponent))
    except Exception:
        return False
    smc = getattr(unreal, "StaticMeshComponent", None)
    skc = getattr(unreal, "SkeletalMeshComponent", None)
    for comp in comps:
        try:
            if smc is not None and isinstance(comp, smc):
                if comp.get_editor_property("static_mesh") is not None:
                    return True
            elif skc is not None and isinstance(comp, skc):
                if _pixie_skel_mesh(comp) is not None:
                    return True
        except Exception:
            continue
    return False

def _pixie_surface_candidates(actor=None):
    """[(name, x, y, z, ex, ey, ez)] of the level's solid-mesh actors, using the same bounds rules as
    _pixie_actor_bounds. Computed ONCE per script run and reused by every _pixie_support_surface probe: ue_get_actor_info
    did one full scan plus up to 4 ring probes, i.e. walked every actor of the level up to 5 times (seconds on a big level)."""
    rows = []
    try:
        all_actors = list(_eas().get_all_level_actors())
    except Exception:
        return rows
    self_name = ""
    try:
        self_name = actor.get_name() if actor is not None else ""
    except Exception:
        self_name = ""
    for other in all_actors:
        try:
            if actor is not None and (other is actor or (self_name and other.get_name() == self_name)):
                continue
            if not _pixie_has_solid_mesh(other):
                continue
            origin, extent = _pixie_actor_bounds(other)
            if extent.x <= 0 or extent.y <= 0:
                continue
            rows.append((str(other.get_name() or ""), origin.x, origin.y, origin.z, extent.x, extent.y, extent.z))
        except Exception:
            continue
    return rows

def _pixie_hit_parts(hit):
    """(blocking, started_inside, impact_point, hit_actor) of a HitResult (BreakHitResult order), or None."""
    if not hit:
        return None
    try:
        _gs = getattr(unreal, "GameplayStatics", None)
        t = _gs.break_hit_result(hit) if _gs is not None and hasattr(_gs, "break_hit_result") else hit.to_tuple()
        return bool(t[0]), bool(t[1]), t[5], t[9]
    except Exception:
        return None

def _pixie_trace_world():
    """The editor world for traces, or None (a stub unreal module, an old API, no level loaded)."""
    try:
        return _get_editor_world()
    except Exception:
        return None

def _pixie_line_down(actor, x, y, from_z, to_z):
    _sys = getattr(unreal, "SystemLibrary", None)
    world = _pixie_trace_world() if _sys is not None else None
    if _sys is None or world is None:
        return None
    try:
        hit = _sys.line_trace_single(world, unreal.Vector(x, y, from_z), unreal.Vector(x, y, to_z),
                                     unreal.TraceTypeQuery.TRACE_TYPE_QUERY1, True, [actor] if actor is not None else [],
                                     unreal.DrawDebugTrace.NONE, True)
    except Exception:
        return None
    return _pixie_hit_parts(hit)

def _pixie_trace_support(actor, x, y, below_z):
    """Z of the first REAL collision surface straight under (x, y) starting at below_z, or None.
    The bounds (AABB) of a quarter-cylinder or an L-shaped mesh cover empty air: the AABB rule found a «surface» 1 m up
    in an empty corner and lifted a wall there (UE 5.9 run B1.2). A trace that starts INSIDE a mesh reports no top
    (started_inside): None here, and _pixie_buried_in() is the check for that case."""
    parts = _pixie_line_down(actor, x, y, below_z, below_z - 20000.0)
    if not parts or not parts[0] or parts[1]:
        return None
    return float(parts[2].z)

def _pixie_buried_in(actor, origin=None, extent=None):
    """(label, top_z) of the solid mesh the actor's lower part is BURIED in, or None.
    UE 5.9 run A2/C1/F1/G1: the Third Person map has a solid 7x6x2 m block next to PlayerStart; objects spawned «in the
    middle» stood inside it, invisible, and every tool said «stands on z=0, gap 0» (the floor under the block).
    Check: the real meshes overlapping the actor's core, then a trace from above each one down to the actor's bottom —
    a hit on that mesh higher than the bottom means the actor is inside it."""
    _sys = getattr(unreal, "SystemLibrary", None)
    world = _pixie_trace_world() if _sys is not None else None
    if _sys is None or world is None or actor is None:
        return None
    try:
        if origin is None or extent is None:
            origin, extent = _pixie_actor_bounds(actor)
    except Exception:
        return None
    bottom = origin.z - extent.z
    ex, ey, ez = max(extent.x * 0.45, 3.0), max(extent.y * 0.45, 3.0), max(extent.z * 0.45, 3.0)
    try:
        others = list(_sys.box_overlap_actors(world, origin, unreal.Vector(ex, ey, ez), [], None, [actor]) or [])
    except Exception:
        others = []
    points = [(origin.x, origin.y), (origin.x + ex, origin.y), (origin.x - ex, origin.y),
              (origin.x, origin.y + ey), (origin.x, origin.y - ey)]
    best = None
    for other in others:
        try:
            if not _pixie_has_solid_mesh(other):
                continue
            oo, oe = _pixie_actor_bounds(other)
            start_z = oo.z + oe.z + 10.0
            if start_z <= bottom + 2.0:
                continue
            # Buried means the solid reaches down to the actor's bottom and is not smaller than it: a floor is never
            # «inside» the block standing on it, a cup on a table is not inside the table.
            if oo.z - oe.z > origin.z:
                continue   # the solid starts above the actor's centre: it is on top of / over it, not burying it
            if extent.x * extent.y > oe.x * oe.y * 1.05:
                continue
            other_name = other.get_name()
            tops = []
            for px, py in points:
                parts = _pixie_line_down(actor, px, py, start_z, bottom - 1.0)
                if not parts or not parts[0] or parts[1] or parts[3] is None:
                    continue
                try:
                    if parts[3].get_name() != other_name:
                        continue
                except Exception:
                    continue
                tops.append(float(parts[2].z))
            if not tops:
                continue
            top = max(tops)
            # More than half buried. A box at z=0 that straddles the floor (centre on its top) is the ordinary
            # «lift onto the floor» case, not «inside the solid Floor» (live check on UE 5.9).
            if top > origin.z + 1.0 and (best is None or top > best[1]):
                best = (_safe_label(other) or other_name, top)
        except Exception:
            continue
    return best

def _pixie_orientation(actor):
    """Where the actor's own up axis points, in words: rotation "0,90,0" is YAW (it turns a log around, it stays
    standing) — the model said «лежат на боку» four times about upright logs (UE 5.9 run A2.2-A2.7)."""
    try:
        up = actor.get_actor_up_vector()
    except Exception:
        return ""
    ax, ay, az = abs(up.x), abs(up.y), abs(up.z)
    if az >= 0.9:
        return "upright (its own up axis points up)" if up.z > 0 else "upside down (its own up axis points down)"
    if az <= 0.35:
        axis = "X" if ax >= ay else "Y"
        return ("lying on its side: its own up axis points along world " + axis +
                " (to stand it up again use rotation [0, yaw, 0])")
    return "tilted (its own up axis is at %d degrees from vertical)" % int(round(math.degrees(math.acos(min(1.0, az)))))

def _pixie_support_surface(actor, x, y, below_z, candidates=None):
    # Top Z of the highest solid surface under (x, y) at or below below_z (the template floor top is z=0): the real
    # collision first (a trace), the AABB rule below only when nothing with collision is under the point.
    # candidates: rows from _pixie_surface_candidates(actor); pass the same list to several probes to scan the level once.
    _traced = _pixie_trace_support(actor, x, y, below_z)
    if _traced is not None:
        return _traced
    if candidates is None:
        candidates = _pixie_surface_candidates(actor)
    self_name = ""
    try:
        self_name = actor.get_name()
    except Exception:
        pass
    best = None
    for row in candidates:
        try:
            name, ox, oy, oz, ex, ey, ez = row
            if self_name and name == self_name:
                continue
            if not (ox - ex - 2 <= x <= ox + ex + 2
                    and oy - ey - 2 <= y <= oy + ey + 2):
                continue
            top = oz + ez
            if top <= below_z + 1.0 and (best is None or top > best):
                best = top
        except Exception:
            continue
    return best

def _pixie_template_character_mesh():
    """(skeletal_mesh_asset, anim_class) of the project's default character, for new Character Blueprints.
    Without a mesh a fresh Character Blueprint is invisible in the level, which made 'create a hero' pointless."""
    candidates = []
    try:
        world = _get_editor_world()
        ws = world.get_world_settings() if world else None
        gm = ws.get_editor_property("default_game_mode") if ws else None
        if gm:
            gm_cdo = unreal.get_default_object(gm)
            pawn_cls = gm_cdo.get_editor_property("default_pawn_class")
            if pawn_cls is not None:
                pawn_cdo = unreal.get_default_object(pawn_cls)
                if pawn_cdo is not None:
                    candidates.append(pawn_cdo)
    except Exception:
        pass
    if not candidates:
        try:
            reg = unreal.AssetRegistryHelpers.get_asset_registry()
            for data in reg.get_assets(unreal.ARFilter(package_paths=["/Game"], recursive_paths=True)):
                if str(data.asset_name).lower() in ("bp_thirdpersoncharacter", "bp_firstpersoncharacter"):
                    asset = _pixie_load(str(data.package_name) + "." + str(data.asset_name))
                    cdo = _get_blueprint_cdo(asset) if asset else None
                    if cdo is not None:
                        candidates.append(cdo)
                    break
        except Exception:
            pass
    for cdo in candidates:
        try:
            comps = list(cdo.get_components_by_class(unreal.SkeletalMeshComponent))
            if not comps:
                continue
            comp = comps[0]
            mesh = _pixie_skel_mesh(comp)
            if mesh is None:
                continue
            anim = None
            try:
                anim = comp.get_editor_property("anim_class")
            except Exception:
                anim = None
            return mesh, anim
        except Exception:
            continue
    return None, None

def _get_blueprint_for_actor(actor):
    try:
        bp = unreal.BlueprintEditorLibrary.get_blueprint_asset(actor)
        if bp:
            return bp
    except Exception:
        pass
    try:
        cls = actor.get_class()
        if hasattr(unreal.EditorAssetLibrary, "get_blueprint_asset_for_class"):
            bp = unreal.EditorAssetLibrary.get_blueprint_asset_for_class(cls)
            if bp:
                return bp
    except Exception:
        pass
    try:
        return unreal.BlueprintEditorLibrary.get_blueprint_asset(actor.get_outer())
    except Exception:
        return None

_PIXIE_MAX_SNAP_LIFT = 250.0
# Out of a solid block the actor stands in: up to 6 m (the Third Person block is 2 m high, platforms up to ~5 m).
_PIXIE_MAX_BURIED_LIFT = 600.0

def _pixie_snap_to_surface(actor):
    # An actor whose bounds straddle a solid surface (a cube spawned at z=0 has its bottom 50 cm under the floor)
    # is lifted so its bottom rests ON that surface. Returns (new_location, info) or (None, None) if unchanged.
    # A lift above 2.5 m means the bounds are not the real geometry: nothing is moved and info says why.
    try:
        origin, extent = _pixie_actor_bounds(actor)
    except Exception:
        return None, None
    if extent.x <= 0 or extent.y <= 0 or extent.z <= 0:
        return None, None
    try:
        cur = actor.get_actor_location()
    except Exception:
        return None, None
    bottom = origin.z - extent.z
    top = origin.z + extent.z
    buried = _pixie_buried_in(actor, origin, extent)
    if buried is not None:
        # Inside a solid block (not just straddling a floor): stand it ON that block, where it can be seen.
        lift = buried[1] - bottom
        if lift > _PIXIE_MAX_BURIED_LIFT:
            return None, {"inside": buried[0], "inside_top_z": round(buried[1], 2), "bottom_before": round(bottom, 2),
                          "refused": ("the actor is INSIDE the solid «%s» (its top is %g cm higher), too deep to lift "
                                      "it out automatically: it is NOT visible there — move it to a free spot with "
                                      "ue_teleport_actor" % (buried[0], round(lift, 1)))}
        return (unreal.Vector(cur.x, cur.y, cur.z + lift),
                {"surface_z": round(buried[1], 2), "bottom_before": round(bottom, 2), "lifted_by": round(lift, 2),
                 "was_inside": buried[0]})
    surface = _pixie_support_surface(actor, origin.x, origin.y, cur.z)
    if surface is None:
        return None, None
    if bottom < surface - 0.5 and top > surface + 0.5:
        lift = surface - bottom
        if lift > _PIXIE_MAX_SNAP_LIFT:
            return None, {"surface_z": round(surface, 2), "bottom_before": round(bottom, 2),
                          "lifted_by": round(lift, 2),
                          "refused": ("the actor would have to move %g cm up to reach the surface, so the bounds "
                                      "look wrong (editor-only visuals) and it was left where it was" % lift)}
        new_loc = unreal.Vector(cur.x, cur.y, cur.z + lift)
        info = {"surface_z": round(surface, 2), "bottom_before": round(bottom, 2), "lifted_by": round(lift, 2)}
        return new_loc, info
    return None, None

def _pixie_bottom_z(actor):
    """World Z of the actor's lowest real geometry point (the actor location for a light)."""
    try:
        origin, extent = _pixie_actor_bounds(actor)
        return round(origin.z - extent.z, 2)
    except Exception:
        return None

def _gather_subobject_handles(actor, blueprint=None):
    sds = _sds()
    if blueprint:
        return list(sds.k2_gather_subobject_data_for_blueprint(blueprint))
    return list(sds.k2_gather_subobject_data_for_instance(actor))

def _iter_actor_components(actor, blueprint=None, component_class=None):
    if blueprint is None and isinstance(actor, unreal.Actor):
        blueprint = _get_blueprint_for_actor(actor)
    # Check: component_class must be a real UE class, not an arbitrary object
    if component_class is not None and hasattr(component_class, 'static_class'):
        filter_cls = component_class
    else:
        filter_cls = unreal.ActorComponent.static_class()
    seen = set()
    for handle in _gather_subobject_handles(actor, blueprint):
        data = unreal.SubobjectDataBlueprintFunctionLibrary.get_data(handle)
        if unreal.SubobjectDataBlueprintFunctionLibrary.is_actor(data):
            continue
        # get_associated_object exists from UE 5.6 only; get_object exists in every UE 5 version (and is also what
        # COMPONENTS_SCRIPT tries first). getattr keeps 5.0-5.5 from raising AttributeError.
        getter = (getattr(unreal.SubobjectDataBlueprintFunctionLibrary, "get_object", None)
                  or getattr(unreal.SubobjectDataBlueprintFunctionLibrary, "get_associated_object", None))
        obj = getter(data) if getter is not None else None
        if not isinstance(obj, unreal.ActorComponent):
            continue
        if not unreal.MathLibrary.class_is_child_of(obj.get_class(), filter_cls):
            continue
        oid = id(obj)
        if oid in seen:
            continue
        seen.add(oid)
        try:
            display = unreal.SubobjectDataBlueprintFunctionLibrary.get_display_name(data)
        except Exception:
            display = obj.get_name()
        yield obj, display or obj.get_name()

def _list_components(actor, component_class=None, blueprint=None):
    rows = []
    if isinstance(actor, unreal.Blueprint):
        cdo = _get_blueprint_cdo(actor)
        if not cdo:
            return rows
        src_actor = cdo
        src_bp = actor if blueprint is None else blueprint
    else:
        src_actor = actor
        src_bp = blueprint if blueprint else _get_blueprint_for_actor(actor)

    got = list(_iter_actor_components(src_actor, src_bp, component_class))
    if got:
        for comp, display in got:
            rows.append((comp, display))
    else:
        # UE 5.0's Python bindings drop the native FSubobjectDataHandle pointer: the SubobjectData walk above
        # yields nothing, so fall back to the actor/CDO's own component list (no display names, object names).
        cls = component_class if component_class else unreal.ActorComponent
        try:
            for comp in src_actor.get_components_by_class(cls):
                rows.append((comp, comp.get_name()))
        except Exception:
            pass
    return rows

def _pixie_flat_name(text):
    return "".join(ch for ch in str(text or "").lower() if ch.isalnum())


def _find_component(owner, component_name="", component_class=None):
    """Component by name, display name or class. Exact match first, then partial either way ('CollisionComponent'
    finds TriggerBox's 'CollisionComp'), then the class name ('Box' -> BoxComponent); a 'collision' request with no
    such name falls back to the owner's collision primitive (UE 5.8 live test: "component 'CollisionComponent' not
    found" on a TriggerBox)."""
    want = _pixie_flat_name(component_name)
    cls_name = component_class if isinstance(component_class, str) else ""
    rows = list(_list_components(owner, getattr(unreal, cls_name, None) if cls_name else component_class))
    if not want:
        return rows[0] if rows else (None, None)
    def _names(comp, display):
        return [_pixie_flat_name(comp.get_name()), _pixie_flat_name(display)]
    for comp, display in rows:
        if want in _names(comp, display):
            return comp, display
    for comp, display in rows:
        if any(n and want in n for n in _names(comp, display)):
            return comp, display
    for comp, display in rows:
        if any(n and len(n) >= 4 and n in want for n in _names(comp, display)):
            return comp, display
    for comp, display in rows:
        try:
            cname = _pixie_flat_name(comp.get_class().get_name())
        except Exception:
            cname = ""
        if cname and (cname == want or cname == want + "component" or (len(want) >= 3 and cname.startswith(want))):
            return comp, display
    if "collision" in want or want in ("shape", "trigger", "hitbox"):
        prim = _pixie_primitive_of(owner) if not isinstance(owner, unreal.Blueprint) else None
        if prim is not None:
            for comp, display in rows:
                if comp == prim:
                    return comp, display
            return prim, prim.get_name()
    return None, None


def _pixie_component_names(owner, limit=20):
    """'Name (Class)' of the owner's components, for errors: the model picks a real one instead of guessing."""
    out = []
    try:
        for comp, display in _list_components(owner):
            try:
                cls = comp.get_class().get_name()
            except Exception:
                cls = "?"
            out.append(f"{display or comp.get_name()} ({cls})")
            if len(out) >= limit:
                break
    except Exception:
        pass
    return out


def _pixie_component_error(owner, wanted):
    names = _pixie_component_names(owner)
    try:
        owner_name = owner.get_name()
    except Exception:
        owner_name = "the object"
    return {"error": f"Component '{wanted}' not found on {owner_name}",
            "available_components": names,
            "hint": "use one of available_components exactly (name before the brackets)"}


def _pixie_is_missing_prop(value):
    text = str(value) if isinstance(value, str) else ""
    return text.startswith("<error") or ": no property '" in text or "Failed to find property" in text


def _pixie_read_with_components(actor, properties):
    """Reads properties on an actor; the ones the actor lacks (RelativeScale3D, StaticMesh, collision...) are read on
    its root component first, then on the other components. Returns (rows, routed {prop: component})."""
    rows = _toolset_get_properties(actor, properties)
    routed = {}
    missing = [p for p in properties if _pixie_is_missing_prop(rows.get(p))]
    if not missing:
        return rows, routed
    order = []
    try:
        root = actor.root_component
        if root is not None:
            order.append((root, root.get_name()))
    except Exception:
        pass
    for comp, display in _list_components(actor):
        if all(comp != c for c, _ in order):
            order.append((comp, display or comp.get_name()))
    for prop in missing:
        for comp, display in order:
            try:
                rows[prop] = _serialize(_pixie_read_prop(comp, prop))
                routed[prop] = display
                break
            except Exception:
                continue
    return rows, routed

def _pixie_special_prop(obj, prop):
    """ActorLabel/FolderPath are methods, not UPROPERTYs, and Location/Rotation/Scale are not properties of an
    ACTOR at all: reading them with get_editor_property always failed with an <error: ...> string that littered
    every ue_get_actor_info / ue_inspect_properties reply (C5, D3). Returns (handled, value)."""
    key = _normalize_prop_name(str(prop or "").strip()).lower().replace("_", "").replace(" ", "")
    _actor_cls = getattr(unreal, "Actor", None)
    _is_actor = _actor_cls is not None and isinstance(obj, _actor_cls)
    if key in ("actorlabel", "label"):
        return True, _serialize(_safe_label(obj)) if _is_actor else None
    if _is_actor and key in ("location", "actorlocation", "relativelocation", "worldlocation", "actorrelativelocation"):
        try:
            return True, _serialize(obj.get_actor_location())
        except Exception:
            return True, None
    if _is_actor and key in ("rotation", "actorrotation", "relativerotation", "worldrotation", "actorrelativerotation"):
        try:
            return True, _serialize(obj.get_actor_rotation())
        except Exception:
            return True, None
    if _is_actor and key in ("scale", "actorscale", "actorscale3d", "relativescale3d", "relativescale"):
        try:
            return True, _serialize(obj.get_actor_scale3d())
        except Exception:
            return True, None
    if key in ("folder_path", "folderpath"):
        if _is_actor:
            for attr in ("get_folder_path",):
                fn = getattr(obj, attr, None)
                if fn is not None:
                    try:
                        return True, _serialize(fn())
                    except Exception:
                        pass
            try:
                return True, _serialize(obj.get_editor_property("folder_path"))
            except Exception:
                return True, ""
        return True, None
    return False, None

def _toolset_get_properties(obj, properties):
    """Returns a dict (parsed from ToolsetLibrary JSON string)."""
    result = {}
    remaining = []
    for prop in properties:
        handled, value = _pixie_special_prop(obj, prop)
        if handled:
            result[prop] = value
        elif _pixie_pseudo_kind(obj, prop):
            try:
                result[prop] = _pixie_read_prop(obj, prop)
            except Exception as exc:
                result[prop] = str(exc)[:400]
        else:
            remaining.append(prop)
    if not remaining:
        return result
    if hasattr(unreal, "ToolsetLibrary"):
        try:
            raw = unreal.ToolsetLibrary.get_object_properties(obj, [_normalize_prop_name(p) for p in remaining])
            data = json.loads(raw) if isinstance(raw, str) else (raw if isinstance(raw, dict) else {})
            if isinstance(data, dict) and data:
                data.update(result)
                return data
        except Exception:
            pass
    for prop in remaining:
        try:
            result[prop] = _serialize(_pixie_read_prop(obj, prop))
        except Exception as exc:
            _msg = str(exc)
            if "no property" in _msg or "Failed to find property" in _msg:
                result[prop] = _msg[:240]   # a hint the model can act on, no <error: …> noise
            else:
                # A real read failure (wrong type, restricted property, engine error) must stay recognizable:
                # the model saw a bare string and took it for the property value (review of 1.7.6).
                result[prop] = "<error: %s>" % _msg[:240]
    return result

def _pixie_struct_kind(obj, prop):
    """Name of the typed struct a property holds (Color, Vector, Rotator, LinearColor) or None."""
    try:
        name = _resolve_prop_name(obj, prop)
        current = obj.get_editor_property(name)
    except Exception:
        return None
    for cls_name in ("Color", "Vector", "Rotator", "LinearColor"):
        cls = getattr(unreal, cls_name, None)
        if cls is not None and isinstance(current, cls):
            return cls_name
    return None

def _toolset_set_properties(obj, values_json):
    data = _parse_value(values_json)
    handled = set()
    if isinstance(data, dict):
        # unreal.ToolsetLibrary.set_object_properties returns success but silently zeroes FColor
        # (LightColor [255, 200, 100] came back as [0, 0, 0]) and has no type info for structs.
        # Typed struct values go through _apply_property, which converts by type and verifies by reading back.
        special = [k for k in data if _pixie_needs_apply(obj, k)]
        if special:
            obj.modify()
            for key in special:
                val = data[key]
                _apply_property(obj, key, json.dumps(val, ensure_ascii=False) if isinstance(val, (dict, list)) else str(val))
                handled.add(key)
            rest = {k: v for k, v in data.items() if k not in handled}
            if not rest:
                return True
            values_json = json.dumps(rest, ensure_ascii=False)
    if hasattr(unreal, "ToolsetLibrary"):
        try:
            obj.modify()
            return unreal.ToolsetLibrary.set_object_properties(obj, values_json)
        except Exception:
            pass
    if not isinstance(data, dict):
        return False
    obj.modify()
    for key, val in data.items():
        if key in handled:
            continue
        snaked = _normalize_prop_name(key)
        _apply_property(obj, snaked, json.dumps(val) if isinstance(val, (dict, list)) else str(val))
    return True

def _resolve_prop_name(obj, prop):
    """The real property name: the model writes it as in the Details panel ("AtmosphereSunLight"), while in C++ it is
    bAtmosphereSunLight and in Python atmosphere_sun_light. Try every form; if none fits,
    return an error with similar names so the model picks an existing one instead of making one up."""
    import difflib
    base = (prop or "").strip()
    snake = _camel_to_snake(base)
    candidates = [_normalize_prop_name(base), base, snake, "b" + base, base[1:] if base[:1] == "b" and base[1:2].isupper() else ""]
    for name in candidates:
        if not name:
            continue
        try:
            obj.get_editor_property(name)
            return name
        except Exception:
            continue
    names = [n for n in dir(obj) if not n.startswith("_")]
    close = difflib.get_close_matches(snake, names, 6, 0.5)
    hint = (" Similar: " + ", ".join(close)) if close else ""
    if "material" in snake:
        hint += (" Material slots are not a plain property: use ue_set_material(target=..., material_path=..., "
                 "component_name=optional) for an actor or a Blueprint component.")
    raise Exception(f"{obj.get_class().get_name()}: no property '{prop}'.{hint}")

# Settings that the Details panel shows like properties but that are not UPROPERTYs of the component: collision
# lives in the BodyInstance struct behind setter functions, Two Sided belongs to the material (UE 5.8 live test:
# "BoxComponent: no property 'CollisionEnabled'", "StaticMeshComponent: no property 'CollisionProfiles'",
# "no property 'bTwoSidedMaterial'"). Same API on 5.0-5.8: set_collision_enabled / set_collision_profile_name /
# set_collision_object_type and the body_instance struct exist on every supported version.
_PIXIE_PSEUDO_KEYS = {
    "collisionenabled": "collision_enabled", "collision": "collision_enabled", "collisiontype": "collision_enabled",
    "bodyinstancecollisionenabled": "collision_enabled", "collisionmode": "collision_enabled",
    "collisionprofilename": "collision_profile", "collisionprofile": "collision_profile",
    "collisionprofiles": "collision_profile", "collisionpreset": "collision_profile",
    "collisionpresets": "collision_profile", "bodyinstancecollisionprofilename": "collision_profile",
    "profilename": "collision_profile", "collisionresponsepreset": "collision_profile",
    "objecttype": "object_type", "collisionobjecttype": "object_type", "bodyinstanceobjecttype": "object_type",
    "twosided": "two_sided", "twosidedmaterial": "two_sided", "btwosidedmaterial": "two_sided",
    "btwosided": "two_sided", "doublesided": "two_sided",
}


def _pixie_pseudo_kind(obj, prop):
    key = str(prop or "").strip().lower()
    for ch in ("_", " ", ".", "-", "(", ")"):
        key = key.replace(ch, "")
    kind = _PIXIE_PSEUDO_KEYS.get(key)
    if kind == "two_sided":
        # On a Material the property is real (two_sided): no pseudo handling there.
        for cls_name in ("MaterialInterface",):
            cls = getattr(unreal, cls_name, None)
            if cls is not None and isinstance(obj, cls):
                return None
    return kind


def _pixie_primitive_of(obj):
    """The PrimitiveComponent that holds collision for obj: obj itself, an actor's root, or its first primitive."""
    prim_cls = getattr(unreal, "PrimitiveComponent", None)
    if prim_cls is None:
        return None
    if isinstance(obj, prim_cls):
        return obj
    actor_cls = getattr(unreal, "Actor", None)
    if actor_cls is not None and isinstance(obj, actor_cls):
        try:
            root = obj.root_component
            if isinstance(root, prim_cls):
                return root
        except Exception:
            pass
        try:
            for comp in obj.get_components_by_class(prim_cls):
                return comp
        except Exception:
            pass
    return None


def _pixie_enum_value(enum_cls, raw, bool_true=None, bool_false=None):
    """'QueryOnly' / 'query only' / 'Collision Enabled (Query Only)' / True -> enum member; raises with the options."""
    if enum_cls is not None and isinstance(raw, enum_cls):
        return raw
    if isinstance(raw, bool) or str(raw).strip().lower() in ("true", "false", "on", "off", "yes", "no"):
        on = raw if isinstance(raw, bool) else str(raw).strip().lower() in ("true", "on", "yes")
        name = bool_true if on else bool_false
        if name and hasattr(enum_cls, name):
            return getattr(enum_cls, name)
    members = [n for n in dir(enum_cls) if n.isupper() and not n.startswith("_")]
    def _flat(text):
        return "".join(ch for ch in str(text).lower() if ch.isalnum())
    want = _flat(raw)
    for prefix in ("collisionenabled", "ecc", "ecollisionchannel"):
        if want.startswith(prefix) and len(want) > len(prefix):
            want = want[len(prefix):]
    for name in members:
        if _flat(name) == want:
            return getattr(enum_cls, name)
    for name in members:
        if want and (_flat(name).endswith(want) or want.endswith(_flat(name))):
            return getattr(enum_cls, name)
    try:
        number = int(str(raw).strip())
        for name in members:
            if int(getattr(enum_cls, name)) == number:
                return getattr(enum_cls, name)
    except Exception:
        pass
    raise Exception(f"unknown value {raw!r}; one of: " + ", ".join(members))


def _pixie_is_enum(value):
    base = getattr(unreal, "EnumBase", None)
    return base is not None and isinstance(value, base)


def _pixie_enum_text(value):
    try:
        return str(value.name) if hasattr(value, "name") else str(value)
    except Exception:
        return str(value)


_TWO_SIDED_HINT = ("Two Sided is a setting of the MATERIAL, not of the component or actor. Read which material the "
                   "mesh uses (ue_inspect_properties / ue_get_actor_info), make an own copy if it is a shared template "
                   "material (/Game/LevelPrototyping, StarterContent, /Engine — changing it changes every object "
                   "that uses it), set two_sided=true on that material (ue_material_edit op set_material, props "
                   "two_sided=true), and assign it with "
                   "ue_set_material.")


def _pixie_pseudo_get(obj, kind):
    if kind == "two_sided":
        raise Exception(_TWO_SIDED_HINT)
    prim = _pixie_primitive_of(obj)
    if prim is None:
        raise Exception(f"{obj.get_class().get_name()} has no collision (no PrimitiveComponent); collision is set on "
                        "a mesh/shape component (StaticMesh, Box, Sphere, Capsule).")
    if kind == "collision_enabled":
        return _pixie_enum_text(prim.get_collision_enabled())
    if kind == "collision_profile":
        return str(prim.get_collision_profile_name())
    if kind == "object_type":
        return _pixie_enum_text(prim.get_collision_object_type())
    raise Exception(f"unknown setting {kind}")


def _pixie_body_field(prim, field, value):
    # Fallback for components where the setter is unavailable (some templates): write the BodyInstance struct.
    body = prim.get_editor_property("body_instance")
    body.set_editor_property(field, value)
    prim.set_editor_property("body_instance", body)


def _pixie_pseudo_set(obj, kind, raw):
    """Sets a pseudo-property and returns the value read back."""
    if kind == "two_sided":
        raise Exception(_TWO_SIDED_HINT)
    prim = _pixie_primitive_of(obj)
    if prim is None:
        raise Exception(f"{obj.get_class().get_name()} has no collision (no PrimitiveComponent); set collision on "
                        "its mesh/shape component (StaticMesh, Box, Sphere, Capsule).")
    value = _parse_value(raw) if isinstance(raw, str) else raw
    prim.modify()
    if kind == "collision_enabled":
        enum_val = _pixie_enum_value(unreal.CollisionEnabled, value, "QUERY_AND_PHYSICS", "NO_COLLISION")
        try:
            prim.set_collision_enabled(enum_val)
        except Exception:
            _pixie_body_field(prim, "collision_enabled", enum_val)
        got = prim.get_collision_enabled()
        if got != enum_val:
            raise Exception(f"collision_enabled stayed {_pixie_enum_text(got)} (the collision preset may override it: "
                            "set CollisionProfileName to 'Custom' first, or pick a preset)")
        return _pixie_enum_text(got)
    if kind == "collision_profile":
        name = str(value).strip()
        presets = {"blockall": "BlockAll", "overlapall": "OverlapAll", "nocollision": "NoCollision",
                   "trigger": "Trigger", "pawn": "Pawn", "blockalldynamic": "BlockAllDynamic",
                   "overlapalldynamic": "OverlapAllDynamic", "custom": "Custom", "physicsactor": "PhysicsActor",
                   "invisiblewall": "InvisibleWall", "ui": "UI", "ragdoll": "Ragdoll", "spectator": "Spectator"}
        name = presets.get(name.lower().replace(" ", "").replace("_", ""), name)
        try:
            prim.set_collision_profile_name(unreal.Name(name))
        except Exception:
            _pixie_body_field(prim, "collision_profile_name", unreal.Name(name))
        got = str(prim.get_collision_profile_name())
        if got.lower() != name.lower():
            raise Exception(f"collision profile '{name}' was not accepted (kept '{got}'). Presets: BlockAll, "
                            "BlockAllDynamic, OverlapAll, OverlapAllDynamic, NoCollision, Trigger, Pawn, PhysicsActor, "
                            "InvisibleWall, Custom (or a profile from Project Settings > Collision)")
        return got
    if kind == "object_type":
        enum_val = _pixie_enum_value(unreal.CollisionChannel, value)
        try:
            prim.set_collision_object_type(enum_val)
        except Exception:
            _pixie_body_field(prim, "object_type", enum_val)
        return _pixie_enum_text(prim.get_collision_object_type())
    raise Exception(f"unknown setting {kind}")


def _pixie_snake_of(prop):
    """'bCastShadow' / 'CastShadow' / 'cast_shadow' -> 'cast_shadow' (for set_/get_/is_ accessors)."""
    name = str(prop or "").strip()
    if name[:1] == "b" and name[1:2].isupper():
        name = name[1:]
    return _camel_to_snake(name)


def _pixie_accessor_value(obj, snake):
    """Value of a function-backed setting (get_<x> / is_<x>) or raises."""
    extra = {"simulate_physics": ("is_simulating_physics",), "visibility": ("is_visible",),
             "hidden_in_game": ("is_hidden_in_game",)}.get(snake, ())
    for getter in ("get_" + snake, "is_" + snake, "get_b" + snake) + extra:
        fn = getattr(obj, getter, None)
        if callable(fn):
            try:
                return fn()
            except TypeError:
                continue
    raise AttributeError(snake)


def _pixie_read_prop(obj, prop):
    """Reads what the model calls a property: special actor values, collision/two-sided pseudo settings, real
    UPROPERTYs in any spelling, and function-backed settings (get_/is_). Raises with hints when nothing fits."""
    handled, value = _pixie_special_prop(obj, prop)
    if handled:
        return value
    kind = _pixie_pseudo_kind(obj, prop)
    if kind:
        return _pixie_pseudo_get(obj, kind)
    try:
        return _serialize(obj.get_editor_property(_resolve_prop_name(obj, prop)))
    except Exception as exc:
        try:
            return _serialize(_pixie_accessor_value(obj, _pixie_snake_of(prop)))
        except Exception:
            raise exc


def _pixie_needs_apply(obj, key):
    """True when a key must go through _apply_property (typed struct, pseudo setting, or a name UE does not know
    as a property) instead of ToolsetLibrary.set_object_properties, which reported success for unknown names."""
    if _pixie_pseudo_kind(obj, key):
        return True
    if _pixie_struct_kind(obj, key) is not None:
        return True
    try:
        _resolve_prop_name(obj, key)
        return False
    except Exception:
        return True


def _pixie_color_from_raw(value):
    """[r, g, b(, a)] 0..255 (or 0..1 normalized) -> unreal.Color (FColor); None when it is not a colour."""
    if not isinstance(value, (list, tuple)) or len(value) < 3:
        return None
    try:
        nums = [float(v) for v in value[:4]]
    except (TypeError, ValueError):
        return None
    if max(nums[:3]) <= 1.0 and max(nums[:3]) > 0.0:
        nums = [v * 255.0 for v in nums]
    rgb = [max(0, min(255, int(round(v)))) for v in nums[:3]]
    alpha = max(0, min(255, int(round(nums[3])))) if len(nums) > 3 else 255
    return unreal.Color(r=rgb[0], g=rgb[1], b=rgb[2], a=alpha)


def _pixie_verify_struct(prop, want, got):
    """Raises when UE kept something other than what was asked (silent corruption used to report ✅)."""
    color_cls = getattr(unreal, "Color", None)
    vector_cls = getattr(unreal, "Vector", None)
    rotator_cls = getattr(unreal, "Rotator", None)
    linear_cls = getattr(unreal, "LinearColor", None)
    if color_cls is not None and isinstance(want, color_cls) and isinstance(got, color_cls):
        if [int(want.r), int(want.g), int(want.b)] != [int(got.r), int(got.g), int(got.b)]:
            raise RuntimeError(f"{prop}: Unreal kept [{got.r},{got.g},{got.b}] instead of [{want.r},{want.g},{want.b}]")
    elif vector_cls is not None and isinstance(want, vector_cls) and isinstance(got, vector_cls):
        if any(abs(a - b) > 0.01 for a, b in ((want.x, got.x), (want.y, got.y), (want.z, got.z))):
            raise RuntimeError(f"{prop}: Unreal kept [{got.x:.2f},{got.y:.2f},{got.z:.2f}] instead of the requested value")
    elif rotator_cls is not None and isinstance(want, rotator_cls) and isinstance(got, rotator_cls):
        if any(abs(a - b) > 0.01 for a, b in ((want.pitch, got.pitch), (want.yaw, got.yaw), (want.roll, got.roll))):
            raise RuntimeError(f"{prop}: Unreal kept pitch={got.pitch:.2f} yaw={got.yaw:.2f} roll={got.roll:.2f} instead of the requested rotation")
    elif linear_cls is not None and isinstance(want, linear_cls) and isinstance(got, linear_cls):
        if any(abs(a - b) > 0.005 for a, b in ((want.r, got.r), (want.g, got.g), (want.b, got.b), (want.a, got.a))):
            raise RuntimeError(f"{prop}: Unreal kept [{got.r:.3f},{got.g:.3f},{got.b:.3f}] instead of the requested colour")


def _pixie_coerce_like(current, value, what=""):
    """A parsed list -> the struct type a function-backed setter expects (LinearColor / Color / Vector / Rotator).
    Colours given as 0-255 are sRGB: converted like the editor's colour picker (FColor -> FLinearColor)."""
    linear_cls = getattr(unreal, "LinearColor", None)
    color_cls = getattr(unreal, "Color", None)
    if isinstance(value, dict):
        low = {str(k).lower(): v for k, v in value.items()}
        if all(k in low for k in ("r", "g", "b")):
            value = [low["r"], low["g"], low["b"]] + ([low["a"]] if "a" in low else [])
        elif all(k in low for k in ("x", "y", "z")):
            value = [low["x"], low["y"], low["z"]]
    if not isinstance(value, (list, tuple)) or len(value) < 3:
        return value
    try:
        nums = [float(v) for v in value[:4]]
    except (TypeError, ValueError):
        raise Exception(f"{what}: expected numbers, got {value!r}")
    if linear_cls is not None and isinstance(current, linear_cls):
        if max(nums[:3]) > 1.0:
            col = _pixie_color_from_raw(nums)
            try:
                return unreal.MathLibrary.conv_color_to_linear_color(col)
            except Exception:
                return linear_cls(col.r / 255.0, col.g / 255.0, col.b / 255.0, col.a / 255.0)
        return linear_cls(nums[0], nums[1], nums[2], nums[3] if len(nums) > 3 else 1.0)
    if color_cls is not None and isinstance(current, color_cls):
        return _pixie_color_from_raw(nums)
    if isinstance(current, unreal.Vector):
        return unreal.Vector(nums[0], nums[1], nums[2])
    if isinstance(current, unreal.Rotator):
        return unreal.Rotator(pitch=nums[0], yaw=nums[1], roll=nums[2])
    return value


def _pixie_check_same(what, want, got):
    """Raises when a function-backed setter kept something else (rgb of colours, xyz of vectors)."""
    linear_cls = getattr(unreal, "LinearColor", None)
    color_cls = getattr(unreal, "Color", None)
    pairs = None
    if linear_cls is not None and isinstance(want, linear_cls) and isinstance(got, linear_cls):
        pairs, tol = ((want.r, got.r), (want.g, got.g), (want.b, got.b)), 0.01
    elif color_cls is not None and isinstance(want, color_cls) and isinstance(got, color_cls):
        pairs, tol = ((want.r, got.r), (want.g, got.g), (want.b, got.b)), 1.5
    elif isinstance(want, unreal.Vector) and isinstance(got, unreal.Vector):
        pairs, tol = ((want.x, got.x), (want.y, got.y), (want.z, got.z)), 0.01
    if pairs and any(abs(a - b) > tol for a, b in pairs):
        raise Exception(f"{what}: Unreal kept {_serialize(got)} instead of the requested value")


def _pixie_asset_for_property(raw, current):
    """'/Game/.../Asset' string for an object/class property (mesh, anim class...) -> the loaded object; else None."""
    text = str(raw or "").strip()
    if not text.startswith("/"):
        return None
    try:
        asset = _pixie_load(text)
    except Exception:
        return None
    if asset is None:
        return None
    obj_cls = getattr(unreal, "Object", None)
    class_cls = getattr(unreal, "Class", None)
    if isinstance(asset, unreal.Blueprint):
        try:
            asset = asset.generated_class()
        except Exception:
            pass
    if current is None:
        return asset
    try:
        if class_cls is not None and isinstance(current, class_cls):
            return asset if isinstance(asset, class_cls) else None
        if obj_cls is not None and isinstance(current, obj_cls):
            if class_cls is not None and isinstance(asset, class_cls):
                return asset
            return asset if isinstance(asset, type(current)) else None
    except Exception:
        return None
    return None

def _apply_property(obj, prop, raw_value):
    kind = _pixie_pseudo_kind(obj, prop)
    if kind:
        return _pixie_pseudo_set(obj, kind, raw_value)
    try:
        prop = _resolve_prop_name(obj, prop)
    except Exception as exc:
        # A function-backed setting (set_<x> with get_<x>/is_<x>): Mobility, SimulatePhysics, CastShadow...
        snake = _pixie_snake_of(prop)
        setter = getattr(obj, "set_" + snake, None)
        if not callable(setter):
            raise exc
        try:
            current = _pixie_accessor_value(obj, snake)
        except Exception:
            raise exc
        value = _parse_value(raw_value)
        if isinstance(current, bool):
            value = value if isinstance(value, bool) else str(value).strip().lower() in ("true", "1", "on", "yes")
        elif _pixie_is_enum(current):
            value = _pixie_enum_value(type(current), value)
        else:
            # [255, 200, 100] passed as is to set_light_color(FLinearColor) was clamped to WHITE and reported ✅
            # (UE 5.5 run A1.3, reproduced on 5.8): convert lists to the setter's struct type first.
            value = _pixie_coerce_like(current, value, snake)
        obj.modify()
        setter(value)
        after = _pixie_accessor_value(obj, snake)
        if isinstance(value, bool) and isinstance(after, bool) and after != value:
            hint = (" (physics needs a Movable component with a mesh and collision)" if "physics" in snake else "")
            raise Exception(f"{snake}: Unreal kept {after} instead of {value}{hint}")
        _pixie_check_same(snake, value, after)
        return after
    value = _parse_value(raw_value)
    current = None
    try:
        current = obj.get_editor_property(prop)
    except Exception:
        current = None
    color_cls = getattr(unreal, "Color", None)
    linear_cls = getattr(unreal, "LinearColor", None)
    if color_cls is not None and isinstance(current, color_cls):
        vals = value
        if isinstance(vals, dict):
            low = {str(k).lower(): v for k, v in vals.items()}
            if all(k in low for k in ("r", "g", "b")):
                vals = [low["r"], low["g"], low["b"], low.get("a", 255)]
        elif isinstance(vals, str):
            named = re.findall(r"([rgba])\\s*[=:]\\s*(-?[0-9.]+)", vals.lower())
            if named:
                data = {k: float(v) for k, v in named}
                if all(k in data for k in ("r", "g", "b")):
                    vals = [data["r"], data["g"], data["b"], data.get("a", 255)]
        colored = _pixie_color_from_raw(vals)
        if colored is None:
            raise Exception(f"{prop} is a colour (FColor): give [r, g, b] 0-255, e.g. [255, 200, 100] for warm light; got {raw_value!r}")
        value = colored
    elif isinstance(current, unreal.Vector):
        vals = _pixie_vec3(raw_value, "vector")
        if vals is None:
            raise Exception(f"{prop} expects [x, y, z], got {raw_value!r}")
        value = unreal.Vector(float(vals[0]), float(vals[1]), float(vals[2]))
    elif isinstance(current, unreal.Rotator):
        vals = _pixie_vec3(raw_value, "rotator")
        if vals is None:
            raise Exception(f"{prop} expects [pitch, yaw, roll], got {raw_value!r}")
        # Positionally unreal.Rotator is (roll, pitch, yaw); Pixie writes [pitch, yaw, roll] everywhere.
        value = unreal.Rotator(pitch=float(vals[0]), yaw=float(vals[1]), roll=float(vals[2]))
    elif linear_cls is not None and isinstance(current, linear_cls) and isinstance(value, (list, tuple)) and len(value) >= 3:
        alpha = float(value[3]) if len(value) > 3 else 1.0
        value = unreal.LinearColor(float(value[0]), float(value[1]), float(value[2]), alpha)
    elif _pixie_is_enum(current) and not isinstance(value, type(current)):
        # 'Movable' for Mobility, 'Stationary', 'QueryOnly'...: a str cannot be nativized as an enum.
        value = _pixie_enum_value(type(current), value)
    else:
        coerced = _pixie_asset_for_property(value, current)
        if coerced is not None:
            value = coerced
    obj.modify()
    try:
        obj.set_editor_property(prop, value)
    except TypeError as exc:
        if "material" in prop.lower():
            raise Exception(f"{prop}: {exc}. Material slots are not a plain property: use ue_set_material("
                            "target=..., material_path=..., component_name=optional) instead.")
        raise
    actual = obj.get_editor_property(prop)
    _pixie_verify_struct(prop, value, actual)
    return actual



def _component_snapshot(comp, display=None):
    row = {
        "name": comp.get_name(),
        "display_name": display or comp.get_name(),
        "class": comp.get_class().get_name() if comp.get_class() else "",
    }
    if isinstance(comp, unreal.SpringArmComponent):
        row["target_arm_length"] = comp.get_editor_property("target_arm_length")
        row["relative_rotation"] = _serialize(comp.get_editor_property("relative_rotation"))
        row["relative_location"] = _serialize(comp.get_editor_property("relative_location"))
        row["bUsePawnControlRotation"] = comp.get_editor_property("bUsePawnControlRotation")
    elif isinstance(comp, unreal.CameraComponent):
        row["relative_rotation"] = _serialize(comp.get_editor_property("relative_rotation"))
        row["relative_location"] = _serialize(comp.get_editor_property("relative_location"))
        row["field_of_view"] = comp.get_editor_property("field_of_view")
        row["bUsePawnControlRotation"] = comp.get_editor_property("bUsePawnControlRotation")
    else:
        try:
            row["relative_location"] = _serialize(comp.get_editor_property("relative_location"))
        except Exception:
            pass
        try:
            row["relative_rotation"] = _serialize(comp.get_editor_property("relative_rotation"))
        except Exception:
            pass
    return row

def _configure_camera_on_owner(owner, mode, arm_length, camera_pitch, camera_yaw, blueprint=None):
    changes = []
    target_arm = arm_length
    if target_arm is None:
        if mode == "first_person":
            target_arm = 0.0
        elif mode == "third_person":
            target_arm = 350.0
    pitch = 0.0 if camera_pitch is None else float(camera_pitch)
    yaw_override = None if camera_yaw is None else float(camera_yaw)

    for comp, display in _list_components(owner, unreal.SpringArmComponent, blueprint=blueprint):
        comp.modify()
        if target_arm is not None:
            before = comp.get_editor_property("target_arm_length")
            comp.set_editor_property("target_arm_length", float(target_arm))
            changes.append({"component": display, "property": "target_arm_length", "before": before, "after": float(target_arm)})
        if mode == "first_person":
            comp.set_editor_property("bUsePawnControlRotation", True)
            changes.append({"component": display, "property": "bUsePawnControlRotation", "after": True})
        elif mode == "third_person":
            comp.set_editor_property("bUsePawnControlRotation", True)
            changes.append({"component": display, "property": "bUsePawnControlRotation", "after": True})

    spring_arm_list = list(_list_components(owner, unreal.SpringArmComponent, blueprint=blueprint))

    for comp, display in _list_components(owner, unreal.CameraComponent, blueprint=blueprint):
        comp.modify()
        rot = comp.get_editor_property("relative_rotation")
        new_yaw = yaw_override if yaw_override is not None else rot.yaw
        before = _serialize(rot)
        comp.set_editor_property("relative_rotation", unreal.Rotator(pitch=float(pitch), yaw=float(new_yaw), roll=rot.roll))
        changes.append({"component": display, "property": "relative_rotation", "before": before, "after": [pitch, new_yaw, rot.roll]})
        if mode in ("first_person", "third_person"):
            comp.set_editor_property("bUsePawnControlRotation", False)
            changes.append({"component": display, "property": "bUsePawnControlRotation", "after": False})
        if mode == "first_person":
            loc_before = _serialize(comp.get_editor_property("relative_location"))
            comp.set_editor_property("relative_location", unreal.Vector(0.0, 0.0, 70.0))
            changes.append({"component": display, "property": "relative_location", "before": loc_before, "after": [0.0, 0.0, 70.0]})
        elif mode == "third_person" and not spring_arm_list:
            loc_before = _serialize(comp.get_editor_property("relative_location"))
            arm = float(target_arm if target_arm is not None else 300.0)
            x_offset = -arm
            comp.set_editor_property("relative_location", unreal.Vector(x_offset, 0.0, 70.0))
            changes.append({
                "component": display,
                "property": "relative_location",
                "before": loc_before,
                "after": [x_offset, 0.0, 70.0],
                "note": "no SpringArm — camera X offset from arm_length/target_arm",
            })

    owner.modify()
    return changes

def _configure_blueprint_camera(bp, mode, arm_length, camera_pitch, camera_yaw):
    changes = []
    err = None
    target_arm = arm_length
    if target_arm is None:
        if mode == "first_person":
            target_arm = 0.0
        elif mode == "third_person":
            target_arm = 350.0
    pitch = 0.0 if camera_pitch is None else float(camera_pitch)
    yaw_override = None if camera_yaw is None else float(camera_yaw)

    cdo = _get_blueprint_cdo(bp)
    if cdo:
        changes.extend(_configure_camera_on_owner(cdo, mode, arm_length, camera_pitch, camera_yaw, blueprint=bp))

    if changes:
        _compile_and_save_blueprint(bp)
    elif not cdo:
        err = "Blueprint has no CDO or camera components"
    return changes, err

def _resolve_blueprint_path(actor):
    bp = _get_blueprint_for_actor(actor)
    if bp:
        try:
            return bp.get_path_name()
        except Exception:
            pass
    try:
        cls_path = actor.get_class().get_path_name()
        if "_C" in cls_path:
            path = cls_path.split(".")[0]
            if path.startswith("/Game"):
                return path
    except Exception:
        pass
    return ""

def _resolve_blueprint_path_from_target(target):
    target = (target or "").strip()
    if target.startswith("/Game") or target.startswith("Game/"):
        return _normalize_game_path(target)
    actor = _find_actor(target)
    if actor:
        return _resolve_blueprint_path(actor)
    return ""

def _compile_and_save_blueprint(bp):
    """Compile and save a Blueprint (and its asset package).

    THIS FUNCTION USED TO BE MISSING from PIXIE_COMMON_HELPERS, yet it was called by
    SET_BLUEPRINT_PROPERTY_SCRIPT / CONFIGURE_CAMERA_SCRIPT / COMPILE_BLUEPRINT_SCRIPT,
    so any Blueprint edit/save failed with a NameError at runtime in UE.
    """
    if not bp:
        return False
    try:
        if hasattr(unreal, "BlueprintEditorLibrary"):
            unreal.BlueprintEditorLibrary.compile_blueprint(bp)
        elif hasattr(bp, "compile"):
            bp.compile()
    except Exception as exc:
        _output({"warning": f"compile failed: {exc}"})
    try:
        path = bp.get_path_name()
        pkg = path.split(".")[0] if "." in path else path
        if hasattr(unreal, "EditorAssetLibrary"):
            return bool(unreal.EditorAssetLibrary.save_asset(pkg, only_if_is_dirty=False))
        return True
    except Exception:
        return False
'''
