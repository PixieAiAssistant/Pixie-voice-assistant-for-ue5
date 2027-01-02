# Changelog

Every release with its installer is on the [Releases](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases) page.

## 2.3.9

* **Interactive second-brain approvals.** Review native permission requests inside Pixie's shared chat with provider-supported choices, including one-time approval, denial and cancellation. Codex, Claude Code, OpenCode, Gemini CLI and OpenRouter now use explicit request handling instead of blanket automatic authorization. Native first-run sandbox setup may still require the provider's own terminal.
* **Provider-specific model and reasoning choices.** Load actual model catalogs and supported effort levels, account for known Codex plan restrictions, and validate selected settings before starting a turn. Account-dependent availability is not guaranteed by catalog metadata. Legacy personal Gemini CLI access is no longer assumed; Gemini Live is unaffected.
* **Reliable chat lifecycle.** Preserve chat model selection, correlate tool events and approval requests with the correct run, prevent stale actions from affecting other chats, and report incomplete or failed sessions accurately. OpenRouter checks spending limits before continuing tool execution.
* **Consistent interface.** Provider settings replace automatic terminal opening. Approval cards, catalog states, and controls use Pixie's visual style, fit compact windows, and are localized across all eight supported languages.
* Regression and native metadata checks completed; live inference and every provider/account combination were not independently exercised.

## 2.3.8

* **Reliability and correctness audit.** Hardened Unreal project and map selection, dependency failures in multi-step commands, resource locking, Blueprint graph edits, and verification of Undo/Redo results.
* **Safer cancellation and recovery.** Background jobs cannot resume cancelled work or release resource locks prematurely. Local generation validates completed checkpoint outputs before reuse and preserves recoverable work on shutdown. Installation and Blender repair handle interrupted downloads and missing files more reliably.
* **Settings and assistant stability.** Atomic settings updates, safer project and GDD changes, more robust audio recovery, provider error reporting and session lifecycle, and attachment handling.
* **Preview and interface improvements.** Bind approval to the exact displayed image, improve panel positioning and progress feedback, and localize new messages across all eight supported languages. Gemini Live still chooses the material workflow for both generated and approved attached references, with a timed local fallback.
* **Updates and distribution.** Installation-specific update backups, safer rollback, stricter tagged release validation, and more reliable website promotion and purchase confirmation flows.
* Regression suite and live Unreal Engine 5.9 integration checks completed; other supported editor versions, all GPUs, and every provider were not independently tested in this audit.

## 2.3.7

* **Prepare attached photos automatically.** Pixie isolates objects from simple backgrounds locally and uses FLUX to remove more complex backgrounds. Review only the prepared image, then proceed with the selected 3D workflow.
* **Use attached material references directly.** Turn a supplied sample into a seamless material at up to 2K without generative redrawing. Request an edit to use FLUX instead, with the same iterative approval window.
* The object and texture approval windows, instructions and new progress messages follow all eight Pixie interface languages.
* **Bounded generation cache.** Explicitly cancelled unpublished jobs are cleaned up. Failed checkpoints are retained for recovery; at the next generation, old failed jobs are removed after seven days or oldest-first above 5 GiB. Published/imported sources and active jobs are protected. Unmarked older caches are not automatically deleted.

## 2.3.6

* Uploaded photos and edited photo references now use the same material classification as generated references, after review and before geometry. If the scene depicts one repeating surface, FLUX creates the material swatch from the exact approved reference; otherwise the unique-texture workflow is used. Internal swatches do not trigger a second approval window.

## 2.3.5

* **Silent review and revision for local FLUX images.** Review the generated object reference or seamless texture in Pixie's shared interface theme. Approve, cancel, or describe a specific change by voice or in the review field. FLUX edits the exact displayed image and shows the revised result for another decision. No geometry, material processing or Unreal import begins before approval.
* Revisions are checkpointed independently, preserving the previous reference if an edit fails. Successful imports remove the temporary revision images as part of automatic cache cleanup.

## 2.3.4

* **Preview before local 3D generation.** Pixie shows the generated reference and waits for your on-screen or spoken approval before choosing the texture workflow and starting geometry. Decline to stop without spending time on the heavy 3D stages. An interrupted approved job can resume using the same reference.
* **Automatic cache cleanup.** After a successful import and requested placement, Pixie removes temporary generation files while retaining the final reimport sources and geometry for later material changes. Failed or cancelled jobs keep their recovery data.

## 2.3.3

* Undo and Redo project isolation now checks the actual configuration value even when Windows assigns two changes the same modification timestamp. Unreadable settings temporarily disable journal access rather than using a stale project.

## 2.3.2

* Fixed release validation for Windows temporary folders using short (8.3) path names. The project detection already resolves the actual path.

## 2.3.1

* More resilient local generation checkpoint writes and staged plugin installation when Windows briefly locks a file.
* Fixed clean Windows CI packaging: install the optional CPU test dependencies before testing, then remove them before building the lightweight client.

## 2.3.0

* **Local 3D assets in Unreal Engine.** Enable the optional local model pack, ask Pixie for a static prop, and she generates a textured mesh, optimizes it, imports it and places it in the current level. The heavy generation runs on your PC. Gemini Live selects a repeating-material or unique-texture workflow from the generated reference; a local analysis is available when it cannot answer.
  * Image references, regular material creation, 2K textures, estimated PBR maps, normal baking, LODs, collision and adaptive Nanite support. The importer validates the current project before placing the asset. Results are generated assets, not guaranteed final production art; rigging and animation are separate tasks.
  * Pixie finds an existing compatible Blender installation or offers to download the optional portable runtime and model pack to your chosen drive. GPU stages run separately; interrupted work can resume from completed checkpoints. NVIDIA 12 GB VRAM recommended; 8 GB is experimental and may encounter memory errors. Full end-to-end testing was done on UE 5.9; earlier adapters have not been independently run with this feature.
* **Attachments and progress.** Attach a photo, drawing or file through the paperclip or drag and drop, then send the command. The progress panel shows long-running jobs, without presenting unknown remaining time as a precise estimate.
* **More reliable Unreal workflows.** Automatic project/version resolution, native normal baking where available, verified placement and material application, and direct local generation routing even when the second brain is connected. Multi-step requests continue without an extra spoken prompt between steps.

## 2.2.2

* **When Google's limit for a voice model is used up, Pixie goes on at once with the other one** instead of trying the same model three times first. She keeps the end of the conversation, and returns to the model you chose by herself later.
* If both models are used up, a message says so and when the daily limit starts anew; Pixie tries again every minute.

## 2.2.1

* **Finished steps are no longer done again.** When one of several actions did not work, the ones after it used to run anyway, and then the whole plan was repeated: a message could be sent twice and a program opened three times. Now the rest waits for the failed step, and Pixie always sees what is already done.
  * «Typed» is said only when the text has really appeared in the field.
* **Sending asks for your yes on websites too:** Telegram, WhatsApp, Discord and other messengers in the browser, and comment fields. Before, only the separate programs asked. Enter in a search does not ask.
* **Icons without a name are found in about 2-6 seconds** instead of hanging for 13 and giving up: light Google models are asked first, the big ones answered in 12-45 seconds. If the icon is not there, Pixie says so and does not press the one next to it.

## 2.2.0

* **Several cursor actions in one request.** «Открой настройки, найди звук и выключи его» is carried out to the end: Pixie plans all the steps at once and does them one after another, waiting for pages and dialogs that open in between.
  * She stops at the first step that fails or is not clear, and knows what is done and what is left. Sending, buying and deleting still need your spoken yes, each time.
  * «Стоп» or Esc twice ends the chain; any other words pause it.
  * If a request had several parts and she stopped early, she is reminded once to finish.
* Icons without a name: when Google's vision model is silent for 4 seconds, a second one is asked too, instead of waiting up to 25 seconds.
* A picture and its own caption (a contact, a tile) are one thing, not a choice between two.

## 2.1.0

* **New look of the app.** A wide window with a panel on the left that stays on every page: Pixie's living sphere shows her state, «Start» and the menu are always at hand. Home, settings, the first setup, the connection pages, the questions and the second brain's window share one calm black-and-ivory style in both themes. The control panel and Pixie's chat stay as they were.
  * Leaving the settings with changes offers to save, to drop them or to stay.
* **Drag-and-drop by voice.** «Перетащи отчёт в папку Архив», «перетащи файл в другое окно», «поставь громкость на 70 %», «перенеси слой выше фона».
  * Works inside a window, between two windows (if one covers the other, Pixie puts them side by side) and with the desktop; sliders are set in per cent; a list item can be put above or below another one.
  * Only the named file is moved, even when several are selected; the whole selection goes when you ask for it.
  * Esc twice, or your hand on the mouse, puts the thing back. Dropping into the recycle bin, a messenger or a web page from another program needs your spoken yes.
  * «Done» is said only when the thing has really left its place or the target has changed; a mere selection does not count.
* A caption next to its control («Громкость» and its slider) is no longer an ambiguity; «папка…» and «файл…» in a request are understood.
* Two Explorer windows are no longer mixed up when Pixie looks for a file in one of them.

## 2.0.0

Pixie gets a cursor of her own: say «нажми…» and she presses, types, picks and scrolls in any program.

