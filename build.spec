# -*- mode: python ; coding: utf-8 -*-
"""Сборка Kodik Image Studio для Windows в режиме one-folder."""

from pathlib import Path

ROOT = Path(SPECPATH).resolve()

# PyInstaller применяет Qt hooks к этим импортам и собирает связанные DLL и
# плагины. QtMultimedia — бинарный модуль, а не пакет для collect_all().

# В репозитории пока нет ресурсов Qt или иконки. Если добавить assets/icon.ico,
# spec подключит его автоматически.
icon_path = ROOT / "assets" / "icon.ico"
icon = str(icon_path) if icon_path.is_file() else None

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[],
    hiddenimports=sorted(
        {
            "PySide6.QtMultimedia",
            "PySide6.QtMultimediaWidgets",
            "PySide6.QtNetwork",
            "sqlite3",
            "_sqlite3",
        }
    ),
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
    name="KodikImageStudio",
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
    icon=icon,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="KodikImageStudio",
)
