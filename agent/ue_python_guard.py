"""Защита execute_unreal_python от выдуманного API и справочник реального API движка (ue_api_lookup).

Главная причина ошибок свободного кода — модель пишет по памяти: вызывает функции из старых версий
UE, путает имена классов и методов. Раньше такой скрипт уходил в Unreal как есть и падал на середине,
успев что-то изменить.

Теперь перед выполнением код проверяется ВНУТРИ Unreal, по живому модулю `unreal` той версии движка,
что открыта у пользователя (никаких устаревших списков и кэшей):
* синтаксис;
* каждое `unreal.Имя` и `unreal.Класс.метод` — существует ли;
* методы у переменных, тип которых виден из кода: `x = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)`,
  `v = unreal.Vector(...)`, `lib = unreal.EditorAssetLibrary`.
Если что-то не существует, скрипт НЕ выполняется, а модель получает ближайшие реальные имена.
Проверка консервативная: то, чей тип не известен (переменные цикла, результаты функций), не трогается,
поэтому рабочий код она не блокирует. Вызовы устаревшего API выполняются, но в ответе появляется
предупреждение.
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
        """unreal.X -> объект X; unreal.X.Y -> объект Y (если X существует); иначе None."""
        if isinstance(expr, __pa.Attribute) and is_unreal(expr.value):
            return getattr(unreal, expr.attr, None)
        return None

    def produced_class(expr):
        """Класс объекта, который вернёт выражение, если он однозначно виден из кода."""
        if isinstance(expr, __pa.Call):
            f = expr.func
            if isinstance(f, __pa.Attribute) and is_unreal(f.value) and f.attr in (
                    "get_editor_subsystem", "get_engine_subsystem") and expr.args:
                cls = static(expr.args[0])
                return cls if isinstance(cls, type) else None
            cls = static(f)
            if isinstance(cls, type):
                return cls          # конструктор: unreal.Vector(...)
        cls = static(expr)
        if isinstance(cls, type):
            return cls              # lib = unreal.EditorAssetLibrary (обращения — к самому классу)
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
    # Имена, которые где-то ещё связываются (циклы, with, параметры функций), — тип неизвестен.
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

    seen = set()

    def report(owner_name, owner, attr):
        key = (owner_name, attr)
        if key in seen:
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
    """Скрипт для отправки в UE: проверка API + выполнение кода пользователя
    (check_only=True — только проверка, без выполнения; так тесты проверяют фрагменты рецептов)."""
    return f"__pixie_user_src = {user_code!r}\n__pixie_check_only = {bool(check_only)!r}\n{_GUARD}"


def run_guarded(user_code: str) -> str:
    return get_bridge().run_and_format(guarded_script(user_code))


# ---------------------------------------------------------------------------
# ue_api_lookup: поиск по РЕАЛЬНОМУ API открытого редактора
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
if "." in q:
    cls_name, member = q.split(".", 1)
    cls = getattr(unreal, cls_name.replace("unreal.", "").strip(), None)
    if cls is None:
        names = [n for n in dir(unreal) if cls_name.lower() in n.lower()][:15]
        result["error"] = "class %s not found. Similar: %s" % (cls_name, ", ".join(names) or "-")
    else:
        m = member.strip().lower()
        hits = [n for n in __members(cls) if m in n.lower()] if m else __members(cls)
        result["class"] = cls.__name__
        result["class_doc"] = __doc(cls, 160)
        result["members"] = [{"name": n, "doc": __doc(getattr(cls, n, None))} for n in hits[:int(limit)]]
        result["total_members"] = len(hits)
else:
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
    # Методы с таким именем у библиотек и подсистем редактора (там живёт почти всё полезное).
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
        return "❌ Укажи query: класс (EditorActorSubsystem), метод (spawn actor) или Класс.метод (EditorAssetLibrary.load)."
    return run_with_args(_LOOKUP, query=query, limit=max(3, min(int(limit or 12), 40)))
