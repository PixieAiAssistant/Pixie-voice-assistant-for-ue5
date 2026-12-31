"""Bake TripoSG high-detail normals and a blended repeating finish to a glTF atlas."""
import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt
from embreex import rtcore_scene
from embreex.mesh_construction import TriangleMesh
import trimesh
import xatlas


def unit(a):
    return a / np.maximum(1e-10,np.linalg.norm(a,axis=-1,keepdims=True))


def load_static(path):
    """Load Pixie's single identity node without flattening UV-split vertex normals."""
    scene = trimesh.load_scene(str(path), process=False)
    nodes = scene.graph.nodes_geometry
    if len(nodes) != 1:
        raise ValueError("Expected one static mesh")
    transform, name = scene.graph[nodes[0]]
    mesh = scene.geometry[name]
    if not isinstance(mesh, trimesh.Trimesh) or not np.allclose(transform, np.eye(4)):
        raise ValueError("Unexpected static mesh transform")
    return mesh


def corner_tangents(mesh):
    """Angle-weighted tangent frames per UV vertex and orientation, glTF V down."""
    tri = mesh.faces
    pts = mesh.vertices[tri]
    normals = mesh.vertex_normals[tri]
    uv = mesh.visual.uv[tri] * [1., -1.]
    duv = uv[:, 1:] - uv[:, :1]
    det = duv[:, 0, 0]*duv[:, 1, 1] - duv[:, 1, 0]*duv[:, 0, 1]
    sign = np.where(det < 0, -1., 1.)
    edges = pts[:, 1:] - pts[:, :1]
    dp = (edges[:, 0]*duv[:, 1, 1:2] - edges[:, 1]*duv[:, 0, 1:2])*sign[:, None]

    def project(v):
        return unit(v - normals*(v*normals).sum(-1, keepdims=True))

    left = project(np.roll(pts, 1, axis=1) - pts)
    right = project(np.roll(pts, -1, axis=1) - pts)
    angle = np.arccos(np.clip((left*right).sum(-1), -1., 1.))
    groups = tri*2 + (det < 0)[:, None]
    sums = np.zeros((2*len(mesh.vertices), 3))
    np.add.at(sums, groups, project(dp[:, None])*angle[..., None])
    tangents = unit(sums[groups])
    # Degenerate UVs cannot contribute to the atlas. Keep a finite reference frame.
    tangents[det == 0] = [1., 0., 0.]
    sign[det == 0] = -1.
    return np.concatenate([tangents, np.broadcast_to(sign[:, None, None], tri.shape+(1,))], axis=-1)


def tangent_frame(tangents, ids, w, n):
    t = np.einsum("ni,nij->nj", w, tangents[ids])
    tangent = unit(t[:, :3] - n*(t[:, :3]*n).sum(1, keepdims=True))
    # UVs above use glTF's downward V. Its normal maps are Y-up, so negate
    # the Mikk sign once (as in glTF Transform). UE imports these as DirectX.
    bitangent = -np.cross(n, tangent)*np.sign(t[:, 3:])
    return np.stack([tangent, bitangent, n], axis=1)


