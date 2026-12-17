<div align="center">

<img src="site/assets/pixie-ai-icon.png" width="96" alt="Pixie" />

# Pixie: a voice assistant for Unreal Engine 5.8

**Talk to Unreal Engine the way you'd talk to a teammate.**
Pixie hears you, answers out loud, and works inside the editor: actors, Blueprints, materials, input, camera, levels.
Every change it makes can be undone.

[![Release](https://img.shields.io/github/v/release/PixieAiAssistant/Pixie-voice-assistant-for-ue5?label=release&color=5856d6)](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest)
[![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078d4)](#requirements)
[![Unreal Engine](https://img.shields.io/badge/Unreal%20Engine-5.8-1c1c1f)](#unreal-engine-setup)
[![Gemini Live](https://img.shields.io/badge/voice-Gemini%20Live-a78bfa)](https://aistudio.google.com/app/apikey)
[![License](https://img.shields.io/badge/license-proprietary-8e8e93)](LICENSE)

[**Download for Windows**](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest/download/PixieSetup.exe) · [Website](https://pixie-ai.pro) · [Pixie Pro](https://pixie-ai.pro/#pricing) · [What's new](#whats-new-in-140)

<img src="docs/images/app-dashboard.png" width="760" alt="Pixie app, light and dark theme" />

</div>

---

## What Pixie does

You say *"put a point light above the table and make it warmer"*, and Pixie does it in the open editor. It looks up the actor, spawns the light, sets the colour, and tells you what changed. If you don't like the result, say *"undo that"* or press **Undo** on the panel.

| | |
|---|---|
| 🎙 **Voice first** | Real-time conversation over Gemini Live. Pixie speaks back, and you can interrupt it at any time. |
| 🎮 **Works inside UE 5.8** | Actors, components, properties, levels, Play In Editor, camera rigs, console, editor Python. |
| 🧩 **Edits Blueprint graphs** | Creates nodes and wires them, adds variables and functions, compiles, and reads the compiler log. All of this runs through the PixieBridge editor plugin. |
| 🎨 **Materials and Enhanced Input** | Builds material graphs and Material Instances, creates Input Actions and Mapping Contexts, binds keys. |
| ↩️ **Undo for every action** | Each change is one step in the editor's own undo history. Undo it by voice, from the panel, or with Ctrl+Z. |
| 🛡 **Guard rails** | Names are checked against the engine and close matches are suggested for typos. Graph edits are atomic, so a batch either applies in full or not at all. Dangerous Python and shell commands are blocked. |
| 🖥 **Windows helper** | Opens installed apps and websites, switches windows, types text into the right window, presses shortcuts, manages files, runs safe terminal commands. |
| 📄 **Knows your game** | Attach your design document (PDF, TXT or Markdown). Pixie reads it and searches it when needed. |
| 🤝 **Second brain for heavy tasks** (optional) | Connect **Claude Code** (your Claude Pro/Max subscription) or **OpenRouter** (one API key: DeepSeek, Qwen, Claude, GPT and more, pay per use) and hand off C++, refactoring, debugging and builds. It works in the background while you keep talking to Pixie. |
| 🌍 **8 languages** | English, Русский, Українська, Español, 中文, हिन्दी, Français, Deutsch. |

## The floating panel

A small always-on-top panel shows what Pixie is doing without getting in your way. It never takes keyboard focus from Unreal.

<p align="center">
  <img src="docs/images/panel-recent.png" width="316" alt="Panel with the last action and an Undo button" />
  &nbsp;&nbsp;
  <img src="docs/images/panel-history.png" width="316" alt="Panel with the recent actions list" />
</p>

* **Status dot:** green while listening, violet while speaking, red when the mic is muted.
* **Last action** with a one-click **Undo** chip. Several changes from one request are undone together.
* **Recent actions:** click the dot to see the history.
* Mic mute, speaker volume and output device controls.
* **Second brain button** (the sparkle) with its own status lamp: violet while a heavy task works, green when ready, red if the last task failed. Click it to open the second-brain window.
* Global hotkeys: **Ctrl+Alt+M** mutes the mic, **Ctrl+Alt+P** shows or hides the panel, **Ctrl+Alt+B** opens the second-brain window. You can change them from the panel's right-click menu.

The main window, settings and first-run wizard follow the panel's look: a quiet near-white (or near-black) background, hairline-separated groups, capsule buttons, one dark status capsule with the Start button, and an indigo accent. The light theme is the default; the moon/sun button in the corner switches it.

<p align="center">
  <img src="docs/images/app-onboarding.png" width="520" alt="First-run wizard" />
  &nbsp;
  <img src="docs/images/app-settings.png" width="300" alt="Settings" />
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
2. That's it: Pixie installs **PixieBridge** into your project's `Plugins` folder by itself as soon as it knows the project (the **Unreal Engine** card follows the project's engine version; there is no button to press). If the editor has an older plugin loaded, the card waits and installs the update when the editor closes. If this Pixie build has no plugin for your engine version, the card says so and nothing is touched. You need the plugin for full Blueprint graph editing, Enhanced Input nodes and history-aware undo. Without the plugin, Pixie still handles actors, assets, components, properties and simple Blueprint changes, and undo still works as one Ctrl+Z step through the editor's own history (it cannot check whether you edited something after Pixie). If you ask for something that needs the plugin, it tells you.

### Requirements

* Windows 10 or 11, 64-bit
* A microphone and speakers or headphones
* An internet connection (Gemini Live streams audio, screen frames and tool calls)
* Your own Google Gemini API key — the free key from [Google AI Studio](https://aistudio.google.com/app/apikey) is enough; Pixie does not include or resell API access
* **Pro:** Unreal Engine **5.8** with Python Remote Execution enabled. Only 5.8 is supported; older versions are on the roadmap

## Free and Pro

| | Free | Pro |
|---|:---:|:---:|
| Voice conversation over Gemini Live, 8 languages | ✅ | ✅ |
| Windows helper (windows, apps, keys, text, files, terminal) | ✅ | ✅ |
| Floating panel, hotkeys, audio devices, design document search | ✅ | ✅ |
| Second brain for C++ and heavy tasks: Claude Code (your subscription) or OpenRouter (your key, per use) | ✅ | ✅ |
| Unreal Engine 5.8: actors, levels, Blueprint graphs, materials, Enhanced Input, camera, console, recipes | | ✅ |
| Undo for editor changes | | ✅ |

Every Unreal Engine tool (`ue_*`) is license-gated: the Free tier does not touch the editor at all. Neither brain is billed through Pixie — Claude Code uses your own Claude Pro/Max subscription, OpenRouter tasks are paid from your own OpenRouter balance, and both are optional.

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

## What's new in 1.4.0

* **The second-brain window:** a Claude-Code-style window for the heavy model, Claude or OpenRouter alike. A session list on the left (with state dots), and the live transcript of the selected task: the model's thinking, every tool call (green or red by its result) with its output, its answers in light markdown, cost and elapsed time. Open it with the new sparkle button on the floating panel, **Ctrl+Alt+B**, or **Second brain ↗** on the home screen.
* **Talk to the heavy model directly:** type into the window while a task works — the message reaches the model at its next step (Claude through `--input-format stream-json`, OpenRouter before its next request), and nothing typed is lost if the model was just finishing. A finished task continues as a chat in the same session (Claude `--resume`, OpenRouter keeps its conversation). **New chat** starts a task of your own without going through Pixie's voice. For Claude, **Open in Claude Code ↗** opens the real CLI on that session, with Pixie's Unreal tools attached.
* **The second brain is no longer boxed in:** Claude Code gets its full tool set (files, search, web fetch/search, subagents, Pixie's Unreal MCP tools, and the shell when allowed). OpenRouter gets `find_files` (glob) and `fetch_url` (documentation pages as text), 100 steps per task instead of 30 (existing configs are migrated; the per-task cost limit remains the brake), and long tasks no longer overflow the model's context (old tool outputs are shortened).
* **How it reaches Unreal:** both brains call the running editor through Pixie's own MCP endpoint (`ue_*`, `ue_bp_*`, `execute_unreal_python`…) with a per-task token and Pixie's resource locks — the same tools and the same undo history as Pixie's voice.
* **A new look for the whole app:** the home screen, settings, the first-run wizard and the Claude/OpenRouter pages are rebuilt in the floating panel's style — one dark status capsule with Start/Stop, hairline groups, capsule buttons, emoji-free labels, wrapped status texts that are never cut off, and a theme toggle in the corner.
* **A new website:** pixie-ai.pro is one calm scrolling page in the same style, with a live CSS model of the floating panel, the second-brain window and the same pricing, download, lost-key and FAQ sections. The privacy policy now describes the optional OpenRouter integration.
* **Tests:** 31 new tests (job transcripts and inboxes, console follow-ups for both brains, Claude stream-json follow-ups and the interactive window, OpenRouter inbox/history/new tools/context trimming, config migration, the hotkey, translations); 348 in total.

## What's new in 1.3.13

* **The model picker is a searchable list inside the window:** the OpenRouter page no longer opens a dropdown with 400+ models over the whole screen. **Choose a model** opens a list inside the page — a search box (every word matches a name or an id: `deepseek flash`, `claude opus`), rows with the live price (`$0.15 / $0.60 per 1M tokens`, `free` for `:free` models), 30 rows at a time with **Show more**, and **Update prices** to re-read them from openrouter.ai right now.
* **Prices are synced with openrouter.ai:** the list and its prices come from `GET /models` and are cached in `openrouter_models.json`. Pixie refreshes them on every app start (at most once per 6 hours), when the page opens and on demand; offline the picker keeps the prices of the last successful sync, and the page shows when they were synced.
* **Back / Done no longer leave an empty window:** both buttons called a handler that closed the page without packing the home cards back — the window stayed blank. They now return to the home screen.
* **Everything fits the window without scrolling:** the done state is one **Done — back to home** button, a finished step drops its long explanation, and step 1 collapses to "key accepted + Change the key" once the key is known (528–693 px of content in an 839 px page instead of a scroll).
* **Tests:** 9 new tests (model sync + timeline, offline fallback, picker search, page wiring); 317 in total.

## What's new in 1.3.12

* **The update banner works again:** the check no longer dies on GitHub's JSON API. Anonymous API calls are limited to 60 requests per hour per IP — behind a shared or VPN address GitHub answers 403 "rate limit exceeded", the error was swallowed silently and a freshly published release never showed up. When the API gives nothing, the newest version is now taken from the `github.com/.../releases/latest` redirect (`Location` header, no page downloaded, no API quota), so v1.3.11 is detected immediately.
* **The banner sits under the Exit button and is fully readable:** the home screen is a scrolling column now, and the update card is its last block (a card in the column, it can no longer cover the buttons above it). The column scrolls down to the card once, when it appears. Before, the card was given 66 px instead of the 162 px it needs — the buttons were cut off — and on a shorter window it collapsed to 9 px and was invisible.
* **Light/dark switch repaints the whole home screen:** the scroll container now recolours its background when the theme is switched on the fly.
* **Tests:** 4 new tests for the rate-limit fallback (redirect `Location` parsing, junk URLs, injected stubs never touch the network); 308 in total.

## What's new in 1.3.11

* **Second brain for heavy tasks — now with OpenRouter:** the home screen card is now called **"Second brain for heavy tasks"** and has a **Claude / OpenRouter** switcher. Claude works exactly as before (Claude Code CLI with your subscription); OpenRouter connects with one API key — paste it into the in-app page, pick any tool-capable model from the live list (DeepSeek, Qwen, Claude, GPT… with context size and price shown), and Pixie hands the heavy background work to it. The key is stored DPAPI-encrypted; the model list is filtered to models that really support tool calling, and the default suggestion is DeepSeek V4.1 Flash.
* **Safe by default:** OpenRouter tasks have a step limit (`openrouter_max_turns`), a time limit (`openrouter_timeout_min`) and a per-task cost limit (`openrouter_max_cost_usd`, $0.50 by default, `0` = off); the real USD cost comes back in `usage`. API keys are removed from every child process (`OPENROUTER_API_KEY` included).
* **What the OpenRouter agent can do:** local file tools (`list_dir`, `read_file`, `write_file`, `edit_file`, `search_files`), `run_command` for builds and checks, and the running Unreal editor through Pixie's own MCP endpoint with the task token and resource locks. Writes are confined to the project folder and the task's zone; the engine folder and Pixie's own folder stay read-only.
* **Voice understands both brains:** `claude_delegate` takes `provider: auto | claude | openrouter` (`auto` = the brain selected on the home screen), so asking for Claude, DeepSeek or OpenRouter by voice routes to the right one; panel flashes, lock messages, announcements and undo titles name the actual provider.
* **Two-step connection page:** the OpenRouter page inside Pixie explains both steps, checks the key against OpenRouter before saving it, and lists models only once the key is accepted — all texts in 8 languages.
* **Tests:** 33 new tests for the OpenRouter client (status, tool-capable model list, path/zone rules, MCP, agent loop, cost/step/cancel limits, delegation, localisation); 304 in total.

## What's new in 1.3.10

* **Activation no longer depends on the system proxy:** the license request now connects directly (ignoring the Windows/env proxy) and only falls back to the system proxy if the direct connection fails. A closed VPN/proxy client (v2rayN, Clash and similar leave `ProxyEnable=1` with a dead `127.0.0.1` port in the registry) no longer makes activation fail with "the first activation needs internet" while the network works fine.
* **Pasted keys are cleaned:** line breaks, spaces, quotes and a `pixie://license/` prefix are stripped before the key is verified, sent to the server and saved. A key copied from a wrapped email or a chat message now activates instead of failing to decode or coming back as "key not found".
* **Clear activation errors:** a key unknown to the server now says so directly ("This key was not found on the activation server…"), an unexpected (non-JSON) reply has its own message, and the technical cause of a connection failure is written to `pixie_license.log` (keys are never logged).
* **A license that disappeared from the server database no longer turns Pro off:** the daily online check treats "not found in the database" as unknown (the RSA signature already proves the key was issued by us), while explicit revocations, device transfers and expiry still deactivate Pro. This protects paid users after a DB restore or re-seed.
* **Tests:** 20 new tests for key normalisation, direct/proxy request order, activation errors, unknown-key validation and the new messages in all 8 languages; 271 in total.

## What's new in 1.3.9

* **Lights actually get their colour:** `LightColor` was silently written as `[0, 0, 0]` (the engine's ToolsetLibrary reports success but zeroes FColor). Colours are now converted to `unreal.Color(r, g, b, a)`, read back and verified — a wrong value is an error, not a "done".
* **One-call materials:** new `ue_set_material` tool assigns a material to an actor or a Blueprint component (with slots) and verifies it; property tools now point to it instead of failing on `Material` / `OverrideMaterials`.
* **Blueprint templates stop ignoring parameters:** aliases like `message -> text` and `rotation_speed [0,0,180] -> Yaw 180°/s` work, unknown parameters are refused before anything changes, and the reply lists the values actually used.
* **Heroes are visible:** a new Character Blueprint automatically gets the project's default character mesh + animation blueprint, and spawning any actor without a mesh returns a clear warning (surfaced as ⚠️ instead of ✅).
* **On the floor, not half-buried:** a spawned or moved actor that straddles a solid surface is lifted to stand on it (`snapped_to_surface` / `floor_note`); labels stay unique (`Floor` → `Floor (1)`).
* **Better recovery from errors:** ambiguous names list candidates with class and coordinates; "Actor not found" lists similar/available labels and a hint; error details are no longer stripped by the bridge. `ue_api_lookup` understands `Class method` queries with a space.
* **Windows:** `open_app` never falls back to a browser (web shortcuts and URL Start-menu entries are filtered, web requests are sent to `open_url`), localized/UWP apps are found by their English name for focus/type/close, `close_by_name` verifies the window is really gone, `manage_file` understands `~` / `%USERPROFILE%` / `Downloads/...`, and terminal commands run through a UTF-8 batch (`chcp 65001`) so Cyrillic no longer turns into `??????`.
* **More honest voice replies:** the prompt now requires checking the echoed tool values before saying "done", and the system prompt carries the real user folders and Windows 11 version.
* **Tests:** 35 new regression tests; 251 total. Re-verified live on UE 5.8 (19/19), Windows (16/16) and the agent core (14/14).

## What's new in 1.3.8

* **One-click update:** the update banner now has **Update now**. Pixie downloads the new installer with a progress bar ("12.3 of 85.0 MB"), can cancel it, then installs silently into the same folder and restarts by herself. Your API key, licence, settings and the Claude sign-in stay as they are (a spare copy of the settings is kept and put back if anything goes missing). **Release page** is still there as a small link. Works from 1.3.8 on: updating to 1.3.8 itself still goes through the release page.
* **Claude download progress:** while Claude Code is being installed, the Connect Claude page shows a progress bar and "Downloaded X of Y MB (P%)" instead of only a waiting text.
* **Tests:** 9 new tests for the download, the settings backup and the progress.

## What's new in 1.3.7

* **Undo works step by step:** saying "undo" and then "undo again" really reverts two commands back. "Undo the last two/three" is one call (`ue_undo` now takes `steps`), a partial result is reported honestly as "N of M", and a duplicate call that was skipped is no longer marked as a success.
* **Honest counts and lists:** `ue_list_actors` now returns `count` = how many actors matched the filter (not cut by the display limit) and `total_in_level` = all actors on the level, with an explicit note; asset lists say when a limit cut them.
* **Play In Editor:** level-editing tools answer at once with a clear "stop the game" message instead of a misleading "Class not found"; asset loading falls back to `unreal.load_asset`; read tools warn that the level reads as empty while the game is running.
* **Levels:** `ue_load_level` no longer silently throws away unsaved level changes — `if_unsaved=stop` (default, asks the user), `save` or `discard`; `ue_save_level` and `ue_delete_actor` no longer report success when Unreal refused.
* **Ambiguous actor names** (for example "Cube" with 20 cubes) are refused for delete/move/rename/duplicate/property changes with the list of candidates instead of silently taking the first one.
* **Transforms:** `ActorLocation`, `ActorRotation` and `K2_SetActorRotation` are routed to `ue_teleport_actor`; spawn/teleport accept `(X=..)`, `(Pitch=..)` and dict forms and never report success for an unreadable location or rotation.
* **Faster start:** the UE script-library index is built in the background (no ~75 s wait on the first start), and the index file is written atomically.
* **Prompt tuning** from the live field test: name real items when asked "which/name them", say the result once and stop, undo steps, the `variable_set` input pin hint, and levels vs `ue_bp_create`.
* **Tests:** 7 new regression tests from the field run, 195 in total.

## What's new in 1.3.6

* **Update banner on the home screen:** a card below the Exit button (it cannot be dismissed) appears when a newer Pixie release is out or when the project's PixieBridge plugin can be updated. One click either opens the release download page or updates the plugin; if Unreal Editor is holding the old files, Pixie says so and updates the plugin as soon as the editor is closed. The GitHub check runs in the background and stays silent when offline.
* **Plugin updates are detected reliably:** PixieBridge is now 1.2.0, and a rebuilt plugin is recognised as an update even if its version number did not change (the binaries are compared). A newer plugin installed by hand is never rolled back.
* **Fixes:** "spawn actor" is covered by the Pro check again (the license guard had slipped onto a helper function); creating a Blueprint at a level path is refused for any `Maps`/`Levels` folder, `.umap` file or level-style name, with a hint to use `ue_load_level create=true`; flags sent as strings (`"false"`, `"0"`) are no longer treated as true, so "do not create / do not save all / do not recurse" do what they say.
* **Tests:** 27 new tests (update banner, its texts in all 8 languages, Pro guard on every Unreal tool, level guard, boolean flags), 185 in total.

## What's new in 1.3.5

* **New levels by voice:** "make a new level" creates and opens one (basic, empty or open world template). Switching levels no longer crashes the editor with "World Memory Leaks": Pixie's scripts no longer keep references to the old level's actors.
* **Placing next to things:** "put a sphere on top of the selected cube" or "move the chair to the left of the table" uses the real size of both objects, with left and right as you see them in the viewport.
* **Human figures:** "spawn a human" places the third-person character or the mannequin, not the first-person character that shows two overlapped bodies in the editor.
* **Fall damage template works on Characters**, overlap events of components are found when asked as plain events, and vector values like `[0,0,1800]` are accepted.
* **Shorter, livelier replies:** one or two sentences, and every personality was tuned to match.
* **After an editor crash** Pixie says once that Unreal is not responding instead of repeating the last action and answer.
* **Second brain:** Pixie asks before handing work over, the engine folder and her own folder are read-only for the heavy agent, and your Gemini/OpenRouter keys are never passed to it or to terminal commands. The connection pages show what is going on. OpenRouter tasks also have a step limit, a time limit and a per-task cost limit.
* **Fixes:** safe rollback of Blueprint edits in headless runs, background task cancel and lock races, damaged config values, unit tests in the release build.

## What's new in 1.3.4

* **Second brain for heavy tasks:** the home screen card switches between **Claude Code** (one click: install and sign in with your Claude Pro/Max subscription, no API key) and **OpenRouter** (paste one API key, pick any tool-capable model — DeepSeek, Qwen, Claude, GPT… — with its context size and price shown; the key is stored encrypted). Pixie hands C++, debugging, refactoring and builds to the selected brain, which works **in the background** while you keep talking. It gets the running editor through Pixie's own tools, and its edits are undoable steps. API keys in your environment are hidden from it, so Claude never switches to per-token billing by itself, and OpenRouter tasks are capped by steps, time and cost (`openrouter_max_cost_usd`, 0 = off).
* **No conflicts:** the files and assets of a heavy task are locked. If you ask Pixie to change them meanwhile, she says the second brain is working on that part. When the task ends, Pixie tells you the result.
* **Blueprint templates:** fall damage, health, damage zone, rotator, key toggle and print message, each built by one voice command, with names checked against the engine. If a step fails, the Blueprint is rolled back.
* **Existing logic is kept:** wiring a new action to an event that already has logic adds a Sequence node instead of cutting the old wire.
* **Plugin installs itself** for the project's engine version (no button).
* **Gemini 4 Live by default**, with an automatic fallback to the next model if your key does not have it yet. The other models are still in Settings.
* **The API key is encrypted** in config.json (Windows DPAPI). A `GEMINI_API_KEY` environment variable takes priority.

## What's new in 1.3.3

* **Opens real apps:** "open Discord" or "open Notepad" launches the installed desktop app (Start menu and desktop shortcuts, local names like «Блокнот» included) and waits for its window. Websites open straight in your default browser.
* **Typing lands in the right window:** Pixie checks which window will get the text and can focus one first, instead of typing into the desktop.
* **No double answers:** when the model sends the same action twice in a row, the repeat is skipped.
* **BSP geometry:** add shapes from the Geometry tab (box, cone, cylinder, sphere, stairs, sheet), additive or subtractive. Needs PixieBridge 1.1.0.
* **Spawning that just works:** basic shapes by name (cube, sphere, cylinder, cone, plane), Blueprint paths with `_C`, short Blueprint names and engine class names.
* **Details panel names:** properties like `AtmosphereSunLight` are understood, and typos get close matches.
* **Undo without the plugin:** undo now works through the editor's history even when PixieBridge is not installed. If an undo fails, Pixie stops instead of carrying on with the rest of the command.
* **Asset search fixed:** the class filter works again and engine basic shapes are found.
* **App:** light theme by default, 60% volume by default, smooth volume slider, Ctrl+C / Ctrl+V in any keyboard layout, and a short audio device list with full names.
* **English everywhere:** the docs, API notes, recipes, code comments and the messages Pixie's tools send to the model are now in English. The app itself still speaks 8 languages.
* **The installer ships the PixieBridge plugin**, so the Install plugin button works out of the box.

## What's new in 1.3.2

* **New look:** the whole app now matches the floating panel. That includes the dashboard, the first-run wizard, the settings and the loading screen. A light theme is included.
* **Undo for everything:** every editor change Pixie makes is one undo step. Undo it from the panel, by voice or with Ctrl+Z, and see the history of recent actions on the panel.
* **Materials:** create materials and instances, read and edit material graphs.
* **Enhanced Input:** create Input Actions and Mapping Contexts, bind keys, and add Enhanced Input event nodes to Blueprints.
* **Fewer, clearer tools:** overlapping tools were merged, so the model makes fewer wrong picks.
* **Long sessions:** context compression keeps long voice sessions going. A short recap is restored after a reconnect.
* **Large design documents:** documents that are too long to keep in the prompt are searched on demand.
* **Safety:** editor Python is checked before it runs, and dangerous terminal commands are blocked.
* **Fixes:** actor rotation and attachment changes now land in the undo history. Rotation values are no longer swapped between axes.

The full list is on the [Releases](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases) page.

## How it works

```
 you ──voice──▶ Gemini Live ──tool call──▶ Pixie agent ──Python Remote Execution──▶ Unreal Editor
  ▲                                            │                                     │
  └────────────voice + panel status────────────┘◀──────result, undo entry────────────┘ PixieBridge (C++)
```

* **Agent** (`agent/`, Python): the Gemini Live session, the tool set, the action journal and undo, the panel and windows.
* **Unreal side:** editor Python helpers in `agent/ue58_core.py`, plus the **PixieBridge** C++ editor plugin in `ue_plugin/PixieBridge`. The plugin adds what the Python API can't do: graph nodes and pins, variables, functions, interfaces, compile logs and the undo history.
* **Version knowledge** (`agent/ue_versions/<version>/`): a cheat sheet, known errors and tested recipes for each engine version. Pixie reads these before writing editor code.

| Area | Files |
|---|---|
| Voice session and tools | `agent/main.py` |
| Unreal bridge and helpers | `agent/ue_bridge.py`, `agent/ue_tools.py`, `agent/ue58_core.py`, `agent/ue_versions.py` |
| Blueprints, materials, input | `agent/ue_blueprint_tools.py`, `agent/ue_material_tools.py`, `agent/ue_input_tools.py` |
| Blueprint templates | `agent/ue_bp_templates.py` |
| Second brain (Claude Code / OpenRouter) and background tasks | `agent/claude_agent.py`, `agent/claude_setup.py`, `agent/openrouter_agent.py`, `agent/openrouter_setup.py`, `agent/claude_tools.py`, `agent/job_manager.py`, `agent/resource_locks.py` |
| Windows helper | `agent/win_apps.py` |
| Undo and action history | `agent/action_journal.py`, `agent/ue_undo.py` |
| Safety | `agent/ue_python_guard.py` |
| Panel and app UI | `agent/control_pill.py`, `agent/app_shell.py`, `agent/onboarding.py`, `agent/ui_theme.py` |
| Editor plugin | `ue_plugin/PixieBridge` ([details](ue_plugin/README.md)) |

## Run from source

```powershell
git clone https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5.git
cd Pixie-voice-assistant-for-ue5\agent
pip install -r requirements.txt
python main.py
```

Python 3.11 is required. The installer is built by GitHub Actions (`.github/workflows/build.yml`) when a `v*.*.*` tag is pushed.

To build the plugin for your engine:

```powershell
.\ue_plugin\build_plugin.ps1 -EngineDir "C:\Program Files\Epic Games\UE_5.8"
```

## Tests

The agent's Python tests (locks, background jobs, the tool router, Claude CLI runs with a fake CLI, the MCP endpoint, templates, config, plugin auto-install, and a `main.py` wiring smoke test) need only the Python standard library. UE's bundled Python is enough:

```powershell
cd agent\tests; & "C:\Program Files\Epic Games\UE_5.8\Engine\Binaries\ThirdParty\Python3\Win64\python.exe" -m unittest discover -s . -p "test_*.py"
```

The plugin and the editor tools are tested inside a real Unreal Editor: a commandlet suite, plus a live suite that runs every tool in a headless editor and checks undo after each one. See [ue_plugin/TESTING.md](ue_plugin/TESTING.md).

```powershell
.\ue_plugin\Tests\run_tests.ps1 -EngineDir "C:\Program Files\Epic Games\UE_5.8" -Live
```

## Known limits

* Unreal Engine 5.8 only for now; older versions are on the roadmap.
* The Free tier has no Unreal Engine tools — everything under `ue_*` requires Pro.
* Pixie needs its own internet connection to Gemini; it does not work offline.
* Pixie can't click the mouse in other apps. It works with the keyboard and with Python inside the editor.
* Changing C++ code still needs a normal rebuild, which Claude can run for you when Claude Code is connected.
* The screen stream is slow (about one frame every five seconds). Pixie uses it as context and doesn't rely on it to check its own results.

## Roadmap

- [ ] Unreal Engine 5.7, 5.6, 5.5
- [ ] More voice AI providers: OpenAI, Anthropic, local models (Claude Code is already available for background coding tasks)
- [ ] Sequencer and cinematics
- [ ] Niagara effects
- [ ] UMG / UI widgets
- [ ] Gameplay Ability System

## License

Proprietary. See [LICENSE](LICENSE). Questions and feedback are welcome via [Issues](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/issues).

<div align="center"><sub>Made for game developers who would rather talk than click.</sub></div>
