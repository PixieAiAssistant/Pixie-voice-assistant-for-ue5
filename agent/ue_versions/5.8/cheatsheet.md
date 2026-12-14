UNREAL ENGINE 5.8 — КРИТИЧЕСКИЕ ПРАВИЛА API
==========================================
1. Мир редактора: unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
   НЕ используй EditorActorSubsystem.get_editor_world() — удалено в 5.8.
2. PIE-мир: UnrealEditorSubsystem.get_game_world()
3. Акторы уровня: EditorActorSubsystem (get_all_level_actors, spawn_actor_from_class, set_selected_level_actors)
4. Текущая карта: LevelEditorSubsystem.get_current_level()
5. EditorLevelLibrary — устарел, не использовать.
6. Blueprint-компоненты: get_components_by_class НЕ работает на BP-акторах!
   Используй SubobjectDataSubsystem (см. _iter_actor_components в хелперах).
7. Свойства объектов/BP: obj.get_editor_property("snake_name") / obj.modify(); obj.set_editor_property("snake_name", value).
   unreal.ToolsetLibrary в 5.8 НЕТ — не используй.
8. Blueprint CDO: unreal.get_default_object(blueprint.generated_class())
9. Компиляция BP: unreal.BlueprintEditorLibrary.compile_blueprint(bp)
10. Пути ассетов: /Game/Folder/AssetName
11. Поворот: ВСЕГДА именованные аргументы unreal.Rotator(pitch=..., yaw=..., roll=...).
    Позиционно unreal.Rotator(a, b, c) — это (roll, pitch, yaw), а не (pitch, yaw, roll).
12. set_actor_location / attach_to_actor / правки графа материала: сначала obj.modify(),
    иначе изменение не попадёт в историю отмены (Ctrl+Z и ue_undo его не вернут).
