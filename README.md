<div align="center">

<img src="site/assets/pixie-ai-icon.png" width="110" alt="Pixie" />

# Pixie: voice assistant for Unreal Engine 5

### Talk to Unreal. It gets built.

Levels, Blueprints and materials by voice, right inside the editor.<br>
**Every change is one Ctrl+Z.**

[**⬇ Download for Windows**](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest/download/PixieSetup.exe) · [Website](https://pixie-ai.pro) · [Free and Pro](#free-and-pro) · [Changelog](CHANGELOG.md)

[![Release](https://img.shields.io/github/v/release/PixieAiAssistant/Pixie-voice-assistant-for-ue5?label=release&color=7b61ff)](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest)
![Unreal Engine](https://img.shields.io/badge/Unreal%20Engine-5.5%20%E2%80%93%205.9-1c1c1f)
![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078d4)
![Voice](https://img.shields.io/badge/voice%20key-free-22c08a)

<img src="docs/images/demo.gif" width="760" alt="Eight crates appear in a circle and start to glow, then a second brain builds a stone watchtower" />

<sub>Recorded in the real Unreal Engine 5.9 editor. Waiting time is trimmed.</sub>

</div>

## One sentence instead of ten clicks

<img src="docs/images/1-level.png" alt="Eight crates in a circle from one sentence" />

<img src="docs/images/2-blueprint.png" alt="A Blueprint graph with fall damage made by voice" />

<img src="docs/images/3-tower.png" alt="A stone watchtower built by the second brain" />

<img src="docs/images/5-undo.png" alt="Undo by voice, on the panel or with Ctrl+Z" />

## What she can do

| | |
|---|---|
| 🎮 **Levels** | Spawns, moves, copies and deletes actors, lights, cameras and components. Saves, plays, takes screenshots. |
| 🧩 **Blueprints** | Adds and wires nodes, variables and functions, compiles, reads the errors. |
| 🎨 **Materials and input** | Material graphs and instances, Input Actions, key bindings. |
| 🪨 **Free game assets** | Seamless textures with normal and roughness maps, game sounds, models from your own Blender. |
| 🤝 **Second brain** | Hands C++, refactoring and big tasks to Claude Code, Codex, Gemini CLI, OpenCode or OpenRouter, on your own account. |
| 🖱 **The rest of Windows** | A cursor of her own: clicks, types, scrolls, drags files. Opens programs and sites. |
| 📄 **Knows your game** | Attach the design document (PDF, TXT, Markdown) and ask about it. |

<img src="docs/images/4-textures.png" alt="A mossy stone texture set made by Pixie" />

<img src="docs/images/6-windows.png" alt="Pixie's cursor in an ordinary window" />

## Start in 3 steps

1. Run **[PixieSetup.exe](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest/download/PixieSetup.exe)**.
2. In the wizard, paste a [free Gemini key](https://aistudio.google.com/app/apikey) and choose your Unreal project.
3. Press **Start Pixie** and talk.

Pixie puts her plugin into the project herself, nothing to compile. If the editor was open, restart it once.

**You need:** Windows 10 or 11, a microphone, the internet, and Unreal Engine 5.5 – 5.9 for the Unreal tools.

## Things to say

> "Put a point light above the table and make it warmer."<br>
> "Make the door open when the player presses E."<br>
> "Add fall damage: from five meters up, one HP per meter."<br>
> "Make a mossy stone texture and put it on the floor."<br>
> "Ask Claude to write a C++ health component."<br>
> "Undo that."

## Free and Pro

| | Free | Pro |
|---|:---:|:---:|
| Voice conversation in 8 languages | ✅ | ✅ |
| Windows: programs, files, windows, Pixie's own cursor | ✅ | ✅ |
| Second brain, textures, sounds, Blender models | ✅ | ✅ |
| **Unreal Engine 5.5 – 5.9**: levels, Blueprints, materials, input, undo | | ✅ |
| Importing assets into the project, Unreal MCP on 5.9 | | ✅ |

**[Get Pixie Pro](https://pixie-ai.pro/#pricing)**, paste the key in **Settings → Pixie Pro license**, press **Activate**. The key works on one PC.

No Unreal? **[Pixie Free](https://github.com/dmanucharyan-del/pixie-voice-cursor)** is the Windows part on its own: a free voice-controlled cursor.

## Good to know

* **What goes online:** your voice and a picture of the screen every 3 seconds go to Google Gemini Live with your own key. Tasks for the second brain go to the service you connected.
* **Safety:** names are checked against your engine, graph edits apply in full or not at all, dangerous Python and shell commands are blocked. Sending, buying and deleting need your spoken yes. **Esc twice** stops the cursor.
* **Hotkeys:** Ctrl+Alt+M microphone, Ctrl+Alt+P panel, Ctrl+Alt+B second brain, Ctrl+Alt+Z undo.
* **Under the hood, tests, building from source, limits, roadmap:** [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## Third-party components

Cursor control downloads two components when you turn it on:

* the icon detector of [OmniParser v3](https://github.com/microsoft/OmniParser) by Microsoft (MIT), converted to ONNX;
* [ONNX Runtime](https://github.com/microsoft/onnxruntime) with DirectML by Microsoft (MIT).

## License

Proprietary. See [LICENSE](LICENSE). Questions and feedback are welcome via [Issues](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/issues).

<div align="center"><sub>Made for game developers who would rather talk than click.</sub></div>
