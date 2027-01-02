"""Local generation and import through Pixie background jobs."""
import json
import hashlib
from collections import deque
import os
from pathlib import Path
import re
import subprocess
import time
import shutil
import uuid

import licensing
from job_manager import jobs, kill_tree
from resource_locks import truthy
import local_materials



def _explicit_cancel(job):
    reason=getattr(job,"cancel_reason",None)
    return bool(job.cancel_requested and (not isinstance(reason,str) or reason in ("user","")))


def _result_receipt(files):
    """Fingerprint final files without loading an entire mesh into memory."""
    result={}
    for role,value in files.items():
        path=Path(value)
        if not path.is_file() or path.is_symlink() or not path.stat().st_size:
            raise ValueError("Missing or empty generated output: "+path.name)
        digest=hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda:stream.read(1024*1024),b""):
                digest.update(chunk)
        result[role]={"bytes":path.stat().st_size,"sha256":digest.hexdigest()}
    return result


def _result_valid(files,receipt):
    try:
        actual=_result_receipt(files)
        return not receipt.is_file() or json.loads(receipt.read_text("utf8"))==actual
    except (OSError,ValueError,TypeError):
        return False


def _recovery_prefix(folder,completed,final_label,files,receipt,*,v3,only):
    """Truncate the journal at the earliest missing prerequisite, not all work."""
    if final_label not in completed or _result_valid(files,receipt):
        return completed
    first=final_label
    if only:
        # Base color is an approved preview, not produced by Surface maps.
        # If it is gone/changed, reconstruct the input and repeat approval.
        try:
            old=json.loads(receipt.read_text("utf8"))
        except (OSError,ValueError):
            old={}
        try:
            current=_result_receipt({"basecolor":files["basecolor"]})
            base_ok=not old or old.get("basecolor")==current["basecolor"]
        except (OSError,ValueError):
            base_ok=False
        if not base_ok:
            first=completed[0]
        elif not (folder/"surface/iid/T_Surface_Roughness.png").is_file():
            first="Marigold IID"
    elif v3:
        # Geometry and per-view checkpoints survive normal export; if an
        # input was also removed, resume from its own producer.
        requires={
            "TripoSG":["raw.npz"],
            "Cleaning hidden shells":["raw-clean.glb"],
            "Direct3D-V3 geometry":["master.glb"],
            "Moderate geometry reduction":["moderate.npz"],
            "Cleaning refined geometry":["high-clean.npz"],
            "Selective mesh optimization":["low.npz","high.npz"],
            "Visibility-weighted UV":["uv-input.npz"],
            "Blender UV packing":["uv-packed.npz","uv-packed.json"],
            "Validating packed UV":["UV.glb"],
            "Reference alignment":["alignment.json"],
            "Direct3D-V3 Albedo":["albedo/Atlas2K.png"],
        }
        if final_label=="PBR tile and normal bake":
            requires.update({"FLUX surface":["surface/T_Surface_BaseColor.png","surface/reference.png"],
                             "Marigold material maps":["surface/iid/T_Surface_Roughness.png","surface/iid/T_Surface_Metallic.png"]})
        else:
            requires.update({
                "Canonical surface views":[f"views/{role}_{i}.png" for role in ("color","normal") for i in range(6)],
                "Marigold material maps":[f"views/iid_{i}/T_Surface_{role}.png" for role in ("Roughness","Metallic") for i in range(6)],
            })
        for label in completed:
            if label in requires and any(not (folder/name).is_file() or not (folder/name).stat().st_size
                                         for name in requires[label]):
                first=label
                break
    elif "UV and high-to-low normal bake" in completed:
        # Legacy PBR stage overwrites its input GLB. Recreate it before use.
        first="UV and high-to-low normal bake"
    return completed[:completed.index(first if first in completed else final_label)]


def _revision_material_policy(original,history):
    """Use the latest explicit material correction, not the pre-review PBR flag."""
    from v3_tile import _families, _normalize
    policy=original
    for change in history:
        value=_normalize(change)
        destination=re.split(r"\b(?:with|into|to|на)\b",value)[-1]
        families=_families(destination) or _families(value)
        # A description that names both old and new material is ambiguous;
        # let the actual revised color/material estimate decide.
        if len(families)==1 and "metal" not in families:
            policy="dielectric"
        elif families=={"metal"}:
            policy="bare" if re.search(r"\b(?:bare|unpainted|polished|exposed|solid metal)\b",value) else "mixed"
        elif families or re.search(r"\b(?:material|fabric|cloth|leather|glass|painted|matte)\b",value):
            policy="mixed"
    return policy


def _write_checkpoint(path, data, check, *, attempts=6):
    """Atomic journal update; tolerate a short Windows sharing/AV lock."""
    temporary=path.with_suffix(".tmp")
    text=json.dumps(data)
    for attempt in range(attempts):
        check()
        try:
            temporary.write_text(text,encoding="utf8")
            temporary.replace(path)
            return
        except PermissionError as exc:
            if getattr(exc,"winerror",None) not in (5,32,33) or attempt+1==attempts:
                raise
            time.sleep(.1*(attempt+1))


def _cleanup_import_cache(cache, folder, files):
    """Prune worker scratch only after verified import and requested placement.

    Keep the final GLB/texture sources for UE reimport and geometry reuse,
    and keep small request/diagnostic records. Never touch another job.
    A sharing violation must not turn a successful import into a failed job.
    """
    folder, cache = Path(folder), Path(cache)

    def linked(path):
        return path.is_symlink() or getattr(path, "is_junction", lambda: False)()

    try:
        if (not re.fullmatch(r"[a-f0-9]{32}", folder.name) or
                folder.parent != cache or linked(cache) or linked(folder) or
                cache.resolve(strict=True) != cache.absolute() or
                folder.resolve(strict=True) != cache.resolve(strict=True)/folder.name):
            return False
        keep = {Path(p).absolute() for p in files.values()}
        if not keep or any(not p.is_relative_to(folder.absolute()) or not p.is_file()
                           or p.resolve() != p for p in keep):
            return False
        keep.add((folder/"T_Pixie_NativeNormal.png").absolute())

        def prune(path):
            if path.absolute() in keep:
                return
            # Do not follow symlinks, junctions or any redirected child.
            if linked(path) or path.resolve(strict=True) != path.absolute():
                raise OSError("Redirected cache entry")
            if path.is_dir():
                for child in list(path.iterdir()):
                    prune(child)
                if not any(path.iterdir()):
                    path.rmdir()
            elif path.is_file():
                path.unlink()

        # These are worker-owned artifacts, not every file in the job folder.
        scratch = (
            "raw.glb", "raw.npz", "raw-clean.glb", "master.glb",
            "moderate.npz", "high-clean.npz", "high.npz", "low.npz",
            "SG512.pt", "SG1024.pt", "uv-input.npz", "uv-packed.npz",
            "UV.glb", "Static.pxh", "Atlas_BaseColor.png",
            "Atlas_NormalGL.png", "Roughness.png", "Metallic.png",
            "reference-original.png", "reference.png", "input.png", "cut.png", "photo-input.png",
            "views", "albedo", "original", "original-texture", "surface", "preview-revisions",
        )
        clean = True
        for name in scratch:
            path = folder/name
            if not path.exists():
                continue
            try:
                prune(path)
            except OSError:
                clean = False
        return clean
    except (OSError, RuntimeError, ValueError):
        return False



