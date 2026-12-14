# UE 5.8 — Editor viewport camera and console commands

Verified by test on UE 5.8.4.

```python
ues = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
loc, rot = ues.get_level_viewport_camera_info()                       # where the editor camera is now
ues.set_level_viewport_camera_info(unreal.Vector(-600, 0, 300), unreal.Rotator(pitch=-20, yaw=0, roll=0))  # always keyword arguments
world = ues.get_editor_world()
unreal.SystemLibrary.execute_console_command(world, "stat fps")      # any console command
unreal.SystemLibrary.execute_console_command(world, "stat fps")      # run again to turn it off
print(loc, rot)
```
