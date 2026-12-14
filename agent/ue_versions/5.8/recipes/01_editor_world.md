# UE 5.8 — Editor world

```python
# CORRECT (5.8):
ues = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
world = ues.get_editor_world()

# PIE / game:
game_world = ues.get_game_world()

# WRONG (removed):
# unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_editor_world()
```
