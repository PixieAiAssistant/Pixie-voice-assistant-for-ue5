- Python 3.11 inside the editor.
- Asset registry (5.1+): unreal.ARFilter(class_paths=[unreal.TopLevelAssetPath("/Script/Engine", "StaticMesh")]);
  the class of an asset is str(data.asset_class_path.asset_name). asset_class and object_path are deprecated:
  build the object path as package_name + "." + asset_name.
- Input: Enhanced Input is the default (InputAction + InputMappingContext assets, added in the
  pawn/controller with EnhancedInputLocalPlayerSubsystem.add_mapping_context). Legacy Action/Axis
  mappings are deprecated.
- unreal.ToolsetLibrary does NOT exist in this version: use get_editor_property / set_editor_property.
- If EditorActorSubsystem.get_editor_world() exists in this build, it is deprecated (removed in 5.8):
  always use UnrealEditorSubsystem.get_editor_world().
- Material graph: this version has NO 5.8 material API — MaterialEditingLibrary has no get_material_expressions,
  get_material_expression_output_names or disconnect_material_property. Pixie reads the graph from the outputs
  (BaseColor, EmissiveColor, ...) through get_inputs_for_material_expression; disconnecting a link is refused with a
  plan error — remove the node (remove_node) or connect that input to another node instead.
- Large World Coordinates: Vector/Rotator are doubles; Blueprint 'float' variables are real (double) pins.
- C++ (for the second brain): C++20 by default; Visual Studio 2022.
- PixieBridge: the UE 5.6 build ships with Pixie, as for every supported UE 5 version — picking UE 5.6 on
  the home screen installs it into the project automatically, no compiler is needed. Blueprint GRAPH
  editing needs that plugin.
