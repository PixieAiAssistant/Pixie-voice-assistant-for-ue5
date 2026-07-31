# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for Pixie AI Agent
# Используется --onedir режим (см. build.ps1 / build.yml)
from PyInstaller.utils.hooks import collect_all
import os
import sys

datas = [('presets.py', '.')]
binaries = []

# Явный поиск portaudio DLL и добавление в binaries.
# PyInstaller не всегда корректно подхватывает portaudio_x64.dll/portaudio_x86.dll,
# загружаемые через ctypes.cdll внутри pyaudio. Ищем в site-packages.
def _find_portaudio_binaries():
    """Ищет portaudio DLL в site-packages и возвращает список (src, dst) для binaries."""
    found = []
    site_packages = []
    for p in sys.path:
        if 'site-packages' in p.lower() or 'dist-packages' in p.lower():
            site_packages.append(p)
    for sp in site_packages:
        for root, dirs, files in os.walk(sp):
            for f in files:
                if f.lower().startswith('portaudio') and f.lower().endswith('.dll'):
                    src = os.path.join(root, f)
                    found.append((src, '.'))
    return found

_portaudio_bins = _find_portaudio_binaries()
if _portaudio_bins:
    print(f"[Pixie.spec] Найдены portaudio DLL: {[b[0] for b in _portaudio_bins]}")
    binaries += _portaudio_bins
else:
    print("[Pixie.spec] portaudio DLL не найдены в site-packages — билд может работать некорректно с SteelSeries Sonar")
hiddenimports = [
    'customtkinter', 'onboarding', 'app_shell', 'ui_theme', 'presets',
    'config_loader', 'licensing', 'ue_tools', 'ue_bridge', 'ue58_core',
    'ue_script_library', 'remote_execution', 'pyaudio', '_portaudio',
    'mss', 'pyperclip', 'PIL', 'PIL._imagingtk', 'pypdf', 'cryptography',
    'google.genai', 'winreg',
    'control_panel',
]

# Collect all submodules from large packages
tmp_ret = collect_all('google.genai')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('customtkinter')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('cryptography')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('PIL')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('pyaudio')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Pixie',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Pixie',
)