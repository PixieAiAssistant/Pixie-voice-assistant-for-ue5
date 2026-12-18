- data.asset_class is empty ("None") in 5.1+: use data.asset_class_path.asset_name.
- unreal.ToolsetLibrary does not exist in this version.
- Blueprint graph editing says the plugin is missing: pick UE 5.6 on Pixie's home screen — the prebuilt 5.6
  PixieBridge ships with Pixie and is installed into the project automatically — then restart the editor.
- Material graph tools (ue_material_read / ue_material_edit): this engine has no 5.8 material API (no
  get_material_expressions / output names / disconnect_material_property). Nodes are found from the material outputs
  through get_inputs_for_material_expression; 'disconnect' is refused with a plan error — use remove_node or rewire.
