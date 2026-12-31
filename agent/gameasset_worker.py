"""Standalone GameAsset-Tex-4B inference with upstream MIT UltraTex backbone."""
import gc
import os
import json
import math
from pathlib import Path
import sys
import time

import numpy as np
from PIL import Image
from safetensors import safe_open
from safetensors.torch import load_file, save_file
import torch
torch.set_num_threads(1)
import torch.nn.functional as F

DT = torch.bfloat16
MODEL = "GameAsset-Tex-4B"
CODE = "UltraTex-a726678f3f3631fe2c5e3d1fb4597114784c7a8b"


class Packed(torch.nn.Module):
    def __init__(self,w,scale,source=None,shape=None):
        super().__init__()
        self.register_buffer("weight",w)
        self.register_buffer("scale",scale)
        self.source=source
        self.shape=shape

    def unpack(self,device,dtype,rows=slice(None)):
        if self.source is None:
            raw=self.weight[rows].to(device)
        else:
            import mmap
            # One mapping per synchronous transfer. Do not retain previously read blocks.
            with mmap.mmap(self.source.fileno(),0,access=mmap.ACCESS_WRITE) as view:
                cpu=torch.frombuffer(view,dtype=torch.uint8).reshape(self.shape)
                try:
                    raw=cpu[rows].to(device,copy=True,non_blocking=False).view(torch.float8_e4m3fn)
                finally:
                    del cpu
        return raw.to(dtype).mul_(self.scale[rows])

    def forward(self,x):
        return F.linear(x,self.unpack(x.device,x.dtype))


