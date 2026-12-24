"""Встраивание менеджера паролей «Пароли Helium Helper» в Helium как расширения.

Расширение лежит в папке `helium_extension` рядом с программой. При установке
его файлы копируются в `User Data\\HeliumHelper\\PasswordExtension`, а в
`Secure Preferences` выбранного профиля Helium добавляется запись распакованного
расширения (location=4) с корректными MAC; внешние MAC пишутся в реестр
`HKCU\\Software\\imput\\Helium\\PreferenceMACs\\<профиль>\\extensions.settings`.
Перед записью создаётся резервная копия профиля.

ID расширения фиксирован ключом `key` в manifest.json и не зависит от пути,
поэтому обновление программы или перенос папки не меняют ID.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import backup, extensions, migrate, paths, prefs_mac, winutil

EXT_FOLDER_NAME = "HeliumHelper"
EXT_SUBDIR_NAME = "PasswordExtension"
NATIVE_HOST_NAME = "com.heliumhelper.passwords"
NATIVE_HOST_SUBDIR = "PasswordExtensionHost"
# Helium 159 ищет native messaging хосты в этих ветках реестра (проверено live).
NATIVE_HOST_REGISTRY_BASES = (
    r"Software\Google\Chrome\NativeMessagingHosts",
    r"Software\Chromium\NativeMessagingHosts",
)
_SENTINEL = object()


class ExtensionInstallError(Exception):
    """Понятная пользователю ошибка установки расширения."""


@dataclass
class ExtensionInfo:
    id: str
    version: str
    name: str
    source_dir: Path
    manifest: dict = field(repr=False)


@dataclass
class InstallStatus:
    installed: bool
    needs_update: bool
    id: str
    version: str
    installed_version: str
    installed_dir: Path
    entry_path: str = ""
    backup_dir: Path | None = None
    registry_warnings: list[str] = field(default_factory=list)
    native_host_ok: bool = False

    @property
    def vault_url(self) -> str:
        return f"chrome-extension://{self.id}/vault.html"


def source_dir() -> Path:
    return paths.extension_source_dir()


def target_dir(helium_ud: Path) -> Path:
    return Path(helium_ud) / EXT_FOLDER_NAME / EXT_SUBDIR_NAME


# ------------------------------------------------------------------ native messaging host
def native_host_dir(helium_ud: Path) -> Path:
    return Path(helium_ud) / EXT_FOLDER_NAME / NATIVE_HOST_SUBDIR


def _native_host_config_path(helium_ud: Path) -> Path:
    return native_host_dir(helium_ud) / "host_config.json"


def _native_host_launcher_path(helium_ud: Path) -> Path:
    return native_host_dir(helium_ud) / "run.cmd"


def _native_host_manifest_path(helium_ud: Path) -> Path:
    return native_host_dir(helium_ud) / "host_manifest.json"


def _host_python() -> Path:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        cand = exe.with_name("python.exe")
        if cand.is_file():
            exe = cand
    return exe


def _frozen_host_exe() -> Path | None:
    """Готовый HeliumHelperHost.exe в собранной версии (рядом с .exe или в _MEIPASS)."""
    if not paths.is_frozen():
        return None
    for base in (Path(getattr(sys, "_MEIPASS", "") or "."), Path(sys.executable).resolve().parent):
        cand = base / "HeliumHelperHost.exe"
        if cand.is_file():
            return cand
    return None


def _write_launcher(launcher: Path, config_path: Path | None = None) -> None:
    """Пишет .cmd-запускатель native host.

    В собранной версии рядом кладётся HeliumHelperHost.exe и .cmd запускает его;
    в запуске из исходников — python -m helium_migrator.native_host. Конфиг
    берётся относительно самого .cmd (`%~dp0host_config.json`), поэтому путь
    профиля (в том числе с кириллицей) не попадает в командную строку.
    Текст .cmd кодируется в OEM-кодировке консоли, как её читает cmd.exe.
    """
    frozen_host = _frozen_host_exe()
    if frozen_host is not None:
        lines = [
            "@echo off",
            '"%~dp0HeliumHelperHost.exe" --config "%~dp0host_config.json"',
            "",
        ]
    else:
        root = paths.resource_root()
        lines = [
            "@echo off",
            f'cd /d "{root}"',
            f'"{_host_python()}" -X utf8 -m helium_migrator.native_host --config "%~dp0host_config.json"',
            "",
        ]
    text = "\r\n".join(lines)
    data = None
    for enc in ("oem", "mbcs", "utf-8"):
        try:
            data = text.encode(enc, errors="replace")
            break
        except LookupError:
            continue
    if data is None:
        data = text.encode("utf-8")
    launcher.write_bytes(data)


def _native_registry_keys(reg_base: str | None) -> list[str]:
    if not reg_base:
        return []
    if reg_base.rstrip("\\") == winutil.HELIUM_REGISTRY_PATH:
        return [base + "\\" + NATIVE_HOST_NAME for base in NATIVE_HOST_REGISTRY_BASES]
    return [reg_base.rstrip("\\") + r"\NativeMessagingHosts" + "\\" + NATIVE_HOST_NAME]


def install_native_host(
    helium_ud: Path, profile_dir_name: str, extension_id: str, reg_base: str | None
) -> tuple[list[str], bool]:
    """Создаёт native messaging host и регистрирует его для расширения."""
    warnings: list[str] = []
    helium_ud = Path(helium_ud)
    host_dir = native_host_dir(helium_ud)
    try:
        host_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return [f"Не удалось создать папку native host: {exc}"], False
    config_path = _native_host_config_path(helium_ud)
    launcher = _native_host_launcher_path(helium_ud)
    manifest_path = _native_host_manifest_path(helium_ud)
    try:
        config_path.write_text(
            json.dumps(
                {
                    "profile": profile_dir_name,
                    "helium_user_data": str(helium_ud),
                    "sync_queue": str(host_dir / "pending_sync.dat"),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        frozen_host = _frozen_host_exe()
        if frozen_host is not None:
            shutil.copy2(frozen_host, host_dir / "HeliumHelperHost.exe")
        _write_launcher(launcher, config_path)
        manifest = {
            "name": NATIVE_HOST_NAME,
            "description": "Сохранение паролей Helium Helper в Login Data Helium",
            "path": str(launcher),
            "type": "stdio",
            "allowed_origins": [f"chrome-extension://{extension_id}/"],
        }
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError as exc:
        return [f"Не удалось записать файлы native host: {exc}"], False
    keys = _native_registry_keys(reg_base)
    if not keys:
        return warnings, False
    try:
        import winreg
    except ImportError:
        return ["Реестр Windows недоступен — native host не зарегистрирован."], False
    ok = True
    for key_path in keys:
        for flag in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.CreateKeyEx(
                    winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE | flag
                ) as key:
                    winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(manifest_path))
            except OSError as exc:
                ok = False
                warnings.append(f"native host: не удалось записать {key_path}: {exc}")
    return warnings, ok


def _remove_native_host_registry(reg_base: str | None, manifest_path: Path) -> None:
    keys = _native_registry_keys(reg_base)
    if not keys:
        return
    try:
        import winreg
    except ImportError:
        return
    expected = os.path.normcase(os.path.abspath(str(manifest_path)))
    for key_path in keys:
        for flag in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_QUERY_VALUE | flag
                ) as key:
                    current = str(winreg.QueryValueEx(key, "")[0])
            except OSError:
                continue
            # Чужой хост с тем же именем не трогаем.
            if os.path.normcase(os.path.abspath(current)) != expected:
                continue
            for del_flag in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER, key_path, del_flag, 0)
                except OSError:
                    pass


def load_manifest(src: Path | None = None) -> dict:
    src = Path(src) if src is not None else source_dir()
    manifest_path = src / "manifest.json"
    if not manifest_path.exists():
        raise ExtensionInstallError(f"Не найден файл расширения: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise ExtensionInstallError(f"Ошибка в manifest.json расширения: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("manifest_version") != 3:
        raise ExtensionInstallError("manifest.json расширения должен быть версии 3 (Manifest V3).")
    if not manifest.get("key") or not manifest.get("name") or not manifest.get("version"):
        raise ExtensionInstallError("В manifest.json расширения нет обязательных полей key, name или version.")
    return manifest


def extension_info(src: Path | None = None) -> ExtensionInfo:
    src = Path(src) if src is not None else source_dir()
    manifest = load_manifest(src)
    try:
        ext_id = extensions.id_from_key(str(manifest["key"]))
    except Exception as exc:
        raise ExtensionInstallError(f"Некорректный ключ расширения в manifest.json: {exc}") from exc
    return ExtensionInfo(
        id=ext_id,
        version=str(manifest["version"]),
        name=str(manifest["name"]),
        source_dir=src,
        manifest=manifest,
    )


def _permissions(manifest: dict) -> dict:
    api = sorted({str(p) for p in (manifest.get("permissions") or [])})
    content_hosts: set[str] = set()
    for cs in manifest.get("content_scripts") or []:
        if isinstance(cs, dict):
            for m in cs.get("matches") or []:
                content_hosts.add(str(m))
    host_permissions = {str(h) for h in (manifest.get("host_permissions") or [])}
    explicit = sorted(host_permissions | content_hosts)
    return {
        "api": api,
        "explicit_host": explicit,
        "manifest_permissions": [],
        "scriptable_host": sorted(content_hosts),
    }


def build_install_entry(
    path: str, manifest: dict, first_install_time: str | None = None
) -> dict:
    """Запись распакованного расширения (location=4) в формате Secure Preferences Helium 159."""
    now = extensions.win_epoch_us()
    perms = _permissions(manifest)
    return {
        "account_extension_type": 0,
        "active_permissions": copy.deepcopy(perms),
        "commands": {},
        "content_settings": [],
        "creation_flags": 38,
        "disable_reasons": [],
        "first_install_time": str(first_install_time or now),
        "from_webstore": False,
        "granted_permissions": copy.deepcopy(perms),
        "incognito_content_settings": [],
        "incognito_preferences": {},
        "last_update_time": now,
        "location": 4,
        "newAllowFileAccess": True,
        "path": path,
        "preferences": {},
        "regular_only_preferences": {},
        "was_installed_by_default": False,
        "was_installed_by_oem": False,
        "was_pinned_by_default": False,
        "withholding_permissions": False,
    }


def _resolve_registry_base(registry_base) -> str | None:
    if registry_base is _SENTINEL:
        registry_base = os.environ.get("HELIUM_MIGRATOR_REGISTRY_BASE", winutil.HELIUM_REGISTRY_PATH)
    if not registry_base:
        return None
    return str(registry_base)


def _files_match(source: Path, target: Path) -> bool:
    if not source.is_dir() or not target.is_dir():
        return False
    for src_file in source.rglob("*"):
        if not src_file.is_file():
            continue
        rel = src_file.relative_to(source)
        dst_file = target / rel
        if not dst_file.is_file():
            return False
        try:
            if src_file.stat().st_size != dst_file.stat().st_size:
                return False
            if src_file.read_bytes() != dst_file.read_bytes():
                return False
        except OSError:
            return False
    return True


def _copy_extension(source: Path, target: Path) -> None:
    tmp = target.with_name(target.name + ".tmp")
    old = target.with_name(target.name + ".old")
    for stale in (tmp, old):
        if stale.exists():
            shutil.rmtree(stale, ignore_errors=True)
    try:
        shutil.copytree(source, tmp)
        if target.exists():
            os.replace(target, old)
        os.replace(tmp, target)
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)
    except Exception as exc:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
        if old.exists() and not target.exists():
            try:
                os.replace(old, target)
            except OSError:
                pass
        raise ExtensionInstallError(f"Не удалось скопировать файлы расширения: {exc}") from exc


def _read_installed_version(profile_dir: Path, ext_id: str) -> tuple[bool, str, str]:
    """Returns (entry_exists, version, entry_path) from Secure Preferences."""
    sp_path = Path(profile_dir) / "Secure Preferences"
    if not sp_path.exists():
        return False, "", ""
    try:
        sp = json.loads(sp_path.read_text(encoding="utf-8"))
    except Exception:
        return False, "", ""
    entry = ((sp.get("extensions") or {}).get("settings") or {}).get(ext_id)
    if not isinstance(entry, dict) or entry.get("location") != 4:
        return False, "", ""
    entry_path = str(entry.get("path") or "")
    version = ""
    manifest_path = Path(entry_path) / "manifest.json" if entry_path else None
    if manifest_path is not None and manifest_path.is_file():
        try:
            version = str(json.loads(manifest_path.read_text(encoding="utf-8-sig")).get("version") or "")
        except Exception:
            version = ""
    return True, version, entry_path


def install_status(
    helium_ud: Path, profile_dir_name: str, source: Path | None = None
) -> InstallStatus:
    """Проверяет, установлено ли расширение в профиль и актуальна ли его версия."""
    info = extension_info(source)
    target = target_dir(helium_ud)
    exists, version, entry_path = _read_installed_version(
        Path(helium_ud) / profile_dir_name, info.id
    )
    installed = bool(exists and entry_path and Path(entry_path).is_dir())
    files_ok = installed and _files_match(info.source_dir, Path(entry_path))
    try:
        same_dir = bool(entry_path) and Path(entry_path).resolve() == target.resolve()
    except OSError:
        same_dir = False
    needs_update = (not installed) or (not files_ok) or version != info.version or not same_dir
    return InstallStatus(
        installed=installed,
        needs_update=needs_update,
        id=info.id,
        version=info.version,
        installed_version=version,
        installed_dir=target,
        entry_path=entry_path,
    )


def _self_check(sp: dict, ext_id: str, entry: dict, ctx: prefs_mac.MacContext) -> None:
    prot = sp.get("protection") or {}
    macs = prot.get("macs") or {}
    ext_macs = (macs.get("extensions") or {})
    path = f"extensions.settings.{ext_id}"
    if (ext_macs.get("settings") or {}).get(ext_id) != prefs_mac.compute_legacy_hmac(
        ctx.device_id, path, entry
    ):
        raise ExtensionInstallError("Самопроверка HMAC расширения не пройдена.")
    enc = (ext_macs.get("settings_encrypted_hash") or {}).get(ext_id, "")
    if ctx.decrypt_hash(enc) != prefs_mac.compute_plain_hash(ctx.device_id, path, entry):
        raise ExtensionInstallError("Самопроверка encrypted_hash расширения не пройдена.")
    if prot.get("super_mac") != prefs_mac.compute_legacy_hmac(ctx.device_id, "", macs):
        raise ExtensionInstallError("Самопроверка super_mac не пройдена.")
    filtered = prefs_mac.filter_encrypted_hashes(macs)
    if ctx.decrypt_hash(prot.get("super_encrypted_hash", "")) != prefs_mac.compute_plain_hash(
        ctx.device_id, "", filtered
    ):
        raise ExtensionInstallError("Самопроверка super_encrypted_hash не пройдена.")


def install_extension(
    helium_ud: Path,
    profile_dir_name: str,
    *,
    backup_root: Path | None = None,
    registry_base=_SENTINEL,
    source: Path | None = None,
    device_id: str | None = None,
) -> InstallStatus:
    """Устанавливает или обновляет расширение в выбранном профиле Helium.

    Helium должен быть закрыт: иначе браузер перезапишет Secure Preferences
    при выходе. Перед записью создаётся резервная копия профиля.
    """
    helium_ud = Path(helium_ud)
    info = extension_info(source)
    profile_dir = helium_ud / profile_dir_name
    sp_path = profile_dir / "Secure Preferences"
    if not sp_path.exists():
        raise ExtensionInstallError(
            f"В профиле «{profile_dir_name}» нет Secure Preferences. Запустите Helium один раз, чтобы профиль создался."
        )
    local_state = helium_ud / "Local State"
    if not local_state.exists():
        raise ExtensionInstallError("Не найден Local State Helium — ключ шифрования профиля недоступен.")

    try:
        sp = json.loads(sp_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ExtensionInstallError(f"Не удалось прочитать Secure Preferences: {exc}") from exc
    settings = sp.setdefault("extensions", {}).setdefault("settings", {})
    existing = settings.get(info.id)
    if existing is not None and not isinstance(existing, dict):
        raise ExtensionInstallError("Повреждена запись расширения в Secure Preferences.")
    if existing is not None and existing.get("location") != 4:
        raise ExtensionInstallError(
            "В профиле уже есть расширение с таким ID, но другого типа — установка остановлена."
        )

    try:
        key = winutil.os_crypt_key(local_state)
    except Exception as exc:
        raise ExtensionInstallError(f"Не удалось получить ключ шифрования Helium: {exc}") from exc
    ctx = prefs_mac.MacContext(key, device_id)

    # Резервная копия профиля до любых изменений.
    backup_dir: Path | None = None
    if backup_root is not None:
        try:
            backup_dir = backup.create_backup(
                Path(backup_root),
                helium_ud,
                profile_dir,
                {"action": "install_extension", "extension_id": info.id, "version": info.version},
            )
        except Exception as exc:
            raise ExtensionInstallError(f"Не удалось создать резервную копию профиля: {exc}") from exc

    target = target_dir(helium_ud)
    _copy_extension(info.source_dir, target)

    first_install = None
    if existing is not None:
        first_install = existing.get("first_install_time")
    entry = build_install_entry(str(target), info.manifest, first_install)
    path = f"extensions.settings.{info.id}"

    if existing is None:
        prefs_mac.apply_extension_entries(sp, {info.id: entry}, ctx)
    else:
        # Обновление существующей записи: заменяем её и пересчитываем все MAC.
        settings[info.id] = entry
        prot = sp.setdefault("protection", {})
        macs = prot.setdefault("macs", {})
        ext_macs = macs.setdefault("extensions", {})
        ext_macs.setdefault("settings", {})[info.id] = prefs_mac.compute_legacy_hmac(
            ctx.device_id, path, entry
        )
        ext_macs.setdefault("settings_encrypted_hash", {})[info.id] = ctx.encrypted_hash(
            path, entry
        )
        prot["super_mac"] = prefs_mac.compute_legacy_hmac(ctx.device_id, "", macs)
        prot["super_encrypted_hash"] = ctx.encrypted_hash(
            "", prefs_mac.filter_encrypted_hashes(macs)
        )

    _self_check(sp, info.id, entry, ctx)
    try:
        prefs_mac.write_secure_prefs_atomic(profile_dir, sp)
    except Exception as exc:
        raise ExtensionInstallError(f"Не удалось записать Secure Preferences: {exc}") from exc

    reg_base = _resolve_registry_base(registry_base)
    registry_warnings: list[str] = []
    if reg_base:
        try:
            registry_warnings = list(
                prefs_mac.write_registry_extension_macs(
                    profile_dir_name, {info.id: entry}, ctx.device_id, reg_base
                )
            )
        except Exception as exc:
            registry_warnings = [str(exc)]

    native_ok = False
    try:
        native_warnings, native_ok = install_native_host(
            helium_ud, profile_dir_name, info.id, reg_base
        )
        registry_warnings.extend(native_warnings)
    except Exception as exc:
        registry_warnings.append(f"native host: {exc}")

    return InstallStatus(
        installed=True,
        needs_update=False,
        id=info.id,
        version=info.version,
        installed_version=info.version,
        installed_dir=target,
        entry_path=str(target),
        backup_dir=backup_dir,
        registry_warnings=registry_warnings,
        native_host_ok=native_ok,
    )


def uninstall_extension(
    helium_ud: Path,
    profile_dir_name: str,
    *,
    backup_root: Path | None = None,
    registry_base=_SENTINEL,
    source: Path | None = None,
    device_id: str | None = None,
) -> bool:
    """Удаляет запись расширения из профиля и его файлы. Возвращает True, если что-то удалено."""
    helium_ud = Path(helium_ud)
    info = extension_info(source)
    profile_dir = helium_ud / profile_dir_name
    sp_path = profile_dir / "Secure Preferences"
    if not sp_path.exists():
        return False
    try:
        sp = json.loads(sp_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ExtensionInstallError(f"Не удалось прочитать Secure Preferences: {exc}") from exc
    settings = (sp.get("extensions") or {}).get("settings") or {}
    if info.id not in settings:
        return False
    try:
        key = winutil.os_crypt_key(helium_ud / "Local State")
    except Exception as exc:
        raise ExtensionInstallError(f"Не удалось получить ключ шифрования Helium: {exc}") from exc
    ctx = prefs_mac.MacContext(key, device_id)
    if backup_root is not None:
        backup.create_backup(
            Path(backup_root),
            helium_ud,
            profile_dir,
            {"action": "uninstall_extension", "extension_id": info.id},
        )
    settings.pop(info.id, None)
    prot = sp.setdefault("protection", {})
    macs = prot.setdefault("macs", {})
    ext_macs = macs.setdefault("extensions", {})
    if isinstance(ext_macs.get("settings"), dict):
        ext_macs["settings"].pop(info.id, None)
    if isinstance(ext_macs.get("settings_encrypted_hash"), dict):
        ext_macs["settings_encrypted_hash"].pop(info.id, None)
    prot["super_mac"] = prefs_mac.compute_legacy_hmac(ctx.device_id, "", macs)
    prot["super_encrypted_hash"] = ctx.encrypted_hash("", prefs_mac.filter_encrypted_hashes(macs))
    prefs_mac.write_secure_prefs_atomic(profile_dir, sp)

    reg_base = _resolve_registry_base(registry_base)
    if reg_base:
        import winreg

        key_path = prefs_mac.registry_settings_key(profile_dir_name, reg_base)
        for flag in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE | flag
                ) as k:
                    winreg.DeleteValue(k, info.id)
            except OSError:
                pass

    _remove_native_host_registry(reg_base, _native_host_manifest_path(helium_ud))
    host_dir = native_host_dir(helium_ud)
    if host_dir.exists():
        shutil.rmtree(host_dir, ignore_errors=True)

    target = target_dir(helium_ud)
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    return True


def vault_url(source: Path | None = None) -> str:
    return f"chrome-extension://{extension_info(source).id}/vault.html"


def open_vault_in_helium(profile_dir_name: str | None = None, source: Path | None = None) -> None:
    """Открывает страницу менеджера паролей внутри Helium (вкладка расширения)."""
    exe = winutil.helium_exe()
    if not exe.exists():
        raise ExtensionInstallError("Не найден chrome.exe Helium.")
    args = [str(exe)]
    if profile_dir_name:
        args.append(f"--profile-directory={profile_dir_name}")
    args.append(vault_url(source))
    creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        subprocess.Popen(
            args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=creationflags
        )
    except Exception as exc:
        raise ExtensionInstallError(f"Не удалось запустить Helium: {exc}") from exc


def default_backup_root() -> Path:
    return migrate.default_backup_root()
