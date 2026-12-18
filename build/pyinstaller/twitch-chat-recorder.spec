# PyInstaller build for the GUI application.
from pathlib import Path
from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).resolve().parents[1]
datas = []
binaries = []
hiddenimports = [
    "gui", "gui.app", "core", "core.service", "core.runner",
    "twitchio", "twitchio.ext", "asqlite", "aiohttp",
    "PySide6.QtNetwork", "certifi",
]
for package in ("PySide6", "shiboken6", "twitchio", "asqlite", "aiohttp", "certifi"):
    try:
        d, b, h = collect_all(package)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception:
        pass

icon = ROOT / "build/icons/twitch-chat-recorder.ico"
if not icon.exists():
    icon = None

a = Analysis(
    [str(ROOT / "gui.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="twitch-chat-recorder",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(icon) if icon else None,
)
