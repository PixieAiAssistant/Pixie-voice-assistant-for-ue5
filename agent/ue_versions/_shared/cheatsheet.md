1. Editor world: unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
   (never EditorActorSubsystem.get_editor_world() or EditorLevelLibrary.get_editor_world()).
2. PIE world: UnrealEditorSubsystem.get_game_world()
3. Level actors: EditorActorSubsystem (get_all_level_actors, spawn_actor_from_class, set_selected_level_actors)
4. Current map: LevelEditorSubsystem.get_current_level()
5. EditorLevelLibrary is deprecated in every UE 5 version, do not use it.
6. Blueprint components: get_components_by_class does NOT work on BP actors!
   Use SubobjectDataSubsystem (see _iter_actor_components in the helpers).
7. Object/BP properties: obj.get_editor_property("snake_name") / obj.modify(); obj.set_editor_property("snake_name", value).
8. Blueprint CDO: unreal.get_default_object(blueprint.generated_class())
9. Compile a BP: unreal.BlueprintEditorLibrary.compile_blueprint(bp)
10. Asset paths: /Game/Folder/AssetName
11. Rotation: ALWAYS use keyword arguments unreal.Rotator(pitch=..., yaw=..., roll=...).
    Positional unreal.Rotator(a, b, c) is (roll, pitch, yaw), not (pitch, yaw, roll).
12. set_actor_location / attach_to_actor / material graph edits: call obj.modify() first,
    otherwise the change does not get into the undo history (Ctrl+Z and ue_undo will not revert it).
13. Property names from the Details panel (AtmosphereSunLight, CastShadows) map to snake_case without the
    "b" prefix (atmosphere_sun_light, cast_shadows). Pixie tools resolve both forms.
14. Basic shapes (/Engine/BasicShapes/Cube, Sphere, Cylinder, Cone, Plane) are StaticMesh assets, not classes:
    spawn them with ue_spawn_actor class_path=cube|sphere|cylinder|cone|plane. BSP brushes (Geometry tab) → ue_add_brush.
15. Not sure a class, method or property exists in THIS editor? ue_api_lookup asks the running engine itself —
    trust it over memory: APIs differ between UE 5 versions.
16. World Partition / One File Per Actor maps keep actors in external packages: save with
    unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True, True), not only the map file.
