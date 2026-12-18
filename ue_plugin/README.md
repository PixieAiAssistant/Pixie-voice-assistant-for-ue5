# PixieBridge — the UE editor plugin that lets Pixie edit Blueprints

The stock Unreal Engine Python API cannot create nodes and wires in Blueprint graphs, delete or rename
variables, set function parameters, build BSP brushes or return a detailed compiler log. PixieBridge is a small
editor-only plugin that adds these abilities. The Pixie voice agent talks to it over Python Remote Execution.
One source serves **Unreal Engine 5.0 – 5.9**. The 5.7, 5.8 and 5.9 builds ship prebuilt in `agent/ue_versions/5.7..5.9/plugin`;
for 5.0 – 5.6 Pixie compiles this same source once on the user's PC with their engine and Visual Studio (`agent/plugin_builder.py`).

## How it works

```
Voice → Gemini → ue_bp_* / ue_add_brush tools (agent/ue_blueprint_tools.py, agent/ue_tools.py)
            → Python Remote Execution → unreal.PixieBlueprintLibrary.execute(json) → C++
```

* A single entry point `execute(request_json) -> response_json` with the commands `info`, `describe`,
  `read_graph`, `find_nodes`, `edit_graph`, `variables`, `functions`, `interfaces`, `compile`, `history`,
  `undo`, `redo`, `revert_open`, `brush_add`.
* **No made-up names.** Every name (class, function, event, pin, variable, macro) is checked against the
  engine's real data. An unknown name is rejected, and the `hints` field of the response lists names that
  actually exist.
* **Atomic edits.** An `edit_graph` batch runs as one transaction. If any operation fails, the whole batch is
  rolled back (`FAtomicEdit`): the response says "rolled back" and `applied: 0`.
  The `variables` and `functions` commands validate all input first and roll back if something fails midway,
  so no half-created functions or variables are left behind.
  A successful edit is one undo step in the editor (Ctrl+Z). In a commandlet, which has no editor undo buffer,
  the plugin uses its own transaction, and rollback works the same way.
* **Typo hints.** "PrintStrng", "BeginPaly" and "SetActorLocaton" are rejected, and `hints` returns the real
  names (`KismetSystemLibrary.PrintString`, `ReceiveBeginPlay`, …).
* **Independent of the editor language.** Node titles are localized ("Событие BeginPlay" in a Russian editor),
  so `read_graph` also returns `function` / `event` / `variable` / `macro` / `component` fields with the
  engine's invariant names.
* **BSP brushes.** `brush_add` builds the shapes of the Place Actors → Geometry tab (box, cone, cylinder, sphere,
  linear/curved/spiral stairs, sheet) with the engine's own brush builders, additive or subtractive, as one
  undo step. Builder settings are set by name, and a wrong name lists the valid settings.
* Without the plugin Pixie can still create Blueprints, work with components and properties, add simple
  variables and functions, and undo its last action through the editor's undo history (without checking
  whether the user edited something after it). For everything else the model tells the user honestly and
  offers to install the plugin.

## Building (for every supported engine version)

```powershell
.\build_plugin.ps1 -EngineDir "C:\Program Files\Epic Games\UE_5.8"
```

The result goes to `agent\ue_versions\5.8\plugin\PixieBridge` and is committed to the repository, because the
GitHub build machine has no Unreal Engine. The Pixie installer takes the whole `agent\ue_versions` folder
(API notes, recipes and the plugin for every version) into `{app}\ue_versions`.

## Installing into a project

* Automatically (the normal way): the Pixie app copies the matching plugin into `<Project>\Plugins\PixieBridge`
  by itself as soon as it knows the project folder and engine version — there is no button to press. The
  **Unreal Engine** card on the home screen shows the result. If the folder is a different engine version,
  the project is left untouched and the card says so. If Unreal Editor is holding the old files, Pixie waits
  and installs the update when the editor closes. Restart the editor afterwards.
* By voice (fallback): "Pixie, install the plugin" (`ue_bp_manage action=install_plugin`). Pixie asks UE for the
  engine version and the project folder and copies the matching build to `<Project>\Plugins\PixieBridge`.
  Restart the editor afterwards.
* Manually: copy `agent\ue_versions\<version>\plugin\PixieBridge` to `<Project>\Plugins\`.

The plugin is enabled by default (`EnabledByDefault`). It is editor-only and is not included in a packaged game.
The bundled build is **PixieBridge 1.2.0**; a rebuilt plugin is detected as an update by comparing its binaries
even when the version number did not change.

## Supporting other UE versions

The JSON protocol is the same for every version. Differences in the engine API are hidden behind the
`PIXIE_UE_AT_LEAST(Major, Minor)` macro (`Private/PixieCommon.h`). To add a new UE version:

1. Build the plugin for that engine with `build_plugin.ps1`.
2. If the build fails on a changed engine API, add an `#if PIXIE_UE_AT_LEAST(...)` branch only where it fails.
3. If the protocol itself changes, increase `Pixie::ApiVersion`.

The code already handles the differences between UE 5.0 and 5.1+ (`PC_Real`, `FindFirstObject`,
`FTopLevelAssetPath`, `ImportText_InContainer`). The main target version is 5.8. `agent/tests/test_engine_versions.py`
fails if a newer-than-5.0 API is used outside a matching `PIXIE_UE_AT_LEAST` guard, so a change made on 5.8 cannot
silently break the build on older engines.

## Tests

The automated tests start a real, windowless UE editor and call Pixie's tools exactly the way Gemini calls them.
Details and a checklist for testing in a live editor: [TESTING.md](TESTING.md).

```powershell
.\Tests\run_tests.ps1 -EngineDir "D:\UE_5.8" -Dev        # fast incremental build from source + tests
.\Tests\run_tests.ps1 -EngineDir "D:\UE_5.8" -Build      # packaged build (as users get it) + tests
.\Tests\run_tests.ps1 -EngineDir "D:\UE_5.8" -NoPlugin   # Pixie's behaviour without the plugin
.\Tests\run_tests.ps1 -EngineDir "D:\UE_5.8" -Dev -Live  # full editor with an undo buffer
```

## edit_graph format (short)

```json
{"cmd":"edit_graph","blueprint":"/Game/BP/BP_Door","graph":"EventGraph","ops":[
  {"op":"add_node","ref":"ev","kind":"component_event","component":"Trigger","event":"OnComponentBeginOverlap"},
  {"op":"add_node","ref":"open","kind":"call_function","function":"self.OpenDoor"},
  {"op":"connect","from":"ev.then","to":"open.execute"}
]}
```

Node kinds: `call_function`, `event`, `custom_event`, `component_event`, `variable_get`,
`variable_set`, `branch`, `sequence`, `cast`, `macro`, `self`, `make_struct`, `break_struct`,
`input_key`, `spawn_actor`, `call_dispatcher`, `bind_dispatcher`, `comment`.

Operations: `add_node`, `connect`, `disconnect`, `set_pin`, `remove_node`, `move_node`, `set_comment`.

## brush_add format (short)

```json
{"cmd":"brush_add","shape":"spiral_stairs","brush_type":"additive","location":[0,0,0],
 "params":{"NumSteps":12,"StepHeight":20},"label":"Stairs"}
```

Shapes: `box`, `cone`, `cylinder`, `sphere`, `linear_stairs`, `curved_stairs`, `spiral_stairs`, `sheet`.
