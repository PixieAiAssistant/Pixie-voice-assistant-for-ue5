# UE 5.8 — Mesh in the level: cube/sphere, scale, material

Verified by test on UE 5.8.4. Engine basic shapes: /Engine/BasicShapes/Cube, Sphere, Cylinder, Cone, Plane.

```python
eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
mesh = unreal.EditorAssetLibrary.load_asset("/Engine/BasicShapes/Cube")
actor = eas.spawn_actor_from_object(mesh, unreal.Vector(200, 0, 50), unreal.Rotator(0, 0, 0))
actor.set_actor_label("Pixie_Cube")
actor.set_actor_scale3d(unreal.Vector(2.0, 2.0, 0.5))
smc = actor.static_mesh_component
# Material in slot 0 (get the path from ue_find_assets class_filter=Material):
mat = unreal.EditorAssetLibrary.load_asset("/Engine/BasicShapes/BasicShapeMaterial")
smc.set_material(0, mat)
smc.set_editor_property("mobility", unreal.ComponentMobility.MOVABLE)
print(actor.get_actor_label(), actor.get_actor_scale3d(), smc.get_material(0).get_name())
```
