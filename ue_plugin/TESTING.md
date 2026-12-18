# PixieBridge: automated tests and checks in a live editor

## 1. Automated tests (commandlet, no window)

`Tests\run_tests.ps1` creates an empty project in `Tests\.work` and runs
`UnrealEditor-Cmd.exe -run=pythonscript`. Inside the editor it executes `Tests\ue_tests\pixie_bridge_tests.py`.

The script calls **Pixie's real tools** (`agent/ue_blueprint_tools.py`, `run_tool(name, args)`) with the same
wrapper code that Remote Execution uses. The only difference is that the code runs in the same process instead of
going over a socket. So the whole chain is tested: "Gemini arguments → Python → JSON → C++ → graph → reply to the model".

```powershell
cd ue_plugin\Tests
powershell -ExecutionPolicy Bypass -File run_tests.ps1 -EngineDir "D:\UE_5.8" -Dev       # incremental dev build (~1-3 min)
powershell -ExecutionPolicy Bypass -File run_tests.ps1 -EngineDir "D:\UE_5.8" -Build     # BuildPlugin package, as users get it
powershell -ExecutionPolicy Bypass -File run_tests.ps1 -EngineDir "D:\UE_5.8" -NoPlugin  # what Pixie does without the plugin
powershell -ExecutionPolicy Bypass -File run_tests.ps1 -EngineDir "D:\UE_5.8" -Dev -Filter graph_   # a subset of tests
```

* The exit code equals the number of failed tests. Details are in `Tests\.work\results.json`, the editor log is in `Tests\.work\*.log`.
* If the editor crashes in the middle of a test, `results.json` has a `running` field with that test's name.
* You need an installed UE and Visual Studio (C++). Pixie users **do not** need them: they get prebuilt binaries.

What is covered (32 tests: 27 with the plugin and 5 without it):

| Area | Tests |
|---|---|
| Protocol | invalid JSON, unknown command, missing BP, API version |
| Variables | 9 types with defaults (float…map), invalid type, invalid value ("many" for an int → the variable is NOT created), name already taken, rename/flags/remove |
| Node search | print string, delay, branch, begin play, set timer, line trace, get player character, for each loop |
| Graph edits | BeginPlay→Print, reusing an existing event, **atomic rollback**, `atomic=false`, made-up names, **typo hints**, incompatible types, Branch+bool+Set, disconnect/set_pin/move/comment/remove, InputKey/DoOnce/Sequence/Jump/Delay/Comment, Cast/SpawnActor/Make-Break struct, compiler errors in the reply |
| Functions | full cycle add→params→graph→rename→remove, **a failed add leaves nothing behind**, custom event + dispatcher, override, new EventGraph pages |
| Other | components + OnComponentBeginOverlap, duplicate/reparent, saving to disk |
| Without the plugin | creating BPs and components works; graph edits explain that the plugin is needed; simple variables work, complex ones are refused |

## 2. Live tests in the full editor (`-Live`, no window)

```powershell
powershell -ExecutionPolicy Bypass -File run_tests.ps1 -EngineDir "D:\UE_5.8" -Dev -Live
```

UE 5.9's `MaterialEditingLibrary` refuses to compile materials while `FApp::CanEverRender()` is false (`-NullRHI`), so the
material scenarios fail on 5.9 in the headless mode. The UE 5.5 – 5.7 editor also crashes during startup with `-NullRHI`
(`EXCEPTION_INT_DIVIDE_BY_ZERO` in Engine before the first test). Add `-WithRhi` on 5.5 – 5.7 and 5.9 (a real renderer, a
window opens):

```powershell
powershell -ExecutionPolicy Bypass -File run_tests.ps1 -EngineDir "D:\UE_5.9" -Dev -Live -WithRhi
```

This starts the full editor (`-ExecutePythonScript`, `-NullRHI`). Unlike a commandlet, it has an undo buffer.
The script `Tests\ue_tests\pixie_live_tests.py` calls the tools the same way the `main.py` dispatcher does
(action journal → "Pixie #N" title → one editor transaction per call) and checks 32 scenarios:

