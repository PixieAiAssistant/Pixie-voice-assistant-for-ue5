"""Pinned optional weight downloads with resumable, bounded range requests."""
from pathlib import Path
import hashlib
import json
import shutil
import subprocess
import threading
import concurrent.futures
import blender_runtime
from blender_runtime import resolve_blender
import v3_install

MANIFEST = json.loads(Path(__file__).with_name("ml_manifest.json").read_text("utf8"))
MANIFEST[blender_runtime.PACKAGE] = blender_runtime.SPEC
MANIFEST.update(v3_install.MANIFEST)
BLOCK = 16*1024**2
RUNTIME = json.loads(Path(__file__).with_name("ml_runtime.json").read_text("utf8"))
for component in RUNTIME:
    MANIFEST["runtime-"+component["name"]] = dict(
        url=component["url"], license=component["license"],
        files={"packages/"+component["url"].split("/")[-1]:[component["size"],component["sha256"]]})



def valid(path, size, digest):
    if not path.is_file() or path.stat().st_size != size:
        return False
    h = hashlib.sha256() if len(digest)==64 else hashlib.sha1(f"blob {size}\0".encode())
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1024**2),b""):
            h.update(chunk)
    return h.hexdigest() == digest


def file_path(root, name, rel):
    if "source_dir" in MANIFEST[name]:
        return root/MANIFEST[name]["source_dir"]/rel
    if "url" in MANIFEST[name]:
        return root/rel
    if name=="TripoSG":
        return root/"meshSG"/"weights"/rel
    return root/name/rel


def _partial(target,size,block):
    cached=0
    for i,offset in enumerate(range(0,size,block)):
        piece=target.with_name(target.name+f".pixie-{i}")
        if not piece.is_symlink() and piece.is_file() and piece.stat().st_size==min(block,size-offset):
            cached+=piece.stat().st_size
    tmp=target.with_name(target.name+".pixie-assembling")
    scratch=min(size,tmp.stat().st_size) if not tmp.is_symlink() and tmp.is_file() else 0
    return cached,scratch


def remaining_space(root,profile,stop):
    retained=peak=0
    for name in plan(profile):
        spec=MANIFEST[name]
        for rel,(size,digest) in spec["files"].items():
            if stop.is_set():
                raise InterruptedError("Paused")
            target=file_path(root,name,rel)
            if target.is_symlink() or not target.resolve().is_relative_to(root):
                raise ValueError("Unsafe model destination")
            if valid(target,size,digest):
                continue
            block=size if "codeload.github.com/" in spec.get("url","") else BLOCK
            cached,scratch=_partial(target,size,block)
            peak=max(peak,retained+2*size-cached-scratch+128*1024**2)
            retained+=size-cached-scratch
    base = max(peak,retained+8*1024**3+(0 if v3_install.ready(root) else v3_install.EXTRA_EXPANSION))
    return base+blender_runtime.required_space(root,lambda target,size:_partial(target,size,BLOCK))


