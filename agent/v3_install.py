"""Pinned Direct3D-V3 optional runtime; isolates CUDA 12.8 from the primary CUDA 13 runtime."""
from pathlib import Path
import hashlib
import io
import json
import shutil
import subprocess
import zipfile

REV = 'c0a2b66f8e7427480542ecc03d4248e32fd5755a'
CODE_REV = '18f04d8f1b96c61787fbee0eb4255039f3c679e5'
MODEL_REPO = 'visualbruno/Direct3D-V3-1.1-int8'
ENCODER_REPO = 'visualbruno/dinov3-vith16plus-pretrain-lvd1689m'
PREFIX = 'ComfyUI-Direct3D-V3-' + CODE_REV
EXTRA_EXPANSION = 6 * 1024**3
MODEL_LICENSE = 'MIT'
ENCODER_LICENSE = 'DINOv3 License (https://github.com/facebookresearch/dinov3/blob/main/LICENSE.md)'


def _repo(repo, revision, license_, files):
    return dict(repo=repo, revision=revision, license=license_, files=files)


def _download(url, path, size, digest, license_):
    return dict(url=url, license=license_, files={path: [size, digest]})


MANIFEST = {
    'v3/model': _repo(MODEL_REPO, REV, MODEL_LICENSE, {
        'LICENSE': [1081, 'e1faaded6e36b103b1a5c4c7fb55014089df7412'],
        'config.json': [40, 'e955b2d031871e960597bbf21687f8c042ad0a01'],
        'model_index.json': [308, '14887e8c784c5da89f5c480a783e4b6f18a41438'],
        'shape_transformers_512/config.json': [560, '53abfd193874491564b946d153c0f4cab37656d2'],
        'shape_transformers_512/model.safetensors': [1713254124, '0f707e945634f3ea8515e239924703f24ed7d41198c865e9c7db2d07956f902a'],
        'shape_transformers_1024/config.json': [562, '62c92d317ab2c0a6475b7c7203e19cecc0779f62'],
        'shape_transformers_1024/model.safetensors': [1713254124, '19165c95d28c61fd9c8e994e7b272c65ed797773ff8498cc001a0cd373219bb7'],
    }),
    'v3/albedo-research': _repo(MODEL_REPO, REV, MODEL_LICENSE, {
        'LICENSE': [1081, 'e1faaded6e36b103b1a5c4c7fb55014089df7412'],
        'model_index.json': [308, '14887e8c784c5da89f5c480a783e4b6f18a41438'],
        'texture_transformers_1024/config.json': [512, '479aecc46cbf78ecaefa6896c272bcfbc0503508'],
        'texture_transformers_1024/model.safetensors': [1771764932, '4fd805ea2515739baf5a28731e1faaf8c3159fd03e9863dbdf11dae45b509854'],
    }),
    'v3/encoder': _repo(ENCODER_REPO, 'addac00989ad35f60cb35b8e2cc929fa8f582f09', ENCODER_LICENSE, {
        'LICENSE': [7503, 'f531b1e6b5ab2318957bbf8ad1bda9f800a23e17'],
        'config.json': [744, '136174e19cf92f5af441d1b42b4534a81e831b97'],
        'preprocessor_config.json': [585, '0126173c1ab7b75bbd9102e37de8a56ffe0a012b'],
        'model.safetensors': [3362432800, '3e1d4d18b9bfa9f28fad8e9de6a783f1313532d3460efa4cd0b12521d81d1a4d'],
    }),
    'v3-code': _download('https://codeload.github.com/visualbruno/ComfyUI-Direct3D-V3/zip/' + CODE_REV,
        'v3/packages/direct3dv3.zip', 7079585, '4bdff26149c2ac89c3dfc6a0efab8309a78da34c3f9922c9a06eff63dc334659', MODEL_LICENSE),
    'v3-wheel-torch': _download('https://download-r2.pytorch.org/whl/cu128/torch-2.11.0%2Bcu128-cp313-cp313-win_amd64.whl',
        'v3/packages/torch.whl', 2753196039, '6f367e62fd81b75cdf23ca4b75ced834d2db2cf98d1588ac935bde345de9de23', 'BSD-3-Clause'),
    'v3-wheel-torchvision': _download('https://download-r2.pytorch.org/whl/cu128/torchvision-0.26.0%2Bcu128-cp313-cp313-win_amd64.whl',
        'v3/packages/torchvision.whl', 9649962, '0232cb219927a52d6c98ff202f32d1cdf4802c2195a85fc1f1a0c1b0b4983a4d', 'BSD-3-Clause'),
    'v3-wheel-transformers': _download('https://files.pythonhosted.org/packages/03/b8/e484ef633af3887baeeb4b6ad12743363af7cce68ae51e938e00aaa0529d/transformers-4.57.6-py3-none-any.whl',
        'v3/packages/transformers.whl', 11993498, '4c9e9de11333ddfe5114bc872c9f370509198acf0b87a832a0ab9458e2bd0550', 'Apache-2.0'),
    'v3-wheel-hub': _download('https://files.pythonhosted.org/packages/a8/af/48ac8483240de756d2438c380746e7130d1c6f75802ef22f3c6d49982787/huggingface_hub-0.36.2-py3-none-any.whl',
        'v3/packages/huggingface_hub.whl', 566395, '48f0c8eac16145dfce371e9d2d7772854a4f591bcb56c9cf548accf531d54270', 'Apache-2.0'),
    'v3-wheel-tokenizers': _download('https://files.pythonhosted.org/packages/65/71/0670843133a43d43070abeb1949abfdef12a86d490bea9cd9e18e37c5ff7/tokenizers-0.22.2-cp39-abi3-win_amd64.whl',
        'v3/packages/tokenizers.whl', 2747786, 'c9ea31edff2968b44a88f97d784c2f16dc0729b8b143ed004699ebca91f05c48', 'Apache-2.0'),
}
COMPONENTS = tuple(MANIFEST)
NATIVE = {
    'cudavoxelize-0.1.0+torch2.11.cu128-cp313-cp313-win_amd64.whl': (116530, '395d1dd307d5661da278ae692f322e76a3ab76e1d9aca917c4ed6a6d0aef24f5'),
    'fillhole_cpp-0.1.0+torch2.11.cu128-cp313-cp313-win_amd64.whl': (136556, '4eada50241cb5a12066d737defd9aa7eda3426dafb23d29d8fbe8fb8a365f44a'),
}


