"""Geometry Script stage, executed inside the same project-bound import as the GLB."""

NATIVE_BAKE = r"""
def _pixie_native_normal(mesh, editor, source, dest, material):
    import struct, math
    u = unreal
    version = u.SystemLibrary.get_engine_version().split(".")
    if version[:2] not in [v.split(".") for v in pixie_native_versions]:
        return "external:unsupported_engine"
    if not all(hasattr(u, k) for k in ("GeometryScript_Bake", "GeometryScript_Normals",
                                        "GeometryScript_MeshEdits", "GeometryScriptSimpleMeshBuffers")):
        return "external:geometry_script_unavailable"
    if not isinstance(material, u.MaterialInstanceConstant):
        return "external:material"
    values = material.get_editor_property("texture_parameter_values")
    slots = [v for v in values if v.parameter_value and
             v.parameter_value.get_editor_property("compression_settings") == u.TextureCompressionSettings.TC_NORMALMAP]
    if len(slots) != 1 or not material.get_path_name().startswith(dest + "/"):
        return "external:normal_slot"
    parameter = slots[0].parameter_info.name
    original = slots[0].parameter_value
    lib = u.GeometryScript_Normals
    arrays = u.GeometryScript_List
    def validate(dm):
        _, xs, ys, ok, gaps = lib.get_mesh_per_vertex_tangents(dm,False)
        if not ok or gaps:
            return False
        def vectors(arr):
            return [(v.x,v.y,v.z) for v in arrays.convert_vector_list_to_array(arr)]
        def valid(a,b):
            return (.9 < sum(x*x for x in a) < 1.1 and .9 < sum(x*x for x in b) < 1.1
                    and abs(sum(x*y for x,y in zip(a,b))) < .025)
        x,y = vectors(xs),vectors(ys)
        if not x or len(x)!=len(y) or not all(valid(a,b) for a,b in zip(x,y)):
            return False
        corners = getattr(lib,"get_mesh_per_corner_tangent_element_i_ds",None)
        if corners is None:
            corners = getattr(lib,"get_mesh_per_corner_tangent_element_ids",None)
        if corners and hasattr(lib,"get_mesh_tangent_element_values"):
            _, tx, ty, ok, _ = lib.get_mesh_tangent_element_values(dm)
            _, ix, iy, mapped, gaps = corners(dm)
            if not ok or not mapped or gaps:
                return False
            x,y = vectors(tx),vectors(ty)
            ia,ib = arrays.convert_triangle_list_to_array(ix),arrays.convert_triangle_list_to_array(iy)
            if len(ia)!=dm.get_triangle_count() or len(ia)!=len(ib):
                return False
            for a,b in zip(ia,ib):
                for i,j in ((a.x,b.x),(a.y,b.y),(a.z,b.z)):
                    if i<0 or j<0 or i>=len(x) or j>=len(y) or not valid(x[i],y[j]):
                        return False
        return True

    if os.path.getsize(source)>26000000 or editor.get_num_uv_channels(mesh,0)<1:
        return "external:limits"
    with open(source,"rb") as stream:
        magic,nv,nf=struct.unpack("<4sII",stream.read(12))
        if (magic!=b"PXH1" or not 3<=nv<=600000 or not 1<=nf<=900000
                or os.path.getsize(source)!=12+nv*24+nf*12):
            return "external:source_format"
        def read_vectors():
            result=[]
            for v in struct.iter_unpack("<fff",stream.read(12*nv)):
                if not all(math.isfinite(x) and abs(x)<1.e6 for x in v):
                    raise ValueError("Invalid source vector")
                result.append(u.Vector(*v))
            return result
        buffers=u.GeometryScriptSimpleMeshBuffers()
        buffers.vertices=read_vectors()
        buffers.normals=read_vectors()
        indices=[]
        for tri in struct.iter_unpack("<III",stream.read(12*nf)):
            if max(tri)>=nv:
                return "external:indices"
            indices.append(u.IntVector(*tri))
        buffers.triangles=indices
        del indices
    high=u.DynamicMesh()
    u.GeometryScript_MeshEdits.append_buffers_to_mesh(high,buffers)
    del buffers
    if not .99*nf<=high.get_triangle_count()<=nf:
        return "external:incomplete_source"
    opts=u.GeometryScriptCopyMeshFromAssetOptions()
    opts.set_editor_property("request_tangents",True)
    opts.set_editor_property("apply_build_settings",True)
    target=u.DynamicMesh()
    u.GeometryScript_AssetUtils.copy_mesh_from_static_mesh(mesh,target,opts,u.GeometryScriptMeshReadLOD())
    if not target.get_triangle_count():
        return "external:empty_target"
    basis="import"
    if not validate(target):
        tangent_options=u.GeometryScriptTangentsOptions()
        tangent_options.type=getattr(u.GeometryScriptTangentTypes,next(k for k in dir(u.GeometryScriptTangentTypes) if "FAST" in k))
        lib.compute_tangents(target,tangent_options)
        basis="fast_mikk"
        if not validate(target):
            # UV-split imports occasionally contain a few zero-length frames
            # on collapsed UV corners. Do not repair a generally broken mesh.
            _,tx,ty,ok,gaps=lib.get_mesh_per_vertex_tangents(target,False)
            _,nv,normal_ok,ngaps=lib.get_mesh_per_vertex_normals(target,False)
            x,y,n=[list(arrays.convert_vector_list_to_array(v)) for v in (tx,ty,nv)]
            if not (ok and normal_ok and not gaps and not ngaps and len(x)==len(y)==len(n)):
                return "external:invalid_tangents"
            def norm2(v):
                return v.x*v.x+v.y*v.y+v.z*v.z
            bad=[i for i in range(len(x)) if min(norm2(x[i]),norm2(y[i]))<1.e-8]
            if not bad or len(bad)>max(2,len(n)//500):
                return "external:invalid_tangents"
            for i in bad:
                a=n[i]
                if not .99<norm2(a)<1.01:
                    return "external:invalid_normal"
                t=u.Vector(-a.y,a.x,0) if abs(a.z)<.9 else u.Vector(0,-a.z,a.y)
                t=t*(1/math.sqrt(norm2(t)))
                x[i]=t
                y[i]=u.Vector(a.y*t.z-a.z*t.y,a.z*t.x-a.x*t.z,a.x*t.y-a.y*t.x)
            lib.set_mesh_per_vertex_tangents(target,arrays.convert_array_to_vector_list(x),
                                            arrays.convert_array_to_vector_list(y))
            if not validate(target):
                return "external:invalid_tangents"
            basis="fast_mikk_repaired"
    bake=u.GeometryScript_Bake
    settings=u.GeometryScriptBakeTextureOptions()
    settings.resolution=getattr(u.GeometryScriptBakeResolution,next(k for k in dir(u.GeometryScriptBakeResolution) if "2048" in k))
    extent=mesh.get_bounds().box_extent
    settings.projection_distance=max(extent.x,extent.y,extent.z)*.008
    result=bake.bake_texture(target,u.Transform(),u.GeometryScriptBakeTargetMeshOptions(),
        high,u.Transform(),u.GeometryScriptBakeSourceMeshOptions(),[bake.make_bake_type_tangent_normal()],settings)
    if not result or not result[0] or result[0].blueprint_get_size_x()!=2048 or result[0].blueprint_get_size_y()!=2048:
        return "external:empty_bake"
    # UE output already has Unreal tangent convention. Do not apply a GLB green flip.
    filename=os.path.join(os.path.dirname(source),"T_Pixie_NativeNormal.png")
    task=u.AssetExportTask()
    task.object=result[0]
    task.automated=True
    task.prompt=False
    task.filename=filename
    task.replace_identical=True
    if not u.Exporter.run_asset_export_task(task) or os.path.getsize(filename)<1024:
        return "external:export"
    task=u.AssetImportTask()
    task.automated=True
    task.destination_path=dest
    task.filename=filename
    task.replace_existing=False
    task.save=False
    at.import_asset_tasks([task])
    normal=next(o for o in task.get_objects() if isinstance(o,u.Texture2D))
    normal.set_editor_property("srgb",False)
    normal.set_editor_property("compression_settings",u.TextureCompressionSettings.TC_NORMALMAP)
    normal.set_editor_property("flip_green_channel",False)
    if not eal.save_loaded_asset(normal,False):
        return "external:save_texture"
    mel=u.MaterialEditingLibrary
    try:
        if not mel.set_material_instance_texture_parameter_value(material,parameter,normal):
            raise RuntimeError("normal assignment failed")
        mel.update_material_instance(material)
        if (mel.get_material_instance_texture_parameter_value(material,parameter)!=normal
                or not eal.save_loaded_asset(material,False)):
            raise RuntimeError("native material save failed")
    except Exception:
        mel.set_material_instance_texture_parameter_value(material,parameter,original)
        mel.update_material_instance(material)
        eal.save_loaded_asset(material,False)
        raise
    return "native:"+basis+":"+normal.get_path_name()
"""
