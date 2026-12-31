"""Orthographic normal views and visibility-aware reprojection into a shared UV atlas."""
from pathlib import Path
import numpy as np
from PIL import Image
import trimesh
from scipy.ndimage import distance_transform_edt
from embreex import rtcore_scene
from embreex.mesh_construction import TriangleMesh
from bake_static import raster, unit


def cameras(count=6):
    for forward, up in [((0,0,1),(0,1,0)), ((1,0,0),(0,1,0)), ((-1,0,0),(0,1,0)),
                        ((0,0,-1),(0,1,0)), ((0,1,0),(0,0,-1)), ((0,-1,0),(0,0,1))]:
        yield np.array([np.cross(up,forward),up,forward],dtype='f')


    if count==10:
        for x,y,z in [(1,.6,1),(-1,-.6,1),(-1,.6,-1),(1,-.6,-1)]:
            f=unit(np.array([x,y,z],float))
            right=unit(np.cross([0,1,0],f))
            yield np.array([right,np.cross(f,right),f],dtype="f")

def camera_widths(mesh, count):
    """Fit the complete projected silhouette with at least 5% margin on every edge."""
    delta = mesh.vertices - mesh.bounds.mean(0)
    base = mesh.extents.max() * 1.14
    return np.array([max(base, np.abs(delta @ cam[:2].T).max() / .45)
                     for cam in cameras(count)])


