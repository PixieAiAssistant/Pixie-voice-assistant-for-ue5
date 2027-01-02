"""Standalone FLUX.2 Klein worker. Run with the ML interpreter, never the UI process."""
import argparse
import os
import json
from pathlib import Path
import subprocess
import time

import numpy as np
from PIL import Image
import psutil


def periodic(rgb):
    # Overlap opposite edges with a smoothstep ramp. Put the cut inside the tile.
    for axis in (0, 1):
        a = np.moveaxis(rgb, axis, 0)
        n = len(a) // 8
        w = np.linspace(0, 1, n)[:, None, None]
        w = w*w*(3-2*w)
        blend = a[-n:]*(1-w) + a[:n]*w
        rgb = np.moveaxis(np.concatenate([a[n:-n], blend]), 0, axis)
    return np.uint8(rgb.round())


def commit_free():
    if os.name != "nt":
        return None
    import ctypes
    status=(ctypes.c_ulonglong*8)()
    status[0]=ctypes.sizeof(status)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return status[4]//1048576


from collections.abc import Mapping


class MappedCheckpoint(Mapping):
    """Immutable safetensors mapping, fetched and cast one parameter at a time."""
    def __init__(self,path,model):
        import mmap,torch
        from safetensors import safe_open
        self.torch=torch
        with safe_open(path,framework="pt",device="cpu") as sf:
            self.names=set(sf.keys())
        with open(path,"rb") as f:
            self.header=json.loads(f.read(int.from_bytes(f.read(8),"little")))
            self.offset=f.tell()
            self.file=mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ)
        state=model.state_dict()
        if set(state)!=self.names or any(tuple(v.shape)!=tuple(self.header[k]["shape"]) for k,v in state.items()):
            raise ValueError("Mapped checkpoint does not match model")
    def __iter__(self):return iter(self.names)
    def __len__(self):return len(self.names)
    def __contains__(self,key):return key in self.names
    def __getitem__(self,key):
        if key not in self.names:raise KeyError(key)
        t=self.torch
        item=self.header[key]
        dtype={"F32":t.float32,"F16":t.float16,"BF16":t.bfloat16,"I64":t.int64}[item["dtype"]]
        import math
        x=t.frombuffer(self.file,dtype=dtype,offset=self.offset+item["data_offsets"][0],count=math.prod(item["shape"])).reshape(item["shape"])
        # Never pass a writable tensor backed by the read-only checkpoint to consumers.
        return x.to(dtype=t.float16 if x.is_floating_point() else dtype,copy=True)


class WorkingSetTrim:
    """Best-effort paging of only this worker or its live direct subprocess.

    This is not a commit release. Windows chooses pageable resident pages and
    may page them back later; no unrelated process or pagefile is changed.
    """
    def __init__(self):
        self.last = float("-inf")
        self.attempts = self.succeeded = 0

    @staticmethod
    def _owned(proc):
        try:
            return proc.is_running() and (proc.pid == os.getpid() or proc.ppid() == os.getpid())
        except (psutil.Error, OSError):
            return False

    @classmethod
    def _trim(cls, proc):
        if os.name != "nt" or not cls._owned(proc):
            return False
        import ctypes
        k = ctypes.windll.kernel32
        trim = ctypes.windll.psapi.EmptyWorkingSet
        trim.argtypes = [ctypes.c_void_p]
        if proc.pid == os.getpid():
            k.GetCurrentProcess.restype = ctypes.c_void_p
            return bool(trim(k.GetCurrentProcess()))
        # PROCESS_QUERY_INFORMATION | PROCESS_SET_QUOTA, no broader rights.
        k.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        k.OpenProcess.restype = ctypes.c_void_p
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = k.OpenProcess(0x0400 | 0x0100, False, proc.pid)
        if not handle:
            return False
        try:
            # psutil is_running validates the original process identity, even
            # if its PID was recycled between observation and OpenProcess.
            return cls._owned(proc) and bool(trim(handle))
        finally:
            k.CloseHandle(handle)

    def maybe(self, proc, ram):
        if os.name != "nt" or ram >= 1950:
            return
        now=time.monotonic()
        if now-self.last<1:
            return
        self.last=now
        if not self._owned(proc):
            return
        self.attempts += 1
        try:
            self.succeeded += int(self._trim(proc))
        except (OSError, AttributeError, psutil.Error):
            # Optimization is optional; the ordinary memory guard is not.
            pass


