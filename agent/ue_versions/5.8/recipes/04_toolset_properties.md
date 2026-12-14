# UE 5.8 — Details panel properties (read and write)

```python
# Property names in Python are snake_case: TargetArmLength -> target_arm_length, bUsePawnControlRotation -> use_pawn_control_rotation.
# unreal.ToolsetLibrary does NOT exist in UE 5.8.
value = obj.get_editor_property("target_arm_length")
obj.modify()                                   # so the edit can be undone
obj.set_editor_property("target_arm_length", 350.0)
obj.set_editor_property("relative_rotation", unreal.Rotator(pitch=-10.0, yaw=0.0, roll=0.0))
# Not sure about the exact property name? ue_api_lookup("SpringArmComponent.") lists the real properties and methods.
```
