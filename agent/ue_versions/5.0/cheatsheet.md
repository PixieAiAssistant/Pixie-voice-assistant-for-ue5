- Python 3.9 inside the editor: no match/case, no `X | Y` type unions in annotations or isinstance,
  no parenthesized multi-item `with (...)`. Plain 3.9 syntax only.
- Asset registry (5.0): unreal.ARFilter(class_names=[...]) and AssetData.asset_class / object_path.
  class_paths / asset_class_path (TopLevelAssetPath) do NOT exist yet.
- Input: the legacy input system (Project Settings → Input, Action/Axis Mappings) is the default.
  Enhanced Input is a plugin that may be disabled: check the project before creating InputAction /
  InputMappingContext assets, and tell the user if the Enhanced Input plugin must be enabled.
- unreal.ToolsetLibrary does NOT exist in this version: use get_editor_property / set_editor_property.
- If EditorActorSubsystem.get_editor_world() exists in this build, it is deprecated (removed in 5.8):
  always use UnrealEditorSubsystem.get_editor_world().
- Large World Coordinates: Vector/Rotator are doubles; Blueprint 'float' variables are real (double) pins.
- C++ (for the second brain): C++17 by default; Visual Studio 2019 or 2022.
- PixieBridge: the UE 5.0 build ships with Pixie, as for every supported UE 5 version — picking UE 5.0 on
  the home screen installs it into the project automatically, no compiler is needed. Blueprint GRAPH
  editing needs that plugin.
