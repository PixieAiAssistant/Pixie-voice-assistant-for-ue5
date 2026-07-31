# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for Pixie AI Agent
# Используется --onedir режим (см. build.ps1 / build.yml)
from PyInstaller.utils.hooks import collect_all

datas = [('presets.py', '.')]
binaries = []
hiddenimports = [
    'customtkinter', 'onboarding', 'app_shell', 'ui_theme', 'presets',
    'config_loader', 'licensing', 'ue_tools', 'ue_bridge', 'ue58_core',
    'ue_script_library', 'remote_execution', 'pyaudio', '_portaudio',
    'mss', 'pyperclip', 'PIL', 'PIL._imagingtk', 'pypdf', 'cryptography',
    'google.genai', 'winreg',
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