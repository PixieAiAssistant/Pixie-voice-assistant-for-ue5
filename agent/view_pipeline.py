"""Independent TripoSG material stages. Each GPU process ends before the next stage."""
from pathlib import Path
import json
import sys
import numpy as np
from PIL import Image



def surface(folder, metal):
    path = folder/"T_Surface_BaseColor.png"
    # Preserve the requested palette. IID can bleach flat textures and predicts metallic wood.
    rough = Image.open(folder/"iid/T_Surface_Roughness.png").convert("L")
    value = np.asarray(rough,dtype=float)
    limited = np.clip(value,40,245)
    Image.fromarray(limited.astype("uint8")).save(path.with_name("T_Surface_Roughness.png"))
    Image.new("L",rough.size,255 if metal else 0).save(path.with_name("T_Surface_Metallic.png"))


def estimate_views(root, folder):
    inputs = []
    for i in range(len(list(folder.glob("normal_*.png")))):
        normal = Image.open(folder/f"normal_{i}.png")
        color = Image.open(folder/f"color_{i}.png").convert("RGB")
        n = np.asarray(normal)[:,:,:3].astype(float)/127.5-1
        light = np.maximum(0,n@np.array([.35,.8,.42]))
        shaded = Image.fromarray(np.uint8(np.asarray(color)*np.sqrt(.56+.44*light[:,:,None])))
        bg = Image.new("RGB",color.size,"white")
        bg.paste(shaded,mask=normal.getchannel("A"))
        path = folder/f"shaded_{i}.png"
        bg.save(path)
        inputs.append((path,folder/f"iid_{i}"))
    if not inputs:
        raise ValueError("Missing rendered views")
    del n,light,shaded,bg,normal,color
    from marigold_worker import estimate
    estimate(root,inputs,surface=False)


def material_prior(data, policy):
    """Only for explicitly requested orange rust, blue paint and exposed grey steel."""
    if policy != "oxidized":
        return data
    rgb = data[:,:,:3].astype(np.float32)
    red, green, blue = np.moveaxis(rgb, 2, 0)
    oxide = np.clip(np.minimum(red-blue-12, red-green-5)/20, 0, 1)
    paint = np.clip((np.minimum(blue,green)-red-8)/18, 0, 1)
    # Exclude very dark cavities. Keep IID where the colour is ambiguous.
    steel = np.clip((26-np.ptp(rgb,axis=2))/15, 0, 1)*np.clip((green-50)/45, 0, 1)
    metal = data[:,:,4].astype(np.float32)
    metal += steel*(np.maximum(230,metal)-metal)
    data[:,:,4] = np.rint(metal*(1-np.maximum(paint,oxide)))
    rough = data[:,:,3].astype(np.float32)
    data[:,:,3] = np.rint(rough+oxide*np.maximum(0,195-rough))
    return data


def clean_view(color):
    """Reject single-pixel noise without erasing fine lines, corners or lettering."""
    from scipy.ndimage import median_filter
    med=median_filter(color,(3,3,1))
    y,x=np.where(np.max(abs(color.astype(np.int16)-med),axis=2)>28)
    out=color.copy()
    votes=np.zeros(len(y),np.uint8)
    for dy,dx in ((-1,-1),(-1,0),(-1,1),(0,-1),(0,1),(1,-1),(1,0),(1,1)):
        ring=color[(y+dy).clip(0,len(color)-1),(x+dx).clip(0,color.shape[1]-1)]
        votes+=(abs(ring.astype(np.int16)-med[y,x]).max(1)<16)
    keep=votes>=7
    out[y[keep],x[keep]]=med[y[keep],x[keep]]
    return out


def combine(folder,mesh,policy):
    from multiview import project
    from bake_static import load_static
    import trimesh
    images = []
    for i in range(len(list(folder.glob("normal_*.png")))):
        color = np.asarray(Image.open(folder/f"color_{i}.png").convert("RGB"))
        def read(role):
            return np.asarray(Image.open(folder/f"iid_{i}/T_Surface_{role}.png"))
        rough = read("Roughness")
        metal = read("Metallic")
        if policy=="bare":
            metal = np.full_like(metal,255)
        elif policy=="dielectric":
            metal = np.zeros_like(metal)
        else:
            # Reject the model's ambiguous midrange on most dielectrics.
            metal = np.uint8(np.clip((metal.astype(float)-105)/90,0,1)*255)
        color=clean_view(color)
        images.append(np.dstack([color,rough,metal]))
    data,fraction = project(mesh,folder,np.asarray(images))
    data = material_prior(data, policy)
    out = folder.parent
    packed = np.full(data.shape[:2]+(3,),255,dtype="uint8")
    packed[:,:,1:] = data[:,:,3:]
    base = Image.fromarray(data[:,:,:3])
    base.save(out/"Atlas_BaseColor.png")
    Image.fromarray(packed[:,:,1]).save(out/"Roughness.png")
    Image.fromarray(packed[:,:,2]).save(out/"Metallic.png")
    normal = mesh.visual.material.normalTexture
    if normal is None:
        raise ValueError("Missing normal bake")
    mesh.visual.material = trimesh.visual.material.PBRMaterial(
        baseColorTexture=base,normalTexture=normal,metallicFactor=1.,roughnessFactor=1.,
        metallicRoughnessTexture=Image.fromarray(packed))
    path = out/"Static.glb"
    mesh.export(path)
    check = load_static(path)
    if (check.visual.material.metallicRoughnessTexture is None or check.visual.material.normalTexture is None
            or not np.allclose(check.vertex_normals, mesh.vertex_normals, atol=1e-5)
            or not np.array_equal(check.vertices,mesh.vertices) or not np.array_equal(check.faces,mesh.faces)):
        raise ValueError("Final PBR validation failed")
    metrics = dict(visible_fraction=fraction,material_policy=policy,bytes=path.stat().st_size)
    (out/"pbr.json").write_text(json.dumps(metrics))
    print(metrics)


if __name__=="__main__":
    action, base, *args = sys.argv[1:]
    folder = Path(base)
    folder.mkdir(exist_ok=True,parents=True)
    if action=="surface":
        surface(folder,args[0]=="bare")
    elif action=="estimate":
        estimate_views(Path(args[0]),folder)
    else:
        from bake_static import load_static
        from multiview import render
        mesh = load_static(args[0])
        if action=="render":
            render(mesh,folder,int(args[1]),args[2]=="reuse")
        elif action=="combine":
            combine(folder,mesh,args[1])
        else:
            raise ValueError("Unsupported stage")
