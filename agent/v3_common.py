"""Shared guards and atomic checkpoints for the local V3 workers."""
import atexit
import ctypes
import json
import os
from pathlib import Path
import struct
import sys
import threading
import time

# The isolated Windows Python distribution may omit the script directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")


def atomic_json(path, value):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value), encoding="utf8")
    tmp.replace(path)


def atomic_torch(path, value):
    import torch
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    torch.save(value, tmp)
    tmp.replace(path)


def progress(folder, stage, completed, total):
    path = Path(folder) / (stage + ".progress")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(f"{int(completed)}/{int(total)}", encoding="ascii")
    tmp.replace(path)


def enable_runtime(root):
    root = Path(root).resolve()
    # Accept only explicitly provisioned V3 directories, never a job's module path.
    candidates = [root / "code", root / "direct3d-src"]
    candidates += sorted(root.glob("ComfyUI-Direct3D-V3-*"))
    for candidate in candidates:
        if (candidate / "direct3d" / "pipeline.py").is_file():
            sys.path.insert(0, str(candidate))
            break
    if (root / "libs").is_dir():
        sys.path.append(str(root / "libs"))
    sys.path.append(str(root))
    return root


def guarded(folder, stage, minimum_vram=6300, disable_math=True):
    """The existing process/board guard remains active throughout model work.

    On Windows, reclaim only this process's pageable working set when physical
    RAM is under pressure; never touch other processes or the system pagefile.
    Commit and VRAM reserves still apply even if trimming succeeds.
    """
    import psutil
    from flux_worker import Budget, commit_free
    folder = Path(folder)
    g = Budget()
    available = psutil.virtual_memory().available // 1048576
    commit = commit_free()
    if g.free < minimum_vram or available < 2500 or (commit is not None and commit < 3500):
        print(f"System reserve: available {available}, commit {commit}, GPU free {g.free} MiB",
              file=sys.stderr, flush=True)
        raise SystemExit(74)
    proc = psutil.Process()
    stop = threading.Event()
    low = [g.free, available]

    def monitor():
        while not stop.wait(.05):
            try:
                g.sample(proc)
                low[0] = min(low[0], g.read()[1])
                low[1] = min(low[1], psutil.virtual_memory().available // 1048576)
            except BaseException:
                atomic_json(folder / (stage + ".pressure.json"), g.report())
                os._exit(74)

    threading.Thread(target=monitor, daemon=True).start()
    import torch
    torch.cuda.set_per_process_memory_fraction(min(6750, g.limit-384)/g.total)
    if disable_math:
        torch.backends.cuda.enable_math_sdp(False)

    def done():
        stop.set()
        report = dict(**g.report(), allocated=torch.cuda.max_memory_allocated()//1048576,
                      reserved=torch.cuda.max_memory_reserved()//1048576, min_free=low)
        atomic_json(folder / (stage + ".memory.json"), report)
        print(report, flush=True)
    atexit.register(done)
    return g


def patch_encoder():
    """Stream signed/pinned DINO weights instead of allocating a CPU copy."""
    import torch
    from transformers import DINOv3ViTModel, DINOv3ViTConfig
    from accelerate import init_empty_weights
    from direct3d.models import sparse_atten

    def stream(path, **kw):
        cfg = DINOv3ViTConfig.from_pretrained(path, local_files_only=True)
        with init_empty_weights():
            model = DINOv3ViTModel(cfg)
        state = {}
        with (Path(path)/"model.safetensors").open("rb") as f:
            length = struct.unpack("<Q", f.read(8))[0]
            meta = json.loads(f.read(length))
            base = f.tell()
            for k, item in meta.items():
                if k == "__metadata__":
                    continue
                start, end = item["data_offsets"]
                f.seek(base+start)
                dtype = {"F32":torch.float32, "F16":torch.float16, "BF16":torch.bfloat16}[item["dtype"]]
                buf = bytearray(end-start)
                if f.readinto(buf) != len(buf):
                    raise EOFError(k)
                state[k] = torch.frombuffer(buf,dtype=dtype).reshape(item["shape"]).to(
                    device="cuda", dtype=kw["dtype"])
        model.load_state_dict(state, strict=True, assign=True)
        return model.eval()
    DINOv3ViTModel.from_pretrained = staticmethod(stream)
    sparse_atten.chunked.__kwdefaults__["chunk"] = 2048
