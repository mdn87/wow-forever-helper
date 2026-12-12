# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir build spec for WoW Companion (Windows).

Builds a windowless (`console=False`) per-user folder bundle containing the companion UI,
read-only WoW addons, assets, skills, and native Windows Graphics Capture bindings.
Optional heavy local-Whisper voice dependencies (`faster-whisper`, `sounddevice`) are
excluded from the base tester bundle to keep download size compact.
"""

from importlib import metadata
from pathlib import Path
import tomllib
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules, copy_metadata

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

# The frozen app reads its own version from this package metadata (wow_helper.feedback.app_version),
# and the in-app updater compares that version with the latest release. Stale metadata would make
# the app offer the release it already runs, so the build stops unless it matches pyproject.toml.
PROJECT_VERSION = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
if metadata.version("wow-forever-helper") != PROJECT_VERSION:
    raise SystemExit("The installed wow-forever-helper metadata does not match pyproject.toml. "
                     "Reinstall the package (pip install -e .) and build again.")
datas += copy_metadata("wow-forever-helper")

for _cap_pkg in ("windows_capture", "cv2", "numpy"):
    try:
        _pkg_datas, _pkg_binaries, _pkg_hidden = collect_all(
            _cap_pkg,
            filter_submodules=lambda name: "tests" not in name.split(".") and not name.endswith("_tests"),
            exclude_datas=["**/tests/**", "**/*_tests.*"],
        )
    except Exception as _err:
        raise SystemExit(
            f"Required capture dependency '{_cap_pkg}' could not be collected for the Windows bundle: {_err}"
        ) from _err
    datas += _pkg_datas
    binaries += _pkg_binaries
    hiddenimports += _pkg_hidden

excludes = [
    "pytest",
    "_pytest",
    "faster_whisper",
    "ctranslate2",
    "sounddevice",
    "lupa",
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

# Pip's installation provenance can contain an absolute path to the build checkout.
a.datas = [item for item in a.datas if Path(item[0]).name != "direct_url.json"]
def runtime_file(item):
    path = Path(item[0])
    return not ("numpy" in path.parts and path.name.split(".")[0].endswith("_tests"))

a.binaries = list(filter(runtime_file, a.binaries))
a.datas = list(filter(runtime_file, a.datas))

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
