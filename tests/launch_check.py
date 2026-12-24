"""Проверка запуска настоящего Helium на временной копии профиля после миграции.

Запуск:
    python -X utf8 tests\\launch_check.py

Скрипт копирует основные файлы реального профиля Helium во временную папку, выполняет
перенос из Chrome (Profile 2 + Profile 7: закладки, пароли с тестовым CSV, расширения,
история, автозаполнение), затем запускает Helium с `--user-data-dir=<временная папка>` и
remote debugging портом, ждёт загрузки, вежливо закрывает ТОЛЬКО этот временный процесс и
проверяет, что Helium не выбросил добавленные закладки/пароли/расширения и не сломал MAC.

Реальный профиль Helium не затрагивается. Для новых расширений MAC пишутся в тестовую
ветку реестра HKCU\\Software\\HeliumMigratorTest (удаляется в конце).
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
import winreg
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_migration import (  # noqa: E402
    TEST_REG_BASE,
    _copy_helium_core,
    _delete_reg_tree,
    _read_json,
)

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

PORT = 9333


def _descendant_pids(root_pid: int) -> set[int]:
    k32 = winutil._kernel32
    snap = k32.CreateToolhelp32Snapshot(winutil.TH32CS_SNAPPROCESS, 0)
    if not snap or snap == winutil.INVALID_HANDLE_VALUE:
        return {root_pid}
    parent_of: dict[int, int] = {}
    try:
        entry = winutil._PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(winutil._PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            parent_of[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    result = {root_pid}
    changed = True
    while changed:
        changed = False
        for pid, ppid in parent_of.items():
            if ppid in result and pid not in result and pid > 4:
                result.add(pid)
                changed = True
    return result


def _close_our_windows(pids: set[int]) -> None:
    u32 = winutil._user32

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(hwnd, _lparam):
        pid = ctypes.c_ulong()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids:
            u32.PostMessageW(hwnd, winutil.WM_CLOSE, 0, 0)
        return True

    u32.EnumWindows(cb, 0)


def _wait_debug(deadline: float) -> dict | None:
    url = f"http://127.0.0.1:{PORT}/json/version"
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception:
            time.sleep(0.4)
    return None


_REG_VIEWS = ((64, winreg.KEY_WOW64_64KEY), (32, winreg.KEY_WOW64_32KEY))


def _reg_snapshot(key_path: str) -> dict[int, dict[str, str] | None]:
    snap: dict[int, dict[str, str] | None] = {}
    for label, flag in _REG_VIEWS:
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | flag
            ) as key:
                vals: dict[str, str] = {}
                i = 0
                while True:
                    try:
                        name, value, _t = winreg.EnumValue(key, i)
                    except OSError:
                        break
                    vals[name] = value
                    i += 1
                snap[label] = vals
        except FileNotFoundError:
            snap[label] = None
    return snap


def _reg_read(key_path: str, flag: int) -> dict[str, str]:
    vals: dict[str, str] = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | flag) as key:
            i = 0
            while True:
                try:
                    name, value, _t = winreg.EnumValue(key, i)
                except OSError:
                    break
                vals[name] = value
                i += 1
    except FileNotFoundError:
        pass
    return vals


def _reg_restore(key_path: str, snap: dict[int, dict[str, str] | None]) -> None:
    for label, flag in _REG_VIEWS:
        before = snap.get(label)
        if before is None:
            try:
                winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER, key_path, flag, 0)
            except OSError:
                pass
            continue
        access = winreg.KEY_READ | winreg.KEY_SET_VALUE | winreg.KEY_CREATE_SUB_KEY | flag
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, access) as key:
            current = _reg_read(key_path, flag)
            for name in current:
                if name not in before:
                    try:
                        winreg.DeleteValue(key, name)
                    except OSError:
                        pass
            for name, value in before.items():
                if current.get(name) != value:
                    winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def main() -> int:
    chrome_ud = winutil.default_chrome_user_data()
    src_ud = winutil.default_helium_user_data()
    helium_exe = winutil.helium_exe()
    if not chrome_ud.exists() or not src_ud.exists() or not helium_exe.exists():
        print("Chrome/Helium не найдены — проверка пропущена")
        return 2

    tmp = Path(tempfile.mkdtemp(prefix="hm_launch_"))
    proc: subprocess.Popen | None = None
    reg_key = prefs_mac.registry_settings_key("Default")
    reg_snapshot = _reg_snapshot(reg_key)
    try:
        helium_ud = tmp / "Helium User Data"
        print("Копирую основные файлы профиля Helium во временную папку…")
        _copy_helium_core(src_ud, helium_ud)
        target = helium_ud / "Default"
        _delete_reg_tree(winreg.HKEY_CURRENT_USER, TEST_REG_BASE)
        device_id = winutil.get_machine_sid()

        chrome_profiles = {p.dir_name: p for p in profiles.list_chrome_profiles(chrome_ud)}
        selected_names = ["Profile 2", "Profile 7"]
        selected = [chrome_profiles[n] for n in selected_names]

        # CSV для всех v20-паролей выбранных профилей
        ckey = winutil.os_crypt_key(chrome_ud / "Local State")
        recs, _ex = passwords.collect_chrome_logins(selected, ckey)
        v20 = [r for r in recs if r.status == "v20"]
        csv_path = tmp / "Chrome Passwords.csv"
        lines = ["name,url,username,password,note"]
        for i, r in enumerate(v20):
            url = r.row.get("origin_url") or r.row.get("signon_realm")
            user = (r.row.get("username_value") or "").replace('"', '""')
            lines.append(f'"site{i}",{url},{user},"LaunchPass!{i}",')
        lines.append('"CSV only",https://launch-only.example.org/login,launchuser,"LaunchOnly#1",note')
        csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")

        candidates, _info = extensions.discover_extensions(selected, target)
        chosen_ids = {c.id for c in candidates}
        print(
            f"Кандидатов расширений: {len(candidates)} "
            f"(магазин: {sum(1 for c in candidates if c.kind == 'webstore')}, "
            f"локальные: {sum(1 for c in candidates if c.kind == 'unpacked')})"
        )

        opts = migrate.MigrationOptions(
            source_profiles=selected_names,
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
        # Перенос пишет MAC в настоящую ветку PreferenceMACs (как при рабочем запуске);
        # в finally она возвращается к снимку, снятому до теста.
        report = migrate.run_migration(
            opts,
            chrome_ud=chrome_ud,
            helium_ud=helium_ud,
            backup_root=tmp / "backups",
            registry_base=winutil.HELIUM_REGISTRY_PATH,
            skip_process_check=True,
            device_id=device_id,
            log=lambda line: print("  ", line),
        )
        if not report.ok:
            print("ОШИБКА МИГРАЦИИ:", report.errors)
            return 1

        hkey = winutil.os_crypt_key(helium_ud / "Local State")
        ctx = prefs_mac.MacContext(hkey, device_id)

        def check_after(label: str) -> list[str]:
            problems: list[str] = []
            doc = _read_json(target / "Bookmarks")
            if doc.get("checksum") != bookmarks.compute_checksum(doc["roots"]):
                problems.append("checksum закладок не сходится")
            names = [c.get("name") for c in doc["roots"]["bookmark_bar"].get("children", [])]
            if "Из Chrome" not in names:
                problems.append("нет папки «Из Chrome»")
            con = sqlite3.connect(str(target / "Login Data"))
            try:
                rows = con.execute("SELECT origin_url, username_value, password_value FROM logins").fetchall()
            finally:
                con.close()
            if len(rows) < report.stats["passwords"]["inserted"]:
                problems.append(f"паролей стало меньше: {len(rows)}")
            for origin, user, blob in rows:
                if crypto.decrypt_blob(hkey, blob) is None:
                    problems.append(f"пароль не расшифровывается: {origin} / {user}")
            sp = _read_json(target / "Secure Preferences")
            settings = sp.get("extensions", {}).get("settings", {})
            ext_macs = (
                sp.get("protection", {}).get("macs", {}).get("extensions", {}).get("settings", {})
            )
            enc_map = (
                sp.get("protection", {})
                .get("macs", {})
                .get("extensions", {})
                .get("settings_encrypted_hash", {})
            )
            for eid in chosen_ids:
                entry = settings.get(eid)
                if entry is None:
                    problems.append(f"расширение {eid} исчезло из Secure Preferences")
                    continue
                path = f"extensions.settings.{eid}"
                if ext_macs.get(eid) != prefs_mac.compute_legacy_hmac(device_id, path, entry):
                    problems.append(f"HMAC расширения {eid} не совпадает после запуска")
                if ctx.decrypt_hash(enc_map.get(eid, "")) != prefs_mac.compute_plain_hash(
                    device_id, path, entry
                ):
                    problems.append(f"encrypted_hash расширения {eid} не совпадает после запуска")
            prot = sp.get("protection", {})
            macs = prot.get("macs", {})
            if prot.get("super_mac") != prefs_mac.compute_legacy_hmac(device_id, "", macs):
                problems.append("super_mac не совпадает")
            if ctx.decrypt_hash(prot.get("super_encrypted_hash", "")) != prefs_mac.compute_plain_hash(
                device_id, "", prefs_mac.filter_encrypted_hashes(macs)
            ):
                problems.append("super_encrypted_hash не совпадает")
            print(f"[{label}] проблем: {len(problems)}")
            for p in problems[:20]:
                print("   -", p)
            return problems

        before_problems = check_after("до запуска Helium")
        if before_problems:
            return 1

        # Запускаем настоящий Helium на временном профиле.
        port = PORT
        args = [
            str(helium_exe),
            f"--user-data-dir={helium_ud}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-gpu",
            f"--remote-debugging-port={port}",
            "--window-size=900,650",
            "about:blank",
        ]
        print("Запускаю Helium на временном профиле…")
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=creationflags)
        info = _wait_debug(time.time() + 30)
        if info is None:
            print("DevTools не ответил за 30 секунд; процесс жив:", proc.poll() is None)
            return 1
        print("Helium запустился:", info.get("Browser"), "|", info.get("User-Agent", "")[:90])

        # Даём расширениям и истории инициализироваться.
        time.sleep(5.0)
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2) as resp:
                pages = json.loads(resp.read().decode("utf-8"))
            print("Открытые страницы:", [p.get("url") for p in pages])
        except Exception as exc:
            print("Не удалось получить /json/list:", exc)

        # Вежливо закрываем только процессы нашего временного профиля.
        tree = _descendant_pids(proc.pid)
        _close_our_windows(tree)
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            print("Временный Helium не закрылся за 20 с — завершаю только его процессы")
            for pid in _descendant_pids(proc.pid):
                winutil.terminate_process(pid)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        time.sleep(1.5)
        # Подчищаем оставшиеся дочерние процессы именно этого запуска (crashpad и т. п.).
        leftover = _descendant_pids(proc.pid) - {proc.pid}
        if leftover and proc.poll() is None:
            for pid in leftover:
                winutil.terminate_process(pid)

        # Helium при выходе мог перезаписать Secure Preferences — проверяем ещё раз.
        after_problems = check_after("после запуска и закрытия Helium")
        # Внешние MAC в реестре для новых расширений тоже должны быть на месте.
        sp_after = _read_json(target / "Secure Preferences")
        settings_after = sp_after.get("extensions", {}).get("settings", {})
        for label, flag in _REG_VIEWS:
            vals = _reg_read(reg_key, flag)
            missing = [eid for eid in chosen_ids if eid not in vals]
            wrong = [
                eid
                for eid in chosen_ids
                if eid in vals
                and vals[eid]
                != prefs_mac.compute_registry_hmac(
                    device_id, f"extensions.settings.{eid}", settings_after.get(eid)
                )
            ]
            if missing or wrong:
                after_problems.append(
                    f"реестр ({label}-бит): нет значений для {missing}, неверные для {wrong}"
                )
        if after_problems:
            print("ПРОВЕРКА НЕ ПРОЙДЕНА")
            for p in after_problems:
                print("   -", p)
            return 1
        print("ПРОВЕРКА ПРОЙДЕНА: временный профиль Helium открылся, данные и MAC сохранились.")
        return 0
    finally:
        if proc is not None and proc.poll() is None:
            for pid in _descendant_pids(proc.pid):
                winutil.terminate_process(pid)
        _reg_restore(reg_key, reg_snapshot)
        _delete_reg_tree(winreg.HKEY_CURRENT_USER, TEST_REG_BASE)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
