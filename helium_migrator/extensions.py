"""Расширения Chrome (магазинные и локальные/распакованные) → Helium."""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import prefs_mac, winutil
from .profiles import BrowserProfile


class ExtensionError(Exception):
    pass


def win_epoch_us() -> str:
    return str(int((time.time() + 11644473600) * 1_000_000))


def _hex_to_id(h: str) -> str:
    return "".join(chr(ord("a") + int(c, 16)) for c in h)


def id_from_key(b64key: str) -> str:
    s = b64key.strip()
    pad = (-len(s)) % 4
    der = base64.b64decode(s + "=" * pad)
    return _hex_to_id(hashlib.sha256(der).hexdigest()[:32])


def _normalize_drive(path_str: str) -> str:
    if len(path_str) >= 2 and path_str[1] == ":" and path_str[0].islower():
        return path_str[0].upper() + path_str[1:]
    return path_str


def id_from_path(path_str: str) -> str:
    norm = _normalize_drive(path_str)
    digest = hashlib.sha256(norm.encode("utf-16-le")).hexdigest()[:32]
    return _hex_to_id(digest)


def _version_key(version: str) -> tuple:
    parts = []
    for piece in str(version or "").replace("-", ".").split("."):
        try:
            parts.append(int(piece))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def resolve_extension_name(manifest: dict, ext_dir: Path | None = None) -> str:
    name = str(manifest.get("name") or "")
    if name.startswith("__MSG_") and name.endswith("__"):
        key = name[6:-2]
        locales: list[str] = []
        for loc in (manifest.get("current_locale"), manifest.get("default_locale"), "ru", "en"):
            if loc and loc not in locales:
                locales.append(str(loc))
        if ext_dir:
            for loc in locales:
                mf = Path(ext_dir) / "_locales" / loc / "messages.json"
                if not mf.exists():
                    continue
                try:
                    data = json.loads(mf.read_text(encoding="utf-8-sig"))
                except Exception:
                    continue
                if isinstance(data, dict):
                    for k, v in data.items():
                        if k.lower() == key.lower() and isinstance(v, dict):
                            msg = v.get("message")
                            if msg:
                                return str(msg)
        return key
    return name or str(manifest.get("short_name") or "Без названия")


@dataclass
class ExtensionCandidate:
    id: str
    kind: str  # webstore | unpacked
    name: str
    version: str
    description: str
    location: int
    sources: list[str] = field(default_factory=list)
    entry_by_profile: dict[str, dict] = field(default_factory=dict)
    src_dir: Path | None = None
    folder_name: str = ""
    register_path: str = ""
    manifest_for_display: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    primary_profile: str = ""

    @property
    def kind_label(self) -> str:
        return "магазин" if self.kind == "webstore" else "локальное"

    @property
    def display(self) -> str:
        return f"{self.name} {self.version} [{self.kind_label}]"


def _find_webstore_dir(profile: BrowserProfile, ext_id: str, rel_path: str | None) -> Path | None:
    if rel_path:
        candidate = profile.path / str(rel_path).replace("\\", os.sep)
        if candidate.is_dir():
            return candidate
    ext_root = profile.path / "Extensions" / ext_id
    if ext_root.is_dir():
        dirs = [d for d in ext_root.iterdir() if d.is_dir() and (d / "manifest.json").exists()]
        if dirs:
            dirs.sort(key=lambda d: _version_key(d.name.split("_")[0]))
            return dirs[-1]
    return None


def _valid_manifest(manifest) -> bool:
    return (
        isinstance(manifest, dict)
        and bool(manifest.get("key"))
        and isinstance(manifest.get("name"), str)
        and bool(manifest.get("version"))
    )


def _valid_unpacked_manifest(manifest) -> bool:
    return (
        isinstance(manifest, dict)
        and bool(manifest.get("name"))
        and bool(manifest.get("version") or manifest.get("manifest_version"))
    )


