🌐 [**English**](../../README.md) · [**Русский**](README.ru.md) · [**Español**](README.es.md) · [**简体中文**](README.zh.md) · [**हिन्दी**](README.hi.md) · [**Français**](README.fr.md) · **Deutsch** · [**Українська**](README.uk.md)

> [!IMPORTANT]
> **🎁 Aktion: 1.000 kostenlose Pixie-Pro-Abos für einen Monat**
>
> Keine Zahlungskarte, keine automatische Verlängerung. Ein Geschenk pro Person und PC, solange der Vorrat reicht. Gutscheincode: **CREATOR** (im Link unten bereits eingetragen).
>
> **[Kostenlosen Monat Pixie Pro sichern →](https://pixie-ai.pro/promo?code=CREATOR)**

<div align="center">

<img src="../../site/assets/pixie-ai-icon.png" width="110" alt="Pixie" />

# Pixie — Deine KI-Assistentin für Unreal Engine

Steuere deinen Editor mit natürlichen Sprachbefehlen, übertrage komplexe Aufgaben an deinen bevorzugten Coding-Agenten und bleib in deinem kreativen Workflow.

[**⬇ Für Windows herunterladen**](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest/download/PixieSetup.exe) · [Website](https://pixie-ai.pro) · [Free und Pro](#free-and-pro) · [Änderungsprotokoll](../../CHANGELOG.md)

[![Release](https://img.shields.io/github/v/release/PixieAiAssistant/Pixie-voice-assistant-for-ue5?label=release&color=7b61ff)](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest)
![Unreal Engine](https://img.shields.io/badge/Unreal%20Engine-5.5%20%E2%80%93%205.9-1c1c1f)
![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078d4)
![Voice](https://img.shields.io/badge/voice%20key-free-22c08a)

<img src="../../docs/images/demo.gif" width="760" alt="Acht Kisten erscheinen im Kreis und beginnen zu leuchten; anschließend baut das zweite Gehirn einen steinernen Wachturm" />

<sub>Im echten Unreal-Engine-5.9-Editor aufgenommen. Wartezeiten wurden gekürzt.</sub>

</div>

## Ein Satz statt zehn Klicks

<img src="../../docs/images/1-level.png" alt="Acht Kisten im Kreis mit nur einem Satz" />

**Vom Sprachbefehl zum 3D-Objekt**

„Erstelle einen verwitterten steinernen Wasserspeier und platziere ihn im Level.“ Pixie generiert das Modell und seine Texturen auf deinem PC, vereinfacht die Geometrie, backt Oberflächendetails in Normalmaps und importiert und platziert das fertige Static Mesh in Unreal. Einfache, einheitliche Oberflächen können ein sich wiederholendes Material nutzen; Objekte mit unterschiedlichen Details erhalten eine individuelle Texturierung. Pixie wählt automatisch den passenden Ablauf.

<img src="../../site/assets/local-gargoyle.png" width="720" alt="Lokal generierter Wasserspeier aus Kalkstein in der Vorschau von Unreal Engine 5.9" />

<sub>Tatsächliches Ergebnis lokaler Generierung direkt in der Engine. Kein Austausch durch ein manuell modelliertes Objekt.</sub>

<img src="../../site/assets/local-pump.png" width="720" alt="Drei Offline-Ansichten einer lokal generierten Pumpe mit abgenutzten Metalloberflächen" />

<sub>Früheres Beispiel lokaler Generierung: drei Offline-Ansichten desselben generierten Pumpen-Meshs.</sub>

Aktiviere **Lokale Asset-Generierung** in Pixie, um das optionale Modellpaket herunterzuladen. Empfohlen wird eine kompatible NVIDIA-GPU mit mindestens 12 GB VRAM; der 8-GB-Modus ist experimentell. Statische Assets werden lokal generiert, ohne separate kostenpflichtige Generierungs-API oder Coding-Agenten; für die Sprachkoordination wird weiterhin Gemini Live verwendet. Ergebnisse und Dauer hängen vom Objekt und der Hardware ab. Die Generierung wurde in Unreal Engine 5.9 demonstriert.

<img src="../../docs/images/2-blueprint.png" alt="Per Sprache erstellter Blueprint-Graph mit Fallschaden" />

<img src="../../docs/images/3-tower.png" alt="Ein vom zweiten Gehirn gebauter steinerner Wachturm" />

<img src="../../docs/images/5-undo.png" alt="Rückgängig per Sprache, über das Bedienfeld oder mit Strg+Z" />

## Was sie kann

| | |
|---|---|
| 🎮 **Level** | Erstellt, verschiebt, kopiert und löscht Actors, Lichtquellen, Kameras und Komponenten. Speichert, startet das Spiel und erstellt Screenshots. |
| 🧩 **Blueprints** | Fügt Knoten, Variablen und Funktionen hinzu, verbindet sie, kompiliert und liest Fehlermeldungen aus. |
| 🎨 **Materialien und Eingaben** | Materialgraphen und -instanzen, Input Actions und Tastenbelegungen. |
| 🧱 **Lokale 3D-Assets** | Prüfe und überarbeite die FLUX-Referenz oder Textur vor der lokalen Generierung. Pixie optimiert und platziert das Ergebnis in Unreal und bereinigt anschließend temporäre Dateien. Optionales Modellpaket. |
| 🪨 **Kostenlose Spiel-Assets** | Nahtlose Texturen mit Normal- und Roughness-Maps, Spielsounds und Modelle aus deinem eigenen Blender. |
| 🤝 **Zweites Gehirn** | Übergibt C++, Refactoring und umfangreiche Aufgaben an Claude Code, Codex, Gemini CLI, OpenCode oder OpenRouter über dein eigenes Konto. |
| 🖱 **Der Rest von Windows** | Ein eigener Cursor: klickt, tippt, scrollt und zieht Dateien. Öffnet Programme und Websites. |
| 📄 **Kennt dein Spiel** | Hänge das Design-Dokument (PDF, TXT, Markdown) an und stelle Fragen dazu. |

<img src="../../docs/images/4-textures.png" alt="Von Pixie erstelltes Texturset für moosbewachsenen Stein" />

<img src="../../docs/images/6-windows.png" alt="Pixies Cursor in einem gewöhnlichen Fenster" />

## In 3 Schritten starten

1. Starte **[PixieSetup.exe](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest/download/PixieSetup.exe)**.
2. Füge im Assistenten einen [kostenlosen Gemini-Schlüssel](https://aistudio.google.com/app/apikey) ein und wähle dein Unreal-Projekt aus.
3. Klicke auf **Pixie starten** und sprich.

Pixie installiert ihr Plugin selbst im Projekt; du musst nichts kompilieren. War der Editor geöffnet, starte ihn einmal neu.

**Du brauchst:** Windows 10 oder 11, ein Mikrofon, Internet und Unreal Engine 5.5–5.9 für die Unreal-Werkzeuge.

## Was du sagen kannst

> „Platziere ein Punktlicht über dem Tisch und mach es wärmer.“<br>
> „Lass die Tür öffnen, wenn der Spieler E drückt.“<br>
> „Füge Fallschaden hinzu: ab fünf Metern einen Lebenspunkt pro Meter.“<br>
> „Erstelle eine moosbewachsene Steintextur und wende sie auf den Boden an.“<br>
> „Erstelle einen verwitterten steinernen Wasserspeier und platziere ihn im Level.“<br>
> „Bitte Claude, eine Health-Komponente in C++ zu schreiben.“<br>
> „Mach das rückgängig.“

<a name="free-and-pro"></a>

## Free und Pro

| | Free | Pro |
|---|:---:|:---:|
| Sprachgespräche in 8 Sprachen | ✅ | ✅ |
| Windows: Programme, Dateien, Fenster, Pixies eigener Cursor | ✅ | ✅ |
| Zweites Gehirn, Texturen, Sounds, Blender-Modelle | ✅ | ✅ |
| **Unreal Engine 5.5–5.9**: Level, Blueprints, Materialien, Eingaben, Rückgängig | | ✅ |
| Asset-Import ins Projekt, Unreal MCP in 5.9 | | ✅ |

**[Pixie Pro holen](https://pixie-ai.pro/#pricing)**, Schlüssel unter **Einstellungen → Pixie-Pro-Lizenz** einfügen und **Aktivieren** klicken. Der Schlüssel gilt für einen PC.

Kein Unreal? **[Pixie Free](https://github.com/PixieAiAssistant/pixie-voice-cursor)** ist die eigenständige Windows-Version: ein kostenloser, sprachgesteuerter Cursor.

## Gut zu wissen

* **Was online übertragen wird:** Deine Stimme und alle 3 Sekunden ein Bildschirmbild werden mit deinem eigenen Schlüssel an Google Gemini Live gesendet. Aufgaben für das zweite Gehirn gehen an den verbundenen Dienst.
* **Sicherheit:** Namen werden mit deiner Engine abgeglichen, Graph-Änderungen werden vollständig oder gar nicht übernommen, gefährliche Python- und Shell-Befehle werden blockiert. Senden, Kaufen und Löschen erfordern deine Bestätigung per Sprache. **Zweimal Esc** stoppt den Cursor.
* **Tastenkürzel:** Strg+Alt+M Mikrofon, Strg+Alt+P Bedienfeld, Strg+Alt+B zweites Gehirn, Strg+Alt+Z rückgängig.
* **Technische Details, Tests, Build aus dem Quellcode, Grenzen und Roadmap:** [docs/DEVELOPMENT.md](../../docs/DEVELOPMENT.md).

## Drittanbieter-Komponenten

Bei Aktivierung der Cursor-Steuerung werden zwei Komponenten heruntergeladen:

* der Icon-Detektor [OmniParser v3](https://github.com/microsoft/OmniParser) von Microsoft (MIT), konvertiert in ONNX;
* [ONNX Runtime](https://github.com/microsoft/onnxruntime) mit DirectML von Microsoft (MIT).

## Lizenz

Proprietär. Siehe [LICENSE](../../LICENSE). Fragen und Feedback sind unter [Issues](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/issues) willkommen.

<div align="center"><sub>Für Spieleentwickler, die lieber sprechen als klicken.</sub></div>
