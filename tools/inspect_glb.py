"""Small CPU z-buffer for inspecting the actual UVs and base color of generated GLBs."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"agent"))
from bake_static import corner_tangents, tangent_frame, load_static
import numpy as np
from PIL import Image
import trimesh

def view(mesh, angle, light):
    v = mesh.vertices-mesh.bounds.mean(0)
    rot = trimesh.transformations.rotation_matrix(np.radians(angle), [0,1,0])
    rot = (trimesh.transformations.rotation_matrix(.28,[1,0,0])@rot)[:3,:3]
    v = v@rot.T
    v = v * (310/max(np.ptp(v,axis=0))) * [1,-1,1]+[200,200,0]
    normals = mesh.vertex_normals@rot.T
    tex = np.asarray(mesh.visual.material.baseColorTexture.convert("RGB"))
    matp = mesh.visual.material
    normal_map = np.asarray(matp.normalTexture) if matp.normalTexture else None
    packed = np.asarray(matp.metallicRoughnessTexture) if matp.metallicRoughnessTexture else None
    light = np.asarray(light)/np.linalg.norm(light)
    h = light + [0,0,1]
    h /= np.linalg.norm(h)
    depth = np.full((400,400),-np.inf)
    out = np.full((400,400,3),235,np.uint8)
    if normal_map is not None:
        corners = corner_tangents(mesh)
        corners[:,:,:3] = corners[:,:,:3] @ rot.T
    for index, ids in enumerate(mesh.faces):
        p = v[ids]
        x,y = np.maximum(0,np.floor(p.min(0)[:2]).astype(int))
        X,Y = np.minimum(400,np.ceil(p.max(0)[:2]).astype(int))
        if x>=X or y>=Y:
            continue
        a,b,c = p[:,:2]
        mat = np.array([b-a,c-a])
        if abs(np.linalg.det(mat)) < .001:
            continue
        yy,xx=np.mgrid[y:Y,x:X]
        w=(np.stack([xx,yy],-1)-a)@np.linalg.inv(mat)
        w=np.concatenate([1-w.sum(-1,keepdims=True),w],-1)
        z=w@p[:,2]
        keep=(w.min(-1)>=0)&(z>depth[yy,xx])
        if not keep.any():
            continue
        iy,ix=yy[keep],xx[keep]
        depth[iy,ix]=z[keep]
        u,t=(w[keep]@mesh.visual.uv[ids]).T
        ty,tx = ((-t%1)*len(tex)).astype(int)%len(tex),((u%1)*tex.shape[1]).astype(int)%tex.shape[1]
        color = (tex[ty,tx]/255)**2.2
        n = w[keep]@normals[ids]
        def unit(a):
            return a/np.maximum(np.linalg.norm(a,axis=-1,keepdims=True),1e-8)
        n = unit(n)
        if normal_map is not None:
            frame = tangent_frame(corners, np.full(len(n), index), w[keep], n)
            xyz = normal_map[ty,tx,:3]/127.5-1
            n = unit(np.einsum("ni,nij->nj", xyz, frame))
        if packed is not None:
            rough, metal = (packed[ty,tx,1:3]/255).T
            rough, metal = rough[:,None],metal[:,None]
        else:
            rough, metal = matp.roughnessFactor, matp.metallicFactor
        nl = np.maximum(0,n@light)[:,None]
        nv = np.maximum(.001,n[:,2,None])
        nh = np.maximum(0,n@h)[:,None]
        alpha2 = rough**4
        d = alpha2/(np.pi*(nh**2*(alpha2-1)+1)**2)
        k = (rough+1)**2/8
        f0 = .04*(1-metal)+color*metal
        f = f0+(1-f0)*(1-h[2])**5
        spec = d*f/(4*(nv*(1-k)+k)*(nl*(1-k)+k))
        radiance = .21*color+nl*(color*(1-metal)*(1-f)+np.pi*spec)
        out[iy,ix] = np.uint8(np.clip(radiance,0,1)**(1/2.2)*255)
    return out

m=load_static(sys.argv[1])
views=[view(m,a,l) for a,l in [(20,[-.5,.6,.62]),(140,[-.5,.6,.62]),(20,[.85,.3,.43])]]
Image.fromarray(np.hstack(views)).save(sys.argv[2])