# Only jobs explicitly journaled as disposable may be evicted. Earlier versions
# did not record whether an import/export was attempted; leave those alone.
CACHE_MAX_AGE = 7 * 86400
CACHE_MAX_BYTES = 5 * 1024**3
_CACHE_STATE = "cache-retention.json"


def _safe_cache_tree(cache, folder):
    """Return size after verifying that every entry is within this job."""
    import stat
    cache, folder = Path(cache), Path(folder)
    def plain(path):
        st = path.lstat()
        if path.is_symlink() or getattr(st,"st_file_attributes",0) & 0x400:
            raise OSError("Redirected cache entry")
        return st
    if (folder.parent != cache or not re.fullmatch(r"[a-f0-9]{32}", folder.name)
            or cache.resolve(strict=True) != cache.absolute()
            or folder.resolve(strict=True) != folder.absolute()):
        raise ValueError("Invalid job cache path")
    plain(cache)
    total=0
    pending=[folder]
    while pending:
        path=pending.pop()
        st=plain(path)
        if stat.S_ISDIR(st.st_mode):
            pending.extend(path.iterdir())
        elif stat.S_ISREG(st.st_mode):
            total+=st.st_size
        else:
            raise OSError("Unexpected cache entry")
    return total


def _cache_state(folder, value=None):
    path=folder/_CACHE_STATE
    if folder.is_symlink() or folder.resolve()!=folder.absolute() or getattr(folder.lstat(),"st_file_attributes",0)&0x400:
        if value is not None:
            raise OSError("Redirected cache directory")
        return None
    if value is not None:
        temporary=folder/(_CACHE_STATE+".tmp")
        if path.is_symlink() or temporary.is_symlink():
            raise OSError("Redirected cache state")
        temporary.write_text(json.dumps({"state":value,"updated":time.time()}),encoding="utf8")
        temporary.replace(path)
        return value
    try:
        if path.is_symlink():
            return None
        result=json.loads(path.read_text("utf8"))
        return result if isinstance(result,dict) else None
    except (OSError,ValueError):
        return None


def _discard_cache(cache,folder):
    """Never remove a published/exported job, or follow redirected entries."""
    try:
        state=_cache_state(folder)
        if (not state or state.get("state") not in {"working","failed"}
                or (folder/"import.json").exists()):
            return False
        _safe_cache_tree(cache,folder)
        if not (folder/"request.json").is_file() or not (folder/"completed.json").is_file():
            return False
        shutil.rmtree(folder)
        return True
    except (OSError,RuntimeError,ValueError):
        return False


def _prune_failed_cache(cache, exclude=(), *, now=None, max_age=CACHE_MAX_AGE,
                        max_bytes=CACHE_MAX_BYTES):
    """Called under the serialized local GPU job lock; retain active/source jobs."""
    now=time.time() if now is None else now
    entries=[]
    try:
        for folder in cache.iterdir():
            if folder in exclude or not folder.is_dir() or not re.fullmatch(r"[a-f0-9]{32}",folder.name):
                continue
            try:
                state=_cache_state(folder)
                if (not state or state.get("state")!="failed"
                        or (folder/"import.json").exists()
                        or not (folder/"completed.json").is_file()
                        or not (folder/"request.json").is_file()):
                    continue
                updated=float(state["updated"])
                size=_safe_cache_tree(cache,folder)
                entries.append((updated,size,folder))
            except (OSError,RuntimeError,ValueError,TypeError,KeyError):
                continue
        total=sum(size for _,size,_ in entries)
        for updated,size,folder in sorted(entries):
            if now-updated>max_age or total>max_bytes:
                # Recheck the state immediately before deletion.
                state=_cache_state(folder)
                if state and state.get("state")=="failed" and _discard_cache(cache,folder):
                    total-=size
    except OSError:
        pass


def _wait_for_stage(label, script, params, required, check, progress, *, timeout=180):
    """Wait in the queue, with no ML worker resident and no editor lock."""
    from ml_install import gpu_info
    game=script=="gameasset_worker.py"
    ram_floor=2304
    commit_floor=3500 if label.startswith("FLUX") else 5100
    if script in {"v3_geometry.py","v3_albedo.py"}:
        # The isolated V3 worker has an independent pressure monitor plus
        # cached stage artifacts. The preflight avoids a doomed model load,
        # without requiring the same absolute amount on every GPU class.
        ram_floor=3000
        commit_floor=3500
    if script=="v3_reference.py":
        commit_floor=3500
    if script=="v3_material.py" and params[0]=="estimate":
        ram_floor=2500
        commit_floor=3500
    cpu_stage=script in {"v3_mesh.py","v3_blender_uv.py"} or (
        script=="v3_material.py" and params[0]!="estimate") or (
        script=="v3_tile.py" and params[0]!="assess")
    if cpu_stage:
        # Ray/UV/Blender/package workers do not hold a CUDA model. Do not
        # impose a GPU-model commit floor after that model has unloaded.
        ram_floor=2500 if script=="v3_mesh.py" and params[0]=="moderate" else 2304
        commit_floor=3500 if script=="v3_mesh.py" and params[0]=="moderate" else 3000
    if game:
        # Measured encode transient ~2.9 GiB including imports, plus 768 MiB reserve.
        # Extra room for the larger attention grid on ten-view jobs.
        six=len(list(Path(params[-1]).glob("normal_*.png")))==6
        commit_floor=3712 if six else 4096
        ram_floor=3072
    deadline=time.monotonic()+timeout
    notified=False
    while True:
        check()
        status=gpu_info()
        commit=status.get("commit_free",9999)
        if status["available"]>=ram_floor and commit>=commit_floor and status["free"]>=required:
            if notified:
                progress(label)
            return game and (commit<9000 or status["available"]<6144 or status["free"]<8000)
        if time.monotonic()>=deadline:
            raise ValueError(f"{label}: available/required MiB VRAM {status['free']}/{required}, "
                             f"RAM {status['available']}/{ram_floor}, commit {commit}/{commit_floor}")
        if not notified:
            progress("Waiting for memory")
            notified=True
        for _ in range(4):
            check()
            time.sleep(.5)


