# Pixie files for each Unreal Engine version

Everything that depends on the engine version lives in its own folder. Pixie only uses the files of the version
selected on the app's main screen ("Unreal Engine version"), so API notes for one version never mix with another.

```
ue_versions/
  5.8/
    cheatsheet.md   critical Python API rules for this version (go into the system prompt)
    errors.md       common mistakes for this version (go into the system prompt)
    recipes/        verified recipes (*.md, *.py) for ue_library_search
    plugin/         the built PixieBridge plugin (made by ue_plugin/build_plugin.ps1,
                    committed to git and shipped in the installer)
```

The Python helpers that Pixie prepends to every script (`agent/ue58_core.py`) are code, not data, so they live
next to the agent. Which version uses which module is recorded in `ue_versions.HELPER_MODULES`.

## Adding a new version (for example, 5.7)

1. Create the folder `ue_versions/5.7`.
2. Write `cheatsheet.md` and `errors.md` for that version. Do not copy them from 5.8 blindly:
   the API differs, and this is exactly what used to confuse Pixie.
3. Put recipes verified on 5.7 into `recipes/`.
4. If the version's Python API differs, copy `agent/ue58_core.py` to `agent/ue57_core.py`,
   adjust it and add it to `HELPER_MODULES` (and to `--hidden-import` in build.ps1 / build.yml).
   Without its own module a version uses the helpers of the closest older version.
5. Build the plugin: `ue_plugin\build_plugin.ps1 -EngineDir "C:\Program Files\Epic Games\UE_5.7"`.
   It puts the result into `ue_versions/5.7/plugin/PixieBridge` by itself.

The version appears in the app's drop-down list as soon as its folder has a `cheatsheet.md`.
