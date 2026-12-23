"""Guards execute_unreal_python against made-up API, plus a reference of the engine's real API (ue_api_lookup).

The main cause of errors in free-form code is that the model writes from memory: it calls functions from old
UE versions and mixes up class and method names. Such a script used to go to Unreal as is and fail midway,
having already changed something.

Now the code is checked INSIDE Unreal before running, against the live `unreal` module of the engine version
the user has open (no outdated lists or caches):
* syntax;
* whether every `unreal.Name` and `unreal.Class.method` exists;
* methods on variables whose type is visible from the code: `x = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)`,
  `v = unreal.Vector(...)`, `lib = unreal.EditorAssetLibrary`.
If something does not exist, the script is NOT run, and the model gets the closest real names.
The check is conservative: anything whose type is unknown (loop variables, function results) is left alone,
so it does not block working code. Calls to deprecated API run, but the reply includes
a warning.
"""

from __future__ import annotations

from ue_bridge import get_bridge, run_with_args

_GUARD = r'''
import ast as __pa
import difflib as __pdl
import warnings as __pw


def __pixie_close(name, pool, n=6):
    pool = [p for p in pool if not p.startswith("_")]
    low = name.lower()
    hits = [p for p in pool if low and (low in p.lower() or p.lower() in low) and len(p) > 2]
    hits.sort(key=lambda p: (abs(len(p) - len(name)), p))
    for p in __pdl.get_close_matches(name, pool, n=n, cutoff=0.6):
        if p not in hits:
            hits.insert(0, p)
    return hits[:n]


def __pixie_check(src):
    try:
        tree = __pa.parse(src)
    except SyntaxError as exc:
        return ["SyntaxError line %s: %s" % (exc.lineno, exc.msg)]
    aliases = {"unreal"}
    problems = []
    for node in __pa.walk(tree):
        if isinstance(node, __pa.Import):
            for a in node.names:
                if a.name == "unreal":
                    aliases.add(a.asname or "unreal")
        elif isinstance(node, __pa.ImportFrom) and node.module == "unreal":
            for a in node.names:
                if a.name != "*" and not hasattr(unreal, a.name):
                    problems.append("unreal.%s does not exist. Real names: %s" % (a.name, ", ".join(__pixie_close(a.name, dir(unreal))) or "-"))

    def is_unreal(expr):
        return isinstance(expr, __pa.Name) and expr.id in aliases

    def static(expr):
        """unreal.X -> object X; unreal.X.Y -> object Y (if X exists); otherwise None."""
        if isinstance(expr, __pa.Attribute) and is_unreal(expr.value):
            return getattr(unreal, expr.attr, None)
        return None

    def produced_class(expr):
        """Class of the object the expression returns, if it is unambiguously visible from the code."""
        if isinstance(expr, __pa.Call):
            f = expr.func
            if isinstance(f, __pa.Attribute) and is_unreal(f.value) and f.attr in (
                    "get_editor_subsystem", "get_engine_subsystem") and expr.args:
                cls = static(expr.args[0])
                return cls if isinstance(cls, type) else None
            cls = static(f)
            if isinstance(cls, type):
                return cls          # constructor: unreal.Vector(...)
        cls = static(expr)
        if isinstance(cls, type):
            return cls              # lib = unreal.EditorAssetLibrary (accesses go to the class itself)
        return None

    types = {}
    reassigned = set()
    for node in __pa.walk(tree):
        targets = []
        if isinstance(node, __pa.Assign):
            targets = [t for t in node.targets if isinstance(t, __pa.Name)]
            value = node.value
        elif isinstance(node, (__pa.AnnAssign, __pa.AugAssign)) and isinstance(node.target, __pa.Name):
            targets, value = [node.target], node.value
        for t in targets:
            cls = produced_class(value) if value is not None else None
            if t.id in types and types[t.id] is not cls:
                reassigned.add(t.id)
            types[t.id] = cls
    # Names that are bound somewhere else too (loops, with, function parameters): the type is unknown.
    for node in __pa.walk(tree):
        if isinstance(node, (__pa.For, __pa.comprehension)):
            for sub in __pa.walk(node.target):
                if isinstance(sub, __pa.Name):
                    reassigned.add(sub.id)
        elif isinstance(node, __pa.withitem) and node.optional_vars is not None:
            for sub in __pa.walk(node.optional_vars):
                if isinstance(sub, __pa.Name):
                    reassigned.add(sub.id)
        elif isinstance(node, __pa.arg):
            reassigned.add(node.arg)
        elif isinstance(node, (__pa.FunctionDef, __pa.ClassDef)):
            reassigned.add(node.name)
        elif isinstance(node, __pa.Global):
            reassigned.update(node.names)
    types = {k: v for k, v in types.items() if v is not None and k not in reassigned}

    # if hasattr(unreal, "X"): unreal.X — the script checks for itself, as code for several UE versions does.
    probed = {n.args[1].value for n in __pa.walk(tree)
              if isinstance(n, __pa.Call) and isinstance(n.func, __pa.Name) and n.func.id == "hasattr"
              and len(n.args) == 2 and isinstance(n.args[1], __pa.Constant)}
    seen = set()

    def report(owner_name, owner, attr):
        key = (owner_name, attr)
        if key in seen or attr in probed:
            return
        seen.add(key)
        alts = __pixie_close(attr, dir(owner))
        problems.append("%s.%s does not exist in this Unreal Engine. Real names: %s"
                        % (owner_name, attr, ", ".join(alts) if alts else "(no similar names)"))

    for node in __pa.walk(tree):
        if not isinstance(node, __pa.Attribute) or not isinstance(node.ctx, __pa.Load):
            continue
        base = node.value
        if is_unreal(base):
            if not hasattr(unreal, node.attr):
                report("unreal", unreal, node.attr)
            continue
        owner = static(base)
        if owner is not None:
            if isinstance(owner, type) and not hasattr(owner, node.attr):
                report("unreal." + base.attr, owner, node.attr)
            continue
        cls = None
        label = None
        if isinstance(base, __pa.Name) and base.id in types:
            cls, label = types[base.id], "%s (%s)" % (base.id, types[base.id].__name__)
        elif isinstance(base, __pa.Call):
            cls = produced_class(base)
            label = cls.__name__ if cls is not None else None
        if cls is not None and not hasattr(cls, node.attr):
            report(label, cls, node.attr)
    return problems


__pixie_problems = __pixie_check(__pixie_user_src)
if __pixie_problems:
    print(json.dumps({"error": "Script NOT executed - it uses API that does not exist in this engine "
                               "(nothing was changed). Fix these names using the real alternatives, or look them "
                               "up with ue_api_lookup: " + " | ".join(__pixie_problems[:8])}, ensure_ascii=False))
elif globals().get("__pixie_check_only"):
    print(json.dumps({"api_check": "ok"}))
else:
    with __pw.catch_warnings(record=True) as __pixie_warn:
        __pw.simplefilter("always", DeprecationWarning)
        exec(compile(__pixie_user_src, "<execute_unreal_python>", "exec"), globals())
    __pixie_dep = sorted({str(w.message)[:200] for w in __pixie_warn if issubclass(w.category, DeprecationWarning)})
    if __pixie_dep:
        print("Pixie warning: deprecated API used (works now, may break in other versions): " + " | ".join(__pixie_dep[:4]))
'''


