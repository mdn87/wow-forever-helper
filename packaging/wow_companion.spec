# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir build spec for WoW Companion (Windows).

Builds a windowless (`console=False`) per-user folder bundle containing the companion UI,
read-only WoW addons, assets, skills, and native Windows Graphics Capture bindings.
Optional heavy local-Whisper voice dependencies (`faster-whisper`, `sounddevice`) are
excluded from the base tester bundle to keep download size compact.
"""

from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

SPEC_DIR = Path(SPECPATH).resolve()
REPO_ROOT = SPEC_DIR.parent

datas = [
    (str(REPO_ROOT / "wow_helper" / "assets"), "wow_helper/assets"),
    (str(REPO_ROOT / "wow_helper" / "skills"), "wow_helper/skills"),
    (str(REPO_ROOT / "wow_addon"), "wow_addon"),
]

ps1_script = REPO_ROOT / "wow_helper" / "voice_transcribe.ps1"
if ps1_script.is_file():
    datas.append((str(ps1_script), "wow_helper"))

binaries = []
hiddenimports = [
    *collect_submodules("wow_helper"),
    "PIL",
    "PIL.Image",
    "PIL.ImageDraw",
    "PIL.ImageTk",
    "websocket",
    "tkinter",
    "tkinter.ttk",
    "tkinter.filedialog",
    "tkinter.font",
    "tkinter.messagebox",
]

datas += collect_data_files("tzdata")

try:
    wc_datas, wc_binaries, wc_hidden = collect_all("windows_capture")
    datas += wc_datas
    binaries += wc_binaries
    hiddenimports += wc_hidden
except Exception:
    pass

excludes = [
    "pytest",
    "_pytest",
    "faster_whisper",
    "ctranslate2",
    "sounddevice",
    "lupa",
    "numpy",
    "scipy",
    "torch",
    "matplotlib",
    "IPython",
    "jupyter",
]

a = Analysis(
    [str(SPEC_DIR / "launcher.py")],
    pathex=[str(REPO_ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="WoWCompanion",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="WoWCompanion",
)
