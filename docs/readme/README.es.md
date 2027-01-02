🌐 [**English**](../../README.md) · [**Русский**](README.ru.md) · **Español** · [**简体中文**](README.zh.md) · [**हिन्दी**](README.hi.md) · [**Français**](README.fr.md) · [**Deutsch**](README.de.md) · [**Українська**](README.uk.md)

> [!IMPORTANT]
> **🎁 Sorteo: 1000 suscripciones gratuitas de un mes a Pixie Pro**
>
> Sin tarjeta ni renovación automática. Un regalo por persona y por PC, hasta agotar existencias. Código promocional: **CREATOR** (ya incluido en el enlace de abajo).
>
> **[Obtén tu mes gratuito de Pixie Pro →](https://pixie-ai.pro/promo?code=CREATOR)**

<div align="center">

<img src="../../site/assets/pixie-ai-icon.png" width="110" alt="Pixie" />

# Pixie — Tu operadora de IA para Unreal Engine

Controla el editor con comandos de voz naturales, delega tareas complejas a tu agente de programación preferido y mantén tu flujo creativo.

[**⬇ Descargar para Windows**](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest/download/PixieSetup.exe) · [Sitio web](https://pixie-ai.pro) · [Free y Pro](#free-and-pro) · [Historial de cambios](../../CHANGELOG.md)

[![Release](https://img.shields.io/github/v/release/PixieAiAssistant/Pixie-voice-assistant-for-ue5?label=release&color=7b61ff)](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest)
![Unreal Engine](https://img.shields.io/badge/Unreal%20Engine-5.5%20%E2%80%93%205.9-1c1c1f)
![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078d4)
![Voice](https://img.shields.io/badge/voice%20key-free-22c08a)

<img src="../../docs/images/demo.gif" width="760" alt="Ocho cajas aparecen en círculo y comienzan a brillar; después, el segundo cerebro construye una torre de vigilancia de piedra" />

<sub>Grabado en el editor real de Unreal Engine 5.9. Se ha recortado el tiempo de espera.</sub>

</div>

## Una frase en lugar de diez clics

<img src="../../docs/images/1-level.png" alt="Ocho cajas en círculo a partir de una frase" />

**De una petición por voz a un objeto 3D**

«Crea una gárgola de piedra desgastada y colócala en el nivel». Pixie genera el modelo y sus texturas en tu PC, simplifica la geometría, hornea los detalles de superficie en mapas de normales, e importa y coloca la malla estática terminada en Unreal. Las superficies simples y uniformes pueden usar un material repetitivo; los objetos con detalles diferenciados usan texturas únicas. Pixie elige automáticamente el proceso adecuado.

<img src="../../site/assets/local-gargoyle.png" width="720" alt="Gárgola de piedra caliza generada localmente, en la vista previa de Unreal Engine 5.9" />

<sub>Resultado real de generación local dentro del motor. Sin sustituirlo por un modelo hecho a mano.</sub>

<img src="../../site/assets/local-pump.png" width="720" alt="Tres vistas sin conexión de una bomba generada localmente, con superficies metálicas desgastadas" />

<sub>Ejemplo anterior de generación local: tres vistas sin conexión de la misma malla de bomba generada.</sub>

Activa **Generación local de recursos** en Pixie para descargar el paquete opcional de modelos. Se recomienda una GPU NVIDIA compatible con 12 GB de VRAM o más; el modo de 8 GB es experimental. La generación de recursos estáticos se realiza localmente, sin una API de generación de pago ni un agente de programación independiente. La coordinación por voz sigue utilizando Gemini Live. Los resultados y tiempos de generación varían según el objeto y el equipo. La generación se ha demostrado en Unreal Engine 5.9.

<img src="../../docs/images/2-blueprint.png" alt="Gráfico de Blueprint con daño por caída creado mediante voz" />

<img src="../../docs/images/3-tower.png" alt="Torre de vigilancia de piedra construida por el segundo cerebro" />

<img src="../../docs/images/5-undo.png" alt="Deshacer por voz, desde el panel o con Ctrl+Z" />

## Lo que puede hacer

| | |
|---|---|
| 🎮 **Niveles** | Crea, mueve, copia y elimina actores, luces, cámaras y componentes. Guarda, inicia la partida y hace capturas de pantalla. |
| 🧩 **Blueprints** | Añade y conecta nodos, variables y funciones; compila y lee los errores. |
| 🎨 **Materiales y entrada** | Gráficos e instancias de materiales, Input Actions y asignación de teclas. |
| 🧱 **Recursos 3D locales** | Revisa y modifica la referencia o textura de FLUX antes de iniciar la generación local. Pixie optimiza y coloca el recurso resultante en Unreal y limpia los archivos temporales. Paquete de modelos opcional. |
| 🪨 **Recursos de juego gratuitos** | Texturas sin costuras con mapas de normales y rugosidad, sonidos de juego y modelos de tu propio Blender. |
| 🤝 **Segundo cerebro** | Delega C++, refactorizaciones y tareas grandes a Claude Code, Codex, Gemini CLI, OpenCode u OpenRouter, con tu propia cuenta. |
| 🖱 **El resto de Windows** | Un cursor propio: hace clic, escribe, desplaza y arrastra archivos. Abre programas y sitios web. |
| 📄 **Conoce tu juego** | Adjunta el documento de diseño (PDF, TXT, Markdown) y haz preguntas sobre él. |

<img src="../../docs/images/4-textures.png" alt="Conjunto de texturas de piedra con musgo creado por Pixie" />

<img src="../../docs/images/6-windows.png" alt="Cursor de Pixie en una ventana normal" />

## Empieza en 3 pasos

1. Ejecuta **[PixieSetup.exe](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest/download/PixieSetup.exe)**.
2. En el asistente, pega una [clave gratuita de Gemini](https://aistudio.google.com/app/apikey) y elige tu proyecto de Unreal.
3. Pulsa **Iniciar Pixie** y habla.

Pixie instala su complemento en el proyecto automáticamente; no hay nada que compilar. Si el editor estaba abierto, reinícialo una vez.

**Necesitas:** Windows 10 u 11, un micrófono, Internet y Unreal Engine 5.5–5.9 para las herramientas de Unreal.

## Cosas que puedes decir

> «Pon una luz puntual encima de la mesa y hazla más cálida».<br>
> «Haz que la puerta se abra cuando el jugador pulse E».<br>
> «Añade daño por caída: a partir de cinco metros, un punto de vida por metro».<br>
> «Crea una textura de piedra con musgo y aplícala al suelo».<br>
> «Crea una gárgola de piedra desgastada y colócala en el nivel».<br>
> «Pídele a Claude que escriba un componente de salud en C++».<br>
> «Deshaz eso».

<a name="free-and-pro"></a>

## Free y Pro

| | Free | Pro |
|---|:---:|:---:|
| Conversación por voz en 8 idiomas | ✅ | ✅ |
| Windows: programas, archivos, ventanas y cursor propio de Pixie | ✅ | ✅ |
| Segundo cerebro, texturas, sonidos y modelos de Blender | ✅ | ✅ |
| **Unreal Engine 5.5–5.9**: niveles, Blueprints, materiales, entrada y deshacer | | ✅ |
| Importación de recursos al proyecto, Unreal MCP en 5.9 | | ✅ |

**[Obtén Pixie Pro](https://pixie-ai.pro/#pricing)**, pega la clave en **Ajustes → Licencia de Pixie Pro** y pulsa **Activar**. La clave funciona en un PC.

¿No tienes Unreal? **[Pixie Free](https://github.com/PixieAiAssistant/pixie-voice-cursor)** es la versión independiente para Windows: un cursor gratuito controlado por voz.

## Información útil

* **Qué se envía por Internet:** tu voz y una captura de pantalla cada 3 segundos se envían a Google Gemini Live con tu propia clave. Las tareas del segundo cerebro se envían al servicio que hayas conectado.
* **Seguridad:** los nombres se comprueban con tu motor; los cambios en gráficos se aplican completos o no se aplican; los comandos peligrosos de Python y shell se bloquean. Enviar, comprar y eliminar requieren tu confirmación por voz. Pulsa **Esc dos veces** para detener el cursor.
* **Atajos de teclado:** Ctrl+Alt+M micrófono, Ctrl+Alt+P panel, Ctrl+Alt+B segundo cerebro, Ctrl+Alt+Z deshacer.
* **Detalles técnicos, pruebas, compilación desde el código fuente, límites y hoja de ruta:** [docs/DEVELOPMENT.md](../../docs/DEVELOPMENT.md).

## Componentes de terceros

El control del cursor descarga dos componentes al activarlo:

* el detector de iconos [OmniParser v3](https://github.com/microsoft/OmniParser) de Microsoft (MIT), convertido a ONNX;
* [ONNX Runtime](https://github.com/microsoft/onnxruntime) con DirectML de Microsoft (MIT).

## Licencia

Propietaria. Consulta [LICENSE](../../LICENSE). Puedes enviar preguntas y comentarios en [Issues](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/issues).

<div align="center"><sub>Hecho para desarrolladores de videojuegos que prefieren hablar en lugar de hacer clic.</sub></div>