def stage_floor(script,operation,profile):
    """Minimum free MiB before launch, including headroom for the editor."""
    eco=profile=="eco"
    if script=="flux_worker.py":
        if operation=="--mesh":
            return 6400 if eco else 7552
        if operation in {"--photo","--prepare-photo","--normalize-photo","--texture-photo"}:
            return 0
        return 4864
    if script=="v3_reference.py":
        return 4864
    if script=="v3_geometry.py":
        return 6300 if eco else 7900
    if script=="v3_albedo.py":
        return 6500 if eco else 7600
    if script=="v3_material.py" and operation=="estimate":
        return 5500
    if script=="gameasset_worker.py":
        return 6600 if eco else 7800
    if script=="view_pipeline.py" and operation=="estimate":
        return 6400 if eco else 6900
    return 5500 if script=="marigold_worker.py" else 0



def stage_profile(script,operation,profile,free,attempt=0):
    """Per-stage choice only; request/install profile and quality stay unchanged."""
    adaptive=script=="v3_geometry.py" or (script=="flux_worker.py" and operation=="--mesh")
    if adaptive and (profile=="eco" or attempt or free<stage_floor(script,operation,"sg")):
        return "eco"
    return profile


def runtime():
    from config_loader import load_config
    from ml_install import ready
    configured = load_config().get("local_model_root")
    if configured:
        root = Path(configured)
        if ready(root):
            return root/"runtime/python.exe",root,root/"sd/sd-cli.exe"
        return None
    names = ("PIXIE_ML_PYTHON", "PIXIE_ML_ROOT", "PIXIE_SD_CLI")
    if not all(os.getenv(n) for n in names):
        return None
    python, root, sd = (Path(os.environ[n]) for n in names)
    files = [python, sd, root/"models/flux.gguf", root/"models/encoder.gguf", root/"models/fullvae.safetensors",
             root/"meshSG/weights/vae/config.json"]
    if all(p.is_absolute() and p.is_file() for p in files):
        return python, root, sd


def v3_runtime(root, managed):
    """Managed installs require V3; unmanaged legacy runs are developer fixtures.

    An explicitly supplied development V3 root is permitted only outside the
    managed installer. It cannot change the shipped profile or its weights.
    """
    configured=os.getenv("PIXIE_V3_ROOT") if not managed else None
    target=Path(configured).resolve() if configured else Path(root)/"v3"
    python=target/"runtime/python.exe"
    if managed:
        from v3_install import ready
        if not ready(root):
            raise ValueError("Local V3 runtime unavailable; complete local asset installation")
    elif not configured and not target.exists():
        return None
    needed=(python,target/"model/config.json",target/"encoder/model.safetensors",
            target/"albedo-research/texture_transformers_1024/model.safetensors")
    if not all(path.is_file() for path in needed):
        raise ValueError("Incomplete Direct3D-V3 model/runtime installation")
    return target,python


def verified_mesh(reply, baked, oxidized):
    items = local_materials.import_payload(reply)["imported"]
    meshes = [i for i in items if i.get("class") == "StaticMesh"]
    if len(meshes) != 1 or any(i.get("error") for i in items):
        raise ValueError("Expected one imported static mesh")
    mesh = meshes[0]
    if not mesh.get("material") or mesh.get("lods",0)<2 or not mesh.get("collision"):
        raise ValueError("Incomplete mesh preparation")
    roles = {i.get("role") for i in items if i.get("srgb") == (i.get("role") == "basecolor")}
    required = {"basecolor"}
    if baked:
        required.add("normal")
    if oxidized:
        required.add("data")
    if not required.issubset(roles):
        raise ValueError("Missing or incorrectly encoded texture inputs")
    return mesh["asset"]


def schemas():
    # Keep the local route visible during setup/upgrade. Otherwise the generic
    # content prompt can silently send a static-object request to a paid brain.
    if not local_materials.enabled():
        return {}
    return {"local_asset_status": ("Wait up to 15 seconds for your own generated asset.",
            {"job_id":{"type":"integer"}}, ["job_id"]),
            "generate_asset": (
        "Generate a static textured prop with local PBR estimation, or a standalone tile with surface_only. "
        "No rig or moving parts. For functional/animated work delegate the full request "
        "if a second brain is connected, otherwise explain. Wait for job result. Never retry in cloud.",
        {"prompt": {"type":"string", "description":"Complete visual brief including explicit style"},
         "surface": {"type":"string", "description":"Describe all finishes, colors and their placement on the object"},
         "reference":{"type":"string","description":"Attached image or exact local filename: object photo, standalone texture sample or material-only revision."},
         "edit_reference":{"type":"boolean","description":"True only when the user explicitly requests changes to their attached object or texture image; false preserves the source."},
         "surface_only": {"type":"boolean"}, "height_m":{"type":"number"},
         "texture_mode":{"type":"string","enum":["auto","unique","tile"],
             "description":"Auto uses a repeating material only for clearly homogeneous props; unique gives V3 appearance. Tile requires a single uniform material without unique markings."},
         "oxidized_steel":{"type":"boolean","description":"Use only for rusty steel with orange oxide, exposed grey steel and optional blue paint. Colour masks are estimates."},
         "dielectric":{"type":"boolean","description":"For nonmetallic surfaces like wood, stone or intact painted coatings"},
         "bare_metal":{"type":"boolean"}, "import_to_ue":{"type":"boolean"},
         "import_only":{"type":"boolean","description":"Import without placing. Otherwise props spawn in front of the viewport."},
         "apply_to":{"type":"string","description":"Only for requested surface_only assignment to unique actor label or @selected."},
         "slot":{"type":"integer","description":"Zero-based material slot, required when multiple."},
         "relative_to":{"type":"string","description":"Optional exact unique actor label for placement"},
         "replace_target":{"type":"boolean","description":"Only on explicit replacement of the uniquely named relative_to actor. Use @selected only for one selected actor."},
         "placement":{"type":"string","enum":["above","left","right","front","behind"]},
         "resume":{"type":"string","description":"After user approval, retry failed generation by ID with identical parameters. Completed stages are skipped."},
         "reuse":{"type":"string","description":"Prior geometry ID for material-only changes"}},
        ["prompt", "surface"])}


def _parent():
    from tool_router import current_owner, PIXIE
    owner = current_owner.get()
    return owner if owner != PIXIE else None


def status(args):
    parent = _parent()
    job = jobs.get(int(args["job_id"]))
    if not parent or not job or job.kind != "local_asset" or job.meta.get("parent") != parent:
        return "❌ Unknown asset job"
    job = jobs.wait(job.id, 15) or job
    return json.dumps(dict(state=job.state, active=job.active, elapsed_s=int(time.time()-job.created),
                           progress=str(job.progress[-1])[:240] if job.progress else "",
                           result=job.result[:1600]), ensure_ascii=False)


def _editor_lock(job, parent):
    locks = jobs.locks
    if not parent:
        return locks.acquire(job.owner, ["ue:editor"], job.title)
    # Check as parent but retain an independent child hold until the worker exits.
    with locks.mutex:
        conflict = locks.conflict_for(["ue:editor"], owner=parent)
        if conflict is None:
            locks.hold(job.owner, ["ue:editor"], job.title)
        return conflict


