"""
Local library of UE Python scripts.
Indexes examples from the engine/project without loading them into the prompt.
Pixie searches it by query and loads only the snippet she needs.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from fnmatch import fnmatch
from pathlib import Path

import ue_versions
from config_loader import BASE_DIR as _BASE_DIR  # exe folder (frozen) or source folder (dev)

_CONFIG_PATH = _BASE_DIR / "pixie_config.json"
_INDEX_PATH = _BASE_DIR / "script_library_index.json"


def _app_config_path() -> Path:
    """config.json where config_loader reads it (honours PIXIE_CONFIG_PATH: tests, in-editor tests, harnesses).
    The module used to read BASE_DIR/config.json directly, so a redirected config was ignored and the index was
    built for the wrong UE version (F8)."""
    try:
        import config_loader
        return Path(getattr(config_loader, "CONFIG_PATH", _BASE_DIR / "config.json"))
    except Exception:
        return _BASE_DIR / "config.json"

_SKIP_PARTS = {
    "binaries", "intermediate", "saved", "deriveddatacache",
    "pipinstallutils", "thirdparty", "node_modules", ".venv",
}


def _load_config() -> dict:
    """Builds the effective script library config.

    The engine version is ONLY the one selected on the main screen (ue_versions.selected_version):
    recipes come from ue_versions/<version>/recipes, examples from the engine of that same version.
    This way the library never mixes APIs of different versions.

    Paths to engine/project examples:
    1. Explicit script_library_paths in pixie_config.json (advanced tuning).
    2. Otherwise: the engine of the selected version (Epic Launcher, or ue_engine_path if the version matches)
       + the project folder ue_project_path.
    """
    app_cfg: dict = {}
    _app_cfg_path = _app_config_path()
    if _app_cfg_path.exists():
        try:
            with open(_app_cfg_path, encoding="utf-8") as f:
                app_cfg = json.load(f)
        except (OSError, json.JSONDecodeError):
            app_cfg = {}
    version = ue_versions.selected_version(app_cfg)

    defaults = {
        "script_library_paths": [],
        "script_scan_globs": ["**/Content/Python/**/*.py"],
        "max_index_entries": 180,
        "max_snippet_chars": 3500,
    }
    explicit: dict = {}
    if _CONFIG_PATH.exists():
        try:
            with open(_CONFIG_PATH, encoding="utf-8") as f:
                explicit = json.load(f)
        except (OSError, json.JSONDecodeError):
            explicit = {}
    # Old pixie_config.json files could pin the 5.8 recipes: the version and recipes now come from the selection.
    for key in ("engine_version", "local_recipes_dir"):
        explicit.pop(key, None)
    defaults.update(explicit)
    defaults["engine_version"] = version
    defaults["recipes_dir"] = str(ue_versions.recipes_dir(version))

    if not explicit.get("script_library_paths"):
        auto_paths = []
        engine_path = ue_versions.installed_engines().get(version)
        configured = (app_cfg.get("ue_engine_path") or "").strip()
        if configured and ue_versions.major_minor(Path(configured).name) in ("", version):
            engine_path = Path(configured)
        if engine_path:
            auto_paths.append(str(Path(engine_path) / "Engine" / "Plugins"))
            defaults["engine_root"] = str(engine_path)
        project_path = (app_cfg.get("ue_project_path") or "").strip()
        if project_path:
            auto_paths.append(project_path)
        defaults["script_library_paths"] = auto_paths

    return defaults



def _should_skip(path: Path) -> bool:
    parts = {p.lower() for p in path.parts}
    return bool(parts & _SKIP_PARTS)


def _extract_summary(text: str) -> str:
    text = text.strip()
    if text.startswith('"""') or text.startswith("'''"):
        end = text.find('"""', 3) if text.startswith('"""') else text.find("'''", 3)
        if end > 0:
            return text[3:end].strip().split("\n")[0][:200]
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#") and len(line) > 2:
            return line.lstrip("# ").strip()[:200]
        if line and not line.startswith("import"):
            return line[:200]
    return ""


def _extract_apis(text: str) -> list[str]:
    apis = set()
    for m in re.finditer(r"unreal\.([A-Za-z0-9_]+)", text):
        apis.add(m.group(1))
    for m in re.finditer(r"get_editor_subsystem\(unreal\.([A-Za-z0-9_]+)\)", text):
        apis.add(m.group(1))
    return sorted(apis)[:20]


def _extract_tags(path: Path, text: str) -> list[str]:
    tags = set()
    lower = str(path).lower()
    for kw in (
        "sequencer", "blueprint", "camera", "asset", "material", "mesh",
        "animation", "metahuman", "render", "ingest", "example", "editor",
        "actor", "component", "property", "spawn", "level",
    ):
        if kw in lower or kw in text.lower():
            tags.add(kw)
    if path.name.startswith("example"):
        tags.add("example")
    return sorted(tags)