def discover_extensions(
    source_profiles: list[BrowserProfile], helium_profile_dir: Path
) -> tuple[list[ExtensionCandidate], dict]:
    """Finds migratable extensions in selected Chrome profiles.

    Returns (candidates, info) where info has 'skipped_installed' and 'warnings'.
    """
    info: dict = {"skipped_installed": [], "warnings": []}
    target_ids: set[str] = set()
    sp_path = Path(helium_profile_dir) / "Secure Preferences"
    if sp_path.exists():
        try:
            sp = json.loads(sp_path.read_text(encoding="utf-8"))
            target_ids = set((sp.get("extensions", {}) or {}).get("settings", {}).keys())
        except Exception as exc:
            info["warnings"].append(f"Не удалось прочитать Secure Preferences Helium: {exc}")

    candidates: dict[str, ExtensionCandidate] = {}
    order: list[str] = []

    def add_candidate(cand: ExtensionCandidate) -> None:
        if cand.id in target_ids:
            if cand.display not in info["skipped_installed"]:
                info["skipped_installed"].append(cand.display)
            return
        if cand.id in candidates:
            existing = candidates[cand.id]
            for prof_name in cand.sources:
                if prof_name not in existing.sources:
                    existing.sources.append(prof_name)
            existing.entry_by_profile.update(cand.entry_by_profile)
            if cand.kind == "webstore" and _version_key(cand.version) > _version_key(existing.version):
                existing.version = cand.version
                existing.name = cand.name
                existing.description = cand.description
                existing.src_dir = cand.src_dir
                existing.folder_name = cand.folder_name
                existing.manifest_for_display = cand.manifest_for_display
                existing.primary_profile = cand.primary_profile
            return
        candidates[cand.id] = cand
        order.append(cand.id)

    for profile in source_profiles:
        sp_path = profile.path / "Secure Preferences"
        if not sp_path.exists():
            info["warnings"].append(f"{profile.dir_name}: нет Secure Preferences")
            continue
        try:
            sp = json.loads(sp_path.read_text(encoding="utf-8"))
        except Exception as exc:
            info["warnings"].append(f"{profile.dir_name}: не удалось прочитать Secure Preferences ({exc})")
            continue
        settings = (sp.get("extensions", {}) or {}).get("settings", {}) or {}
        for ext_id, entry in settings.items():
            if not isinstance(entry, dict):
                continue
            location = entry.get("location")
            if location == 1:
                manifest = entry.get("manifest")
                if not _valid_manifest(manifest):
                    info["warnings"].append(f"{profile.dir_name}: {ext_id} — нет корректного манифеста в настройках, пропуск")
                    continue
                if not isinstance(entry.get("active_permissions"), dict) and not isinstance(entry.get("granted_permissions"), dict):
                    info["warnings"].append(f"{profile.dir_name}: {ext_id} — нет данных о разрешениях, пропуск")
                    continue
                src_dir = _find_webstore_dir(profile, ext_id, entry.get("path"))
                if src_dir is None:
                    info["warnings"].append(f"{profile.dir_name}: {ext_id} — файлы расширения не найдены, пропуск")
                    continue
                name = resolve_extension_name(manifest, src_dir)
                desc = str(manifest.get("description") or "")
                if desc.startswith("__MSG_"):
                    desc = ""
                cand = ExtensionCandidate(
                    id=ext_id,
                    kind="webstore",
                    name=name,
                    version=str(manifest.get("version")),
                    description=desc[:110],
                    location=1,
                    sources=[profile.dir_name],
                    entry_by_profile={profile.dir_name: copy.deepcopy(entry)},
                    src_dir=src_dir,
                    folder_name=src_dir.name,
                    manifest_for_display=manifest,
                    primary_profile=profile.dir_name,
                )
                add_candidate(cand)
            elif location == 4:
                path_str = entry.get("path")
                if not isinstance(path_str, str) or not path_str:
                    info["warnings"].append(f"{profile.dir_name}: локальное расширение {ext_id} без пути, пропуск")
                    continue
                src_dir = Path(path_str)
                manifest_file = src_dir / "manifest.json"
                if not src_dir.is_dir() or not manifest_file.exists():
                    info["warnings"].append(f"{profile.dir_name}: локальное расширение {ext_id}: папка {path_str} недоступна, пропуск")
                    continue
                try:
                    manifest = json.loads(manifest_file.read_text(encoding="utf-8-sig"))
                except Exception as exc:
                    info["warnings"].append(f"{profile.dir_name}: локальное расширение {ext_id}: ошибка manifest.json ({exc})")
                    continue
                if not isinstance(manifest, dict):
                    info["warnings"].append(f"{profile.dir_name}: локальное расширение {ext_id}: некорректный manifest.json")
                    continue
                register_path = path_str
                if manifest.get("key"):
                    derived_id = id_from_key(str(manifest["key"]))
                else:
                    variants = [path_str, _normalize_drive(path_str)]
                    derived_id = id_from_path(variants[0])
                    for variant in variants:
                        if id_from_path(variant) == ext_id:
                            derived_id = ext_id
                            register_path = variant
                            break
                name = resolve_extension_name(manifest, src_dir)
                cand = ExtensionCandidate(
                    id=derived_id,
                    kind="unpacked",
                    name=name,
                    version=str(manifest.get("version") or "0"),
                    description=str(manifest.get("description") or "")[:110].replace("\n", " "),
                    location=4,
                    sources=[profile.dir_name],
                    entry_by_profile={profile.dir_name: copy.deepcopy(entry)},
                    src_dir=src_dir,
                    register_path=register_path,
                    manifest_for_display=manifest,
                    primary_profile=profile.dir_name,
                )
                if derived_id != ext_id:
                    cand.warnings.append(f"ID вычислен как {derived_id} (в Chrome был {ext_id})")
                add_candidate(cand)

    return [candidates[i] for i in order], info


