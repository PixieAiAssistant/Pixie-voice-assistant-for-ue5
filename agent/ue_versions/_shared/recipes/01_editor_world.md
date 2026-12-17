# UE 5 — Editor world

```python
# CORRECT (every UE 5 version):
ues = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
world = ues.get_editor_world()

# PIE / game:
game_world = ues.get_game_world()

# WRONG (deprecated; removed in 5.8):
# unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_editor_world()
```
