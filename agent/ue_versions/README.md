# Pixie files for each Unreal Engine version

Pixie supports **Unreal Engine 5.0 – 5.9**. Only the version selected on the app's home screen ("Unreal Engine
version", it follows the project's `.uproject` by itself) is used, so API notes for one version never mix with another.

```
ue_versions/
  _shared/
    cheatsheet.md   API rules that hold in every UE 5 version (go into the system prompt)
    errors.md       common mistakes in every UE 5 version
    recipes/        recipes (*.md, *.py) for ue_library_search, verified on 5.8 with APIs that exist since 5.0
  5.0/ … 5.9/
    cheatsheet.md   what is specific to this version (Python version, asset registry, input, C++ toolchain…);
                    printed BEFORE the shared rules, so it wins where they differ
    errors.md       mistakes specific to this version
    recipes/        optional: recipes for this version only (replace the shared ones when present)
    plugin/         optional: a shipped PixieBridge build (5.7, 5.8 and 5.9 today, made by ue_plugin/build_plugin.ps1)
```

## Why it is split this way

Three things in Pixie depend on the engine version, and each is handled where it is cheapest:

| What | How it adapts | Needs that engine to ship? |
|---|---|---|
| Python sent to the editor (`ue58_core.py`, tool scripts) | One code base. Differences are feature-detected at run time (`hasattr`, `getattr`), and every script is plain Python 3.9 — the oldest Python a UE 5 editor runs (5.0–5.3; 5.4+ run 3.11). `test_engine_versions.py` parses all of them as 3.9. | No |
| What the model is told (`cheatsheet.md`, `errors.md`, recipes) | Shared rules + a short note per version. `ue_api_lookup` asks the running editor itself for the real API. | No |
| PixieBridge (C++ editor plugin for Blueprint graph editing) | One source; every API difference sits behind `PIXIE_UE_AT_LEAST(major, minor)` in `PixieCommon.h`. A DLL is tied to one engine version, so: 5.7, 5.8 and 5.9 ship prebuilt; for 5.0–5.6 Pixie builds it **once on the user's PC** with their engine and Visual Studio (`plugin_builder.py`, the same `RunUAT BuildPlugin`), into `{app}/plugin_builds/<version>`. | No — shipping uses that engine; 5.0–5.6 need the user's engine |

Without the plugin everything except Blueprint *graph* editing works (actors, levels, assets, materials, input,
Blueprint creation, components, variables, camera, editor Python), so a PC without Visual Studio still gets most of Pixie.

## Adding a version (for example, 5.10)

1. Create `ue_versions/5.10/cheatsheet.md` and `errors.md` with what is specific to 5.10 (start from 5.9's notes).
   The version appears in the app's list as soon as the folder has a `cheatsheet.md`.
2. If an engine API used by PixieBridge changed, add a `#if PIXIE_UE_AT_LEAST(5, 10)` branch in the plugin source
   (`ue_plugin/PixieBridge` and the copies in `5.7/plugin/PixieBridge/Source`, `5.8/plugin/PixieBridge/Source` and
   `5.9/plugin/PixieBridge/Source`).
   Users of 5.10 get the plugin built on their PC; to ship a prebuilt one instead run
   `ue_plugin\build_plugin.ps1 -EngineDir "C:\Program Files\Epic Games\UE_5.10"`.
3. If the Python API changed, add the fallback inside `agent/ue58_core.py` (feature-detect, do not fork the module).
4. Run the tests: `test_engine_versions.py` checks the notes, the Python 3.9 syntax of every script and the
   version guards in the C++ source.
