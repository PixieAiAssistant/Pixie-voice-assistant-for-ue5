# Changelog

Every release with its installer is on the [Releases](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases) page.

## 1.7.6

Fixes for every defect the UE 5.9 live stress run found (74 scenarios, Pixie 1.7.5 — `REPORT_pixie_ue59.md`).

* **Characters no longer fly 9.4 m (F1).** `Actor.get_actor_bounds(False)` counted editor-only visuals: a DrawFrustum component reports 1000 cm (`FrustumEndDist`), the CameraProxyMesh and the arrow icon added the rest — `BP_ThirdPersonCharacter` came back with extent 1010 and the floor-snap lifted a character spawned at z=0 to z=940. New shared helpers `_pixie_actor_bounds` (colliding components first, then the union of the real component bounds without DrawFrustum / CameraProxy / billboard / sprite / Arrow / TextRender, plain engine bounds only as a last resort) and a 2.5 m lift limit: an absurd lift is refused with `snap_skipped` + a warning instead of moving the actor.
* **Relative placement and scaling keep the floor (F2, F3).** `relative_to` + `left/right/front/behind` now stands the actor on the surface under the NEW spot at/below the reference's bottom (tables +25 cm, a door +90 cm, a cube half-buried — all gone); `above` uses real bounds, so a light placed on a table sits on its top instead of 128 cm above it. `ue_set_property RelativeScale3D` keeps an actor that stood on a surface on it (`kept_on_surface`, `floor_note`; the floating floor/chair of C1 no longer float) and a transform asked for the actor is routed to the root component (not a child mesh). Spawn/teleport replies carry `bottom_z`.
* **Verification is a fact now:** `ue_get_actor_info` returns `bottom_z`, `support_z`, `gap_to_surface` and — for solid meshes — `floating_above_surface` / `sunk_into_surface` (a ring probe around the actor finds ground when it is buried under it). The prompt tells the model that a non-zero gap contradicts «ничего не висит и не провалилось».
* **No more `<error: … Failed to find property 'Location' …>` noise (F4).** `Location`, `Rotation`, `Scale`, `RelativeScale3D`, `RelativeLocation`, `ActorLocation`… asked from `ue_get_actor_info` are read from the always-returned top-level fields (with a note), `ue_inspect_properties` resolves them on an actor too, and an unknown property answers with real similar names instead of an `<error:>` string.
* **Rotator speed alias works and never defaults silently (F5):** `rotation_speed: "0,0,100"` / `"[0, 0, 180]"` / `"(0 0 180)"` / `{"z": 180}` / `180` → `speed_deg_per_sec` + axis; an unreadable value now refuses the whole template («not applied (nothing was changed)») instead of building 90°/s.
* **Shipped plugin in a C++ project (F6):** `install_plugin` copies only `Binaries/` (no `Source/`, which made UBT recompile the plugin with the project target) and marks the installed `.uplugin` as `Installed`; a rebuild the editor did itself (`Intermediate/Build`) is no longer treated as an outdated plugin — no more locked re-install attempt and "обновится после закрытия" note on every start. Verified on `E:\MyProject59`: `PixieBridge: up_to_date`.
* **Build errors say what happened (F7):** `plugin_builder.toolchain_problem` explains a banned MSVC toolchain ("UnrealBuildTool has BANNED the MSVC 14.51.0-14.51.99999 … install MSVC 14.50") and a Visual Studio that is out of date / lacks the C++ toolchain, instead of just «BUILD FAILED».
* **Script library follows the configured UE version (F8):** `ue_script_library` reads `config_loader.CONFIG_PATH` (honours `PIXIE_CONFIG_PATH`), so the index is built for the selected engine (log now says «UE 5.9 index built»).
* **Apps open as desktop programs (F9 and a new scenario):** `open_app` also looks at the registry `App Paths` (Chrome, Edge, VLC … installed without a Start-menu entry were «not installed», which pushed the model to the browser), name matching compares vendor-stripped words (`Word` no longer resolves to `Microsoft To Do`, «Яндекс» to Yandex, not Яндекс Музыка), WindowsApps paths are skipped and web-only entries stay excluded — a missing program is still an honest ❌ with "ask before opening the web version". The prompt and the tool description forbid killing a browser with `close_by_name` after `open_url`.
* **Prompt / tool guard rails against the false «done»:** compare template `Params used` with the request, verify geometry with `bottom_z`/`gap_to_surface`, ask one short question (or state the value chosen) for vague words like «большой», pick «наши объекты» from the list of actors created in this conversation (lights included) and re-check `ue_list_actors` before saying «остался только …», use the adjusted label from `label_adjusted_from`. Tool side: a spawn of a Blueprint without any mesh is ⚠️ (with the exact mesh commands), `ue_bp_components add` warns on a second component of the same class and hints how to give a new StaticMeshComponent its mesh, and a Blueprint created inside a template folder gets a folder note.
* Tests: 26 new in `tests/test_ue59_fixes.py` + a main smoke assertion — **444 in total**. Live re-verified on UE 5.9 (ground-truth checks through the real bridge: hero z=90.7 with bottom 0, cube scale keeps bottom 0, side placement on floor, lamp on table top at z=100, rotator 100°/s, clean `ue_get_actor_info`; then a 7-scenario novice dialogue with gemini-4-live: hero/enemies bottom 0, chair kept on the floor after scaling, lamp 10 cm above the tabletop, rotator 100°/s, 0 reconnects).

## 1.7.5

