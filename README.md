<div align="center">

<img src="site/assets/pixie-ai-icon.png" width="96" alt="Pixie" />

# Pixie: a voice assistant for Unreal Engine 5

**Talk to Unreal Engine the way you'd talk to a teammate.**
Pixie hears you, answers out loud, and works inside the editor: actors, Blueprints, materials, input, camera, levels.
Every change it makes can be undone.

[![Release](https://img.shields.io/github/v/release/PixieAiAssistant/Pixie-voice-assistant-for-ue5?label=release&color=5856d6)](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest)
[![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078d4)](#requirements)
[![Unreal Engine](https://img.shields.io/badge/Unreal%20Engine-5.5%E2%80%935.9-1c1c1f)](#unreal-engine-setup)
[![Gemini Live](https://img.shields.io/badge/voice-Gemini%20Live-a78bfa)](https://aistudio.google.com/app/apikey)
[![License](https://img.shields.io/badge/license-proprietary-8e8e93)](LICENSE)

[**Download for Windows**](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest/download/PixieSetup.exe) · [Website](https://pixie-ai.pro) · [Pixie Pro](https://pixie-ai.pro/#pricing) · [What's new](#whats-new-in-200)

<img src="docs/images/app-dashboard.png" width="760" alt="Pixie app, light and dark theme" />

</div>

---

## What Pixie does

You say *"put a point light above the table and make it warmer"*, and Pixie does it in the open editor. It looks up the actor, spawns the light, sets the colour, and tells you what changed. If you don't like the result, say *"undo that"* or press **Undo** on the panel.

| | |
|---|---|
| 🎙 **Voice first** | Real-time conversation over Gemini Live. Pixie speaks back, and you can interrupt it at any time. |
| 🎮 **Works inside UE 5.5 – 5.9** | Actors, components, properties, levels, Play In Editor, camera rigs, console, editor Python. |
| 🧩 **Edits Blueprint graphs** | Creates nodes and wires them, adds variables and functions, compiles, and reads the compiler log. All of this runs through the PixieBridge editor plugin. |
| 🎨 **Materials and Enhanced Input** | Builds material graphs and Material Instances, creates Input Actions and Mapping Contexts, binds keys. |
| ↩️ **Undo for every action** | Each change is one step in the editor's own undo history. Undo it by voice, from the panel, or with Ctrl+Z. |
| 🛡 **Guard rails** | Names are checked against the engine and close matches are suggested for typos. Graph edits are atomic, so a batch either applies in full or not at all. Dangerous Python and shell commands are blocked. |
| 🖥 **Windows helper** | Opens installed apps and websites, switches windows, types text into the right window, presses shortcuts, manages files, runs safe terminal commands. |
| 👁 **Screen vision** | Pixie sees the desktop through a steady stream: **one frame of the primary screen every 3 seconds** (a few seconds behind, well under the API's 1 FPS video cap, cheap at `MEDIA_RESOLUTION_LOW`). She uses it to understand what is on the screen; she never aims by it. |
| 🖱 **A cursor of her own** (optional) | Say *"click Sign in"*, *"type my name there"*, *"scroll down"*, *"drag the report into Archive"*: Pixie's second cursor finds the button and presses it, or carries a file between windows, usually in under a second, without large models or paid services. Esc twice stops her, serious actions need your spoken yes, passwords are never typed. |
| 📄 **Knows your game** | Attach your design document (PDF, TXT or Markdown). Pixie reads it and searches it when needed. |
| 🤝 **Second brain for heavy tasks** (optional) | Connect **Claude Code** (your Claude Pro/Max subscription), **Codex** (your ChatGPT plan), **Gemini CLI** (your Google account), **OpenCode** (one CLI for the providers you connected in it: ChatGPT, Claude, Google, OpenRouter keys …) or **OpenRouter** (one API key: DeepSeek, Qwen, Claude, GPT and more, pay per use) and hand off C++, refactoring, debugging, builds, game assets and complex Windows work. It works across the whole Windows PC like a desktop IDE agent — files, PowerShell, programs, windows, processes — not only in Unreal, while you keep talking to Pixie. |
| 🎨 **Game assets, free** | Seamless textures with normal and roughness maps, game sounds, 3D models from your own Blender — made and imported into the project (`ue_import`) with no keys and no fees. Pictures from Google image models are an opt-in extra. |
| 🧩 **UE 5.9 Unreal MCP** | On 5.9 Pixie turns on the engine's own MCP server by itself and the second brain reaches its toolsets: UMG, Niagara, Sequencer, PCG, MetaSound, StateTree and more. |
| 🌍 **8 languages** | English, Русский, Українська, Español, 中文, हिन्दी, Français, Deutsch. |

## The floating panel

A small always-on-top panel shows what Pixie is doing without getting in your way. It never takes keyboard focus from Unreal.

<p align="center">
  <img src="docs/images/panel.png" width="312" alt="The floating panel: status, mic, second brain, volume" />
</p>

* **Status dot:** green while listening, violet while speaking, red when the mic is muted.
* **Last action** with a one-click **Undo** chip. Several changes from one request are undone together.
* **Recent actions:** click the dot to see the history.
* Mic mute, speaker volume and output device controls.
* **Second brain button** (the sparkle) with its own status lamp: violet while a heavy task works, green when ready, red if the last task failed. Click it to open the second-brain window.
* Global hotkeys: **Ctrl+Alt+M** mutes the mic, **Ctrl+Alt+P** shows or hides the panel, **Ctrl+Alt+B** opens the second-brain window. You can change them from the panel's right-click menu, and **Settings → Voice input** picks how the microphone works: free talk, a mic on/off key, or push-to-talk (рация, **Ctrl+Shift+Space** by default — hold to talk, release to stop).

## The second brain

Heavy work — C++, debugging, refactoring, builds, complex Windows tasks — goes to a heavy model while you keep talking to Pixie:
**OpenCode** (the default: connects the model providers itself — ChatGPT, Claude, Google, OpenCode, API keys, and its
model list is picked from OpenCode's own catalog), **Claude Code** (your Claude Pro/Max subscription), **Codex** (your
ChatGPT plan), **Gemini CLI** (your Google account) or **OpenRouter** (one API key: DeepSeek, Qwen, Claude, GPT and
more). Codex and Gemini CLI install and sign in from the
home screen; OpenCode is installed the same way and its official sign-in link is shown right on the page (no console), and Pixie runs OpenCode's native `opencode.exe` (the npm `.cmd` shim is only a fallback), and Pixie hides API keys
from them so they run on the subscription. All of them reach the running editor through Pixie's own tools, with the same undo history, and Pixie hands over work that is
beyond her own quick tools even when it is about Windows itself: PowerShell scripts, installing or configuring software,
bulk file work, programs, windows, processes and screenshots across the whole PC. System folders and whole drives stay
protected.

The second brain also makes content: `generate_texture` (21 seamless patterns with normal and roughness maps),
`generate_sound` (20 game sounds), `blender` (a headless run of your installed Blender, never downloaded by Pixie) and
`ue_import`, which brings PNG/TGA/JPG/EXR, WAV/OGG and FBX/OBJ/GLB/GLTF into /Game with the right texture settings and
can build a material from a texture set. `generate_image` (Google image models) is off until you switch it on, because
Google bills image models even on a free key. On UE 5.9 the `unreal_mcp` tool reaches the engine's own toolsets; shell,
file system, MCP client and plugin toolsets are refused so they cannot get around your permission settings.

The sparkle button on the panel (or **Ctrl+Alt+B**) opens its window: every session with the model's thinking, each
tool call and its result, cost and time. Type into it while a task runs and the model reads it at its next step; a
finished task continues as a chat; **New chat** gives the model a task of your own; **✕** on a session deletes it and
**Clear** tidies up every finished session.

<p align="center">
  <img src="docs/images/second-brain.png" width="760" alt="The second-brain window" />
</p>

## The app

The main window, settings and first-run wizard share one look: a warm white (or near-black) background, quiet cards, thin icons and one accent colour for what is chosen or alive. The panel on the left stays on every page: a living sphere shows Pixie's state, with Start and the menu under it; the moon/sun button switches the theme.

<p align="center">
  <img src="docs/images/app-onboarding.png" width="520" alt="First-run wizard" />
  &nbsp;
  <img src="docs/images/app-settings.png" width="520" alt="Settings" />
</p>

## Install

1. Download **[PixieSetup.exe](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest/download/PixieSetup.exe)** and run it. A portable `.zip` is attached to every [release](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases) as well.
2. The first-run wizard asks for:
   * the interface language and theme;
   * a **Gemini API key**, which is free from [Google AI Studio](https://aistudio.google.com/app/apikey);
   * the assistant's name, voice and personality;
   * your Unreal project folder (optional) and a design document (optional).
3. Press **Start Pixie** and talk.

You don't need to edit any files. Everything is saved from the app, and you can change it later in **Settings**.

### Unreal Engine setup

1. In the editor, open **Edit → Project Settings → Plugins → Python** and enable **Remote Execution**. Then restart the editor.
2. That's it: Pixie installs **PixieBridge** into your project's `Plugins` folder by itself as soon as it knows the project (the **Unreal Engine** card follows the project's engine version; there is no button to press). If the editor has an older plugin loaded, the card waits and installs the update when the editor closes. You need the plugin for full Blueprint graph editing, Enhanced Input nodes and history-aware undo.
   * **UE 5.5 – 5.9:** the plugin ships prebuilt for every version (`agent/ue_versions/<version>/plugin/PixieBridge`) — no Visual Studio and no 5–10 minute build.
   * **Fallback for a hotfix / source engine:** if the engine's `BuildId` differs from the shipped DLL (or a version has no shipped package yet), Pixie builds the plugin **once on your PC** with your own engine (in the background, the card shows the progress) and installs it. That needs Visual Studio with *Game development with C++*; without it the card says so and everything except Blueprint graph editing still works. Without the plugin, Pixie still handles actors, assets, components, properties and simple Blueprint changes, and undo still works as one Ctrl+Z step through the editor's own history (it cannot check whether you edited something after Pixie). If you ask for something that needs the plugin, it tells you.

### Requirements

* Windows 10 or 11, 64-bit
* A microphone and speakers or headphones
* An internet connection (Gemini Live streams audio, screen frames and tool calls)
* Your own Google Gemini API key — the free key from [Google AI Studio](https://aistudio.google.com/app/apikey) is enough; Pixie does not include or resell API access
* **Pro:** Unreal Engine **5.5 – 5.9** with Python Remote Execution enabled. Blueprint graph editing works out of the box: PixieBridge ships prebuilt for every version 5.0 – 5.9; Visual Studio with *Game development with C++* is only needed for the on-PC fallback build (a hotfix/source engine whose BuildId differs from the shipped DLL, or a version without a shipped package yet).

## Free and Pro

| | Free | Pro |
|---|:---:|:---:|
| Voice conversation over Gemini Live, 8 languages | ✅ | ✅ |
| Windows helper (windows, apps, keys, text, files, terminal) | ✅ | ✅ |
| Floating panel, hotkeys, audio devices, design document search | ✅ | ✅ |
| Second brain for C++ and heavy tasks: Claude Code, Codex, Gemini CLI, OpenCode (your subscriptions) or OpenRouter (your key, per use) | ✅ | ✅ |
| Free procedural textures and sounds, Blender models | ✅ | ✅ |
| Importing assets into the project (`ue_import`), Unreal MCP on 5.9 | | ✅ |
| Unreal Engine 5.5 – 5.9: actors, levels, Blueprint graphs, materials, Enhanced Input, camera, console, recipes | | ✅ |
| Undo for editor changes | | ✅ |

Every Unreal Engine tool (`ue_*`) is license-gated: the Free tier does not touch the editor at all. No brain is billed through Pixie — Claude Code, Codex, Gemini CLI and OpenCode use your own accounts, OpenRouter tasks are paid from your own OpenRouter balance, and all of them are optional.

Pixie Pro is available at **[pixie-ai.pro](https://pixie-ai.pro/#pricing)**. Paste the key in **Settings → Pixie Pro license** and press **Activate**. The key is bound to your PC. Activation needs the internet once; after that the licence is verified locally and the daily online check is best-effort (it does not block offline work).

## Things to try

> "What's in this level?"
> "Spawn a point light above the table, intensity 5000, warm colour."
> "Open BP_Door and on BeginPlay print 'Door ready'."
> "Make the door open when the player presses E." *(Enhanced Input action, key mapping and graph wiring)*
> "Create a material M_Wall with a red base colour and roughness 0.8, then an instance of it."
> "Set the player camera to third person, arm length 400."
> "Undo the last thing you did."
> "What does the design doc say about enemy health?"
> "Add fall damage to BP_Hero: from 5 metres up, 1 HP per metre." *(a ready Blueprint template)*
> "Ask Claude to write a C++ health component for the hero." *(needs the second brain connected: Claude Code with your Claude subscription, or OpenRouter with an API key; runs in the background while you keep talking to Pixie)*
> "Ask DeepSeek (via OpenRouter) to refactor the inventory component."
> "Make a mossy stone texture set and a material for the castle walls." *(procedural, free, imported into the project)*
> "Ask Codex to model a wooden barrel in Blender and bring it into the level."
> "Make a coin pickup sound."

## What's new in 2.1.0

* **New look of the app:** a wide window with a panel on the left that stays on every page: a living sphere that shows Pixie's state, «Start» and the menu. Home, settings, the first setup, the connection pages and the second brain's window share one calm style, light and dark.
* **Drag-and-drop by voice:** «перетащи отчёт в папку Архив», «поставь громкость на 70 %». Works inside a window, between two windows, with the desktop and with sliders; only the named file is moved, Esc twice puts it back. Needs cursor control to be on.
* **Leaving the settings with unsaved changes** now asks whether to save, drop them or stay.

## What's new in 2.0.0

* **Pixie has a cursor of her own (optional):** one button in the first setup or the switch on the home screen. She presses buttons, fills in fields, picks from lists and scrolls in any program; her cursor is separate from yours, shows what she is doing and disappears after 5 seconds. Found through Windows UI Automation, then Windows text recognition, then a small icon detector. Works on ordinary PCs.
* **Safe:** Esc twice stops her, deleting, buying and sending need your yes, password managers are blacked out in every picture.
* **Fewer comments:** a request of several steps is done silently, then she tells the result.
* **Fixes in Unreal, game assets, the second-brain window and the interface:** see the [changelog](CHANGELOG.md).

## What's new in 1.9.9

* **Pixie asks the second brain by herself:** when she has no tool for a wish, says she cannot, the same tool fails twice, or you say «не похоже» / "that's wrong", the whole wish goes to the connected second brain — in Unreal and in Windows. The brief carries your own last words, so the place, size and colour are not lost, and a model is done only when it stands in the level. If the selected brain is not connected, another connected one takes over (never one that bills per use). Safety blocks and licences are not worked around this way.
* **Blender is found wherever it is installed:** Blender 5, any drive (also straight in `D:\`), an unpacked .zip. It need not be open.

## What's new in 1.9.8

* **OpenCode is the second brain now:** a fifth connection method and the default one — OpenCode (opencode.ai) connects the model providers itself, so its `provider/model#variant` can be any model connected there; the home card, model picker and «Change account» work like OpenRouter's, and Pixie runs the native `opencode.exe`.
* **Windows audit after the live stress run:** Stop / Exit end only Pixie and her helpers (the Unreal editor, Notepad or a game she opened stay open), Settings can be opened while Pixie runs, `config.json` is never replaced with defaults while locked or damaged, «close without saving» presses the real «Don't save» button through UI Automation, windows are matched by program first, licence keys saved with «Save» are activated, and file edits keep the encoding (cp1251, UTF-16) and CRLF line ends.
* **Notepad works on the active tab:** no more «Pixie's own tab» protection — `type_text` writes where the cursor is (also after Notepad renamed the tab from the user's own text), «закрой важно» closes that document's tab and keeps the rest, and «закрой блокнот» closes the window.
* **Text that cannot be copied:** the new `read_screen_text` tool takes a fresh full-resolution screenshot (the whole screen or one window) and returns the text — pictures, PDF viewers, video frames, apps without selection — ready to type into Notepad or write into a file.

## What's new in 1.9.7

* **No more lag or blinking between screens:** Settings open inside the home window (no closing and reopening), every page appears whole in one paint, and the CustomTkinter slow-downs behind the 3–4 s settings load are fixed. «← Back» replaces «Close»; Save returns to the home screen.
* **Compact second-brain card:** the home screen fits without scrolling — a one-line status with its button, details in tooltips.
* **OpenRouter model on the home screen:** a searchable drop-down with prices right in the «Model» row; the connection page keeps only the API key.

## What's new in 1.9.6

* **Stop button freeze fixed:** hovering Stop used to trigger an endless Tk hover-redraw loop (the click never got processed). Hover now only updates the existing button image, Stop cancels immediately, and the second-brain window stays responsive.
* **Model + reasoning settings on the Home second-brain card:** Claude Code, Codex CLI, Gemini CLI and OpenRouter — provider-specific reasoning levels (Codex has a slider), safe `Default` choices, a quota/credits warning, Gemini's `Auto (orchestrator)` explained as info text, and OpenRouter's `reasoning` API field wired up.
* **Second-brain chat window:** unchanged layout, with a clickable reasoning chip in the composer and the Gemini orchestrator info text.

## What's new in 1.9.5

* **Stop works and never freezes the app:** the second brain's Stop button interrupts in-flight OpenRouter/MCP requests and retry waits instead of letting the task run to the end; tool calls after Stop are not executed; the transcript window draws big histories in slices and stays responsive; the home-screen Stop is off the UI thread with bounded `taskkill`.
* **Clean memory on uninstall:** a full uninstall removes `memory\long_term.jsonl`; updates keep memory. (1.9.4 uninstallers left it behind, which explained old records after a reinstall.)
* **Bare words are not tasks:** «бочка» alone gets a clarifying question, not a delegated 3D-model job; «отменяю» requires a real `background_tasks action=cancel` call.

## What's new in 1.9.4

* **SpawnActor with coordinates works immediately:** `ue_bp_graph_edit` builds `MakeTransform → SpawnTransform` for you (`location`/`rotation` on the `spawn_actor` op), no more «SpawnTransform.Location» pin error.
* **Notepad writing is reliable:** Pixie always gets its own clean tab even when your Notepad has an unsaved document, and «открой все блокноты с рабочего стола» opens the actual `.txt`/`.md` notes through `open_app(files=[...])`.
* **Pixie remembers:** long-term memory records conversations and actions in the background (8 MB cap, oldest dropped first, searchable on demand with «сейчас вспомню»), plus short-term session notes for «запомни это» / exact rephrasing.
* **GDD:** long documents use outline + `gdd_search`, and the parsed text is cached between reconnects.


## What's new in 1.9.0

* **The second brain makes game assets:** seamless textures with normal and roughness maps, 20 game sounds, models from your own Blender, all imported into the project with the right settings — free, no keys. Google pictures are an opt-in switch on the home screen.
* **Codex and Gemini CLI** join Claude Code and OpenRouter as second brains, on your own subscriptions, with install and sign-in buttons on the home screen.
* **UE 5.9 sets itself up:** pick a 5.9 project and Pixie turns on the engine's MCP server; every second brain can then use UMG, Niagara, Sequencer, PCG and the other engine toolsets.
* **Unreal Engine 5.5 – 5.9:** 5.0 – 5.4 are no longer supported.

## What's new in 1.9.1

* **Codex CLI and Gemini CLI install and sign in inside the app** — just like Claude Code and OpenRouter: the home-screen button opens a setup page in the Pixie window, Pixie installs the CLI through npm (and portable Node.js by itself if it is missing) with live stages and a progress bar, then handles the ChatGPT / Google sign-in right there — no console, no download page.
* **Same style, all 8 languages:** the setup page fits the window without scrolling and every text is localized.

## What's new in 1.9.3

* **Nothing hides inside the map's blocks:** a spot inside a solid block puts the object on top of it, and Pixie says so. Before, the object stood there invisible while Pixie said «on the floor».
* **«Отмени» really takes it back:** material assignments and changed variable values are undone too. The answer says what the scene looks like now.
* **Notepad tabs stay Pixie's own:** Pixie never types into a document Notepad restored, and it can close its tab after typing.
* **Sprint and other movement settings** are found right away (`MaxWalkSpeed` on the character's movement), and `/Engine` materials work.

## What's new in 1.9.2

* **No more «UE5 not found» on the first request:** Pixie turns Python Remote Execution (and the Python plugin) on in your project by itself. If the editor was already open, restart it once.
* **Project folder one level up works:** pointing Pixie at the folder that contains your project folder now finds the `.uproject`, so PixieBridge and the UE 5.9 MCP server are set up as expected.

## What's new in 1.8.6

* **Pixie closes only what it opened:** a program that was already running and was only brought to the front (like your Unreal Editor) stays open on «закрой всё, что мы открывали».
* **Programs open as programs:** installed apps are found even when Windows' app list is slow, browser «web apps» no longer win over the real program, and «открой телеграм» opens Telegram Desktop when you have it.
* **Undo tells the truth:** no false «another edit» after a command that changed nothing; undo never brings back key bindings to an Input Action you deleted.
* **Exact names first:** «выдели куб» selects Cube, not SM_ChamferCube2.
* **Colours really change:** light colour on a light actor is applied (it stayed white while Pixie said ✅).
* **Fall damage «ровно 10»** works, and changing it later updates the existing logic.
* **Glass and transparency** in materials (blend mode, two sided); no useless subtractive brushes; «рядом, но выше» keeps the height; when a folder is not found, Pixie asks about the similar one it found.

## What's new in 1.8.5

* **The 1.8.2 – 1.8.4 releases are published here.** This build carries everything from those three versions (below); the only change since the 1.8.4 tag is a unit test that no longer depends on the Windows language — it was the test that stopped the 1.8.4 release build on the English GitHub runner.
* **Typed chat:** a keyboard button on the floating panel opens a small chat with Pixie; it shows the voice conversation too.
* **New project tools:** read the editor log, project files and plugins; move the viewport camera and take screenshots; rename, move and duplicate assets.
* **One look for every window,** and the app says clearly that the Google AI Studio key is free.
* **Undo is reliable:** it works after you clicked objects in the viewport (selection clicks no longer block it), and one «отмени» undoes exactly one command — a second undo needs you to ask again.
* **Collision and components by name:** «сделай коллизию триггером», «без коллизии», presets and Query/Physics modes work on any actor or Blueprint; component names are matched loosely and the real ones are listed when unsure; Two Sided is explained as a material setting.
* **«Выделенный» means your selection:** delete, copy or change what you selected; copy many at once with a step and a rotation; «поставь такой же» makes a real copy.
* **Assets are deleted safely in the editor** (with a «who uses it» check); Unreal asset files are never touched on disk.
* **Opening Unreal works with a version** («открой Unreal 5.7»), with fallbacks to the project file and the Epic Games Launcher; games count as started only when their window appears.
* **When Gemini is overloaded** Pixie reconnects by itself (and switches model if needed) instead of going silent.
* **Honest results:** failed steps are kept in front of the model until fixed; your speech and Pixie's replies are written to the log.
* **Gemini Live 1 by default:** Google's newest production voice model, marked «★ recommended» in settings; `gemini-4-live` remains available.

## What's new in 1.8.2

* **Opening programs works as asked.** Steam games are found and started (they were taken for web links, so Pixie said «not installed» and the model went to the browser); «открой Unreal» starts or focuses your engine with your project; Windows programs and Russian names (Проводник, Параметры, Диспетчер задач, Корзина…) are known; the wrong program is no longer opened by a loose name match; «открой загрузки» / «диск E» open the folder.
* **Closing is polite and honest.** Windows get a normal close request, a «save changes?» prompt is reported instead of losing your work, force only on «закрой без сохранения»; results are correct on a Russian Windows.
* **Files:** `manage_file` can rename and delete; delete goes to the Recycle Bin and never touches drive roots, your profile, Desktop/Documents/Downloads or Pixie's folder. A `current_time` tool answers time and date.
* **Unreal:** «убери всё, что мы добавили» removes every object Pixie made in the session in one call; one undo per request; listing assets survives a broken template asset; material nodes not yet wired are found on UE 5.0 – 5.7; UE 5.0 skeletal meshes; an older PixieBridge still loaded in the open editor falls back to Python for components and key mappings.

## What's new in 1.8.0

* **PixieBridge ships prebuilt for every supported UE version — 5.0 through 5.9.** Picking any UE 5.0–5.9 on the home screen installs the plugin at once (`installed_now` → `up_to_date`): no Visual Studio, no 5–10 minute build. `agent/ue_versions/5.0..5.6/plugin/PixieBridge` now have the same layout as the 5.7–5.9 packages; `plugin_builder.py` stays as the fallback for a hotfix/source engine whose `BuildId` differs from the shipped DLL, a version without a package, or a newer engine before its package is added.
  * **A toolset each engine allows and prefers:** 5.0–5.1 → MSVC 14.29, 5.2–5.3 → 14.34, 5.4–5.6 → 14.38, 5.7 → 14.44, 5.8–5.9 → 14.50 (UE 5.9 bans 14.51). 5.7 and 5.8 were rebuilt too (earlier DLLs were 14.51 / 14.52 — allowed, not preferred). Every package's `BuildId` matches its engine; tests check the PE linker version of every shipped DLL.
  * **5.0–5.3 unity-build fix:** `K2()` was defined in an anonymous namespace in two `.cpp` files; those engines compile the plugin as one unity file, so 5.0 hit a redefinition. Moved to `Pixie::K2()` in `PixieCommon.h/.cpp`.
  * **5.0–5.3 build without a global .NET SDK:** their `RunUAT.bat` calls `dotnet` from PATH without adding its bundled SDK; `build_plugin.ps1` and `plugin_builder.py` now prepend the engine's bundled dotnet and set `DOTNET_ROOT`. New `ue_plugin/build_all.ps1` rebuilds every installed engine and checks linker/BuildId.
  * **UE 5.0 fixes from the per-version commandlet suite:** `UniqueKismetName` works around UE 5.0's `FindUniqueKismetName` always returning `<Name>_0`; `NativeStructFunction` accepts 5.0's `/Script/`-less `HasNativeMake`/`HasNativeBreak` metadata (Vector `make_struct`/`break_struct`, `fall_damage` template); component list/add/remove/rename/attach now run in a C++ `components` command (`USubobjectDataSubsystem`) because UE 5.0's Python bindings drop the handle's native pointer, with the Python SubobjectData path kept as the no-plugin fallback; `ReturnValue` is an output-pin alias; the test fixture enables EnhancedInput explicitly for 5.0.
  * **UE 5.0 – 5.4 live-suite gaps fixed:** `get_object` instead of `get_associated_object` (5.6+ only) in actor component lookup and recipe 02; new C++ `materialexpr` command gives material input names on 5.0 – 5.2 (the Python API exists from 5.3); new C++ `input` command does Enhanced Input map/unmap/list on every version (UE 5.0 – 5.2's `FKey.KeyName` is not editable in Python). Live tests need `-WithRhi` on 5.5 – 5.7 as well as 5.9 (the 5.5 – 5.7 editor crashes at startup with `-NullRHI`).
  * **Review fixes for the UE 5.9 release:** the 5.9 DLL rebuilt with allowed MSVC 14.50; a prebuilt plugin is installed only when its engine `BuildId` matches; an editor rebuild no longer freezes a project on an old DLL (install marker); `ue_get_actor_info` scans the level once; genuine property read errors show `<error: …>` again; `ue_plugin/TESTING.md` §5 is a reusable regression checklist for any UE 5 version. Validated on every engine 5.0 – 5.9: **466 Python tests OK**, UE commandlet suite **32/32** and live suite **32/32** (5.5 – 5.7 and 5.9 with `-WithRhi`).

## What's new in 1.7.7

* **The PixieBridge plugin for UE 5.7 now ships prebuilt, exactly like 5.8 and 5.9.** Picking UE 5.7 on the home screen installs the plugin into the project at once — no Visual Studio, no 5–10 minute on-PC build. The 5.7 build lives in `agent/ue_versions/5.7/plugin/PixieBridge` next to the 5.8 and 5.9 ones, is picked up by `ue_versions.ensure_plugin()` (`installed_now`) and goes into the installer together with the other version files. Versions 5.0 – 5.6 still get their plugin built once on the user's PC by `plugin_builder.py`.
  * The UE 5.7 notes (`cheatsheet.md`, `errors.md`), the README, `agent/ue_versions/README.md`, the module docstrings and the tests now say 5.7, 5.8 **and** 5.9 ship prebuilt; the plugin-source test checks the shipped `Source/` of all three versions against `ue_plugin/PixieBridge`, and the shipped-package test checks that all three packages have binaries and a matching `.uplugin` (`EngineVersion` 5.7.0 / 5.8.0 / 5.9.0).
* **UE 5.7 tested live and fixed.** A novice stress run on a real UE 5.7 (134 scenarios, 6 dialogues, solo Gemini Live) showed that UE 5.7's `MaterialEditingLibrary` lacks the 5.8 material-graph functions — `ue_material_edit` / `ue_material_read` now walk the graph from the outputs, a 5.7 `disconnect` is refused politely with a `remove_node` hint, a new material warns it is empty, and the prompt forbids calling an empty material ready, refusing a wish because an asset is missing, or reporting a geometry check without `ue_get_actor_info`. `manage_file` gained `action=mkdir`. Re-checked live after the fixes (materials with real nodes, hero spawn on the floor); full suite 452 tests OK.

## What's new in 1.7.6

* **Actors stand where you put them on UE 5.9.** A character spawned at the origin no longer jumps 9.4 m into the air (editor-only DrawFrustum / camera-proxy components inflated its bounds to 1010 cm) and a lift over 2.5 m is refused with a warning instead of moving anything. `relative_to` + `left/right/front/behind` puts the actor on the floor/table under the new spot, a lamp placed `above` a table sits on its top, and changing `RelativeScale3D` keeps an actor that was standing on a surface on it (`kept_on_surface`).
* **Verification you can trust:** spawn / teleport / `ue_get_actor_info` return `bottom_z`; `ue_get_actor_info` adds `support_z`, `gap_to_surface`, and `floating_above_surface` / `sunk_into_surface` when a solid mesh is off the surface by more than 5 cm. Transform names (`Location`, `RelativeScale3D`, `ActorLocation`…) are read from the top-level fields and unknown properties answer with similar real names — no more `<error: …>` noise.
* **Rotator template honours a string vector:** `rotation_speed: "0,0,100"` turns at 100°/s on Yaw; an unreadable value refuses the template instead of silently building 90°/s.
* **Shipped PixieBridge in C++ projects stays put:** the installer copies only the binaries (marked `Installed`), and a rebuild the editor did itself is not treated as «outdated» — no more locked re-install note on every start.
* **Apps open as desktop programs:** `open_app` also reads the registry App Paths (Chrome, Edge, VLC … without a Start-menu entry), name matching no longer confuses `Word` with `Microsoft To Do` or «Яндекс» with Яндекс Музыка, and Pixie never replaces a missing program with its website by herself. A browser is not killed by «закрой всё, что открывали» unless you ask to close the browser itself.
* **Clearer build errors and script library:** a banned MSVC toolchain (UE 5.9 + VS 2026) is explained with the toolchain to install; the script library is indexed for the UE version in your settings.
* **Honest voice replies:** compare template `Params used` with what was asked, verify geometry with the new fields before saying «всё ровно», use the adjusted label from `label_adjusted_from`, ask/state sizes for vague words, and check the level list before «остался только герой». An invisible Blueprint (no mesh) and a duplicate component now come as ⚠️ with the exact fix. Tests: 444 total.

## What's new in 1.7.5

* **The PixieBridge plugin for UE 5.9 now ships prebuilt, exactly like 5.8.** Picking UE 5.9 on the home screen installs the plugin into the project at once — no Visual Studio, no 5–10 minute on-PC build. The 5.9 build lives in `agent/ue_versions/5.9/plugin/PixieBridge` next to the 5.8 one, is picked up by `ue_versions.ensure_plugin()` (`installed_now`) and goes into the installer together with the other version files. Versions 5.0 – 5.7 still get their plugin built once on the user's PC by `plugin_builder.py`.
  * The UE 5.9 notes (`cheatsheet.md`, `errors.md`), the README, `agent/ue_versions/README.md`, the module docstrings and the tests now say 5.8 **and 5.9** ship prebuilt; the plugin-source test checks the shipped `Source/` of both versions against `ue_plugin/PixieBridge`, and the shipped-package test checks that both packages have binaries and a matching `.uplugin` (`EngineVersion` 5.8.0 / 5.9.0).

## What's new in 1.7.4

* **Mouse control and on-demand vision removed; Pixie sees the screen through a steady stream again.**
  * `mouse_control` and `see_screen` are gone from Pixie and from the second brain's MCP tools, together with the automatic post-action frames, the automatic turn frame and the `space='frame'` machinery. Synthetic mouse clicking never proved reliable in real use, and the on-demand vision rework (crops, frame notes, aiming rules) also bloated the system prompt and made Pixie less focused in conversation.
  * **Stable sight instead:** the agent streams **one JPEG of the primary screen every 3 seconds** (`vision_frame_interval_s`, clamped 1..30 s) over the realtime video channel at `MEDIA_RESOLUTION_LOW` (~45–70 tokens per frame, ~1–1.4k tokens/min). No tools to call, no crops, no frame bookkeeping — just a predictable picture of what the user sees.
  * **System prompt cleaned up:** the long "seeing the screen" / "mouse control" / aiming sections are replaced by a short paragraph describing the stream. Pixie acts with her tools (apps, windows, typing, keys, files, terminal, Unreal), not with a synthetic mouse.
  * `win_mouse.py` is replaced by `win_display.py` (per-monitor DPI awareness + monitor geometry only, shared by the screen stream and the screenshot tool); the old `vision_*` config keys are replaced by the single `vision_frame_interval_s`.
  * Tests: `test_mouse.py` removed, `test_vision.py` rewritten for the steady stream (interval clamps, capture/cadence, failure handling, DPI-scoped primary-monitor grab, usage summary), the smoke test checks the removed tools are absent and the prompt describes the stream.

## What's new in 1.7.3

* **Mouse control made accurate — measured on the real model.** With 1.7.2 the coordinates were mapped correctly, yet clicks still missed: the model could not read a small button off the picture it was given. Measured on gemini-4-live on a 4K desktop: a full-screen picture (downscaled 3×) → **0 hits in 8 tries** (120–1915 px off); a readable zoom picture (the window at 1280 px) → **1–3 px error, 4/4 hits**; a drawn 0..1000 grid on the picture made it *worse* (1–3 px → 16–563 px) so the grid is off by default, while the green cursor crosshair is harmless and kept (Windows screenshots never show the pointer).
  * The fix: **aim only from a readable picture** — the automatic picture at the start of a request is the active window (when there is one); the picture after an action is a 1:1 crop capped at 1280 px centred on the cursor; the frame note warns when a picture is downscaled and says to take a zoomed look (`active_window` / `around_cursor` / `rect`) for small targets; the prompt teaches the aiming loop (click → check the crosshair on the 1:1 zoom → correct with `space="frame"` → click without x/y). On-demand frames now use `MEDIA_RESOLUTION_MEDIUM` instead of `LOW`.
* **Keys stay out of git:** `.gitignore` covers the dev-run runtime files (`pixie_mcp_console.json` with a session token, `openrouter_models.json`), a stale console MCP file is removed at agent start, and a new repo-hygiene test fails if a secret-bearing file ever gets tracked or un-ignored.
* Tests: 6 new — 492 in total.

## What's new in 1.7.2

* **Mouse clicks land where Pixie is looking again (a 1.7.0 regression).** Since the on-demand vision rework most pictures Pixie gets are CROPS (the automatic frame after a click is ~45 % of the monitor, `active_window` is just that window, `around_last_click` is a zoomed crop), but `mouse_control` still treated `space="percent"` as 0..1000 of the whole screen — so a point read off a crop was sent to the wrong place (measured on 4K: 75 %/50 % of the 1728×972 crop went to (2879,1080) instead of (2351,1080)).
  * New **`space="frame"`**: 0..1000 inside the last picture the model was shown — a crop or the full screen — mapped to real desktop pixels for any crop, monitor, resolution, downscaling and display scaling. Every attached frame's note now says whether it is the whole primary screen or a crop (with its desktop rectangle and its 0..1000 span), and tells the model to use `space="frame"`; a frame-space call echoes the rectangle it used.
  * A move with pixel-like numbers (>1000) in the 0..1000 grid now explains that it was clamped and which space to use instead.
* **Works out of the box on any display, no per-user tuning:** the mouse, screen frames, active-window geometry and the second brain's screenshot all read the desktop in the same PHYSICAL pixels (per-thread per-monitor-v2 DPI scope around every capture too, not only around the mouse calls), so 125 / 150 / 200 % Windows scaling, mixed-DPI multi-monitor setups, portrait and ultrawide screens need no setting. The prompt now carries the real display geometry and DPI awareness of the PC (also printed at startup), so Pixie knows the screen it works on. A resolution matrix test runs the same coordinate checks on 12 layouts (1366×768 … 8K, portrait, ultrawide, monitors left/above, three mixed displays) and checks the SendInput normalisation round-trips within 1 px on each.
* **`run_pixie_dev.bat`** — one-click launch of the source tree we test (dashboard, no release build needed; uses `agent\.buildvenv`).
  * Tests: 14 new (crop-mapping regression, frame space and aliases, frame note, last-frame tracking, clamped hint, resolution matrix over 12 layouts, plus prompt/schema smoke assertions) — 486 in total; live desktop run 50/50 checks.

## What's new in 1.7.1

* **Pixie decides by herself when to look at the screen — the user never asks her to.**
  * New prompt and `see_screen` rules: any request about anything visible or current (what is open, text on screen, an error, a dialog, «что тут», «это», «так», «помоги разобраться», «почему не работает») or an unclear reference → look first (`see_screen(action='look')`, with zoomed `active_window` / `around_last_click` when needed), then answer; never say "I can't see your screen" and never ask the user to describe or screenshot it; when in doubt whether the screen matters — look.
  * **Automatic situational frame:** when the user starts a new request after a pause (`vision_turn_idle_s`, 20 s by default; at most one per `vision_turn_min_interval_s`, 10 s; `vision_turn_frame=false` disables it), Pixie attaches one fresh full-screen frame automatically, before the model answers — so she already sees the current screen without any tool call or user hint. It is skipped while a watch/background stream is running or a frame (a look / post-action frame) was shown recently, and it also fires on a voice barge-in. Live-verified: with **only** an `answer` tool available (no `see_screen`), the model reported the code shown on screen from the automatic turn frame.
  * Tests: 6 new turn-frame tests (new request vs mid-sentence pause, cooldown, recent-frame skip, disabled/streaming, config clamps, reconnect reset) — 472 in total.

## What's new in 1.7.0

* **Pixie now sees the screen ON DEMAND — no constant video stream (free-tier friendly).** A live audit of the Gemini API limits and live measurements on `gemini-4-live` showed why the old 0.2 FPS stream was wasteful: the Live API hard-caps streamed video at JPEG ≤ 1 FPS, every frame stays in the 131k-token context (audio + video at 0.2 FPS fill it in ~30 min, at 1 FPS in ~10 min), and free-tier keys are bound by per-project TPM/concurrency limits. Measured on the real model: one 1280×720 still ≈ 1100 tokens, a streamed frame at `media_resolution=LOW` ≈ 45–70 tokens (165 at the default resolution), audio input 25 tokens/s; an 80-second continuous 1 FPS (LOW) + audio stress run on a free key finished with 0 errors.
  * New tool **`see_screen`**: `action='look'` captures the current screen (or a region: full screen, `monitor=N`, `active_window`, zoomed `around_last_click`/`around_cursor`, or an exact `rect` in the `mouse_control` coordinate space) and shows that frame to the model **before** the tool result — pushed through the realtime video channel (a live test proved the model reads a code shown on screen from the attached crop; a `send_client_content` image while a tool call is open turned out to be ignored by the server). `action='watch'` turns on a short live stream (≤ 1 FPS — the API cap, never more) for animations/drags; `stop` / `status` control and report it (mode, stills, stream frames, context fill %, token limits).
  * **Automatic post-action frames:** after every successful GUI action (`mouse_control`, `window_control`, `open_app`, `focus_window`, `type_text`, `press_key`, …) a fresh screenshot is attached automatically — cropped around the click or the active window — so the model sees the result of its action in the same turn without asking.
  * Session `media_resolution=LOW` (video frames 2–3× cheaper than the default); identical stream frames are skipped; a watch stream halves its FPS when the context passes 80 %; the server's `usage_metadata` is now logged and drives that throttle.
  * Configuration `vision_*` (all optional): `vision_background_fps` (default **0** = no continuous stream; up to 1.0 if someone wants it back), `vision_watch_max_fps`, `vision_watch_max_seconds`, `vision_auto_frame`, `vision_auto_frame_settle_ms`, `vision_auto_frame_region` (`crop` | `screen` | `active_window` | `off`), `vision_click_crop_frac`, `vision_jpeg_quality`, `vision_max_edge`, `vision_context_soft_limit`, `vision_context_reduce_fps`, and (1.7.1) `vision_turn_frame`, `vision_turn_idle_s`, `vision_turn_min_interval_s`.
  * Prompts updated: the "seeing the screen" section, the on-demand mouse wording and the text-input rule now describe `see_screen`, the automatic frames and the 1 FPS stream cap.
  * Tests: 26 new vision tests (region geometry incl. multi-monitor crops and the active window, config clamps, `see_screen` look/watch/stop/status, the 1 FPS token-bucket, identical-frame skipping, context throttling, auto-frame rules, session reset) — 466 in total; live checks: the 80 s stress run and an end-to-end tool-call test (speech → model calls `see_screen` → frame pushed via the realtime video channel → model reports the code read from the panel, `IMAGE:270` tokens for a 1001×361 crop).

## What's new in 1.6.2

* **Mouse control reworked for real multi-monitor / mixed-DPI desktops:** `mouse_control` gained an explicit display model.
  * The video frame and the 0..1000 grid are now guaranteed to be the same screen: `mss.monitors[1]` is only the first *enumerated* display (Windows does not promise it is the primary one — on a multi-monitor PC the video could show one screen while the coordinates aimed at another). The video stream now picks the primary display by the Windows `MONITORINFOF_PRIMARY` flag, and all geometry comes from `EnumDisplayMonitors`.
  * New spaces: `space="percent"` (default, 0..1000 of the primary screen as before), `space="percent"` + `monitor=N` (0..1000 inside any monitor from the new `action="screens"` list), `space="desktop"` (0..1000 over the whole multi-monitor desktop, the picture a full-desktop screenshot shows) and `space="pixels"` (exact desktop pixels, negative left of the primary).
  * A point that falls in a gap between displays of different size/placement is refused with a clear error instead of dropping the cursor on the nearest edge; a pixel outside every monitor too.
  * Results name the monitor the cursor is on and its 0..1000 position on *that* monitor (previously a cursor on a secondary display was reported as `(0,y)` of the primary grid).
  * DPI: every mouse operation switches the calling *thread* to per-monitor-v2 awareness for its duration (and restores it), so coordinates stay physical even if the process awareness could not be set early (window existed first, system-aware manifest) — verified live from a DPI-unaware thread. `position` reports the active awareness.
  * Refused input is never a fake ✅: when Windows refuses `SendInput` (an elevated window in front, a UAC prompt / secure desktop), click / drag / scroll / move answer ⚠️ explaining the cause and the fix; a drag never starts when the button could not be pressed, and the button is always released.
  * Movement verification polls the cursor for a few tens of milliseconds (RDP / mouse hooks move it asynchronously) and the double-click gap follows the system double-click time.
  * The second brain's `screenshot` tool now says how the image maps to desktop pixels (it captures all monitors), so coordinates taken from the PNG line up with `mouse_control`.
  * Prompts of Pixie and both second brains describe the new spaces, `screens`, `monitor=N` and the refused-input meaning.
  * Tests: 32 mouse tests (16 new: monitor numbering, monitor targeting, desktop grid, gap refusal, video-monitor pick for both mss variants, screenshot mapping, refused click/drag/scroll, secondary-monitor position) plus live verification on a real desktop (4K at 150 % + a 1080p monitor on the left, 47 checks: clicks, double-click, right/middle click, drags and wheel on Tk windows placed on both monitors, gap refusal, screenshot-pixel click) — 440 in total.

## What's new in 1.6.1

* **The mouse cursor:** the new `mouse_control` tool lets Pixie move, click, double-click, right-click, drag and scroll the real cursor for interfaces that have no other tool (custom app dialogs, game menus, sliders, canvases, context menus). Coordinates are 0..1000 of the screen Pixie sees, so they work the same on 1080p, 4K / 150 % scaled and multi-monitor desktops; the tool moves with SendInput and reads the cursor back (SetCursorPos fallback, closed-loop check) and its result reports where the cursor really is. The second brain gets the same tool over MCP.
* **Unreal Engine 5.9 support:** 5.9 notes and error catalog (API drift, Python 3.11 with 3.9-compatible scripts, Enhanced Input, LWC, C++20 / VS 2022, plugin built on the PC), and the app now lists UE 5.0 – 5.9. `ue_api_lookup` stays the source of truth for 5.9 APIs until live testing confirms details.
* **Review of the 5.0 – 5.7 work — bugs fixed:** `plugin_builder` no longer truncates 64-bit process handles (a dead build could look alive and a live one dead); a Launcher entry with an empty/non-engine folder no longer registers the current directory as an engine; a failed plugin swap now puts the previous plugin back instead of leaving the project without one; a local plugin build made from older source with the same VersionName is rebuilt (source fingerprint saved in the build status); a package with an empty `Binaries` folder is not treated as a build; UE 5.3 is now listed as expecting Visual Studio 2022 (C++20) instead of 2019; `win_apps` got the same 64-bit handle fix.
* **Tests:** 20 new tests (16 mouse tests: coordinate conversion, absolute normalisation, closed-loop move verification, clicks/drag/scroll and error paths; 4 for UE 5.9 notes and the fixed bugs); 424 in total.

## What's new in 1.6.0

* **The second brain works across the whole Windows PC:** it is a system-level agent now, not only an Unreal one. Both brains can work with files anywhere the user can write, run cmd/PowerShell commands, see processes and windows, take screenshots, use the clipboard, open apps/websites, focus windows, type and press keys (the desktop tools are published on Pixie's MCP endpoint). System folders, Program Files, drive roots and the user profile folder itself stay protected.
* **Pixie knows her limits — Windows included:** simple requests she does herself; PowerShell scripts, installs and setup, bulk file work, multi-step or programming tasks on the PC are handed to the second brain (`claude_delegate`, kinds `windows` / `system`) even when they have nothing to do with Unreal.
* **Pixie stops talking over you:** the server VAD waits for a longer pause (1.15 s, low end sensitivity) before it ends your turn, and a local hold keeps the first words of a reply back while the microphone still hears your voice — a half-finished phrase is no longer interrupted.
* **Delete sessions in the second-brain window:** every session row has a **✕** (a running one asks first and is stopped); **Clear** removes every finished session.
* **Voice input card in Settings:** choose **Free talk / Mic on-off / Push-to-talk** with one switch, and set the push-to-talk hotkey there (default **Ctrl+Shift+Space**, hold to talk, release to stop). The mode is also in the panel menu; all texts are in the 8 languages.

Older releases: [CHANGELOG.md](CHANGELOG.md).

## How it works

```
 you ──voice──▶ Gemini Live ──tool call──▶ Pixie agent ──Python Remote Execution──▶ Unreal Editor
  ▲                                            │                                     │
  └────────────voice + panel status────────────┘◀──────result, undo entry────────────┘ PixieBridge (C++)
```

* **Agent** (`agent/`, Python): the Gemini Live session, the tool set, the action journal and undo, the panel and windows.
* **Unreal side:** editor Python helpers in `agent/ue58_core.py`, plus the **PixieBridge** C++ editor plugin in `ue_plugin/PixieBridge`. The plugin adds what the Python API can't do: graph nodes and pins, variables, functions, interfaces, compile logs and the undo history.
* **Version knowledge** (`agent/ue_versions/`): API rules and tested recipes shared by every UE 5 version (`_shared/`) plus a short note per version (`5.0/` … `5.9/`: Python version, asset registry, input system, toolchain). Pixie reads these before writing editor code, and `ue_api_lookup` asks the running editor for its real API. How versions are supported: [agent/ue_versions/README.md](agent/ue_versions/README.md).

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
| Editor plugin | `ue_plugin/PixieBridge` ([details](ue_plugin/README.md)) |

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

The plugin and the editor tools are tested inside a real Unreal Editor: a commandlet suite, plus a live suite that runs every tool in a headless editor and checks undo after each one. See [ue_plugin/TESTING.md](ue_plugin/TESTING.md); its §5 is a reusable live regression checklist for any UE 5 version (5.0 – 5.9), including the plugin install in Blueprint-only and C++ projects and the engine `BuildId` / toolchain checks.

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
- [ ] More voice AI providers: OpenAI, Anthropic, local models (Claude Code is already available for background coding tasks)
- [ ] Sequencer, Niagara and UMG on 5.5 – 5.8 (on 5.9 through the engine's Unreal MCP since 1.9.0)
- [ ] Gameplay Ability System

## Third-party components

Cursor control downloads two components when you turn it on:

* the icon detector of [OmniParser v3](https://github.com/microsoft/OmniParser) by Microsoft (MIT), converted to ONNX;
* [ONNX Runtime](https://github.com/microsoft/onnxruntime) with DirectML by Microsoft (MIT).

## License

Proprietary. See [LICENSE](LICENSE). Questions and feedback are welcome via [Issues](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/issues).

<div align="center"><sub>Made for game developers who would rather talk than click.</sub></div>

