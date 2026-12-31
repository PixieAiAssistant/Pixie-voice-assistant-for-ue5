# Third-party notices - Pixie local asset generation

The optional local asset pipeline installs separately licensed models and software on the user's own computer. They are **not relicensed under Pixie's proprietary license**. Read the actual license copies here; the descriptions below are for identification, not replacements for the terms. The setup action requires acceptance of the applicable third-party terms before enabling/installing/updating the pack. Third-party licensors' restrictions remain applicable to use and redistribution. In particular CreativeML Open RAIL++-M Attachment A and DINOv3 License section 1(b) contain use restrictions. Do not treat this list as a legal opinion or blanket authorization for every use or jurisdiction.

## Model and program sources

* **FLUX.2 [klein] 4B**, by Black Forest Labs: Apache License 2.0 (`Apache-2.0.txt`). Pixie downloads leejet's Q4_0 GGUF conversion of this model ([pinned conversion](https://huggingface.co/leejet/FLUX.2-klein-4B-GGUF/tree/3b1f5a9dc3abb32238b053aeb3d823c30afdacbd)); upstream [model](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B). Also uses BFL's [small decoder](https://huggingface.co/black-forest-labs/FLUX.2-small-decoder/tree/a3efc24f613ef42d9428af62fdbd6f5fd8856c4a), Apache-2.0.
* **Qwen3-4B text encoder**: Apache-2.0 (`Apache-2.0.txt`), [upstream](https://huggingface.co/Qwen/Qwen3-4B), [Unsloth Q4_K_M conversion](https://huggingface.co/unsloth/Qwen3-4B-GGUF/tree/22c9fc8a8c7700b76a1789366280a6a5a1ad1120). The distinct Qwen Image model is not used.
* **TripoSG**, Copyright (c) 2025 VAST-AI-Research and contributors: MIT for source and [model](https://huggingface.co/VAST-AI/TripoSG/tree/2c1c516d22d58db486a058d98d31bb6177344e06), with Apache-2.0 adaptations from Hugging Face Diffusers, and DINOv2 encoder. The [pinned source](https://github.com/VAST-AI-Research/TripoSG/tree/a2fce33522cebc080247ad35ab811aeeedc19581) is downloaded as a selected file tree; see `TripoSG-LICENSE.txt`, `TripoSG-NOTICE.txt`, and `Apache-2.0.txt`. Pixie does not download the optional BRIA RMBG demo, FlashVDM extension or diso, does not invoke them, and keeps `use_flash_decoder=False`. Existing local installations may contain old files from previously downloaded archives; they are not used by this pipeline.
* **Marigold IID Appearance v1.1**, prs-eth, [pinned model card](https://huggingface.co/prs-eth/marigold-iid-appearance-v1-1/blob/e7280a0a0fc5a0df0b36050882b3d8b77da22fd9/README.md): CreativeML Open RAIL++-M. The original model-card license link is [Stable Diffusion 2 LICENSE-MODEL](https://huggingface.co/stabilityai/stable-diffusion-2/blob/main/LICENSE-MODEL). When that link returned an access error, Pixie obtained identical full license copies from [sd2-community](https://huggingface.co/sd2-community/stable-diffusion-2/blob/main/LICENSE-MODEL) and the [pinned original duplicate](https://huggingface.co/patrickvonplaten/v2-0/blob/6f3386370f6983f443cc48453c0f0dc546dfb369/LICENSE-MODEL). SHA-256 e514164be7f2ca2c0fb39e7283b01ab4a06d802837eaf171aa4645cfd7ee1157. See `Marigold-OpenRAIL++-M.txt`; **Attachment A restricts certain harmful, illegal, discriminatory, medical-advice and justice-related uses**, among others. This is the complete license, not a permissive Apache/MIT license.
* **Direct3D-V3 shape and color**: MIT, Copyright (c) 2026 Direct3D-V3 contributors. The installer uses [the pinned source](https://github.com/visualbruno/ComfyUI-Direct3D-V3/tree/18f04d8f1b96c61787fbee0eb4255039f3c679e5) and [pinned INT8 model](https://huggingface.co/visualbruno/Direct3D-V3-1.1-int8/tree/c0a2b66f8e7427480542ecc03d4248e32fd5755a). `Direct3D-V3-code-LICENSE.txt` and `Direct3D-V3-model-LICENSE.txt` are the exact packaged copies. Uses separate native voxelization/fill-hole components from that pinned source; native wheel metadata and notices are retained. The optional Qwen Image/nvdiffrast workflow is not invoked.
* **DINOv3 encoder**, Meta: DINOv3 License (`DINOv3-LICENSE.md`, exact license supplied by installed model pack). This license contains use, redistribution, research acknowledgment, applicable trade controls and other restrictions. Redistribution requires accompanying terms. See exact text, including section 1(b)(v), before use; no provenance assessment is made here.
* **stable-diffusion.cpp**, leejet and contributors: MIT, [pinned binary release master-1352-400a530](https://github.com/leejet/stable-diffusion.cpp/releases/tag/master-1352-400a530), bundled notices in `sd-*.txt`. These include ggml, BoringSSL, libwebm, libwebp and Opus.
* **Blender**: GPL 3.0 or later, [Blender licensing](https://www.blender.org/about/license/), [portable Blender 4.5.9](https://download.blender.org/release/Blender4.5/). Pixie checks and reuses an existing compatible Blender or downloads its official portable ZIP separately. The complete corresponding source of Pixie's GPL-3.0-or-later **separate Blender program** is `agent/v3_blender_uv.py`, shipped as readable Python source, with `GPL-3.0.txt`. No GPL restriction is added to separate Pixie software. Upstream Blender's source is available through [Blender source](https://projects.blender.org/blender/blender); upstream licensing and notices govern Blender itself.
* **Meshoptimizer** and Pixie's V3 cover helper: see `agent/third_party/meshoptimizer/LICENSE.txt` and `agent/third_party/v3_cover/LICENSE-cover.txt`, distributed alongside their respective binaries and helper source where applicable.

## Embedded Python and wheels

The downloads are pinned in `agent/ml_runtime.json` and `agent/v3_install.py`. Their wheel package metadata and licenses are retained during unpacking (including notices for CUDA/runtime redistribution components as included in official wheels). ANTLR4 Python runtime 4.9.3 is provided as a source archive without the legal text; its [upstream pinned license](https://github.com/antlr/antlr4/blob/4.9.3/LICENSE.txt) is provided here as `ANTLR4-LICENSE.txt`. Local generation does not distribute model weights inside the Pixie executable; the opt-in installer downloads the identified packs. Each dependency's own license takes precedence over this inventory.

Primary runtime (version and license as recorded in `ml_runtime.json`):

- `torch 2.11.0+cu130`: BSD-3-Clause
- `torchvision 0.26.0+cu130`: BSD
- `psutil 7.2.2`: BSD-3-Clause
- `numpy 2.4.3`: BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0
- `diffusers 0.33.1`: Apache 2.0 License
- `transformers 4.51.3`: Apache 2.0 License
- `huggingface-hub 0.30.2`: Apache
- `accelerate 1.6.0`: Apache
- `peft 0.15.2`: Apache
- `safetensors 0.8.0`: See wheel notices
- `trimesh 5.2.6`: The MIT License (MIT)
- `xatlas 0.0.11`: MIT License
- `fast_simplification 0.2.0`: MIT
- `embreex 4.4.0.post1`: Copyright (c) 2015, Anthony Scopatz
- `scipy 1.18.1`: Copyright (c) 2001-2002 Enthought, Inc. 2003, SciPy Developers.
- `scikit-image 0.26.0`: Files: *
- `pillow 13.0.0`: MIT-CMU
- `einops 0.8.2`: MIT
- `jaxtyping 0.3.11`: MIT License
- `typeguard 2.13.3`: MIT
- `ImageIO 2.39.0`: BSD-2-Clause
- `setuptools 81.0.0`: MIT
- `tokenizers 0.21.4`: See wheel notices
- `fsspec 2026.9.0`: BSD-3-Clause
- `lazy-loader 0.6`: BSD-3-Clause
- `networkx 3.7`: BSD-3-Clause
- `packaging 26.4`: Apache-2.0 OR BSD-2-Clause
- `PyYAML 6.0.5`: MIT
- `regex 2026.12.31`: Apache-2.0 AND CNRI-Python
- `sympy 1.14.0`: BSD
- `mpmath 1.3.0`: BSD
- `tifffile 2026.12.12`: BSD-3-Clause
- `tqdm 4.70.2`: MPL-2.0 AND MIT
- `typing_extensions 4.16.0`: PSF-2.0
- `wadler_lindig 0.1.8`: Apache License
- `colorama 0.4.6`: See wheel notices
- `filelock 4.7.0`: MIT
- `importlib_metadata 10.2.0`: Apache-2.0
- `lazy-importer 0.1.0`: Apache-2.0
- `zipp 4.1.2`: MIT
- `Jinja2 3.1.6`: See wheel notices
- `MarkupSafe 3.0.4`: BSD-3-Clause
- `requests 2.34.2`: Apache-2.0
- `charset-normalizer 3.5.3`: MIT
- `idna 3.22`: BSD-3-Clause
- `urllib3 2.8.1`: MIT
- `certifi 2026.11.20`: MPL-2.0
- `omegaconf 2.3.0`: BSD-3-Clause (see wheel license)
- `antlr4-python3-runtime 4.9.3`: BSD
- `python 3.13.12`: PSF

Direct3D-V3 isolated runtime: PyTorch 2.11.0+cu128 and TorchVision 0.26.0+cu128 (BSD-3-Clause and bundled notices); Transformers 4.57.6, Hugging Face Hub 0.36.2 and Tokenizers 0.22.2 (Apache-2.0). Their original legal files are included in installed wheel metadata. Blender's ZIP also retains upstream legal files.