* **PixieBridge for UE 5.9 ships prebuilt — no on-PC build any more.** `agent/ue_versions/5.9/plugin/PixieBridge` has the same layout as the 5.8 package (`PixieBridge.uplugin` stamped `EngineVersion 5.9.0`, `Binaries/Win64/UnrealEditor-PixieBridge.dll`, `UnrealEditor.modules`, `UnrealEditor.uclasses`, `Source/`). `ue_versions.shipped_package("5.9")` → `ensure_plugin()` installs it into the project straight away (`installed_now`, then `up_to_date`), and the installer copies it with the other `ue_versions` files. Picking UE 5.9 on the home screen no longer needs Visual Studio or a 5–10 minute build; versions 5.0 – 5.7 still get their plugin built once on the user's PC by `plugin_builder.py`.
  * Built with `RunUAT BuildPlugin` from the same version-independent source (`ue_plugin/PixieBridge`, every `PIXIE_UE_AT_LEAST` guard compiles on 5.9) against a real UE 5.9 engine, Win64; UE 5.9 also produces the new `UnrealEditor.uclasses` metadata, which is shipped too.
  * Texts updated: `ue_versions/5.9/cheatsheet.md` and `errors.md` (the plugin ships with Pixie), README (setup, requirements, "build the shipped plugin", roadmap), `ue_versions/README.md`, docstrings of `ue_versions.py` and `plugin_builder.py`.
  * Tests: `test_engine_versions.py` checks the shipped `Source/` of both 5.8 and 5.9 against `ue_plugin/PixieBridge` and asserts the 5.9 note says the plugin ships; `test_config_and_plugin.py` checks that both shipped packages have binaries and a `.uplugin` stamped with their engine version (`5.8.0` / `5.9.0`).

## 1.7.4

