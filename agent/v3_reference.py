"""One 768px FLUX reference for both TripoSG and V3, no per-object relighting."""
from pathlib import Path
import argparse
import sys
import time
import numpy as np
from PIL import Image
from flux_worker import execute,photo
from v3_common import atomic_json


def generate(sd, models, folder, subject, edit=None):
    folder.mkdir(parents=True, exist_ok=True)
    # The geometry and appearance networks share a clean cutout; no shadow-alteration
    # or object-specific prompts are used. Preserve supplied reference when not edited.
    prompt = (subject + ", single complete object, entire shape fully visible in a centered three quarter view, "
              "generous margins, floating isolated object in empty white space, no ground plane, pure white backdrop, "
              "readable materials and detailed surfaces, neutral soft diffuse illumination, no cast shadow, "
              "no people, no text, no other objects")
    source = folder / "reference-original.png"
    command = [str(sd), "--diffusion-model", str(models/"flux.gguf"), "--llm", str(models/"encoder.gguf"),
               "--vae", str(models/"fullvae.safetensors"), "--vae-format", "flux2", "--steps", "4",
               "--cfg-scale", "1", "--sampling-method", "euler", "--max-vram", "5", "--max-ram", "1.25",
               "--params-backend", "disk", "-W", "768", "-H", "768", "-s", "61", "-p", prompt, "-o", str(source)]
    if edit:
        command += ["-r", str(edit)]
    metrics = execute(command, folder)
    image = Image.open(source).convert("RGB")
    if image.size != (768, 768):
        raise ValueError("Unexpected FLUX reference dimensions")
    # Remove only the connected near-uniform exterior backdrop. The old
    # per-pixel white threshold also erased enclosed light ceramic, labels,
    # windows and headlamp internals from otherwise valid references.
    photo(source,folder)
    atomic_json(folder/"flux.json",dict(prompt=prompt,**metrics))
    print(metrics,flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--edit",type=Path)
    p.add_argument("sd",type=Path)
    p.add_argument("models",type=Path)
    p.add_argument("folder",type=Path)
    p.add_argument("subject")
    generate(**vars(p.parse_args()))
