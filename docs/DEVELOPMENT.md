# Pixie for developers

How Pixie works, how to run and test her from source, and the details of the Unreal plugin. The short story is in the [README](../README.md).

## The Unreal plugin in detail

1. In the editor, open **Edit → Project Settings → Plugins → Python** and enable **Remote Execution**. Then restart the editor.
2. That's it: Pixie installs **PixieBridge** into your project's `Plugins` folder by itself as soon as it knows the project (the **Unreal Engine** card follows the project's engine version; there is no button to press). If the editor has an older plugin loaded, the card waits and installs the update when the editor closes. You need the plugin for full Blueprint graph editing, Enhanced Input nodes and history-aware undo.
   * **UE 5.5 – 5.9:** the plugin ships prebuilt for every version (`agent/ue_versions/<version>/plugin/PixieBridge`) — no Visual Studio and no 5–10 minute build.
   * **Fallback for a hotfix / source engine:** if the engine's `BuildId` differs from the shipped DLL (or a version has no shipped package yet), Pixie builds the plugin **once on your PC** with your own engine (in the background, the card shows the progress) and installs it. That needs Visual Studio with *Game development with C++*; without it the card says so and everything except Blueprint graph editing still works. Without the plugin, Pixie still handles actors, assets, components, properties and simple Blueprint changes, and undo still works as one Ctrl+Z step through the editor's own history (it cannot check whether you edited something after Pixie). If you ask for something that needs the plugin, it tells you.

## How it works

```
 you ──voice──▶ Gemini Live ──tool call──▶ Pixie agent ──Python Remote Execution──▶ Unreal Editor
  ▲                                            │                                     │
  └────────────voice + panel status────────────┘◀──────result, undo entry────────────┘ PixieBridge (C++)
```

* **Agent** (`agent/`, Python): the Gemini Live session, the tool set, the action journal and undo, the panel and windows.
* **Unreal side:** editor Python helpers in `agent/ue58_core.py`, plus the **PixieBridge** C++ editor plugin in `ue_plugin/PixieBridge`. The plugin adds what the Python API can't do: graph nodes and pins, variables, functions, interfaces, compile logs and the undo history.
* **Version knowledge** (`agent/ue_versions/`): API rules and tested recipes shared by every UE 5 version (`_shared/`) plus a short note per version (`5.0/` … `5.9/`: Python version, asset registry, input system, toolchain). Pixie reads these before writing editor code, and `ue_api_lookup` asks the running editor for its real API. How versions are supported: [agent/ue_versions/README.md](../agent/ue_versions/README.md).

| Area | Files |
|---|---|
| Voice session and tools | `agent/main.py` |
| Unreal bridge and helpers | `agent/ue_bridge.py`, `agent/ue_tools.py`, `agent/ue58_core.py`, `agent/ue_versions.py` |
| Engine versions and the on-PC plugin build | `agent/ue_versions/`, `agent/ue_versions.py`, `agent/plugin_builder.py` |
| Blueprints, materials, input | `agent/ue_blueprint_tools.py`, `agent/ue_material_tools.py`, `agent/ue_input_tools.py` |
| Blueprint templates | `agent/ue_bp_templates.py` |
| Second brain (Claude Code / Codex / Gemini CLI / OpenCode / OpenRouter) and background tasks | `agent/claude_agent.py`, `agent/claude_setup.py`, `agent/cli_brains.py`, `agent/cli_setup.py`, `agent/opencode_setup.py`, `agent/openrouter_agent.py`, `agent/openrouter_setup.py`, `agent/claude_tools.py`, `agent/brain_settings.py`, `agent/job_manager.py`, `agent/resource_locks.py` |
| Content: textures, sounds, Blender, Google images, `ue_import` | `agent/content_tools.py` |
| UE 5.9 Unreal MCP (auto-start, proxy) | `agent/unreal_mcp.py` |
| Windows helper | `agent/win_apps.py`, `agent/win_system.py`, `agent/win_display.py`, `agent/vision_stream.py` |
| Voice flow (VAD tuning, reply hold) | `agent/voice_flow.py` |
| Undo and action history | `agent/action_journal.py`, `agent/ue_undo.py` |
| Safety | `agent/ue_python_guard.py` |
| Panel and app UI | `agent/control_pill.py`, `agent/brain_console.py`, `agent/app_shell.py`, `agent/onboarding.py`, `agent/ui_theme.py` |
| Editor plugin | `ue_plugin/PixieBridge` ([details](../ue_plugin/README.md)) |

## Run from source

```powershell
git clone https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5.git
cd Pixie-voice-assistant-for-ue5\agent
pip install -r requirements.txt
python main.py
```

Or simply double-click **`run_pixie_dev.bat`** in the repository root: it starts the same dashboard from the source tree with the local `.buildvenv` (Windows PowerShell/cmd).

Python 3.11 is required. The installer is built by GitHub Actions (`.github/workflows/build.yml`) when a `v*.*.*` tag is pushed.

To (re)build the shipped plugin for one engine, or for every engine installed on the PC:

```powershell
.\ue_plugin\build_plugin.ps1 -EngineDir "C:\Program Files\Epic Games\UE_5.8"
.\ue_plugin\build_all.ps1          # every UE 5.x it finds in E:\\, F:\\, Program Files\\Epic Games
```

Each package must be built with an MSVC toolset its engine allows and prefers (5.0–5.1: 14.29, 5.2–5.3: 14.34, 5.4–5.6: 14.38, 5.7: 14.44, 5.8–5.9: 14.50; UE 5.9 bans 14.51) and its `BuildId` must match the engine — the tests check both; `ue_plugin/README.md` explains AutoSDK for a PC without the right Visual Studio.

## Tests

The agent's Python tests (locks, background jobs, the tool router, the second brain with a fake Claude CLI and a fake OpenRouter, the MCP endpoint, templates, config, plugin auto-install and the on-PC plugin build, engine-version checks, and a `main.py` wiring smoke test) need only the Python standard library. UE's bundled Python is enough:

```powershell
cd agent\tests; & "C:\Program Files\Epic Games\UE_5.8\Engine\Binaries\ThirdParty\Python3\Win64\python.exe" -m unittest discover -s . -p "test_*.py"
```

All UE 5 versions are checked without needing those engines in CI (and with real engines on a PC that has them): every script Pixie sends to the editor is parsed as Python 3.9 (the oldest Python a UE 5 editor runs), every engine API in the PixieBridge source that is newer than 5.0 must sit behind a `PIXIE_UE_AT_LEAST` guard, and the plugin build runs against a fake `RunUAT.bat` (`agent/tests/test_engine_versions.py`).

The plugin and the editor tools are tested inside a real Unreal Editor: a commandlet suite, plus a live suite that runs every tool in a headless editor and checks undo after each one. See [ue_plugin/TESTING.md](../ue_plugin/TESTING.md); its §5 is a reusable live regression checklist for any UE 5 version (5.0 – 5.9), including the plugin install in Blueprint-only and C++ projects and the engine `BuildId` / toolchain checks.

```powershell
.\ue_plugin\Tests\run_tests.ps1 -EngineDir "C:\Program Files\Epic Games\UE_5.8" -Live
```

## Known limits

* The commandlet and live editor suites run on UE 5.5 – 5.9 (the live suite on 5.5 – 5.7 and 5.9 needs `-WithRhi`: 5.9 for materials, 5.5 – 5.7 because their editor crashes at startup under `-NullRHI`); 5.7 / 5.9 also went through live novice stress runs (5.9 in 1.7.6, 5.7 in 1.7.7). Run through the version regression checklist (`ue_plugin/TESTING.md` §5) on your engine and please report anything that behaves differently.
* Unreal Engine 4 is not supported.
* The Free tier has no Unreal Engine tools — everything under `ue_*` requires Pro.
* Pixie needs its own internet connection to Gemini; it does not work offline.
* Screen vision is a steady stream — one frame of the primary screen every ~3 seconds (the Gemini API caps streamed video at 1 FPS): the picture can be a few seconds behind and shows only the primary display. Pixie never clicks by this picture: her cursor (when it is turned on) looks at the window itself at that moment.
* Cursor control does not reach windows started as administrator (Windows forbids it) and games that draw their own picture without text or familiar icons.
* Changing C++ code still needs a normal rebuild, which Claude can run for you when Claude Code is connected.
* Screen frames are context, not proof: the stream is a few seconds behind — Pixie trusts the text result of a tool as the completion criterion, not the picture.

## Roadmap

- [x] Unreal Engine 5.5 – 5.9 (5.0 – 5.4 dropped in 1.9.0)
- [x] Prebuilt PixieBridge for every supported version 5.5 – 5.9, so Blueprint graph editing needs no Visual Studio
- [x] Game assets from the second brain: procedural textures and sounds, Blender, `ue_import` (1.9.0)
- [x] Codex and Gemini CLI as second brains (1.9.0)
- [x] Pixie's own cursor: pressing, typing and scrolling by voice (2.0.0)
- [x] Drag-and-drop by voice (2.1.0)
- [x] Several cursor actions in one request (2.2.0)
- [ ] More voice AI providers: OpenAI, Anthropic, local models (Claude Code is already available for background coding tasks)
- [ ] Sequencer, Niagara and UMG on 5.5 – 5.8 (on 5.9 through the engine's Unreal MCP since 1.9.0)
- [ ] Gameplay Ability System


## Second-brain interactive permissions

Pixie's second-brain UI is a client of native provider protocols, not a terminal screen scraper. Codex uses app-server JSON-RPC, Claude Code uses stream-json native control requests, and Gemini CLI / OpenCode use ACP. OpenRouter is a model API; Pixie explicitly requests approval before its shell commands, deletes, writes outside the workspace, and sensitive desktop/arbitrary-code operations. Provider rules can still allow normal safe operations or deny access; Pixie does not represent every tool call as an approval. Unsupported protocol or permission request forms fail safely instead of launching the former automatic-approval runners.

Permission cards are bound to the exact job, run, and request. The model's text cannot grant approval. A late click, cancellation, timeout, provider cancellation, deletion, or stale session cannot authorize another operation. The user can choose only decisions supported by the provider; OpenRouter uses one-time approvals. Native CLI/Windows sign-in and OS administrator prompts are separate.

The local test suite covers mock provider transports, protocol errors, interleaved commands, denial and cancellation, and the actual Tk approval card. A local initialization handshake was verified with Codex 0.179.0 and OpenCode 2.6.6; this is not a full provider inference or permission round-trip against live accounts. Verify live provider behavior when an account and quota are available.


### Model and reasoning capability menus

The home card and second-brain composer use provider catalogs rather than a universal list of reasoning levels. Codex app-server reads `model/list` and the plan type from `account/read` without inference, filters documented Ultra restrictions for personal Plus/Free/Go, and labels Persistent/account-dependent choices honestly. Model capabilities do not prove entitlement or quota. Claude uses native initialization metadata, OpenCode uses isolated ACP session metadata, Gemini CLI uses the structured model list when available, and OpenRouter uses public model `reasoning` metadata. Unknown catalog/model combinations expose only the provider default; unsupported explicit requests are validated before execution. Gemini consumer subscriptions no longer grant CLI access; eligible enterprise or paid API credentials are separate from Pixie's Gemini Live integration.

A running chat displays its own model/effort settings rather than the dashboard's newer selection. Changes are applied only after the current turn finishes; resuming a chat preserves its model and refreshes credentials/limits. OpenRouter preserves native reasoning details in tool round-trips. The catalog checks do not execute model prompts or change account entitlements.
