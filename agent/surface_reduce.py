"""Optional, bundled meshoptimizer 0.25 CPU simplifier. Never load a DLL from a job."""
import ctypes as c
import hashlib
from pathlib import Path

import numpy as np
from bake_static import unit

DIGEST = "89010c2d1b935c7ce6064ab61edfe7fd390e5cccdb35e8d305edb8bacf8fce92"


def selective(mesh):
    path = Path(__file__).resolve().parent / "third_party/meshoptimizer/normopt.dll"
    if hashlib.sha256(path.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("meshoptimizer digest mismatch")
    fn = c.CDLL(str(path)).meshopt_simplifyWithAttributes
    ptr, size = c.c_void_p, c.c_size_t
    fn.restype = size
    fn.argtypes = [ptr, ptr, size, ptr, size, size, ptr, size, ptr, size,
                   ptr, size, c.c_float, c.c_uint, ptr]
    v = np.ascontiguousarray(mesh.vertices, dtype="f")
    f = np.ascontiguousarray(mesh.faces, dtype="I")
    edges = mesh.face_adjacency_edges
    normals = mesh.vertex_normals.copy()
    smooth = normals
    for _ in range(2):
        accum = smooth.copy()
        for a, b in (edges.T, edges[:, ::-1].T):
            np.add.at(accum, a, smooth[b])
        smooth = unit(accum)
    # Lock connected sharp features, not isolated noisy triangles.
    bend = np.linalg.norm(normals - smooth, axis=1)
    spread = np.linalg.norm(smooth[edges[:, 0]] - smooth[edges[:, 1]], axis=1)
    sharp = (mesh.face_adjacency_angles > 1.10) & (spread > .23)
    degree = np.bincount(edges[sharp].ravel(), minlength=len(v))
    locks = np.uint8(degree >= 2)
    attributes = np.ascontiguousarray(np.c_[smooth, np.clip(bend - .065, 0, .4)], dtype="f")
    weights = np.array([.008, .008, .008, .003], dtype="f")
    out = np.empty_like(f)
    error = c.c_float()
    count = fn(out.ctypes.data, f.ctypes.data, f.size, v.ctypes.data, len(v), 12,
               attributes.ctypes.data, 16, weights.ctypes.data, 4, locks.ctypes.data,
               0, .00048, 0, c.byref(error))
    if not 3 <= count <= f.size or count % 3 or not 0 <= error.value <= .000481:
        raise ValueError("Unexpected simplification result")
    ids, inverse = np.unique(out.ravel()[:count], return_inverse=True)
    import trimesh
    result = trimesh.Trimesh(v[ids], inverse.reshape(-1, 3), process=False)
    result.update_faces(result.nondegenerate_faces(height=mesh.extents.max() * 1.e-6))
    result.remove_unreferenced_vertices()
    return result.vertices.copy(), result.faces.astype("i"), int(locks.sum())