@licensing.requires_pro("UE content tools")
def submit(args):
    parent = _parent()
    import content_tools as ct
    if not local_materials.enabled():
        raise ValueError("Local asset generation is disabled")
    rt = runtime()
    if not rt:
        raise ValueError("Local assets are enabled but installation/update is incomplete. "
                         "Open Local asset generation in Pixie settings to finish setup. "
                         "Do not switch to a paid or procedural fallback without user permission.")
    python, root, sd = rt
    managed = (root/".pixie-local-v1").is_file()
    profile = (root/".pixie-local-v1").read_text() if managed else os.getenv("PIXIE_TEST_PROFILE","sg")
    if profile not in ("sg","eco"):
        raise ValueError("Invalid local profile")
    importing = truthy(args.get("import_to_ue", True))
    level_path=""
    project_file=None
    if importing:
        from ue_tools import ue_get_project_context
        from ue_bridge import follow_editor
        context=ue_get_project_context()
        if not context.startswith("✅"):
            raise ValueError(context[:300])
        data=json.loads(context[context.index("{"):context.rindex("}")+1])
        level_path=data.get("current_map_path","")
        project_file=follow_editor(data)
        if not project_file:
            raise ValueError("Cannot verify active project")
    project = ct._project_dir()
    if project_file and project_file.parent!=project:
        raise ValueError("Project changed before generation")
    if importing and not project:
        raise ValueError("Select an Unreal project first")
    only = truthy(args.get("surface_only"))
    reuse = args.get("reuse")
    if reuse and not re.fullmatch("[a-f0-9]{32}", reuse):
        raise ValueError("Invalid geometry ID")
    import pixie_files
    ref = args.get("reference")
    edit = truthy(args.get("edit_reference"))
    if edit and not ref:
        raise ValueError("Editing needs an explicit reference")
    photo = pixie_files.reference(str(ref)) if ref else None
    # Leave existing 2D and texture-only reuse routes intact. The approved
    # managed static-prop pipeline never silently calls GameAsset-Tex.
    v3 = v3_runtime(root,managed) if not only and not reuse else None
    blender = None
    texture_mode=str(args.get("texture_mode","auto"))
    if texture_mode not in {"auto","unique","tile"}:
        raise ValueError("Invalid texture mode")
    if v3:
        from blender_runtime import resolve_blender
        blender=resolve_blender(root)
        if not blender:
            raise ValueError("Blender unavailable; complete local asset installation")
    target = str(args.get("relative_to") or "").strip()
    if target and args.get("placement","right") not in {"above","left","right","front","behind"}:
        raise ValueError("Unsupported placement")
    if target and (not importing or only):
        raise ValueError("Placement requires mesh import")
    apply_to=str(args.get("apply_to") or "").strip()
    slot=args.get("slot")
    if slot is not None and (not apply_to or type(slot) is not int or slot<0):
        raise ValueError("Invalid material slot")
    if apply_to and not (only and importing):
        raise ValueError("Assignment requires surface_only import")
    target=target or apply_to
    import_only=truthy(args.get("import_only"))
    if import_only and (target or not importing):
        raise ValueError("Import only conflicts with placement or export")
    spawn=importing and not only and not import_only
    if (spawn or target) and not level_path:
        raise ValueError("Open the intended Unreal level or request import only")
    replace=truthy(args.get("replace_target"))
    identity=None
    if replace and (not target or only):
        raise ValueError("Replacement requires an explicit target")
    def current_identity():
        from ue_blueprint_tools import _run
        reply=_run(IDENTIFY,_transact=False,target_label=target,expected_file=str(project_file),
                   assignment=only,slot=slot)
        if not reply.startswith("✅") or '"identity"' not in reply:
            raise ValueError("Select exactly one intended actor or specify its unique label and a valid material slot")
        return json.loads(reply[reply.index("{"):reply.rindex("}")+1])["identity"]
    if target:
        identity=current_identity()
    cache = (project/"Saved"/"PixieGenerated" if project else ct.output_dir()) / "LocalAssets"
    cache.parent.mkdir(parents=True,exist_ok=True)
    resume=args.get("resume")
    if resume and not re.fullmatch("[a-f0-9]{32}",resume):
        raise ValueError("Invalid checkpoint")
    key = resume or uuid.uuid4().hex
    folder = cache/key
    source = cache/(reuse or key)
    if resume and (not folder.is_dir() or not folder.resolve().is_relative_to(cache.resolve())):
        raise ValueError("Checkpoint unavailable")
    if reuse and not (source/"Static.glb").is_file():
        raise ValueError("Geometry no longer cached")
    height = float(args.get("height_m", 1))
    if reuse:
        height = json.loads((source/"request.json").read_text("utf8"))["height"]
    if not .01 <= height <= 50:
        raise ValueError("Height outside 0.01–50 m")
    prompt, surface = (str(args[k]).strip() for k in ("prompt","surface"))
    if not all(0 < len(s) <= 1500 for s in (prompt, surface)):
        raise ValueError("Invalid description")
    metal = truthy(args.get("bare_metal"))
    oxidized = truthy(args.get("oxidized_steel")) and not only

    policy = "oxidized" if oxidized else "bare" if metal else "dielectric" if truthy(args.get("dielectric")) else "mixed"

    def run(job):
        from asset_preview import PreviewRejected
        _prune_failed_cache(cache, (folder,source))
        try:
            if resume:
                _safe_cache_tree(cache,folder)
                state=_cache_state(folder)
                if state and state.get("state")=="failed":
                    _cache_state(folder,"working")
            result=generate(job)
            return result
        except PreviewRejected as exc:
            removed=_discard_cache(cache,folder)
            return False, str(exc)+("" if removed else " Temporary files retained.")
        except (ValueError,OSError,subprocess.SubprocessError) as exc:
            if _explicit_cancel(job):
                return False, "Cancelled by user"
            prefix="Interrupted; progress retained. " if job.cancel_requested else ""
            stage=job.progress[-1] if isinstance(getattr(job,"progress",None),(list,deque)) and job.progress else ""
            return False, prefix+str(exc)+(f" ({stage})" if stage else "") + (" Resume ID "+key if (folder/"completed.json").exists() else "")
        finally:
            # Do not mark an imported/exported job disposable after a later
            # placement or bookkeeping failure. Preserve failed checkpoints.
            if folder.exists() and (folder/"request.json").exists():
                try:
                    state=_cache_state(folder)
                    if state and state.get("state")=="working":
                        if _explicit_cancel(job) and _discard_cache(cache,folder):
                            pass
                        else:
                            _cache_state(folder,"failed")
                    if folder.exists():
                        with (folder/"runs.jsonl").open("a",encoding="utf8") as log:
                            log.write(json.dumps(dict(submitted=job.created,elapsed=time.time()-job.created,
                                                      resume=bool(resume),cancelled=job.cancel_requested))+"\n")
                except OSError:
                    pass

    def generate(job):
        import asset_ledger
        def check():
            if parent and (not jobs.is_active_owner(parent) or jobs.is_cancelled_owner(parent)):
                raise ValueError("Parent task stopped")
            if job.cancel_requested or not local_materials.enabled() or ct._project_dir()!=project:
                raise ValueError("Cancelled or changed project")
        check()
        if shutil.disk_usage(cache.parent).free < 512 * 1024**2:
            raise ValueError("Less than 512 MiB available in project cache")
        folder.mkdir(parents=True,exist_ok=bool(resume))
        if managed and photo:
            from ml_install import sync_photo_worker
            sync_photo_worker(root)
        request = dict(prompt=prompt,surface=surface,height=height,metal=metal,oxidized=oxidized,reuse=reuse)
        request.update(target=target,direction=args.get("placement","right"),identity=identity,replace=replace,project_file=str(project_file),policy=policy,only=only,profile=profile,photo=str(photo),edit=edit)
        if v3:
            request.update(pipeline="v3-adaptive-v2",texture_mode=texture_mode)
        if spawn or target:
            request.update(level=level_path,slot=slot)
        manifest=folder/"request.json"
        checkpoint=folder/"completed.json"
        completed=[]
        if resume:
            if json.loads(manifest.read_text("utf8"))!=request or not checkpoint.exists():
                raise ValueError("Checkpoint does not match request")
            completed=json.loads(checkpoint.read_text("utf8"))
        else:
            manifest.write_text(json.dumps(request), encoding="utf8")
            checkpoint.write_text("[]")
            _cache_state(folder,"working")
        # A missing or changed final output cannot be reported as exported.
        # Resume the first stage that can reconstruct that output; the
        # material/geometry source checkpoints and preview approval remain.
        receipt=folder/"result-files.json"
        final_files=({role.lower():str(folder/"surface"/("T_Surface_"+role+".png"))
                     for role in ("BaseColor","Roughness","Metallic")} if only else
                     {"mesh":str(folder/"Static.glb")})
        final_label=("Surface maps" if only else
                     "PBR tile and normal bake" if "PBR tile and normal bake" in completed else
                     "PBR atlas and normal bake" if v3 else "PBR atlas")
        if resume:
            recovered=_recovery_prefix(folder,completed,final_label,final_files,receipt,v3=bool(v3),only=only)
            if recovered!=completed:
                completed=recovered
                _write_checkpoint(checkpoint,completed,check)
                receipt.unlink(missing_ok=True)
        remaining=iter(completed.copy())
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(map(str,[root/"pixie-deps",root/"meshSG/deps"])),
                   CUDA_MODULE_LOADING="LAZY",OMP_NUM_THREADS="1",MKL_NUM_THREADS="1",HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
        class Pressure(ValueError):
            pass

        def run_worker(label,script,*params):
            check()
            for attempt in range(2):
                check()
                try:
                    execute_stage(label,script,params,attempt)
                    break
                except Pressure as exc:
                    if attempt:
                        raise
                    with (folder/"retries.jsonl").open("a",encoding="utf8") as log:
                        log.write(json.dumps(dict(stage=label,reason=str(exc),time=time.time()))+"\n")
                    job.add_progress("Waiting for memory")
                    for _ in range(10):
                        check()
                        time.sleep(.5)
            check()

        def stage(label, script, *params):
            check()
            previous=next(remaining,None)
            if previous:
                if previous!=label:
                    raise ValueError("Incompatible checkpoint")
                return
            run_worker(label,script,*params)
            completed.append(label)
            _write_checkpoint(checkpoint,completed,check)
            check()

        reviewed_surface=surface
        revised_policy=policy

        def review(canonical,kind):
            import asset_preview
            def revision(image,destination,change):
                # The actual last-displayed image is the only edit input.
                # Preserve everything except the requested change.
                direction=("Edit the supplied image. Apply only this requested correction: "+change+
                           ". Preserve all other details, composition and style. ")
                if kind=="texture":
                    run_worker("FLUX texture revision","flux_worker.py","--surface",sd,root/"models",
                               destination,"--edit",image,"--",direction)
                else:
                    run_worker("FLUX reference revision","v3_reference.py",sd,root/"models",
                               destination,"--edit",image,"--",direction)
            history=asset_preview.review_loop(folder,canonical,prompt,kind,revision,check,
                       lambda p,value:_write_checkpoint(p,value,check),job.add_progress,
                       downstream_started=any(label not in
                           {"FLUX reference","Prepare photo","FLUX edit","FLUX remove background",
                            "Prepare texture photo","FLUX surface"} for label in completed))
            nonlocal reviewed_surface,revised_policy
            if history:
                reviewed_surface=(surface+"; Latest approved corrections override earlier material details. "+
                                  "Only apply changes relevant to the surface: "+"; ".join(history))[-1500:]
                # Allow the updated image/material to determine mixed PBR rather
                # than imposing the original object's stale metallic policy.
                if kind=="object":
                    revised_policy="mixed"
                else:
                    revised_policy=_revision_material_policy(policy,history)

        def execute_stage(label,script,params,attempt):
            env["PIXIE_PRESSURE_RETRY"]=str(attempt)
            job.add_progress(label)
            if script=="v3_tile.py" and params[0]=="assess" and texture_mode!="unique":
                from live_texture_route import BROKER, route_from_answer
                from asset_preview import reference_identity
                image,_=reference_identity(folder)
                started=time.monotonic()
                job.add_progress("Pixie: analyzing reference material")
                answer=BROKER.request(image,check)
                route=route_from_answer(answer,reviewed_surface)
                if route is not None:
                    output=folder/"texture-route.json"
                    _write_checkpoint(output,route,check)
                    with (folder/"timings.jsonl").open("a",encoding="utf8") as log:
                        log.write(json.dumps(dict(stage=label,seconds=time.monotonic()-started,
                            min_free_mib={},worker_profile=profile,attempt=attempt+1,exit_code=0,
                            cancelled=job.cancel_requested,source="gemini_live"))+"\n")
                    check()
                    return
                job.add_progress("Assessing reference material: local fallback")
            actual_profile=profile
            if script=="v3_geometry.py" or (script=="flux_worker.py" and params[0]=="--mesh"):
                from ml_install import gpu_info
                actual_profile=stage_profile(script,params[0],profile,gpu_info()["free"],attempt)
            required=stage_floor(script,params[0],actual_profile)
            cpu_guard=script in {"v3_mesh.py","v3_blender_uv.py"} or (
                script=="v3_material.py" and params[0]!="estimate") or (
                script=="v3_tile.py" and params[0]!="assess")
            if required or cpu_guard:
                if _wait_for_stage(label,script,params,required,check,job.add_progress):
                    env["PIXIE_PRESSURE_RETRY"]="1"
                check()
            worker = python.parent/"workers"/script if managed else Path(__file__).resolve().with_name(script)
            # Blender remains a separate GPL executable; only job files cross
            # the process boundary. V3 uses its pinned isolated torch runtime.
            if script=="v3_blender_uv.py":
                cmd=[blender,"--background","--factory-startup","--disable-autoexec",
                     "--python-exit-code","1","--python",worker,"--",*params]
            else:
                interpreter=v3[1] if script in {"v3_geometry.py","v3_albedo.py"} else python
                cmd = [interpreter,"-X","faulthandler",worker,*params]
            env["PIXIE_WORKER_PROFILE"] = actual_profile
            import tempfile
            progress_path=folder/"views/denoise.progress" if script=="gameasset_worker.py" else (
                folder/("v3-geometry.progress" if script=="v3_geometry.py" else "v3-albedo.progress")
                if script in {"v3_geometry.py","v3_albedo.py"} else None)
            if progress_path:
                progress_path.unlink(missing_ok=True)
            last_progress=0
            with tempfile.TemporaryFile() as errors, subprocess.Popen(cmd,cwd=folder,env=env,stdout=subprocess.DEVNULL,stderr=errors,
                                  creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)) as proc:
                if not jobs.attach_process(job,proc):
                    raise ValueError("Cancelled")
                try:
                    started = time.monotonic()
                    minimum = {}
                    pressure_since=None
                    while proc.poll() is None:
                        check()
                        timeout=1800 if script in {"v3_geometry.py","v3_albedo.py"} else 480
                        if time.monotonic()-started>timeout:
                            raise ValueError(label+" timed out")
                        if required or cpu_guard:
                            from ml_install import gpu_info
                            gpu = gpu_info()
                            for field in ("available","free","commit_free"):
                                minimum[field] = min(minimum.get(field,gpu[field]),gpu[field])
                            low=(required and gpu["free"]<1536) or gpu["available"]<900 or gpu["commit_free"]<512
                            if low:
                                pressure_since=pressure_since or time.monotonic()
                                if time.monotonic()-pressure_since>=1.5:
                                    raise Pressure(f"{label} reserve reached: free VRAM {gpu['free']}, RAM {gpu['available']}, commit {gpu['commit_free']} MiB")
                            else:
                                pressure_since=None
                        if progress_path and progress_path.exists():
                            try:
                                done,total=map(int,progress_path.read_text().split("/"))
                                if last_progress<done<=total:
                                    # The 512 and 1024 passes have very different step
                                    # durations; never extrapolate the first into the second.
                                    phase_end=total
                                    phase_name=""
                                    phase_changed=False
                                    if script=="v3_geometry.py" and total==30:
                                        phase_end=15 if done<=15 else total
                                        phase_name=" · 512" if done<=15 else " · 1024"
                                        phase_changed=last_progress<=15<done
                                    if not last_progress or phase_changed:
                                        first_sample=(time.monotonic(),done)
                                    dt=time.monotonic()-first_sample[0]
                                    rate=(done-first_sample[1])/dt if dt>0 else 0
                                    eta=f" · ~{round((phase_end-done)/rate)}s" if rate and done<phase_end else ""
                                    job.add_progress(f"{label} {100*done//total}%"+phase_name+eta)
                                    last_progress=done
                            except (OSError,ValueError):
                                pass
                        time.sleep(.6)
                finally:
                    if proc.poll() is None:
                        kill_tree(proc)
                        proc.wait(timeout=10)
                    code=proc.returncode
                    with (folder/"timings.jsonl").open("a",encoding="utf8") as log:
                        log.write(json.dumps(dict(stage=label,seconds=time.monotonic()-started,
                            min_free_mib=minimum,worker_profile=actual_profile,attempt=attempt+1,exit_code=code,cancelled=job.cancel_requested))+"\n")
                if job.cancel_requested:
                    raise ValueError("Cancelled")
                if code:
                    errors.seek(max(0,errors.tell()-4096))
                    tail=errors.read(4096).decode("utf8","replace").strip()
                    detail=f"{label} exit {code} (0x{code & 0xffffffff:08X})"
                    (folder/(script+".error.txt")).write_text(detail+"\n"+tail,encoding="utf8")
                    reason={73:"resource check failed",74:"reserve or timeout",0xc0000005:"native access violation"}.get(
                        code & 0xffffffff,"CUDA out of memory" if "CUDA out of memory" in tail else "see local diagnostic")
                    if code==74 and "reserve:" in tail:
                        pressure=next(line for line in tail.splitlines() if "reserve:" in line)
                        raise Pressure(f"{detail} {pressure[:180]}")
                    raise ValueError(f"{detail} {reason} [{key}]")
        views = folder/"views"
        output = folder/"Static.glb"
        if only or reuse:
            if photo:
                if edit:
                    # Preserve the sample in a separate directory; only the
                    # explicit requested changes go through FLUX.
                    stage("Prepare texture photo","flux_worker.py","--texture-photo",photo,folder/"original-texture","512")
                    stage("FLUX surface","flux_worker.py","--surface",sd,root/"models",folder/"surface",
                          "--edit",folder/"original-texture/reference.png","--",
                          "Edit the supplied material reference only as requested. Preserve its other characteristics. "+surface)
                else:
                    # No generative redraw for a requested exact sample.
                    stage("Prepare texture photo","flux_worker.py","--texture-photo",photo,folder/"surface")
            else:
                stage("FLUX surface","flux_worker.py","--surface",sd,root/"models",folder/"surface","--",surface)
            color = folder/"surface/T_Surface_BaseColor.png"
            review(folder/"surface","texture")
        if only:
            stage("Marigold IID","marigold_worker.py",root,folder/"surface/reference.png",folder/"surface/iid")
            stage("Surface maps","view_pipeline.py","surface",folder/"surface",revised_policy)
            files = {role.lower():str(color.with_name("T_Surface_"+role+".png"))
                     for role in ("BaseColor","Roughness","Metallic")}
            summary = "Tile with estimated roughness and uniform metallic, no normal map."
        else:
            if v3:
                v3root,_=v3
                brief=prompt+", "+surface
                if photo:
                    if edit:
                        photo_dir=folder/"original"
                        stage("Prepare photo","flux_worker.py","--normalize-photo",photo,photo_dir/"reference.png")
                        stage("FLUX edit","v3_reference.py",sd,root/"models",folder,
                              "--edit",photo_dir/"reference.png","--",
                              "Edit this exact object only as requested. Preserve all other details and remove the background if present. "+brief)
                    else:
                        stage("Prepare photo","flux_worker.py","--prepare-photo",photo,folder)
                        preparation=folder/"photo-preparation.json"
                        # Old resumable photo jobs already have a cutout and
                        # no preparation receipt. Honour that completed step.
                        needs_flux=json.loads(preparation.read_text("utf8"))["needs_flux"] if preparation.is_file() else False
                        if needs_flux:
                            stage("FLUX remove background","v3_reference.py",sd,root/"models",folder,
                                  "--edit",folder/"photo-input.png","--",
                                  "Remove the surrounding background from this exact object, isolate it on a pure white backdrop. "
                                  "Preserve its identity, proportions, pose, view, colors and all details; do not redesign it. "
                                  "The intended object is: "+prompt)
                else:
                    stage("FLUX reference","v3_reference.py",sd,root/"models",folder,"--",brief)
                review(folder,"object")
                # Route only after seeing the actual FLUX cutout. The
                # inexpensive deterministic classifier writes a checkpoint;
                # a resumed job must follow the exact already-made choice.
                route_path=folder/"texture-route.json"
                route_args=["assess","--prompt",prompt,"--surface",reviewed_surface,
                            "--reference",folder/"cut.png","--mode",texture_mode,
                            "--output",route_path]
                # The cutout is already prepared and approved, whether it came
                # from FLUX or a supplied photo. Run the same visual fallback;
                # do not pass the obsolete photo veto to the legacy worker.
                stage("Assessing reference material","v3_tile.py",*route_args)
                try:
                    route=json.loads(route_path.read_text("utf8"))
                    if route.get("route") not in {"tile","unique"}:
                        raise ValueError("Invalid texture-route checkpoint")
                except (OSError,ValueError,TypeError) as exc:
                    raise ValueError("Missing or invalid texture-route checkpoint") from exc
                tile=(route["route"]=="tile" and texture_mode!="unique")
                chosen_policy=revised_policy
                if tile:
                    material=str(route.get("material_brief") or "").strip()
                    if not material or len(material)>1500:
                        raise ValueError("Invalid homogeneous material checkpoint")
                    from v3_tile import resolve_tile_policy
                    chosen_policy=resolve_tile_policy(prompt,material,revised_policy)
                    if photo:
                        # Use the exact approved photo (or edited photo) as the
                        # FLUX image reference; make a flat material swatch,
                        # never draw the object itself into its tile.
                        from asset_preview import reference_identity
                        image,_=reference_identity(folder)
                        tile_prompt=("Extract the single surface material visible on the object in the supplied image. "
                                     "Create a flat, full-frame, seamless repeating material swatch matching its color, grain and finish. "
                                     "Do not draw the object, its silhouette, shape, geometry, background, or cast shadows. "
                                     "Material description: "+material)
                        stage("FLUX surface","flux_worker.py","--surface",sd,root/"models",folder/"surface",
                              "--edit",image,"--",tile_prompt)
                    else:
                        stage("FLUX surface","flux_worker.py","--surface",sd,root/"models",folder/"surface","--",material)
                stage("TripoSG","flux_worker.py","--mesh",root/"meshSG")
                stage("Cleaning hidden shells","v3_mesh.py","preclean",folder)
                stage("Direct3D-V3 geometry","v3_geometry.py",v3root,folder)
                stage("Moderate geometry reduction","v3_mesh.py","moderate",folder)
                stage("Cleaning refined geometry","v3_mesh.py","postclean",folder)
                stage("Selective mesh optimization","v3_mesh.py","reduce",folder,str(height))
                stage("Visibility-weighted UV","v3_mesh.py","unwrap",folder)
                stage("Blender UV packing","v3_blender_uv.py",folder/"uv-input.npz",folder/"uv-packed.npz")
                stage("Validating packed UV","v3_mesh.py","uv-finalize",folder)
                if tile:
                    stage("Marigold material maps","marigold_worker.py",root,folder/"surface/reference.png",folder/"surface/iid")
                    stage("PBR tile and normal bake","v3_tile.py",folder/"UV.glb",folder/"high.npz",
                          folder/"surface",output,chosen_policy)
                else:
                    stage("Reference alignment","v3_mesh.py","align",folder)
                    stage("Direct3D-V3 Albedo","v3_albedo.py",v3root,folder)
                    stage("Canonical surface views","v3_material.py","render",folder)
                    stage("Marigold material maps","v3_material.py","estimate",folder,root)
                    stage("PBR atlas and normal bake","v3_material.py","package",folder,revised_policy)
                files={"mesh":str(output)}
                summary=("Static V3 mesh, repeating PBR material" if tile else
                         "Static V3 mesh, unique 2K PBR atlas")+". Geometry ID "+source.name
            else:
                if not reuse:
                    if photo:
                        photo_dir = folder/"original" if edit else folder
                        stage("Prepare photo","flux_worker.py","--photo",photo,photo_dir)
                        if edit:
                            stage("FLUX edit","flux_worker.py",sd,root/"models",folder,
                                  "--edit",photo_dir/"reference.png","--",prompt+", "+surface)
                    else:
                        stage("FLUX reference","flux_worker.py",sd,root/"models",folder,"--",prompt+", "+surface)
                    stage("TripoSG","flux_worker.py","--mesh",root/"meshSG")
                    color = folder/"reference.png"
                stage("UV and high-to-low normal bake","prepare_static.py",source/("Static.glb" if reuse else "raw.npz"),
                      color,output,"--height",str(height),"--metallic",str(int(revised_policy=="bare")),
                      "--roughness","0.35" if revised_policy=="bare" else "0.65")
                use_game = not reuse
                stage("Visibility","view_pipeline.py","render",views,output,"512" if profile=="eco" else "768","sg" if use_game else "reuse")
                if use_game:
                    stage("GameAsset-Tex","gameasset_worker.py",root,folder/"cut.png",views)
                stage("Marigold IID","view_pipeline.py","estimate",views,root)
                stage("PBR atlas","view_pipeline.py","combine",views,output,revised_policy)
                files = {"mesh":str(output)}
                summary = "Estimated PBR, high-to-low normals. Geometry ID "+source.name
        # Final output must exist and be readable, including on a resumed
        # job. A receipt detects same-size corruption on the next resume.
        _write_checkpoint(receipt,_result_receipt(files),check)
        if not importing:
            _cache_state(folder,"protected")
            return True, summary+" "+json.dumps(files)
        check()
        job.add_progress("Waiting for Unreal Editor")
        for _ in range(120):
            check()
            if _editor_lock(job, parent) is None:
                break
            time.sleep(.5)
        else:
            return False, "Unreal busy. Generated files retained at "+str(folder)
        check()
        job.add_progress("Importing and checking mesh/material")
        dest = "/Game/Pixie/Local/A_"+key[:12]
        native_source = ""
        if not only and not reuse and output.with_suffix(".pxh").is_file():
            from ml_install import gpu_info
            try:
                status = gpu_info()
                if status["available"] >= 3200 and status["free"] >= 2048:
                    native_source = str(output.with_suffix(".pxh"))
                else:
                    job.add_progress("Keeping local normal map to preserve editor memory")
            except (OSError, ValueError, subprocess.SubprocessError):
                job.add_progress("Keeping local normal map: memory check unavailable")
        check()
        if target and identity!=current_identity():
            raise ValueError("Placement target changed. Import stopped.")
        check()
        # The editor may consume source paths even if import validation fails.
        _cache_state(folder,"protected")
        reply = ct.ue_import(dict(files=list(files.values()), destination=dest, replace=False,
                                  make_material=only),expected_project=str(project),
                             native_source=native_source,expected_file=str(project_file))
        if only:
            mesh = local_materials.validate_import(reply,files)["material"]
            summary += " Material: "+mesh
        else:
            mesh = verified_mesh(reply,True,True)
            info = next(i for i in local_materials.import_payload(reply)["imported"] if i.get("asset")==mesh)
            mode = info.get("normal_bake","external")
            summary += " Normal bake: " + ("UE Geometry Script" if mode.startswith("native:") else "local GLB")
            (folder/"import.json").write_text(json.dumps(info),encoding="utf8")
        checkpoint.unlink(missing_ok=True)
        asset_ledger.note("ue_import",{"destination":dest},reply)
        check()
        if target or spawn:
            check()
            from ue_blueprint_tools import _run
            from ue_tools import PLACE_HELPER, pie_guarded
            from action_journal import journal
            entry = journal.begin("ue_set_material" if only else "ue_spawn_actor", {"name": mesh,"target":target})
            placed = "❌ Placement interrupted"
            try:
                placed = _run(pie_guarded(ASSIGN if only else PLACE_HELPER + PLACE), _transact=False, mesh_path=mesh,
                              expected_project=str(project), target_label=target, slot=slot, expected_level=level_path,
                              expected_identity=identity,replace_target=replace,expected_file=str(project_file),
                              transaction_title=entry.title, direction=args.get("placement","right"))
            finally:
                journal.finish(entry, placed if '"placed"' in placed else "❌ " + placed)
            if not placed.startswith("✅") or '"placed"' not in placed:
                return False, "Imported "+dest+" but placement failed: "+placed[:240]
            summary += " "+placed
        if not job.cancel_requested:
            job.add_progress("Cleaning temporary generation files")
            if not _cleanup_import_cache(cache,folder,files):
                summary += " (Some temporary files retained.)"
        return True, summary+" Imported "+dest

    result = jobs.submit("local_asset","FLUX surface" if only else "Static prop",run,
                         resources=["local:gpu"],queue_if_busy=False,meta={"parent":parent})
    return f"Queued #{result.id}. Wait for completion." if hasattr(result,"id") else "❌ "+result.describe()

