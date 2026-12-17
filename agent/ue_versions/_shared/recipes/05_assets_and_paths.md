# UE 5 — Assets and paths

```python
# Paths are always /Game/Folder/AssetName
paths = unreal.EditorAssetLibrary.list_assets("/Game/Blueprints", recursive=True)
asset = unreal.EditorAssetLibrary.load_asset("/Game/Blueprints/BP_Hero")

registry = unreal.AssetRegistryHelpers.get_asset_registry()
filt = unreal.ARFilter(recursive_paths=True, package_paths=[unreal.Name("/Game")])
assets = registry.get_assets(filt)
# Asset class: UE 5.1+ str(data.asset_class_path.asset_name); UE 5.0 str(data.asset_class) (asset_class_path does not exist there)
```
