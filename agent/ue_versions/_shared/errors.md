1. EditorActorSubsystem.get_editor_world() / EditorLevelLibrary.get_editor_world() — use UnrealEditorSubsystem.get_editor_world().
2. EditorLevelLibrary is deprecated, do not use it.
3. get_components_by_class on a Blueprint actor often returns nothing. Use SubobjectDataSubsystem (see ue_list_actor_components).
4. A path without /Game/ — the asset will not be found.
5. value passed as a string instead of a number/Vector/JSON — type error. Vector: "[0,0,200]", Rotator: "[0,90,0]".
6. The asset is open in an editor — save/compile may fail. Close it or save it manually.
7. Do not guess names — first use ue_list_actors / ue_find_assets / ue_library_search / ue_api_lookup.
8. A Blueprint class path ends with _C (/Game/BP/BP_Hero.BP_Hero_C); load the asset without _C (/Game/BP/BP_Hero).
9. Collision is not a component property: CollisionEnabled / CollisionProfileName / ObjectType go through ue_set_property (Pixie calls set_collision_enabled / set_collision_profile_name on the mesh/shape component). In your own Python use those setters, never set_editor_property("collision_enabled").
10. Two Sided is a MATERIAL setting (two_sided on the Material asset), not a property of StaticMeshComponent; copy a shared template material before changing it.
11. A component name you have not read: take it from available_components in the error (TriggerBox's box is CollisionComp, not CollisionComponent).
12. Assets are deleted with ue_delete_asset (EditorAssetLibrary.delete_asset after a referencers check), never by deleting .uasset files on disk.
