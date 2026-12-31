"""Local sequential intrinsic decomposition. Input is a surface photograph, never a UV layout."""
import json
import gc
import os
from pathlib import Path
import sys
import time

os.environ.update(HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1")
import numpy as np
from PIL import Image
import torch
from diffusers import MarigoldIntrinsicsPipeline
from flux_worker import periodic


def estimate(root, inputs, surface=True):
    from flux_worker import guard_torch,commit_free
    # Successful views survive a pressure retry in the same generation directory.
    inputs=[(source,folder) for source,folder in inputs if not (
        (folder/"iid.json").is_file() and all((folder/f"T_Surface_{r}.png").is_file()
            for r in ("BaseColor","Roughness","Metallic")))]
    if not inputs:
        return
    inputs[0][1].parent.mkdir(exist_ok=True,parents=True)
    guard_torch(inputs[0][1].parent,"iid")
    started = time.monotonic()
    pipe = MarigoldIntrinsicsPipeline.from_pretrained(
        str(root/"marigold-iid-appearance-v1-1"), variant="fp16", torch_dtype=torch.float16,
        local_files_only=True,use_safetensors=True,low_cpu_mem_usage=True)
    # This pinned pipeline conditions every inference on the same empty string.
    # Run only that encoder first, free it before the UNet and VAE move to CUDA.
    with torch.inference_mode():
        ids=pipe.tokenizer("",padding="do_not_pad",max_length=pipe.tokenizer.model_max_length,
                           truncation=True,return_tensors="pt").input_ids
        pipe.empty_text_embedding=pipe.text_encoder.to("cuda")(ids.to("cuda"))[0]
    pipe.text_encoder=None
    gc.collect()
    torch.cuda.empty_cache()
    pipe.unet.to("cuda")
    pipe.vae.to("cuda")
    pipe.vae.enable_slicing()
    remaining=commit_free()
    if os.getenv("PIXIE_PRESSURE_RETRY")=="1" or (remaining is not None and remaining<3200):
        pipe.vae.enable_tiling()
    pipe.set_progress_bar_config(disable=True)
    for source, folder in inputs:
        folder.mkdir(exist_ok=True,parents=True)
        rgb = Image.open(source).convert("RGB")
        with torch.inference_mode():
            votes=[]
            for seed in [61,62,63] if not surface else [61]:
                votes.append(pipe(rgb,num_inference_steps=4 if surface else 10,processing_resolution=512 if surface else 768,ensemble_size=1,
                        generator=torch.Generator("cuda").manual_seed(seed)).prediction)
            maps=np.median(votes,axis=0)
        if maps.shape != (2,rgb.height,rgb.width,3) or not np.isfinite(maps).all():
            raise ValueError("Invalid Marigold output")
        values = np.uint8(np.clip(maps,0,1)*255+.5)
        metrics = {}
        for role, data in [("BaseColor",values[0]),("Roughness",values[1,:,:,0]),("Metallic",values[1,:,:,1])]:
            # Apply exactly the same overlap and filtering to every channel.
            tile = periodic(data if data.ndim==3 else data[:,:,None]) if surface else data
            image = Image.fromarray(tile.squeeze()).resize(rgb.size,Image.Resampling.LANCZOS)
            image.save(folder/f"T_Surface_{role}.png")
            a = np.asarray(image,float)
            metrics[role] = dict(percentiles=np.percentile(a,[5,50,95]).tolist(),
                                 edge_mae=[float(abs(x[0]-x[-1]).mean()) for x in (a,a.swapaxes(0,1))])
        metrics.update(seconds=time.monotonic()-started,peak_cuda_mib=torch.cuda.max_memory_allocated()//1048576)
        (folder/"iid.json").write_text(json.dumps(metrics))
        del votes,maps,values,a,image,rgb,tile,data
        if (commit_free() or 0)<2200:
            gc.collect()
            torch.cuda.empty_cache()
        print(metrics)
        started = time.monotonic()


if __name__=="__main__":
    estimate(Path(sys.argv[1]),[(Path(a),Path(b)) for a,b in zip(sys.argv[2::2],sys.argv[3::2])],surface=os.environ.get("PIXIE_IID_VIEWS")!="1")