class Budget:
    """Track total board pressure and bound CUDA allocations in one isolated stage."""
    def __init__(self):
        import ctypes
        self.nv=ctypes.WinDLL("nvml.dll")
        self.device=ctypes.c_void_p()
        if self.nv.nvmlInit_v2() or self.nv.nvmlDeviceGetHandleByIndex_v2(0,ctypes.byref(self.device)):
            raise SystemExit(73)
        self.total,self.free,self.base=self.read()
        self.limit=min(8000,self.free-1536)
        self.pressure_since=None
        self.reason=None
        self.min_ram=psutil.virtual_memory().available//1048576
        self.min_commit=commit_free()
        self.peak=self.base
        self.rss=0
        self.start=time.monotonic()
        self.working_set_trim=WorkingSetTrim()

    def read(self):
        import ctypes
        info=(ctypes.c_ulonglong*3)()
        if self.nv.nvmlDeviceGetMemoryInfo(self.device,ctypes.byref(info)):
            raise SystemExit(73)
        return [v//1048576 for v in info]

    def sample(self,proc,*,trim=True):
        _,free,used=self.read()
        self.peak=max(self.peak,used)
        try:
            self.rss=max(self.rss,proc.memory_info().rss//1048576)
        except psutil.NoSuchProcess:
            pass
        ram=psutil.virtual_memory().available//1048576
        self.min_ram=min(self.min_ram,ram)
        if trim:
            self.working_set_trim.maybe(proc,ram)
        commit=commit_free()
        if commit is not None:
            self.min_commit=min(self.min_commit or commit,commit)
        if used-self.base>self.limit or free<1536:
            self.reason=f"GPU reserve: free {free}, delta {used-self.base}, limit {self.limit} MiB"
        elif psutil.virtual_memory().available<1300*1048576 or (commit is not None and commit<768):
            # Windows can extend commit automatically. Require sustained pressure.
            self.pressure_since=self.pressure_since or time.monotonic()
            if time.monotonic()-self.pressure_since<1.5:
                return
            self.reason=f"System reserve: available {self.min_ram}, commit remaining {commit} MiB"
        else:
            self.pressure_since=None
        if self.reason:
            print(self.reason,file=__import__("sys").stderr,flush=True)
            raise SystemExit(74)

    def report(self):
        return dict(seconds=round(time.monotonic()-self.start,2),nvml_base=self.base,
                    nvml_used=self.peak,delta=self.peak-self.base,rss=self.rss,min_ram=self.min_ram,min_commit=self.min_commit,reason=self.reason,limit=self.limit,
                    trim_attempts=self.working_set_trim.attempts,trim_succeeded=self.working_set_trim.succeeded)


def guard_torch(folder,stage):
    import torch,threading,atexit
    budget=Budget()
    if budget.limit<3200:
        raise SystemExit(73)
    torch.cuda.set_per_process_memory_fraction((budget.limit-640)/budget.total)
    proc=psutil.Process()
    stop=threading.Event()
    def monitor():
        try:
            while not stop.wait(.05):
                budget.sample(proc)
        except BaseException:
            (folder/(stage+"_memory.json")).write_text(json.dumps(budget.report()))
            os._exit(74)
    def finish():
        stop.set()
        report=budget.report()
        report.update(allocated=torch.cuda.max_memory_allocated()//1048576,
                      reserved=torch.cuda.max_memory_reserved()//1048576)
        (folder/(stage+"_memory.json")).write_text(json.dumps(report),encoding="utf8")
    atexit.register(finish)
    threading.Thread(target=monitor,daemon=True).start()


def execute(command, cwd):
    budget = Budget()
    ram = psutil.virtual_memory().available // 1048576
    mesh=any(str(arg).endswith("triposg_worker.py") for arg in command[:4])
    floor=(6400 if os.getenv("PIXIE_WORKER_PROFILE")=="eco" else 7552) if mesh else 4864
    if budget.free < floor or ram < 2304:
        raise SystemExit(73)
    with subprocess.Popen(command, cwd=cwd, stdout=subprocess.DEVNULL, stderr=None) as proc:
        try:
            child = psutil.Process(proc.pid)
            while proc.poll() is None:
                # TripoSG has its own guard and trims itself; FLUX CLI does not.
                budget.sample(child,trim=not mesh)
                ram = min(ram, psutil.virtual_memory().available // 1048576)
                if time.monotonic()-budget.start > 420:
                    raise SystemExit(74)
                time.sleep(.025)
        except SystemExit:
            (Path(cwd)/"process_memory.json").write_text(json.dumps(budget.report()))
            raise
        finally:
            if proc.poll() is None:
                proc.kill()
        if proc.returncode:
            import ctypes,sys
            print(f"Child exit {proc.returncode}",file=sys.stderr,flush=True)
            if os.name=="nt":
                ctypes.windll.kernel32.ExitProcess(ctypes.c_uint(proc.returncode))
            raise SystemExit(proc.returncode)
    return dict(**budget.report(), min_free_gpu_mb=budget.free-budget.peak+budget.base, min_free_ram_mb=ram)


class PhotoBackgroundError(ValueError):
    """The inexpensive cutout cannot isolate the object confidently."""


def photo(path, folder):
    """Retain alpha or remove only a connected, near-uniform backdrop."""
    from PIL import ImageOps
    from scipy.ndimage import binary_propagation
    with Image.open(path) as src:
        if src.width*src.height > 32_000_000:
            raise ValueError("Reference too large")
        image = ImageOps.exif_transpose(src).convert("RGBA")
    image.thumbnail((1536,1536), Image.Resampling.LANCZOS)
    alpha = image.getchannel("A")
    if alpha.getextrema()[0] == 255:
        rgb = np.asarray(image, dtype=np.float32)[:,:,:3]
        edge = np.concatenate((rgb[0],rgb[-1],rgb[:,0],rgb[:,-1]))
        bg = np.median(edge,axis=0)
        if np.percentile(np.linalg.norm(edge-bg,axis=1),90)>36:
            raise PhotoBackgroundError("Complex background: use a cutout or a photo on a plain background")
        dist = np.linalg.norm(rgb-bg,axis=2)
        seed = np.zeros_like(dist,dtype=bool)
        seed[[0,-1]]=True
        seed[:,[0,-1]]=True
        outside = binary_propagation(seed & (dist<30), mask=dist<38)
        alpha = Image.fromarray(np.uint8(np.where(outside,np.clip((dist-18)/20,0,1),1)*255))
        image.putalpha(alpha)
    bbox=alpha.getbbox()
    if not bbox or np.mean(np.asarray(alpha)>127)<.01:
        raise PhotoBackgroundError("No clear foreground in reference")
    folder.mkdir(exist_ok=True,parents=True)
    crop=image.crop(bbox)
    side=round(max(crop.size)*1.2)
    cut=Image.new("RGBA",(side,side),(255,255,255,0))
    cut.paste(crop,tuple((side-s)//2 for s in crop.size))
    cut.save(folder/"cut.png")
    canvas=Image.new("RGB",cut.size,"white")
    canvas.paste(cut,mask=cut.getchannel("A"))
    canvas.save(folder/"input.png")
    canvas.save(folder/"reference.png")


def normalize_photo(path, target):
    """Decode and orient a user image without altering the depicted object."""
    from PIL import ImageOps
    with Image.open(path) as src:
        if src.width*src.height > 32_000_000:
            raise ValueError("Reference too large")
        image=ImageOps.exif_transpose(src).convert("RGBA")
    image.thumbnail((1536,1536),Image.Resampling.LANCZOS)
    canvas=Image.new("RGB",image.size,"white")
    canvas.paste(image,mask=image.getchannel("A"))
    target=Path(target)
    target.parent.mkdir(parents=True,exist_ok=True)
    canvas.save(target)


def prepare_photo(path,folder):
    """Preserve simple photos exactly; mark complex ones for a FLUX edit."""
    folder=Path(folder)
    folder.mkdir(parents=True,exist_ok=True)
    try:
        photo(path,folder)
    except PhotoBackgroundError:
        normalize_photo(path,folder/"photo-input.png")
        result={"needs_flux":True}
    else:
        result={"needs_flux":False}
    tmp=folder/"photo-preparation.tmp"
    tmp.write_text(json.dumps(result),encoding="utf8")
    tmp.replace(folder/"photo-preparation.json")


def texture_photo(path,folder,max_size=2048):
    """Use the attached material itself: center crop without distortion,
    then the same periodic edge blend as the normal FLUX material pipeline."""
    from PIL import ImageOps
    with Image.open(path) as src:
        if src.width*src.height > 32_000_000:
            raise ValueError("Reference too large")
        rgba=ImageOps.exif_transpose(src).convert("RGBA")
    if min(rgba.size)<32:
        raise ValueError("Texture reference too small")
    canvas=Image.new("RGB",rgba.size,"white")
    canvas.paste(rgba,mask=rgba.getchannel("A"))
    side=min(canvas.size)
    if max_size not in (512,2048):
        raise ValueError("Invalid texture size limit")
    size=min(max_size,2048 if side>1024 else 1024 if side>512 else 512)
    x,y=(canvas.width-side)//2,(canvas.height-side)//2
    source=canvas.crop((x,y,x+side,y+side)).resize((size,size),Image.Resampling.LANCZOS)
    folder=Path(folder)
    folder.mkdir(parents=True,exist_ok=True)
    source.save(folder/"reference.png")
    tile=Image.fromarray(periodic(np.asarray(source))).resize((size,size),Image.Resampling.LANCZOS)
    tile.save(folder/"T_Surface_BaseColor.png")
    (folder/"flux.json").write_text(json.dumps({"source":"attached_photo","crop":[x,y,side,side]}),encoding="utf8")


def generate(sd, models, folder, subject, surface, edit=None):
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / "reference.png"
    prompt = subject + (", seamless repeating texture, full frame flat orthographic overhead scan, "
                        "even diffuse light, no perspective, no shadows, no highlights, no border, no text"
                        if surface else ", single complete object, three quarter view, readable materials, "
                        "centered, generous margins, soft neutral diffuse lighting, pure white background, no specular glare, no cast shadow, no text, no other objects")
    command = [str(sd), "--diffusion-model", str(models/"flux.gguf"), "--llm", str(models/"encoder.gguf"),
               "--vae", str(models/"fullvae.safetensors"), "--vae-format", "flux2", "--steps", "4",
               "--cfg-scale", "1", "--sampling-method", "euler", "--max-vram", "5", "--max-ram", "1.25",
               "--params-backend", "disk", "-W", "512", "-H", "512", "-s", "61", "-p", prompt, "-o", str(source)]
    if edit:
        command.extend(["-r",str(edit)])
    metrics = execute(command, folder)
    image = Image.open(source).convert("RGB")
    if surface:
        tile = Image.fromarray(periodic(np.asarray(image))).resize((512,512), Image.Resampling.LANCZOS)
        tile.save(folder/"T_Surface_BaseColor.png")
        a = np.asarray(tile, dtype=float)
        metrics["edge_mae"] = [round(float(np.abs(x[0]-x[-1]).mean()),2) for x in (a,a.transpose(1,0,2))]
    else:
        d = 255-np.asarray(image).min(2).astype(float)
        mask = Image.fromarray(np.uint8(np.clip((d-17)/15,0,1)*255))
        image.putalpha(mask)
        image.save(folder/"cut.png")
        if not mask.getbbox():
            raise ValueError("Empty foreground")
        crop = image.crop(mask.getbbox())
        canvas = Image.new("RGB", (round(1.2*max(crop.size)),)*2, "white")
        canvas.paste(crop, tuple((canvas.width-s)//2 for s in crop.size), crop)
        canvas.save(folder/"input.png")
    (folder/"flux.json").write_text(json.dumps(dict(prompt=prompt, **metrics)), encoding="utf8")
    print(metrics)


if __name__ == "__main__":
    import sys
    if sys.argv[1:2] == ["--mesh"]:
        metrics = execute([sys.executable, "-X", "faulthandler", str(Path(__file__).with_name("triposg_worker.py")),sys.argv[2]], Path.cwd())
        Path("mesh.json").write_text(json.dumps(metrics), encoding="utf8")
        sys.exit(0)
    if sys.argv[1:2] == ["--photo"]:
        photo(Path(sys.argv[2]),Path(sys.argv[3]))
        sys.exit(0)
    if sys.argv[1:2] == ["--prepare-photo"]:
        prepare_photo(Path(sys.argv[2]),Path(sys.argv[3]))
        sys.exit(0)
    if sys.argv[1:2] == ["--normalize-photo"]:
        normalize_photo(Path(sys.argv[2]),Path(sys.argv[3]))
        sys.exit(0)
    if sys.argv[1:2] == ["--texture-photo"]:
        texture_photo(Path(sys.argv[2]),Path(sys.argv[3]),int(sys.argv[4]) if len(sys.argv)>4 else 2048)
        sys.exit(0)
    parser = argparse.ArgumentParser()
    parser.add_argument("--edit",type=Path)
    for name in ("sd", "models", "folder"):
        parser.add_argument(name, type=Path)
    parser.add_argument("subject")
    parser.add_argument("--surface", action="store_true")
    args = parser.parse_args()
    generate(**vars(args))
