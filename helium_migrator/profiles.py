"""Обнаружение профилей Chrome и Helium."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass
class BrowserProfile:
    dir_name: str
    path: Path
    display_name: str

    @property
    def label(self) -> str:
        if self.display_name and self.display_name != self.dir_name:
            return f"{self.display_name} ({self.dir_name})"
        return self.dir_name


def _info_cache(user_data_dir: Path) -> tuple[dict, str]:
    ls = user_data_dir / "Local State"
    if not ls.exists():
        return {}, ""
    try:
        data = json.loads(ls.read_text(encoding="utf-8"))
    except Exception:
        return {}, ""
    profile = data.get("profile", {}) or {}
    return profile.get("info_cache", {}) or {}, profile.get("last_used", "") or ""


def _is_profile_dir(p: Path) -> bool:
    if not p.is_dir():
        return False
    if not (p.name == "Default" or p.name.startswith("Profile ")):
        return False
    return any(
        (p / name).exists()
        for name in ("Preferences", "Secure Preferences", "Bookmarks", "Login Data", "History")
    )


def _sort_key(item: tuple[int, BrowserProfile]) -> tuple[int, int, str]:
    idx, prof = item
    name = prof.dir_name
    if name == "Default":
        return (0, 0, "")
    if name.startswith("Profile "):
        try:
            return (1, int(name.split(" ", 1)[1]), "")
        except ValueError:
            return (1, 999, name)
    return (2, idx, name)


def list_profiles(user_data_dir: Path) -> list[BrowserProfile]:
    user_data_dir = Path(user_data_dir)
    if not user_data_dir.exists():
        return []
    cache, _last = _info_cache(user_data_dir)
    profiles: list[BrowserProfile] = []
    for p in user_data_dir.iterdir():
        if not _is_profile_dir(p):
            continue
        info = cache.get(p.name, {}) or {}
        display = (info.get("name") or "").replace("\u00a0", " ").strip() or p.name
        profiles.append(BrowserProfile(p.name, p, display))
    profiles.sort(key=lambda prof: _sort_key((0, prof)))
    return profiles


def list_chrome_profiles(chrome_ud: Path) -> list[BrowserProfile]:
    return list_profiles(chrome_ud)


def list_helium_profiles(helium_ud: Path) -> list[BrowserProfile]:
    return list_profiles(helium_ud)


def last_used_profile_name(user_data_dir: Path) -> str:
    _cache, last = _info_cache(Path(user_data_dir))
    return last
