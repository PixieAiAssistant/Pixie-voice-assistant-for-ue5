ЧАСТЫЕ ОШИБКИ UE 5.8 PYTHON (избегай):
1. EditorActorSubsystem.get_editor_world() — УДАЛЕНО. Используй UnrealEditorSubsystem.get_editor_world().
2. EditorLevelLibrary — устарел, не использовать.
3. get_components_by_class на Blueprint-акторе — часто пусто. Используй SubobjectDataSubsystem (см. ue_list_actor_components).
4. Путь без /Game/ — ассет не найдётся.
5. value как строка вместо числа/Vector/JSON — type error. Vector: "[0,0,200]", Rotator: "[0,90,0]".
6. Ассет открыт в редакторе — save/compile может fail. Закрой или сохрани вручную.
7. Не угадывай имена — сначала ue_list_actors / ue_find_assets / ue_library_search.
