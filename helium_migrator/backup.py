"""Резервное копирование файлов профиля Helium перед изменениями."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

PROFILE_FILES = [
    "Bookmarks",
    "Bookmarks.bak",
    "Secure Preferences",
    "Preferences",
    "Login Data",
    "Login Data For Account",
    "History",
    "Web Data",
]

SIDECARS = ("-journal", "-wal", "-shm")


def create_backup(
    backup_root: Path,
    helium_ud: Path,
    helium_profile_dir: Path,
    info: dict | None = None,
) -> Path:
    """Copies Helium profile files into a timestamped folder. Returns folder path."""
    backup_root = Path(backup_root)
    backup_root.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"{stamp}_Helium_{helium_profile_dir.name}"
    dest = backup_root / name
    i = 2
    while dest.exists():
        dest = backup_root / f"{name}_{i}"
        i += 1
    dest.mkdir(parents=True)

    copied: list[str] = []
    for fname in PROFILE_FILES:
        src = helium_profile_dir / fname
        for candidate in [src] + [Path(str(src) + suf) for suf in SIDECARS]:
            if candidate.exists() and candidate.is_file():
                rel = candidate.relative_to(helium_profile_dir)
                target = dest / "profile" / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(candidate, target)
                copied.append(str(rel))

    local_state = Path(helium_ud) / "Local State"
    if local_state.exists():
        (dest / "user_data").mkdir(exist_ok=True)
        shutil.copy2(local_state, dest / "user_data" / "Local State")
        copied.append("user_data/Local State")

    meta = {
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "helium_user_data": str(helium_ud),
        "helium_profile": str(helium_profile_dir),
        "files": copied,
    }
    if info:
        meta["run"] = info
    (dest / "backup_info.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return dest