def install(root, name, stop, progress=print):
    root = Path(root).resolve()
    spec = MANIFEST[name]
    total = sum(v[0] for v in spec["files"].values())
    completed = 0
    for rel,(size,digest) in spec["files"].items():
        target = file_path(root,name,rel)
        if not target.resolve().is_relative_to(root) or target.is_symlink():
            raise ValueError("Unsafe model destination")
        if valid(target,size,digest):
            completed += size
            continue
        if target.exists():
            # Repair only a manifest-owned file in a recognized Pixie pack.
            # Preserve the damaged artifact for inspection; never delete it or
            # overwrite arbitrary user material in a chosen directory.
            marker=root/".pixie-local-v1"
            profile=marker.read_text().strip() if marker.is_file() and not marker.is_symlink() else ""
            if profile not in PROFILES or (name not in plan(profile) and name!=blender_runtime.PACKAGE) or not target.is_file():
                raise ValueError("Existing file does not match manifest: "+rel)
            import uuid
            quarantine=target.with_name(target.name+".pixie-corrupt-"+uuid.uuid4().hex)
            if quarantine.exists() or not quarantine.resolve().is_relative_to(root):
                raise ValueError("Unsafe repair path")
            if stop.is_set():
                raise InterruptedError("Paused")
            target.rename(quarantine)
            progress("Repairing "+name)
        target.parent.mkdir(parents=True,exist_ok=True)
        url = spec.get("url") or (spec["source_base"]+rel if "source_base" in spec else f"https://huggingface.co/{spec['repo']}/resolve/{spec['revision']}/{rel}?download=true")
        block = size if "codeload.github.com/" in url else BLOCK
        if shutil.disk_usage(root).free < size*2-sum(_partial(target,size,block))+128*1024**2:
            raise OSError("Insufficient disk space")
        def fetch(i):
            if stop.is_set():
                raise InterruptedError("Paused")
            first = i*block
            last = min(first+block,size)-1
            piece = target.with_name(target.name+f".pixie-{i}")
            if piece.is_symlink():
                raise ValueError("Unsafe temporary path")
            if piece.exists() and piece.stat().st_size == last-first+1:
                return piece
            args = ["curl.exe","-q","--proto","=https","-fsSL","--retry","3","--max-time","90",
                    "--connect-timeout","12","--speed-limit","1024","--speed-time","20"]
            if size > block:
                args += ["-r",f"{first}-{last}"]
            with subprocess.Popen(args+[url,"-o",str(piece)],creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
                                  stderr=subprocess.DEVNULL) as proc:
                while proc.poll() is None:
                    if stop.wait(.25):
                        proc.kill()
                        raise InterruptedError("Paused")
            if proc.returncode or piece.stat().st_size != last-first+1:
                raise IOError("Download failed: "+rel)
            return piece
        tmp = target.with_name(target.name+".pixie-assembling")
        if tmp.is_symlink():
            raise ValueError("Unsafe temporary path")
        pieces = []
        with concurrent.futures.ThreadPoolExecutor(3) as pool, tmp.open("wb") as stream:
            try:
                for piece in pool.map(fetch,range((size+block-1)//block)):
                    pieces.append(piece)
                    with piece.open("rb") as src:
                        shutil.copyfileobj(src,stream)
                    completed += piece.stat().st_size
                    progress(f"{name} {completed*100/total:.1f}%")
            except Exception:
                stop.set()
                raise
        if not valid(tmp,size,digest):
            for piece in pieces:
                piece.unlink()
            raise ValueError("Integrity check failed: "+rel)
        tmp.rename(target)
        for piece in pieces:
            piece.unlink()


if __name__=="__main__":
    import sys
    for name in sys.argv[2:]:
        install(sys.argv[1],name,threading.Event())

IID = "marigold-iid-appearance-v1-1"
PROFILES = {
    "eco": ("TripoSG","TripoSG-code",*v3_install.COMPONENTS),
    "sg": ("TripoSG","TripoSG-code",*v3_install.COMPONENTS),
}


def plan(profile):
    keys = ["sd-cli","encoder","flux","fullvae",IID,*PROFILES[profile]]
    keys.extend("runtime-"+r["name"] for r in RUNTIME)
    return keys


def gpu_info():
    import ctypes
    class Status(ctypes.Structure):
        _fields_ = [("length",ctypes.c_ulong),("percent",ctypes.c_ulong)]+[
            (n,ctypes.c_ulonglong) for n in ("ram","free","page","pagefree","virtual","vfree","extended")]
    status = Status()
    status.length = ctypes.sizeof(Status)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    row = subprocess.check_output(["nvidia-smi","-i","0",
        "--query-gpu=name,driver_version,memory.total,memory.free","--format=csv,noheader,nounits"],
        timeout=6,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)).decode().strip()
    name,driver,total,free = row.split(", ")
    if int(total)<7600 or int(driver.split(".")[0])<580:
        raise ValueError("Requires NVIDIA 8 GB or larger with a CUDA 13 compatible driver")
    return dict(name=name,driver=driver,total=int(total),free=int(free),ram=status.ram//1048576,
                available=status.free//1048576,commit_free=status.pagefree//1048576,profile="sg" if int(total)>=11500 else "eco")


def primary_ready(root, profile):
    """Reuse a previously installed primary runtime during a V3-only upgrade.

    provision() has already verified the retained archives. Never overwrite an
    in-use embedded interpreter just because a new optional component was added.
    """
    root=Path(root)
    try:
        spec=json.loads((root/"installed.json").read_text("utf8"))
        if spec["profile"]!=profile or (root/".pixie-local-v1").read_text().strip()!=profile:
            return False
        critical=("runtime/python.exe","runtime/python313.zip","runtime/python313._pth",
                  "runtime/Lib/site-packages/torch/__init__.py","sd/sd-cli.exe",
                  "meshSG/weights/vae/config.json")
        return v3_install.embedded_python_ready(root/'runtime',v3_install.PRIMARY_PATHS) and all((root/f).is_file() for f in critical) and all(
            spec["versions"].get(k)==MANIFEST[k] and all(file_path(root,k,f).is_file() and
                file_path(root,k,f).stat().st_size==value[0] for f,value in MANIFEST[k]["files"].items())
            for k in plan(profile) if k not in v3_install.COMPONENTS and k!="TripoSG-code")
    except (OSError,ValueError,TypeError,KeyError):
        return False


def unpack(root, profile, stop, progress=print, runtime_only=False):
    import tarfile
    import zipfile
    root = Path(root).resolve()
    runtime = root/"runtime"
    site = runtime/"Lib"/"site-packages"
    def copy(src,dest):
        if not dest.resolve().is_relative_to(root) or dest.is_symlink() or ".." in dest.parts:
            raise ValueError("Unsafe bundle path")
        dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open("wb") as out:
            shutil.copyfileobj(src,out)
    reuse_core=not runtime_only and primary_ready(root,profile)
    if reuse_core:
        progress("Reusing installed base runtime")
    for name in (() if reuse_core else plan(profile)):
        if stop.is_set():
            raise InterruptedError("Paused")
        spec = MANIFEST[name]
        if name.startswith("runtime-"):
            dest = runtime if name=="runtime-python" else site
        elif not runtime_only and name in ("UltraTex","sd-cli"):
            dest = {"UltraTex":root,"sd-cli":root/"sd"}[name]
        else:
            continue
        rel,(size,digest) = next(iter(spec["files"].items()))
        archive = root/rel
        if not valid(archive,size,digest):
            raise ValueError("Invalid archive "+rel)
        progress(name)
        if name=="runtime-antlr4-python3-runtime":
            with tarfile.open(archive) as tar:
                for m in tar:
                    if m.isfile() and "/src/antlr4/" in m.name:
                        with tar.extractfile(m) as src:
                            copy(src,site/m.name.split("/src/",1)[1])
            continue
        with zipfile.ZipFile(archive) as z:
            for entry in z.infolist():
                if stop.is_set():
                    raise InterruptedError("Paused")
                if entry.is_dir():
                    continue
                path = entry.filename
                if ".data/purelib/" in path:
                    path = path.split(".data/purelib/",1)[1]
                if ".data/platlib/" in path:
                    path = path.split(".data/platlib/",1)[1]
                with z.open(entry) as src:
                    copy(src,dest/path)
    (runtime/"python313._pth").write_text("python313.zip\n.\nLib/site-packages\nworkers\n",encoding="ascii")
    install_workers(runtime)
    if not runtime_only:
        v3_install.unpack(root,stop,progress,valid)
    imports = "import omegaconf, torch, torchvision, transformers, diffusers, xatlas, embreex, trimesh, scipy, fast_simplification, psutil; assert torch.cuda.is_available()"
    subprocess.run([runtime/"python.exe","-c",imports],check=True,timeout=120,
                   creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))


def sync_photo_worker(root):
    """Existing users keep their downloaded ML pack; update only the bundled
    FLUX worker needed for new CPU preparation modes, with no network access."""
    root=Path(root).resolve()
    workers=root/"runtime/workers"
    for path in (root/"runtime",workers):
        if path.is_symlink() or getattr(path,"is_junction",lambda:False)():
            raise ValueError("Unsafe local worker path")
    if workers.resolve().parent!=root/"runtime":
        raise ValueError("Unsafe local worker destination")
    workers.mkdir(parents=True,exist_ok=True)
    source=Path(__file__).with_name("flux_worker.py")
    target=workers/"flux_worker.py"
    if target.is_symlink():
        raise ValueError("Unsafe FLUX worker file")
    data=source.read_bytes()
    if target.is_file() and target.read_bytes()==data:
        return
    temporary=workers/"flux_worker.py.pixie-update"
    if temporary.is_symlink():
        raise ValueError("Unsafe FLUX worker update")
    temporary.write_bytes(data)
    temporary.replace(target)


def install_workers(runtime):
    """Update packaged CPU workers independently of the model downloads."""
    workers = runtime/"workers"
    workers.mkdir(exist_ok=True)
    # Keep all model terms, notices and GPL auxiliary script source available
    # offline alongside the separately downloaded local model pack.
    licenses = Path(__file__).parent / "third_party/local_licenses"
    if licenses.is_dir():
        dest = runtime.parent / "third_party_licenses"
        dest.mkdir(parents=True, exist_ok=True)
        for path in licenses.iterdir():
            if path.is_file():
                shutil.copyfile(path, dest / path.name)
    for module in ("flux_worker","triposg_worker","bake_static","prepare_static","surface_reduce",
                   "gameasset_worker","multiview","marigold_worker","view_pipeline"):
        path = Path(__file__).with_name(module+".py")
        if path.exists():
            shutil.copyfile(path,workers/path.name)
    for path in Path(__file__).parent.glob("v3_*.py"):
        if path.name != "v3_install.py":
            shutil.copyfile(path,workers/path.name)
    cover = Path(__file__).parent / "third_party/v3_cover"
    if cover.is_dir():
        dest = workers / "third_party/v3_cover"
        dest.mkdir(parents=True,exist_ok=True)
        for name in ("cover.dll","cover.cpp","LICENSE-cover.txt"):
            if (cover/name).is_file():
                shutil.copyfile(cover/name,dest/name)
    native = Path(__file__).parent / "third_party/meshoptimizer"
    if native.is_dir():
        dest = workers / "third_party/meshoptimizer"
        dest.mkdir(parents=True, exist_ok=True)
        for name in ("normopt.dll", "LICENSE.txt"):
            if (native / name).is_file():
                shutil.copyfile(native / name, dest / name)


def provision(root, profile, stop, progress):
    root = Path(root).resolve()
    marker = root/".pixie-local-v1"
    if root.exists() and any(root.iterdir()) and not marker.is_file():
        raise ValueError("Choose an empty Pixie model directory")
    root.mkdir(exist_ok=True,parents=True)
    if marker.is_file() and marker.read_text()!=profile:
        raise ValueError("This directory contains a different profile")
    if stop.is_set():
        raise InterruptedError("Paused")
    # If only Blender is missing, do not reinstall or rehash completed model packs.
    if models_ready(root):
        if shutil.disk_usage(root).free<blender_runtime.required_space(root,lambda target,size:_partial(target,size,BLOCK)):
            raise OSError("Insufficient space for Blender")
        blender_runtime.ensure_blender(root,stop,progress,install)
        install_workers(root/"runtime")
        return
    free=shutil.disk_usage(root).free
    if free<sizes(profile,root)[1]+128*1024**2 and free<remaining_space(root,profile,stop):
        raise OSError("Insufficient disk space")
    marker.write_text(profile)
    keys = plan(profile)
    for i,name in enumerate(keys):
        if stop.is_set():
            raise InterruptedError("Paused")
        install(root,name,stop,lambda info:progress(f"{i+1}/{len(keys)} {info}"))
    unpack(root,profile,stop,progress)
    blender_runtime.ensure_blender(root,stop,progress,install)
    if stop.is_set():
        raise InterruptedError("Paused")
    (root/"installed.json").write_text(json.dumps(dict(profile=profile,versions={k:MANIFEST[k] for k in keys})))

def models_ready(root):
    root = Path(root)
    try:
        profile = (root/".pixie-local-v1").read_text()
        spec = json.loads((root/"installed.json").read_text())
        if profile != spec["profile"] or profile not in PROFILES:
            return False
        return primary_ready(root,profile) and v3_install.ready(root) and all(
            MANIFEST[k]==spec["versions"][k] and all(file_path(root,k,f).stat().st_size==v[0]
                for f,v in MANIFEST[k]["files"].items()) for k in plan(profile))
    except (OSError,ValueError,TypeError,KeyError):
        return False


def ready(root):
    return models_ready(root) and resolve_blender(root) is not None


def default_root(profile):
    import os
    from string import ascii_uppercase
    import ctypes
    disks = [Path(f"{letter}:/") for letter in ascii_uppercase
             if ctypes.windll.kernel32.GetDriveTypeW(f"{letter}:/")==3]
    for drive in disks:
        path = drive/"PixieLocal"/profile
        if ready(path):
            return path
    drive = max(disks,key=lambda d:shutil.disk_usage(d).free)
    if drive==Path.home().anchor or str(drive)==Path.home().anchor:
        drive = Path(os.environ["LOCALAPPDATA"])
    return drive/"PixieLocal"/profile


def sizes(profile,root=None):
    # Disk includes retained downloads for offline repair and conservative expansion headroom.
    total = sum(v[0] for k in plan(profile) for v in MANIFEST[k]["files"].values())
    largest = max(v[0] for k in plan(profile) for v in MANIFEST[k]["files"].values())
    disk = total+max(8*1024**3,largest)+(0 if root and v3_install.ready(root) else v3_install.EXTRA_EXPANSION)
    if not resolve_blender(root):
        total += blender_runtime.SIZE
        disk += 2*blender_runtime.SIZE+blender_runtime.EXPANSION
    return total,disk


def remove_downloads(root, profile, progress):
    root = Path(root).resolve()
    if root.name!=profile or root.parent.name!="PixieLocal" or (root/".pixie-local-v1").read_text()!=profile:
        raise ValueError("Unrecognized model directory")
    for k in plan(profile):
        progress(k)
        for rel,(size,digest) in MANIFEST[k]["files"].items():
            path = file_path(root,k,rel)
            if path.resolve().is_relative_to(root) and not path.is_symlink() and valid(path,size,digest):
                path.unlink()
    # Remove only our verified Blender archive, not the user's Blender or extracted portable copy.
    archive=root/blender_runtime.ARCHIVE
    if archive.resolve().is_relative_to(root) and not archive.is_symlink() and valid(archive,blender_runtime.SIZE,blender_runtime.SHA256):
        archive.unlink()
    # Do not recursively delete any directory, including files added by the user.
    (root/"installed.json").unlink(missing_ok=True)
