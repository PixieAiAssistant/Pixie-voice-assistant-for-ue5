🌐 [**English**](../../README.md) · [**Русский**](README.ru.md) · [**Español**](README.es.md) · **简体中文** · [**हिन्दी**](README.hi.md) · [**Français**](README.fr.md) · [**Deutsch**](README.de.md) · [**Українська**](README.uk.md)

> [!IMPORTANT]
> **🎁 赠送活动：1,000 份为期一个月的 Pixie Pro 免费订阅**
>
> 无需银行卡，不会自动续费。每人、每台电脑限领一份，送完即止。优惠码：**CREATOR**（下方链接已自动填入）。
>
> **[领取一个月免费 Pixie Pro →](https://pixie-ai.pro/promo?code=CREATOR)**

<div align="center">

<img src="../../site/assets/pixie-ai-icon.png" width="110" alt="Pixie" />

# Pixie — 你的 Unreal Engine AI 操作助手

用自然语音指令控制编辑器，把复杂任务交给你喜欢的编程智能体，专注于创作流程。

[**⬇ 下载 Windows 版**](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest/download/PixieSetup.exe) · [官方网站](https://pixie-ai.pro) · [Free 与 Pro](#free-and-pro) · [更新日志](../../CHANGELOG.md)

[![Release](https://img.shields.io/github/v/release/PixieAiAssistant/Pixie-voice-assistant-for-ue5?label=release&color=7b61ff)](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest)
![Unreal Engine](https://img.shields.io/badge/Unreal%20Engine-5.5%20%E2%80%93%205.9-1c1c1f)
![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078d4)
![Voice](https://img.shields.io/badge/voice%20key-free-22c08a)

<img src="../../docs/images/demo.gif" width="760" alt="八个木箱围成一圈出现并开始发光，随后第二大脑建造了一座石制瞭望塔" />

<sub>在真实的 Unreal Engine 5.9 编辑器中录制，已剪去等待时间。</sub>

</div>

## 一句话代替十次点击

<img src="../../docs/images/1-level.png" alt="一句话生成围成一圈的八个木箱" />

**从语音请求到 3D 道具**

「创建一尊风化的石质石像鬼，并将它放到关卡中。」Pixie 在你的电脑上生成模型及纹理，简化几何结构，将表面细节烘焙到法线贴图中，再将完成的静态网格导入并放置在 Unreal 中。简单且均匀的表面可以使用平铺材质，具有不同细节的物体则使用独特纹理。Pixie 会自动选择合适的流程。

<img src="../../site/assets/local-gargoyle.png" width="720" alt="Unreal Engine 5.9 预览中本地生成的石灰岩石像鬼" />

<sub>在引擎中的真实本地生成结果，未使用手工建模的替代品。</sub>

<img src="../../site/assets/local-pump.png" width="720" alt="本地生成的磨损金属表面水泵的三个离线视图" />

<sub>较早的本地生成示例：同一个生成水泵网格的三个离线视图。</sub>

在 Pixie 中启用 **本地资源生成**，即可下载可选的模型包。推荐使用具备至少 12 GB 显存的兼容 NVIDIA GPU；8 GB 模式为实验性功能。静态资产在本地生成，无需另行付费的生成 API 或编程智能体；语音协调仍使用 Gemini Live。生成效果和耗时取决于物体与硬件。该生成流程已在 Unreal Engine 5.9 中演示。

<img src="../../docs/images/2-blueprint.png" alt="通过语音创建的包含坠落伤害的 Blueprint 图表" />

<img src="../../docs/images/3-tower.png" alt="第二大脑建造的石制瞭望塔" />

<img src="../../docs/images/5-undo.png" alt="通过语音、面板或 Ctrl+Z 撤销" />

## 她能做什么

| | |
|---|---|
| 🎮 **关卡** | 生成、移动、复制及删除 Actor、灯光、摄像机和组件。保存关卡、启动游戏、截取屏幕。 |
| 🧩 **蓝图** | 添加并连接节点、变量和函数，编译并读取错误信息。 |
| 🎨 **材质与输入** | 材质图和材质实例、Input Actions、按键绑定。 |
| 🧱 **本地 3D 资产** | 在开始本地生成前预览并修改 FLUX 参考图或纹理。Pixie 会优化生成的资产，将其放置到 Unreal 并清理临时文件。模型包为可选项。 |
| 🪨 **免费游戏资源** | 带法线与粗糙度贴图的无缝纹理、游戏音效以及你自己的 Blender 中的模型。 |
| 🤝 **第二大脑** | 通过你自己的账户，将 C++、重构及大型任务委托给 Claude Code、Codex、Gemini CLI、OpenCode 或 OpenRouter。 |
| 🖱 **Windows 中的其他操作** | 拥有自己的光标：点击、输入、滚动、拖拽文件。打开程序和网站。 |
| 📄 **了解你的游戏** | 附上设计文档（PDF、TXT、Markdown），并就其内容提问。 |

<img src="../../docs/images/4-textures.png" alt="Pixie 制作的苔藓石材纹理套装" />

<img src="../../docs/images/6-windows.png" alt="普通窗口中的 Pixie 光标" />

## 三步开始使用

1. 运行 **[PixieSetup.exe](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest/download/PixieSetup.exe)**。
2. 在安装向导中粘贴[免费的 Gemini API 密钥](https://aistudio.google.com/app/apikey)并选择 Unreal 项目。
3. 点击 **启动Pixie**，然后开始说话。

Pixie 会自行将插件安装到项目中，无需编译。如果编辑器已经打开，请重启一次。

**所需条件：** Windows 10 或 11、麦克风、互联网连接；Unreal 工具需要 Unreal Engine 5.5–5.9。

## 指令示例

> 「在桌子上方放置一盏点光源，让光线更暖一些。」<br>
> 「让玩家按下 E 时打开门。」<br>
> 「添加坠落伤害：从五米开始，每米扣除一点生命值。」<br>
> 「制作苔藓石材纹理并应用到地面。」<br>
> 「创建一尊风化的石质石像鬼，并将它放到关卡中。」<br>
> 「让 Claude 用 C++ 编写生命值组件。」<br>
> 「撤销刚才的操作。」

<a name="free-and-pro"></a>

## Free 与 Pro

| | Free | Pro |
|---|:---:|:---:|
| 支持 8 种语言的语音对话 | ✅ | ✅ |
| Windows：程序、文件、窗口及 Pixie 自己的光标 | ✅ | ✅ |
| 第二大脑、纹理、音效、Blender 模型 | ✅ | ✅ |
| **Unreal Engine 5.5–5.9**：关卡、蓝图、材质、输入、撤销 | | ✅ |
| 将资产导入项目，5.9 中的 Unreal MCP | | ✅ |

**[获取 Pixie Pro](https://pixie-ai.pro/#pricing)**，将密钥粘贴到 **设置 → Pixie Pro 许可证**，然后点击 **激活**。密钥可在一台电脑上使用。

没有 Unreal？**[Pixie Free](https://github.com/PixieAiAssistant/pixie-voice-cursor)** 是独立的 Windows 版本：免费的语音控制光标。

## 注意事项

* **发送至互联网的内容：** 你的语音和每 3 秒一张的屏幕截图将通过你自己的密钥发送到 Google Gemini Live。第二大脑的任务会发送到你所连接的服务。
* **安全：** 名称会与引擎核对，图表修改要么全部应用，要么完全不应用，危险的 Python 和 shell 命令会被阻止。发送、购买和删除操作需要你的语音确认。**按两次 Esc** 可停止光标。
* **快捷键：** Ctrl+Alt+M 麦克风，Ctrl+Alt+P 面板，Ctrl+Alt+B 第二大脑，Ctrl+Alt+Z 撤销。
* **技术细节、测试、从源代码构建、限制与路线图：** [docs/DEVELOPMENT.md](../../docs/DEVELOPMENT.md)。

## 第三方组件

开启光标控制时会下载两个组件：

* Microsoft 的 [OmniParser v3](https://github.com/microsoft/OmniParser) 图标检测器（MIT），已转换为 ONNX；
* Microsoft 的 [ONNX Runtime](https://github.com/microsoft/onnxruntime)（MIT），使用 DirectML。

## 许可证

专有软件。请参阅 [LICENSE](../../LICENSE)。欢迎在 [Issues](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/issues) 中提交问题与反馈。

<div align="center"><sub>为更愿意开口而不是点击鼠标的游戏开发者打造。</sub></div>