def _score_entry(entry: dict, query: str) -> int:
    q = query.lower().strip()
    if not q:
        return 0
    score = 0
    blob = " ".join([
        entry.get("title", ""),
        entry.get("summary", ""),
        entry.get("path", ""),
        " ".join(entry.get("tags", [])),
        " ".join(entry.get("apis", [])),
    ]).lower()
    for word in q.split():
        if word in blob:
            score += 10
        if word in entry.get("title", "").lower():
            score += 15
        if any(word in t for t in entry.get("tags", [])):
            score += 8
        if any(word in a.lower() for a in entry.get("apis", [])):
            score += 5
    return score


def _index_file(path: Path, source: str) -> dict | None:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    if len(text) < 20:
        return None
    rel = str(path)
    return {
        "id": rel,
        "path": rel,
        "source": source,
        "title": path.stem,
        "summary": _extract_summary(text),
        "tags": _extract_tags(path, text),
        "apis": _extract_apis(text),
        "size": len(text),
    }


def _scan_glob(root: Path, pattern: str) -> list[Path]:
    if not root.exists():
        return []
    glob_pattern = pattern.replace("\\", "/")
    if glob_pattern.startswith("**/"):
        suffix = glob_pattern[3:]
        results = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_PARTS]
            if _should_skip(Path(dirpath)):
                continue
            for name in filenames:
                if fnmatch(name.lower(), suffix.split("/")[-1].lower()) or fnmatch(name, suffix.split("/")[-1]):
                    full = Path(dirpath) / name
                    if full.suffix.lower() == ".py" and not _should_skip(full):
                        results.append(full)
        return results
    return [p for p in root.rglob(glob_pattern) if p.is_file() and not _should_skip(p)]


# One build at a time. A full scan of Engine/Plugins can take over a minute (field test BUG-F6), so the agent starts it
# in the background (build_index_in_background) and connects to Gemini at once; library calls keep using the old index.
_BUILD_LOCK = threading.Lock()