def build_helium_entry(cand: ExtensionCandidate, source_entry: dict) -> dict:
    src = source_entry
    now = win_epoch_us()
    manifest = copy.deepcopy(cand.manifest_for_display)
    if cand.kind == "webstore" and not _valid_manifest(manifest):
        raise ExtensionError(f"Некорректный манифест расширения {cand.id}")
    if cand.kind == "unpacked" and not _valid_unpacked_manifest(manifest):
        raise ExtensionError(f"Некорректный manifest.json локального расширения {cand.id}")
    active = src.get("active_permissions")
    granted = src.get("granted_permissions")
    if not isinstance(active, dict):
        active = copy.deepcopy(granted) if isinstance(granted, dict) else {}
    if not isinstance(granted, dict):
        granted = copy.deepcopy(active)
    if cand.kind == "webstore":
        entry = {
            "account_extension_type": 0,
            "active_permissions": copy.deepcopy(active),
            "commands": copy.deepcopy(src.get("commands") or {}),
            "content_settings": copy.deepcopy(src.get("content_settings") or []),
            "creation_flags": int(src.get("creation_flags") if src.get("creation_flags") is not None else 9),
            "disable_reasons": [],
            "first_install_time": str(src.get("first_install_time") or now),
            "from_webstore": True,
            "granted_permissions": copy.deepcopy(granted),
            "incognito_content_settings": copy.deepcopy(src.get("incognito_content_settings") or []),
            "incognito_preferences": copy.deepcopy(src.get("incognito_preferences") or {}),
            "last_update_time": str(src.get("last_update_time") or now),
            "location": 1,
            "manifest": manifest,
            "path": f"{cand.id}\\{cand.folder_name}",
            "preferences": copy.deepcopy(src.get("preferences") or {}),
            "regular_only_preferences": copy.deepcopy(src.get("regular_only_preferences") or {}),
            "was_installed_by_default": False,
            "was_installed_by_oem": False,
            "was_pinned_by_default": False,
            "withholding_permissions": False,
        }
    else:
        entry = {
            "account_extension_type": 0,
            "active_permissions": copy.deepcopy(active),
            "commands": copy.deepcopy(src.get("commands") or {}),
            "content_settings": copy.deepcopy(src.get("content_settings") or []),
            "creation_flags": int(src.get("creation_flags") if src.get("creation_flags") is not None else 38),
            "disable_reasons": [],
            "first_install_time": str(src.get("first_install_time") or now),
            "from_webstore": False,
            "granted_permissions": copy.deepcopy(granted),
            "incognito_content_settings": [],
            "incognito_preferences": {},
            "last_update_time": str(src.get("last_update_time") or now),
            "location": 4,
            "newAllowFileAccess": True,
            "path": cand.register_path,
            "preferences": {},
            "regular_only_preferences": {},
            "was_installed_by_default": False,
            "was_installed_by_oem": False,
            "was_pinned_by_default": False,
            "withholding_permissions": False,
        }
    return entry


def copy_extension_files(cand: ExtensionCandidate, helium_profile_dir: Path) -> Path:
    if cand.kind != "webstore" or cand.src_dir is None:
        raise ExtensionError("Копирование файлов поддерживается только для расширений магазина")
    if not cand.src_dir.is_dir():
        raise ExtensionError(f"Исходная папка расширения не найдена: {cand.src_dir}")
    target = Path(helium_profile_dir) / "Extensions" / cand.id / cand.folder_name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(cand.src_dir, target, dirs_exist_ok=True)
    return target