def render(mesh, folder, size=384, textured=False):
    count=6 if textured or size<768 else 10
    scene = rtcore_scene.EmbreeScene()
    geometry = TriangleMesh(scene,mesh.vertices.astype("f"),mesh.faces.astype("i"))
    center = mesh.bounds.mean(0)
    widths = camera_widths(mesh, count)
    y,x = np.mgrid[:size,:size]
    plane = np.column_stack([(x.ravel()+.5)/size-.5,.5-(y.ravel()+.5)/size,np.ones(size*size)])
    depths = []
    for i, cam in enumerate(cameras(count)):
        width = widths[i]
        origin = center + width*(plane@cam)
        result = scene.run(origin.astype("f"),np.tile(-cam[2],(len(origin),1)),output=1)
        idx = result["primID"]
        valid = idx >= 0
        u,v = result["u"][valid],result["v"][valid]
        normals = unit(np.einsum("ni,nij->nj",np.column_stack([1-u-v,u,v]),
                       mesh.vertex_normals[mesh.faces[idx[valid]]]))
        out = np.zeros((len(origin),4),np.uint8)
        out[valid,:3] = np.uint8(np.clip(normals*.5+.5,0,1)*255)
        out[valid,3] = 255
        Image.fromarray(out.reshape(size,size,4)).save(folder/f"normal_{i}.png")
        if textured:
            uv = np.einsum("ni,nij->nj",np.column_stack([1-u-v,u,v]),
                           mesh.visual.uv[mesh.faces[idx[valid]]])
            tex = np.asarray(mesh.visual.material.baseColorTexture.convert("RGB"))
            tu,tv = uv.T
            rgb = tex[np.int32((1-tv)*len(tex)).clip(0,len(tex)-1),np.int32(tu*tex.shape[1]).clip(0,tex.shape[1]-1)]
            albedo = np.full((len(origin),3),255,np.uint8)
            albedo[valid] = rgb
            Image.fromarray(albedo.reshape(size,size,3)).save(folder/f"color_{i}.png")
        depths.append(np.where(valid,1-result["tfar"]/width,-2).reshape(size,size))
    # Keep full attention within the measured envelope, including a dense reference.
    if count==10:
        from scipy.ndimage import maximum_filter
        tokens=0
        for i in range(count):
            alpha=np.asarray(Image.open(folder/f"normal_{i}.png"))[:,:,3]
            tokens+=int(maximum_filter(alpha.reshape(size//16,16,size//16,16).max((1,3)),3).astype(bool).sum())
        if 2*tokens+(size//16)**2>30000:
            for i in range(6,count):
                (folder/f"normal_{i}.png").unlink()
            depths=depths[:6]
    np.save(folder/"widths.npy",widths[:len(depths)])
    np.save(folder/"depth.npy",np.array(depths))


def stabilize_material(data,chart):
    """Suppress isolated scalar spikes on continuous surfaces of one colour.

    Standard RGB seam correction cannot fix metalness outliers. Only touch
    a scalar when at least six neighbours in the same UV chart agree.
    """
    from scipy.ndimage import median_filter
    if data.shape[2]<5:
        return
    delta=np.array([[0,1],[1,0],[1,1],[1,-1],[0,-1],[-1,0],[-1,-1],[-1,1]])
    for channel in (3,4):
        values=data[:,:,channel]
        med=median_filter(values,3)
        y,x=np.nonzero((chart>=0)&(abs(values.astype(np.int16)-med)>40))
        for start in range(0,len(y),8192):
            i,j=y[start:start+8192],x[start:start+8192]
            yy=i[:,None]+delta[:,0]
            xx=j[:,None]+delta[:,1]
            valid=(yy>=0)&(xx>=0)&(yy<chart.shape[0])&(xx<chart.shape[1])
            yy=yy.clip(0,chart.shape[0]-1)
            xx=xx.clip(0,chart.shape[1]-1)
            valid&=chart[yy,xx]==chart[i,j,None]
            valid&=np.abs(data[yy,xx,:3].astype(np.int16)-data[i,j,None,:3]).max(2)<22
            valid&=np.abs(values[yy,xx].astype(np.int16)-med[i,j,None])<24
            mask=valid.sum(1)>=6
            values[i[mask],j[mask]]=med[i[mask],j[mask]]


def project(mesh, folder, images, size=2048, padding_atlas=None):
    depth = np.load(folder/"depth.npy",allow_pickle=False)
    res = depth.shape[-1]
    count=len(depth)
    center = mesh.bounds.mean(0)
    width = mesh.extents.max()*1.14
    widths = np.load(folder/"widths.npy",allow_pickle=False) if (folder/"widths.npy").exists() else np.full(count,width)
    masks = np.stack([np.asarray(Image.open(folder/f"normal_{i}.png"))[:,:,3]>0 for i in range(count)])
    edge=np.stack([np.clip(distance_transform_edt(m)/3,.02,1)*m for m in masks])
    corroborate(images,depth,widths,edge,folder)
    # Estimate bounded view offsets only on pairs observing the same surface.
    samples=[]
    good=[]
    pts=mesh.triangles_center-center
    for i,cam in enumerate(cameras(count)):
        a,b,z=(pts@cam.T).T/widths[i]
        ix=((a+.5)*res).astype(int).clip(0,res-1)
        iy=((.5-b)*res).astype(int).clip(0,res-1)
        good.append((abs(depth[i,iy,ix]-z)<1/res)&(mesh.face_normals@cam[2]>.35)&(edge[i,iy,ix]>.9))
        samples.append(images[i,iy,ix].astype(float))
    mat=list(np.eye(count)*.45)
    rhs=list(np.zeros((count,images.shape[-1])))
    mat[0]*=10
    for i in range(count):
        for j in range(i):
            both=good[i]&good[j]
            diff=samples[j][both]-samples[i][both]
            diff=diff[np.max(abs(diff[:,:3]),axis=1)<50]
            if len(diff)>45:
                mat.append(np.eye(count)[i]-np.eye(count)[j])
                rhs.append(np.median(diff,axis=0))
    offset=np.linalg.lstsq(mat,rhs,rcond=None)[0].clip(-12,12)
    images=np.clip(images.astype(np.float32)+offset[:,None,None,:].astype(np.float32),0,255)
    colors = np.zeros((size,size,images.shape[-1]),np.float32)
    coverage = np.zeros((size,size),bool)
    used = np.zeros_like(coverage)
    for ids,w,x,y in raster(mesh.visual.uv,mesh.faces,size):
        tri = mesh.faces[ids]
        p = (np.einsum("ni,nij->nj",w,mesh.vertices[tri])-center)
        n = unit(np.einsum("ni,nij->nj",w,mesh.vertex_normals[tri]))
        num = np.zeros((len(x),images.shape[-1]))
        den = np.zeros((len(x),1))
        for i,cam in enumerate(cameras(count)):
            a,b,z = (p@cam.T).T/widths[i]
            fx,fy=(a+.5)*res-.5,(.5-b)*res-.5
            cosine=n@cam[2]
            facing=np.maximum(0,cosine)**5
            # Preserve the canonical front view only on well-facing surfaces.
            if i==0:
                facing*=1+45*np.clip((cosine-.42)/.3,0,1)**2
            for dx,dy in [(0,0),(1,0),(0,1),(1,1)]:
                ix=(np.floor(fx).astype(int)+dx).clip(0,res-1)
                iy=(np.floor(fy).astype(int)+dy).clip(0,res-1)
                err=abs(depth[i,iy,ix]-z)*res
                visible=np.clip((2.2-err)*1.5,0,1)
                weight=facing*visible*np.maximum(0,1-abs(fx-ix))*np.maximum(0,1-abs(fy-iy))*edge[i,iy,ix]
                num+=weight[:,None]*images[i,iy,ix]
                den+=weight[:,None]
        colors[y,x] = num/np.maximum(den,1e-8)
        coverage[y,x] = True
        used[y,x] = den[:,0]>.0001
    fraction = used.sum()/max(1,coverage.sum())
    if fraction < .6:
        raise ValueError(f"Insufficient visible atlas coverage {fraction:.1%}")
    if padding_atlas is not None:
        # Optional high-resolution colour pass. Reuse the filled base atlas
        # for padding and unseen surfaces instead of building a second KD tree.
        if colors.shape!=padding_atlas.shape or colors.shape[2]!=3:
            raise ValueError("Expected matching RGB padding atlas")
        output=padding_atlas.copy()
        for start in range(0,size,128):
            rows=slice(start,start+128)
            mask=used[rows]
            output[rows][mask]=np.clip(colors[rows][mask],0,255).astype(np.uint8)
        return correct_color_seams(mesh,output),float(fraction)
    # Restrict hole filling to the nearest observed surface in 3D, then pad UV islands.
    if (~used & coverage).any():
        from scipy.spatial import cKDTree
        norm=np.zeros((size,size,3),np.float32)
        pos = np.zeros((size,size,3),np.float32)
        # UV-split vertices identify contiguous islands. Keep small holes on
        # their own surface before considering nearby folds in world space.
        labels = trimesh.graph.connected_component_labels(mesh.edges)
        chart = np.full((size,size), -1, np.int32)
        for ids,w,x,y in raster(mesh.visual.uv,mesh.faces,size):
            chart[y,x] = labels[mesh.faces[ids,0]]
            norm[y,x]=unit(np.einsum("ni,nij->nj",w,mesh.vertex_normals[mesh.faces[ids]]))
            pos[y,x] = np.einsum("ni,nij->nj",w,mesh.vertices[mesh.faces[ids]])
        missing = ~used & coverage
        my,mx = np.nonzero(missing)
        sy,sx = distance_transform_edt(~used,return_indices=True,return_distances=False)[:,my,mx]
        local = ((chart[my,mx] == chart[sy,sx])
                 & ((norm[my,mx]*norm[sy,sx]).sum(1) > .65)
                 & (np.linalg.norm(pos[my,mx]-pos[sy,sx],axis=1) < width*.012))
        colors[my[local],mx[local]] = colors[sy[local],sx[local]]
        missing[my[local],mx[local]] = False
        # Query several spatial neighbours and reject opposite-facing surfaces.
        tree=cKDTree(pos[used])
        obs=norm[used]
        query=pos[missing]
        query_n=norm[missing]
        near=np.empty(len(query),dtype=int)
        for start in range(0,len(query),16384):
            sl=slice(start,start+16384)
            dist,idx=tree.query(query[sl],k=list(range(1,min(8,len(obs))+1)))
            penalty=1-(obs[idx]*query_n[sl,None]).sum(-1)
            near[sl]=idx[np.arange(len(idx)),(dist+penalty*width*.008).argmin(1)]
        colors[missing] = colors[used][near]
        del tree,obs,query,query_n,pos

    pad = tuple(distance_transform_edt(~coverage,return_indices=True,return_distances=False))
    data = np.uint8(np.clip(colors[pad],0,255))
    if (~used & coverage).any() and data.shape[2]>=5:
        stabilize_material(data,chart)
        data[:,:,3:]=data[:,:,3:][pad]
    # Seam equalization is a colour correction. Applying its iterative
    # residuals to roughness and metal masks introduces isolated highlights.
    return correct_color_seams(mesh, data),float(fraction)


def correct_color_seams(mesh, data):
    if data.shape[2] >= 3:
        data[:,:,:3] = reconcile(mesh, data[:,:,:3].copy(), max_difference=32)
    return data


def reconcile(mesh,data, *, max_difference=None):
    """Match duplicate UV edges by position. Restrict changes to seam texels."""
    uv=mesh.visual.uv
    _,idx=np.unique(mesh.vertices,axis=0,return_inverse=True)
    e=mesh.edges
    e=e[np.arange(len(e))[:,None],np.argsort(idx[e],axis=1)]
    pairs=trimesh.grouping.group_rows(idx[e],require_count=2)
    if not len(pairs):
        return data
    edges=uv[e[pairs]]
    edges=edges[np.max(abs(edges[:,0]-edges[:,1]),axis=(1,2))>1e-5]
    if not len(edges):
        return data
    points=(edges*[1,-1]+[0,1])*len(data)-.5
    steps=np.ceil(np.linalg.norm(points[:,:,1]-points[:,:,0],axis=2).max(1)*1.5).astype(int).clip(1)
    ids=np.repeat(np.arange(len(steps)),steps)
    t=((np.arange(len(ids))-(steps.cumsum()-steps)[ids]+.5)/steps[ids])[:,None,None]
    xy=points[ids,:,0]*(1-t)+points[ids,:,1]*t
    lo=np.floor(xy).astype(int)
    offsets=np.array([[0,0],[1,0],[0,1],[1,1]])
    ix=(lo[:,:,None]+offsets).clip(0,len(data)-1)
    w=(1-abs(xy[:,:,None]-ix)).prod(axis=-1)
    flat=(ix[...,1]*len(data)+ix[...,0])
    unique,inv=np.unique(flat,return_inverse=True)
    inv=inv.reshape(flat.shape)
    pixels=data.reshape(-1,data.shape[-1])
    v=pixels[unique].astype('f')
    weight=np.bincount(inv.ravel(),weights=w.ravel()).clip(.5)
    for _ in range(3):
        value=(v[inv]*w[...,None]).sum(axis=2)
        adjustment=value.mean(1,keepdims=True)-value
        if max_difference is not None:
            # Do not pull highlights or paint across a material boundary.
            mismatch = np.max(np.abs(value[:,0] - value[:,1]),axis=1)
            adjustment[mismatch > max_difference] = 0
        for c in range(v.shape[1]):
            v[:,c]+=np.bincount(inv.ravel(),weights=(w*adjustment[:,:,c,None]).ravel())/weight
    pixels[unique]=np.clip(v+.5,0,255).astype(np.uint8)
    return data


def corroborate(images,depth,widths,edge,folder):
    """Correct small isolated outliers on flat faces only with two independent witnesses."""
    if len(images)!=10:
        return
    from scipy.ndimage import minimum_filter, label, binary_closing
    cams=list(cameras(10))
    size=depth.shape[-1]
    radius=max(4,round(size*.036))
    for i,cam in enumerate(cams[:6]):
        norm=np.asarray(Image.open(folder/f"normal_{i}.png"))[:,:,:3].astype(np.float32)/127.5-1
        # The source and a ring around it must be on the same flat face.
        facing=norm@cam[2]
        flat=(minimum_filter(facing,7)>.96)&(edge[i]>.99)
        xy=np.where(flat)
        y,x=xy
        if not len(y):
            continue
        src=images[i]
        # Opposite sides of the feature must agree on the underlying colour.
        l=src[y,(x-radius).clip(0,size-1),:3].astype(float)
        r=src[y,(x+radius).clip(0,size-1),:3].astype(float)
        cand=(np.abs(l-r).max(1)<25)&(np.abs(src[y,x,:3]-(l+r)*.5).max(1)>42)
        y,x=y[cand],x[cand]
        if not len(y):
            continue
        a=np.arange(8)*np.pi/4
        yy=(y[:,None]+np.rint(radius*np.sin(a)).astype(int)).clip(0,size-1)
        xx=(x[:,None]+np.rint(radius*np.cos(a)).astype(int)).clip(0,size-1)
        ring=src[yy,xx].astype(float)
        mid=np.median(ring,axis=1)
        same=(np.abs(ring[:,:,:3]-mid[:,None,:3]).max(2)<22)
        same&=(np.linalg.norm(norm[yy,xx]-norm[y,x][:,None],axis=2)<.06)
        keep=same.sum(1)>=7
        pts=np.column_stack([(x+.5)/size-.5,.5-(y+.5)/size,depth[i,y,x]])@cam*widths[i]
        votes=np.zeros(len(y),int)
        for j,other in enumerate(cams[6:],6):
            if other[2]@cam[2]<.3:
                continue
            u,v,z=(pts@other.T).T/widths[j]
            cx=np.clip(((u+.5)*size).astype(int),0,size-1)
            cy=np.clip(((.5-v)*size).astype(int),0,size-1)
            visible=(abs(depth[j,cy,cx]-z)<2/size)&(edge[j,cy,cx]>.99)
            votes+=visible&(np.abs(images[j,cy,cx,:3]-mid[:,:3]).max(1)<46)
        # Decide per component so an uncertain mark is never partially replaced.
        possible=np.zeros_like(flat)
        possible[y[keep],x[keep]]=True
        groups,total=label(binary_closing(possible,iterations=2))
        if total==0:
            continue
        ids=groups[y,x]
        area=np.bincount(groups.ravel())
        matches=np.bincount(ids[keep & (votes>=2)],minlength=total+1)
        accept=(matches>=.55*area)&(area>=radius**2/6)&(area<radius**2*1.6)
        accept[0]=False
        for group in np.flatnonzero(accept):
            rows,cols=np.where(groups==group)
            if np.ptp(rows)>radius or np.ptp(cols)>radius:
                continue
            # Leave fine wear, scratches and scattered marks untouched.
            if area[group] < .65*(np.ptp(rows)+1)*(np.ptp(cols)+1):
                continue
            # Feather a narrow boundary with actual observations. Preserve the local grain.
            radius_px=max(2,size//64)
            sy=slice(max(0,rows.min()-radius_px),rows.max()+radius_px+1)
            sx=slice(max(0,cols.min()-radius_px),cols.max()+radius_px+1)
            distance=distance_transform_edt(groups[sy,sx]!=group)
            ry,rx=np.where(distance<radius_px)
            yy2,xx2=ry+sy.start,rx+sx.start
            v=np.column_stack([(xx2+.5)/size-.5,.5-(yy2+.5)/size,depth[i,yy2,xx2]])@cam*widths[i]
            target=np.median(mid[ids==group],axis=0)
            samples=[]
            for j,other in enumerate(cams[6:],6):
                if other[2]@cam[2]<.3:
                    continue
                u,vv,z=(v@other.T).T/widths[j]
                cx=np.clip(((u+.5)*size).astype(int),0,size-1)
                cy=np.clip(((.5-vv)*size).astype(int),0,size-1)
                obs=images[j,cy,cx].astype(float)
                ok=(abs(depth[j,cy,cx]-z)<2/size)&(edge[j,cy,cx]>.99)
                ok&=np.abs(obs[:,:3]-target[:3]).max(1)<50
                if ok.sum()>=len(obs)*.85:
                    samples.append(np.where(ok[:,None],obs-np.median(obs[ok],axis=0),0))
            if len(samples)<2:
                continue
            alpha=np.clip((radius_px-distance[ry,rx])/(radius_px*.8),0,1)[:,None]
            alpha*=flat[yy2,xx2,None]
            fill=target+np.mean(samples,axis=0)
            src[yy2,xx2]=np.clip(src[yy2,xx2]*(1-alpha)+fill*alpha,0,255)