_TARGET = r"""
import os
if not os.path.samefile(unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path()),expected_file):
    raise RuntimeError("Project changed")
actors=_eas()
matches=list(actors.get_selected_level_actors()) if target_label=="@selected" else [
    a for a in actors.get_all_level_actors() if a.get_actor_label()==target_label]
if len(matches)!=1:
    raise RuntimeError("Expected one target")
target_actor=matches[0]
identity=[target_actor.get_path_name(),target_actor.get_editor_property("actor_guid").export_text()]
if assignment:
    components=target_actor.get_components_by_class(unreal.MeshComponent)
    if len(components)!=1:
        raise RuntimeError("Need one mesh component")
    component=components[0]
    count=component.get_num_materials()
    index=0 if slot is None and count==1 else slot
    if index is None or not 0<=index<count:
        raise RuntimeError("Specify a valid slot")
    previous=component.get_material(index)
    identity.extend([component.get_path_name(),index,previous.get_path_name() if previous else ""])
"""
IDENTIFY = 'assignment=locals().get("assignment",False)\n' + _TARGET + '_output({"identity":identity})'
ASSIGN = 'assignment=True\n' + _TARGET + r"""
if identity!=expected_identity or not expected_level or _les().get_current_level().get_path_name()!=expected_level:
    raise RuntimeError("Material target changed")
material=unreal.EditorAssetLibrary.load_asset(mesh_path)
if not isinstance(material,unreal.MaterialInterface):
    raise RuntimeError("Missing imported material")
with unreal.ScopedEditorTransaction(transaction_title):
    target_actor.modify()
    component.modify()
    component.set_material(index,material)
    if component.get_material(index)!=material:
        component.set_material(index,previous)
        raise RuntimeError("Assignment failed")
    _output({"placed":material.get_path_name(),"actor":target_actor.get_actor_label(),"slot":index})
"""

