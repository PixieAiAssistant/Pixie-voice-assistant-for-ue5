🌐 [**English**](../../README.md) · [**Русский**](README.ru.md) · [**Español**](README.es.md) · [**简体中文**](README.zh.md) · [**हिन्दी**](README.hi.md) · **Français** · [**Deutsch**](README.de.md) · [**Українська**](README.uk.md)

> [!IMPORTANT]
> **🎁 Offre : 1 000 abonnements Pixie Pro offerts pendant un mois**
>
> Sans carte bancaire ni renouvellement automatique. Un cadeau par personne et par PC, dans la limite des disponibilités. Code promo : **CREATOR** (déjà renseigné dans le lien ci-dessous).
>
> **[Profitez de votre mois gratuit de Pixie Pro →](https://pixie-ai.pro/promo?code=CREATOR)**

<div align="center">

<img src="../../site/assets/pixie-ai-icon.png" width="110" alt="Pixie" />

# Pixie — Votre opératrice IA pour Unreal Engine

Contrôlez votre éditeur à la voix, déléguez les tâches complexes à votre agent de programmation préféré et restez concentré sur votre création.

[**⬇ Télécharger pour Windows**](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest/download/PixieSetup.exe) · [Site web](https://pixie-ai.pro) · [Free et Pro](#free-and-pro) · [Journal des modifications](../../CHANGELOG.md)

[![Release](https://img.shields.io/github/v/release/PixieAiAssistant/Pixie-voice-assistant-for-ue5?label=release&color=7b61ff)](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest)
![Unreal Engine](https://img.shields.io/badge/Unreal%20Engine-5.5%20%E2%80%93%205.9-1c1c1f)
![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078d4)
![Voice](https://img.shields.io/badge/voice%20key-free-22c08a)

<img src="../../docs/images/demo.gif" width="760" alt="Huit caisses apparaissent en cercle et se mettent à briller, puis le second cerveau construit une tour de guet en pierre" />

<sub>Enregistré dans le véritable éditeur Unreal Engine 5.9. Le temps d'attente a été raccourci.</sub>

</div>

## Une phrase plutôt que dix clics

<img src="../../docs/images/1-level.png" alt="Huit caisses disposées en cercle à partir d'une seule phrase" />

**D'une demande vocale à un objet 3D**

« Crée une gargouille en pierre patinée et place-la dans le niveau. » Pixie génère le modèle et ses textures sur votre PC, simplifie la géométrie, précalcule les détails de surface dans des cartes de normales, puis importe et place le maillage statique final dans Unreal. Les surfaces simples et uniformes peuvent utiliser un matériau répétitif ; les objets comportant des détails distincts utilisent un texturage unique. Pixie choisit automatiquement le processus adapté.

<img src="../../site/assets/local-gargoyle.png" width="720" alt="Gargouille en calcaire générée localement, dans l'aperçu d'Unreal Engine 5.9" />

<sub>Résultat réel de génération locale dans le moteur. Aucun remplacement par un modèle créé manuellement.</sub>

<img src="../../site/assets/local-pump.png" width="720" alt="Trois vues hors ligne d'une pompe générée localement, avec des surfaces métalliques usées" />

<sub>Exemple antérieur de génération locale : trois vues hors ligne du même maillage de pompe généré.</sub>

Activez **Génération locale de ressources** dans Pixie pour télécharger son pack de modèles facultatif. Une carte NVIDIA compatible disposant d'au moins 12 Go de VRAM est recommandée ; le mode 8 Go est expérimental. La génération de ressources statiques s'effectue localement, sans API de génération payante ni agent de programmation distinct ; la coordination vocale utilise toujours Gemini Live. Les résultats et la durée de génération varient selon l'objet et le matériel. Génération démontrée dans Unreal Engine 5.9.

<img src="../../docs/images/2-blueprint.png" alt="Graphe Blueprint avec dégâts de chute créé à la voix" />

<img src="../../docs/images/3-tower.png" alt="Tour de guet en pierre construite par le second cerveau" />

<img src="../../docs/images/5-undo.png" alt="Annuler à la voix, depuis le panneau ou avec Ctrl+Z" />

## Ce qu'elle sait faire

| | |
|---|---|
| 🎮 **Niveaux** | Crée, déplace, copie et supprime des acteurs, lumières, caméras et composants. Enregistre, lance le jeu et prend des captures d'écran. |
| 🧩 **Blueprints** | Ajoute et relie des nœuds, variables et fonctions, compile et lit les erreurs. |
| 🎨 **Matériaux et entrées** | Graphes et instances de matériaux, Input Actions, raccourcis clavier. |
| 🧱 **Ressources 3D locales** | Vérifiez et corrigez la référence ou la texture FLUX avant de lancer la génération locale. Pixie optimise et place la ressource obtenue dans Unreal, puis nettoie les fichiers temporaires. Pack de modèles facultatif. |
| 🪨 **Ressources de jeu gratuites** | Textures raccordables avec cartes de normales et de rugosité, sons de jeu et modèles issus de votre propre Blender. |
| 🤝 **Second cerveau** | Confie le C++, les refactorisations et les tâches complexes à Claude Code, Codex, Gemini CLI, OpenCode ou OpenRouter, via votre compte. |
| 🖱 **Le reste de Windows** | Son propre curseur : clique, saisit du texte, fait défiler et glisse-dépose des fichiers. Ouvre les programmes et les sites. |
| 📄 **Connaît votre jeu** | Joignez le document de conception (PDF, TXT, Markdown) et posez-lui des questions. |

<img src="../../docs/images/4-textures.png" alt="Ensemble de textures de pierre moussue créé par Pixie" />

<img src="../../docs/images/6-windows.png" alt="Curseur de Pixie dans une fenêtre ordinaire" />

## Démarrer en 3 étapes

1. Lancez **[PixieSetup.exe](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/releases/latest/download/PixieSetup.exe)**.
2. Dans l'assistant d'installation, collez une [clé Gemini gratuite](https://aistudio.google.com/app/apikey) et choisissez votre projet Unreal.
3. Cliquez sur **Démarrer Pixie** et parlez.

Pixie installe elle-même son plugin dans le projet ; rien à compiler. Si l'éditeur était ouvert, redémarrez-le une fois.

**Il vous faut :** Windows 10 ou 11, un microphone, Internet et Unreal Engine 5.5–5.9 pour les outils Unreal.

## Exemples de commandes

> « Place une lumière ponctuelle au-dessus de la table et rends-la plus chaude. »<br>
> « Fais en sorte que la porte s'ouvre lorsque le joueur appuie sur E. »<br>
> « Ajoute des dégâts de chute : à partir de cinq mètres, un point de vie par mètre. »<br>
> « Crée une texture de pierre moussue et applique-la au sol. »<br>
> « Crée une gargouille en pierre patinée et place-la dans le niveau. »<br>
> « Demande à Claude d'écrire un composant de santé en C++. »<br>
> « Annule ça. »

<a name="free-and-pro"></a>

## Free et Pro

| | Free | Pro |
|---|:---:|:---:|
| Conversation vocale en 8 langues | ✅ | ✅ |
| Windows : programmes, fichiers, fenêtres et curseur de Pixie | ✅ | ✅ |
| Second cerveau, textures, sons, modèles Blender | ✅ | ✅ |
| **Unreal Engine 5.5–5.9** : niveaux, Blueprints, matériaux, entrées, annulation | | ✅ |
| Importation de ressources dans le projet, Unreal MCP en 5.9 | | ✅ |

**[Obtenez Pixie Pro](https://pixie-ai.pro/#pricing)**, collez la clé dans **Paramètres → Licence Pixie Pro**, puis cliquez sur **Activer**. La clé fonctionne sur un PC.

Pas d'Unreal ? **[Pixie Free](https://github.com/PixieAiAssistant/pixie-voice-cursor)** est la version Windows autonome : un curseur gratuit contrôlé à la voix.

## Bon à savoir

* **Ce qui est transmis en ligne :** votre voix et une capture de l'écran toutes les 3 secondes sont envoyées à Google Gemini Live avec votre propre clé. Les tâches du second cerveau sont envoyées au service que vous avez connecté.
* **Sécurité :** les noms sont vérifiés dans votre moteur, les modifications de graphes sont appliquées intégralement ou pas du tout, et les commandes Python et shell dangereuses sont bloquées. Envois, achats et suppressions nécessitent votre accord vocal. **Deux appuis sur Échap** arrêtent le curseur.
* **Raccourcis :** Ctrl+Alt+M microphone, Ctrl+Alt+P panneau, Ctrl+Alt+B second cerveau, Ctrl+Alt+Z annuler.
* **Détails techniques, tests, compilation depuis les sources, limites et feuille de route :** [docs/DEVELOPMENT.md](../../docs/DEVELOPMENT.md).

## Composants tiers

Le contrôle du curseur télécharge deux composants lors de son activation :

* le détecteur d'icônes [OmniParser v3](https://github.com/microsoft/OmniParser) de Microsoft (MIT), converti en ONNX ;
* [ONNX Runtime](https://github.com/microsoft/onnxruntime) avec DirectML de Microsoft (MIT).

## Licence

Propriétaire. Voir [LICENSE](../../LICENSE). Vos questions et commentaires sont les bienvenus dans [Issues](https://github.com/PixieAiAssistant/Pixie-voice-assistant-for-ue5/issues).

<div align="center"><sub>Pour les développeurs de jeux qui préfèrent parler plutôt que cliquer.</sub></div>
