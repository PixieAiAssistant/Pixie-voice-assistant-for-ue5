- Python 3.9 inside the editor: no match/case, no `X | Y` type unions in annotations or isinstance,
  no parenthesized multi-item `with (...)`. Plain 3.9 syntax only.
- Asset registry (5.1+): unreal.ARFilter(class_paths=[unreal.TopLevelAssetPath("/Script/Engine", "StaticMesh")]);
  the class of an asset is str(data.asset_class_path.asset_name). asset_class and object_path are deprecated:
  build the object path as package_name + "." + asset_name.
- Input: Enhanced Input is the default (InputAction + InputMappingContext assets, added in the
  pawn/controller with EnhancedInputLocalPlayerSubsystem.add_mapping_context). Legacy Action/Axis
  mappings are deprecated.
- unreal.ToolsetLibrary does NOT exist in this version: use get_editor_property / set_editor_property.
- If EditorActorSubsystem.get_editor_world() exists in this build, it is deprecated (removed in 5.8):
  always use UnrealEditorSubsystem.get_editor_world().
- Large World Coordinates: Vector/Rotator are doubles; Blueprint 'float' variables are real (double) pins.
- C++ (for the second brain): C++17 by default; Visual Studio 2019 or 2022.
- Substrate materials are experimental and off by default: build materials with the classic material outputs.
- PixieBridge: the UE 5.2 build ships with Pixie, as for every supported UE 5 version — picking UE 5.2 on
  the home screen installs it into the project automatically, no compiler is needed. Blueprint GRAPH
  editing needs that plugin.
