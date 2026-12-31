"""CPU preparation for the V3 pipeline: detached-shell visibility, edge-aware
reduction, visibility-weighted UV charts, and reference alignment.

All thresholds are relative to the generated object's size; nothing assumes a
particular object class. Each stage writes only its validated job artifacts.
"""
from pathlib import Path
import sys
import time
import itertools
import ctypes as c
import hashlib
import numpy as np
from PIL import Image
import trimesh
from scipy import sparse
from scipy.ndimage import binary_fill_holes,binary_closing
from embreex import rtcore_scene
from embreex.mesh_construction import TriangleMesh
from bake_static import load_static,unit,raster
from v3_common import atomic_json

ROOT=Path(__file__).resolve().parent
MESHOPT=ROOT/"third_party/meshoptimizer/normopt.dll"
MESHOPT_HASH="89010c2d1b935c7ce6064ab61edfe7fd390e5cccdb35e8d305edb8bacf8fce92"
DIRS=unit(np.array([d for d in itertools.product((-1,0,1),repeat=3) if any(d)],dtype="f"))


def write_npz(path,**values):
    path=Path(path); tmp=path.with_suffix(".tmp.npz")
    np.savez(tmp,**values)
    tmp.replace(path)


def mesh_npz(path):
    with np.load(path,allow_pickle=False) as d:
        v=np.ascontiguousarray(d["vertices"],dtype="f")
        f=np.ascontiguousarray(d["faces"],dtype="i")
    if len(v)<3 or len(f)<1 or f.min()<0 or f.max()>=len(v) or not np.isfinite(v).all():
        raise ValueError("Invalid source geometry")
    return trimesh.Trimesh(v,f,process=False)


def scene(mesh):
    s=rtcore_scene.EmbreeScene()
    # Keep TriangleMesh alive with the scene for every ray query.
    geom=TriangleMesh(s,np.ascontiguousarray(mesh.vertices,dtype="f"),
                      np.ascontiguousarray(mesh.faces,dtype="i"))
    return s,geom


def weld(mesh):
    v=np.ascontiguousarray(mesh.vertices,dtype=np.float32)
    ids,inv=np.unique(v,axis=0,return_inverse=True)
    f=np.asarray(inv.reshape(-1)[mesh.faces],dtype="i")
    result=trimesh.Trimesh(ids,f,process=False)
    result.update_faces(result.unique_faces()&result.nondegenerate_faces(height=max(result.extents)*1e-8))
    result.remove_unreferenced_vertices()
    return result


def component_labels(mesh):
    # Connected through vertices, not only manifold edges. An uncertain join
    # is intentionally kept together rather than guessed to be interior.
    connect=trimesh.graph.connected_component_labels(mesh.edges,node_count=len(mesh.vertices))
    return np.asarray(connect)[mesh.faces[:,0]]


def visible_points(s,points,directions,dist,tolerance):
    points=np.ascontiguousarray(points,dtype="f")
    directions=np.broadcast_to(np.asarray(directions,dtype="f"),points.shape).copy()
    output=s.run(np.ascontiguousarray(points+directions*dist,dtype="f"),-directions,output=1)
    # A numerical miss is uncertainty, not evidence that a shell can be deleted.
    return (output["primID"]<0)|(output["tfar"]>=dist-tolerance)


