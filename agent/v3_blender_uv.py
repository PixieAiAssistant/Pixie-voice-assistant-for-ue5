# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless Blender UV repack preserving the existing chart density ratios.

Run only via the selected Blender executable, --background --factory-startup
--python this_file -- input.npz output.npz. No user scenes/preferences touched.
"""
import sys
from pathlib import Path
import bpy
import numpy as np


def repack(source,destination):
    with np.load(source,allow_pickle=False) as d:
        vertices=d["vertices"];faces=d["faces"];uv=d["uv"]
    if faces.ndim!=2 or faces.shape[1]!=3 or uv.shape!=(len(faces),3,2):
        raise ValueError("Invalid input UV chart arrays")
    mesh=bpy.data.meshes.new("PixieLocalAtlas")
    mesh.from_pydata(vertices.tolist(),[],faces.tolist())
    mesh.update()
    if len(mesh.polygons)!=len(faces):
        raise ValueError("Blender changed triangle count")
    obj=bpy.data.objects.new("PixieLocalAtlas",mesh)
    bpy.context.collection.objects.link(obj)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active=obj
    layer=mesh.uv_layers.new(name="UVMap")
    layer.data.foreach_set("uv",np.ascontiguousarray(uv.reshape(-1),dtype="f"))
    # Blender's concave packer can be numerically unstable on a few
    # exceptionally tiny or degenerate islands. Try bounded alternative shape
    # algorithms on the *same* UV input; never emit invalid coordinates.
    import json
    packed=None
    method="initial"
    for shape in ("CONCAVE","CONVEX","AABB"):
        layer=mesh.uv_layers.get("UVMap")
        layer.data.foreach_set("uv",np.ascontiguousarray(uv.reshape(-1),dtype="f"))
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.select_all(action="SELECT")
        try:
            # Do NOT average island scales: those weights encode exterior visibility.
            bpy.ops.uv.pack_islands(rotate=True,shape_method=shape,margin_method="FRACTION",margin=.001)
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")
        trial=np.zeros(uv.size,dtype="f")
        layer=mesh.uv_layers.get("UVMap")
        layer.data.foreach_get("uv",trial)
        if not np.isfinite(trial).all():
            continue
        lo=min(0.,float(trial.min())); hi=max(1.,float(trial.max()))
        if lo<-.01 or hi>1.01:
            print(f"Blender {shape} pack rejected ({lo}, {hi})",flush=True)
            continue
        if lo<0 or hi>1:
            trial=(trial-lo)/(hi-lo)
        packed=trial
        method=shape
        break
    if packed is None:
        # Valid disjoint starting charts are safer than a malformed result.
        # Final worker independently checks overlaps and records occupancy.
        packed=uv.reshape(-1).copy()
    Path(destination).with_suffix(".json").write_text(json.dumps({"method":method}),encoding="utf8")
    # The input mesh's loop ordering remains unchanged. This check prevents
    # a Blender API/version difference from silently shifting texture details.
    indices=np.zeros(len(faces)*3,dtype="i")
    mesh.loops.foreach_get("vertex_index",indices)
    if not np.array_equal(indices,faces.ravel()):
        raise ValueError("Blender changed triangle corner order")
    tmp=Path(destination).with_suffix(".tmp.npz")
    np.savez(tmp,uv=packed.reshape(uv.shape))
    tmp.replace(destination)


if __name__=="__main__":
    args=sys.argv[sys.argv.index("--")+1:]
    repack(Path(args[0]),Path(args[1]))
