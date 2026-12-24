"""Тесты расширения «Пароли Helium Helper» и его встраивания в Helium.

Запуск:
    python -X utf8 tests\\test_extension.py

Проверяются:
- состав и корректность manifest.json и файлов расширения (MV3, ID из ключа);
- простая всплывающая панель (статус + «Открыть менеджер», без списка паролей,
  собственного автозаполнения и импорта);
- установка/обновление/удаление расширения на временном профиле Helium
  с проверкой Secure Preferences, HMAC/encrypted_hash, super-MAC и реестра;
- native messaging host и кнопки управления расширением в окне «Helium Helper — Пароли».

Реальный профиль Helium не изменяется; реестр пишется только в тестовую ветку
HKCU\\Software\\HeliumMigratorTest и очищается после теста.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest
import winreg
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

from test_migration import TEST_REG_BASE, _delete_reg_tree  # noqa: E402

from helium_migrator import (  # noqa: E402
    extension_install as extinst,
    extensions,
    prefs_mac,
    profiles,
    vault,
    winutil,
)

TEST_DEVICE_ID = "S-1-5-21-TEST-EXTENSION-DEVICE"
DUMMY_EXT_ID = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
NATIVE_HOST_NAME = "com.heliumhelper.passwords"


def _reg_key_path(profile_name: str = "Default") -> str:
    return prefs_mac.registry_settings_key(profile_name, TEST_REG_BASE)


def _native_host_reg_key() -> str:
    return TEST_REG_BASE + r"\NativeMessagingHosts" + "\\" + NATIVE_HOST_NAME


def _read_reg_value_at(key_path: str, name: str, flag: int) -> str:
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | flag
    ) as key:
        return str(winreg.QueryValueEx(key, name)[0])


def _read_reg_value(profile_name: str, name: str, flag: int) -> str:
    return _read_reg_value_at(_reg_key_path(profile_name), name, flag)


def _write_synthetic_secure_prefs(profile_dir: Path, key: bytes, device_id: str) -> dict:
    """Создаёт Secure Preferences с одним фиктивным расширением и валидными MAC."""
    sp: dict = {
        "extensions": {"settings": {}},
        "protection": {"macs": {}},
        "browser": {"keep": True},
    }
    dummy = {
        "location": 1,
        "path": "Extensions/dummy/1.0",
        "manifest": {"name": "Dummy", "version": "1.0"},
        "active_permissions": {"api": [], "explicit_host": []},
        "first_install_time": "1",
        "last_update_time": "1",
        "from_webstore": True,
    }
    ctx = prefs_mac.MacContext(key, device_id)
    prefs_mac.apply_extension_entries(sp, {DUMMY_EXT_ID: dummy}, ctx)
    profile_dir.mkdir(parents=True, exist_ok=True)
    prefs_mac.write_secure_prefs_atomic(profile_dir, sp)
    return sp


def _copy_local_state_and_login(src_ud: Path, dst_ud: Path) -> None:
    """Копирует Local State и пустую Login Data из реального профиля Helium во временный."""
    dst_ud.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_ud / "Local State", dst_ud / "Local State")
    src_prof = src_ud / "Default"
    dst_prof = dst_ud / "Default"
    dst_prof.mkdir(parents=True, exist_ok=True)
    src_db = src_prof / "Login Data"
    if not src_db.exists():
        return
    for candidate in [src_db] + [Path(str(src_db) + s) for s in ("-journal", "-wal", "-shm")]:
        if candidate.exists() and candidate.is_file():
            shutil.copy2(candidate, dst_prof / candidate.name)
    con = sqlite3.connect(str(dst_prof / "Login Data"))
    try:
        con.execute("DELETE FROM logins")
        con.commit()
    finally:
        con.close()
    for side in ("-wal", "-shm", "-journal"):
        side_path = dst_prof / f"Login Data{side}"
        if side_path.exists():
            side_path.unlink()


class ExtensionSourceTest(unittest.TestCase):
    def test_manifest_and_assets(self) -> None:
        info = extinst.extension_info()
        manifest = info.manifest
        self.assertEqual(manifest["manifest_version"], 3)
        self.assertEqual(manifest["name"], "Пароли Helium Helper")
        self.assertEqual(len(info.id), 32)
        self.assertTrue(all(ch in "abcdefghijklmnop" for ch in info.id))
        self.assertEqual(info.id, extensions.id_from_key(manifest["key"]))
        self.assertTrue(str(manifest.get("description") or ""))

        src = info.source_dir
        sw = manifest["background"]["service_worker"]
        self.assertTrue((src / sw).is_file(), sw)
        self.assertEqual(manifest["action"]["default_popup"], "popup.html")
        popup = manifest["action"]["default_popup"]
        self.assertTrue((src / popup).is_file())

        for size, rel in manifest["icons"].items():
            self.assertTrue((src / rel).is_file(), f"icons[{size}] = {rel}")
            self.assertGreater((src / rel).stat().st_size, 100)
        for size, rel in manifest["action"]["default_icon"].items():
            self.assertTrue((src / rel).is_file(), f"default_icon[{size}] = {rel}")

        self.assertEqual(
            sorted(manifest["permissions"]), ["clipboardWrite", "nativeMessaging", "storage"]
        )
        self.assertEqual(sorted(manifest["host_permissions"]), ["http://*/*", "https://*/*"])
        self.assertTrue(manifest.get("key"))

        scripts = manifest.get("content_scripts") or []
        self.assertEqual(len(scripts), 1)
        self.assertEqual(sorted(scripts[0]["matches"]), ["http://*/*", "https://*/*"])
        self.assertEqual(scripts[0]["js"], ["content.js"])
        for name in ("content.js", "popup.js", "popup.css", "vault.html", "vault.js", "vault.css"):
            self.assertTrue((src / name).is_file(), name)

        # Запрос «Сохранить пароль?» и его обработчики должны оставаться в сборке.
        bg_text = (src / "background.js").read_text(encoding="utf-8")
        content_text = (src / "content.js").read_text(encoding="utf-8")
        for handler in (
            "'bh:login-submitted'",
            "'bh:pending-offer'",
            "'bh:save-from-page'",
            "'bh:dismiss-save'",
            "'bh:open-vault'",
        ):
            self.assertIn(handler, bg_text)
        self.assertIn("function originOf(", bg_text)
        self.assertIn("pending.origin", bg_text)
        self.assertIn("mode: 'closed'", content_text)
        self.assertNotIn("mode: 'open'", content_text)
        # Собственное выпадающее автозаполнение убрано: должна работать классика
        # Chrome, а расширение только сохраняет пароли в Login Data и спрашивает
        # «Сохранить пароль?» в оформлении Helium.
        self.assertNotIn("bh-pw-suggest", content_text)
        self.assertNotIn("bh:matches", content_text)
        self.assertNotIn("bh:matches", bg_text)
        for handler in ("bh:list", "bh:save", "bh:delete"):
            self.assertIn(handler, bg_text)
        # Собственной панели автозаполнения и импорта в расширении нет:
        # popup показывает только статус и кнопку «Открыть менеджер».
        popup_html = (src / "popup.html").read_text(encoding="utf-8")
        popup_js = (src / "popup.js").read_text(encoding="utf-8")
        vault_html = (src / "vault.html").read_text(encoding="utf-8")
        vault_js = (src / "vault.js").read_text(encoding="utf-8")
        for text in ("Открыть менеджер", "openVaultBtn", "countText"):
            self.assertIn(text, popup_html)
        for forbidden in ("bh:fill", "bh:fill-tab", "bh:fill-creds", "bh:import", "fillEntry"):
            self.assertNotIn(forbidden, popup_js)
            self.assertNotIn(forbidden, bg_text)
            self.assertNotIn(forbidden, content_text)
        for forbidden in ("fillEntry", "copyValue", "renderList", "search", "bh:list"):
            self.assertNotIn(forbidden, popup_html)
            self.assertNotIn(forbidden, popup_js)
        for forbidden in ("importBtn", "importFile", "Импорт файла", "importHint"):
            self.assertNotIn(forbidden, vault_html)
            self.assertNotIn(forbidden, vault_js)
        self.assertNotIn("bh:import", vault_js)
        self.assertNotIn("handleImport", bg_text)
        self.assertNotIn("handleFill", bg_text)
        for text in (
            "Сохранить пароль?",
            "Обновить пароль?",
            "Никогда",
            "Helium Helper",
            "bh:save-from-page",
            "bh-pw-save-host",
        ):
            self.assertIn(text, content_text)
        self.assertNotIn("Сохранить пароль в Helium Helper?", content_text)
        self.assertNotIn("Обновить пароль в Helium Helper?", content_text)
        # Синхронизация с Login Data Helium через native messaging host.
        self.assertIn("com.heliumhelper.passwords", bg_text)
        self.assertIn("sendNativeMessage", bg_text)
        self.assertIn("action: 'save'", bg_text)
        self.assertIn("action: 'remove'", bg_text)
        self.assertIn("action: 'check'", bg_text)
        self.assertTrue((ROOT / "helium_migrator" / "native_host.py").is_file())

    def test_js_syntax(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js не установлен — проверка синтаксиса JS пропущена")
        src = extinst.source_dir()
        for name in ("background.js", "content.js", "popup.js", "vault.js"):
            proc = subprocess.run(
                [node, "--check", str(src / name)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, f"{name}: {proc.stderr or proc.stdout}")


class ExtensionInstallTest(unittest.TestCase):
    def setUp(self) -> None:
        src_ud = winutil.helium_user_data()
        if not (src_ud / "Local State").exists():
            self.skipTest("Helium не найден")
        self.tmp = Path(tempfile.mkdtemp(prefix="hm_extinst_"))
        self.helium_ud = self.tmp / "User Data"
        self.profile_dir = self.helium_ud / "Default"
        self.profile_dir.mkdir(parents=True)
        shutil.copy2(src_ud / "Local State", self.helium_ud / "Local State")
        self.key = winutil.os_crypt_key(self.helium_ud / "Local State")
        self.ctx = prefs_mac.MacContext(self.key, TEST_DEVICE_ID)
        _write_synthetic_secure_prefs(self.profile_dir, self.key, TEST_DEVICE_ID)
        self.backup_root = self.tmp / "backups"
        self.info = extinst.extension_info()
        _delete_reg_tree(winreg.HKEY_CURRENT_USER, TEST_REG_BASE)

    def tearDown(self) -> None:
        _delete_reg_tree(winreg.HKEY_CURRENT_USER, TEST_REG_BASE)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _read_sp(self) -> dict:
        return json.loads((self.profile_dir / "Secure Preferences").read_text(encoding="utf-8"))

    def _assert_files_match(self) -> None:
        target = extinst.target_dir(self.helium_ud)
        self.assertTrue(target.is_dir())
        for src_file in self.info.source_dir.rglob("*"):
            if src_file.is_file():
                rel = src_file.relative_to(self.info.source_dir)
                dst = target / rel
                self.assertTrue(dst.is_file(), f"нет файла {rel}")
                self.assertEqual(dst.read_bytes(), src_file.read_bytes(), f"файл отличается: {rel}")

    def test_install_update_uninstall(self) -> None:
        # До установки.
        st0 = extinst.install_status(self.helium_ud, "Default")
        self.assertFalse(st0.installed)
        self.assertTrue(st0.needs_update)
        self.assertEqual(st0.id, self.info.id)
        self.assertEqual(st0.version, self.info.version)
        self.assertEqual(st0.entry_path, "")
        self.assertEqual(st0.vault_url, f"chrome-extension://{self.info.id}/vault.html")

        # Установка.
        st = extinst.install_extension(
            self.helium_ud, "Default", backup_root=self.backup_root,
            registry_base=TEST_REG_BASE, device_id=TEST_DEVICE_ID,
        )
        self.assertTrue(st.installed)
        self.assertFalse(st.needs_update)
        self.assertEqual(st.version, self.info.version)
        self.assertEqual(st.registry_warnings, [])
        self.assertIsNotNone(st.backup_dir)
        self.assertTrue((st.backup_dir / "profile" / "Secure Preferences").is_file())
        meta = json.loads((st.backup_dir / "backup_info.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["run"]["action"], "install_extension")
        self.assertEqual(meta["run"]["extension_id"], self.info.id)
        self._assert_files_match()

        # Native messaging host для записи в Login Data профиля Helium.
        self.assertTrue(st.native_host_ok)
        host_dir = extinst.native_host_dir(self.helium_ud)
        host_manifest = host_dir / "host_manifest.json"
        self.assertTrue((host_dir / "run.cmd").is_file())
        self.assertTrue((host_dir / "host_config.json").is_file())
        self.assertTrue(host_manifest.is_file())
        host_meta = json.loads(host_manifest.read_text(encoding="utf-8"))
        self.assertEqual(host_meta["name"], NATIVE_HOST_NAME)
        self.assertEqual(host_meta["type"], "stdio")
        self.assertEqual(host_meta["path"], str(host_dir / "run.cmd"))
        self.assertEqual(
            host_meta["allowed_origins"], [f"chrome-extension://{self.info.id}/"]
        )
        cfg = json.loads((host_dir / "host_config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["profile"], "Default")
        self.assertEqual(Path(cfg["helium_user_data"]), self.helium_ud)
        self.assertEqual(Path(cfg["sync_queue"]), host_dir / "pending_sync.dat")
        launcher_text = (host_dir / "run.cmd").read_bytes().decode("ascii", errors="ignore")
        self.assertIn("helium_migrator.native_host", launcher_text)
        self.assertIn("%~dp0host_config.json", launcher_text)
        for flag in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            self.assertEqual(
                _read_reg_value_at(_native_host_reg_key(), "", flag), str(host_manifest)
            )

        sp = self._read_sp()
        entry = sp["extensions"]["settings"][self.info.id]
        target = extinst.target_dir(self.helium_ud)
        self.assertEqual(entry["location"], 4)
        self.assertEqual(entry["path"], str(target))
        self.assertEqual(entry["creation_flags"], 38)
        self.assertFalse(entry["from_webstore"])
        self.assertTrue(entry["newAllowFileAccess"])
        self.assertNotIn("manifest", entry)
        self.assertEqual(
            entry["active_permissions"],
            {
                "api": ["clipboardWrite", "nativeMessaging", "storage"],
                "explicit_host": ["http://*/*", "https://*/*"],
                "manifest_permissions": [],
                "scriptable_host": ["http://*/*", "https://*/*"],
            },
        )
        self.assertEqual(entry["granted_permissions"], entry["active_permissions"])
        self.assertIn(DUMMY_EXT_ID, sp["extensions"]["settings"])
        self.assertEqual(prefs_mac.validate_secure_prefs(sp, self.ctx, check_all=True), [])
        first_install = entry["first_install_time"]
        legacy_mac = prefs_mac.compute_legacy_hmac(
            TEST_DEVICE_ID, f"extensions.settings.{self.info.id}", entry
        )
        registry_mac = prefs_mac.compute_registry_hmac(
            TEST_DEVICE_ID, f"extensions.settings.{self.info.id}", entry
        )
        self.assertEqual(sp["protection"]["macs"]["extensions"]["settings"][self.info.id], legacy_mac)
        for flag in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            self.assertEqual(_read_reg_value("Default", self.info.id, flag), registry_mac)

        st1 = extinst.install_status(self.helium_ud, "Default")
        self.assertTrue(st1.installed)
        self.assertFalse(st1.needs_update)
        self.assertEqual(st1.installed_version, self.info.version)
        self.assertEqual(st1.entry_path, str(target))

        # Повторная установка = обновление существующей записи.
        st_upd = extinst.install_extension(
            self.helium_ud, "Default", backup_root=self.backup_root,
            registry_base=TEST_REG_BASE, device_id=TEST_DEVICE_ID,
        )
        self.assertTrue(st_upd.installed)
        self.assertTrue(st_upd.native_host_ok)
        self.assertEqual(st_upd.registry_warnings, [])
        self.assertNotEqual(st_upd.backup_dir, st.backup_dir)
        sp2 = self._read_sp()
        entry2 = sp2["extensions"]["settings"][self.info.id]
        self.assertEqual(entry2["first_install_time"], first_install)
        self.assertEqual(prefs_mac.validate_secure_prefs(sp2, self.ctx, check_all=True), [])
        new_registry_mac = prefs_mac.compute_registry_hmac(
            TEST_DEVICE_ID, f"extensions.settings.{self.info.id}", entry2
        )
        self.assertEqual(
            _read_reg_value("Default", self.info.id, winreg.KEY_WOW64_64KEY), new_registry_mac
        )

        # Старая версия/изменённые файлы — видно обновление, а не «файлы не найдены».
        installed_manifest = target / "manifest.json"
        mf = json.loads(installed_manifest.read_text(encoding="utf-8"))
        mf["version"] = "0.0.1"
        installed_manifest.write_text(json.dumps(mf, ensure_ascii=False), encoding="utf-8")
        st_old = extinst.install_status(self.helium_ud, "Default")
        self.assertTrue(st_old.installed)
        self.assertTrue(st_old.needs_update)
        self.assertEqual(st_old.installed_version, "0.0.1")
        extinst.install_extension(
            self.helium_ud, "Default", backup_root=self.backup_root,
            registry_base=TEST_REG_BASE, device_id=TEST_DEVICE_ID,
        )
        self._assert_files_match()
        st_fixed = extinst.install_status(self.helium_ud, "Default")
        self.assertTrue(st_fixed.installed)
        self.assertFalse(st_fixed.needs_update)
        self.assertEqual(st_fixed.installed_version, self.info.version)

        # Пропавшие файлы при наличии записи — установка восстанавливает их.
        shutil.rmtree(target)
        st_missing = extinst.install_status(self.helium_ud, "Default")
        self.assertFalse(st_missing.installed)
        self.assertTrue(st_missing.needs_update)
        self.assertEqual(st_missing.entry_path, str(target))
        extinst.install_extension(
            self.helium_ud, "Default", backup_root=self.backup_root,
            registry_base=TEST_REG_BASE, device_id=TEST_DEVICE_ID,
        )
        self._assert_files_match()
        self.assertTrue(extinst.install_status(self.helium_ud, "Default").installed)

        # Удаление: запись, MAC-карты, реестр и файлы; фиктивное расширение остаётся.
        sp_before_uninstall = self._read_sp()
        dummy_before = sp_before_uninstall["extensions"]["settings"][DUMMY_EXT_ID]
        removed = extinst.uninstall_extension(
            self.helium_ud, "Default", backup_root=self.backup_root,
            registry_base=TEST_REG_BASE, device_id=TEST_DEVICE_ID,
        )
        self.assertTrue(removed)
        self.assertFalse(target.exists())
        sp_after = self._read_sp()
        self.assertNotIn(self.info.id, sp_after["extensions"]["settings"])
        self.assertEqual(sp_after["extensions"]["settings"][DUMMY_EXT_ID], dummy_before)
        ext_macs = sp_after["protection"]["macs"]["extensions"]
        self.assertNotIn(self.info.id, ext_macs["settings"])
        self.assertNotIn(self.info.id, ext_macs["settings_encrypted_hash"])
        self.assertIn(DUMMY_EXT_ID, ext_macs["settings"])
        self.assertEqual(prefs_mac.validate_secure_prefs(sp_after, self.ctx, check_all=True), [])
        for flag in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            with self.assertRaises(FileNotFoundError):
                _read_reg_value("Default", self.info.id, flag)
            with self.assertRaises(FileNotFoundError):
                _read_reg_value_at(_native_host_reg_key(), "", flag)
        self.assertFalse(host_dir.exists())
        self.assertFalse(extinst.uninstall_extension(self.helium_ud, "Default", registry_base=TEST_REG_BASE))
        uninstall_backups = [
            p for p in self.backup_root.iterdir()
            if json.loads((p / "backup_info.json").read_text(encoding="utf-8"))["run"]["action"]
            == "uninstall_extension"
        ]
        self.assertEqual(len(uninstall_backups), 1)

    def test_install_refuses_foreign_entry(self) -> None:
        sp = self._read_sp()
        foreign = {
            "location": 1,
            "path": "Extensions/somewhere",
            "manifest": {"name": "Other", "version": "1.0"},
        }
        sp["extensions"]["settings"][self.info.id] = foreign
        prefs_mac.write_secure_prefs_atomic(self.profile_dir, sp)
        with self.assertRaises(extinst.ExtensionInstallError):
            extinst.install_extension(
                self.helium_ud, "Default", backup_root=self.backup_root,
                registry_base=TEST_REG_BASE, device_id=TEST_DEVICE_ID,
            )
        self.assertFalse(self.backup_root.exists())
        sp_after = self._read_sp()
        self.assertEqual(sp_after["extensions"]["settings"][self.info.id], foreign)
        self.assertFalse(extinst.target_dir(self.helium_ud).exists())

    def test_missing_secure_prefs(self) -> None:
        (self.profile_dir / "Secure Preferences").unlink()
        with self.assertRaises(extinst.ExtensionInstallError):
            extinst.install_extension(self.helium_ud, "Default", registry_base="")


class NativeHostTest(unittest.TestCase):
    """Native messaging host: запись паролей расширения в Login Data профиля."""

    def setUp(self) -> None:
        src_ud = winutil.helium_user_data()
        if not (src_ud / "Local State").exists() or not (src_ud / "Default" / "Login Data").exists():
            self.skipTest("Helium или Login Data не найдены")
        self.tmp = Path(tempfile.mkdtemp(prefix="hm_nathost_"))
        self.helium_ud = self.tmp / "User Data"
        _copy_local_state_and_login(src_ud, self.helium_ud)
        self.db = self.helium_ud / "Default" / "Login Data"
        self.backup_root = self.tmp / "backups"
        self._old_env = {k: os.environ.get(k) for k in ("HELIUM_MIGRATOR_BACKUP_DIR",)}
        os.environ["HELIUM_MIGRATOR_BACKUP_DIR"] = str(self.backup_root)
        self.config = {"profile": "Default", "helium_user_data": str(self.helium_ud)}
        self.key = vault.helium_key(self.helium_ud)

    def tearDown(self) -> None:
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_ping_check_save_update_remove(self) -> None:
        from helium_migrator import native_host

        ping = native_host.handle_message({"action": "ping"}, self.config)
        self.assertTrue(ping["ok"])
        self.assertEqual(ping["name"], NATIVE_HOST_NAME)
        self.assertEqual(ping["profile"], "Default")
        self.assertTrue(ping["db_exists"])

        url = "https://example.com/login"
        chk = native_host.handle_message(
            {"action": "check", "url": url, "username": "alice", "password": "OldPass!1"},
            self.config,
        )
        self.assertEqual(chk, {"ok": True, "exists": False, "action": "new"})

        saved = native_host.handle_message(
            {"action": "save", "url": url, "username": "alice", "password": "OldPass!1"},
            self.config,
        )
        self.assertEqual(saved["action"], "saved")
        self.assertEqual(saved["host"], "example.com")
        # Резервная копия Login Data создаётся до первой записи.
        backups = list(self.backup_root.iterdir())
        self.assertEqual(len(backups), 1)
        self.assertTrue((backups[0] / "profile" / "Login Data").is_file())
        entries = vault.load_entries(self.db, self.key)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].username, "alice")
        self.assertEqual(entries[0].password, "OldPass!1")
        self.assertEqual(entries[0].scheme, "v10")

        chk2 = native_host.handle_message(
            {"action": "check", "url": url, "username": "alice", "password": "OldPass!1"},
            self.config,
        )
        self.assertEqual(chk2, {"ok": True, "exists": True, "action": "exists"})
        chk3 = native_host.handle_message(
            {"action": "check", "url": url, "username": "alice", "password": "NewPass!2"},
            self.config,
        )
        self.assertEqual(chk3, {"ok": True, "exists": False, "action": "update"})

        # Тот же сайт и логин — пароль обновляется, дубликат не создаётся.
        upd = native_host.handle_message(
            {"action": "save", "url": "https://example.com/signin",
             "username": "alice", "password": "NewPass!2"},
            self.config,
        )
        self.assertEqual(upd["action"], "updated")
        entries = vault.load_entries(self.db, self.key)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].password, "NewPass!2")
        self.assertEqual(entries[0].origin_url, "https://example.com/signin")

        # Другой логин на том же сайте — отдельная запись.
        two = native_host.handle_message(
            {"action": "save", "url": url, "username": "bob", "password": "BobPass!3"},
            self.config,
        )
        self.assertEqual(two["action"], "saved")
        self.assertEqual(len(vault.load_entries(self.db, self.key)), 2)

        many = native_host.handle_message(
            {
                "action": "save-many",
                "entries": [
                    {"url": url, "username": "alice", "password": "NewPass!2"},
                    {"url": "https://shop.example.org/login", "username": "carol", "password": "CarolPass!4"},
                    {"url": "ftp://bad.example", "username": "x", "password": "y"},
                ],
            },
            self.config,
        )
        self.assertTrue(many["ok"])
        self.assertEqual(many["saved"], 1)
        self.assertEqual(many["exists"], 1)
        self.assertEqual(many["failed"], 1)
        self.assertEqual(len(vault.load_entries(self.db, self.key)), 3)

        removed = native_host.handle_message(
            {"action": "remove", "url": url, "username": "alice"}, self.config
        )
        self.assertTrue(removed["ok"])
        self.assertFalse(removed["queued"])
        self.assertEqual(removed["removed"], 1)
        remaining = {(e.username, e.password) for e in vault.load_entries(self.db, self.key)}
        self.assertEqual(remaining, {("bob", "BobPass!3"), ("carol", "CarolPass!4")})

        unknown = native_host.handle_message({"action": "nope"}, self.config)
        self.assertFalse(unknown["ok"])

    def test_locked_writes_queue_then_flush(self) -> None:
        from helium_migrator import native_host

        queue_path = self.tmp / "pending_sync.dat"
        cfg = {**self.config, "sync_queue": str(queue_path)}
        # Имитируем запущенный Helium: SQLite-файл заблокирован для других процессов.
        blocker = sqlite3.connect(str(self.db), timeout=1)
        blocker.execute("BEGIN EXCLUSIVE")
        try:
            saved = native_host.handle_message(
                {"action": "save", "url": "https://queued.example/login",
                 "username": "eve", "password": "QueuedPass!9"},
                cfg,
            )
            self.assertEqual(saved["action"], "queued")
            self.assertTrue(saved["queued"])
            self.assertEqual(saved["host"], "queued.example")
            self.assertEqual(saved["username"], "eve")
            self.assertTrue(queue_path.is_file())
            # Очередь зашифрована DPAPI: пароля и адреса в файле нет.
            raw = queue_path.read_bytes()
            self.assertNotIn(b"QueuedPass!9", raw)
            self.assertNotIn(b"queued.example", raw)
            self.assertEqual(vault.load_entries(self.db, self.key), [])
            pending = native_host._read_pending(queue_path)
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["op"], "save")
            self.assertEqual(pending[0]["password"], "QueuedPass!9")

            removed = native_host.handle_message(
                {"action": "remove", "url": "https://queued.example/login",
                 "username": "eve"},
                cfg,
            )
            self.assertTrue(removed["ok"])
            self.assertTrue(removed["queued"])
            self.assertEqual(removed["removed"], 0)

            many = native_host.handle_message(
                {"action": "save-many", "entries": [
                    {"url": "https://queued2.example/login", "username": "frank",
                     "password": "FrankPass!1"},
                    {"url": "ftp://bad.example", "username": "x", "password": "y"},
                ]},
                cfg,
            )
            self.assertTrue(many["ok"])
            self.assertEqual(many["queued"], 1)
            self.assertEqual(many["failed"], 1)
            self.assertEqual(len(native_host._read_pending(queue_path)), 3)
            ping = native_host.handle_message({"action": "ping"}, cfg)
            self.assertEqual(ping["pending"], 3)

            # Пока блокировка держится, синхронизатор ждёт и ничего не пишет.
            stats = native_host.flush_pending(cfg, max_seconds=0.9)
            self.assertTrue(stats["waited"])
            self.assertEqual(stats["applied"], 0)
            self.assertEqual(vault.load_entries(self.db, self.key), [])
            self.assertTrue(queue_path.is_file())
        finally:
            blocker.rollback()
            blocker.close()

        # После снятия блокировки CLI-воркер применяет очередь по порядку и выходит.
        cfg_path = self.tmp / "host_config.json"
        cfg_path.write_text(
            json.dumps({"profile": "Default",
                        "helium_user_data": str(self.helium_ud),
                        "sync_queue": str(queue_path)}, ensure_ascii=False),
            encoding="utf-8",
        )
        env = dict(os.environ, HELIUM_MIGRATOR_BACKUP_DIR=str(self.backup_root))
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "helium_migrator.native_host",
             "--config", str(cfg_path), "--flush-pending"],
            cwd=str(ROOT), env=env, capture_output=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", errors="replace"))
        self.assertFalse(queue_path.exists())
        entries = vault.load_entries(self.db, self.key)
        self.assertEqual([(e.username, e.password) for e in entries],
                         [("frank", "FrankPass!1")])
        self.assertTrue(list(self.backup_root.glob("*_Helium_Default_passwords*")))
        self.assertEqual(native_host.handle_message({"action": "ping"}, cfg)["pending"], 0)

    def test_launcher_native_protocol(self) -> None:
        info = extinst.extension_info()
        warnings, ok = extinst.install_native_host(
            self.helium_ud, "Default", info.id, TEST_REG_BASE
        )
        self.assertTrue(ok, warnings)
        self.assertEqual(warnings, [])
        host_dir = extinst.native_host_dir(self.helium_ud)
        launcher = host_dir / "run.cmd"
        manifest_path = host_dir / "host_manifest.json"
        for flag in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            self.assertEqual(
                _read_reg_value_at(_native_host_reg_key(), "", flag), str(manifest_path)
            )

        def call(msg: dict) -> dict:
            payload = json.dumps(msg, ensure_ascii=False).encode("utf-8")
            framed = struct.pack("<I", len(payload)) + payload
            env = dict(os.environ, HELIUM_MIGRATOR_BACKUP_DIR=str(self.backup_root))
            proc = subprocess.run(
                ["cmd.exe", "/d", "/c", str(launcher)],
                input=framed,
                capture_output=True,
                timeout=60,
                env=env,
                cwd=str(self.tmp),
            )
            stderr = proc.stderr.decode("utf-8", errors="replace")
            self.assertEqual(proc.returncode, 0, stderr)
            out = proc.stdout
            self.assertGreaterEqual(len(out), 4, stderr)
            (length,) = struct.unpack("<I", out[:4])
            self.assertEqual(length, len(out) - 4)
            return json.loads(out[4:4 + length].decode("utf-8"))

        ping = call({"action": "ping"})
        self.assertTrue(ping["ok"])
        self.assertEqual(ping["name"], NATIVE_HOST_NAME)
        self.assertEqual(ping["profile"], "Default")
        self.assertTrue(ping["db_exists"])

        saved = call(
            {"action": "save", "url": "https://launcher.example/login",
             "username": "dave", "password": "DavePass!5"}
        )
        self.assertEqual(saved["action"], "saved")
        entries = vault.load_entries(self.db, self.key)
        self.assertEqual([(e.username, e.password) for e in entries], [("dave", "DavePass!5")])
        chk = call(
            {"action": "check", "url": "https://launcher.example/login",
             "username": "dave", "password": "DavePass!5"}
        )
        self.assertTrue(chk["exists"])
        self.assertTrue(list(self.backup_root.glob("*_Helium_Default_passwords*")))


class ExtensionWindowTest(unittest.TestCase):
    def test_window_extension_controls(self) -> None:
        import tkinter as tk

        src_ud = winutil.helium_user_data()
        if not (src_ud / "Local State").exists() or not (src_ud / "Default" / "Login Data").exists():
            self.skipTest("Helium или Login Data не найдены")
        from helium_migrator import passwords_gui, ui_kit as ui

        tmp = Path(tempfile.mkdtemp(prefix="hm_extgui_"))
        helium_ud = tmp / "Helium User Data"
        env = {
            "HELIUM_MIGRATOR_HELIUM_DIR": str(helium_ud),
            "HELIUM_MIGRATOR_BACKUP_DIR": str(tmp / "backups"),
            "HELIUM_MIGRATOR_REGISTRY_BASE": TEST_REG_BASE,
        }
        old_env = {k: os.environ.get(k) for k in env}
        _delete_reg_tree(winreg.HKEY_CURRENT_USER, TEST_REG_BASE)
        root = None
        win = None
        try:
            _copy_local_state_and_login(src_ud, helium_ud)
            key = winutil.os_crypt_key(helium_ud / "Local State")
            _write_synthetic_secure_prefs(helium_ud / "Default", key, TEST_DEVICE_ID)
            os.environ.update(env)

            root = tk.Tk()
            root.withdraw()
            ui.init_theme(root)
            dialogs: list[tuple[str, str]] = []

            def fake_info(parent=None, title="", message="", **kw):
                dialogs.append(("info", title))
                return "ok"

            def fake_error(parent=None, title="", message="", **kw):
                dialogs.append(("error", title))
                return "ok"

            with mock.patch.object(winutil, "find_helium_processes", return_value=[]):
                win = passwords_gui.PasswordManagerWindow(root)
                win.update()
                self.assertEqual(len(win.helium_profiles), 1)
                self.assertIsNotNone(win.ext_status)
                self.assertFalse(win.ext_status.installed)
                self.assertEqual(win.install_ext_btn.cget("state"), "normal")
                self.assertEqual(win.install_ext_btn.cget("text"), "Установить расширение")
                self.assertEqual(win.open_ext_btn.cget("state"), "disabled")
                self.assertIn("не установлено", win.ext_status_var.get())

                with mock.patch.object(passwords_gui.messagebox, "showinfo", side_effect=fake_info), \
                     mock.patch.object(passwords_gui.messagebox, "showerror", side_effect=fake_error):
                    win._install_extension()
                    win.update()
                    self.assertIn(("info", "Расширение установлено"), dialogs)
                    self.assertTrue(win.ext_status.installed)
                    self.assertEqual(win.install_ext_btn.cget("text"), "Переустановить")
                    self.assertEqual(win.open_ext_btn.cget("state"), "normal")
                    self.assertIn("установлено в профиль", win.ext_status_var.get())

                # Открытие менеджера в Helium (без реального запуска браузера).
                with mock.patch.object(extinst, "open_vault_in_helium") as open_mock:
                    win._open_extension()
                    win.update()
                open_mock.assert_called_once_with("Default")
                self.assertIn("Открываю", win.list_status_var.get())

                # При запущенном Helium установка/обновление расширения недоступны.
                with mock.patch.object(
                    winutil, "find_helium_processes", return_value=[(4321, "helium.exe")]
                ):
                    win._refresh_helium_status(reload_on_closed=False)
                    win.update()
                self.assertEqual(win.install_ext_btn.cget("state"), "disabled")
                with mock.patch.object(winutil, "find_helium_processes", return_value=[]):
                    win._refresh_helium_status(reload_on_closed=False)
                    win.update()
                self.assertEqual(win.install_ext_btn.cget("state"), "normal")
        finally:
            if win is not None and win.winfo_exists():
                try:
                    win.close()
                except Exception:
                    pass
            try:
                if root is not None:
                    root.destroy()
            except Exception:
                pass
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            _delete_reg_tree(winreg.HKEY_CURRENT_USER, TEST_REG_BASE)
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
