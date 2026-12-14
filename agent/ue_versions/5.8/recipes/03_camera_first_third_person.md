# UE 5.8 — First / third person camera

```python
# SpringArm: TargetArmLength 0 = first person, ~350 = third person
# No SpringArm (SideScrolling etc.) — third person via Camera RelativeLocation X = -arm_length

for comp, label in components:  # via SubobjectData (see recipe 02)
    if isinstance(comp, unreal.SpringArmComponent):
        comp.set_editor_property("target_arm_length", 0.0)  # FPS
    if isinstance(comp, unreal.CameraComponent):
        rot = comp.get_relative_rotation()
        comp.set_editor_property("relative_rotation", unreal.Rotator(pitch=0.0, yaw=rot.yaw, roll=rot.roll))

# Without a SpringArm — third person: Camera relative_location = Vector(-350, 0, 70)

# Blueprint (permanent): edit the SCS template + compile_blueprint + save
```
