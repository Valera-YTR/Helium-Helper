"""Сквозной тест GUI на временной копии профиля Helium (без участия пользователя).

Запуск:
    python -X utf8 tests\\test_gui_smoke.py

Окно создаётся, отмечает профиль Chrome, подставляет тестовый CSV, нажимает
«Перенести данные» и проверяет итоговое сообщение и файлы временного профиля.
Диалоги messagebox подменяются, запись идёт только во временную копию и тестовую
ветку реестра HKCU\\Software\\HeliumMigratorTest.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

from test_migration import (  # noqa: E402
    TEST_REG_BASE,
    _copy_helium_core,
    _delete_reg_tree,
    _read_json,
)

import unittest  # noqa: E402
import winreg  # noqa: E402
from unittest import mock  # noqa: E402

from helium_migrator import (  # noqa: E402
    bookmarks,
    crypto,
    extension_install as extinst,
    passwords,
    prefs_mac,
    profiles,
    ui_kit as ui,
    winutil,
)


class GuiSmokeTest(unittest.TestCase):
    def test_gui_full_run(self) -> None:
        src_ud = winutil.default_helium_user_data()
        chrome_ud = winutil.default_chrome_user_data()
        if not src_ud.exists() or not chrome_ud.exists():
            self.skipTest("Chrome или Helium не найдены")
        tmp = Path(tempfile.mkdtemp(prefix="hm_gui_"))
        try:
            helium_ud = tmp / "Helium User Data"
            _copy_helium_core(src_ud, helium_ud)
            target = helium_ud / "Default"
            empty_app = tmp / "NoHeliumApp"
            empty_app.mkdir()
            _delete_reg_tree(winreg.HKEY_CURRENT_USER, TEST_REG_BASE)

            os.environ["HELIUM_MIGRATOR_CHROME_DIR"] = str(chrome_ud)
            os.environ["HELIUM_MIGRATOR_HELIUM_DIR"] = str(helium_ud)
            os.environ["HELIUM_MIGRATOR_HELIUM_APP_DIR"] = str(empty_app)
            os.environ["HELIUM_MIGRATOR_REGISTRY_BASE"] = TEST_REG_BASE
            os.environ["HELIUM_MIGRATOR_BACKUP_DIR"] = str(tmp / "backups")

            # Изоляция от реального профиля: если расширение уже установлено в
            # Helium, убираем его из временной копии, чтобы тест проверял установку с нуля.
            extinst.uninstall_extension(
                helium_ud, "Default", backup_root=None, registry_base=TEST_REG_BASE
            )

            from helium_migrator import gui

            dialogs: list[tuple[str, str, str]] = []
            # По умолчанию подтверждаем вопросы; на «Расширение установлено»
            # отвечаем «нет», чтобы не запускать реальный Helium из теста.
            yesno_answers: dict[str, bool] = {"Расширение установлено": False}

            def fake_info(parent=None, title="", message="", **kw):
                dialogs.append(("info", title, message))
                return "ok"

            def fake_warn(parent=None, title="", message="", **kw):
                dialogs.append(("warning", title, message))
                return "ok"

            def fake_error(parent=None, title="", message="", **kw):
                dialogs.append(("error", title, message))
                return "ok"

            def fake_yesno(parent=None, title="", message="", **kw):
                dialogs.append(("askyesno", title, message))
                return yesno_answers.get(title, True)

            gui.messagebox.showinfo = fake_info
            gui.messagebox.showwarning = fake_warn
            gui.messagebox.showerror = fake_error
            gui.messagebox.askyesno = fake_yesno

            app = gui.MigratorApp()
            try:
                app.update()
                self.assertEqual(app.helium_status_var.get().split(" — ")[0], "Helium не запущен")

                # Ждём фоновый подсчёт статистики профилей.
                deadline = time.time() + 20
                while time.time() < deadline and not app.stats_loaded:
                    app.update()
                    time.sleep(0.03)
                self.assertTrue(app.stats_loaded, "Статистика профилей не загрузилась")
                self.assertEqual(len(app.helium_profiles), 1)
                self.assertEqual(app.helium_var.get(), "Ваш Helium (Default)")

                # Выбираем только Profile 2 (ROBLOX).
                app.profile_tree.selection_set("Profile 2")
                for _ in range(10):
                    app.update()
                    time.sleep(0.03)
                selected = [p.dir_name for p in app._selected_source_profiles()]
                self.assertEqual(selected, ["Profile 2"])
                self.assertGreater(len(app.ext_candidates), 0)
                # Выбираем все расширения Profile 2.
                app._ext_select_all(True)
                app.update()

                # Тестовый CSV для всех v20-паролей Profile 2 + новая запись.
                ckey = winutil.os_crypt_key(chrome_ud / "Local State")
                prof = {p.dir_name: p for p in profiles.list_chrome_profiles(chrome_ud)}["Profile 2"]
                recs, _st = passwords.collect_chrome_logins([prof], ckey)
                v20 = [r for r in recs if r.status == "v20"]
                self.assertGreater(len(v20), 0)
                csv_path = tmp / "Chrome Passwords.csv"
                lines = ["name,url,username,password,note"]
                for i, r in enumerate(v20):
                    url = r.row.get("origin_url") or r.row.get("signon_realm")
                    user = (r.row.get("username_value") or "").replace('"', '""')
                    lines.append(f'"site{i}",{url},{user},"GuiPass!{i}",')
                lines.append('"CSV only",https://gui-csv-only.example.org/login,guiuser,"GuiOnly#1",note')
                csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
                app.csv_state = "manual"
                app.csv_path = str(csv_path)
                app.csv_rows = len(lines) - 1
                app.csv_var.set(f"CSV выбран: {csv_path.name} (строк: {len(lines) - 1})")
                app._on_profiles_changed()
                app.update()
                self.assertIn("паролей", app.pw_summary_var.get())
                self.assertIn("CSV выбран", app.pw_summary_var.get())

                # Снимаем историю и автозаполнение, чтобы тест был быстрее, оставляем
                # закладки, пароли и расширения.
                app.hist_var.set(False)
                app.auto_var.set(False)
                chosen_before = {eid for eid, var in app.ext_vars.items() if var.get()}
                self.assertGreater(len(chosen_before), 0)

                app._start_migration()
                deadline = time.time() + 120
                while time.time() < deadline and app.busy:
                    app.update()
                    time.sleep(0.03)
                app.update()
                self.assertFalse(app.busy, "Перенос не завершился за 120 секунд")
                errors = [d for d in dialogs if d[0] == "error"]
                self.assertFalse(errors, f"Были ошибки: {errors}")
                done = [d for d in dialogs if d[1] == "Перенос завершён"]
                self.assertTrue(done, f"Нет итогового сообщения; диалоги: {dialogs}")
                message = done[0][2]
                self.assertIn("Закладки: добавлено", message)
                self.assertIn("Пароли: записано", message)
                self.assertIn("Расширения: добавлено", message)
                self.assertIn("Резервная копия:", message)
                self.assertNotIn("Не перенесено паролей v20", message)

                # Проверяем временный профиль.
                doc = _read_json(target / "Bookmarks")
                self.assertEqual(doc["checksum"], bookmarks.compute_checksum(doc["roots"]))
                names = [c["name"] for c in doc["roots"]["bookmark_bar"]["children"]]
                self.assertIn("Из Chrome", names)

                hkey = winutil.os_crypt_key(helium_ud / "Local State")
                con = sqlite3.connect(str(target / "Login Data"))
                con.row_factory = sqlite3.Row
                try:
                    rows = con.execute("SELECT * FROM logins").fetchall()
                    self.assertGreater(len(rows), 0)
                    dec = {
                        (r["origin_url"], r["username_value"]): crypto.decrypt_blob(
                            hkey, r["password_value"]
                        ).decode("utf-8")
                        for r in rows
                    }
                    self.assertEqual(
                        dec.get(("https://gui-csv-only.example.org/login", "guiuser")),
                        "GuiOnly#1",
                    )
                finally:
                    con.close()

                sp = _read_json(target / "Secure Preferences")
                ctx = prefs_mac.MacContext(hkey)
                # После успешного переноса список расширений обновился: выбранных быть не должно.
                self.assertEqual(len(app.ext_candidates), 0)
                ext_settings = sp["extensions"]["settings"]
                for eid in chosen_before:
                    # Все расширения Profile 2, кроме уже установленных в Helium, должны быть добавлены.
                    self.assertIn(eid, ext_settings)
                    path = f"extensions.settings.{eid}"
                    self.assertEqual(
                        sp["protection"]["macs"]["extensions"]["settings"][eid],
                        prefs_mac.compute_legacy_hmac(ctx.device_id, path, ext_settings[eid]),
                    )
                    self.assertEqual(
                        ctx.decrypt_hash(
                            sp["protection"]["macs"]["extensions"]["settings_encrypted_hash"][eid]
                        ),
                        prefs_mac.compute_plain_hash(ctx.device_id, path, ext_settings[eid]),
                    )
                # super-хеши корректны
                self.assertEqual(
                    sp["protection"]["super_mac"],
                    prefs_mac.compute_legacy_hmac(ctx.device_id, "", sp["protection"]["macs"]),
                )
                self.assertEqual(
                    ctx.decrypt_hash(sp["protection"]["super_encrypted_hash"]),
                    prefs_mac.compute_plain_hash(
                        ctx.device_id, "", prefs_mac.filter_encrypted_hashes(sp["protection"]["macs"])
                    ),
                )
                # backup info
                backups = list((tmp / "backups").iterdir())
                self.assertEqual(len(backups), 1)
                self.assertTrue((backups[0] / "backup_info.json").exists())
                # лог содержит итоговые строки
                log_text = app.log_text.get("1.0", "end")
                self.assertIn("Резервная копия", log_text)
                self.assertIn("Зарегистрировано в Secure Preferences", log_text)

                # ---- одноклик по установке расширения из главного окна
                self.assertFalse(app.busy)
                self.assertEqual(app.install_ext_btn.cget("text"), "Установить расширение")
                self.assertEqual(app.install_ext_btn.cget("state"), "normal")
                self.assertEqual(
                    [p.dir_name for p in app.helium_profiles], ["Default"]
                )

                backups_before = len(list((tmp / "backups").iterdir()))
                app._install_extension_click()
                deadline = time.time() + 60
                while time.time() < deadline and app.busy:
                    app.update()
                    time.sleep(0.03)
                app.update()
                self.assertFalse(app.busy, "Установка расширения не завершилась за 60 секунд")
                installed_dialogs = [d for d in dialogs if d[1] == "Расширение установлено"]
                self.assertTrue(
                    installed_dialogs, f"Нет сообщения об установке расширения; диалоги: {dialogs}"
                )
                self.assertEqual(installed_dialogs[0][0], "askyesno")
                self.assertIn("профиль «Default»", installed_dialogs[0][2])
                self.assertFalse(
                    any(d[0] == "error" and "расширен" in d[1].lower() for d in dialogs),
                    f"Ошибки установки расширения: {dialogs}",
                )
                self.assertEqual(app.install_ext_btn.cget("text"), "Переустановить")
                self.assertEqual(app.run_status_label.cget("fg"), ui.POSITIVE)
                self.assertIn("Расширение установлено", app.run_status_var.get())

                # Файлы расширения, запись Secure Preferences с location=4 и native host.
                ext_id = extinst.extension_info().id
                ext_dir = helium_ud / "HeliumHelper" / "PasswordExtension"
                self.assertTrue((ext_dir / "manifest.json").is_file())
                self.assertTrue((ext_dir / "background.js").is_file())
                self.assertGreater(len(list((tmp / "backups").iterdir())), backups_before)
                sp_ext = _read_json(target / "Secure Preferences")
                self.assertIn(ext_id, sp_ext["extensions"]["settings"])
                self.assertEqual(sp_ext["extensions"]["settings"][ext_id]["location"], 4)
                host_manifest = (
                    helium_ud / "HeliumHelper" / "PasswordExtensionHost" / "host_manifest.json"
                )
                self.assertTrue(host_manifest.is_file())
                host_data = _read_json(host_manifest)
                self.assertEqual(host_data["name"], "com.heliumhelper.passwords")
                self.assertEqual(
                    host_data["allowed_origins"], [f"chrome-extension://{ext_id}/"]
                )
                with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    TEST_REG_BASE + r"\NativeMessagingHosts\com.heliumhelper.passwords",
                ) as hk:
                    self.assertEqual(winreg.QueryValueEx(hk, "")[0], str(host_manifest))
                ext_log = app.log_text.get("1.0", "end")
                self.assertIn("Расширение «Пароли Helium Helper» установлено", ext_log)
                self.assertIn("Резервная копия профиля:", ext_log)
                # Кнопка «Открыть Helium» не нажималась: реальный браузер не запускается.

                # ---- Helium запущен: отказ от закрытия отменяет установку
                backups_mid = len(list((tmp / "backups").iterdir()))
                yesno_answers["Helium запущен"] = False
                running = [(4321, r"C:\Program Files\imput\Helium\Application\helium.exe")]
                with mock.patch.object(winutil, "find_helium_processes", return_value=running):
                    app._refresh_helium_status()
                    app.update()
                    # Кнопка остаётся доступной: клик предлагает закрыть Helium.
                    self.assertEqual(app.install_ext_btn.cget("state"), "normal")
                    app._install_extension_click()
                    app.update()
                self.assertFalse(app.busy)
                self.assertEqual(len(list((tmp / "backups").iterdir())), backups_mid)
                self.assertTrue(any(d[1] == "Helium запущен" for d in dialogs))
                # Возвращаем реальное (пустое) состояние процессов.
                app._refresh_helium_status()
                app.update()

                # ---- Helium запущен: согласие закрывает его и продолжает установку
                yesno_answers["Helium запущен"] = True
                with mock.patch.object(winutil, "find_helium_processes", return_value=running), \
                     mock.patch.object(winutil, "close_helium_gracefully", return_value=[]) as close_mock:
                    app._install_extension_click()
                    deadline = time.time() + 60
                    while time.time() < deadline and app.busy:
                        app.update()
                        time.sleep(0.03)
                    app.update()
                    self.assertEqual(close_mock.call_count, 1)
                    self.assertEqual(close_mock.call_args.args[0], 12.0)
                self.assertFalse(app.busy, "Установка расширения после закрытия Helium не завершилась")
                self.assertEqual(len(list((tmp / "backups").iterdir())), backups_mid + 1)
                self.assertIn("Закрываю Helium, затем установлю расширение", app.log_text.get("1.0", "end"))
                # Возвращаем реальное состояние процессов для остальных проверок.
                app._refresh_helium_status()

                # ---- Helium не закрылся за 12 секунд: установка отменяется, ошибка показывается
                backups_fail = len(list((tmp / "backups").iterdir()))
                with mock.patch.object(winutil, "find_helium_processes", return_value=running), \
                     mock.patch.object(winutil, "close_helium_gracefully", return_value=running):
                    app._install_extension_click()
                    deadline = time.time() + 30
                    while time.time() < deadline and app.busy:
                        app.update()
                        time.sleep(0.03)
                    app.update()
                self.assertFalse(app.busy)
                self.assertEqual(len(list((tmp / "backups").iterdir())), backups_fail)
                self.assertTrue(any(d[1] == "Helium не закрылся" for d in dialogs))
                self.assertIn("установка расширения отменена", app.log_text.get("1.0", "end"))
                app._refresh_helium_status()
                app.update()
            finally:
                app.destroy()
        finally:
            _delete_reg_tree(winreg.HKEY_CURRENT_USER, TEST_REG_BASE)
            for key in (
                "HELIUM_MIGRATOR_CHROME_DIR",
                "HELIUM_MIGRATOR_HELIUM_DIR",
                "HELIUM_MIGRATOR_HELIUM_APP_DIR",
                "HELIUM_MIGRATOR_REGISTRY_BASE",
                "HELIUM_MIGRATOR_BACKUP_DIR",
            ):
                os.environ.pop(key, None)
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