| Area | What is checked |
|---|---|
| Actor tools | spawn, list, info, select/selection, teleport, label, component property, attach, duplicate, delete, components, project context |
| Floor contact | a cube spawned straddling a floor top is lifted to stand on it (`snapped_to_surface`, `bottom_z`); `ue_get_actor_info` reports `bottom_z` / `gap_to_surface` with no false floating/sunk flag; scaling `RelativeScale3D` keeps the bottom on the surface (`kept_on_surface`) |
| Spawning | basic shapes by word (cube, sphere, cylinder, cone, plane), mesh paths, Blueprint paths with `_C`, `/Script/Engine.PointLight` and `Engine.PointLight`; a missing class gives a helpful error |
| Properties | Details panel names (`AtmosphereSunLight`) resolve to Python names; a typo returns close matches |
| Asset search | the class filter works; engine basic shapes are found; `/Engine/...` folders are listed as is |
| BSP brushes | box, cone, sphere, linear and spiral stairs are built with geometry; a wrong setting creates nothing; undo removes the brush |
| Undo | every call is one "Pixie #N" step; undo/redo of the last command; **refusal** if the user edited after Pixie (the user's edit stays); undo without the plugin goes through the editor's history |
| Rollback | a failed script is rolled back and leaves no entries in undo or redo |
| Code check | made-up API → the script does not run and the reply lists real names; valid code runs; syntax errors; `ue_api_lookup` |
| Materials | create, graph (parameters, Multiply, material outputs), read, errors change nothing, rollback if applying fails, undo, Material Instance |
| Enhanced Input | Input Action, Mapping Context, keys (and an invalid key), undo of a binding, the `enhanced_input` node in a Blueprint + compile |
| Recipes | recipes marked "Verified by test" run in full; the other snippets are checked for existing API |

The editor may crash on exit (`quit_editor` under -NullRHI): the results are written before that.

## 3. What the automated tests do NOT check (needs a live editor with a window)

1. **Python Remote Execution** (the socket between Pixie and the editor): the tests run the same script text inside the editor process.
2. **Pressing Ctrl+Z in the editor window** by hand (the undo mechanism itself is covered by the `-Live` tests).
3. **An open Blueprint editor:** the graph must update on screen without reopening.
4. **A project without C++ (Blueprint-only)** and installation with the button on Pixie's main screen.
5. **Voice and Gemini Live:** whether the model understands the task and picks the right tools.

## 4. Checklist for a live UE 5.8 editor (about 20 minutes)

### Preparation
- [ ] Create a new **Blueprint → Blank** project (no C++), then close the editor.
- [ ] On Pixie's main screen pick **UE 5.8**, set the project and press **Install plugin**.
      The status should change to "installed".
- [ ] Open the project. The "Missing modules / rebuild" dialog should **not** appear.
      If it does, send `Saved\Logs\<Project>.log`.
- [ ] Edit → Plugins → find **PixieBridge**: it is enabled.
- [ ] Edit → Project Settings → Plugins → Python: **Enable Remote Execution** is on.
- [ ] In the Output Log, Python tab, enter `unreal.PixieBlueprintLibrary.execute('{"cmd":"info"}')`.
      The reply should contain `"ok": true` and `"api": 3`.

### Voice scenarios (say them to Pixie)
| # | Phrase | Expected result |
|---|---|---|
| 1 | "Create an actor Blueprint BP_Door in the Blueprints folder" | The asset appears |
| 2 | "Add a float variable Health to BP_Door, default 100" | My Blueprint → Variables shows Health = 100 |
| 3 | "When the game starts, make BP_Door print Hello on screen" | EventGraph: BeginPlay → Print String("Hello"), compiles green |
| 4 | Open BP_Door and **keep it open**, then say "Add a 2 second delay before Print" | The graph updates on screen without reopening |
| 5 | Press **Ctrl+Z** once | Pixie's whole last edit is undone in one step |
| 6 | "Add an int variable Lives with the value many" | Pixie asks again or reports an error; Lives does **not** appear |
| 7 | "Call the function PrintStrng" (with a typo) | Pixie uses PrintString (from the hint) or asks again; no nodes with made-up names |
| 8 | "Add a Box Collision Trigger and print Open when something enters it" | A Trigger component, On Component Begin Overlap (Trigger) → Print |
| 9 | "Create a function Heal with a float parameter Amount that adds Amount to Health" | Function Heal with Get Health + Amount → Set Health, compiles green |
| 10 | "Delete the function Heal" | Pixie **asks for confirmation** before deleting |
| 11 | Press Play | Hello on screen; Open when entering the trigger |
| 12 | "Add spiral stairs from the Geometry tab" | A BSP spiral staircase appears; Ctrl+Z removes it |

### Checking rollback in a live editor (important)
- [ ] Output Log → Python:
  ```python
  import json, unreal
  r = unreal.PixieBlueprintLibrary.execute(json.dumps({"cmd":"edit_graph","blueprint":"/Game/Blueprints/BP_Door","graph":"EventGraph",
      "ops":[{"op":"add_node","ref":"b","kind":"branch"},{"op":"connect","from":"b.then","to":"b.NoSuchPin"}]}))
  print(r)
  ```
  The reply contains `rolled back` and `"applied": 0`; there is **no** new Branch node in the graph; Edit → Undo History
  has **no** new entry.
- [ ] Repeat with `"debug_private_undo": true` in the request. The result must be the same
      (this checks the fallback rollback path).

### What to send if something goes wrong
`<Project>\Saved\Logs\<Project>.log`, the Pixie log and the tool's reply text (shown in the Pixie window).

## 5. Version regression checklist (any UE 5 version: 5.0 – 5.9)

The shared code (`agent/ue58_core.py`, `ue_bridge.py`, `ue_tools.py`, `ue_versions.py`, `plugin_builder.py`) works on
every engine version, so a change tested on one version can break another. Every supported version 5.0 – 5.9 ships a
prebuilt PixieBridge; run the commandlet suite (`run_tests.ps1 -EngineDir ...`) plus this list on the version you are
about to claim, and remember the hotfix/source-engine fallback (`needs_build`) for a different `BuildId`.
For an AI-led verification (commits, live novice stress run, structured report), use the universal prompt in
`TESTING_PROMPT.md` (new-version, verify and stress modes, 5.0 – 5.9); for one run that checks 5.0 – 5.6 one
version after another, use the ready-to-paste `TESTING_PROMPT_UE50_56.md`.

### A. Before the editor
- [ ] `cd agent` → `python -m unittest discover -s tests -p "test_*.py"` — all tests OK (466 in 1.8.0).
- [ ] A shipped DLL was rebuilt: confirm its MSVC is allowed and preferred for that engine. Shipped toolsets:
      5.0–5.1 = 14.29, 5.2–5.3 = 14.34, 5.4–5.6 = 14.38, 5.7 = 14.44, 5.8–5.9 = 14.50. UE 5.9 bans **14.51**
      («Optimizer miscompile causes memory corruption»); 5.0–5.3 keep their lists in UBT `MicrosoftPlatformSDK.Versions.cs`,
      5.4+ in `Engine\Config\Windows\Windows_SDK.json`. **Never lift a ban in the engine config** — UBT's own check is
      what protects users. `test_plugin_compat.py` fails if a shipped DLL does not match `EXPECTED_LINKER` or is banned.
- [ ] The package matches the engine build: `agent\ue_versions\<v>\plugin\PixieBridge\Binaries\Win64\UnrealEditor.modules`
      `BuildId` equals `Engine\Binaries\Win64\UnrealEditor.modules` `BuildId` of the engine it targets.
- [ ] `git status` has no build leftovers (`HostProject/`, `Intermediate/`, `*.pdb`).

### B. Plugin installation (the 1.7.6 rules apply to every version)
1. **Blueprint-only project** (new Blueprint → Blank, no C++):
   - [ ] Pixie's home screen shows PixieBridge `installed_now` / `up_to_date`; `<Project>\Plugins\PixieBridge` has
         `Binaries/Win64/UnrealEditor-PixieBridge-*.dll` + `UnrealEditor.modules`, **no `Source/`**, `.uplugin` has
         `"Installed": true` and `"EngineVersion": "<v>.0"`.
   - [ ] Opening the project shows no "missing modules / rebuild" dialog; Edit → Plugins shows PixieBridge enabled.
   - [ ] Python console: `unreal.PixieBlueprintLibrary.execute('{"cmd":"info"}')` → `ok: true`, `api: 3`.
2. **C++ project** (new C++ → Basic, compiled once):
   - [ ] With the plugin installed the project builds and opens; the editor does **not** recompile PixieBridge on
         start, and Pixie's card stays `up_to_date` (no `outdated` / `locked` loop).
3. **Another engine build of the same version** (a hotfix 5.x.y or a source build):
   - [ ] A shipped DLL compiled for another BuildId is not installed; Pixie reports `needs_build` and builds the
         plugin on the PC with the user's engine (`plugin_builder.py`), then installs the matching DLL.
4. **Plugin update with the same VersionName**:
   - [ ] An installed project (no editor rebuild) gets the new DLL (`outdated` → `installed_now`).
   - [ ] A project where the editor rebuilt the current package is not reinstalled on every start, yet a newer
         shipped DLL is installed over that rebuild.

### C. Placement and bounds (the 1.7.6 changes in shared code)
- [ ] Spawn a Character Blueprint at the origin: it stands on the floor (`bottom_z` ≈ 0), no jump to z≈940.
- [ ] Spawn a cube at z=0: lifted to stand on the floor (`snapped_to_surface`, `bottom_z` = 0); `ue_get_actor_info`
      reports `support_z`, `gap_to_surface` ≈ 0 and no `floating_above_surface` / `sunk_into_surface`.
- [ ] Spawn/teleport a cube `relative_to` the cube: `above` stacks touching; `right/left/front/behind` stands on the
      floor (not on the reference actor's bottom height).
- [ ] Scale a cube standing on the floor (e.g. z scale ×0.2): it keeps its bottom on the surface (`kept_on_surface`).
- [ ] `ue_get_actor_info(properties="Location,RelativeScale3D")` returns the values with no `<error: …>` noise; a
      genuinely unreadable property shows `<error: …>`, an unknown name shows the "no property … Similar: …" hint.
- [ ] On a level with a few hundred actors, `ue_get_actor_info` answers in well under a second (one level scan).

### D. Version-specific checks

| Version | What to verify |
|---|---|
| 5.0 – 5.3 | Prebuilt plugin (5.0 – 5.1 MSVC 14.29, 5.2 – 5.3 14.34); Python 3.9: every tool runs (scripts are parsed as 3.9 by `test_engine_versions.py`). 5.0: `class_names` in asset registry, legacy input is the default, `Enhanced Input` is off until enabled; 5.0 – 5.2 lazily use `input` / `materialexpr` plugin commands (Python has no `FKey.key_name` / material input-name API); `get_material_expression_input_names` from 5.3 |
| 5.4 – 5.6 | Prebuilt plugin (MSVC 14.38); Python 3.11; material input names work in Python (5.3+); live suite on 5.5 – 5.6 needs `-WithRhi` (the editor crashes at startup with `-NullRHI`) |
| 5.7 | Prebuilt plugin (MSVC 14.44); `MaterialEditingLibrary` has no 5.8 graph API — `ue_material_edit` walks from the outputs, `disconnect` is refused with a `remove_node` hint; live suite needs `-WithRhi` (startup crash with `-NullRHI`) |
| 5.8 | Prebuilt plugin (MSVC 14.50); `get_editor_world` is gone; material graph API is present (direct path) |
| 5.9 | Prebuilt plugin (MSVC 14.50, `UnrealEditor.uclasses` ships too); material graph API present; **MSVC 14.51 is banned** — the shipped DLL must be linked by 14.50/14.44; `-Live` material tests need `-WithRhi` (5.9 refuses to compile materials under `-NullRHI`) |