PLACE = r"""
import os
if not os.path.samefile(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()), expected_project):
    raise RuntimeError("Project changed before placement")
actors = _eas()
if "expected_level" in locals() and (not expected_level or _les().get_current_level().get_path_name()!=expected_level):
    raise RuntimeError("Level changed or unavailable")
if "expected_file" in locals() and not os.path.samefile(unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path()),expected_file):
    raise RuntimeError("Project changed")
if target_label:
    matches = list(actors.get_selected_level_actors()) if target_label=="@selected" else [a for a in actors.get_all_level_actors() if a.get_actor_label() == target_label]
    if len(matches) != 1:
        raise RuntimeError("Expected exactly one target actor with that label")
    old=matches[0]
    if "expected_identity" in locals() and [old.get_path_name(),old.get_editor_property("actor_guid").export_text()]!=expected_identity:
        raise RuntimeError("Target changed")
    origin=old.get_actor_location()
else:
    camera,rotation=unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_level_viewport_camera_info()
    origin=camera+unreal.MathLibrary.get_forward_vector(rotation)*300.0
replacing=locals().get("replace_target",False)
obj = unreal.EditorAssetLibrary.load_asset(mesh_path)
if not isinstance(obj, unreal.StaticMesh):
    raise RuntimeError("Missing imported mesh")
with unreal.ScopedEditorTransaction(transaction_title if "transaction_title" in locals() else "Pixie: place local asset"):
    actor = actors.spawn_actor_from_object(obj, origin)
    try:
        pos = origin if replacing or not target_label else _pixie_placed_location(actor, matches[0], direction, 0.0 if direction == "above" else 10.0)
        if pos is None or not actor.set_actor_location(pos, False, True):
            raise RuntimeError("Could not place mesh")
        if actor.static_mesh_component.static_mesh != obj:
            raise RuntimeError("Unexpected mesh on actor")
        if replacing:
            actor.set_actor_rotation(old.get_actor_rotation(),False)
        _pixie_mark_created(actor)
        if replacing:
            old.modify()
            if not actors.destroy_actor(old):
                raise RuntimeError("Could not remove original actor")
        _output({"placed": actor.get_actor_label(), "location": str(actor.get_actor_location())})
    except Exception:
        if actor:
            actors.destroy_actor(actor)
        raise
"""