_DATA_DIRS = (
    "Local Extension Settings",
    "Sync Extension Settings",
    "Managed Extension Settings",
    "Extension State",
    "Extension Rules",
    "DNR Extension Rules",
    "Extension Scripts",
)


def copy_extension_data(
    ext_id: str, source_profile_dirs: list[Path], helium_profile_dir: Path
) -> tuple[int, list[str]]:
    """Copies per-extension storage (settings, localStorage, rules, IndexedDB) if missing in target."""
    copied = 0
    errors: list[str] = []
    target_root = Path(helium_profile_dir)

    def copy_dir(src: Path, dest: Path) -> None:
        nonlocal copied
        if not src.is_dir() or dest.exists():
            return
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, dest)
            copied += 1
        except Exception as exc:
            errors.append(f"{src}: {exc}")

    for rel in _DATA_DIRS:
        for prof in source_profile_dirs:
            copy_dir(Path(prof) / rel / ext_id, target_root / rel / ext_id)
    for prof in source_profile_dirs:
        idx = Path(prof) / "IndexedDB"
        if idx.is_dir():
            prefix = f"chrome-extension_{ext_id}_"
            for entry in idx.iterdir():
                if entry.name.startswith(prefix) and entry.is_dir():
                    copy_dir(entry, target_root / "IndexedDB" / entry.name)
        storage_ext = Path(prof) / "Storage" / "ext" / ext_id
        if storage_ext.is_dir():
            copy_dir(storage_ext, target_root / "Storage" / "ext" / ext_id)
    return copied, errors


def apply_extensions_to_helium(
    helium_profile_dir: Path,
    profile_dir_name: str,
    entries: dict[str, dict],
    ctx: prefs_mac.MacContext,
    registry_base: str | None = winutil.HELIUM_REGISTRY_PATH,
) -> list[str]:
    """Registers entries in Secure Preferences with valid authenticators and writes registry MACs.

    Returns list of non-fatal registry write warnings.
    """
    if not entries:
        return []
    sp_path = Path(helium_profile_dir) / "Secure Preferences"
    if not sp_path.exists():
        raise ExtensionError("В профиле Helium нет Secure Preferences")
    sp = json.loads(sp_path.read_text(encoding="utf-8"))
    existing_settings = (sp.get("extensions", {}) or {}).get("settings", {}) or {}
    dup = [eid for eid in entries if eid in existing_settings]
    if dup:
        raise ExtensionError(f"Расширения уже установлены в Helium: {', '.join(dup)}")

    prefs_mac.apply_extension_entries(sp, entries, ctx)

    # Self-check before writing anything.
    problems = prefs_mac.validate_secure_prefs(sp, ctx, check_all=False)
    if problems:
        raise ExtensionError("Самопроверка MAC не пройдена: " + "; ".join(problems))
    macs = sp["protection"]["macs"]
    ext_macs = macs["extensions"]
    for eid, entry in entries.items():
        path = f"extensions.settings.{eid}"
        if ext_macs["settings"].get(eid) != prefs_mac.compute_legacy_hmac(ctx.device_id, path, entry):
            raise ExtensionError(f"Самопроверка HMAC не пройдена для {eid}")
        dec = ctx.decrypt_hash(ext_macs["settings_encrypted_hash"].get(eid, ""))
        if dec != prefs_mac.compute_plain_hash(ctx.device_id, path, entry):
            raise ExtensionError(f"Самопроверка encrypted_hash не пройдена для {eid}")
    if sp["protection"].get("super_mac") != prefs_mac.compute_legacy_hmac(ctx.device_id, "", macs):
        raise ExtensionError("Самопроверка super_mac не пройдена")
    filtered = prefs_mac.filter_encrypted_hashes(macs)
    if ctx.decrypt_hash(sp["protection"].get("super_encrypted_hash", "")) != prefs_mac.compute_plain_hash(ctx.device_id, "", filtered):
        raise ExtensionError("Самопроверка super_encrypted_hash не пройдена")

    prefs_mac.write_secure_prefs_atomic(helium_profile_dir, sp)

    registry_errors: list[str] = []
    if registry_base:
        registry_errors = prefs_mac.write_registry_extension_macs(
            profile_dir_name, entries, ctx.device_id, registry_base
        )
    return registry_errors