def _index_is_fresh(cfg: dict) -> tuple[bool, dict]:
    if not _INDEX_PATH.exists():
        return False, {}
    age = time.time() - _INDEX_PATH.stat().st_mtime
    try:
        with open(_INDEX_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return False, {}
    same_version = (data.get("engine_version") == cfg["engine_version"]
                    and data.get("recipes_dir") == cfg["recipes_dir"])
    return age < 7 * 86400 and same_version, data


def build_index_in_background(log=print) -> threading.Thread | None:
    """Starts (re)building the index in a daemon thread if it is missing or stale. Returns the thread, or None when
    the index is already fresh or a build is running."""
    try:
        fresh, _ = _index_is_fresh(_load_config())
    except Exception:
        fresh = False
    if fresh or _BUILD_LOCK.locked():
        return None

    def work():
        started = time.monotonic()
        try:
            msg = build_index()
        except Exception as exc:  # the library is optional: never break the agent
            msg = f"Library index skipped: {exc}"
        try:
            log(f"[System]: {msg} ({time.monotonic() - started:.1f}s, in the background)")
        except Exception:
            pass

    thread = threading.Thread(target=work, name="pixie-library-index", daemon=True)
    thread.start()
    return thread


def build_index(force: bool = False) -> str:
    with _BUILD_LOCK:
        return _build_index_locked(force)


def _build_index_locked(force: bool = False) -> str:
    cfg = _load_config()
    if _INDEX_PATH.exists() and not force:
        age = time.time() - _INDEX_PATH.stat().st_mtime
        try:
            with open(_INDEX_PATH, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            data = {}
        # Index from another UE version (or an old recipe layout): rebuild it.
        same_version = (data.get("engine_version") == cfg["engine_version"]
                        and data.get("recipes_dir") == cfg["recipes_dir"])
        if age < 7 * 86400 and same_version:
            return f"✅ UE {cfg['engine_version']} index is up to date ({data.get('count', 0)} entries)."

    entries: list[dict] = []
    seen: set[str] = set()

    recipes_dir = Path(cfg["recipes_dir"])
    if recipes_dir.exists():
        for p in sorted(recipes_dir.glob("*")):
            if p.suffix.lower() not in (".py", ".md"):
                continue
            item = _index_file(p, "pixie_recipe")
            if item and item["path"] not in seen:
                seen.add(item["path"])
                entries.append(item)

    engine_root = cfg.get("engine_root", "")
    for root_str in cfg.get("script_library_paths", []):
        root = Path(root_str)
        if not root.exists():
            continue
        for pattern in cfg.get("script_scan_globs", []):
            for p in _scan_glob(root, pattern):
                if str(p) in seen:
                    continue
                item = _index_file(p, "engine" if engine_root and str(p).startswith(engine_root) else "project")
                if item:
                    seen.add(item["path"])
                    entries.append(item)

    max_entries = int(cfg.get("max_index_entries", 180))
    entries.sort(key=lambda e: (0 if e["source"] == "pixie_recipe" else 1, e["title"]))
    entries = entries[:max_entries]

    payload = {
        "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "engine_version": cfg["engine_version"],
        "recipes_dir": cfg["recipes_dir"],
        "count": len(entries),
        "entries": entries,
    }
    # Atomic: a reader never sees a half-written file.
    tmp = _INDEX_PATH.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp, _INDEX_PATH)

    return f"✅ UE {cfg['engine_version']} index built: {len(entries)} scripts/recipes."


_STILL_BUILDING = ("❌ The script library is still being indexed (first start, about a minute). Use ue_api_lookup "
                   "or the recipes for now and try the library again later.")


def _load_index() -> dict | None:
    """The current index; a missing one is built now, unless a background build is running (then None)."""
    if not _INDEX_PATH.exists():
        if _BUILD_LOCK.locked():
            return None
        build_index(force=True)
    else:
        build_index_in_background()  # stale → refreshed in the background, the old one serves meanwhile
    try:
        with open(_INDEX_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def _public_id(path_text: str) -> str:
    """A short id for search results instead of an absolute C:\\agent gemini\\... path (the model was seeing and
    repeating local folders). Relative to the app folder or the engine root; the file name as a last resort."""
    p = Path(path_text)
    try:
        return p.resolve().relative_to(Path(_BASE_DIR).resolve()).as_posix()
    except Exception:
        pass
    try:
        cfg = _load_config()
        engine_root = str(cfg.get("engine_root") or "")
        if engine_root:
            return p.resolve().relative_to(Path(engine_root).resolve()).as_posix()
    except Exception:
        pass
    return p.name


def search_library(query: str, limit: int = 6) -> str:
    if not query.strip():
        return "❌ Give a search query (for example: camera, blueprint, sequencer)."
    data = _load_index()
    if data is None:
        return _STILL_BUILDING
    scored = []
    for entry in data.get("entries", []):
        s = _score_entry(entry, query)
        if s > 0:
            scored.append((s, entry))
    scored.sort(key=lambda x: (-x[0], x[1]["title"]))
    results = [e for _, e in scored[: max(1, min(limit, 10))]]
    if not results:
        return f"❌ Nothing found for '{query}'. Try: camera, asset, blueprint, subobject, toolset."
    compact = [{
        "id": _public_id(r["path"]),
        "title": r["title"],
        "source": r["source"],
        "summary": r.get("summary", "")[:120],
        "tags": r.get("tags", [])[:6],
        "apis": r.get("apis", [])[:8],
    } for r in results]
    return f"✅ Found {len(compact)}:\n{json.dumps(compact, ensure_ascii=False, indent=2)}"


def load_snippet(script_id: str, max_chars: int | None = None) -> str:
    if not script_id.strip():
        return "❌ Give a script_id from ue_library_search."
    cfg = _load_config()
    max_chars = max_chars or int(cfg.get("max_snippet_chars", 3500))

    path = Path(script_id.strip())
    if not path.is_absolute():
        path = _BASE_DIR / path
    if not path.exists():
        data = _load_index()
        if data is None:
            return _STILL_BUILDING
        match = None
        want = script_id.lower().replace("\\", "/")
        for entry in data.get("entries", []):
            entry_norm = entry["path"].lower().replace("\\", "/")
            if (want in entry_norm or want == entry["title"].lower() or entry_norm.endswith("/" + want)
                    or entry_norm.endswith(want)):
                match = Path(entry["path"])
                break
        if match and match.exists():
            path = match
        else:
            return f"❌ File not found: {script_id}"

    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError as exc:
        return f"❌ Could not read: {exc}"

    if len(text) > max_chars:
        text = text[:max_chars] + f"\n\n… (truncated, {len(text)} characters in total)"
    return f"✅ Snippet `{path.name}`:\n```python\n{text}\n```"


def get_recipes_manifest() -> str:
    """Short list of local recipes for the system prompt (no engine tokens)."""
    cfg = _load_config()
    recipes_dir = Path(cfg["recipes_dir"])
    if not recipes_dir.exists():
        return ""
    lines = [f"LOCAL UE {cfg['engine_version']} RECIPES (full text via ue_library_load_snippet):"]
    for p in sorted(recipes_dir.glob("*")):
        if p.suffix.lower() not in (".py", ".md"):
            continue
        summary = ""
        try:
            summary = _extract_summary(p.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            pass
        lines.append(f"- {p.name}: {summary or p.stem}")
    lines.append(f"UE {cfg['engine_version']} engine examples: only via ue_library_search + ue_library_load_snippet.")
    return "\n".join(lines)


