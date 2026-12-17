# UE 5 — Details panel properties (read and write)

```python
# Property names in Python are snake_case: TargetArmLength -> target_arm_length, bUsePawnControlRotation -> use_pawn_control_rotation.
# Newer UE 5.8 builds have unreal.ToolsetLibrary (older versions do not), but its set_object_properties returns success and silently
# zeroes FColor/Color values (LightColor [255, 200, 100] -> [0, 0, 0]). Set colours through get/set_editor_property
# with keyword arguments: unreal.Color(r=255, g=200, b=100, a=255). Prefer the ue_set_property tool, which verifies the value.
value = obj.get_editor_property("target_arm_length")
obj.modify()                                   # so the edit can be undone
obj.set_editor_property("target_arm_length", 350.0)
obj.set_editor_property("relative_rotation", unreal.Rotator(pitch=-10.0, yaw=0.0, roll=0.0))
# Not sure about the exact property name? ue_api_lookup("SpringArmComponent.") lists the real properties and methods.
```