def raster(uv, faces, size):
    # Generate only covered bounding rectangles, in bounded batches.
    for i in range(0,len(faces),128):
        triangles = uv[faces[i:i+128]]*size-.5
        lo = np.maximum(0,np.ceil(triangles.min(1)).astype(int))
        hi = np.minimum(size,np.floor(triangles.max(1)).astype(int)+1)
        extent = np.maximum(hi-lo,0)
        counts = extent.prod(1)
        ids = np.repeat(np.arange(len(counts)),counts)
        if not len(ids):
            continue
        offsets = np.arange(len(ids))-(counts.cumsum()-counts)[ids]
        x,y = (lo[ids]+np.column_stack([offsets%extent[ids,0],offsets//extent[ids,0]])).T
        a,b,c = triangles.transpose(1,0,2)
        inv = np.linalg.pinv(np.stack([b-a,c-a],axis=1))
        w = np.einsum("ni,nij->nj",np.column_stack([x,y])-a[ids],inv[ids])
        w = np.column_stack([1-w.sum(1),w])
        ok = w.min(1)>=-1e-5
        yield ids[ok]+i,w[ok],x[ok],size-1-y[ok]


def finish(base, normal, output, metallic, roughness, oxidized=False):
    params = dict(metallicFactor=metallic,roughnessFactor=roughness)
    if oxidized:
        # Only for explicitly requested orange corrosion on painted grey/blue steel.
        # This is a color prior. It cannot infer arbitrary real-world materials.
        r,g,b = np.moveaxis(np.asarray(base,dtype=np.float32)/255,2,0)
        rust = np.clip((r-b-.04)*5,0,1)*np.clip((r-g)*10,0,1)
        bare = np.clip((.09-np.maximum(abs(r-b),abs(g-b)))*16,0,1)
        bare *= np.clip((g-.38)*5,0,1)*(1-rust)
        rough = .53+.36*rust-.21*bare
        packed = np.uint8(np.stack([np.ones_like(r),rough,bare],axis=-1)*255)
        Image.fromarray(packed[:,:,1]).save(output.with_name("Roughness.png"))
        Image.fromarray(packed[:,:,2]).save(output.with_name("Metallic.png"))
        params = dict(metallicFactor=1.,roughnessFactor=1.,metallicRoughnessTexture=Image.fromarray(packed))
    return trimesh.visual.material.PBRMaterial(baseColorTexture=base, normalTexture=normal, **params)


def bake(low, high, texture, output, metallic, roughness, size=2048, existing=False, oxidized=False):
    if existing:
        mesh = low
    else:
        atlas = xatlas.Atlas()
        # xatlas has an absolute weld tolerance. Work at centimetre scale
        # without modifying the positions exported to glTF (metres).
        atlas.add_mesh((low.vertices * 100).astype("f"),low.faces.astype("uint32"))
        pack = xatlas.PackOptions()
        pack.resolution, pack.padding = size, 8
        atlas.generate(pack_options=pack)
        ids,faces,uv = atlas[0]
        mesh = trimesh.Trimesh(low.vertices[ids], faces, vertex_normals=low.vertex_normals[ids],
                               visual=trimesh.visual.TextureVisuals(uv=uv), process=False)
        scene = rtcore_scene.EmbreeScene()
        geometry = TriangleMesh(scene,high.vertices.astype("f"),high.faces.astype("i"))
        tangents = corner_tangents(mesh)
        hi_normals = high.vertex_normals.astype("f")
        offset = np.max(low.extents)*.004
    tex = np.asarray(Image.open(texture).convert("RGB"),float)/255
    rgb = np.zeros((size,size,3),np.uint8)
    normals = np.zeros_like(rgb)
    cover = np.zeros((size,size),bool)
    misses = total = 0
    uv = mesh.visual.uv
    for ids,w,x,y in raster(uv,mesh.faces,size):
        if not len(ids):
            continue
        tri = mesh.faces[ids]
        pts = mesh.vertices[tri]
        pos = np.einsum("ni,nij->nj",w,pts)
        n = unit(np.einsum("ni,nij->nj",w,mesh.vertex_normals[tri]))
        weights = abs(n)**6
        weights /= np.maximum(weights.sum(1,keepdims=True),1e-9)
        color = np.zeros_like(n)
        for k in range(3):
            u,v = pos[:,[(k+1)%3,(k+2)%3]].T
            sample = tex[np.floor(-v*len(tex)).astype(int)%len(tex),np.floor(u*tex.shape[1]).astype(int)%tex.shape[1]]
            color += sample**2.2 * weights[:,k,None]
        rgb[y,x] = np.uint8(np.clip(color,0,1)**(1/2.2)*255)
        cover[y,x] = True
        if existing:
            continue
        hits = scene.run((pos+offset*n).astype("f"),(-n).astype("f"),output=1)
        mask = (hits["primID"]>=0)&(hits["tfar"]<=offset*2)
        hu,hv = hits["u"][mask],hits["v"][mask]
        hn = n.copy()
        hn[mask] = unit(np.einsum("ni,nij->nj",np.column_stack([1-hu-hv,hu,hv]),
                                     hi_normals[high.faces[hits["primID"][mask]]]))
        mask &= (hn*n).sum(1)>.25
        hn[~mask] = n[~mask]
        misses += int((~mask).sum())
        total += len(ids)
        ts = tangent_frame(tangents, ids, w, n)
        normals[y,x] = np.uint8(np.clip((ts@hn[:,:,None])[:,:,0]*.5+.5,0,1)*255+.5)
    if not cover.any() or (not existing and misses > .15*total):
        raise ValueError("Insufficient high-to-low ray coverage")
    closest = tuple(distance_transform_edt(~cover,return_indices=True,return_distances=False))
    base = Image.fromarray(rgb[closest])
    normal = mesh.visual.material.normalTexture if existing else Image.fromarray(normals[closest])
    base.save(output.with_name("Atlas_BaseColor.png"))
    normal.save(output.with_name("Atlas_NormalGL.png"))
    mesh.visual.material = finish(base, normal, output, metallic, roughness, oxidized)
    return mesh, dict(texels=int(cover.sum()), rays=total, misses=misses)
