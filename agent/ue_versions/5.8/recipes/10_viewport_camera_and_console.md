# UE 5.8 — Камера вьюпорта редактора и консольные команды

Проверено тестом на UE 5.8.4.

```python
ues = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
loc, rot = ues.get_level_viewport_camera_info()                       # где сейчас камера редактора
ues.set_level_viewport_camera_info(unreal.Vector(-600, 0, 300), unreal.Rotator(pitch=-20, yaw=0, roll=0))  # всегда именованные аргументы
world = ues.get_editor_world()
unreal.SystemLibrary.execute_console_command(world, "stat fps")      # любая консольная команда
unreal.SystemLibrary.execute_console_command(world, "stat fps")      # повтор — выключить
print(loc, rot)
```