def guarded_script(user_code: str, check_only: bool = False) -> str:
    """Script to send to UE: API check + running the user's code
    (check_only=True: check only, no execution; this is how the tests check recipe snippets)."""
    return f"__pixie_user_src = {user_code!r}\n__pixie_check_only = {bool(check_only)!r}\n{_GUARD}"


def run_guarded(user_code: str) -> str:
    return get_bridge().run_and_format(guarded_script(user_code))


# ---------------------------------------------------------------------------
# ue_api_lookup: search the REAL API of the open editor
# ---------------------------------------------------------------------------

_LOOKUP = r'''
import inspect as __pi

def __doc(obj, limit=220):
    try:
        d = (obj.__doc__ or "").strip()
    except Exception:
        d = ""
    d = " ".join(d.split())
    return d[:limit]

def __members(cls):
    out = []
    for name in dir(cls):
        if name.startswith("_"):
            continue
        out.append(name)
    return out

q = (query or "").strip()
result = {"query": q}

def __find_class(token):
    raw = str(token or "").replace("unreal.", "").strip()
    if not raw:
        return None
    for cand in (raw, raw[:1].upper() + raw[1:]):
        cls = getattr(unreal, cand, None)
        if isinstance(cls, type):
            return cls
    low = raw.replace("_", "").replace(" ", "").lower()
    for name in dir(unreal):
        if name.startswith("_"):
            continue
        if name.lower() == low:
            obj = getattr(unreal, name, None)
            if isinstance(obj, type):
                return obj
    return None

def __class_members(cls, words):
    hits = []
    for name in __members(cls):
        low = name.lower().replace("_", " ")
        if all(w in low for w in words):
            hits.append(name)
    hits.sort(key=len)
    return hits

_cls = None
_member_text = ""
if "." in q:
    cls_name, _member_text = q.split(".", 1)
    _cls = __find_class(cls_name)
    if _cls is None:
        names = [n for n in dir(unreal) if cls_name.lower() in n.lower()][:15]
        result["error"] = "class %s not found. Similar: %s" % (cls_name, ", ".join(names) or "-")
else:
    parts = q.replace("_", " ").split()
    if len(parts) >= 2:
        # "SkeletalMeshComponent set_material" / "EditorAssetLibrary delete_asset": a Class + method query
        _cls = __find_class(parts[0])
        if _cls is not None:
            _member_text = " ".join(parts[1:])

if _cls is not None:
    m = _member_text.strip().lower()
    words = [w for w in m.replace("_", " ").split() if w]
    all_hits = __class_members(_cls, words) if words else __members(_cls)
    result["class"] = _cls.__name__
    result["class_doc"] = __doc(_cls, 160)
    result["members"] = [{"name": n, "doc": __doc(getattr(_cls, n, None))} for n in all_hits[:int(limit)]]
    result["total_members"] = len(all_hits)
    if words and not all_hits:
        result["note"] = ("No member matches '%s' on %s. Members: %s" % (
            m, _cls.__name__, ", ".join(__members(_cls)[:25])))
elif "." not in q:
    words = [w for w in q.lower().replace("_", " ").split() if w]
    def score(name):
        low = name.lower()
        if not all(w in low for w in words):
            return None
        return (0 if low == "".join(words) else 1, len(name))
    classes = []
    for name in dir(unreal):
        if name.startswith("_"):
            continue
        s = score(name)
        if s is not None:
            classes.append((s, name))
    classes.sort()
    result["classes"] = [{"name": n, "doc": __doc(getattr(unreal, n, None), 140)} for _, n in classes[:int(limit)]]
    # Methods with this name on editor libraries and subsystems (that is where almost everything useful lives).
    if words:
        methods = []
        for name in dir(unreal):
            if not (name.endswith("Library") or name.endswith("Subsystem") or name.endswith("Utilities")
                    or name.endswith("Helpers") or name.endswith("Statics")):
                continue
            obj = getattr(unreal, name, None)
            if not isinstance(obj, type):
                continue
            for member in __members(obj):
                low = member.lower().replace("_", " ")
                if all(w in low for w in words):
                    methods.append("%s.%s" % (name, member))
                    if len(methods) >= 3 * int(limit):
                        break
        methods.sort(key=len)
        result["methods"] = [{"name": m, "doc": __doc(getattr(getattr(unreal, m.split(".")[0]), m.split(".")[1], None))}
                             for m in methods[:int(limit)]]
try:
    result["engine"] = unreal.SystemLibrary.get_engine_version()
except Exception:
    pass
_output(result)
'''


def api_lookup(query: str, limit: int = 12) -> str:
    query = (query or "").strip()
    if not query:
        return "❌ Give a query: a class (EditorActorSubsystem), a method (spawn actor) or Class.method (EditorAssetLibrary.load)."
    return run_with_args(_LOOKUP, query=query, limit=max(3, min(int(limit or 12), 40)))
