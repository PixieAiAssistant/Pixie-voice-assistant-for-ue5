"""Limited homogeneous surface mode for static TripoSG output, y-up glTF."""
import argparse
import json
from pathlib import Path
import time

import fast_simplification
import numpy as np
from PIL import Image
import trimesh

from bake_static import load_static


def surface_error(high, reduced, faces, samples=32768):
    """Estimate the upper tail of bidirectional normal-ray distances in object units."""
    from embreex import rtcore_scene
    from embreex.mesh_construction import TriangleMesh
    scene = rtcore_scene.EmbreeScene()
    geometry = TriangleMesh(scene, reduced.astype("f"), faces.astype("i"))
    ids = np.random.default_rng(61).choice(len(high.faces), min(samples, len(high.faces)),
                                            replace=False)
    points = high.triangles_center[ids].astype("f")
    directions = high.face_normals[ids].astype("f")
    span = high.extents.max()
    dist = np.full(len(ids), span)
    for sign in (-1, 1):
        hits = scene.run(points, directions*sign, output=1)
        dist = np.minimum(dist, np.where(hits["primID"] >= 0, hits["tfar"], span))
    return float(np.percentile(dist, 99)/span)


def native_buffers(high):
    """Build an indexed bake source acceptable to UE DynamicMesh.

    Split only faces incident on non-manifold edges. This keeps positions
    and smooth corner normals while preventing AppendBuffers from dropping
    faces. The render mesh and its UVs are untouched.
    """
    vertices=np.asarray(high.vertices)
    normals=np.asarray(high.vertex_normals)
    faces=high.faces[high.unique_faces() & high.nondegenerate_faces()].copy()
    if not len(faces):
        raise ValueError("Empty high resolution surface")
    # Use one integer per edge to avoid sorting multi-column arrays.
    keys=[]
    for i in range(3):
        a,b=faces[:,i],faces[:,(i+1)%3]
        keys.append(np.minimum(a,b)*np.int64(len(vertices))+np.maximum(a,b))
    _,inv,counts=np.unique(np.concatenate(keys),return_inverse=True,return_counts=True)
    split=(counts[inv].reshape(3,-1)>2).any(0)
    if split.any():
        ids=faces[split].reshape(-1)
        faces[split]=np.arange(len(ids)).reshape(-1,3)+len(vertices)
        vertices=np.concatenate((vertices,vertices[ids]))
        normals=np.concatenate((normals,normals[ids]))
    return vertices,normals,faces


def write_native_source(high,path):
    if len(high.faces)>900000 or len(high.vertices)>600000:
        return False
    v,n,f=native_buffers(high)
    if len(v)>600000 or 12+len(v)*24+len(f)*12>26000000:
        return False
    with path.open("wb") as stream:
        stream.write(b"PXH1")
        np.array([len(v),len(f)],dtype="<u4").tofile(stream)
        (v[:,[0,2,1]]*100).astype("<f4").tofile(stream)
        n[:,[0,2,1]].astype("<f4").tofile(stream)
        f.astype("<u4").tofile(stream)
    return True


