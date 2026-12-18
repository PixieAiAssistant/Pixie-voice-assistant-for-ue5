- Python 3.11 inside the editor. Pixie's scripts stay plain Python 3.9-compatible, so the same helpers run in every version.
- Asset registry (5.1+): unreal.ARFilter(class_paths=[unreal.TopLevelAssetPath("/Script/Engine", "StaticMesh")]);
  the class of an asset is str(data.asset_class_path.asset_name). asset_class and object_path are deprecated:
  build the object path as package_name + "." + asset_name.
- Input: Enhanced Input is the default (InputAction + InputMappingContext assets, added in the
  pawn/controller with EnhancedInputLocalPlayerSubsystem.add_mapping_context). Legacy Action/Axis
  mappings are deprecated.
- EditorActorSubsystem.get_editor_world() is gone (removed in 5.8): UnrealEditorSubsystem.get_editor_world().
- unreal.ToolsetLibrary: do not depend on it (missing in some builds; where it exists its set_object_properties
  silently zeroes FColor values). Prefer get_editor_property / set_editor_property (or the ue_set_property tool).
- UE 5.9 API drift: this editor is the source of truth — call ue_api_lookup / ue_library_search before writing
  editor Python. If a class, method or property moved, trust what the live editor answers, not older version notes.
- Large World Coordinates: Vector/Rotator are doubles; Blueprint 'float' variables are real (double) pins.
- C++ (for the second brain): C++20 by default; Visual Studio 2022.
- PixieBridge: the UE 5.9 build ships with Pixie (as it does for 5.8) — picking UE 5.9 on the home screen installs it into
  the project automatically, no compiler is needed. Blueprint GRAPH editing needs that plugin.