* **Mouse control and on-demand vision removed — Pixie sees the screen through a stable stream again.**
  * `mouse_control` and `see_screen` are gone from the tool list, the router, the MCP tools for the second brain, both heavy-agent prompts and the Pixie system prompt. The automatic post-action frames, the automatic turn frame after a pause, the `space='frame'` conversion and the frame bookkeeping were removed with them; `win_mouse.py`, `tests/test_mouse.py` and the workspace probe scripts (`live_mouse*_test.py`, `live_vision*_test.py`) are deleted. Reason: synthetic mouse clicking never proved reliable in real use, and the reworked prompt (crops, aiming loop, on-demand vision rules) made Pixie noticeably less coherent in ordinary conversation.
  * **Steady sight instead:** `vision_stream.py` is now a plain screen stream — one JPEG of the primary screen every **3 seconds** (`vision_frame_interval_s`, clamped 1..30 s, ~0.33 FPS, well under the Live API's 1 FPS video cap), captured with mss inside the per-thread per-monitor-v2 DPI scope and downscaled to ≤ 1280×720 (JPEG q45). A failed capture is logged and skipped; the loop keeps its cadence. `media_resolution` returns to `MEDIA_RESOLUTION_LOW` (~45–70 tokens per streamed frame, ~1–1.4k tokens/min).
  * **`win_display.py`** keeps only what the stream and the screenshot tool need: DPI awareness (process + per-thread scope), monitor enumeration, primary/virtual geometry, the primary-display pick for mss and the screenshot pixel-mapping note.
  * **Prompt:** the long "seeing the screen" and "mouse control" sections (crops, frame notes, aiming loop, watch stream) are replaced by one short paragraph: a live stream of the primary screen, one frame about every 3 seconds, no mouse tool, act with the regular tools; the text-input rule now just says the stream lags a few seconds behind and the tool result is the truth.
  * Config: the `vision_*` on-demand keys are replaced by `vision_frame_interval_s` (default 3.0); `agent/config.json` updated.
  * Tests: `test_vision.py` rewritten for the steady stream (interval defaults/clamps, capture/cadence/failure handling, reset, DPI-scoped primary-monitor grab with resize + JPEG settings, usage summary); the main smoke test asserts `mouse_control`/`see_screen` are declared nowhere and are absent from MCP, and that the prompt describes the 3-second stream.

## 1.7.3

* **Mouse control made accurate with the real model — measured on gemini-4-live instead of guessed.** After 1.7.2 the tool mapped every coordinate correctly (the log shows the model already used `space='frame'`), yet clicks still missed: the model's *perception* of the picture was the bottleneck. Measurements on the 4K desktop (a small 110×38 button among similar buttons, real model, `report(x,y)` on the picture):
  * full-screen picture (3840×2160 downscaled to 1280×720): **0 hits in 8 tries**, 120–1915 px off — regardless of media resolution and of any overlay;
  * readable zoom picture (the 1600×980 window at 1280 wide): **1–3 px error, 4/4 hits**;
  * a drawn 0..1000 coordinate grid on the picture did **not** help and made small targets harder to find (zoom frame: 1–3 px without grid vs 16–563 px with it) → the grid is **off** by default (`vision_stream.OVERLAY_GRID`, one flag);
  * the green crosshair at the cursor is harmless (1 px with and without it) and is kept: Windows screen grabs never contain the mouse pointer, so it is the only way the model can see where the cursor stands.
  * So the fix is: **aim only from a readable picture**. The automatic picture at the start of a request is now the **active window** when there is one (otherwise the primary screen); the picture after an action is a **1:1 crop capped at 1280 px centred on the cursor** (a 4K 45 % crop was 1728px and got downscaled); the frame note says when a picture is **DOWNSCALED** (`1 picture pixel = N screen pixels`) and tells the model to take a zoomed look (`see_screen look region='active_window' / 'around_cursor' / 'rect'`) for a small target; the prompt teaches the aiming loop (click → read the 1:1 zoom around the crosshair → correct with `space='frame'` → click without x/y).
  * Session media resolution for on-demand pictures: `MEDIA_RESOLUTION_LOW` → `MEDIA_RESOLUTION_MEDIUM` (LOW was measured/estimated for the old stream; on-demand pictures are few, the higher per-frame cost is small).
  * Prompt, `mouse_control` / `see_screen` descriptions and the frame notes rewritten around `space='frame'` + readable zooms + the crosshair (no grid claims).
  * `live_mouse_accuracy_test.py` in the workspace root reproduces the measurement (`report(x,y)` probe, variants overlay/media/frame).
* **Your keys stay out of git:**
  * `.gitignore` now also covers the runtime files a dev run writes next to the agent — `agent/pixie_mcp_console.json` (holds a live MCP session token while the agent runs) and `agent/openrouter_models.json` (price cache); `config.json` (DPAPI-encrypted API keys + licence key), `.env`, `pixie_license_state.json`, `pixie_config.json`, `private_key.pem` and `*.log` were already ignored. Verified: `git log` never contained any of them, and the only file in the tree holding key material is `config.json` itself.
  * The agent now removes a stale `pixie_mcp_console.json` left behind by a crashed / force-killed run when it starts.
  * New test `tests/test_repo_hygiene.py`: fails if `.gitignore` stops covering any of those files, if git ever tracks one, or if `git check-ignore` stops ignoring them.
  * Tests: 6 new (accuracy design: crosshair-only overlay, optional grid, downscale warning in the note, cursor-outside note, grabber overlay flag, active-window turn frame; repo hygiene) — 492 in total.

## 1.7.2

* **The mouse lands where Pixie is looking again — the 1.7 vision rework had broken `mouse_control` on cropped frames.**
  * Cause: since 1.7.0 the pictures Pixie sees are mostly CROPS — the automatic frame after every GUI action covers ~45 % of the monitor around the click, `region='active_window'` is just that window and `'around_last_click'` / `'around_cursor'` is a zoomed crop — while `mouse_control` still described its default `space='percent'` as "0..1000 of the primary screen". A point read off a crop was therefore aimed at the same numbers of the WHOLE screen: on the 4K desktop a point at 75 % / 50 % of the 1728×972 crop was sent to (2879,1080) instead of (2351,1080). A full-screen frame (a look) worked and `win_mouse` itself passed every check, which is why the live tool test was green while real clicking missed.
  * New `space='frame'`: **0..1000 inside the last screen picture the model was shown** (a crop, the active window, a zoomed region, a monitor or the full screen). The vision service registers the rectangle of every frame it attaches (`see_screen look`, the automatic post-action frame, the watch/turn stream) and `mouse_control` maps the point back to real desktop pixels — correct for any crop, monitor, resolution, JPEG downscaling and display scaling, and the model never has to do the arithmetic. With no picture shown yet the call is refused with a hint to use `see_screen` first. Aliases: `image`, `picture`, `view`, `last_frame`, `crop`, `screenshot`. Also accepted by `see_screen region='rect'`.
  * Every attached frame's note now says where the picture came from: "the whole primary screen" or "THIS PICTURE IS ONLY A CROP OF THE SCREEN (desktop pixels …)", with the crop's 0..1000 span in `space='percent'` (or the monitor it lies on) and the instruction to use `space='frame'`. A `space='frame'` move/click/drag echoes the rectangle it mapped through, so a stale picture is visible in the result.
  * Pixel-like numbers (>1000) passed into the 0..1000 grid were silently clamped to the edge — the result now says so and points at `space='pixels'` / `space='frame'`.
  * Out of the box on any PC, no settings: screen frames (`grab_jpeg`), the active-window rectangle and the second brain's screenshot now run in the same per-thread per-monitor-v2 DPI scope as the mouse, so images and cursor share one physical pixel space on mixed-DPI / scaled desktops even when the process awareness could not be applied; the system prompt carries the real display geometry + DPI awareness (`Display: primary screen 3840x2160 …`) and the agent prints it at startup.
  * `run_pixie_dev.bat` in the repository root launches the tested source tree in one click (dashboard via the local `.buildvenv`, no release build).
  * Prompt, `mouse_control` / `see_screen` declarations and the second-brain note updated (the second brain has no attached frames: it is told not to use `space='frame'` and to use the screenshot's pixel mapping).
  * Tests: 14 new (frame-space conversion incl. aliases and a second monitor, refusal without a picture, the crop-mapping regression `to_pixels(500,500,'frame')` vs the old percent miss, frame-note text, frame echo, clamped-grid hint, vision last-frame rectangle for look / auto frame / watch, attachments note for crop vs full screen, a resolution matrix over 12 layouts — 1366×768 … 8K, portrait, ultrawide, monitors left/above, three mixed displays — with a ≤1 px SendInput normalisation round-trip, plus prompt/schema assertions in the main smoke test) — 486 in total; live desktop run: 50/50 checks on 4K@150 % + 1080p@100 % (the same PC), including a click at a point read off a 45 % crop landing on a Tk button while the same numbers as `space='percent'` miss it by ~600 px.

## 1.7.1

* **Pixie decides when to look at the screen by herself — the user never asks her to.**
  * Prompt + `see_screen` description: any request about anything visible/current («что тут», «это», «почему не работает», an error, a dialog) or an unclear reference → look first, then answer; never say "I can't see your screen" and never ask the user to describe or screenshot it; when in doubt — look.
  * Automatic situational frame (`vision_stream.note_user_speech` / `take_turn_frame`, hooked into the local VAD rising edge and barge-in in `audio_input_loop`, sent by `vision_input_loop`): one fresh full-screen frame when the user starts a new request after a pause (`vision_turn_idle_s` 20 s, cooldown `vision_turn_min_interval_s` 10 s, `vision_turn_frame` on/off); skipped while a watch/background stream runs or a frame was shown recently. Live-verified with only an `answer` tool available: the model reported the code shown on screen from the automatic frame.
  * Tests: 6 new turn-frame tests — 472 total.

## 1.7.0

* **On-demand vision instead of a constant 0.2 FPS screen stream (free-tier friendly).** Live audit on `gemini-4-live`: the API hard-caps streamed video at JPEG ≤ 1 FPS; every frame stays in the 131k-token context (audio + video at 0.2 FPS fill it in ~30 min, at 1 FPS in ~10 min); free-tier keys are bound by per-project TPM / concurrent-session limits. Measured live: one 1280×720 still ≈ 1100 image tokens, a streamed frame at `media_resolution=LOW` ≈ 45–70 tokens (165 at the default), audio input 25 tok/s; 80 s continuous 1 FPS (LOW) + audio on a free key: 0 errors.
  * New `see_screen` tool: `look` captures the screen/region (full screen, `monitor=N`, `active_window`, zoomed `around_last_click` / `around_cursor`, exact `rect` in mouse space) and shows the frame to the model BEFORE the tool result — pushed through the realtime video channel (live-verified: the model reported a code shown on screen from the attached crop; `send_client_content` image while a tool call is open is ignored by the server); `watch` runs a short stream (≤ 1 FPS, the API cap, clamped); `stop` / `status` (mode, stills, stream frames, context fill %, token limits).
  * Automatic post-action frame after every successful GUI action (mouse/window/open/focus/type/press): cropped around the click or the active window, attached above the tool result in the same turn; errors and non-GUI tools do not trigger it.
  * `media_resolution=MEDIA_RESOLUTION_LOW` for the session; identical stream frames are skipped; a watch stream halves its FPS above 80 % context fill (driven by the now-logged `usage_metadata`).
  * `vision_*` config keys (all optional): `vision_background_fps` (default 0 = no continuous stream; up to 1.0), `vision_watch_max_fps`, `vision_watch_max_seconds`, `vision_auto_frame`, `vision_auto_frame_settle_ms`, `vision_auto_frame_region` (`crop` | `screen` | `active_window` | `off`), `vision_click_crop_frac`, `vision_jpeg_quality`, `vision_max_edge`, `vision_context_soft_limit`, `vision_context_reduce_fps`.
  * Prompts: new "seeing the screen" section, on-demand mouse wording, updated text-input rule; `main.py` no longer runs the fixed 0.2 FPS video loop (replaced by `vision_input_loop`).
  * Tests: 26 new vision tests — 466 total; live: 80 s 1 FPS stress run and the end-to-end speech → `see_screen` tool call → frame pushed via the realtime video channel → model reports the on-screen code (`PIXIE-42`, `IMAGE:270` for a 1001×361 crop).

## 1.6.2

* **Mouse control reworked for different resolutions, aspect ratios, scaling and multiple monitors (multi-monitor / mixed-DPI safe).**
  * `mss.monitors[1]` is only the first *enumerated* display, not guaranteed to be the primary — the video frame could show one screen while the 0..1000 grid aimed at another. The video now picks the primary display (`MONITORINFOF_PRIMARY`, else matching geometry), and `monitors()`/`primary_rect()`/`virtual_rect()` come from `EnumDisplayMonitors` with a documented numbering (primary = 1, then left-to-right).
  * New `action="screens"` lists every monitor (rectangle, index, `monitor=N`, virtual desktop). New `space="desktop"` = 0..1000 across all monitors (like a full-desktop screenshot), `space="percent"` + `monitor=N` = 0..1000 inside that monitor, `space="pixels"` = exact desktop pixels (negative left of the primary). Points in a gap between displays, or outside every monitor, are refused with a clear ❌ instead of quietly landing on the nearest edge.
  * Results report the monitor the cursor is on and its 0..1000 position on that monitor; a secondary-monitor cursor used to read as `(0,y)` of the primary.
  * DPI: each mouse call runs inside a per-thread per-monitor-v2 awareness scope (restored afterwards), so geometry and input stay in physical pixels even when process awareness could not be set early; `position` reports the awareness in effect. Verified live from a DPI-unaware thread on a 4K@150 % + 1080p left monitor desktop.
  * Refused input (`SendInput` returns 0 — elevated window in front / UAC / secure desktop) is reported as ⚠️ with the cause instead of ✅; drag never presses when the press failed, always releases the button, and reports a wrong final position; scroll reports partial/refused wheel events. The move read-back polls briefly (RDP/hooks) and the double-click gap follows `GetDoubleClickTime`.
  * `screenshot` (second brain) appends the image→desktop pixel mapping, so coordinates read from the PNG match `mouse_control`.
  * Prompts (Pixie, Claude, OpenRouter), tool schema and README updated. Tests: 32 mouse tests (+16: monitor numbering/targeting, desktop grid, gap refusal, video-monitor pick with and without `is_primary`, screenshot mapping, refused click/drag/scroll, secondary position) — 440 total; live desktop run: 47/47 checks.

## 1.6.1

* **Mouse cursor control (`mouse_control`):** Pixie and the second brain can operate the real mouse — move, click, double-click, right-click, middle-click, drag, scroll and read the cursor position. Coordinates are 0..1000 relative to the primary screen shown in the video (0,0 top-left, 500,500 centre, 1000,1000 bottom-right; `space="pixels"` for real desktop pixels), so the same call works on 1080p, 4K at 150 % scaling and multi-monitor desktops. The agent sets per-monitor-v2 DPI awareness before any window; moves go through SendInput with absolute virtual-desktop coordinates, are verified with GetCursorPos (SetCursorPos fallback, closed loop) and the result always says where the cursor really is; a click is never sent when the cursor did not reach the target. Tool description and the system prompt teach the coordinate grid, the 0.2 FPS video lag and when to prefer keyboard/existing tools.
* **Unreal Engine 5.9:** `ue_versions/5.9/` notes + errors, `DEFAULT_VERSION = "5.9"`, the app lists UE 5.0 – 5.9; 5.9 has no shipped PixieBridge build yet — Pixie builds it once on the PC with the UE 5.9 engine (RunUAT BuildPlugin) like 5.0–5.7. Notes are conservative: 5.9 API drift is resolved through `ue_api_lookup`/`ue_library_search`, scripts stay Python 3.9-compatible for every version.
* **Fixes from the review of the 5.0 – 5.7 work:** explicit ctypes prototypes for `OpenProcess`/`GetExitCodeProcess`/`CloseHandle` in `plugin_builder` (default `c_int` restype truncated 64-bit handles, so a live build could look dead and a dead one alive) and in `win_apps._exe`; Launcher entries with an empty or non-engine `InstallLocation` no longer register the current directory / a random folder as the engine; `install_plugin` restores the previous plugin if the swap fails (never leaves the project plugin-less); `local_package` rejects a local build whose source fingerprint differs from the shipped source even when `VersionName` is unchanged (the fingerprint is written with the build status); `_has_build` requires an actual file in `Binaries/`; UE 5.3 now expects Visual Studio 2022 (C++20), not 2019.
* **Tests:** 16 mouse unit tests (coordinate conversion, absolute normalisation, closed-loop verification, clicks/drag/scroll and error paths) and 4 UE 5.9 / bug-fix regression tests; 424 in total.

## 1.6.0
## 1.6.0

* **The second brain is a system-level Windows agent now, not only an Unreal one.** Pixie judges her own limits and hands complex tasks to the stronger model even when they are about Windows itself: PowerShell or cmd scripts, installing/updating/configuring software, environment setup, bulk file work, searching logs across disks, long multi-step maintenance — `claude_delegate` gained kinds `windows` and `system` (no Unreal zone is locked for them; explicit `files` still lock the named Windows paths, `files` may be left empty for a system-wide task). The delegation prompt, the Pixie system prompt and both heavy agents' prompts teach this split.
* **Whole-PC tools for both brains:** files anywhere the user can write (relative to the working folder, absolute, `~`, `%VAR%`), delete, cmd **and** PowerShell commands, plus desktop and system tools published on Pixie's MCP endpoint — open_app, open_url, focus_window, type_text, press_key, window_control, system_info, list_processes, kill_process, list_windows, screenshot, clipboard. Claude Code additionally receives the user profile and the fixed drives as `--add-dir` (config `claude_system_access`, default on). Safety is shared with Pixie's own terminal: Windows, System32, Program Files, ProgramData\Microsoft, boot/recovery, drive roots, the user profile folder itself, the engine folder and Pixie's own folder are never written or deleted; destructive disk/system commands are refused; critical processes are never killed.
* **No more talking over the user mid-phrase:** the Gemini Live automatic activity detection is tuned from config (`vad_silence_ms` 1150, `vad_prefix_ms` 300, `vad_end_sensitivity` low) so a short pause no longer ends the user's turn, and a local hold (`voice_hold_ms` 450, bounded to 4 s) keeps the first audio chunk of a reply back while the microphone still hears the user's voice. Interrupting a held reply drops it cleanly.
* **Delete sessions in the second-brain window:** every session row has a ✕ (a running session asks first, is stopped and its zone unlocked); **Clear** removes all finished sessions. Deleted sessions are never announced by voice. New `JobManager.delete`, `claude_tools.console_delete`, `console_clear_finished`.
* **Voice input card in Settings (one card):** choose **Free talk / Mic on-off / Push-to-talk** and set the push-to-talk hotkey (default **Ctrl+Shift+Space**; hold to talk, release to stop) with a capture pop-up. Toggle mode switches the mic on and off with its key (starts off), push-to-talk listens only while the key is held. The mode is applied by a running Pixie without a restart, shown in the panel menu and its mic hotkey is changeable there too. Every new text is in all 8 languages; mode labels fit the switch at any window width (auto-width) and hints wrap inside the card.
* **Tests:** 27 new tests (voice modes, push-to-talk detection, VAD settings and reply hold, session deletion, whole-PC safety guards and file/command tools, Claude's open dirs, delegation prompts, new texts in every language); 404 in total.


## 1.5.3

* **Drop-down lists open again:** in 1.5.2 the UE version picker and the lists in Settings closed the moment they opened (Windows handed the focus back to the window when the mouse button went up). They now close on a click outside, Esc, moving the window or switching to another app.
* **The home window fits its content:** no empty band under Exit; it grows when the update banner appears, and a size you set by hand stays. The second-brain card no longer has an empty gap while Claude is being checked.
* **Starting Pixie shows only the loading card:** a rounded card in the middle of the screen (it can be dragged) instead of a whole window with the card inside; the home window comes back when Pixie is ready.
* **Light theme:** the Pixie capsule is indigo. The theme button shows a crisp drawn sun / moon instead of blurry font glyphs.
* **Crisp status dots:** the dot in the Pixie capsule, the second-brain lamp (Claude and OpenRouter) and the wizard's dot are drawn smoothly, with a halo, a rim and a highlight.
* **Emoji in lists:** personalities like "🎮 Witty Gamer Buddy" show a sharp colour icon level with the text, in the field and in the open list.

## 1.5.2

* **Second-brain window on 4K / high-DPI screens:** the window now scales with Windows (200 % and up). Before, the text grew but the message box, chips and margins kept their 100 % size, so the hint under the box ran under the send button and got cut off.
* **A clearer message box:** a blinking caret shows where you type, the hint text disappears with the first character (also on paste), and an empty box can no longer be "selected" into a blue bar.
* **Resizable sidebar:** drag the edge between the sessions list and the chat to make it wider or narrower; click it to collapse or expand the sidebar.
* **Crisp icons:** the send arrow, the status lamp, the sparkle and the session dots are drawn smoothly (antialiased) instead of with jagged edges. A long task title no longer squeezes the Stop button.
* **A proper drop-down list:** the UE version picker and every list in Settings open Pixie's own rounded popup with hover and the current value highlighted, instead of the plain system menu with a white frame.
* **Home screen:** no scrollbar along the window edge (the mouse wheel still scrolls); the voice / personality line no longer has an emoji sitting off the text line.
* **Pixie Pro is cheaper:** $10 / month or $100 / year.

## 1.5.1

* **Follows the Windows theme:** a new **System** option next to Light and Dark (first-run wizard and Settings). New installs start with it and match the Windows app mode; a theme you already picked stays.
* **Windows open in the middle of the screen:** the home screen, the wizard and Settings used to appear in the top-left corner. On a small or high-DPI screen (760 px at 150 % on a 1080p laptop) a window is shrunk to fit above the taskbar.
* **No more text running off the edge:** at 125 % / 150 % Windows scaling wrapped texts were twice scaled and ran past the right side of their cards — fixed everywhere. Also: the status line in the dark capsule wraps instead of being cut off, a long assistant name no longer pushes the Start button out, the update banner and the loading screen fit the window, long microphone/speaker names no longer widen the settings, key/license/path fields stretch with the window, long project paths wrap in the wizard summary.
* **Update banner at the top:** it used to sit under Exit and scrolled the home screen away from the Start button on launch.
* **Small things that were missing:** Ctrl+S saves and Esc closes Settings, closing Settings with unsaved changes asks first, Enter activates a license key, Enter is "Next" in the wizard, Esc leaves the Claude/OpenRouter page, a hint on the theme button, the theme in the wizard summary, the Pixie icon on every window (it was Tk's feather), language names without the stray "GB"/"RU" letters, the Settings list repaints when the theme is switched, Back/Next and Save/Close never leave a short window.

## 1.5.0

* **Unreal Engine 5.0 – 5.8.** Pixie now works with every UE 5 version, not only 5.8. The home screen lists 5.0 … 5.8 and follows your project's engine as before.
  * Pixie's engine knowledge is split into rules that hold in every UE 5 version plus a short note per version: Python 3.9 in 5.0 – 5.3 and 3.11 from 5.4, the asset registry's `class_names` (5.0) versus `class_paths` (5.1+), legacy input (5.0) versus Enhanced Input (5.1+), `get_editor_world` removed in 5.8, the compiler each engine needs. The model reads the notes for your version before writing editor code, and the tested recipes are shared by all versions.
  * Every script Pixie sends to the editor is Python 3.9-compatible and feature-detects the API, so one set of tools serves all versions.
* **PixieBridge for 5.0 – 5.7 is built on your PC.** A C++ plugin has to be compiled for one exact engine version. Pixie ships the 5.8 build; for other versions it compiles the same source **once** with your own engine (`RunUAT BuildPlugin`) in the background — about 5–10 minutes — and installs it into the project. The home-screen card shows the progress; if Visual Studio with *Game development with C++* is missing, it says which one to install, and everything except Blueprint graph editing keeps working meanwhile. A failed build keeps its log; **Retry** starts it again. Paths with non-Latin characters (e.g. a Cyrillic user name) are handled.
* **PixieBridge:** the BSP brush command no longer uses a 5.1-only API on 5.0.
* **Fewer hard-coded "5.8"** in the prompts and tools — Pixie talks about the engine you actually use.
* **Tests:** 29 new (377 in total): every editor script parsed as Python 3.9, a lint that every newer-than-5.0 engine API in the plugin source sits behind a version guard, engine discovery (Launcher, source builds, a custom folder), and the plugin build with a fake and a real `RunUAT.bat`. The new builder also compiled PixieBridge against a real UE 5.8 on a PC with a Cyrillic user name (8.5 minutes, success).
* **Repository:** new screenshots, a second-brain section, older release notes moved to CHANGELOG.md.

## 1.4.0

* **The second-brain window:** a Claude-Code-style window for the heavy model, Claude or OpenRouter alike. A session list on the left (with state dots), and the live transcript of the selected task: the model's thinking, every tool call (green or red by its result) with its output, its answers in light markdown, cost and elapsed time. Open it with the new sparkle button on the floating panel, **Ctrl+Alt+B**, or **Second brain ↗** on the home screen.
* **Talk to the heavy model directly:** type into the window while a task works — the message reaches the model at its next step (Claude through `--input-format stream-json`, OpenRouter before its next request), and nothing typed is lost if the model was just finishing. A finished task continues as a chat in the same session (Claude `--resume`, OpenRouter keeps its conversation). **New chat** starts a task of your own without going through Pixie's voice. For Claude, **Open in Claude Code ↗** opens the real CLI on that session, with Pixie's Unreal tools attached.
* **The second brain is no longer boxed in:** Claude Code gets its full tool set (files, search, web fetch/search, subagents, Pixie's Unreal MCP tools, and the shell when allowed). OpenRouter gets `find_files` (glob) and `fetch_url` (documentation pages as text), 100 steps per task instead of 30 (existing configs are migrated; the per-task cost limit remains the brake), and long tasks no longer overflow the model's context (old tool outputs are shortened).
* **How it reaches Unreal:** both brains call the running editor through Pixie's own MCP endpoint (`ue_*`, `ue_bp_*`, `execute_unreal_python`…) with a per-task token and Pixie's resource locks — the same tools and the same undo history as Pixie's voice.
* **A new look for the whole app:** the home screen, settings, the first-run wizard and the Claude/OpenRouter pages are rebuilt in the floating panel's style — one dark status capsule with Start/Stop, hairline groups, capsule buttons, emoji-free labels, wrapped status texts that are never cut off, and a theme toggle in the corner.
* **A new website:** pixie-ai.pro is one calm scrolling page in the same style, with a live CSS model of the floating panel, the second-brain window and the same pricing, download, lost-key and FAQ sections. The privacy policy now describes the optional OpenRouter integration.
* **Tests:** 31 new tests (job transcripts and inboxes, console follow-ups for both brains, Claude stream-json follow-ups and the interactive window, OpenRouter inbox/history/new tools/context trimming, config migration, the hotkey, translations); 348 in total.

## 1.3.13

* **The model picker is a searchable list inside the window:** the OpenRouter page no longer opens a dropdown with 400+ models over the whole screen. **Choose a model** opens a list inside the page — a search box (every word matches a name or an id: `deepseek flash`, `claude opus`), rows with the live price (`$0.15 / $0.60 per 1M tokens`, `free` for `:free` models), 30 rows at a time with **Show more**, and **Update prices** to re-read them from openrouter.ai right now.
* **Prices are synced with openrouter.ai:** the list and its prices come from `GET /models` and are cached in `openrouter_models.json`. Pixie refreshes them on every app start (at most once per 6 hours), when the page opens and on demand; offline the picker keeps the prices of the last successful sync, and the page shows when they were synced.
* **Back / Done no longer leave an empty window:** both buttons called a handler that closed the page without packing the home cards back — the window stayed blank. They now return to the home screen.
* **Everything fits the window without scrolling:** the done state is one **Done — back to home** button, a finished step drops its long explanation, and step 1 collapses to "key accepted + Change the key" once the key is known (528–693 px of content in an 839 px page instead of a scroll).
* **Tests:** 9 new tests (model sync + timeline, offline fallback, picker search, page wiring); 317 in total.

## 1.3.12

* **The update banner works again:** the check no longer dies on GitHub's JSON API. Anonymous API calls are limited to 60 requests per hour per IP — behind a shared or VPN address GitHub answers 403 "rate limit exceeded", the error was swallowed silently and a freshly published release never showed up. When the API gives nothing, the newest version is now taken from the `github.com/.../releases/latest` redirect (`Location` header, no page downloaded, no API quota), so v1.3.11 is detected immediately.
* **The banner sits under the Exit button and is fully readable:** the home screen is a scrolling column now, and the update card is its last block (a card in the column, it can no longer cover the buttons above it). The column scrolls down to the card once, when it appears. Before, the card was given 66 px instead of the 162 px it needs — the buttons were cut off — and on a shorter window it collapsed to 9 px and was invisible.
* **Light/dark switch repaints the whole home screen:** the scroll container now recolours its background when the theme is switched on the fly.
* **Tests:** 4 new tests for the rate-limit fallback (redirect `Location` parsing, junk URLs, injected stubs never touch the network); 308 in total.

## 1.3.11

* **Second brain for heavy tasks — now with OpenRouter:** the home screen card is now called **"Second brain for heavy tasks"** and has a **Claude / OpenRouter** switcher. Claude works exactly as before (Claude Code CLI with your subscription); OpenRouter connects with one API key — paste it into the in-app page, pick any tool-capable model from the live list (DeepSeek, Qwen, Claude, GPT… with context size and price shown), and Pixie hands the heavy background work to it. The key is stored DPAPI-encrypted; the model list is filtered to models that really support tool calling, and the default suggestion is DeepSeek V4.1 Flash.
* **Safe by default:** OpenRouter tasks have a step limit (`openrouter_max_turns`), a time limit (`openrouter_timeout_min`) and a per-task cost limit (`openrouter_max_cost_usd`, $0.50 by default, `0` = off); the real USD cost comes back in `usage`. API keys are removed from every child process (`OPENROUTER_API_KEY` included).
* **What the OpenRouter agent can do:** local file tools (`list_dir`, `read_file`, `write_file`, `edit_file`, `search_files`), `run_command` for builds and checks, and the running Unreal editor through Pixie's own MCP endpoint with the task token and resource locks. Writes are confined to the project folder and the task's zone; the engine folder and Pixie's own folder stay read-only.
* **Voice understands both brains:** `claude_delegate` takes `provider: auto | claude | openrouter` (`auto` = the brain selected on the home screen), so asking for Claude, DeepSeek or OpenRouter by voice routes to the right one; panel flashes, lock messages, announcements and undo titles name the actual provider.
* **Two-step connection page:** the OpenRouter page inside Pixie explains both steps, checks the key against OpenRouter before saving it, and lists models only once the key is accepted — all texts in 8 languages.
* **Tests:** 33 new tests for the OpenRouter client (status, tool-capable model list, path/zone rules, MCP, agent loop, cost/step/cancel limits, delegation, localisation); 304 in total.

## 1.3.10

* **Activation no longer depends on the system proxy:** the license request now connects directly (ignoring the Windows/env proxy) and only falls back to the system proxy if the direct connection fails. A closed VPN/proxy client (v2rayN, Clash and similar leave `ProxyEnable=1` with a dead `127.0.0.1` port in the registry) no longer makes activation fail with "the first activation needs internet" while the network works fine.
* **Pasted keys are cleaned:** line breaks, spaces, quotes and a `pixie://license/` prefix are stripped before the key is verified, sent to the server and saved. A key copied from a wrapped email or a chat message now activates instead of failing to decode or coming back as "key not found".
* **Clear activation errors:** a key unknown to the server now says so directly ("This key was not found on the activation server…"), an unexpected (non-JSON) reply has its own message, and the technical cause of a connection failure is written to `pixie_license.log` (keys are never logged).
* **A license that disappeared from the server database no longer turns Pro off:** the daily online check treats "not found in the database" as unknown (the RSA signature already proves the key was issued by us), while explicit revocations, device transfers and expiry still deactivate Pro. This protects paid users after a DB restore or re-seed.
* **Tests:** 20 new tests for key normalisation, direct/proxy request order, activation errors, unknown-key validation and the new messages in all 8 languages; 271 in total.

## 1.3.9

* **Lights actually get their colour:** `LightColor` was silently written as `[0, 0, 0]` (the engine's ToolsetLibrary reports success but zeroes FColor). Colours are now converted to `unreal.Color(r, g, b, a)`, read back and verified — a wrong value is an error, not a "done".
* **One-call materials:** new `ue_set_material` tool assigns a material to an actor or a Blueprint component (with slots) and verifies it; property tools now point to it instead of failing on `Material` / `OverrideMaterials`.
* **Blueprint templates stop ignoring parameters:** aliases like `message -> text` and `rotation_speed [0,0,180] -> Yaw 180°/s` work, unknown parameters are refused before anything changes, and the reply lists the values actually used.
* **Heroes are visible:** a new Character Blueprint automatically gets the project's default character mesh + animation blueprint, and spawning any actor without a mesh returns a clear warning (surfaced as ⚠️ instead of ✅).
* **On the floor, not half-buried:** a spawned or moved actor that straddles a solid surface is lifted to stand on it (`snapped_to_surface` / `floor_note`); labels stay unique (`Floor` → `Floor (1)`).
* **Better recovery from errors:** ambiguous names list candidates with class and coordinates; "Actor not found" lists similar/available labels and a hint; error details are no longer stripped by the bridge. `ue_api_lookup` understands `Class method` queries with a space.
* **Windows:** `open_app` never falls back to a browser (web shortcuts and URL Start-menu entries are filtered, web requests are sent to `open_url`), localized/UWP apps are found by their English name for focus/type/close, `close_by_name` verifies the window is really gone, `manage_file` understands `~` / `%USERPROFILE%` / `Downloads/...`, and terminal commands run through a UTF-8 batch (`chcp 65001`) so Cyrillic no longer turns into `??????`.
* **More honest voice replies:** the prompt now requires checking the echoed tool values before saying "done", and the system prompt carries the real user folders and Windows 11 version.
* **Tests:** 35 new regression tests; 251 total. Re-verified live on UE 5.8 (19/19), Windows (16/16) and the agent core (14/14).

## 1.3.8

* **One-click update:** the update banner now has **Update now**. Pixie downloads the new installer with a progress bar ("12.3 of 85.0 MB"), can cancel it, then installs silently into the same folder and restarts by herself. Your API key, licence, settings and the Claude sign-in stay as they are (a spare copy of the settings is kept and put back if anything goes missing). **Release page** is still there as a small link. Works from 1.3.8 on: updating to 1.3.8 itself still goes through the release page.
* **Claude download progress:** while Claude Code is being installed, the Connect Claude page shows a progress bar and "Downloaded X of Y MB (P%)" instead of only a waiting text.
* **Tests:** 9 new tests for the download, the settings backup and the progress.

## 1.3.7

* **Undo works step by step:** saying "undo" and then "undo again" really reverts two commands back. "Undo the last two/three" is one call (`ue_undo` now takes `steps`), a partial result is reported honestly as "N of M", and a duplicate call that was skipped is no longer marked as a success.
* **Honest counts and lists:** `ue_list_actors` now returns `count` = how many actors matched the filter (not cut by the display limit) and `total_in_level` = all actors on the level, with an explicit note; asset lists say when a limit cut them.
* **Play In Editor:** level-editing tools answer at once with a clear "stop the game" message instead of a misleading "Class not found"; asset loading falls back to `unreal.load_asset`; read tools warn that the level reads as empty while the game is running.
* **Levels:** `ue_load_level` no longer silently throws away unsaved level changes — `if_unsaved=stop` (default, asks the user), `save` or `discard`; `ue_save_level` and `ue_delete_actor` no longer report success when Unreal refused.
* **Ambiguous actor names** (for example "Cube" with 20 cubes) are refused for delete/move/rename/duplicate/property changes with the list of candidates instead of silently taking the first one.
* **Transforms:** `ActorLocation`, `ActorRotation` and `K2_SetActorRotation` are routed to `ue_teleport_actor`; spawn/teleport accept `(X=..)`, `(Pitch=..)` and dict forms and never report success for an unreadable location or rotation.
* **Faster start:** the UE script-library index is built in the background (no ~75 s wait on the first start), and the index file is written atomically.
* **Prompt tuning** from the live field test: name real items when asked "which/name them", say the result once and stop, undo steps, the `variable_set` input pin hint, and levels vs `ue_bp_create`.
* **Tests:** 7 new regression tests from the field run, 195 in total.

## 1.3.6

* **Update banner on the home screen:** a card below the Exit button (it cannot be dismissed) appears when a newer Pixie release is out or when the project's PixieBridge plugin can be updated. One click either opens the release download page or updates the plugin; if Unreal Editor is holding the old files, Pixie says so and updates the plugin as soon as the editor is closed. The GitHub check runs in the background and stays silent when offline.
* **Plugin updates are detected reliably:** PixieBridge is now 1.2.0, and a rebuilt plugin is recognised as an update even if its version number did not change (the binaries are compared). A newer plugin installed by hand is never rolled back.
* **Fixes:** "spawn actor" is covered by the Pro check again (the license guard had slipped onto a helper function); creating a Blueprint at a level path is refused for any `Maps`/`Levels` folder, `.umap` file or level-style name, with a hint to use `ue_load_level create=true`; flags sent as strings (`"false"`, `"0"`) are no longer treated as true, so "do not create / do not save all / do not recurse" do what they say.
* **Tests:** 27 new tests (update banner, its texts in all 8 languages, Pro guard on every Unreal tool, level guard, boolean flags), 185 in total.

## 1.3.5

* **New levels by voice:** "make a new level" creates and opens one (basic, empty or open world template). Switching levels no longer crashes the editor with "World Memory Leaks": Pixie's scripts no longer keep references to the old level's actors.
* **Placing next to things:** "put a sphere on top of the selected cube" or "move the chair to the left of the table" uses the real size of both objects, with left and right as you see them in the viewport.
* **Human figures:** "spawn a human" places the third-person character or the mannequin, not the first-person character that shows two overlapped bodies in the editor.
* **Fall damage template works on Characters**, overlap events of components are found when asked as plain events, and vector values like `[0,0,1800]` are accepted.
* **Shorter, livelier replies:** one or two sentences, and every personality was tuned to match.
* **After an editor crash** Pixie says once that Unreal is not responding instead of repeating the last action and answer.
* **Second brain:** Pixie asks before handing work over, the engine folder and her own folder are read-only for the heavy agent, and your Gemini/OpenRouter keys are never passed to it or to terminal commands. The connection pages show what is going on. OpenRouter tasks also have a step limit, a time limit and a per-task cost limit.
* **Fixes:** safe rollback of Blueprint edits in headless runs, background task cancel and lock races, damaged config values, unit tests in the release build.

## 1.3.4

* **Second brain for heavy tasks:** the home screen card switches between **Claude Code** (one click: install and sign in with your Claude Pro/Max subscription, no API key) and **OpenRouter** (paste one API key, pick any tool-capable model — DeepSeek, Qwen, Claude, GPT… — with its context size and price shown; the key is stored encrypted). Pixie hands C++, debugging, refactoring and builds to the selected brain, which works **in the background** while you keep talking. It gets the running editor through Pixie's own tools, and its edits are undoable steps. API keys in your environment are hidden from it, so Claude never switches to per-token billing by itself, and OpenRouter tasks are capped by steps, time and cost (`openrouter_max_cost_usd`, 0 = off).
* **No conflicts:** the files and assets of a heavy task are locked. If you ask Pixie to change them meanwhile, she says the second brain is working on that part. When the task ends, Pixie tells you the result.
* **Blueprint templates:** fall damage, health, damage zone, rotator, key toggle and print message, each built by one voice command, with names checked against the engine. If a step fails, the Blueprint is rolled back.
* **Existing logic is kept:** wiring a new action to an event that already has logic adds a Sequence node instead of cutting the old wire.
* **Plugin installs itself** for the project's engine version (no button).
* **Gemini 4 Live by default**, with an automatic fallback to the next model if your key does not have it yet. The other models are still in Settings.
* **The API key is encrypted** in config.json (Windows DPAPI). A `GEMINI_API_KEY` environment variable takes priority.

## 1.3.3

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

## 1.3.2

* **New look:** the whole app now matches the floating panel. That includes the dashboard, the first-run wizard, the settings and the loading screen. A light theme is included.
* **Undo for everything:** every editor change Pixie makes is one undo step. Undo it from the panel, by voice or with Ctrl+Z, and see the history of recent actions on the panel.
* **Materials:** create materials and instances, read and edit material graphs.
* **Enhanced Input:** create Input Actions and Mapping Contexts, bind keys, and add Enhanced Input event nodes to Blueprints.
* **Fewer, clearer tools:** overlapping tools were merged, so the model makes fewer wrong picks.
* **Long sessions:** context compression keeps long voice sessions going. A short recap is restored after a reconnect.
* **Large design documents:** documents that are too long to keep in the prompt are searched on demand.
* **Safety:** editor Python is checked before it runs, and dangerous terminal commands are blocked.
* **Fixes:** actor rotation and attachment changes now land in the undo history. Rotation values are no longer swapped between axes.

