# UE 5.8 — Ассеты: папка, копия, переименование, удаление, сохранение

Проверено тестом на UE 5.8.4. Операции с файлами ассетов НЕ отменяются Ctrl+Z / ue_undo:
перед удалением или переименованием спроси пользователя.

```python
EAL = unreal.EditorAssetLibrary
EAL.make_directory("/Game/PixieRecipe")
src = "/Engine/BasicShapes/BasicShapeMaterial"
copy = EAL.duplicate_asset(src, "/Game/PixieRecipe/M_Copy")            # -> объект или None
ok_rename = EAL.rename_asset("/Game/PixieRecipe/M_Copy", "/Game/PixieRecipe/M_Renamed")
exists = EAL.does_asset_exist("/Game/PixieRecipe/M_Renamed")
EAL.save_asset("/Game/PixieRecipe/M_Renamed", only_if_is_dirty=False)
refs = EAL.find_package_referencers_for_asset("/Game/PixieRecipe/M_Renamed")   # кто ссылается
EAL.delete_asset("/Game/PixieRecipe/M_Renamed")                        # удалить (необратимо!)
EAL.delete_directory("/Game/PixieRecipe")
print(copy is not None, ok_rename, exists, list(refs))
```