def _copy(src, target, root):
    if target.is_symlink() or not target.resolve().is_relative_to(root):
        raise ValueError('Unsafe V3 extraction path')
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + '.pixie-unpack')
    if tmp.is_symlink() or not tmp.resolve().is_relative_to(root):
        raise ValueError('Unsafe V3 temporary path')
    with tmp.open('wb') as out:
        shutil.copyfileobj(src, out, length=1024**2)
    tmp.replace(target)


def _extract_wheel(wheel, dest, root, stop):
    with zipfile.ZipFile(wheel) as z:
        for entry in z.infolist():
            if stop.is_set():
                raise InterruptedError('Paused')
            if entry.is_dir():
                continue
            path = entry.filename
            if path.startswith(('/', '\\')) or '..' in Path(path).parts:
                raise ValueError('Unsafe V3 wheel path')
            if '.data/purelib/' in path:
                path = path.split('.data/purelib/', 1)[1]
            if '.data/platlib/' in path:
                path = path.split('.data/platlib/', 1)[1]
            with z.open(entry) as src:
                _copy(src, dest / path, root)


def embedded_python_ready(runtime, expected_paths):
    """Fast, local check used both by installation and the task entry point."""
    runtime=Path(runtime)
    try:
        exe=runtime/"python.exe"
        archive=runtime/"python313.zip"
        config=runtime/"python313._pth"
        if not exe.is_file() or exe.stat().st_size==0 or not archive.is_file():
            return False
        if config.read_text("ascii").splitlines()!=list(expected_paths):
            return False
        with zipfile.ZipFile(archive) as z:
            # The embedded runtime cannot even start without these stdlib modules.
            return all(z.getinfo(name).file_size>0 for name in
                       ("encodings/__init__.pyc","codecs.pyc","os.pyc"))
    except (OSError,ValueError,TypeError,KeyError,zipfile.BadZipFile):
        return False


PRIMARY_PATHS=("python313.zip",".","Lib/site-packages","workers")
V3_PATHS=("python313.zip",".","../code","../libs","../../runtime/Lib/site-packages","../../runtime/workers")


