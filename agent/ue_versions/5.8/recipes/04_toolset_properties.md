# UE 5.8 — Свойства из панели Details (чтение и запись)

```python
# Имена свойств в Python — snake_case: TargetArmLength -> target_arm_length, bUsePawnControlRotation -> use_pawn_control_rotation.
# unreal.ToolsetLibrary в UE 5.8 НЕ существует.
value = obj.get_editor_property("target_arm_length")
obj.modify()                                   # чтобы правку можно было отменить
obj.set_editor_property("target_arm_length", 350.0)
obj.set_editor_property("relative_rotation", unreal.Rotator(pitch=-10.0, yaw=0.0, roll=0.0))
# Не знаешь точное имя свойства — ue_api_lookup("SpringArmComponent.") покажет реальные свойства и методы.
```