def visible_faces(mesh,s,ids,samples=((1/3,1/3,1/3),),directions=DIRS,include_normals=True):
    ids=np.asarray(ids,dtype="i")
    found=np.zeros(len(ids),bool)
    dist=float(np.linalg.norm(mesh.extents))*2
    tol=max(mesh.extents)*3e-6
    tri=np.ascontiguousarray(mesh.vertices[mesh.faces[ids]],dtype="f")
    # Process only unseen faces on each successive direction or barycentric sample.
    for bary in samples:
        points=np.einsum("i,nij->nj",np.asarray(bary,dtype="f"),tri)
        for direction in directions:
            pending=np.flatnonzero(~found)
            for batch in np.array_split(pending,max(1,(len(pending)+65535)//65536)):
                if len(batch):
                    found[batch]=visible_points(s,points[batch],direction,dist,tol)
            if found.all():return found
        if include_normals:
            for sign in (-1,1):
                pending=np.flatnonzero(~found)
                for batch in np.array_split(pending,max(1,(len(pending)+65535)//65536)):
                    if len(batch):
                        found[batch]=visible_points(s,points[batch],
                            mesh.face_normals[ids[batch]].astype("f")*sign,dist,tol)
    return found


def heldout_surface_equal(before,after,dirs,side=320):
    """External rays from unused directions must see the same surface depths."""
    s1,g1=scene(before); s2,g2=scene(after)
    center=before.bounds.mean(0)
    width=float(np.linalg.norm(before.extents))*1.1
    y,x=np.mgrid[:side,:side]
    plane=np.c_[(x.ravel()+.5)/side-.5,.5-(y.ravel()+.5)/side,np.ones(side*side)]
    count=0
    for d in dirs:
        up=np.array([0,1,0]) if abs(d[1])<.9 else np.array([1,0,0])
        right=unit(np.cross(up,d))
        cam=np.stack([right,np.cross(d,right),d])
        pos=np.ascontiguousarray(center+width*(plane@cam),dtype="f")
        fwd=np.tile(-d,(len(pos),1)).astype("f")
        a=s1.run(pos,fwd,output=1); b=s2.run(pos,fwd,output=1)
        va=a["primID"]>=0; vb=b["primID"]>=0
        if not np.array_equal(va,vb) or np.any(abs(a["tfar"][va]-b["tfar"][va])>width*3e-6):
            return False,count
        count+=int(va.sum())
    return True,count


def remove_hidden_shells(mesh):
    """Remove only detached components with no direct external visibility.

    Every possible removal receives a second pass of barycentric samples and
    random held-out views. Connected exterior surfaces are never deleted.
    """
    t=time.monotonic()
    clean=weld(mesh)
    labels=component_labels(clean)
    comps,labels=np.unique(labels,return_inverse=True)
    if len(comps)==1:
        return clean,dict(before=len(mesh.faces),after=len(clean.faces),components=1,
                          removed_components=0,holdout_hits=0,seconds=time.monotonic()-t)
    s,g=scene(clean)
    ids=np.arange(len(clean.faces),dtype="i")
    visible=visible_faces(clean,s,ids)
    keep=np.bincount(labels,weights=visible,minlength=len(comps))>0
    if not keep.any():
        return clean,dict(before=len(mesh.faces),after=len(clean.faces),components=len(comps),
                          removed_components=0,holdout_hits=0,seconds=time.monotonic()-t)
    suspects=ids[~keep[labels]]
    if len(suspects):
        extra=visible_faces(clean,s,suspects,
            samples=((.6,.2,.2),(.2,.6,.2),(.2,.2,.6)))
        keep[labels[suspects[extra]]]=True
    # Guard against visibility sampling failure and huge unexpected removals.
    keep_faces=keep[labels]
    removed_area=float(clean.area_faces[~keep_faces].sum()/max(clean.area,1e-12))
    if removed_area>.30 or not keep_faces.any():
        keep[:]=True
        keep_faces=keep[labels]
        removed_area=0.
    candidate=clean.copy()
    candidate.update_faces(keep_faces)
    candidate.remove_unreferenced_vertices()
    hits=0
    if not keep_faces.all():
        rng=np.random.default_rng(2026)
        agree,hits=heldout_surface_equal(clean,candidate,unit(rng.normal(size=(12,3))))
        if not agree:
            candidate=clean
            keep[:]=True
            removed_area=0.
    return candidate,dict(before=len(mesh.faces),after=len(candidate.faces),
        removed=len(clean.faces)-len(candidate.faces),components=len(comps),
        removed_components=int((~keep).sum()),removed_area_pct=100*removed_area,
        holdout_hits=hits,seconds=time.monotonic()-t)


def preclean(folder):
    mesh,stats=remove_hidden_shells(mesh_npz(folder/"raw.npz"))
    tmp=folder/"raw-clean.tmp.glb"
    mesh.export(tmp)
    tmp.replace(folder/"raw-clean.glb")
    atomic_json(folder/"raw-clean.json",stats)


def moderate_reduce(mesh,tolerance=.00023):
    # Use the same pinned CPU meshopt implementation as Pixie's selective
    # reducer, but compute normals in bounded batches for the dense V3 master.
    if hashlib.sha256(MESHOPT.read_bytes()).hexdigest()!=MESHOPT_HASH:
        raise ValueError("meshoptimizer digest mismatch")
    v=np.ascontiguousarray(mesh.vertices,dtype="f")
    f=np.ascontiguousarray(mesh.faces,dtype="I")
    if len(f)<=180000:
        return trimesh.Trimesh(v,f.astype("i"),process=False),0.
    norm=np.zeros_like(v)
    for indices in np.array_split(f,max(1,(len(f)+99999)//100000)):
        a,b,d=v[indices].transpose(1,0,2)
        n=np.cross(b-a,d-a)
        for ids in indices.T:np.add.at(norm,ids,n)
    norm=np.ascontiguousarray(unit(norm),dtype="f")
    fn=c.CDLL(str(MESHOPT)).meshopt_simplifyWithAttributes
    P,Z=c.c_void_p,c.c_size_t
    fn.restype=Z
    fn.argtypes=[P,P,Z,P,Z,Z,P,Z,P,Z,P,Z,c.c_float,c.c_uint,P]
    weights=np.full(3,.01,dtype="f")
    out=np.empty_like(f)
    error=c.c_float()
    count=fn(out.ctypes.data,f.ctypes.data,f.size,v.ctypes.data,len(v),12,
             norm.ctypes.data,12,weights.ctypes.data,3,None,0,tolerance,0,c.byref(error))
    if not 3<=count<=f.size or count%3 or not 0<=error.value<=tolerance+1e-6:
        raise ValueError("V3 moderate reducer returned invalid geometry")
    ids,inverse=np.unique(out.reshape(-1)[:count],return_inverse=True)
    result=trimesh.Trimesh(v[ids],inverse.reshape(-1,3).astype("i"),process=False)
    result.update_faces(result.nondegenerate_faces(height=max(result.extents)*1e-8))
    result.remove_unreferenced_vertices()
    return result,float(error.value)


def moderate(folder):
    t=time.monotonic()
    master=load_static(folder/"master.glb")
    low,error=moderate_reduce(master)
    # Dense source beyond the native bake budget is allowed one bounded
    # relaxation, rather than blindly deleting a fixed fraction of faces.
    if len(low.faces)>800000:
        low,error=moderate_reduce(master,.00035)
    if len(low.faces)>900000:
        raise ValueError("V3 high-resolution source is too dense for this local workflow")
    write_npz(folder/"moderate.npz",vertices=low.vertices.astype("f"),faces=low.faces.astype("i"))
    atomic_json(folder/"moderate.json",dict(before=len(master.faces),after=len(low.faces),
                 error=error,seconds=time.monotonic()-t))


def postclean(folder):
    high,stats=remove_hidden_shells(mesh_npz(folder/"moderate.npz"))
    write_npz(folder/"high-clean.npz",vertices=high.vertices.astype("f"),faces=high.faces.astype("i"))
    atomic_json(folder/"high-clean.json",stats)


def selective_reduce(folder,height):
    from surface_reduce import selective
    source=mesh_npz(folder/"high-clean.npz")
    if not .01<=height<=50 or np.ptp(source.vertices[:,1])<=1.e-9:
        raise ValueError("Invalid requested height")
    if len(source.faces)>12000:
        points,faces,protected=selective(source)
        if np.max(abs(np.ptp(points,axis=0)/np.maximum(source.extents,1e-9)-1))>.02:
            raise ValueError("Selective simplification changed object's bounds")
    else:
        points,faces,protected=source.vertices.copy(),source.faces.copy(),0
    origin=(points.min(0)+points.max(0))/2; origin[1]=points[:,1].min()
    scale=height/np.ptp(points[:,1])
    points=(points-origin)*scale
    high=(source.vertices-origin)*scale
    low=trimesh.Trimesh(points,faces,process=False)
    low.vertex_normals
    # Float32 is the physical glTF representation. Keep the high and low
    # aligned to exactly the same origin and scale for native normal baking.
    write_npz(folder/"low.npz",vertices=low.vertices.astype("f"),faces=low.faces.astype("i"),
              normals=low.vertex_normals.astype("f"))
    write_npz(folder/"high.npz",vertices=high.astype("f"),faces=source.faces.astype("i"))
    atomic_json(folder/"low.json",dict(before=len(source.faces),after=len(faces),
                protected_vertices=protected,height=height))


def _pack_charts(raw,labels,visible):
    _,labels=np.unique(labels,return_inverse=True)
    offset=int(labels.max())+1
    lab=np.repeat(labels,3)
    uv=raw.reshape(-1,2).astype(float).copy()
    mn=np.full((offset,2),np.inf);mx=-mn
    np.minimum.at(mn,lab,uv);np.maximum.at(mx,lab,uv)
    uv-=mn[lab]
    weight=np.zeros(offset)
    np.maximum.at(weight,labels,visible)
    weight=.24+.76*weight
    uv*=weight[lab,None]
    dims=(mx-mn)*weight[:,None]
    rot=dims[:,0]>dims[:,1]
    dims[rot]=dims[rot,::-1]
    uv[rot[lab]]=uv[rot[lab],::-1]*[1,-1]+np.stack([np.zeros(len(lab)),dims[lab,1]],1)[rot[lab]]
    order=np.argsort(-dims[:,1])
    def pack(scale):
        positions=np.zeros_like(dims)
        x=y=h=0
        for j in order:
            w,t=np.maximum(1,np.ceil(dims[j]*scale).astype(int))+4
            if x+w>2048:x=0;y+=h;h=0
            if y+t>2048 or w>2048:return None
            positions[j]=[x+2,y+2];x+=w;h=max(h,t)
        return positions
    lo=0.;hi=2048/max(float(dims.max()),1e-9)
    best=pack(lo)
    if best is None:raise ValueError("Too many UV islands for a 2K atlas")
    for _ in range(24):
        mid=(lo+hi)/2
        trial=pack(mid)
        if trial is None:hi=mid
        else:lo=mid;best=trial
    if lo<=0:raise ValueError("Could not pack UV")
    return ((uv*lo+best[lab])/2048).reshape(-1,3,2).astype("f")


def _uv_conflicts(uv,size=2048):
    """Report actual intersecting triangle pairs, not shared edge pixels."""
    face_count=len(uv)
    owner=np.full(size*size,-1,dtype=np.int32)
    repeated=np.zeros(size*size,bool)
    offenders=np.zeros(face_count,bool)
    faces=np.arange(face_count*3,dtype="i").reshape(-1,3)
    for ids,w,x,y in raster(uv.reshape(-1,2),faces,size):
        good=w.min(1)>1.e-6
        ids=ids[good].astype("i")
        pix=y[good]*size+x[good]
        earlier=owner[pix]
        hit=(earlier>=0)&(earlier!=ids)
        if hit.any():
            offenders[earlier[hit]]=True
            offenders[ids[hit]]=True
            repeated[pix[hit]]=True
        # Within a single raster batch, ids sharing a pixel can conflict
        # even though this pixel has not been filled by any preceding batch.
        order=np.argsort(pix,kind="stable")
        same=(pix[order][1:]==pix[order][:-1])&(ids[order][1:]!=ids[order][:-1])
        if same.any():
            left=order[:-1][same];right=order[1:][same]
            offenders[ids[left]]=True;offenders[ids[right]]=True
            repeated[pix[left]]=True
        owner[pix]=ids
    return offenders,int(repeated.sum()),int((owner>=0).sum())


def uv_charts(mesh):
    """Planar charts split by face orientation, connectivity and visibility,
    with bounded refinement only where actual chart overlap is detected.
    """
    axes=np.vstack([np.eye(3),-np.eye(3)])
    n=mesh.vertex_normals[mesh.faces].mean(1)
    score=(mesh.face_normals*.45+n*.55)@axes.T
    score[mesh.face_normals@axes.T<.24]=-10
    groups=score.argmax(1)
    s,g=scene(mesh)
    visible=visible_faces(mesh,s,np.arange(len(groups)),directions=axes,include_normals=False)
    adj=mesh.face_adjacency
    if len(adj):visible[adj[visible[adj].any(1)].ravel()]=True
    raw=np.zeros((len(mesh.faces),3,2),dtype="f")
    labels=np.zeros(len(mesh.faces),dtype=int)
    offset=0
    for i,axis in enumerate(axes):
        ids=np.flatnonzero(groups==i)
        if not len(ids):continue
        part=adj[(groups[adj]==i).all(1)&(visible[adj[:,0]]==visible[adj[:,1]])]
        graph=sparse.coo_matrix((np.ones(len(part)),part.T),shape=(len(groups),len(groups))).tocsr()
        _,connected=sparse.csgraph.connected_components(graph,directed=False)
        _,lab=np.unique(connected[ids],return_inverse=True)
        labels[ids]=lab+offset
        offset+=int(lab.max())+1
        u=np.roll(axis,1);v=np.cross(axis,u)
        raw[ids]=mesh.vertices[mesh.faces[ids]]@np.stack([u,v],axis=1)
    for attempt in range(4):
        uv=_pack_charts(raw,labels,visible)
        offending,overlap,filled=_uv_conflicts(uv)
        print("UV layout",attempt,int(offending.sum()),overlap,filled,flush=True)
        if filled and overlap<=max(16,.002*filled):
            return uv,visible
        # Split only triangles proven to intersect. Preserve all remaining
        # connected large charts. UV intersections cannot survive between
        # isolated bounding rectangles in the next deterministic pack.
        ids=np.flatnonzero(offending)
        if not len(ids):break
        counts=np.bincount(labels,minlength=int(labels.max())+1)
        ids=ids[counts[labels[ids]]>1]
        if not len(ids):break
        labels[ids]=int(labels.max())+1+np.arange(len(ids))
    raise ValueError(f"Unable to validate UV charts without overlap ({overlap}/{filled})")


def unwrap(folder):
    low=mesh_npz(folder/"low.npz")
    uv,visible=uv_charts(low)
    write_npz(folder/"uv-input.npz",vertices=low.vertices.astype("f"),faces=low.faces.astype("i"),uv=uv)
    atomic_json(folder/"uv-layout.json",dict(visible_area=float(low.area_faces[visible].sum()/low.area),
                                            faces=len(low.faces)))


def uv_finalize(folder):
    with np.load(folder/"low.npz",allow_pickle=False) as d:
        vertices=d["vertices"];faces=d["faces"];normals=d["normals"]
    with np.load(folder/"uv-packed.npz",allow_pickle=False) as d:
        uv=d["uv"]
    if uv.shape!=(len(faces),3,2) or not np.isfinite(uv).all() or uv.min()<-1e-5 or uv.max()>1.00001:
        raise ValueError("Invalid Blender UV output")
    _,overlap,filled=_uv_conflicts(uv)
    import json
    method=json.loads((folder/"uv-packed.json").read_text("utf8")).get("method","unknown")
    fallback=method=="initial"
    if not filled or overlap>max(16,.002*filled):
        with np.load(folder/"uv-input.npz",allow_pickle=False) as d:
            uv=d["uv"]
        _,overlap,filled=_uv_conflicts(uv)
        fallback=True
    if not filled or overlap>max(16,.002*filled):
        raise ValueError(f"Overlapping UV charts ({overlap}/{filled})")
    # Quantize only the deduplication key; final UVs remain float32.
    keys=np.column_stack([faces.ravel(),np.rint(uv.reshape(-1,2)*1e7).astype(np.int64)])
    _,indices,inverse=np.unique(keys,axis=0,return_index=True,return_inverse=True)
    ids=faces.ravel()[indices]
    mesh=trimesh.Trimesh(vertices[ids],inverse.reshape(-1,3).astype("i"),
                         vertex_normals=normals[ids],
                         visual=trimesh.visual.TextureVisuals(uv=uv.reshape(-1,2)[indices],
                            material=trimesh.visual.material.PBRMaterial(
                                baseColorTexture=Image.new("RGB",(4,4),(160,160,160)))),
                         process=False)
    tmp=folder/"UV.tmp.glb";mesh.export(tmp);tmp.replace(folder/"UV.glb")
    check=load_static(folder/"UV.glb")
    if len(check.faces)!=len(faces) or not np.allclose(check.visual.uv,mesh.visual.uv,atol=1e-6):
        raise ValueError("UV GLB validation failed")
    atomic_json(folder/"uv-pack.json",dict(coverage=filled/(2048**2),overlap=overlap,
                                         vertices=len(check.vertices),faces=len(check.faces),blender_fallback=fallback,blender_method=method))


def align_reference(folder):
    """Choose texture-only camera orientation by matching the source silhouette."""
    mesh=load_static(folder/"UV.glb")
    alpha=Image.open(folder/"cut.png").convert("RGBA").getchannel("A")
    alpha=alpha.point(lambda x:255 if x>=128 else 0)
    if not alpha.getbbox():raise ValueError("Missing reference foreground")
    alpha=alpha.crop(alpha.getbbox())
    sz=180
    # Preserve the reference aspect ratio in the canonical square; fit width
    # and height without clipping portrait objects.
    ar=alpha.height/alpha.width
    fit=(sz,max(1,round(sz*ar))) if ar<=1 else (max(1,round(sz/ar)),sz)
    target0=np.asarray(alpha.resize(fit))>128
    target=np.zeros((sz,sz),bool);target[:fit[1],:fit[0]]=target0
    v=np.asarray(mesh.vertices-mesh.bounds.mean(0),dtype="f")
    # Retain geometry endpoints and a consistent bounded subset of samples.
    if len(v)>60000:
        v=v[::int(np.ceil(len(v)/60000))]
    best=None
    def trial(yaw,pitch,dist):
        nonlocal best
        y,t=np.deg2rad([yaw,pitch])
        z=np.array([np.sin(y)*np.cos(t),np.sin(t),np.cos(y)*np.cos(t)])
        x=np.array([np.cos(y),0,-np.sin(y)])
        rot=np.stack([x,np.cross(z,x),z])
        q=v@rot.T
        uv=q[:,:2]*[1,-1]/(dist*mesh.extents.max()-q[:,2,None])
        uv-=uv.min(0);uv=uv/max(np.ptp(uv,axis=0).max(),1e-9)*(sz-1)
        grid=np.zeros((sz,sz),bool);xx,yy=uv.round().astype(int).clip(0,sz-1).T
        grid[yy,xx]=True
        grid=binary_fill_holes(binary_closing(grid,iterations=2))
        score=(grid&target).sum()/max(1,(grid|target).sum())
        # For symmetric shapes, prefer the front-facing canonical solution.
        score-=.006*abs(yaw)/180
        if best is None or score>best[0]:best=(score,yaw,pitch,dist,rot)
    # Reference generator favors 3/4 front views, but allow direct photo and
    # symmetric orientations rather than a hard-coded vehicle camera.
    for yaw in range(-90,91,15):
        for pitch in range(-10,36,10):
            for dist in (3.,5.,12.):trial(yaw,pitch,dist)
    _,yaw,pitch,dist,_=best
    for y in range(yaw-12,yaw+13,3):
        for p in range(pitch-8,pitch+9,4):
            trial(y,p,dist)
    np.save(folder/"rotation.npy",best[4])
    atomic_json(folder/"alignment.json",dict(score=best[0],yaw=best[1],pitch=best[2],distance=best[3]))


if __name__=="__main__":
    action,base,*args=sys.argv[1:]
    folder=Path(base)
    if action=="preclean":preclean(folder)
    elif action=="moderate":moderate(folder)
    elif action=="postclean":postclean(folder)
    elif action=="reduce":selective_reduce(folder,float(args[0]))
    elif action=="unwrap":unwrap(folder)
    elif action=="uv-finalize":uv_finalize(folder)
    elif action=="align":align_reference(folder)
    else:raise ValueError("Unknown V3 CPU stage")
