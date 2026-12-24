"""Пути к ресурсам и данным программы, в том числе в собранном .exe (PyInstaller)."""
from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_root() -> Path:
    """Корень ресурсов только для чтения (в .exe — распакованный _MEIPASS)."""
    if is_frozen():
        base = getattr(sys, "_MEIPASS", None)
        if base:
            return Path(base)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def app_root() -> Path:
    """Папка рядом с .exe (или с проектом) — сюда пишутся backups и журналы."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def assets_dir() -> Path:
    return resource_root() / "helium_migrator" / "assets"


def extension_source_dir() -> Path:
    return resource_root() / "helium_extension"
