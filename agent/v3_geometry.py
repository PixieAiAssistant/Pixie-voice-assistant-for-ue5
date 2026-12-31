"""Isolated Direct3D-V3 geometric refinement of a cleaned, aligned TripoSG mesh."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from v3_common import guarded, enable_runtime, patch_encoder, atomic_torch, progress


def refine(root, folder):
    root=enable_runtime(root)
    folder=Path(folder)
    g=guarded(folder,"v3-geometry")
    import gc,os
    import torch
    import v3_attention
    sys.modules["flash_attn"]=v3_attention
    import trimesh
    from PIL import Image
    from direct3d.pipeline import Direct3DV3Pipeline
    from direct3d.models import sparse_atten
    import flash_attn
    patch_encoder()
    # The 1024 grid retains much larger activations. Reuse the proven Albedo
    # file-backed weight loader and exact skip recomputation, retaining original
    # 15 steps, seed, resolution and checkpoint for the completed 512 stage.
    import numpy as np
    from v3_albedo import _patch_attention, _patch_weights, _replace_method
    import direct3d.pipeline as pipeline_module
    original_attention=sparse_atten.Attention.forward
    _patch_attention(torch)
    sparse_atten.Attention.forward=original_attention
    lean=_patch_weights(torch,np,folder)
    original_denoiser=Direct3DV3Pipeline._denoiser
    def denoiser(self,res):
        if res==1024 or os.getenv("PIXIE_WORKER_PROFILE")=="eco":
            return lean(self,self._configs[res],stage=res)
        return original_denoiser(self,res)
    Direct3DV3Pipeline._denoiser=denoiser
    # Discard autocast's cached converted weights across temporary block loads.
    Direct3DV3Pipeline._generate_stage=_replace_method(pipeline_module,
        Direct3DV3Pipeline._generate_stage,[("with torch.autocast(\"cuda\", dtype=self.dtype):",
        "with torch.autocast(\"cuda\", dtype=self.dtype, cache_enabled=False):")])

    # Native stage checkpoints are completed atomically; an interrupted second
    # diffusion stage can reuse the first without generating TripoSG again.
    real=Direct3DV3Pipeline._generate_stage
    def stage(self,coords,conditioning,res,sampling,generator,threshold,on_sampling_step):
        cache=folder/f"SG{res}.pt"
        if cache.is_file():
            a,b,state=torch.load(cache,map_location="cpu",weights_only=True)
            if (a.ndim!=2 or a.shape[-1]!=3 or b.ndim!=2 or b.shape[-1]!=3
                    or not a.numel() or not b.numel()):
                raise ValueError("Invalid cached V3 geometry stage")
            generator.set_state(state)
            return a.cuda(),b.cuda()
        torch.cuda.empty_cache()
        a,b=real(self,coords,conditioning,res,sampling,generator,threshold,on_sampling_step)
        atomic_torch(cache,(a.cpu(),b.cpu(),generator.get_state()))
        return a,b
    Direct3DV3Pipeline._generate_stage=stage

    # Equivalent grouped-window attention, used only when large sparse grids
    # would otherwise require a large simultaneous QKV allocation.
    plain=sparse_atten.Attention.forward
    def window(self,x,index,window_size,window_cache):
        if len(x)<40000:
            return plain(self,x,index,window_size,window_cache)
        h=self.num_heads//2
        result=x.new_empty((len(x),self.num_heads,self.head_dim))
        for part,(order,inverse,sizes) in enumerate(window_cache):
            start=i=0
            while i<len(sizes):
                end=i+1
                total=sizes[i]
                while end<len(sizes) and total+sizes[end]<=4096:
                    total+=sizes[end];end+=1
                ix=order[start:start+total]
                a=x[ix]
                def heads(fn):
                    return fn(a).view(total,self.num_heads,-1)[:,part*h:(part+1)*h]
                q,k=self.rope(heads(self.to_q),heads(self.to_k),index[ix,1:])
                vals=torch.stack([self.q_norm(q),self.k_norm(k),heads(self.to_v)],1)
                cu=torch.tensor([0]+sizes[i:end],device=x.device,dtype=torch.int32).cumsum(0,dtype=torch.int32)
                out=flash_attn.flash_attn_varlen_qkvpacked_func(vals,cu,max(sizes[i:end]))
                result[ix,part*h:(part+1)*h]=out.to(result.dtype)
                start+=total;i=end
        return self.out_proj(result.reshape(len(x),-1))
    sparse_atten.Attention.forward=window
    pipe=Direct3DV3Pipeline.from_pretrained(str(root/"model"),image_encoder=str(root/"encoder"),
        torch_dtype=torch.bfloat16,local_files_only=True,stages=(512,1024),offload="disk").to("cuda")
    image=Image.open(folder/"cut.png").convert("RGBA")
    if image.getextrema()[3][0]!=0:
        raise ValueError("V3 requires a transparent cutout")
    def report(res,completed,total):
        torch.cuda.empty_cache()
        progress(folder,"v3-geometry",completed+(15 if res==1024 else 0),30)
        print(res,completed,total,round(g.read()[2]-g.base),flush=True)
    mesh=pipe(image,folder/"raw-clean.glb",background_removed=True,resolution=1024,seed=61,
              target_faces=None,on_sampling_step=report)
    if not isinstance(mesh,trimesh.Trimesh) or not len(mesh.faces):
        raise ValueError("Empty V3 refined mesh")
    tmp=folder/"master.tmp.glb"
    mesh.export(tmp)
    tmp.replace(folder/"master.glb")
    print("V3 geometry",len(mesh.faces),mesh.bounds,flush=True)


if __name__=="__main__":
    refine(Path(sys.argv[1]),Path(sys.argv[2]))