* **Cursor control (optional).** Turned on by one button in the first setup or by the switch under «Start»; the files download in the background with a progress ring and the time left.
  * **A second cursor**, not yours: its own design, a drawing for every state (searching, clicking, typing, scrolling, waiting for a yes, done, not found), gone after 5 seconds of rest.
  * **How it aims:** Windows UI Automation first, then Windows text recognition, then the OmniParser v3 icon detector (MIT) on the graphics card through DirectML, or on the processor. Nothing is guessed from the video: what is not found is said to be not found, and every action is checked afterwards. Typical time is 0.4–0.8 s.
  * **Light:** no large models, no video memory reserved, no paid services. The detector is loaded only when a window gives neither names nor text. An icon without a name is picked with one request on your own Gemini key.
  * **Safe:** Esc twice stops her; deleting, buying, sending and the like need your spoken yes; passwords are never typed; password managers are painted black in every picture, and typed text is not written to the log.
* **Fewer comments during a task.** In a request of several steps Pixie works silently and tells the result.
* **Unreal tools**
  * A long reply of the editor that came in pieces was read as broken. A step the editor had already received could be run twice after a lost connection: now Pixie says it may or may not have been done.
  * Renaming or duplicating with a bare name keeps the folder. A script may check with `hasattr` whether an API exists. Projects saved as UTF-16 are read.
  * Material instances: a missing texture emptied the parameter and `"false"` turned a switch on; now the whole batch is checked before anything is written.
  * Undo after a command that deleted an asset says so instead of «it changed nothing».