def bounded(dit):
    """Chunk projections and MLPs. Each attention head still attends to all views.
    Only the pinned inference backbone with no KV reference cache is supported.
    """
    from ultratex.backbones.flux2.model import apply_rope
    import types
    def attention(qkv):
        q,k,v=qkv
        out=q
        for start in range(0,q.shape[1],4):
            h=slice(start,start+4)
            out[:,h].copy_(F.scaled_dot_product_attention(q[:,h],k[:,h],v[:,h]))
        return out.transpose(1,2).flatten(2)
    def forward(self,x,pe,mod,num_txt_tokens,num_ref_tokens):
        assert num_ref_tokens==0
        length=x.shape[1]
        h=self.hidden_size
        def weight(i):
            return self.linear1.unpack("cuda",DT,i)
        def norm(i):
            return self.pre_norm(x[:,i])*(1+mod[1])+mod[0]
        qkv=x.new_empty((3,1,self.num_heads,length,h//self.num_heads))
        w=weight(slice(0,3*h))
        step=512 if torch.cuda.mem_get_info()[0]<3500*1048576 else 1024
        chunks=[slice(i,i+step) for i in range(0,length,step)]
        for i in chunks:
            raw=F.linear(norm(i),w).view(1,-1,3,self.num_heads,h//self.num_heads)
            q,k,v=raw.permute(2,0,3,1,4)
            q,k=self.norm(q,k,v)
            q,k=apply_rope(q,k,pe[:,:,i])
            qkv[0,:,:,i]=q
            qkv[1,:,:,i]=k
            qkv[2,:,:,i]=v
        del w
        att=attention(qkv)
        del qkv
        w=weight(slice(3*h,None))
        w2=self.linear2.unpack("cuda",DT)
        out=torch.empty_like(x)
        for i in chunks:
            out[:,i]=x[:,i]+mod[2]*F.linear(torch.cat([att[:,i],self.mlp_act(F.linear(norm(i),w))],2),w2)
        return out,{}
    for block in dit.single_blocks:
        block.forward_kv_extract=types.MethodType(forward,block)
    def double(self,img,txt,pe,pe_ctx,mod_img,mod_txt,num_ref_tokens):
        assert num_ref_tokens==0
        nt=txt.shape[1]
        qkv=img.new_empty((3,1,self.num_heads,nt+img.shape[1],img.shape[-1]//self.num_heads))
        for off,inp,pos,m,layer,norm1 in [(0,txt,pe_ctx,mod_txt,self.txt_attn,self.txt_norm1),(nt,img,pe,mod_img,self.img_attn,self.img_norm1)]:
            for a in range(0,inp.shape[1],1024):
                i=slice(a,a+1024)
                j=slice(a+off,min(a+1024,inp.shape[1])+off)
                raw=layer.qkv(norm1(inp[:,i])*(1+m[0][1])+m[0][0])
                q,k,v=raw.view(1,-1,3,self.num_heads,128).permute(2,0,3,1,4)
                q,k=layer.norm(q,k,v)
                q,k=apply_rope(q,k,pos[:,:,i])
                qkv[0,:,:,j]=q
                qkv[1,:,:,j]=k
                qkv[2,:,:,j]=v
        att=attention(qkv)
        del qkv
        mods=(mod_img[0][2],*mod_img[1],mod_txt[0][2],*mod_txt[1])
        for a in range(0,img.shape[1],2048):
            i=slice(a,a+2048)
            im,tx=self._apply_residuals(img[:,i],txt,att[:,nt:][:,i],att[:,:nt],mods)
            img[:,i]=im
        return img,tx,{}
    for block in dit.double_blocks:
        block.forward_kv_extract=types.MethodType(double,block)
    return dit

class TensorReader:
    """Read one CPU tensor at a time without retaining file-backed storages."""
    def __init__(self,path):
        self.path=path

    def __enter__(self):
        self.stream=self.path.open("rb")
        size=int.from_bytes(self.stream.read(8),"little")
        if size>100_000_000:
            self.stream.close()
            raise ValueError("Invalid safetensors header")
        self.header=json.loads(self.stream.read(size))
        self.offset=self.stream.tell()
        return self

    def __exit__(self,*args):
        self.stream.close()

    def get_tensor(self,name,rows=None):
        item=self.header[name]
        start,end=item["data_offsets"]
        shape=item["shape"]
        if rows is not None:
            stride=(end-start)//shape[0]
            start,end=start+rows.start*stride,start+rows.stop*stride
            shape=[rows.stop-rows.start,*shape[1:]]
        self.stream.seek(self.offset+start)
        data=bytearray(end-start)
        if self.stream.readinto(data)!=len(data):
            raise EOFError(name)
        dtype={"BF16":torch.bfloat16,"F16":torch.float16,"F32":torch.float32}[item["dtype"]]
        return torch.frombuffer(data,dtype=dtype).reshape(shape)


def phase(folder, name, extra=0):
    """Check actual headroom after imports and before allocating the next buffers."""
    import psutil
    from flux_worker import commit_free
    proc=psutil.Process()
    for attempt in range(21):
        commit=commit_free()
        ram=psutil.virtual_memory().available//1048576
        if attempt in (0,20):
            with (folder/"gameasset_phases.jsonl").open("a") as log:
                log.write(json.dumps(dict(phase=name,ts=time.time(),commit=commit,ram=ram,
                    private=getattr(proc.memory_info(),"private",0)//1048576,
                    reserved=torch.cuda.memory_reserved()//1048576))+"\n")
        if (commit is None or commit>=768+extra) and ram>=1300+extra:
            return
        if not attempt:
            gc.collect()
            torch.cuda.empty_cache()
        time.sleep(.25)
    print(f"System reserve: {name} available {ram}, commit remaining {commit} MiB, extra {extra}",file=sys.stderr,flush=True)
    raise SystemExit(74)


def reclaim():
    from flux_worker import commit_free
    free=commit_free()
    if free is None or free>=1800:
        return
    gc.collect()
    torch.cuda.empty_cache()
    for _ in range(12):
        if (commit_free() or 0)>=1024:
            break
        time.sleep(.1)


def transformer(root):
    packed={}
    from ultratex.backbones.flux2.model import Flux2, Klein4BParams
    with torch.device("meta"):
        dit = Flux2(Klein4BParams())
    cfg = json.loads((root/MODEL/"peft/adapter_config.json").read_text())
    scale = cfg["lora_alpha"]/cfg["r"]
    state = {}
    path = root/"FLUX.2-klein-base-4B/flux-2-klein-base-4b.safetensors"
    adapter_path = root/MODEL/"peft/adapter_model.safetensors"
    with safe_open(adapter_path,framework="pt",device="cpu") as adapter:
        keys = set(adapter.keys())
    # Release mapped CPU pages between groups on memory-constrained Windows hosts.
    tensors = list(dit.state_dict().items())
    import psutil
    group=2 if psutil.virtual_memory().available < 6*1024**3 else 12
    from flux_worker import commit_free
    import tempfile,mmap,shutil
    commit=commit_free()
    stream=os.getenv("PIXIE_PRESSURE_RETRY")=="1" or (commit is not None and commit<9000) or torch.cuda.mem_get_info()[0]<8000*1048576
    if stream and shutil.disk_usage(Path.cwd()).free<4*1024**3:
        raise ValueError("Need 4 GiB scratch space for streamed transformer weights")
    for start in range(0,len(tensors),group):
        with TensorReader(path) as base, TensorReader(adapter_path) as adapter:
            for name,expected in tensors[start:start+group]:
                prefix = "base_model.model."+name.removesuffix(".weight")
                a,b = prefix+".lora_A.default.weight",prefix+".lora_B.default.weight"
                if list(expected.shape)!=base.header[name]["shape"]:
                    raise ValueError("Klein Base shape mismatch")
                if stream and len(expected.shape)==2 and expected.numel()>1000000 and os.getenv("PIXIE_PRESSURE_RETRY")=="1":
                    # Independent output rows: keep only a stripe of BF16 weights and LoRA on device.
                    scratch=tempfile.TemporaryFile(dir=Path.cwd())
                    try:
                        scratch.truncate(expected.numel())
                        scales=torch.empty((expected.shape[0],1),device="cuda",dtype=DT)
                        left=adapter.get_tensor(a).to("cuda",DT) if a in keys else None
                        for row in range(0,expected.shape[0],512):
                            stripe=slice(row,min(row+512,expected.shape[0]))
                            value=base.get_tensor(name,stripe).to("cuda",DT)
                            if left is not None:
                                value.addmm_(adapter.get_tensor(b,stripe).to("cuda",DT),left,alpha=scale)
                            scales[stripe]=value.abs().amax(1,keepdim=True).clamp_min_(1e-8).div_(440)
                            packed_row=value.div_(scales[stripe]).to(torch.float8_e4m3fn).view(torch.uint8)
                            scratch.write(memoryview(packed_row.contiguous().cpu().numpy()).cast("B"))
                        scratch.flush()
                        os.fsync(scratch.fileno())
                    except BaseException:
                        scratch.close()
                        raise
                    if left is not None:
                        keys.remove(a)
                        keys.remove(b)
                    packed[name[:-7]]=Packed(None,scales,scratch,expected.shape)
                    state[name]=expected
                    continue
                value = base.get_tensor(name).to("cuda",dtype=DT)
                if a in keys:
                    value.addmm_(adapter.get_tensor(b).to("cuda",DT),adapter.get_tensor(a).to("cuda",DT),alpha=scale)
                    keys.remove(a)
                    keys.remove(b)
                if value.ndim==2 and value.numel()>1000000:
                    qscale=value.abs().amax(1,keepdim=True).clamp_min_(1e-8).div_(440)
                    weight=value.div_(qscale).to(torch.float8_e4m3fn)
                    if stream and (name.startswith("single_blocks.") or os.getenv("PIXIE_PRESSURE_RETRY")=="1"):
                        # Shared file mappings use reclaimable pages, not anonymous RAM.
                        # Temporary files disappear when the final mapping closes.
                        with tempfile.TemporaryFile(dir=Path.cwd()) as scratch:
                            scratch.truncate(weight.numel())
                            backing=mmap.mmap(scratch.fileno(),weight.numel(),access=mmap.ACCESS_WRITE)
                        dest=torch.frombuffer(backing,dtype=torch.uint8).reshape(weight.shape)
                        dest.copy_(weight.view(torch.uint8))
                        weight=dest.view(torch.float8_e4m3fn)
                    packed[name[:-7]]=Packed(weight,qscale)
                    state[name]=expected
                else:
                    state[name]=value
        del value
        reclaim()
        if group==2 and start%24==0:
            gc.collect()
            torch.cuda.empty_cache()
    if keys:
        raise ValueError("Unmerged adapter tensors: "+str(sorted(keys)[:2]))
    dit.load_state_dict(state,assign=True,strict=True)
    for key,module in packed.items():
        dit.set_submodule(key,module)
    torch.cuda.empty_cache()
    return bounded(dit.eval())


def autoencoder(root):
    from ultratex.backbones.flux2.autoencoder import AutoEncoder, AutoEncoderParams, Decoder
    with torch.device("meta"):
        ae = AutoEncoder(AutoEncoderParams())
    weights = load_file(str(root/"models/fullvae.safetensors"))
    decoder = torch.load(root/MODEL/"vae/gameasset_tex_4b_decoder.pt",map_location="cpu",weights_only=True,mmap=True)
    ch = decoder["conv_out.weight"].shape[1]
    with torch.device("meta"):
        ae.decoder = Decoder(ch,3,[1,2,4,4],2,3,256,32)
    weights = {k:v for k,v in weights.items() if not k.startswith("decoder.")}
    weights.update({"decoder."+k:v for k,v in decoder.items()})
    ae.load_state_dict(weights,strict=True,assign=True)
    return ae.to("cuda",DT).eval()


def tokens(grid, mask, coord):
    c,h,w = grid.shape
    ids = torch.cartesian_prod(torch.tensor([coord]),torch.arange(h),torch.arange(w),torch.tensor([0]))
    keep = mask.flatten()
    return grid.flatten(1).T[keep][None],ids.to("cuda")[keep][None]


def conditions(folder, ref, size, ae):
    count=len(list(folder.glob("normal_*.png")))
    if count not in (6,10) or size not in (384,512,768,1024):
        raise ValueError("Unsupported multiview layout")
    inputs = []
    masks = []
    for path in [folder/f"normal_{i}.png" for i in range(count)]+[ref]:
        image = Image.open(path).convert("RGBA")
        if path==ref:
            crop = image.crop(image.getbbox())
            side = round(max(crop.size)*1.15)
            image = Image.new("RGBA",(side,side))
            image.paste(crop,((side-crop.width)//2,(side-crop.height)//2))
        image = image.resize((size,size),Image.Resampling.BILINEAR)
        alpha = image.getchannel("A")
        bg = Image.new("RGB",image.size,"white")
        bg.paste(image,mask=alpha)
        inputs.append(torch.tensor(np.array(bg),device="cuda").permute(2,0,1)/127.5-1)
        masks.append(torch.tensor(np.array(alpha),device="cuda"))
    mask = F.max_pool2d(torch.stack(masks).float()[:,None],16,16)
    mask = F.max_pool2d(mask,3,1,1)[:,0]>0
    z = torch.cat([ae.encode(t[None].to(DT)) for t in inputs])
    def grid(v):
        return torch.cat([torch.cat(list(row),dim=-1) for row in v[:count].chunk(2)],dim=-2)
    normal, normal_ids = tokens(grid(z),grid(mask),10)
    rgb, rgb_ids = tokens(z[count],mask[count],20)
    return torch.cat([normal,rgb],1),torch.cat([normal_ids,rgb_ids],1),grid(mask),normal_ids


def checkpoint_key(folder,ref,count,steps):
    import hashlib
    digest=hashlib.sha256(f"gameasset-v1:61:{steps}:{count}".encode())
    for path in [ref]+[folder/f"normal_{i}.png" for i in range(count)]:
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def restore(path,key,x,steps):
    if path.is_file() and path.stat().st_size<=x.numel()*x.element_size()+4096:
        from safetensors import SafetensorError
        try:
            with safe_open(path,framework="pt",device="cpu") as f:
                meta=f.metadata() or {}
                if meta.get("key")==key:
                    index=int(meta["step"])
                    saved=f.get_tensor("latent")
                    if (0<index<=steps and saved.shape==x.shape and saved.dtype==x.dtype
                            and saved.isfinite().all()):
                        return index,saved.to(x.device,copy=True)
        except (SafetensorError,ValueError,KeyError,TypeError):
            pass
    return 0,x


def persist(path,key,index,x):
    tmp=path.with_suffix(".tmp")
    save_file({"latent":x.detach().cpu().contiguous()},tmp,metadata={"key":key,"step":str(index)})
    tmp.replace(path)


@torch.inference_mode()
def generate(root, ref, folder, steps=16):
    from flux_worker import guard_torch
    guard_torch(folder,"gameasset")
    torch.backends.cuda.enable_math_sdp(False)
    sys.path.insert(0,str(root/CODE))
    torch.manual_seed(61)
    start = time.monotonic()
    size = Image.open(folder/"normal_0.png").width
    phase(folder,"autoencoder",512)
    ae = autoencoder(root)
    phase(folder,"encode",384)
    cond, cond_ids, mask, target_ids = conditions(folder,ref,size,ae)
    count=len(list(folder.glob("normal_*.png")))
    side = size//16
    blank = ae.encode(torch.ones(1,3,size,size,device="cuda",dtype=DT))
    del ae.encoder
    torch.cuda.empty_cache()
    emp = torch.load(root/MODEL/"comfyui/empty_pos_4b.pt",map_location="cuda",weights_only=True)
    target_ids = target_ids.clone()
    target_ids[...,0] = 0
    ids = torch.cat([target_ids,cond_ids],1)
    if ids.shape[1]>30000:
        raise ValueError("Too many foreground tokens for this GPU budget")
    x = torch.randn(1,target_ids.shape[1],128,dtype=DT,device="cuda")
    checkpoint=folder/"denoise.safetensors"
    key=checkpoint_key(folder,ref,count,steps)
    done,x=restore(checkpoint,key,x,steps)
    if done:
        (folder/"denoise.progress").write_text(f"{done}/{steps}")
    if done<steps:
        phase(folder,"pack",384)
        model = transformer(root)
        phase(folder,"denoise",192)
    loaded = time.monotonic()
    print("loaded",loaded-start,len(ids[0]),flush=True)
    t = torch.linspace(1.,0.,steps+1,device="cuda")
    ts = t*math.exp(.75)/(1+(math.exp(.75)-1)*t)
    for index,(curr,nxt) in enumerate(zip(ts[done:-1],ts[done+1:]),done+1):
        reclaim()
        pred = model(x=torch.cat([x,cond],1),x_ids=ids,timesteps=curr.reshape(1).to(DT),
                     ctx=emp["ctx"].to(DT),ctx_ids=emp["ctx_ids"],guidance=None)
        x = (x+(nxt-curr)*pred[:,:x.shape[1]]).to(DT)
        torch.cuda.synchronize()
        persist(checkpoint,key,index,x)
        (folder/"denoise.progress").write_text(f"{index}/{steps}")
    if done<steps:
        for layer in model.modules():
            if isinstance(layer,Packed) and layer.source is not None:
                layer.source.close()
        del model
    gc.collect()
    torch.cuda.empty_cache()
    phase(folder,"decode",384)
    grid = blank[0].repeat(1,2,count//2).permute(1,2,0).contiguous()
    grid[mask] = x[0]
    for i in range(count):
        y,u = divmod(i,count//2)
        tile = grid[y*side:(y+1)*side,u*side:(u+1)*side]
        pixels = ae.decode(tile.permute(2,0,1)[None])[0].permute(1,2,0)
        if not pixels.isfinite().all():
            raise ValueError("Invalid generated view")
        Image.fromarray(((pixels.float()+1)*127.5).clamp(0,255).byte().cpu().numpy()).save(folder/f"color_{i}.png")
    phase(folder,"complete")
    stats = dict(seconds=time.monotonic()-start,steps=steps,size=size,peak_cuda_mib=torch.cuda.max_memory_allocated()//1048576)
    (folder/"gameasset.json").write_text(json.dumps(stats))
    checkpoint.unlink(missing_ok=True)
    print(stats)


if __name__=="__main__":
    generate(Path(sys.argv[1]),Path(sys.argv[2]),Path(sys.argv[3]),int(sys.argv[4]) if len(sys.argv)>4 else 16)
