1. EditorActorSubsystem.get_editor_world() / EditorLevelLibrary.get_editor_world() — use UnrealEditorSubsystem.get_editor_world().
2. EditorLevelLibrary is deprecated, do not use it.
3. get_components_by_class on a Blueprint actor often returns nothing. Use SubobjectDataSubsystem (see ue_list_actor_components).
4. A path without /Game/ — the asset will not be found.
5. value passed as a string instead of a number/Vector/JSON — type error. Vector: "[0,0,200]", Rotator: "[0,90,0]".
6. The asset is open in an editor — save/compile may fail. Close it or save it manually.
7. Do not guess names — first use ue_list_actors / ue_find_assets / ue_library_search / ue_api_lookup.
8. A Blueprint class path ends with _C (/Game/BP/BP_Hero.BP_Hero_C); load the asset without _C (/Game/BP/BP_Hero).
