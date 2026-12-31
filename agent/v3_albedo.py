"""Direct3D-V3 2K atlas, original FLUX image, with bounded local GPU work."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import gc
import importlib
import json
import mmap
import inspect
import textwrap
import ctypes as c
import hashlib
from v3_common import guarded,enable_runtime,patch_encoder,atomic_torch,atomic_json,progress

COVER_HASH="94038b221fb7095349086e658157145c042edaa6e64dec75b28219c385de023a"
COVER_PATH=Path(__file__).resolve().parent/"third_party/v3_cover/cover.dll"


def _replace_method(module,method,changes):
    # These are narrowly scoped optimizations of a pinned source revision. A
    # future upstream change must fail closed instead of silently skipping one.
    src=textwrap.dedent(inspect.getsource(method))
    for old,new in changes:
        if old not in src:
            raise ValueError(f"Incompatible V3 code: {method.__name__}")
        src=src.replace(old,new)
    scope={}
    exec(src,module.__dict__,scope)
    return scope[method.__name__]


def _patch_attention(torch):
    from direct3d.models import sparse_atten,sparse_dit
    def limited(self,x,index,window_size,window_cache):
        n,h=len(x),self.num_heads
        out=x.new_empty((n,h,self.head_dim))
        for half in range(2):
            hs=slice(half*h//2,(half+1)*h//2)
            qkv=x.new_empty((n,3,h//2,self.head_dim))
            for start in range(0,n,2048):
                sl=slice(start,start+2048)
                a=x[sl]
                q,k=self.rope(self.to_q(a).reshape(len(a),h,-1)[:,hs],
                              self.to_k(a).reshape(len(a),h,-1)[:,hs],index[sl,1:])
                qkv[sl,0]=self.q_norm(q)
                qkv[sl,1]=self.k_norm(k)
                qkv[sl,2]=self.to_v(a).reshape(len(a),h,-1)[:,hs]
            for start in range(0,h//2,2):
                sl=slice(start,start+2)
                out[:,half*h//2+start:half*h//2+start+2]=sparse_atten.sparse_windowed_scaled_dot_product_self_attention(
                    qkv[:,:,sl],window_size,window_cache[half])
            del qkv
        return self.out_proj(out.reshape(n,-1))
    sparse_atten.Attention.forward=limited
    # Recompute intervening skips instead of retaining all eleven full grids.
    sparse_dit.SparseDiT.forward=_replace_method(sparse_dit,sparse_dit.SparseDiT.forward,[
        ("skip_value_list = []","""skip_value_list = {0:s}
    def recover(k):
        start=k//4*4
        z=skip_value_list[start]
        for j in range(start,k):
            z=self.blocks[j](z,c,block_context,index,layout,skip_value=None,window_size=self.window_size,window_cache=(window0,window1))
        if k==start: del skip_value_list[start]
        return z"""),
        ("skip_value_list.pop()","recover(self.depth-layer+1)"),
        ("skip_value_list.append(s)","if (layer+1)%4==0: skip_value_list[layer+1]=s"),
        ("x = x.reshape(-1, self.patch_size","skip_value_list.clear()\n    x = x.reshape(-1, self.patch_size")])
    import direct3d.schedulers.x0_prediction_sampler as sched
    # The pinned pipeline imported sample_x0 already. Update both references.
    fn=_replace_method(sched,sched.sample_x0,[
        ("return x if missing is None else x.float()","return x"),
        ("return x_uncond + guidance_scale * (x_cond - x_uncond)",
         "return x_uncond.float() + guidance_scale * (x_cond.float() - x_uncond.float())"),
        ("return x_cond\n","return x_cond.float()\n"),
        ("latents = output * t_next + (1 - t_next) * noise",
         "latents = output.mul_(t_next).add_(noise.mul_(1-t_next))\n            del noise")])
    sched.sample_x0=fn
    import direct3d.pipeline as pipeline
    pipeline.sample_x0=fn


def _patch_weights(torch,np,folder):
    """Use read-only file-backed weight pages; move a single block to GPU."""
    import direct3d.models.checkpoint as ck
    from flux_worker import commit_free
    checked_open=ck.safe_open
    class Reader:
        def __init__(self,path,**options):
            with checked_open(path,**options) as a:
                self.names,self.meta=a.keys(),a.metadata()
            with open(path,"rb") as f:
                self.header=json.loads(f.read(int.from_bytes(f.read(8),"little")))
                self.offset=f.tell()
                self.buf=mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ)
        def keys(self): return self.names
        def metadata(self): return self.meta
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def get_tensor(self,k):
            item=self.header[k]
            dtype={"F32":torch.float32,"I8":torch.int8}[item["dtype"]]
            return torch.frombuffer(self.buf,dtype=dtype,offset=self.offset+item["data_offsets"][0],
                      count=int(np.prod(item["shape"]))).reshape(item["shape"])
    ck.safe_open=Reader

    def trace(*_):
        remaining=commit_free()
        if remaining is not None and remaining<1850:
            torch.cuda.empty_cache()

    def transient(block):
        original=block.forward
        cpu=block.state_dict()
        def invoke(*args,**kwargs):
            trace()
            block.cuda()
            try:return original(*args,**kwargs)
            finally:block.load_state_dict(cpu,assign=True)
        block.forward=invoke

    def lean(pipe,cfg,stage=None):
        from direct3d.models.checkpoint import load_denoiser
        from direct3d.pipeline import TEXTURE
        model=load_denoiser(pipe._weights[TEXTURE if stage is None else stage],cfg["denoiser"],
                            torch.bfloat16,device="cpu")
        for name,mod in model.named_children():
            if name=="blocks":
                for block in mod: transient(block)
            else:mod.cuda()
        for block in model.blocks:block.register_forward_pre_hook(trace)
        model.decoder.register_forward_pre_hook(trace)
        return model
    return lean


def _patch_surface(torch,np):
    from direct3d.texture import surface as surf
    if hashlib.sha256(COVER_PATH.read_bytes()).hexdigest()!=COVER_HASH:
        raise ValueError("V3 CPU voxelizer digest mismatch")
    fn=c.CDLL(str(COVER_PATH)).cpu_pairs
    fn.restype=None
    fn.argtypes=[c.c_int,c.c_void_p,c.c_int,c.c_void_p,c.c_void_p,c.c_void_p]
    def pairs(surface):
        tri=surface.tri.contiguous().cpu().numpy()
        n=len(tri)
        if tri.shape!=(n,3,3) or tri.dtype!=np.float32 or not np.isfinite(tri).all():
            raise ValueError("Invalid V3 triangles")
        counts=np.zeros(n,np.int64)
        fn(n,tri.ctypes.data,surface.resolution,counts.ctypes.data,None,None)
        total=int(counts.sum())
        if not 0<total<25000000:
            raise ValueError("Texture voxel candidate budget exceeded")
        off=counts.cumsum()-counts
        out=np.empty(total,np.int64)
        fn(n,tri.ctypes.data,surface.resolution,counts.ctypes.data,off.ctypes.data,out.ctypes.data)
        out.sort()
        return surf._candidate_chunks(torch.from_numpy(out).cuda(),31,2**17)
    surf._surface_candidates=pairs
    return surf


def run(root,folder):
    folder=Path(folder)
    root=enable_runtime(root)
    g=guarded(folder,"v3-albedo")
    import numpy as np
    import torch
    import v3_attention
    sys.modules["flash_attn"]=v3_attention
    from direct3d.pipeline import Direct3DV3Pipeline,TEXTURE,prepare_texture_image,sample_albedo
    from bake_static import load_static,raster
    from PIL import Image
    patch_encoder()
    _patch_attention(torch)
    lean=_patch_weights(torch,np,folder)
    surf=_patch_surface(torch,np)
    d=folder/"albedo"
    d.mkdir(exist_ok=True)
    tex=root/"albedo-research/texture_transformers_1024"
    cfg=json.loads((tex/"config.json").read_text())
    # The managed installer independently checks the hash; this also rejects
    # the incompatible weights from another texture-model version.
    if (tex/"model.safetensors").stat().st_size!=1771764932 or cfg["sampling"]["steps"]!=15:
        raise ValueError("Wrong pinned Albedo model")
    mesh=load_static(folder/"UV.glb")
    rotation=np.load(folder/"rotation.npy",allow_pickle=False)
    if rotation.shape!=(3,3) or not np.allclose(rotation@rotation.T,np.eye(3),atol=1e-5):
        raise ValueError("Invalid reference orientation")
    mesh.vertices=(mesh.vertices-mesh.bounds.mean(0))@rotation.T
    with torch.inference_mode():
        if not (d/"rgb.pt").is_file():
            pipe=Direct3DV3Pipeline.from_pretrained(str(root/"model"),image_encoder=str(root/"encoder"),
                torch_dtype=torch.bfloat16,local_files_only=True,stages=(512,),offload="disk").to("cuda")
            pipe._configs[TEXTURE]=cfg
            pipe._weights[TEXTURE]=tex/"model.safetensors"
            if not (d/"ctx.pt").is_file():
                pixels=prepare_texture_image(folder/"cut.png",1024)
                context=pipe._encode_images([pixels],[TEXTURE])[TEXTURE][0]
                atomic_torch(d/"ctx.pt",context.cpu())
                del context,pixels
        gc.collect()
        torch.cuda.empty_cache()
        surface=surf.Surface(mesh,torch.device("cuda"),resolution=1024)
        if not (d/"rgb.pt").is_file():
            ctx=torch.load(d/"ctx.pt",weights_only=True,map_location="cuda")
            coords=surface.coords.int()
            del surface
            torch.cuda.empty_cache()
            model=lean(pipe,cfg)
            torch.cuda.empty_cache()
            def report(res,completed,total):
                # Stop the previous iteration's cache from competing for RAM.
                torch.cuda.empty_cache()
                progress(folder,"v3-albedo",completed,total)
                print(res,completed,total,g.read()[2]-g.base,flush=True)
            with torch.autocast("cuda",dtype=torch.bfloat16,cache_enabled=False):
                colors=sample_albedo(model,coords,ctx,torch.Generator(device="cuda").manual_seed(2026),
                       resolution=1024,patch_size=8,on_sampling_step=report,**cfg["sampling"])
            atomic_torch(d/"rgb.pt",colors.cpu())
            del model,ctx,pipe
            gc.collect();torch.cuda.empty_cache()
            surface=surf.Surface(mesh,torch.device("cuda"),resolution=1024)
            if not torch.equal(coords,surface.coords.int()):
                raise ValueError("Non-deterministic V3 surface coordinates")
            del coords
        else:
            colors=torch.load(d/"rgb.pt",weights_only=True,map_location="cuda")
        if colors.shape!=(len(surface.coords),3):
            raise ValueError("Cached V3 color does not match mesh")
        n=2048
        out=np.zeros((n,n,3),np.uint8)
        valid=np.zeros((n,n),bool)
        covered=total=miss=0
        for ids,w,x,y in raster(mesh.visual.uv,mesh.faces,n):
            for i in range(0,len(ids),16384):
                sl=slice(i,i+16384)
                rgb,hit=surface.interpolate(colors,torch.as_tensor(ids[sl],device="cuda"),
                          torch.as_tensor(w[sl],dtype=torch.float32,device="cuda"))
                good=hit.cpu().numpy()
                total+=len(good);miss+=int((~good).sum())
                out[y[sl],x[sl]]=rgb.clamp(0,1).mul(255).round().byte().cpu().numpy()
                valid[y[sl],x[sl]]=good
        covered=int(valid.sum())
        if covered==0 or miss>max(16,.01*total):
            raise ValueError("Insufficient V3 texture bake coverage")
        from scipy.ndimage import distance_transform_edt
        pad=tuple(distance_transform_edt(~valid,return_distances=False,return_indices=True))
        tmp=d/"Atlas2K.tmp.png"
        Image.fromarray(out[pad]).save(tmp)
        tmp.replace(d/"Atlas2K.png")
        atomic_json(d/"bake.json",dict(coverage=covered,misses=miss,total=total))
        print("V3 atlas",covered,miss,flush=True)


if __name__=="__main__":
    run(Path(sys.argv[1]),Path(sys.argv[2]))
