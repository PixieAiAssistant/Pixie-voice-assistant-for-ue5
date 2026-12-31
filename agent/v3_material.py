"""Independent PBR completion for a V3-colored mesh; preserve the Albedo map."""
from pathlib import Path
import sys
import gc
import time
import numpy as np
from PIL import Image
import trimesh
from scipy.ndimage import distance_transform_edt
from bake_static import load_static,raster,unit,corner_tangents,tangent_frame
from multiview import render,project,rtcore_scene,TriangleMesh
from v3_mesh import mesh_npz
from v3_common import atomic_json,guarded
from prepare_static import write_native_source
from view_pipeline import clean_view,material_prior


def render_views(folder):
    mesh=load_static(folder/"UV.glb")
    mesh.visual.material.baseColorTexture=Image.open(folder/"albedo/Atlas2K.png").convert("RGB")
    views=folder/"views"
    views.mkdir(exist_ok=True)
    render(mesh,views,768,textured=True)


def estimate(folder,root):
    """One deterministic Marigold vote per actual canonical view.
    Existing successful view checkpoints persist if the process is retried.
    """
    import torch
    from diffusers import MarigoldIntrinsicsPipeline
    from flux_worker import commit_free
    views=folder/"views"
    if len(list(views.glob("normal_*.png")))!=6:
        raise ValueError("Expected six canonical V3 views")
    inputs=[]
    for i in range(6):
        dst=views/f"iid_{i}"
        if (dst/"iid.json").is_file() and all((dst/f"T_Surface_{role}.png").is_file()
                                              for role in ("Roughness","Metallic")):
            continue
        normal=Image.open(views/f"normal_{i}.png")
        color=Image.open(views/f"color_{i}.png").convert("RGB")
        normals=np.asarray(normal)[:,:,:3].astype(float)/127.5-1
        light=np.maximum(0,normals@np.array([.35,.8,.42]))
        shaded=Image.fromarray(np.uint8(np.asarray(color)*np.sqrt(.56+.44*light[:,:,None])))
        bg=Image.new("RGB",color.size,"white")
        bg.paste(shaded,mask=normal.getchannel("A"))
        path=views/f"shaded_{i}.png";bg.save(path)
        inputs.append((path,dst))
    if not inputs:return
    del normal,color,normals,light,shaded,bg
    guarded(views,"iid",minimum_vram=5000,disable_math=False)
    # This is the verified lean UNet loader: file-backed weights, with only
    # one down/up/mid block resident on CUDA at a time. Never instantiate
    # a second full CPU-weight copy of the large network.
    from accelerate import init_empty_weights
    from diffusers import UNet2DConditionModel
    base=Path(root)/"marigold-iid-appearance-v1-1/unet"
    import json,mmap
    with init_empty_weights():
        unet=UNet2DConditionModel.from_config(json.loads((base/"config.json").read_text()))
    pipe=MarigoldIntrinsicsPipeline.from_pretrained(str(Path(root)/"marigold-iid-appearance-v1-1"),
        variant="fp16",unet=unet,torch_dtype=torch.float16,local_files_only=True,use_safetensors=True,
        low_cpu_mem_usage=True)
    with torch.inference_mode():
        ids=pipe.tokenizer("",padding="do_not_pad",max_length=pipe.tokenizer.model_max_length,
                          truncation=True,return_tensors="pt").input_ids
        pipe.empty_text_embedding=pipe.text_encoder.to("cuda")(ids.to("cuda"))[0]
    pipe.text_encoder=None
    gc.collect();torch.cuda.empty_cache()
    path=base/"diffusion_pytorch_model.fp16.safetensors"
    with path.open("rb") as f:
        header=json.loads(f.read(int.from_bytes(f.read(8),"little")))
        offset=f.tell()
    def load(mod,prefix):
        state={}
        with path.open("rb") as f,mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ) as buf:
            for name,t in mod.state_dict().items():
                entry=header[prefix+name]
                if entry["shape"]!=list(t.shape) or entry["dtype"]!="F16":
                    raise ValueError("Pinned Marigold weight shape or dtype mismatch")
                state[name]=torch.frombuffer(buf,dtype=torch.float16,count=t.numel(),
                    offset=offset+entry["data_offsets"][0]).reshape(t.shape).cuda()
        mod.load_state_dict(state,assign=True)
    def stream(mod,prefix):
        def pre(m,args):
            free=commit_free()
            if free is not None and free<1650:torch.cuda.empty_cache()
            load(m,prefix)
        def post(m,args,out):
            m.to_empty(device="meta")
            return None
        mod.register_forward_pre_hook(pre)
        mod.register_forward_hook(post)
    for name,m in unet.named_children():
        if isinstance(m,torch.nn.ModuleList):
            for i,b in enumerate(m):stream(b,f"{name}.{i}.")
        elif name=="mid_block":
            stream(m,name+".")
        else:
            load(m,name+".")
    pipe.vae.to("cuda")
    pipe.vae.enable_slicing()
    import os
    remaining=commit_free()
    if os.getenv("PIXIE_PRESSURE_RETRY")=="1" or (remaining is not None and remaining<3200):
        pipe.vae.enable_tiling()
    pipe.set_progress_bar_config(disable=True)
    for source,dst in inputs:
        dst.mkdir(exist_ok=True)
        # Reclaim only our own allocator's unused buffers; preserve all
        # completed view markers if the Windows commit reserve is unavailable.
        import psutil
        free=commit_free()
        if free is not None and free<1800:torch.cuda.empty_cache()
        for _ in range(60):
            free=commit_free()
            if (free is None or free>=1800) and psutil.virtual_memory().available>=1800*1048576:
                break
            time.sleep(1)
        else:
            print("System reserve: Marigold view memory unavailable",file=sys.stderr,flush=True)
            raise SystemExit(74)
        rgb=Image.open(source).convert("RGB")
        t=time.monotonic()
        with torch.inference_mode():
            maps=pipe(rgb,num_inference_steps=10,processing_resolution=768,ensemble_size=1,
                      generator=torch.Generator("cuda").manual_seed(61)).prediction
        if maps.shape!=(2,rgb.height,rgb.width,3) or not np.isfinite(maps).all():
            raise ValueError("Invalid Marigold output")
        values=np.uint8(np.clip(maps,0,1)*255+.5)
        for role,data in (("Roughness",values[1,:,:,0]),("Metallic",values[1,:,:,1])):
            tmp=dst/(f"T_Surface_{role}.tmp.png")
            Image.fromarray(data).save(tmp)
            tmp.replace(dst/f"T_Surface_{role}.png")
        atomic_json(dst/"iid.json",dict(seconds=time.monotonic()-t,peak_cuda_mib=torch.cuda.max_memory_allocated()//1048576))
        del rgb,maps,values,data
        if (commit_free() or 0)<2200:
            gc.collect();torch.cuda.empty_cache()


def normal_bake(mesh,high,size=2048):
    """Local fallback normals in the *final* Blender UV, not a second unwrap."""
    s=rtcore_scene.EmbreeScene()
    g=TriangleMesh(s,high.vertices.astype("f"), high.faces.astype("i"))
    tangents=corner_tangents(mesh)
    hi_normals=high.vertex_normals.astype("f")
    offset=float(max(mesh.extents))*.006
    # Inward and outward nearest-hit rays preserve smooth surfaces and
    # fine curvature without adding the lighting response to the color.
    out=np.zeros((size,size,3),np.uint8)
    cover=np.zeros((size,size),bool)
    total=miss=0
    for ids,w,x,y in raster(mesh.visual.uv,mesh.faces,size):
        if not len(ids):continue
        pos=np.einsum("ni,nij->nj",w,mesh.vertices[mesh.faces[ids]])
        n=unit(np.einsum("ni,nij->nj",w,mesh.vertex_normals[mesh.faces[ids]]))
        pts=pos.astype("f")
        hits=s.run(pts,-n.astype("f"),output=1)
        other=s.run(pts,n.astype("f"),output=1)
        swap=(other["primID"]>=0)&((hits["primID"]<0)|(other["tfar"]<hits["tfar"]))
        for key in ("primID","tfar","u","v"):
            hits[key][swap]=other[key][swap]
        valid=(hits["primID"]>=0)&(hits["tfar"]<=offset)
        u,v=hits["u"][valid],hits["v"][valid]
        hn=n.copy()
        hn[valid]=unit(np.einsum("ni,nij->nj",np.column_stack([1-u-v,u,v]),
                      hi_normals[high.faces[hits["primID"][valid]]]))
        valid&=(hn*n).sum(1)>.25
        hn[~valid]=n[~valid]
        ts=tangent_frame(tangents,ids,w,n)
        out[y,x]=np.uint8(np.clip((ts@hn[:,:,None])[:,:,0]*.5+.5,0,1)*255+.5)
        cover[y,x]=True
        total+=len(ids);miss+=int((~valid).sum())
    if not cover.any() or miss>max(16,.25*total):
        raise ValueError(f"Local normal bake coverage insufficient ({miss}/{total} misses)")
    pad=tuple(distance_transform_edt(~cover,return_indices=True,return_distances=False))
    return Image.fromarray(out[pad]),dict(rays=total,misses=miss)


def package(folder,policy):
    mesh=load_static(folder/"UV.glb")
    atlas=Image.open(folder/"albedo/Atlas2K.png").convert("RGB")
    views=folder/"views"
    images=[]
    for i in range(6):
        color=np.asarray(Image.open(views/f"color_{i}.png").convert("RGB"))
        def read(role):
            return np.asarray(Image.open(views/f"iid_{i}/T_Surface_{role}.png").convert("L"))
        rough=read("Roughness")
        metal=read("Metallic")
        if policy=="bare":
            metal=np.full_like(metal,255)
        elif policy=="dielectric":
            metal=np.zeros_like(metal)
        else:
            metal=np.uint8(np.clip((metal.astype(float)-105)/90,0,1)*255)
        images.append(np.dstack([clean_view(color),rough,metal]))
    data,fraction=project(mesh,views,np.asarray(images))
    data[:,:,:3]=np.asarray(atlas)
    data=material_prior(data,policy)
    packed=np.full((2048,2048,3),255,dtype="uint8")
    packed[:,:,1:]=data[:,:,3:]
    # A portable GLB must still contain valid normals for non-UE export or
    # native bake pressure fallback. UE receives the same aligned high source.
    high=mesh_npz(folder/"high.npz")
    normal,stats=normal_bake(mesh,high)
    atlas.save(folder/"Atlas_BaseColor.png")
    normal.save(folder/"Atlas_NormalGL.png")
    Image.fromarray(packed[:,:,1]).save(folder/"Roughness.png")
    Image.fromarray(packed[:,:,2]).save(folder/"Metallic.png")
    mesh.visual.material=trimesh.visual.material.PBRMaterial(baseColorTexture=atlas,
        normalTexture=normal,metallicFactor=1.,roughnessFactor=1.,
        metallicRoughnessTexture=Image.fromarray(packed))
    tmp=folder/"Static.tmp.glb"
    mesh.export(tmp)
    check=load_static(tmp)
    if (check.visual.material.metallicRoughnessTexture is None
            or check.visual.material.normalTexture is None
            or not np.array_equal(check.vertices,mesh.vertices)
            or not np.array_equal(check.faces,mesh.faces)
            or not np.allclose(check.visual.uv,mesh.visual.uv,atol=1e-6)):
        raise ValueError("V3 final GLB validation failed")
    tmp.replace(folder/"Static.glb")
    source=folder/"Static.tmp.pxh"
    native=write_native_source(high,source)
    if native:
        source.replace(folder/"Static.pxh")
    atomic_json(folder/"pbr.json",dict(visible_fraction=fraction,material_policy=policy,
                   normal_bake=stats,native_source=native,faces=len(check.faces),
                   bytes=(folder/"Static.glb").stat().st_size))


if __name__=="__main__":
    action,base,*args=sys.argv[1:]
    folder=Path(base)
    if action=="render":render_views(folder)
    elif action=="estimate":estimate(folder,args[0])
    elif action=="package":package(folder,args[0])
    else:raise ValueError("Unknown V3 PBR stage")
