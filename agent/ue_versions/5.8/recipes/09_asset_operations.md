# UE 5.8 — Assets: folder, copy, rename, delete, save

Verified by test on UE 5.8.4. Asset file operations are NOT undone by Ctrl+Z / ue_undo:
ask the user before deleting or renaming.

```python
EAL = unreal.EditorAssetLibrary
EAL.make_directory("/Game/PixieRecipe")
src = "/Engine/BasicShapes/BasicShapeMaterial"
copy = EAL.duplicate_asset(src, "/Game/PixieRecipe/M_Copy")            # -> object or None
ok_rename = EAL.rename_asset("/Game/PixieRecipe/M_Copy", "/Game/PixieRecipe/M_Renamed")
exists = EAL.does_asset_exist("/Game/PixieRecipe/M_Renamed")
EAL.save_asset("/Game/PixieRecipe/M_Renamed", only_if_is_dirty=False)
refs = EAL.find_package_referencers_for_asset("/Game/PixieRecipe/M_Renamed")   # who references it
EAL.delete_asset("/Game/PixieRecipe/M_Renamed")                        # delete (cannot be undone!)
EAL.delete_directory("/Game/PixieRecipe")
print(copy is not None, ok_rename, exists, list(refs))
```
