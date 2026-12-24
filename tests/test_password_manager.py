"""Тесты собственного менеджера паролей (vault + окно «Helium Helper — Пароли»).

Запуск:
    python -X utf8 tests\\test_password_manager.py

Используется временная копия профиля Helium: реальный профиль не изменяется.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

from helium_migrator import crypto, passwords, profiles, ui_kit as ui, vault, winutil  # noqa: E402


def _copy_minimal_helium(src_ud: Path, dst_ud: Path) -> None:
    """Копирует Local State и Login Data всех профилей, очищая таблицу logins."""
    dst_ud.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_ud / "Local State", dst_ud / "Local State")
    for prof in profiles.list_helium_profiles(src_ud):
        dst_prof = dst_ud / prof.dir_name
        dst_prof.mkdir(parents=True, exist_ok=True)
        src_db = prof.path / "Login Data"
        if not src_db.exists():
            continue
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


class VaultTest(unittest.TestCase):
    def setUp(self) -> None:
        src_ud = winutil.default_helium_user_data()
        if not src_ud.exists():
            self.skipTest("Helium не найден")
        self.tmp = Path(tempfile.mkdtemp(prefix="hm_vault_"))
        self.helium_ud = self.tmp / "Helium User Data"
        _copy_minimal_helium(src_ud, self.helium_ud)
        profs = profiles.list_helium_profiles(self.helium_ud)
        if not profs:
            self.skipTest("Нет профилей Helium")
        self.profile = profs[0]
        self.db = vault.login_db_path(self.profile)
        self.key = vault.helium_key(self.helium_ud)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_crud_and_encryption(self) -> None:
        entry_id = vault.add_entry(
            self.db, self.key, "Example.COM/login", "user@example.com", "S3cret!pass"
        )
        entries = vault.load_entries(self.db, self.key)
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry.id, entry_id)
        self.assertEqual(entry.origin_url, "https://example.com/login")
        self.assertEqual(entry.signon_realm, "https://example.com/")
        self.assertEqual(entry.username, "user@example.com")
        self.assertEqual(entry.password, "S3cret!pass")
        self.assertEqual(entry.scheme, "v10")

        # В базе blob зашифрован v10 и расшифровывается ключом Helium.
        con = sqlite3.connect(str(self.db))
        try:
            blob = con.execute(
                "SELECT password_value FROM logins WHERE id=?", (entry_id,)
            ).fetchone()[0]
        finally:
            con.close()
        self.assertTrue(blob.startswith(b"v10"))
        self.assertNotIn(b"S3cret", blob)
        self.assertEqual(crypto.decrypt_blob(self.key, blob), b"S3cret!pass")

        # Дубликат (в другом регистре/с завершающим слэшем) отклоняется.
        with self.assertRaises(vault.VaultError):
            vault.add_entry(self.db, self.key, "https://example.com/login/", "user@example.com", "x")

        # Другой логин на том же сайте разрешён.
        second_id = vault.add_entry(self.db, self.key, "https://example.com/login", "other", "pw2")
        self.assertNotEqual(second_id, entry_id)

        # Изменение.
        vault.update_entry(
            self.db, self.key, entry_id, "https://example.org/signin", "newuser", "NewPass#9"
        )
        entries = {e.id: e for e in vault.load_entries(self.db, self.key)}
        self.assertEqual(entries[entry_id].origin_url, "https://example.org/signin")
        self.assertEqual(entries[entry_id].username, "newuser")
        self.assertEqual(entries[entry_id].password, "NewPass#9")
        self.assertEqual(entries[entry_id].signon_realm, "https://example.org/")

        # Удаление.
        self.assertTrue(vault.delete_entry(self.db, second_id))
        self.assertFalse(vault.delete_entry(self.db, second_id))
        self.assertEqual([e.id for e in vault.load_entries(self.db, self.key)], [entry_id])

    def test_validation_and_generator(self) -> None:
        with self.assertRaises(vault.VaultError):
            vault.normalize_url("")
        with self.assertRaises(vault.VaultError):
            vault.normalize_url("ftp://example.com")
        with self.assertRaises(vault.VaultError):
            vault.normalize_url("https://")
        with self.assertRaises(vault.VaultError):
            vault.normalize_url("https://exa mple.com")
        self.assertEqual(vault.normalize_url("example.com"), "https://example.com")
        self.assertEqual(vault.normalize_url("http://Example.com/"), "http://example.com")
        with self.assertRaises(vault.VaultError):
            vault.add_entry(self.db, self.key, "https://example.com", "u", "")
        pwd = vault.generate_password(24)
        self.assertEqual(len(pwd), 24)
        self.assertTrue(any(c.isupper() for c in pwd))
        self.assertTrue(any(c.islower() for c in pwd))
        self.assertTrue(any(c.isdigit() for c in pwd))
        self.assertTrue(any(c in "!@#$%^&*-_=+?" for c in pwd))
        self.assertNotEqual(pwd, vault.generate_password(24))

    def test_locked_and_v20_entries_are_shown(self) -> None:
        vault.add_entry(self.db, self.key, "https://ok.example", "ok", "GoodPass1!")
        con = sqlite3.connect(str(self.db))
        try:
            cols = [r[1] for r in con.execute("PRAGMA table_info(logins)").fetchall()]
            vals = {
                "origin_url": "https://v20.example/login",
                "action_url": "https://v20.example/login",
                "signon_realm": "https://v20.example/",
                "username_element": "username",
                "username_value": "v20user",
                "password_element": "password",
                "password_value": b"v20" + b"\x00" * 40,
                "date_created": passwords.win_epoch_us(),
                "blacklisted_by_user": 0,
                "scheme": 0,
            }
            use = [c for c in cols if c in vals]
            con.execute(
                f"INSERT INTO logins ({', '.join('[' + c + ']' for c in use)}) "
                f"VALUES ({', '.join('?' for _ in use)})",
                [vals[c] for c in use],
            )
            con.commit()
        finally:
            con.close()
        entries = {e.username: e for e in vault.load_entries(self.db, self.key)}
        self.assertEqual(entries["ok"].password, "GoodPass1!")
        self.assertEqual(entries["v20user"].password, None)
        self.assertEqual(entries["v20user"].scheme, "v20")

        # Без ключа v10-записи помечаются locked, но не теряются.
        locked = {e.username: e for e in vault.load_entries(self.db, None)}
        self.assertEqual(locked["ok"].password, None)
        self.assertEqual(locked["ok"].scheme, "locked")

    def test_import_csv_and_backup(self) -> None:
        csv_path = self.tmp / "Chrome Passwords.csv"
        csv_path.write_text(
            "\n".join(
                [
                    "name,url,username,password,note",
                    '"Site A",https://a.example/login,alice,"PassA!1",',
                    '"Site B",https://b.example/,bob,"PassB#2",',
                ]
            )
            + "\n",
            encoding="utf-8-sig",
        )
        stats = vault.import_csv(self.db, self.key, csv_path)
        self.assertEqual(stats.inserted, 2)
        self.assertEqual(stats.failed, 0)
        entries = {e.username: e for e in vault.load_entries(self.db, self.key)}
        self.assertEqual(entries["alice"].password, "PassA!1")
        self.assertEqual(entries["bob"].password, "PassB#2")

        # Повторный импорт — дубликаты пропускаются.
        stats2 = vault.import_csv(self.db, self.key, csv_path)
        self.assertEqual(stats2.inserted, 0)
        self.assertEqual(stats2.skipped_existing, 2)
        self.assertEqual(len(vault.load_entries(self.db, self.key)), 2)

        dest = vault.backup_login_data(self.tmp / "backups", self.profile.path, "test")
        self.assertTrue((dest / "profile" / "Login Data").exists())
        self.assertIn("test", (dest / "backup_info.json").read_text(encoding="utf-8"))


class PasswordWindowTest(unittest.TestCase):
    def test_window_flow(self) -> None:
        import tkinter as tk

        from helium_migrator import passwords_gui

        src_ud = winutil.default_helium_user_data()
        if not src_ud.exists():
            self.skipTest("Helium не найден")
        tmp = Path(tempfile.mkdtemp(prefix="hm_pwgui_"))
        env = {
            "HELIUM_MIGRATOR_HELIUM_DIR": str(tmp / "Helium User Data"),
            "HELIUM_MIGRATOR_BACKUP_DIR": str(tmp / "backups"),
        }
        old_env = {k: os.environ.get(k) for k in env}
        try:
            _copy_minimal_helium(src_ud, Path(env["HELIUM_MIGRATOR_HELIUM_DIR"]))
            os.environ.update(env)
            root = tk.Tk()
            root.withdraw()
            ui.init_theme(root)
            win = None
            try:
                with mock.patch.object(winutil, "find_helium_processes", return_value=[]):
                    win = passwords_gui.PasswordManagerWindow(root)
                    win.update()
                    self.assertEqual(len(win.helium_profiles), 1)
                    self.assertEqual(win.entries, [])
                    self.assertEqual(win.helium_running, [])
                    self.assertEqual(win.new_btn.cget("state"), "normal")
                    self.assertEqual(win.save_btn.cget("state"), "disabled")

                    # Новый пароль через форму.
                    win._on_new_entry()
                    win.site_var.set("shop.example/login")
                    win.login_var.set("buyer@example.com")
                    win.password_var.set("ShopPass!77")
                    win._save_entry()
                    win.update()
                    self.assertEqual(len(win.entries), 1)
                    self.assertEqual(win.entries[0].password, "ShopPass!77")
                    self.assertEqual(win.mode, "edit")
                    self.assertIn("Пароль сохранён", win.editor_msg_var.get())
                    self.assertEqual(len(list((tmp / "backups").iterdir())), 1)

                    # Поиск.
                    win.search.var.set("нет-такого")
                    win.update()
                    self.assertEqual(win.filtered, [])
                    self.assertIn("ничего не найдено", win.list_status_var.get())
                    win.search.clear()
                    win.update()
                    self.assertEqual(len(win.filtered), 1)

                    # Редактирование.
                    win.password_var.set("ShopPass!88")
                    win._save_entry()
                    win.update()
                    self.assertEqual(win.entries[0].password, "ShopPass!88")

                    # Генерация пароля.
                    win._generate_password()
                    self.assertEqual(len(win.password_var.get()), 20)
                    win.password_var.set("ShopPass!88")

                    # Helium запущен — запись запрещена, кнопка закрытия доступна.
                    with mock.patch.object(
                        winutil, "find_helium_processes", return_value=[(4321, "helium.exe")]
                    ):
                        win._refresh_helium_status(reload_on_closed=False)
                    self.assertEqual(win.new_btn.cget("state"), "disabled")
                    self.assertEqual(win.save_btn.cget("state"), "disabled")
                    self.assertEqual(win.close_btn.cget("state"), "normal")
                    with mock.patch.object(winutil, "find_helium_processes", return_value=[]):
                        win._refresh_helium_status(reload_on_closed=False)
                    self.assertEqual(win.new_btn.cget("state"), "normal")

                    # Удаление с подтверждением.
                    with mock.patch.object(passwords_gui.messagebox, "askyesno", return_value=True):
                        win._delete_entry()
                    win.update()
                    self.assertEqual(win.entries, [])
                    self.assertEqual(win.new_btn.cget("state"), "normal")
            finally:
                if win is not None and win.winfo_exists():
                    win.close()
                try:
                    root.destroy()
                except tk.TclError:
                    pass
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
