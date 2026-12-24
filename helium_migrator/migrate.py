"""Оркестратор миграции: резервная копия → закладки → пароли → расширения → история → автозаполнение."""
from __future__ import annotations

import json
import os
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import backup, bookmarks, crypto, extensions, history, passwords, prefs_mac, paths, winutil
from .profiles import BrowserProfile, list_chrome_profiles, list_helium_profiles


class MigrationError(Exception):
    pass


@dataclass
class MigrationOptions:
    source_profiles: list[str]
    target_profile: str
    bookmarks: bool = True
    passwords: bool = True
    csv_path: str | None = None
    extensions: bool = True
    extension_ids: set[str] | None = None
    extension_data: bool = True
    history: bool = True
    autofill: bool = True
    top_folder_name: str = "Из Chrome"


@dataclass
class MigrationReport:
    ok: bool = True
    backup_dir: str = ""
    messages: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


def default_backup_root() -> Path:
    override = os.environ.get("HELIUM_MIGRATOR_BACKUP_DIR")
    if override:
        return Path(override)
    return paths.app_root() / "backups"


def run_migration(
    options: MigrationOptions,
    chrome_ud: Path | None = None,
    helium_ud: Path | None = None,
    backup_root: Path | None = None,
    registry_base: str | None = None,
    log: Callable[[str], None] | None = None,
    progress: Callable[[int, int], None] | None = None,
    skip_process_check: bool = False,
    device_id: str | None = None,
) -> MigrationReport:
    chrome_ud = Path(chrome_ud) if chrome_ud else winutil.chrome_user_data()
    helium_ud = Path(helium_ud) if helium_ud else winutil.helium_user_data()
    backup_root = Path(backup_root) if backup_root else default_backup_root()
    if registry_base is None:
        registry_base = os.environ.get("HELIUM_MIGRATOR_REGISTRY_BASE", winutil.HELIUM_REGISTRY_PATH)

    report = MigrationReport()

    def emit(msg: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        report.messages.append(line)
        if log:
            log(line)

    if not skip_process_check:
        running = winutil.find_helium_processes()
        if running:
            raise MigrationError(
                "Helium запущен. Для записи данных его нужно закрыть (кнопка «Закрыть Helium»)."
            )

    if not chrome_ud.exists():
        raise MigrationError(f"Не найдена папка данных Chrome: {chrome_ud}")
    if not helium_ud.exists():
        raise MigrationError(f"Не найдена папка данных Helium: {helium_ud}")

    chrome_profiles = {p.dir_name: p for p in list_chrome_profiles(chrome_ud)}
    helium_profiles = {p.dir_name: p for p in list_helium_profiles(helium_ud)}
    selected_profiles: list[BrowserProfile] = []
    for name in options.source_profiles:
        if name not in chrome_profiles:
            raise MigrationError(f"Профиль Chrome «{name}» не найден")
        selected_profiles.append(chrome_profiles[name])
    if not selected_profiles:
        raise MigrationError("Не выбран ни один профиль Chrome")
    if options.target_profile not in helium_profiles:
        raise MigrationError(f"Профиль Helium «{options.target_profile}» не найден")
    target = helium_profiles[options.target_profile]

    stages: list[tuple[str, bool]] = [
        ("bookmarks", options.bookmarks),
        ("passwords", options.passwords),
        ("extensions", options.extensions),
        ("history", options.history),
        ("autofill", options.autofill),
    ]
    enabled_count = sum(1 for _n, on in stages if on)
    done = 0

    def stage_done() -> None:
        nonlocal done
        done += 1
        if progress:
            progress(done, max(enabled_count, 1))

    # ---- keys
    try:
        helium_key = winutil.os_crypt_key(helium_ud / "Local State")
    except Exception as exc:
        raise MigrationError(f"Не удалось получить ключ шифрования Helium: {exc}") from exc
    chrome_key: bytes | None = None
    try:
        chrome_key = winutil.os_crypt_key(chrome_ud / "Local State")
    except Exception as exc:
        emit(f"Внимание: не удалось получить ключ Chrome ({exc}); пароли v10 расшифровать не получится.")

    device_id = device_id if device_id is not None else winutil.get_machine_sid()
    ctx = prefs_mac.MacContext(helium_key, device_id)

    emit(f"Источник: Chrome — {chrome_ud}")
    emit("Профили Chrome: " + ", ".join(p.label for p in selected_profiles))
    emit(f"Цель: Helium — {target.path} ({target.label})")

    # ---- backup
    backup_dir = backup.create_backup(
        backup_root,
        helium_ud,
        target.path,
        info={
            "source_profiles": [p.dir_name for p in selected_profiles],
            "target_profile": target.dir_name,
            "options": {
                "bookmarks": options.bookmarks,
                "passwords": options.passwords,
                "csv": bool(options.csv_path),
                "extensions": options.extensions,
                "extension_data": options.extension_data,
                "history": options.history,
                "autofill": options.autofill,
            },
        },
    )
    report.backup_dir = str(backup_dir)
    emit(f"Резервная копия: {backup_dir}")

    # ---- bookmarks
    if options.bookmarks:
        emit("— Закладки —")
        try:
            target_file = target.path / "Bookmarks"
            if target_file.exists():
                target_doc = bookmarks.load_bookmarks(target_file)
            else:
                target_doc = bookmarks.default_document()
            sources: list[tuple[str, dict]] = []
            for prof in selected_profiles:
                loaded = bookmarks.load_source_bookmarks(prof.path)
                if loaded is None:
                    emit(f"  {prof.label}: файл закладок не найден или пуст — пропуск")
                    continue
                doc, src_path = loaded
                sources.append((prof.display_name or prof.dir_name, doc))
                emit(f"  {prof.label}: источник {src_path.name}")
            if not sources:
                emit("  Закладок для переноса не найдено.")
                report.stats["bookmarks"] = {"added_urls": 0, "added_folders": 0}
            else:
                target_doc, st = bookmarks.merge_into_target(
                    target_doc, sources, top_name=options.top_folder_name
                )
                if st.top_folder:
                    bookmarks.save_bookmarks_atomic(target_file, target_doc)
                    # Verify checksum of what we are about to keep on disk.
                    check_doc = bookmarks.load_bookmarks(target_file)
                    if check_doc.get("checksum") != bookmarks.compute_checksum(check_doc["roots"]):
                        raise bookmarks.BookmarksError("Контрольная сумма закладок после записи не сошлась")
                    for line in st.source_details:
                        emit("  " + line)
                    emit(
                        f"  Создана папка «{st.top_folder}»: добавлено закладок {st.added_urls}, папок {st.added_folders}; "
                        f"пропущено дубликатов {st.skipped_duplicates}."
                    )
                    report.stats["bookmarks"] = {
                        "added_urls": st.added_urls,
                        "added_folders": st.added_folders,
                        "skipped_duplicates": st.skipped_duplicates,
                        "top_folder": st.top_folder,
                    }
                else:
                    emit(
                        f"  Новых закладок нет (все уже есть в Helium); пропущено дубликатов: {st.skipped_duplicates}."
                    )
                    report.stats["bookmarks"] = {
                        "added_urls": 0,
                        "added_folders": 0,
                        "skipped_duplicates": st.skipped_duplicates,
                    }
        except Exception as exc:
            report.ok = False
            report.errors.append(f"bookmarks: {exc}")
            emit(f"  Ошибка раздела «Закладки»: {exc}")
            report.stats["bookmarks_traceback"] = traceback.format_exc()
        stage_done()

    # ---- passwords
    if options.passwords:
        emit("— Пароли —")
        try:
            if not chrome_key:
                emit("  Ключ Chrome недоступен: будут перенесены только пароли из CSV (если выбран).")
            records, ex = passwords.collect_chrome_logins(selected_profiles, chrome_key)
            emit(
                f"  В базах Chrome найдено записей с паролями: {ex.unique} "
                f"(расшифровано v10: {ex.decrypted}, v20: {ex.v20}, ошибок: {ex.failed + ex.unknown})."
            )
            csv_stats = None
            if options.csv_path:
                try:
                    csv_rows = crypto.parse_chrome_csv(options.csv_path)
                    csv_stats = passwords.merge_csv_records(records, csv_rows)
                    emit(
                        f"  CSV: строк {len(csv_rows)}, сопоставлено с базой {csv_stats['matched'] - csv_stats['appended']}, "
                        f"новых из CSV {csv_stats['appended']}."
                    )
                except Exception as exc:
                    emit(f"  Не удалось прочитать CSV ({exc}); продолжаю без CSV.")
                    report.ok = False
                    report.errors.append(f"csv: {exc}")
            target_login_db = target.path / "Login Data"
            ins = passwords.insert_helium_logins(target_login_db, records, helium_key)
            emit(
                f"  Записано в Helium: {ins.inserted} (из базы Chrome: {ins.inserted_from_db}, из CSV: {ins.inserted_from_csv} "
                f"[в т.ч. только из CSV: {ins.inserted_csv_only}]); проверено расшифровкой: {ins.verified}."
            )
            if ins.skipped_existing:
                emit(f"  Пропущено (уже есть в Helium): {ins.skipped_existing}.")
            if ins.failed:
                emit(f"  Не удалось записать: {ins.failed}.")
            for e in ins.errors[:5]:
                emit(f"  {e}")
            if ins.remaining_v20:
                emit(
                    f"  ВНИМАНИЕ: {ins.remaining_v20} паролей Chrome зашифрованы через v20 (App-Bound) и не расшифрованы. "
                    "Экспортируйте пароли из Chrome (chrome://password-manager/settings → «Экспорт паролей», потребуется Windows Hello), "
                    "выберите полученный CSV-файл в программе и запустите миграцию паролей ещё раз."
                )
            if ins.remaining_failed:
                emit(f"  Не расшифровано по другим причинам: {ins.remaining_failed}.")
            report.stats["passwords"] = {
                "found": ex.unique,
                "decrypted_v10": ex.decrypted,
                "v20": ex.v20,
                "csv": csv_stats,
                "inserted": ins.inserted,
                "inserted_from_db": ins.inserted_from_db,
                "inserted_from_csv": ins.inserted_from_csv,
                "inserted_csv_only": ins.inserted_csv_only,
                "skipped_existing": ins.skipped_existing,
                "verified": ins.verified,
                "remaining_v20": ins.remaining_v20,
                "remaining_failed": ins.remaining_failed,
            }
            if ins.errors:
                report.stats["password_errors"] = ins.errors[:10]
        except Exception as exc:
            report.ok = False
            report.errors.append(f"passwords: {exc}")
            emit(f"  Ошибка раздела «Пароли»: {exc}")
            report.stats["passwords_traceback"] = traceback.format_exc()
        stage_done()

    # ---- extensions
    if options.extensions:
        emit("— Расширения —")
        try:
            candidates, info = extensions.discover_extensions(selected_profiles, target.path)
            if info["skipped_installed"]:
                emit(f"  Уже установлены в Helium и пропущены ({len(info['skipped_installed'])}): "
                     + "; ".join(sorted(set(info["skipped_installed"]))))
            for w in info["warnings"]:
                emit(f"  Предупреждение: {w}")
            if options.extension_ids is not None:
                chosen = [c for c in candidates if c.id in options.extension_ids]
            else:
                chosen = candidates
            emit(f"  Выбрано расширений к переносу: {len(chosen)}.")
            sp_path = target.path / "Secure Preferences"
            if sp_path.exists():
                try:
                    sp_before = json.loads(sp_path.read_text(encoding="utf-8"))
                    old_problems = prefs_mac.validate_secure_prefs(sp_before, ctx, check_all=True)
                    if old_problems:
                        emit(f"  Предупреждение: в исходном Secure Preferences Helium есть расхождения MAC: {len(old_problems)} "
                             f"(например: {old_problems[0]}). Новые записи будут добавлены с корректными MAC.")
                except Exception:
                    pass

            built: dict[str, dict] = {}
            details: list[dict] = []
            errors: list[str] = []
            for cand in chosen:
                try:
                    source_entry = cand.entry_by_profile[cand.primary_profile]
                    entry = extensions.build_helium_entry(cand, source_entry)
                    if cand.kind == "webstore":
                        extensions.copy_extension_files(cand, target.path)
                    data_dirs = 0
                    if options.extension_data:
                        src_dirs = [p.path for p in selected_profiles if p.dir_name in cand.sources]
                        data_dirs, data_errs = extensions.copy_extension_data(cand.id, src_dirs, target.path)
                        for de in data_errs:
                            emit(f"  Предупреждение (данные {cand.name}): {de}")
                    built[cand.id] = entry
                    details.append(
                        {"id": cand.id, "name": cand.name, "version": cand.version, "kind": cand.kind,
                         "location": cand.location, "data_dirs": data_dirs}
                    )
                    emit(f"  + {cand.name} {cand.version} [{cand.kind_label}] ({cand.id})"
                         + (f", данных: {data_dirs}" if data_dirs else ""))
                    for w in cand.warnings:
                        emit(f"    {w}")
                except Exception as exc:
                    errors.append(f"{cand.name} ({cand.id}): {exc}")
                    emit(f"  ! Ошибка расширения {cand.name} ({cand.id}): {exc}")

            if built:
                reg_errors = extensions.apply_extensions_to_helium(
                    target.path,
                    target.dir_name,
                    built,
                    ctx,
                    registry_base=registry_base if registry_base else None,
                )
                emit(f"  Зарегистрировано в Secure Preferences (с обновлением MAC): {len(built)}.")
                if registry_base:
                    emit("  MAC для реестра HKCU записаны.")
                else:
                    emit("  Запись MAC в реестр отключена настройкой.")
                for re_err in reg_errors:
                    emit(f"  Предупреждение: {re_err}")
                    report.ok = False
                    report.errors.append(f"registry: {re_err}")
                    errors.append(re_err)
            if errors:
                report.ok = False
                report.errors.extend(f"extension: {e}" for e in errors)
            report.stats["extensions"] = {
                "candidates": len(candidates),
                "chosen": len(chosen),
                "added": len(built),
                "skipped_installed": sorted(set(info["skipped_installed"])),
                "warnings": info["warnings"],
                "details": details,
                "errors": errors,
            }
        except Exception as exc:
            report.ok = False
            report.errors.append(f"extensions: {exc}")
            emit(f"  Ошибка раздела «Расширения»: {exc}")
            report.stats["extensions_traceback"] = traceback.format_exc()
        stage_done()

    # ---- history
    if options.history:
        emit("— История посещений —")
        try:
            hs = history.merge_history(selected_profiles, target.path)
            emit(
                f"  Добавлено адресов: {hs.added_urls}, посещений: {hs.added_visits}; пропущено уже имеющихся посещений: {hs.skipped_visits}."
            )
            for e in hs.errors:
                emit(f"  Ошибка: {e}")
                report.ok = False
                report.errors.append(f"history: {e}")
            report.stats["history"] = {
                "added_urls": hs.added_urls,
                "added_visits": hs.added_visits,
                "skipped_visits": hs.skipped_visits,
                "errors": hs.errors,
            }
        except Exception as exc:
            report.ok = False
            report.errors.append(f"history: {exc}")
            emit(f"  Ошибка раздела «История»: {exc}")
            report.stats["history_traceback"] = traceback.format_exc()
        stage_done()

    # ---- autofill
    if options.autofill:
        emit("— Автозаполнение форм —")
        try:
            aus = history.merge_autofill(selected_profiles, target.path)
            emit(f"  Добавлено записей: {aus.added}; пропущено дубликатов: {aus.skipped}.")
            for e in aus.errors:
                emit(f"  Ошибка: {e}")
                report.ok = False
                report.errors.append(f"autofill: {e}")
            report.stats["autofill"] = {"added": aus.added, "skipped": aus.skipped, "errors": aus.errors}
        except Exception as exc:
            report.ok = False
            report.errors.append(f"autofill: {exc}")
            emit(f"  Ошибка раздела «Автозаполнение»: {exc}")
            report.stats["autofill_traceback"] = traceback.format_exc()
        stage_done()

    emit("Готово." if report.ok else "Завершено с ошибками — подробности выше.")
    return report