def ready(root):
    v = Path(root) / 'v3'
    try:
        marker = json.loads((v / 'runtime-installed.json').read_text('utf8'))
        if marker != {'code': CODE_REV, 'torch': '2.11.0+cu128'}:
            return False
        files = ['runtime/python.exe', 'runtime/python313._pth', 'code/direct3d/pipeline.py',
                 'code/LICENSE', 'libs/torch/__init__.py', 'libs/torch/version.py',
                 'libs/torchvision/__init__.py', 'libs/transformers/__init__.py',
                 'libs/huggingface_hub/__init__.py', 'libs/tokenizers/__init__.py',
                 'libs/cudavoxelize.cp313-win_amd64.pyd', 'libs/fillhole_cpp.cp313-win_amd64.pyd',
                 'encoder/LICENSE']
        return embedded_python_ready(v/'runtime', V3_PATHS) and all((v / x).is_file() for x in files)
    except (OSError, ValueError, TypeError):
        return False


def unpack(root, stop, progress, valid):
    """Use primary embedded Python and common packages, never alter user installs."""
    root = Path(root).resolve()
    v = root / 'v3'
    v.mkdir(exist_ok=True)
    marker = v / 'runtime-installed.json'
    if ready(root):
        return
    runtime = v / 'runtime'
    libs = v / 'libs'
    code = v / 'code'
    runtime.mkdir(exist_ok=True)
    for src in (root / 'runtime').iterdir():
        if stop.is_set():
            raise InterruptedError('Paused')
        if src.is_file() and src.suffix.lower() in ('.pyd', '.dll', '.exe', '.zip', '.txt'):
            with src.open('rb') as f:
                _copy(f, runtime / src.name, root)
    # Relative paths keep the model installation movable. The CUDA 12.8 overlay
    # must precede common CUDA 13 packages copied by the ordinary installer.
    pth = 'python313.zip\n.\n../code\n../libs\n../../runtime/Lib/site-packages\n../../runtime/workers\n'
    with io.BytesIO(pth.encode('ascii')) as f:
        _copy(f, runtime / 'python313._pth', root)
    for name in COMPONENTS:
        if not name.startswith('v3-wheel-'):
            continue
        if stop.is_set():
            raise InterruptedError('Paused')
        rel, (size, digest) = next(iter(MANIFEST[name]['files'].items()))
        archive = root / rel
        if not valid(archive, size, digest):
            raise ValueError('Invalid V3 wheel ' + name)
        progress(name)
        _extract_wheel(archive, libs, root, stop)
    rel, (size, digest) = next(iter(MANIFEST['v3-code']['files'].items()))
    archive = root / rel
    if not valid(archive, size, digest):
        raise ValueError('Invalid V3 source archive')
    progress('Direct3D-V3 runtime')
    with zipfile.ZipFile(archive) as z:
        for entry in z.infolist():
            if stop.is_set():
                raise InterruptedError('Paused')
            if entry.is_dir() or not entry.filename.startswith(PREFIX + '/'):
                continue
            path = entry.filename[len(PREFIX) + 1:]
            if not (path.startswith('direct3d/') or path.startswith('third_party/voxelization/') or path.startswith('third_party/fill_holes/') or path in ('LICENSE', 'README.md')):
                continue
            if '..' in Path(path).parts or path.startswith(('/', '\\')):
                raise ValueError('Unsafe V3 source path')
            with z.open(entry) as f:
                _copy(f, code / path, root)
        for wheel, (size, digest) in NATIVE.items():
            raw = z.read(PREFIX + '/wheels/windows/' + wheel)
            if len(raw) != size or hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError('Invalid V3 native extension ' + wheel)
            _extract_wheel(io.BytesIO(raw), libs, root, stop)
    if stop.is_set():
        raise InterruptedError('Paused')
    probe = ('import torch, torchvision, transformers, huggingface_hub, tokenizers; '
             'from transformers import DINOv3ViTModel; import cudavoxelize, fillhole_cpp; '
             'import sys, v3_attention; sys.modules["flash_attn"]=v3_attention; '
             'from direct3d.pipeline import Direct3DV3Pipeline, TEXTURE, prepare_texture_image, sample_albedo; '
             'from direct3d.models import sparse_atten; from direct3d.texture import surface; '
             "assert torch.__version__ == '2.11.0+cu128' and torch.cuda.is_available(); "
             "assert transformers.__version__ == '4.57.6'")
    subprocess.run([runtime / 'python.exe', '-c', probe], check=True, timeout=120,
                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    with io.BytesIO(json.dumps({'code': CODE_REV, 'torch': '2.11.0+cu128'}).encode('utf8')) as f:
        _copy(f, marker, root)
