- Guessing a 5.9 API from older notes — call ue_api_lookup / ue_library_search first; the live editor is the truth.
- data.asset_class is empty ("None") in 5.1+: use data.asset_class_path.asset_name.
- EditorActorSubsystem.get_editor_world() no longer exists: use UnrealEditorSubsystem.get_editor_world().
- unreal.ToolsetLibrary is missing or silently zeroes FColor: use get_editor_property / set_editor_property.
- Blueprint graph editing says the plugin is missing: UE 5.9 gets PixieBridge built once on this PC (the UE 5.9
  engine + Visual Studio with the C++ game development workload are needed) — the Unreal Engine card shows progress.
