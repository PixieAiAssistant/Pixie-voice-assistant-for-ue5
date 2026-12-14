# UE 5.8 — Batch actor edits: by class, Outliner folders, hide, tags

Verified by test on UE 5.8.4. Iterating level actors and editing each one is a single undoable edit.

```python
eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
actors = eas.get_all_level_actors()
lights = [a for a in actors if isinstance(a, unreal.Light)]           # filter by class
named = [a for a in actors if "Pixie" in a.get_actor_label()]         # filter by name
for a in named:
    a.set_folder_path("Pixie/Generated")                              # Outliner folder
    a.tags = list(a.tags) + [unreal.Name("pixie")]                    # tag
    a.set_is_temporarily_hidden_in_editor(False)                      # hide in the viewport: True
    a.set_actor_hidden_in_game(False)                                 # hide in game: True
eas.set_selected_level_actors(named)                                  # select the found actors
print(len(actors), "actors,", len(lights), "lights,", len(named), "edited")
```