def prepare(raw, texture, output, height, metallic, roughness, oxidized=False):
    start = time.monotonic()
    with np.load(raw, allow_pickle=False) as data:
        v = data["vertices"].astype(float)
        f = data["faces"].astype(np.int32)
    if not np.isfinite(v).all() or f.min() < 0 or f.max() >= len(v) or not 0.01 <= height <= 50:
        raise ValueError("Invalid source mesh or height in metres")
    span = np.ptp(v, axis=0)
    if min(span) <= 0:
        raise ValueError("Degenerate bounds")
    target = min(len(f), int(np.clip(40000*height**.5, 12000, 160000)))
    # Revisit the initial budget once when surface error is visible at prop scale.
    # Retain the bounds check independently for thin silhouettes.
    source = trimesh.Trimesh(v, f, process=False)
    error = 0.
    method, locked = "legacy", 0
    if 20000 <= len(f) <= 900000:
        try:
            from surface_reduce import selective
            points, triangles, protected = selective(source)
            if (1000 <= len(triangles) <= min(160000, len(f))
                    and np.max(abs(np.ptp(points,axis=0)/span-1)) < .015):
                distance = surface_error(source, points, triangles)
                if distance <= .00125:
                    method, locked = "selective", protected
                    p, t, error = points, triangles, distance
        except (ImportError, OSError, AttributeError, IndexError, ValueError):
            pass  # The existing simplifier remains available on other platforms.
    if method == "legacy":
        while target < len(f):
            p, t = fast_simplification.simplify(v, f, target_count=target)
            if np.max(abs(np.ptp(p,axis=0)/span-1)) < .015:
                error = surface_error(source, p, t)
                larger = min(target*2, 160000, len(f)-1)
                if error > .00125 and larger > target:
                    candidate, faces = fast_simplification.simplify(v, f, target_count=larger)
                    if np.max(abs(np.ptp(candidate,axis=0)/span-1)) < .015:
                        new_error = surface_error(source, candidate, faces)
                        if new_error < error*.8:
                            p, t, error = candidate, faces, new_error
                break
            target *= 2
        else:
            p, t = v.copy(), f
    del source
    origin = (p.max(0)+p.min(0))/2
    origin[1] = p[:,1].min()
    high = trimesh.Trimesh((v-origin)*height/np.ptp(p[:,1]), f, process=False)
    p -= origin
    p[:,1] -= p[:,1].min()
    p *= height / np.ptp(p[:,1])
    mesh = trimesh.Trimesh(p, t, process=False)
    from bake_static import bake
    final, stats = bake(mesh, high, texture, output, metallic, roughness, oxidized=oxidized)
    final.export(output)
    check = load_static(output)
    if not np.allclose(check.vertex_normals, final.vertex_normals, atol=1e-5):
        raise ValueError("GLB changed baked vertex normals")
    if len(check.faces)!=len(t) or check.visual.material.baseColorTexture is None or check.visual.material.normalTexture is None or not np.isfinite(check.visual.uv).all():
        raise ValueError("GLB round-trip failed")
    # Geometry Script consumes an aligned, local-only buffer. No temporary
    # source actor or high-poly Content Browser asset enters the project.
    write_native_source(high,output.with_suffix(".pxh"))
    result = dict(reduction=method, protected_vertices=locked, before=len(f), after=len(t), surface_error_p99=error, size_m=check.extents.tolist(), seconds=time.monotonic()-start,
                  bytes=output.stat().st_size, mode="homogeneous material with high-to-low normal", bake=stats)
    output.with_suffix(".json").write_text(json.dumps(result), encoding="utf8")
    print(result)


def retexture(original, texture, output, metallic, roughness, oxidized=False):
    # Reuse the exact low-poly geometry, including the vertex splits at UV seams.
    mesh = load_static(original)
    if getattr(mesh.visual.material,"normalTexture",None) is not None:
        from bake_static import bake
        mesh, _ = bake(mesh, None, texture, output, metallic, roughness, existing=True, oxidized=oxidized)
    else:
        mesh.visual.material = trimesh.visual.material.PBRMaterial(
            baseColorTexture=Image.open(texture).convert("RGB"),
            metallicFactor=metallic, roughnessFactor=roughness)
    mesh.export(output)
    result = load_static(output)
    if not (np.allclose(mesh.vertex_normals, result.vertex_normals, atol=1e-5)
            and np.array_equal(mesh.faces, result.faces) and np.array_equal(mesh.vertices, result.vertices)
            and np.allclose(mesh.visual.uv, result.visual.uv, atol=1e-6)
            and result.visual.material.baseColorTexture is not None):
        raise ValueError("Geometry or UV mismatch while changing material")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("raw","texture","output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--height", type=float, required=True)
    parser.add_argument("--metallic", type=float, default=0.)
    parser.add_argument("--roughness", type=float, default=.65)
    parser.add_argument("--oxidized", action="store_true")
    args = parser.parse_args()
    if args.raw.suffix.lower() == ".glb":
        retexture(args.raw, args.texture, args.output, args.metallic, args.roughness, args.oxidized)
    else:
        prepare(**vars(args))
