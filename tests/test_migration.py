"""Интеграционный тест миграции на временной копии профиля Helium.

Запуск:
    python -X utf8 tests\\test_migration.py

Реальные профили Chrome и Helium не изменяются: запись идёт только во временную
копию каталога Helium и в тестовую ветку реестра HKCU\\Software\\HeliumMigratorTest.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
import winreg
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from helium_migrator import (  # noqa: E402
    bookmarks,
    crypto,
    extensions,
    migrate,
    passwords,
    prefs_mac,
    profiles,
    winutil,
)

TEST_REG_BASE = r"Software\HeliumMigratorTest"

CORE_FILES = [
    "Bookmarks",
    "Bookmarks.bak",
    "Secure Preferences",
    "Preferences",
    "Login Data",
    "Login Data For Account",
    "History",
    "Web Data",
]
CORE_DIRS = [
    "Extensions",
    "Local Extension Settings",
    "Sync Extension Settings",
    "Managed Extension Settings",
    "Extension State",
    "Extension Rules",
    "Extension Scripts",
    "IndexedDB",
    "Storage",
]


def _delete_reg_tree(root, path: str) -> None:
    """Deletes a key in both registry views (best effort)."""
    for flag in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(root, path, 0, winreg.KEY_ALL_ACCESS | flag) as key:
                while True:
                    try:
                        sub = winreg.EnumKey(key, 0)
                    except OSError:
                        break
                    _delete_reg_tree(root, path + "\\" + sub)
            winreg.DeleteKeyEx(root, path, flag, 0)
        except OSError:
            pass


def _copy_helium_core(src_ud: Path, dst_ud: Path) -> None:
    dst_ud.mkdir(parents=True, exist_ok=True)
    ls = src_ud / "Local State"
    if ls.exists():
        shutil.copy2(ls, dst_ud / "Local State")
    for prof in profiles.list_helium_profiles(src_ud):
        dst_prof = dst_ud / prof.dir_name
        dst_prof.mkdir(parents=True, exist_ok=True)
        for name in CORE_FILES:
            for candidate in [prof.path / name] + [
                Path(str(prof.path / name) + suf) for suf in ("-journal", "-wal", "-shm")
            ]:
                if candidate.exists() and candidate.is_file():
                    shutil.copy2(candidate, dst_prof / candidate.name)
        for dname in CORE_DIRS:
            src_dir = prof.path / dname
            if src_dir.is_dir():
                shutil.copytree(src_dir, dst_prof / dname, dirs_exist_ok=True)

        # Изоляция от результата реального переноса: в копии не должно быть папок
        # «Из Chrome…», иначе тест зависит от того, запускал ли пользователь миграцию.
        bm_path = dst_prof / "Bookmarks"
        if bm_path.exists():
            doc = json.loads(bm_path.read_text(encoding="utf-8"))
            bar = (doc.get("roots") or {}).get("bookmark_bar") or {}
            children = bar.get("children") or []
            kept = [
                c for c in children
                if not (
                    isinstance(c, dict)
                    and isinstance(c.get("name"), str)
                    and (
                        c["name"] == "Из Chrome"
                        or (
                            c["name"].startswith("Из Chrome (")
                            and c["name"].endswith(")")
                            and c["name"][len("Из Chrome ("):-1].isdigit()
                        )
                    )
                )
            ]
            if len(kept) != len(children):
                bar["children"] = kept
                doc["checksum"] = bookmarks.compute_checksum(doc["roots"])
                bm_path.write_text(json.dumps(doc, ensure_ascii=False, indent=3), encoding="utf-8")

        # Аналогично для паролей: в копии очищаем таблицу logins, чтобы тест
        # проверял только реально перенесённые записи, а не прошлые запуски.
        ld_path = dst_prof / "Login Data"
        if ld_path.exists():
            con = sqlite3.connect(str(ld_path))
            try:
                con.execute("DELETE FROM logins")
                con.commit()
            finally:
                con.close()
            for side in ("-wal", "-shm", "-journal"):
                side_path = dst_prof / f"Login Data{side}"
                if side_path.exists():
                    side_path.unlink()

        # И автозаполнение: чистим таблицу autofill в копии Web Data.
        wd_path = dst_prof / "Web Data"
        if wd_path.exists():
            con = sqlite3.connect(str(wd_path))
            try:
                con.execute("DELETE FROM autofill")
                con.commit()
            finally:
                con.close()
            for side in ("-wal", "-shm", "-journal"):
                side_path = dst_prof / f"Web Data{side}"
                if side_path.exists():
                    side_path.unlink()


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class MigrationTest(unittest.TestCase):
    tmp_root: Path
    helium_ud: Path
    chrome_ud: Path
    backup_root: Path
    device_id: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.chrome_ud = winutil.default_chrome_user_data()
        src_ud = winutil.default_helium_user_data()
        if not cls.chrome_ud.exists() or not src_ud.exists():
            raise unittest.SkipTest("Chrome или Helium не найдены")
        cls.tmp_root = Path(tempfile.mkdtemp(prefix="hm_test_"))
        cls.helium_ud = cls.tmp_root / "Helium User Data"
        cls.backup_root = cls.tmp_root / "backups"
        _copy_helium_core(src_ud, cls.helium_ud)
        cls.device_id = winutil.get_machine_sid()
        # Тестовая ветка реестра должна быть чистой.
        _delete_reg_tree(winreg.HKEY_CURRENT_USER, TEST_REG_BASE)
        cls.chrome_profiles = {p.dir_name: p for p in profiles.list_chrome_profiles(cls.chrome_ud)}

    @classmethod
    def tearDownClass(cls) -> None:
        _delete_reg_tree(winreg.HKEY_CURRENT_USER, TEST_REG_BASE)
        shutil.rmtree(cls.tmp_root, ignore_errors=True)

    def _run(self, options: migrate.MigrationOptions, **kw) -> migrate.MigrationReport:
        kw.setdefault("chrome_ud", self.chrome_ud)
        kw.setdefault("helium_ud", self.helium_ud)
        kw.setdefault("backup_root", self.backup_root)
        kw.setdefault("registry_base", TEST_REG_BASE)
        kw.setdefault("skip_process_check", True)
        kw.setdefault("device_id", self.device_id)
        logs: list[str] = []
        report = migrate.run_migration(options, log=logs.append, **kw)
        report.logs = logs  # type: ignore[attr-defined]
        return report

    def test_full_migration(self) -> None:
        target = self.helium_ud / "Default"
        orig_bookmarks = _read_json(target / "Bookmarks")
        orig_urls = set()
        for key in bookmarks.ROOT_ORDER:
            node = orig_bookmarks["roots"].get(key)
            if node:
                bookmarks._collect_urls(node, orig_urls)

        # --- CSV для v20-паролей (как будто пользователь экспортировал из Chrome)
        recs, ex = passwords.collect_chrome_logins(
            [self.chrome_profiles["Profile 2"], self.chrome_profiles["Profile 7"]],
            winutil.os_crypt_key(self.chrome_ud / "Local State"),
        )
        v20_recs = [r for r in recs if r.status == "v20"]
        self.assertGreater(len(v20_recs), 0)
        csv_path = self.tmp_root / "Chrome Passwords.csv"
        lines = ["name,url,username,password,note"]
        for i, r in enumerate(v20_recs):
            url = r.row.get("origin_url") or r.row.get("signon_realm")
            user = (r.row.get("username_value") or "").replace('"', '""')
            lines.append(f'"site{i}",{url},{user},"CsvPass!{i}",')
        lines.append('"CSV only",https://csv-only.example.org/login,csvuser,"OnlyCsv#1",note')
        csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")

        # --- расширения: берём все кандидаты из Profile 2 и Profile 7
        selected = [self.chrome_profiles["Profile 2"], self.chrome_profiles["Profile 7"]]
        candidates, _info = extensions.discover_extensions(selected, target)
        self.assertGreater(len(candidates), 0)
        chosen_ids = {c.id for c in candidates}
        webstore_cands = [c for c in candidates if c.kind == "webstore"]
        unpacked_cands = [c for c in candidates if c.kind == "unpacked"]
        self.assertGreater(len(webstore_cands), 0)
        self.assertGreater(len(unpacked_cands), 0)

        opts = migrate.MigrationOptions(
            source_profiles=["Profile 2", "Profile 7"],
            target_profile="Default",
            bookmarks=True,
            passwords=True,
            csv_path=str(csv_path),
            extensions=True,
            extension_ids=chosen_ids,
            extension_data=True,
            history=True,
            autofill=True,
        )
        report = self._run(opts)
        self.assertTrue(report.ok, "\n".join(report.messages + report.errors))
        logs = "\n".join(report.messages)
        self.assertIn("Зарегистрировано в Secure Preferences", logs)
        self.assertIn("проверено расшифровкой", logs)

        # ---------- резервная копия
        backup_dir = Path(report.backup_dir)
        self.assertTrue((backup_dir / "profile" / "Bookmarks").exists())
        self.assertTrue((backup_dir / "profile" / "Secure Preferences").exists())
        self.assertTrue((backup_dir / "profile" / "Login Data").exists())
        self.assertTrue((backup_dir / "profile" / "History").exists())
        self.assertTrue((backup_dir / "backup_info.json").exists())

        # ---------- закладки
        doc = _read_json(target / "Bookmarks")
        self.assertEqual(doc["checksum"], bookmarks.compute_checksum(doc["roots"]))
        bar = doc["roots"]["bookmark_bar"]
        top = bar["children"][-1]
        self.assertEqual(top["name"], "Из Chrome")
        self.assertEqual(top["type"], "folder")
        added_urls = bookmarks.count_bookmarks(doc)[1] - bookmarks.count_bookmarks(orig_bookmarks)[1]
        self.assertEqual(added_urls, report.stats["bookmarks"]["added_urls"])
        self.assertGreater(added_urls, 0)
        # все исходные закладки на месте
        new_urls = set()
        bookmarks._collect_urls(bar, new_urls)
        self.assertTrue(orig_urls <= new_urls)
        # уникальность id и guid
        ids: list[str] = []
        guids: list[str] = []

        def walk(n):
            ids.append(n["id"])
            guids.append(n["guid"])
            for c in n.get("children", []) or []:
                walk(c)

        for key in bookmarks.ROOT_ORDER:
            walk(doc["roots"][key])
        self.assertEqual(len(ids), len(set(ids)), "id закладок должны быть уникальны")
        self.assertEqual(len(guids), len(set(guids)), "guid закладок должны быть уникальны")

        # ---------- пароли
        hkey = winutil.os_crypt_key(self.helium_ud / "Local State")
        con = sqlite3.connect(str(target / "Login Data"))
        con.row_factory = sqlite3.Row
        try:
            rows = con.execute("SELECT * FROM logins").fetchall()
            self.assertEqual(len(rows), report.stats["passwords"]["inserted"])
            self.assertGreater(len(rows), 0)
            decrypted: dict[tuple[str, str], str] = {}
            for r in rows:
                blob = r["password_value"]
                self.assertEqual(crypto.blob_scheme(blob), "v10")
                dec = crypto.decrypt_blob(hkey, blob)
                self.assertIsNotNone(dec)
                decrypted[(r["origin_url"], r["username_value"])] = dec.decode("utf-8")
            self.assertEqual(
                len(decrypted), len(rows), "пары origin_url+username должны быть уникальны"
            )
            # CSV-пароли
            for i, r in enumerate(v20_recs):
                url = r.row.get("origin_url") or r.row.get("signon_realm")
                self.assertEqual(
                    decrypted.get((url, r.row.get("username_value") or "")), f"CsvPass!{i}"
                )
            self.assertEqual(
                decrypted.get(("https://csv-only.example.org/login", "csvuser")), "OnlyCsv#1"
            )
            # v10-пароли: сверяем с тем, что расшифровано из Chrome
            import base64 as _b64

            ckey = winutil.os_crypt_key(self.chrome_ud / "Local State")
            for r in recs:
                if r.status == "v10" and r.plaintext is not None:
                    url = r.row.get("origin_url") or r.row.get("signon_realm")
                    self.assertEqual(
                        decrypted.get((url, r.row.get("username_value") or "")), r.plaintext
                    )
        finally:
            con.close()
        self.assertEqual(report.stats["passwords"]["verified"], report.stats["passwords"]["inserted"])
        self.assertEqual(report.stats["passwords"]["remaining_v20"], 0)

        # ---------- расширения
        sp = _read_json(target / "Secure Preferences")
        ctx = prefs_mac.MacContext(hkey, self.device_id)
        ext_settings = sp["extensions"]["settings"]
        for cid in chosen_ids:
            self.assertIn(cid, ext_settings)
            entry = ext_settings[cid]
            path = f"extensions.settings.{cid}"
            cand = next(c for c in candidates if c.id == cid)
            self.assertEqual(entry["location"], 1 if cand.kind == "webstore" else 4)
            self.assertEqual(entry["disable_reasons"], [])
            self.assertEqual(
                sp["protection"]["macs"]["extensions"]["settings"][cid],
                prefs_mac.compute_legacy_hmac(self.device_id, path, entry),
            )
            dec = ctx.decrypt_hash(
                sp["protection"]["macs"]["extensions"]["settings_encrypted_hash"][cid]
            )
            self.assertEqual(dec, prefs_mac.compute_plain_hash(self.device_id, path, entry))
            if cand.kind == "webstore":
                self.assertTrue((target / "Extensions" / cid / cand.folder_name / "manifest.json").exists())
                self.assertEqual(entry["path"], f"{cid}\\{cand.folder_name}")
                self.assertIn("manifest", entry)
            else:
                self.assertEqual(entry["path"], cand.register_path)
                self.assertNotIn("manifest", entry)
                self.assertTrue(Path(entry["path"], "manifest.json").exists())
        # super hashes
        prot = sp["protection"]
        self.assertEqual(
            prot["super_mac"],
            prefs_mac.compute_legacy_hmac(self.device_id, "", prot["macs"]),
        )
        self.assertEqual(
            ctx.decrypt_hash(prot["super_encrypted_hash"]),
            prefs_mac.compute_plain_hash(
                self.device_id, "", prefs_mac.filter_encrypted_hashes(prot["macs"])
            ),
        )
        # все новые записи проходят проверку; старые «залипшие» не в счёт
        problems = prefs_mac.validate_secure_prefs(sp, ctx, check_all=True)
        for p in problems:
            self.assertFalse(
                any(cid in p for cid in chosen_ids), f"Проблема с новым расширением: {p}"
            )
        # реестр: обе ветки
        key_path = prefs_mac.registry_settings_key("Default", TEST_REG_BASE)
        for flag, label in ((winreg.KEY_WOW64_64KEY, "64"), (winreg.KEY_WOW64_32KEY, "32")):
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | flag
            ) as key:
                for cid in chosen_ids:
                    val, _t = winreg.QueryValueEx(key, cid)
                    path = f"extensions.settings.{cid}"
                    self.assertEqual(
                        val, prefs_mac.compute_registry_hmac(self.device_id, path, ext_settings[cid]), label
                    )

        # ---------- история
        con = sqlite3.connect(str(target / "History"))
        try:
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            dangling = con.execute(
                "SELECT COUNT(*) FROM visits WHERE url NOT IN (SELECT id FROM urls)"
            ).fetchone()[0]
            self.assertEqual(dangling, 0)
            initial_max_id = self._target_initial_max_visit_id()
            new_dangling = con.execute(
                "SELECT COUNT(*) FROM visits WHERE id > ? AND (from_visit != 0 OR opener_visit != 0)",
                (initial_max_id,),
            ).fetchone()[0]
            self.assertEqual(new_dangling, 0)
            # В исходной истории Helium visit_count может не совпадать с числом
            # оставшихся посещений (удалённые/истёкшие). Проверяем, что новые URL
            # согласованы, а у старых расхождение не изменилось.
            before = self._initial_visit_count_deltas()
            after_rows = con.execute(
                "SELECT u.url, u.visit_count - (SELECT COUNT(*) FROM visits v WHERE v.url=u.id) FROM urls u"
            ).fetchall()
            for url, delta in after_rows:
                if url in before:
                    self.assertEqual(delta, before[url], f"visit_count изменился неверно для {url}")
                else:
                    self.assertEqual(delta, 0, f"visit_count не совпадает с числом посещений для {url}")
            hs = report.stats["history"]
            self.assertEqual(
                hs["added_visits"],
                con.execute("SELECT COUNT(*) FROM visits").fetchone()[0] - self._target_initial_visits(),
            )
        finally:
            con.close()

        # ---------- автозаполнение
        con = sqlite3.connect(str(target / "Web Data"))
        try:
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            n = con.execute("SELECT COUNT(*) FROM autofill").fetchone()[0]
            self.assertEqual(n, report.stats["autofill"]["added"])
            self.assertGreater(n, 0)
        finally:
            con.close()

        # ---------- повторный запуск: дубликатов быть не должно
        opts2 = migrate.MigrationOptions(
            source_profiles=["Profile 2", "Profile 7"],
            target_profile="Default",
            bookmarks=True,
            passwords=True,
            csv_path=str(csv_path),
            extensions=True,
            extension_ids=chosen_ids,
            extension_data=True,
            history=True,
            autofill=True,
        )
        report2 = self._run(opts2)
        self.assertTrue(report2.ok, "\n".join(report2.messages + report2.errors))
        self.assertEqual(report2.stats["bookmarks"].get("added_urls", 0), 0)
        self.assertEqual(report2.stats["passwords"]["inserted"], 0)
        self.assertEqual(report2.stats["passwords"]["skipped_existing"], report.stats["passwords"]["inserted"])
        self.assertEqual(report2.stats["history"]["added_visits"], 0)
        self.assertEqual(report2.stats["history"]["added_urls"], 0)
        self.assertEqual(report2.stats["autofill"]["added"], 0)
        self.assertEqual(report2.stats["extensions"]["added"], 0)
        doc2 = _read_json(target / "Bookmarks")
        self.assertEqual(doc2["checksum"], bookmarks.compute_checksum(doc2["roots"]))
        self.assertEqual(len(doc2["roots"]["bookmark_bar"]["children"]), len(bar["children"]))
        # расширения при повторном запуске не добавляются (уже установлены)
        cands2, info2 = extensions.discover_extensions(selected, target)
        self.assertEqual(len(cands2), 0)
        self.assertGreater(len(info2["skipped_installed"]), 0)

    def _target_initial_visits(self) -> int:
        # История Helium до миграции восстанавливается из резервной копии первого запуска.
        con = sqlite3.connect(str(self._first_backup_history()))
        try:
            return con.execute("SELECT COUNT(*) FROM visits").fetchone()[0]
        finally:
            con.close()

    def _target_initial_max_visit_id(self) -> int:
        con = sqlite3.connect(str(self._first_backup_history()))
        try:
            return con.execute("SELECT COALESCE(MAX(id), 0) FROM visits").fetchone()[0]
        finally:
            con.close()

    def _first_backup_history(self) -> Path:
        backups = sorted(self.backup_root.iterdir())
        return backups[0] / "profile" / "History"

    def _initial_visit_count_deltas(self) -> dict[str, int]:
        con = sqlite3.connect(str(self._first_backup_history()))
        try:
            rows = con.execute(
                "SELECT u.url, u.visit_count - (SELECT COUNT(*) FROM visits v WHERE v.url=u.id) FROM urls u"
            ).fetchall()
            return {r[0]: r[1] for r in rows}
        finally:
            con.close()

    def test_second_folder_unique_name(self) -> None:
        # Используем отдельную копию, чтобы не зависеть от порядка тестов.
        tmp = Path(tempfile.mkdtemp(prefix="hm_test_bm_"))
        try:
            ud = tmp / "ud"
            _copy_helium_core(winutil.default_helium_user_data(), ud)
            target = ud / "Default"
            base_opts = dict(
                target_profile="Default",
                bookmarks=True,
                passwords=False,
                extensions=False,
                history=False,
                autofill=False,
            )
            r1 = migrate.run_migration(
                migrate.MigrationOptions(source_profiles=["Profile 2"], **base_opts),
                chrome_ud=self.chrome_ud, helium_ud=ud, backup_root=tmp / "b",
                registry_base="", skip_process_check=True, device_id=self.device_id,
            )
            self.assertTrue(r1.ok, r1.errors)
            r2 = migrate.run_migration(
                migrate.MigrationOptions(source_profiles=["Profile 7"], **base_opts),
                chrome_ud=self.chrome_ud, helium_ud=ud, backup_root=tmp / "b",
                registry_base="", skip_process_check=True, device_id=self.device_id,
            )
            self.assertTrue(r2.ok, r2.errors)
            doc = _read_json(target / "Bookmarks")
            names = [c["name"] for c in doc["roots"]["bookmark_bar"]["children"]]
            self.assertIn("Из Chrome", names)
            self.assertIn("Из Chrome (2)", names)
            self.assertEqual(doc["checksum"], bookmarks.compute_checksum(doc["roots"]))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_live_prefs_untouched(self) -> None:
        """Реальный профиль Helium и его ветка реестра не должны меняться тестом."""
        src_ud = winutil.default_helium_user_data()
        key_path = prefs_mac.registry_settings_key("Default", winutil.HELIUM_REGISTRY_PATH)
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_WOW64_32KEY
        ) as key:
            names = set()
            i = 0
            while True:
                try:
                    names.add(winreg.EnumValue(key, i)[0])
                except OSError:
                    break
                i += 1
        sp = _read_json(src_ud / "Default" / "Secure Preferences")
        self.assertFalse(any(f"HeliumMigratorTest" in n for n in names))
        self.assertNotIn("HeliumMigratorTest", json.dumps(sp)[:200])


if __name__ == "__main__":
    unittest.main(verbosity=2)