* **Game assets:** Blender started by the second brain could hang and always ended in an error; an old file is no longer taken for a result. Normal maps are DirectX (Unreal's convention), bricks, stripes and hexagons tile without a seam, large textures need less memory.
* **Second-brain window:** the list of sessions scrolls, the hint cards fit a narrow window, clearing keeps the running task open, Ctrl+C works in any keyboard layout.
* **Interface:** readable selected buttons in the light theme, even margins and switches, no stray scroll bars, a design document is shown as attached only when it exists, one form of address in German.
* **Tests:** `test_cursor_control.py`, `test_audit_200.py`.

## 1.9.9

What Pixie cannot do herself she hands to the second brain on her own, and Blender is found wherever it is installed.

* **What Pixie cannot do herself goes to the second brain — in every area, without being asked.** «Поставь банан» ended as one yellow cylinder; «не похоже на банан» only got it resized, and the second brain was called at the fifth request.
  * Pixie is pointed to `claude_delegate` in the same reply when she says she cannot, when the user rejects the result, and when the same tool fails twice (`promise_watch.py`). Safety blocks, licences and zones locked by a running task are never worked around this way.
  * The brief now carries the user's last phrases, so «перед холодильником» is not lost; a model for the level is done only when it stands there and the failed placeholder is removed.
  * If the selected brain is not connected, another connected one takes the task (never one that bills per use), and Pixie says which.
  * A started task is no longer announced as finished.
  * **Tests:** new `test_escalation.py`.
* **Blender is found wherever it is installed.** Blender 5 registers `.blend` files under a new name (`blender.5.3`), and one installed straight into `D:\` was reported as «нет на компьютере», so models were made without it. Pixie now asks the registry (file type, installed programs) and looks on every local disk, on the Desktop and in Downloads; `blender_path` may also be a folder. The advice to set the path in Settings, where no such field exists, is gone. Checked with Blender 5.3.1: FBX, OBJ, GLB.

## 1.9.8

OpenCode becomes the default second brain, the Windows audit after the live stress run keeps programs and unsaved work safe, Notepad works on the active tab, and Pixie reads text that cannot be copied.

* **Audit after the Windows stress run — programs and unsaved work are safe now.**
  * **Stop / Exit no longer closes the programs Pixie opened.** Windows makes every program she starts a child of her process, and Stop ended the whole tree (`taskkill /T`): Unreal Editor, Notepad or a game opened by voice was killed without saving. Only Pixie herself and her helpers (second-brain CLIs, commands) are ended now.
  * **Settings can be opened while Pixie is running.** It used to switch her off; now she keeps running, and Save restarts her only when a setting she reads at start has changed.
  * **config.json can no longer be replaced with defaults** when an antivirus or the other Pixie process holds the file for a moment (home window, panel, licence activation); a damaged file is kept as `config.json.broken`.
  * **A licence key pasted and saved with «Save»** instead of «Activate» is activated (it was dropped silently); a failed `pixie://` link says why.
  * **No ~20 s wait on every Unreal command** when the licence server cannot be reached: the daily check pauses for 15 minutes after a failure.
  * **Notepad:** «close without saving» presses the real «Don't save» button through UI Automation instead of blind Tab+Enter, and never touches the user's own tabs. A tab renamed by its first line is still recognised as Pixie's.
  * **Windows are found by program first:** «close Notepad» no longer picks a browser tab with that word in its title, and a browser is not closed because of one page.
  * **Keys:** unknown keys are reported as ❌; hotkeys recorded with Num Lock on no longer get an extra Alt.
  * **Files:** editing keeps the encoding (cp1251, UTF-16) and CRLF line ends, both in Pixie and in the OpenRouter agent; a long file is marked as cut instead of looking complete. Unreal `.ini` files saved as UTF-16 are handled.
  * **The second-brain card is shown without Unreal too**; an agent that dies later is reported on the home screen.
  * **Server:** «lost key» and moving to another PC pick the licence valid the longest, not the latest one (a gift month could hide a paid year).
  * **GDD:** a `.txt` saved in cp1251 or UTF-16 is read correctly. Uninstalling also removes `config.json.broken` (it holds the keys). `remote_apply.sh` deploys `site/assets` too.
  * **Tests:** new `test_audit_198.py`, `test_home_window_logic.py`.
* **OpenCode joins the second brain as a new connection method.** The home card switcher has a fifth brain — **OpenCode** (opencode.ai), one open-source CLI that connects the model providers itself (ChatGPT, Claude, Google accounts, an OpenCode account, API keys, OpenRouter keys …), so its `provider/model#variant` reference can be any model the user connected there. Everything works the same way as Codex / Gemini CLI: install through npm into the user's folder (portable Node.js by itself when missing) with live stages, a two-step connection page with the same sign-in card as Claude — Pixie runs `opencode auth login` hidden (no console), shows the CLI's official sign-in link (open in browser / copy), the page code for the device flow or the code field when the CLI asks for one, and picks the connection up by itself (`opencode auth list`); the login method is detected from the CLI itself (OpenCode `device`, provider OAuth links, …). Plus the second-brain window with live transcript and Stop, sessions that resume (`--session`), the model pop-up on the «Model» row (free `provider/model`, empty = OpenCode's default), model-variant reasoning levels, and `claude_delegate` with `provider=opencode`. Version-aware: v2 (`@opencode/cli`) gets `mcp.servers` + `provider/model#variant`, v1 (`opencode-ai`) `mcp.<name>` + `--variant`; Pixie's MCP server is passed through `OPENCODE_CONFIG_CONTENT` with a per-task token. The parser and command were checked against the real `opencode 2.6.6` binary: `auth list --format json`, `auth login opencode --method device` (link + `Enter code: …`), a provider OAuth link (`openai --method chatgpt-browser`) and real CLI errors.
* **OpenCode is the default second brain.** `heavy_provider` defaults to `opencode` (fresh configs and every fallback: the home card, `claude_delegate`'s `auto`, the second-brain window); Claude, Codex, Gemini CLI and OpenRouter stay one switch away.
* **Home card behaves like OpenRouter once connected:** the OpenCode action button is «Настройки OpenCode» and opens its connection page in the same window (no console); the page's done card has only «Готово — на главный экран».
* **OpenCode model drop-down like OpenRouter's:** the «Model» row opens the same searchable pop-up (search box, «Найдено: N · показано: M», rows in batches, «Показать ещё», «Обновить список»), fed by OpenCode's own catalog (`opencode models`, cached) — no prices; the first row is «По умолчанию (OpenCode)».
* **Console launch of npm `.cmd` shims fixed:** `open_console` passes the `cmd.exe /c|/k` script as a raw command line instead of a list — Popen used to escape its quotes as `\"…\"` and cmd answered `'"C:\…\opencode.cmd"' is not recognized` (the error on the screenshot).
* **Pixie runs OpenCode's native `opencode.exe`, not its npm `.cmd` shim.** `find_cli("opencode")` resolves the real executable: next to the global prefix (`…\node_modules\@opencode\cli\bin\opencode.exe`), the platform package, `~/.opencode/bin`, WinGet/scoop — the `.cmd`/`.ps1` wrappers are used only when no native exe exists on the PC. Status, hidden sign-in, `opencode models`, tasks and the window all launch the exe directly (same as the other vendor CLIs).
* **«Сменить аккаунт» on the OpenCode settings page:** the finished card now has a quiet secondary button that runs the same hidden sign-in again (link/device code) without dropping the current account if it is cancelled — the old connection is kept until the new sign-in really completes (a credential snapshot guards against the already-connected account answering "ready" at once), then the new account becomes the active one; the page also shows which account is connected (`opencode auth list`). A new sign-in drops the cached model catalog, so the picker immediately shows the new account's models.
* **Model drop-down hint:** a tooltip on the picker footer explains that OpenCode lists only the models available to the account (free tier + every provider connected in OpenCode).
* **Localization:** OpenCode texts in all 8 UI languages.
* **Tests:** new `test_opencode_brain.py` (57).
* **Notepad: the «Pixie's own tab» protection is gone — the active tab is the document.** Windows 11 Notepad names an untitled tab after the first line of its text, also when the USER pasted that text into the tab Pixie opened (`Без имени — Блокнот` → `*Впервые в Unreal Engine! — Блокнот`). The old ownership tracking (its-tab titles, foreign-tab snapshots, Ctrl+Tab hunting, the guard that refused to type) answered «Pixie's own tab is not active — the active tab is the user's document» and sent the model to `open_app('Notepad')` — a SECOND Notepad while the user's text stayed in the first; «закрой важно» switched tabs and closed the wrong one twice (08:13 run), and «перенеси текст» ended as a third `.txt` on the Desktop built from a screenshot. All that tracking is removed: `type_text` pastes into the active tab of the window it is given (the result names that tab), `window_control close_active` closes that tab (Ctrl+W, the other tabs stay), `close_by_name` closes the named document's tab when it is the shown one and the whole window for a program name ('notepad', 'Блокнот'), `close_opened` closes the windows Pixie opened and the tab it added to an already open Notepad while that tab is on screen. The window in front still wins over the last opened one, and the prompt/answers no longer mention «its own tab»: `open_app('Notepad')` opens a new empty tab, `type_text` writes where the user looks.
* **Text that cannot be copied: `read_screen_text`.** Pixie reads text off the screen with a vision model — a fresh full-resolution screenshot (the whole screen, or one window by its title) goes to Gemini and the transcribed text comes back with its line breaks, ready for `type_text` into Notepad or `manage_file write` into a file: pictures, PDF viewers, video frames, games, apps without selection. `hint` narrows what to read ('только адрес', 'первые 3 абзаца'); a model name that is gone for the key is skipped (checked live: `gemini-3.8-flash`).
* **Tests:** new `test_notepad_tabs_simple.py` (12); `test_ue55/56/58/59` updated to the active-tab model.

## 1.9.7

No more lag and blinking between screens, settings inside the home window, a compact second-brain card with the OpenRouter model chosen right there.

* **Settings open inside the home window.** The Settings button used to destroy the home window, build a separate settings window (every control popping in one by one) and build the home window again on Close — the app looked like it closed and reopened. Settings are now a page of the same window, like the second-brain connection pages, and the built page is kept between visits: the first open takes ~1.3 s, every next one ~10 ms. **«← Back»** replaces «Close» at the bottom; **Save** writes the settings and returns to the home screen, redrawn with the new name/language/project in place. Esc = Back; unsaved edits are asked about first; a theme tried but not saved is rolled back.
* **Root causes of the lag fixed:**
  * CustomTkinter hid and re-showed the whole window (withdraw → deiconify) to recolour the title bar — on window creation, when the main loop started and on every light/dark switch. Pixie colours the title bar itself through DWM, so CTk's trick is switched off for every window and pop-up.
  * `CTkOptionMenu._draw` and `CTkScrollbar._draw` ended with an app-wide `update_idletasks()`: inside a scrollable column every new drop-down re-laid out the whole column, which redrew the scrollbar, which flushed again. Building the settings page took 3–4 s (2.6 s of it in 8 drop-downs); the flush is skipped (Tk paints on its next idle pass anyway).
  * Pages (settings, Claude / OpenRouter / Codex / Gemini connection pages) are built while the window still shows the old screen and appear complete in one paint (`ui_theme.freeze_redraw`, `WM_SETREDRAW`); the theme switch repaints the same way. The home window is shown only once built and fitted (no 760 px → fitted-height jump at launch). Measured: connection pages ~0.2 s, Back ~0.05 s, theme switch ~0.1 s.
* **Compact second-brain card — the home screen no longer scrolls** (~700 px instead of ~830): one status row (lamp · a short status line · the provider's action button), the full explanation in its tooltip; the reasoning note and the image-generation details moved to ⓘ tooltips; the second-brain window capsule gets its own row only while Pixie runs; the model/reasoning rows hide while the selected brain is switched off and are rebuilt only when what they show changes (no flicker on status updates). The window may grow up to 880 px (screen permitting) instead of scrolling when the update banner is shown.
* **OpenRouter model chosen on the home screen, not twice.** The model was picked both on the card and as step 2 of the connection page. The card's «Model» row is now a real drop-down (searchable, prices per 1M tokens, the current model first, «Update prices»); the connection page holds only the API key and says where the model is chosen.
* **Second-brain logic fixes:** «Choose model» (key works, no model yet) opened the connection page without a model choice — it opens the drop-down now; the «no model» status text pointed to the connection page (fixed in 8 languages); an open model list vanished when the card redrew and the next click on «Model» did nothing; the settings page showed «Home» in the window title.
* **Localization:** new short texts in all 8 UI languages.
* **Tests:** new `test_ui_flow_197.py` (15); the OpenRouter picker source test follows the new design; full suite 769 tests, OK.

## 1.9.6

Stop button freeze fixed for real, plus model and reasoning controls for every second brain.

* **Stop no longer freezes the second-brain window — root cause found.** Hovering the Stop button called `_draw_composer()`, which deleted and recreated the canvas item under the cursor; Tk immediately sent `<Enter>` again, so the Tk thread span in an endless hover-redraw loop and never processed the click. Hover now updates the existing item with `itemconfigure` (no redraw), the composer is not rebuilt from hover, `JobManager.list()` is a lock-free snapshot for UI polling, `_poll` always reschedules after a TclError, and Stop sets the cancel flag immediately before the background `jobs.cancel`. Verified with a real mouse click in a live Tk probe: the job is cancelled at once and the UI stays responsive (~44 ms worst update).
* **Model choice for all second brains on the Home card:**
  * Claude Code: `Default (account)`, `Opus`, `Sonnet`, `Haiku`, `Fable`, `OpusPlan` (`--model`).
  * Codex CLI: `Default (account)`, `GPT-6.2 Sol`, `GPT-6.1 Terra`, `GPT-6.3 Astra`, `Luna` (`--model`).
  * Gemini CLI: `Auto (orchestrator)` (default), `Auto (Gemini 3)`, `Auto (Gemini 2.5)`, Gemini 3.1 Pro/Flash-Lite, Gemini 2.5 Pro/Flash/Flash-Lite (`--model`).
  * OpenRouter: the existing searchable model picker (the Model row opens it directly and shows the current model).
* **Provider-specific reasoning, safe by default (empty = provider default):**
  * Claude Code: Default / Low / Medium / High / Extra high / Max → `--effort` (interactive Claude window gets `--model`/`--effort` too).
  * Codex CLI: a slider Default / Low / Medium / High / Extra high / Max / Ultra → `-c model_reasoning_effort="…"`.
  * Gemini CLI: Default / Low / Medium / High → `thinkingBudget` (1024/4096/8192) for 2.5 models and `thinkingLevel` (LOW/MEDIUM/HIGH) for Gemini 3, written as `modelConfigs.overrides` into the task's Gemini settings file; the Auto/orchestrator model is explained as info text on Home and in the chat window.
  * OpenRouter: Default / Off / Minimal / Low / Medium / High / Extra high / Max → the API `reasoning` field (`{"effort": …}` or `{"enabled": false}`).
  * A short localized note on the card warns that higher reasoning spends more plan quota/credits; `Default` leaves the provider's own setting.
* **Chat window:** unchanged layout, now shows the reasoning mode as a clickable chip in the composer (dark popup list, updates the config for the next/continued task) and shows `Auto (orchestrator: Pro/Flash)` for Gemini in Auto mode.
* **Localization:** all new labels, notes, chips and popup items in the 8 UI languages; the card stays within the standard 468×760 window on every language (measured; max 718 logical px).
* **Tests:** new `test_brain_model_reasoning_196.py` (16), `test_stop_fixes_195.py` extended to 20 (hover/poll/lock-free regressions); full suite 754 tests, OK.

## 1.9.5

Critical fix: stopping the second brain no longer hangs the app or lets the task finish on its own; clean memory on uninstall.

* **Stop really stops OpenRouter.** Stopping a task now interrupts the in-flight chat request, the MCP tool call/Unreal handshake and retry waits (they used to keep running until the server answered, up to 5 minutes). After the answer arrives the runner checks the stop flag before running any tool call and after every tool, so a stopped task does not write files or change the project. Long MCP tools (Blender headless: up to 300 s) now receive the task's cancel flag and kill their process at once. Local shell commands already killed their process; `kill_tree` now also falls back to `proc.kill()` if `taskkill` refuses/times out.
* **The second-brain window no longer freezes («Not Responding»).** A task that worked while the window was hidden could have hundreds of transcript entries; opening the window (or Stop) drew all of them in one Tk call. The transcript is now drawn in slices (~60 entries / 35 ms per tick), one event is capped at 12 000 characters, and the UI shows **«Останавливаю…» / stopping** until the runner has really ended.
* **The home-screen Stop button cannot freeze the dashboard.** `taskkill` now has timeouts (10 s) with a direct `TerminateProcess` fallback, and the agent is killed off the Tk thread.
* **A bare word is not a task; «отменяю» means a real cancel.** Prompt rules: a single noun like «бочка» gets one clarifying question instead of inventing a 3D-model task; Pixie must call `background_tasks action=cancel` before saying she cancelled something, and must say exactly which task she started.
* **Memory lifecycle:** a full uninstall now removes `{app}\memory` (normal in-app updates keep it), so a fresh install does not inherit conversations from an old installation. The earlier 1.9.4 uninstaller left `memory\long_term.jsonl` behind — that is why records appeared after a reinstall.
* **Tests:** new `test_stop_fixes_195.py` (16); full suite 734 tests, OK.

## 1.9.4

Fixes from the UE 5.8 checklist, Pixie's two-level memory and GDD improvements.

* **SpawnActor in Blueprints works on the first try.** The SpawnActor node's `SpawnTransform` is a Transform struct, not a Vector — there is no `SpawnTransform.Location` pin. `ue_bp_graph_edit` now accepts `location`/`rotation` right on the `spawn_actor` op (and converts mistaken `SpawnTransform.Location` pins): Pixie inserts `KismetMathLibrary.MakeTransform` and wires it to `SpawnTransform`. Prompt and tool docs explain this too.
* **Writing a new note in Notepad is reliable.** When Notepad already has the user's document (including an unsaved `*Без имени` tab), `open_app('Notepad')` makes Pixie's own clean tab/window and never adopts a dirty or bare-titled tab; tab tracking follows the rename after the first line, and the prompt tells Pixie to write only through `open_app` + `type_text`.
* **«Открой все блокноты с рабочего стола» opens the notes, not a blank Notepad.** `open_app` gained `files=[...]` and direct document paths: `manage_file action=list path=Desktop` → one `open_app(files=[...])` opens every `.txt`/`.md` note. Bare file names are found in Desktop/Documents/Downloads, and the opened user documents are never marked as Pixie's tabs.
* **Memory for Pixie (no extra model calls):**
  * **Long-term memory** — every conversation line, reply and tool call/result is copied in the background to `memory/long_term.jsonl` (8 MB cap by default, oldest records are dropped first). Pixie searches it on demand with `memory_search` / `memory_recent` and says a short «сейчас вспомню» first.
  * **Short-term memory** — notes for the current session (`memory_remember`, `memory_recall`, `memory_forget`) keep exact wording/numbers for rephrasing, writing or forwarding.
  * Settings: `memory_enabled`, `memory_long_term`, `memory_short_term`, `memory_max_mb`.
* **GDD:** long documents were already kept out of the prompt (outline + opening + `gdd_search`); the parsed text is now cached by path/mtime/size, so reconnects do not re-parse a big PDF.
* **Rephrasing:** a prompt rule now tells Pixie to keep every fact, name, number and the original meaning when retelling/rephrasing text.
* **Tests:** new `test_ue58_fixes_194.py` (12), `test_pixie_memory_194.py` (6), `test_gdd_memory_wiring_194.py` (6); checked live on UE 5.8.4 (SpawnActor graph compile, Notepad tabs, document opening, memory and GDD search).

## 1.9.3

Fixes from a full live stress test on UE 5.9 (124 replies, half of them by voice): objects no longer vanish inside the map's blocks, «отмени» really takes things back, and Notepad tabs stay Pixie's own.

* **Objects inside solid blocks are seen and fixed.** The Third Person map has solid blocks; something spawned or moved «in the middle» stood inside one, invisible, while every tool said «on the floor». Pixie now checks the real collision (line traces): a spot inside a solid puts the object on the block's top and says so. A spot deeper than 6 m is refused instead. `ue_get_actor_info` reports `inside_solid` with a warning, also for lights. Support under empty corners of quarter-cylinders and L-shapes is found by trace too, not by the bounding box.
* **Standing or lying is reported.** After a rotation the result says whether the object stands upright, lies on its side or is upside down. Rotating no longer pushes an object into the floor.
* **Placement arguments are checked.** `placement` without `relative_to` used to spawn every column in one spot. It now asks for the target, or uses the given location. `relative_to` without `placement` keeps the given location.
* **Undo is honest.**
  * Assigning a material is its own undo step.
  * Undoing a changed variable default brings the old value back. Before, PixieBridge wrote the value after closing its undo step.
  * The undo answer says what the scene is like now («the lamp is back», «gone again»), not just which actions ran.
  * Undo no longer says «✅ Undid» when the editor refused.
  * It names the new asset files (Input Actions, Blueprints, textures) that undo never deletes.
* **Materials.** `/Engine/...` paths (BasicShapeMaterial and the rest) are no longer rewritten to `/Game/Engine/...`. A regenerated texture rebuilds the same material in place instead of deleting it, so floors no longer turn grey. Node refs from an earlier `ue_material_edit` call work in the next one. A single-output node accepts any output name (`Scalar`, `Value`).
* **Blueprints.**
  * `ue_bp_find_nodes` lists the properties of engine classes too (`max walk speed` → `MaxWalkSpeed` on `CharacterMovementComponent`), so sprint no longer takes 30 calls of guessing.
  * `variable_get` / `variable_set` accept `name` as well as `variable`.
  * A wire into a node removed in the same batch is no longer «protected».
  * A Blueprint that does not compile is reported with ❌.
* **Notepad (Windows 11).** When Notepad restores an old session, Pixie makes its own new tab (Ctrl+N) instead of typing into the restored document. After typing, Notepad renames the tab to the first line. Pixie keeps track of it, so «закрой блокнот» closes it instead of saying «already closed». An app that was already running is reported as brought to the front, not as newly opened.
* **Promises without action.** When a reply promises an action («сейчас добавлю бег») but calls no tool, Pixie gets one reminder to do it or to say it cannot. Generated and imported textures are listed among the assets Pixie created.
* **Apps opening in the browser:** checked again on 45 app names. Installed programs open as programs. Missing ones get «not installed, open the web version?» before any browser opens.
* **Tests:** new `test_ue59_stress_run.py` (28 tests), 694 in total. Checked live on UE 5.9.0: burial detection, rotation, material undo, variable-default undo, `/Engine` paths and the sprint recipe.

## 1.9.2

UE 5.9 no longer answers the first request with «UE5 not found»: Pixie turns Python Remote Execution on in the project by itself.

* **Python Remote Execution is switched on automatically.** Every new Unreal project has it off (`bRemoteExecution=false`, and the Python plugin is not on by default), and Pixie only used to show where the checkbox is. Now, when Pixie sets up the project (on start, when the project or version changes, and when the editor does not answer), it enables `PythonScriptPlugin` in the `.uproject` and `bRemoteExecution=True` in `Config/DefaultEngine.ini`. A per-user override that turns it off is fixed too. Every other line of those files is left unchanged. An editor that is already open needs one restart, and Pixie says so on the home screen and in its answer.
* **The project folder can be the one above the project.** A project path like `D:/Projects` with `D:/Projects/MyGame/MyGame.uproject` inside used to count as «no project», so PixieBridge and the Unreal MCP server were silently never set up. Pixie now looks one folder down when exactly one project is there.
* **Clearer «Unreal not reachable» answers.** The message says what Pixie did and what is left (restart the editor once, or open it). It no longer claims the editor «closed or crashed» when it did not.
* **Tests:** new `test_remote_execution_setup.py` (10 tests). Checked live on UE 5.9.0: the editor is found, PixieBridge loads, and the Unreal MCP server answers.

## 1.9.1

Codex CLI and Gemini CLI now install and sign in right inside the Pixie window, the same way as Claude Code and OpenRouter.

* **Install from the app — no console, no download page.** The "Install" button on the second-brain card opens a setup page inside the Pixie window. Pixie installs the official npm package in a hidden process and shows every stage; when Node.js is missing, the portable Node.js is downloaded into the user's folder by itself (no administrator rights needed) with a progress bar.
* **Sign in inside the app.** Codex opens the ChatGPT sign-in page in the browser and the page picks up the completed sign-in automatically; Gemini CLI gives the Google sign-in link, the code field and its checks right in the Pixie window. Nothing opens in a console anymore.
* **The same look and all 8 languages.** The setup page uses the app's cards and capsules, fits the app window without scrolling, keeps every text inside its bounds and is fully localized (English, Русский, Українська, Español, 中文, हिन्दी, Français, Deutsch).
* **Tests:** new `test_cli_setup.py` (hidden install, automatic Node.js setup, Codex and Gemini sign-in sessions, localization and no-scroll/page-key checks).

## 1.9.0

The second brain makes game content, two new second brains, the UE 5.9 Unreal MCP set up by itself, and support narrowed to UE 5.5 – 5.9.

* **Assets from the second brain (and by voice), free and without keys:**
  * `generate_texture`: seamless procedural textures (bricks, tiles, planks, wood, marble, rock, sand, dirt, grass, snow, lava, water, rust, metal, clouds, hexagons, checker, stripes, dots, gradient, noise) with a matching normal map (DirectX) and roughness map, up to 2048 px.
  * `generate_sound`: 20 game sounds as WAV (UI clicks, coin, jump, power-up, laser, hit, explosion, footstep, door, alarm, and loopable wind, rain, fire, engine).
  * `ue_import`: imports PNG/TGA/JPG/EXR, WAV/OGG and FBX/OBJ/GLB/GLTF into /Game with the right settings (normal maps as TC_Normalmap and linear, roughness/AO as masks) and can build a material from a texture set. Works on every supported engine through UE's own Python import API, no plugin rebuild.
  * `blender`: if Blender is installed, the second brain writes a bpy script, Pixie runs Blender headless and imports the model. Blender is never downloaded by Pixie.
  * `generate_image`: pictures from a prompt through Google image models. Off by default (switch on the home screen), because Google bills image models even on a free key.
  * The second brain's prompt says when to use which: procedural tools first, its own Python script for anything custom, Blender for 3D, Google only when switched on.
* **Codex and Gemini CLI as second brains.** Next to Claude Code and OpenRouter: Codex on the user's ChatGPT subscription, Gemini CLI on a Google account. Install and sign-in buttons on the home screen, API keys are removed from their environment so they use the subscription, live progress in the second-brain window, follow-up messages continue the same session.
* **UE 5.9 Unreal MCP, set up by itself.** When a 5.9 project is picked, Pixie turns on the engine's MCP server for that project (`bAutoStartServer` in the project's own editor settings; nothing else in the file changes). If the editor is already open, Pixie starts the server in it. Every second brain gets the `unreal_mcp` tool: UMG, Niagara, Sequencer, PCG, MetaSound, StateTree and the other engine toolsets (111 in 5.9.0). Shell, file system, MCP client and plugin toolsets are refused, so they cannot bypass Pixie's permission settings. While the editor is busy (loading, compiling shaders), calls wait instead of failing.
* **Unreal Engine 5.5 – 5.9.** Notes and prebuilt PixieBridge packages for 5.0 – 5.4 are removed.
* **Site:** the eight "What Pixie does" tiles are now small animated scenes (voice, level, Blueprint, materials, controls, undo, log, PC) instead of abstract shapes.

## 1.8.6

Fixes from the UE 5.5 stress run of 1.8.5. Every tool defect in it was first reproduced in a live UE 5.8.4 editor (7 of 8 new live tests failed before the fix) and is fixed in the shared code, so all engines 5.0 – 5.9 get it.

* **«Закрой всё, что мы открывали» no longer closes your own windows.** `open_app` of a program that was already running (for example «открой анрил» with the editor open) only brings its window to the front, and that window is now marked as the user's: `close_opened` leaves it open and says so. Before, it closed the user's Unreal Editor.
* **Programs open as programs, not websites.**
  * If Windows' app list (Get-StartApps) times out or is blocked, Pixie now reads the Start-menu folders, so installed programs are not reported as «not installed» and sent to the browser. A failed scan is retried after a minute.
  * Websites installed as browser «apps» (Chrome/Edge PWAs) lose to the real desktop program of the same name, and are labelled as web apps when they open.
  * `open_url` to the start page of a site whose desktop program is installed (Telegram, Discord, Spotify, WhatsApp, Teams, Zoom, Slack, Notion, Figma, Claude, ChatGPT, the Steam store) opens the program. `web_version=true` asks for the site.
* **Undo:**
  * After a command that changed nothing (the value was already set), «отмени последнее» no longer fails with «another edit (Pixie #27 …)», which was Pixie's own earlier step. It says nothing needed rolling back and that the earlier command is still in place.
  * Pixie's own failed steps are stepped over like selection clicks.
  * Undo of a command that also deleted an asset refuses to restore key bindings to the deleted Input Action (before, it left `Q → IA_Dash` pointing at nothing). In other cases it says the deleted assets are not restored.
* **Selecting and focusing by name prefers exact names.** «Cube», «Sphere» picked SM_ChamferCube2 and SkyAtmosphere. The result now shows labels and classes, and lists names that were missing or ambiguous.
* **Light colour on a light actor is applied for real.** `LightColor` on a PointLight went to the actor's `set_light_color` function, which clamped `[255,200,100]` to white and still said ✅. A property the actor lacks now goes to the component that has it. Function-backed setters convert lists to LinearColor (sRGB 0–255 like the colour picker), Color, Vector or Rotator, and refuse when Unreal keeps another value.
* **Fall damage:**
  * The template accepts `flat_damage` («отнимай ровно 10»), which is wired into the graph.
  * Applying it again to a Blueprint that has it updates its values instead of failing or adding a second copy.
  * An old graph without the flat input is refused honestly.
  * The prompt requires reading the graph before saying a logic change works, and says that a value no node reads changes nothing.
* **Blueprint component lists have no duplicates.** `components_now` listed every component twice right after a change, and the model added and removed «duplicates» that did not exist.
* **A subtractive brush with nothing to cut is not left behind.** It is removed again, and the result says how to make a doorway: a BSP wall, or a wall built from parts.
* **«Рядом, но выше».** With `relative_to` + left/right/front/behind, a given `location` z higher than the floor is kept (`z_note`). Before, it was silently dropped.
* **Glass, ice, transparency.** New `ue_material_edit` op `set_material` sets `blend_mode` (translucent, masked, additive…), `shading_model`, `two_sided` and `opacity_mask_clip_value`. Edit and read report the material settings. Wiring Opacity on an Opaque material is flagged as having no effect.
* **Two identical actors in one spot** are flagged when spawned (`warning_overlap`).
* **Files and folders:**
  * When a folder is not found, the hint lists similar existing folders in Desktop, Documents, Downloads and OneDrive. «piki test» matches «pixie_test», and the prompt says to ask «нашла pixie_test — туда?» instead of inventing a folder.
  * `manage_file` names the full path it created, including new parent folders.
* **Prompt:**
  * a key mapping or a bare MaxWalkSpeed is not «бег на шифт»;
  * a door or doorway needs walls;
  * assets created in the conversation are part of «убери всё».
* **Tests:** new `test_ue55_stress_run.py` (21 tests). Python suite **606 tests OK**. Live suite on UE 5.8.4 **50/50**, with 12 new UE 5.5-run tests.

## 1.8.5

1.8.2, 1.8.3 and 1.8.4 were never published: each release build stopped at a unit test. 1.8.2 and 1.8.3 hit a test that needs a Desktop folder, which the GitHub runner does not have (fixed in 1.8.4). 1.8.4 then hit `test_kill_success_is_checked_by_the_process_not_the_text`: the test feeds cp866 taskkill output («Успешно: …») and relied on the host's OEM code page to decode it, but the runner is an English Windows (OEM 437), so the bytes decoded as cp437 mojibake. The test now pins the console code page to 866, which is what a Russian Windows has. No app code changed; 1.8.5 contains everything from 1.8.2 – 1.8.4.

## 1.8.4

1.8.2 and 1.8.3 were never published: their release builds stopped at a unit test that needs a Desktop folder, which the GitHub runner does not have. 1.8.4 contains everything from both.

* **Typed chat with Pixie.** A keyboard button on the floating panel opens a small translucent chat window. It shows the voice conversation too, and what you type goes to Pixie as if you said it. Esc closes it; it never covers the actions island.
* **New project tools (Pro, every UE 5.x):** `ue_output_log` (errors and warnings from the editor log, also after a crash), `ue_project_files` (engine version, modules, plugins, config files), `ue_viewport` (viewport camera, «look at X», screenshots), `ue_asset_manage` (rename, move, duplicate, make folder, save, find references).
* **One look for every window.** Settings and the first-run wizard now have the home window's size and style: dark title bar, rounded corners, a thin border; long texts wrap in every language.
* **The Google AI Studio key is free, and the app now says so** in the wizard and in settings; the model picker marks Gemini models as free.
* The dashboard minimizes once Pixie has started.
* Second brain: the stop button sits next to send in the input box.
* Settings scroll faster with the wheel, and dragging the scrollbar no longer leaves stripes.
* The on/off button voice mode is removed; a saved one switches to free mode.

* **UE 5.8 live test (run on the installed 1.7.4) and the UE 5.7 stress run of 1.8.2 — root causes fixed in the shared code, every engine 5.0 – 5.9.**
  * **Undo works after the user clicked in the viewport.** Every selection click is an editor transaction («Щелчок по элементам» / «Clicking on Elements»), so Pixie's undo stopped at it with «there was another edit». `ue_undo` now steps over selection-only transactions that lie on top of Pixie's own step (329 localized selection titles from the engine's locres, `ue_selection_titles.py`); any real user edit still blocks the undo and is named.
  * **One undo per request, for real.** The 1.8.2 guard counted the server's `turn_complete` / `interrupted`, which Gemini Live also sends between tool cycles of ONE reply — so «отмени последнее» was still answered with 2–3 undos (5.7 run C1.7, C2.8, D2.3, F2.5, G2.8). New `turn_state.py` recognises a new request from the user (microphone voice + the server's input transcription, typed text, or a long gap): a second undo needs the user to speak again; the action journal starts a new undo group the same way, so «undo the last command» undoes the whole last command.
  * **No false «готово» after a failed step.** Failed (❌/⚠️) modifying steps of the current request are listed under every later tool result («[Pixie check: … FAILED and are NOT done]») until fixed; the prompt makes the final answer name them.
  * **Speech is transcribed into the log** (input/output audio transcription): «User said / Pixie said» lines — the phrase repeated three times could not be traced before. Duplicate-skipped calls now tell the model to stay silent.
  * **Collision and Two Sided.** `CollisionEnabled`, `CollisionProfileName`, `CollisionProfiles`, `CollisionPreset`, `BodyInstance.*`, `ObjectType` are not UPROPERTYs of a component — every one failed with «no property». They are pseudo-properties now (set/get through `set_collision_enabled` / `set_collision_profile_name` / `set_collision_object_type`, BodyInstance fallback, enum names like «Query Only», presets like «overlap all», verified by reading back); on an actor they go to its root primitive. Two Sided on a component explains that it is a material setting. Enum properties accept names (`Mobility = Movable`), function-backed settings (`SimulatePhysics`) use their setters, a refused bool is reported.
  * **Components are found by what the user means.** `CollisionComponent` finds TriggerBox's `CollisionComp`, `Box` finds the BoxComponent, `collision` the collision primitive; a missing component lists `available_components`. `ue_inspect_properties` on an actor reads mesh/scale/collision on its components instead of answering «no property». «Camera property not found» no longer appears for a StaticMeshActor's rotation.
  * **«Выделенный / этот» = the editor selection.** `identifier='selection'` works in every actor tool; «удали выделенное» deletes exactly the selected actors (the wrong button was deleted by a guessed name). `ue_get_selection` returns rotation, scale, meshes and Blueprint.
  * **Copies in one call.** `ue_duplicate_actor` copies one actor, a list or the selection, `count` times with a step offset and `rotation` / `rotate_by` (it was one by one, no rotation); `visual_only=true` copies only the look; the result says whether it is a full copy. «Поставь такой же» copies instead of spawning a random cube/sphere.
  * **Assets are deleted in the editor.** New `ue_delete_asset` (and `ue_bp_manage action=delete`): closes editors, refuses assets other assets use unless `force`, never touches /Engine. `manage_file` refuses `/Game/...` paths and `.uasset/.umap` files (5.7 run D-02/D-07) and no longer creates a new top-level folder in the profile from a misheard relative name (D-06).
  * **Opening Unreal and games.** «Unreal Engine 5.7» / «UE 5.8» are recognised with a version; a starting editor is not launched twice; fallbacks: the project file through Windows, then the Epic Games Launcher, then an honest message (never a website). Steam/launcher games are reported as started only when a game window appears (the Steam client window used to count). `press_key ctrl+shift+esc` opens Task Manager for real; other keys report where they were sent and that the effect is not verified.
  * **Gemini «high demand» (1011) is not fatal.** Pixie went silent and the user restarted it; now overload reconnects with a backoff (2→20 s), says so in the console, does not count toward the exit limit, and switches to another Live model after three overloads.
  * **Blueprint graph edits with stale node ids** (the graph changed, e.g. after the second brain edited it): remove/unlink ops for nodes already gone are dropped and the edit is retried once; other ops get «read the graph again».
  * **Second brain:** Unreal tasks the user asked for are delegated right after Pixie's own tool fails (no extra question); Windows/system changes still ask first.
  * **Prompt:** beginner words → Unreal terms, collision/two-sided how-to, delete rules, truthful naming of copies («empty» only when it is empty). The island's «just done» + Undo chip stays 15 s (was 6).
  * **Gemini Live 1 is the default model.** `gemini-live-1` (Google's GA production real-time model, Dec 16 2026) is the new default and is marked «★ recommended» in the model picker with a one-line hint; `gemini-4-live` stays as the alternative; `gemini-3.8-live` and `gemini-3.1-flash-live-preview` were removed. Config v4 moves the old default and the removed models to `gemini-live-1`; a hand-picked `gemini-4-live` stays. Checked live with Pixie's connection settings on both models: Russian speech, input/output transcription, 112 declared tools with a two-step tool chain, session resumption with the context kept (in three runs `gemini-live-1` took 1.4–2.8 s to the second tool call vs ~0.8 s on `gemini-4-live`).
  * **Startup card:** the status line («Загружаю инструменты и проект…», «Подключаюсь к Gemini Live…») is no longer cut off.
  * **Tests:** new `test_ue58_live_fixes.py`. Python suite **532 tests OK**. Collision helpers, component lookup and the used editor APIs checked live on UE 5.8.4 on transient objects.

## 1.8.2

* **Review of the UE 5.6 / 5.7 stress runs and of the 1.8.1 fixes — root causes, not symptoms.**
  * **Opening apps no longer ends in the browser.** Root cause: `win_apps._classify` treated every `scheme://` Start-menu entry as a web link, so Steam games (`steam://rungameid/…`) were filtered out as "web", reported as not installed, and the model opened a browser search instead. Now only http(s)/ftp links and document files count as web; other protocols launch through `os.startfile`. Desktop `*.url` shortcuts are read too.
  * **The right app is matched, or none.** Loose prefix/fuzzy matching opened the wrong program: «диспетчер задач» → Debuggable Package Manager, «проводник» → Internet Explorer (matched by its folder name), «vs code» → Visual Studio, «ножницы» → AMD Bug Report Tool, a missing Discord → «Диск восстановления», a missing Word → World of Tanks. Matching now has length guards, matches path entries by file name only, ignores generic words (tool, manager, player…) and has a phonetic key for transliterated names. Built-in Windows programs (Explorer, This PC, Recycle Bin, Settings, Task Manager, cmd, Control Panel, regedit, Calculator, Notepad, Paint) and Russian names are known. A program found only on PATH is started directly.
  * **«Открой Unreal» opens the user's editor and project** (focuses a running UnrealEditor window, else starts the selected engine with the project) instead of the Epic launcher or a web page. **Folders and drives** («открой загрузки», «диск E») open in Explorer.
  * **Closing a window is polite.** It was `taskkill` of the whole process: closing «блокнот» also closed the user's own unsaved Notepad tab. Windows now get WM_CLOSE; a window that stays open (a save prompt) is reported, and is force-closed only with `force=true` («закрой без сохранения»). A window Pixie opened itself is closed by its handle. System processes (explorer, dwm, csrss…) are never killed.
  * **Close results are true on a Russian Windows.** Success was detected by the English word `SUCCESS` in the taskkill output (cp866 there): a closed program was reported as ❌ with garbled text. Process exit is now checked through the OS.
  * **`manage_file delete` goes to the Recycle Bin and refuses protected folders.** 1.8.1 deleted with `shutil.rmtree` (unrecoverable) and allowed the Desktop, Downloads, the user profile or a drive root. Delete now uses the Recycle Bin (fixed drives only, otherwise refused), and delete/rename refuse drive roots, the profile, its top-level folders (also in OneDrive) and Pixie's own folder.
  * **Time and date:** a `current_time` tool replaces the «run `time /t`» prompt rule (the model still guessed, and the terminal answer was localized).
  * **«Убери всё, что мы добавили» removes everything.** Objects Pixie spawns, duplicates or builds are tagged (`PixieCreated` + a session tag); `ue_delete_actor all_created_by_pixie=true` removes them in one call and `ue_list_actors created_by_pixie=true` lists them — the model no longer forgets the first objects of the session.
  * **One `ue_undo` per reply:** after one undo, any further undo in the same model reply (also with `steps`) is refused — the model answered «отмени последнее» with two calls and removed an earlier step. Speaking over Pixie starts a new reply, so «отмени» … «и ещё раз» still undoes twice.
  * **UE 5.0 – 5.7 material graphs:** nodes not wired to an output were invisible (the fallback read the graph from the outputs only), so they could not be listed, connected or removed; they are now found by name. **UE 5.0** skeletal meshes: `skeletal_mesh_asset` exists from 5.1; a shared helper uses `skeletal_mesh` on 5.0. An asset whose registry class is empty is loaded to read its class.
  * **Plugin fallback:** an older installed PixieBridge that answers «unknown cmd» now falls back to the Python path for components and Enhanced Input, as when the plugin is missing.
  * **Tests:** new `test_apps_files_fixes.py`; `pixie_live_tests.py` gained a cleanup test. Python suite **501 tests OK**.

## 1.8.1

* **UE 5.6 live novice stress run (136 scenarios, 349 tool calls, 0 errors, 0 reconnects) and its fixes — shared code, every version.**
  * **`ue_list_assets` no longer aborts on one broken asset.** In a UE 5.6 ThirdPerson project `EditorAssetLibrary.list_assets("/Game")` threw `RuntimeError … /Game/Mannequins/Anims/Death/MM_Death_Back_01 : Invalid USkeleton supplied`, so a simple «найди кнопку» listing /Game failed completely (C10). `LIST_ASSETS_SCRIPT` now lists through a helper that falls back to the asset registry (`get_assets_by_path` / `get_assets`) when `list_assets` raises, and reads each asset's class from the registry instead of calling `load_asset` for every asset (also much faster); an asset whose class cannot be read is still listed with `class: ""` instead of crashing.
  * **The material `disconnect` plan error names the real engine version.** It hardcoded «this UE version (5.7)» — on a 5.6 engine B23/R6 told the model «5.7». `ue_material_tools` now formats `_mel_engine_mm()` from `unreal.SystemLibrary.get_engine_version()` («5.6»), falling back to a neutral phrase.
  * **`manage_file` learned `rename` and `delete`** (the `mkdir`-style gap found by the E6 scenario: there was no rename, so the model created `todo.txt`, wrote `REMOVED_FILE` into `notes.txt` and called it renamed). `manage_file` gained `action=rename` (`path` + `new_path`; a bare name stays in the same folder; never overwrites an existing target) and `action=delete` (file or folder, `is_path_safe` guarded); declaration and prompt updated.
  * **`ue_find_actors` is declared to the model with its real arguments** (`name_part`, `label_part`, `class_part`) and the description points out that `query`/`class_filter` belong to `ue_list_actors` (the model called it with `query`/`class_filter` and got a filter error in C4).
  * **Prompt rules from the model slips of the run:** never claim an action that no tool returned ✅ for («сейчас соберу» is not a result); a value that does not fit the type (`Lives = many`) → say the variable was NOT created; a typo in a name (`PrintStrng`) → map to the real API and say the correction; ONE `ue_undo` call = one whole command, and call it even after a manual edit (report its refusal); verification questions («ты уверена?», «готово?») need a check in the same turn; time/date come from `time /t` / `Get-Date`, never guessed; a missing named thing (sphere/room/door) is created from basic shapes, not refused; one 100 cm cube is not a bridge/corridor; a truncated `ue_list_actors` reply is not the whole level (use `limit=100`); files: rename/delete via `manage_file`; deleting a Blueprint function/variable/component asks one confirmation first.
  * **UE 5.6 version notes:** `cheatsheet.md` / `errors.md` now state that 5.6 has no 5.8 material graph API (nodes are read from the outputs; `disconnect` is refused with a `remove_node` hint) and Python 3.11 / Enhanced Input / `ToolsetLibrary` notes stay.
  * **Validation:** Python suite **474 tests OK** (8 new in `test_ue56_fixes.py`); UE 5.6 commandlet **32/32**, live suite **32/32** twice with `-WithRhi`; clean Blueprint project install `not_installed → installed_now → up_to_date`, `PixieBlueprintLibrary.execute('{"cmd":"info"}')` → `ok: true, api: 3`; live stress re-run of blocks D and R after the fixes (repeatability); UE 5.8 baseline suites re-run after the shared-code changes (no regressions).

## 1.8.0

* **PixieBridge ships prebuilt for every supported UE version — 5.0 through 5.9.** `agent/ue_versions/5.0..5.6/plugin/PixieBridge` now carry the same layout as the 5.7–5.9 packages (`PixieBridge.uplugin` `EngineVersion <v>.0`, `Installed: true`, `Binaries/Win64/UnrealEditor-PixieBridge.dll`, `UnrealEditor.modules`, `Source/`; no `HostProject/`, `Intermediate/` or `*.pdb`). Picking any UE 5.0–5.9 on the home screen installs the plugin at once (`installed_now` → `up_to_date`): no Visual Studio and no 5–10 minute on-PC build. `plugin_builder.py` stays as the fallback for a hotfix/source engine whose `BuildId` differs from the shipped DLL, a version without a shipped package yet, or a newer engine before its package is added.
  * **A toolset each engine allows and prefers:** 5.0–5.1 → MSVC 14.29, 5.2–5.3 → 14.34, 5.4–5.6 → 14.38, 5.7 → 14.44, 5.8–5.9 → 14.50. 5.7 and 5.8 were rebuilt too (their earlier DLLs were linked by 14.51 / 14.52 — allowed, but not preferred). Every package's `UnrealEditor.modules` `BuildId` equals its engine's (5.0 19505902, 5.1 23058290, 5.2 25360045, 5.3 27405482, 5.4 33043543, 5.5 37670630, 5.6 43139311, 5.7 47537391, 5.8 55116800, 5.9 61469031). `test_plugin_compat.py` now maps every shipped version to its expected PE linker version (`EXPECTED_LINKER`) and its banned toolsets; `test_config_and_plugin.py` and `test_engine_versions.py` check the package shape and the shipped `Source/` of all ten versions against `ue_plugin/PixieBridge`.
  * **Unity-build fix for 5.0–5.3:** `K2()` was defined in an anonymous namespace in both `PixieBlueprintCommands.cpp` and `PixieGraphCommands.cpp`; engines 5.0–5.3 compile the plugin as one unity file, so 5.0 failed with a redefinition. Moved to `Pixie::K2()` in `PixieCommon.h/.cpp` — all ten versions compile.
  * **5.0–5.3 build on a PC without a global .NET SDK:** their installed-build `RunUAT.bat` calls `dotnet AutomationTool.dll` from PATH without adding its bundled SDK. `ue_plugin/build_plugin.ps1` and `plugin_builder._child_env(engine)` now prepend the engine's `Engine/Binaries/ThirdParty/DotNet/.../dotnet.exe` folder to PATH and set `DOTNET_ROOT` (unit-tested).
  * **New `ue_plugin/build_all.ps1`** rebuilds every installed engine (finds UE folders in `E:\`, `F:\`, `Program Files\Epic Games`), runs `build_plugin.ps1` for each and checks the package's linker version and `BuildId` against the engine. `build_plugin.ps1`'s header documents the per-version toolsets and the AutoSDK (`UE_SDKS_ROOT`) layout.
  * **UE 5.0 fixes found by compiling and running the commandlet suite on every engine:** UE 5.0's `FindUniqueKismetName` always returns `<Name>_0` (fixed in 5.1), so every variable add and custom-event name looked taken; `Pixie::UniqueKismetName` now validates the name first on 5.0. UE 5.0's `HasNativeMake`/`HasNativeBreak` metadata omits the `/Script/` prefix (`Engine.KismetMathLibrary.MakeVector`), so `make_struct`/`break_struct` of Vector fell back to `K2Node_MakeStruct`/`BreakStruct` and failed to compile (also the `fall_damage` template); `NativeStructFunction` normalises the path. Component list/add/remove/rename/attach moved into a C++ `components` command (`USubobjectDataSubsystem`, one `FAtomicEdit`): UE 5.0's Python bindings drop the non-reflected `TSharedPtr` inside `FSubobjectDataHandle`, making every handle passed back from Python invalid; `ue_bp_components` now calls the plugin and keeps the Python SubobjectData script only as the no-plugin fallback, and `ue58_core._list_components` falls back to `get_components_by_class` when the SubobjectData walk is empty. `ReturnValue` is accepted as an output-pin alias for engines that name a node's single output differently (5.0 Make Vector: `Vector`). The test fixture project now enables the EnhancedInput plugin explicitly (off by default on 5.0) so the input tests run on every version.
  * **UE 5.0 – 5.4 live-suite API gaps fixed (found by running the live suite on every engine):** `SubobjectDataBlueprintFunctionLibrary.get_associated_object` exists only from 5.6 — `ue58_core._iter_actor_components` and recipe 02 now use `get_object` (all versions), fixing the actor/tool live tests on 5.0 – 5.5. Material input names: `MaterialEditingLibrary.get_material_expression_input_names` exists only from 5.3, so a new C++ `materialexpr` command (UE 5.0 – 5.2: `UMaterialExpression::GetInputName`, `GetShortenPinName`) feeds `_mel_input_names`; the live helper `mat_nodes()` uses `get_num_material_expressions` before 5.8. Enhanced Input map/unmap/list now go through a new C++ `input` command (`UInputMappingContext::MapKey`/`UnmapKey`, one `FAtomicEdit`): in UE 5.0 – 5.2 `FKey.KeyName` is not editable, so Python cannot create or read a key; the Python path stays as the no-plugin fallback with an honest error. Live runs on 5.5 – 5.7 need `-WithRhi` (their editor crashes at startup under `-NullRHI` before test 1); `ue_plugin/TESTING.md` and `run_tests.ps1` document it.
  * **Docs:** README, `ue_plugin/README.md`, `agent/ue_versions/README.md`, `ue_plugin/TESTING.md` §5 updated for all ten prebuilt versions; every `ue_versions/<v>/cheatsheet.md` and `errors.md` now carries the PixieBridge note; `APP_VERSION` 1.8.0.
  * **Validation:** Python suite **466 tests OK**; UE commandlet suite **32/32 on every engine 5.0 – 5.9**; UE live suite **32/32 on every engine 5.0 – 5.9** (5.5 – 5.7 and 5.9 with `-WithRhi`: 5.9 materials, 5.5 – 5.7 startup crash under `-NullRHI`).  Full Python suite: **466 tests OK**.

### Review fixes for the UE 5.9 release (prepared as 1.7.8, shipped in 1.8.0)

* **Review fixes for the 1.7.6 UE 5.9 release (5.8 included).**
  * **The UE 5.9 PixieBridge DLL is rebuilt with MSVC 14.50 — an allowed toolchain.** The 1.7.5/1.7.6 build was linked by MSVC 14.51, which UE 5.9's `Engine\Config\Windows\Windows_SDK.json` bans (*«Optimizer miscompile causes memory corruption»*); the ban had been lifted locally on the build PC (`Windows_SDK.json.bak_pixie`). The engine config was restored and the 5.9 package rebuilt cleanly with MSVC 14.50.35735 via `RunUAT BuildPlugin` against UE 5.9.0 (changelist 61469031): the DLL's PE linker version is now 14.50, `UnrealEditor.modules` `BuildId` 61469031 matches the engine, `.uclasses` is kept, no source or `.uplugin` change. A new test reads the PE linker version of the shipped DLLs and fails if 5.9 is linked by 14.51.
  * **A prebuilt plugin is used only for the exact engine BuildId it was compiled for.** Unreal's `FModuleManager::IsManifestFromCurrentBuild` skips a module whose `BuildId` differs from the engine's own — an engine hotfix or a source build. `ue_versions` now compares `Binaries\Win64\UnrealEditor.modules` `BuildId` with `Engine\Binaries\Win64\UnrealEditor.modules`: a matching shipped/local package is used; otherwise `ensure_plugin()` returns `needs_build` and `plugin_builder.py` compiles a matching plugin with the user's engine. An installed DLL made for another engine build is no longer reported as `installed`. This gives every version (not only 5.8) the fallback that the removed `Source/` used to provide — without bringing back the C++ rebuild loop.
  * **An editor rebuild no longer freezes the plugin on an old DLL.** `install_plugin` writes `PixieBridge.pixie-install.json` with the package fingerprint; an editor-made rebuild of that same package still counts as installed (no re-install loop, F6), while a new package with the same VersionName and a different DLL is installed over it. Installs made before this marker are judged by binary timestamps.
  * **Level scan once instead of five times.** `_pixie_surface_candidates()` computes the solid-mesh bounds of the level once; `ue_get_actor_info` passes that list to the support lookup and the 4 ring probes (was up to 5 full walks over every actor — seconds on a big level).
  * **Property read errors are marked again.** `<error: …>` is back for genuine read failures in `ue_inspect_properties` / `ue_get_actor_info` property rows; an unknown property stays the plain `no property … Similar: …` hint.
  * **Docs:** `ue_plugin/TESTING.md` §5 — a reusable live regression checklist for any UE 5 version (5.0 – 5.9): toolchain and BuildId checks, BP and C++ plugin install, hotfix BuildId, placement / bounds / scale, with the per-version pitfalls; `ue_plugin/README.md` and `agent/ue_versions/README.md` explain the toolchain ban, BuildId matching and the install marker.
  * **Tests:** new `test_plugin_compat.py` (13: BuildId matching for shipped/local/installed, editor rebuild with and without the marker, property error marker, one-scan surface lookup, PE linker version of the shipped DLLs). Full suite: **465 tests OK**.
  * **Live validation on 5.9 and 5.8:** UE 5.9 commandlet suite **32/32** with the rebuilt DLL; UE 5.9 live suite **32/32** (`-Live -WithRhi`: 5.9's `MaterialEditingLibrary` refuses to compile materials under `-NullRHI`); UE 5.8 commandlet suite **32/32** and live suite **32/32**. `pixie_live_tests.py` gained `regress_floor_snap_scale_and_actor_info` (spawn snap to a floor top, `bottom_z` / `gap_to_surface`, scaling keeps the bottom on the surface with `kept_on_surface`); the throw-away-project cases now accept the honest 1.7.6 warnings (mesh-less spawn, sky-sphere `snap_skipped`, the unsaved-level guard) instead of failing on them, and `pixie_bridge_tests.py`'s Character fixtures accept the "NO skeletal mesh" warning of an empty project. `run_tests.ps1` gained `-WithRhi` for 5.9 materials.

## 1.7.7

* **PixieBridge for UE 5.7 ships prebuilt — no on-PC build any more.** `agent/ue_versions/5.7/plugin/PixieBridge` has the same layout as the 5.8 and 5.9 packages (`PixieBridge.uplugin` stamped `EngineVersion 5.7.0`, `Installed: true`, `Binaries/Win64/UnrealEditor-PixieBridge.dll`, `UnrealEditor.modules`, `Source/`). `ue_versions.shipped_package("5.7")` → `ensure_plugin()` installs it into the project straight away (`installed_now`, then `up_to_date`), and the installer copies it with the other `ue_versions` files. Picking UE 5.7 on the home screen no longer needs Visual Studio or a 5–10 minute build; versions 5.0 – 5.6 still get their plugin built once on the user's PC by `plugin_builder.py`.
  * Built with `RunUAT BuildPlugin` from the same version-independent source (`ue_plugin/PixieBridge`, every `PIXIE_UE_AT_LEAST` guard compiles on 5.7) against a real UE 5.7 engine, Win64 (1 min 54 s with VS 2026 / MSVC 14.51; UE 5.7 does not ban that toolchain and only warns that 14.44 is preferred).
  * Texts updated: `ue_versions/5.7/cheatsheet.md` and `errors.md` (the plugin ships with Pixie), README (setup, requirements, "build the shipped plugin", known limits, roadmap, What's new), `ue_versions/README.md`, `ue_plugin/README.md`, comments in `build_plugin.ps1`, docstrings of `ue_versions.py` and `plugin_builder.py`.
  * Tests: `test_engine_versions.py` checks the shipped `Source/` of 5.7, 5.8 and 5.9 against `ue_plugin/PixieBridge` and asserts the 5.7 note says the plugin ships; `test_config_and_plugin.py` checks that all three shipped packages have binaries and a `.uplugin` stamped with their engine version (`5.7.0` / `5.8.0` / `5.9.0`).
  * **Live stress test on a real UE 5.7 (1.7.7 as first built, `gemini-4-live`, solo):** 134 novice scenarios in 6 dialogues (A scene 32, B Blueprint/materials/Enhanced Input 26, C complex design wishes 22, D live dialogue 22, E Windows 22, R recheck of the 1.7.6 fixes 10) → 135 recorded turns, 473 tool calls, 0 errors in the agent log, 1 reconnect (an idle timeout on D3, retried with the same session handle and passed), 0 aborted; TTFT 0.51–0.62 s, a turn 7–12 s on average. On 5.7 confirmed: floor snap with `bottom_z` / `snapped_to_surface`, `RelativeScale3D` → `kept_on_surface`, rotator 100°/s and 180°/s, `ue_get_actor_info(properties="Location,RelativeScale3D")` with no property noise, `PixieBridge: up_to_date` (prebuilt plugin in a C++ project), Python 3.11, library index «UE 5.7 index built: 180 scripts/recipes». Found: `ue_material_edit` / `ue_material_read` failed on 5.7 (see below), and model-level slips (claimed success after a ❌, a list instead of a geometry check, refusing wishes because an asset was missing, partial «delete all we added») — prompt rules added.
  * **UE 5.7 material tools and other fixes from the run:** UE 5.7's `MaterialEditingLibrary` has no `get_material_expressions`, `get_material_expression_output_names`, `disconnect_material_property` / `disconnect_material_expressions` or `refresh_material_editor` (all added in 5.8). `ue_material_edit` / `ue_material_read` now walk the graph from the material outputs through the input links when the 5.8 API is absent (`_mel_expressions`), use the default output `''` when output names cannot be listed (`_mel_output_names`), refuse a `disconnect` op on 5.7 with a plan error suggesting `remove_node` / rewire instead of an `AttributeError` traceback, and `ue_material_create` replies with the hint that a new material is EMPTY (0 nodes). The prompt forbids calling an empty or failed material ready, refusing a wish because an asset is missing (build it from primitives or create the material), reporting a geometry check without `ue_get_actor_info`, and leaving the first objects behind in «delete everything we added». `manage_file` gained `action=mkdir` (writing onto a folder path used to create a 0-byte file and Pixie then said «папка уже есть»). Re-checked live after the fixes on the same UE 5.7 (project content packs and class redirects fixed: `human` spawns `BP_ThirdPersonCharacter_C` at `bottom_z` 0): 8 scenarios, 18 tool calls — `M_Stone` got BaseColor 0.5 grey + Roughness 0.3, `M_NeonGlow` got EmissiveColor, `ue_material_read` reports 2 nodes, a red cube was created+painted in one wish, the 5.7 `disconnect` refusal is honest (no traceback); 7/8 checks pass, the model still called «узел убран» after the refusal (residual false success) and checked only one cube of three.
  * Tests: `test_ue57_fixes.py` — 8 new tests (the 5.7 walker with a fake `MaterialEditingLibrary` without the 5.8 methods, the 5.8 direct path, the disconnect plan error, the empty-material hint, the new prompt rules, `manage_file` mkdir / write-on-folder guard and its declaration, through the helper process); full suite **452 tests OK**.

## 1.7.6

Fixes for every defect the UE 5.9 live stress run found (74 scenarios, Pixie 1.7.5 — `REPORT_pixie_ue59.md`).

* **Characters no longer fly 9.4 m (F1).** `Actor.get_actor_bounds(False)` counted editor-only visuals: a DrawFrustum component reports 1000 cm (`FrustumEndDist`), the CameraProxyMesh and the arrow icon added the rest — `BP_ThirdPersonCharacter` came back with extent 1010 and the floor-snap lifted a character spawned at z=0 to z=940. New shared helpers `_pixie_actor_bounds` (colliding components first, then the union of the real component bounds without DrawFrustum / CameraProxy / billboard / sprite / Arrow / TextRender, plain engine bounds only as a last resort) and a 2.5 m lift limit: an absurd lift is refused with `snap_skipped` + a warning instead of moving the actor.
* **Relative placement and scaling keep the floor (F2, F3).** `relative_to` + `left/right/front/behind` now stands the actor on the surface under the NEW spot at/below the reference's bottom (tables +25 cm, a door +90 cm, a cube half-buried — all gone); `above` uses real bounds, so a light placed on a table sits on its top instead of 128 cm above it. `ue_set_property RelativeScale3D` keeps an actor that stood on a surface on it (`kept_on_surface`, `floor_note`; the floating floor/chair of C1 no longer float) and a transform asked for the actor is routed to the root component (not a child mesh). Spawn/teleport replies carry `bottom_z`.
* **Verification is a fact now:** `ue_get_actor_info` returns `bottom_z`, `support_z`, `gap_to_surface` and — for solid meshes — `floating_above_surface` / `sunk_into_surface` (a ring probe around the actor finds ground when it is buried under it). The prompt tells the model that a non-zero gap contradicts «ничего не висит и не провалилось».
* **No more `<error: … Failed to find property 'Location' …>` noise (F4).** `Location`, `Rotation`, `Scale`, `RelativeScale3D`, `RelativeLocation`, `ActorLocation`… asked from `ue_get_actor_info` are read from the always-returned top-level fields (with a note), `ue_inspect_properties` resolves them on an actor too, and an unknown property answers with real similar names instead of an `<error:>` string.
* **Rotator speed alias works and never defaults silently (F5):** `rotation_speed: "0,0,100"` / `"[0, 0, 180]"` / `"(0 0 180)"` / `{"z": 180}` / `180` → `speed_deg_per_sec` + axis; an unreadable value now refuses the whole template («not applied (nothing was changed)») instead of building 90°/s.
* **Shipped plugin in a C++ project (F6):** `install_plugin` copies only `Binaries/` (no `Source/`, which made UBT recompile the plugin with the project target) and marks the installed `.uplugin` as `Installed`; a rebuild the editor did itself (`Intermediate/Build`) is no longer treated as an outdated plugin — no more locked re-install attempt and "обновится после закрытия" note on every start. Verified on a UE 5.9 test project: `PixieBridge: up_to_date`.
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

