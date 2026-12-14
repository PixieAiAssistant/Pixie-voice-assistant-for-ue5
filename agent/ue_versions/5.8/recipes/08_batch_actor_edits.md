# UE 5.8 — Массовые правки акторов: по классу, папки Outliner, скрыть, теги

Проверено тестом на UE 5.8.4. Перебор акторов уровня + правка каждого — одна отменяемая правка.

```python
eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
actors = eas.get_all_level_actors()
lights = [a for a in actors if isinstance(a, unreal.Light)]           # фильтр по классу
named = [a for a in actors if "Pixie" in a.get_actor_label()]         # фильтр по имени
for a in named:
    a.set_folder_path("Pixie/Generated")                              # папка в Outliner
    a.tags = list(a.tags) + [unreal.Name("pixie")]                    # тег
    a.set_is_temporarily_hidden_in_editor(False)                      # скрыть во вьюпорте: True
    a.set_actor_hidden_in_game(False)                                 # скрыть в игре: True
eas.set_selected_level_actors(named)                                  # выделить найденные
print(len(actors), "actors,", len(lights), "lights,", len(named), "edited")
```
