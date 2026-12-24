"""Собственный менеджер паролей для Helium.

Работает напрямую с локальным хранилищем профиля Helium (`Login Data`) — тем же,
которое использует встроенное автозаполнение Chromium. Формат стабилен и не зависит
от версии браузера: ключ шифрования лежит в `Local State` (защищён Windows DPAPI),
пароли — blob'ы v10 (AES-256-GCM). Поэтому записи, добавленные нашей программой,
подхватываются Helium сразу и продолжают работать после его обновлений.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from . import crypto, passwords, sqlite_util, winutil
from .profiles import BrowserProfile

LOGIN_DB_NAME = "Login Data"


class VaultError(Exception):
    """Понятная пользователю ошибка работы с хранилищем паролей."""


@dataclass
class VaultEntry:
    id: int
    origin_url: str
    action_url: str
    signon_realm: str
    username: str
    password: str | None
    scheme: str  # v10 | v20 | unknown | failed | locked | empty
    date_created: int = 0
    date_modified: int = 0
    times_used: int = 0
    date_last_used: int = 0

    @property
    def display_url(self) -> str:
        return self.origin_url or self.signon_realm or "—"

    @property
    def display_host(self) -> str:
        raw = self.display_url
        try:
            parts = urlsplit(raw if "://" in raw else f"https://{raw}")
            host = parts.netloc or parts.path or raw
            return host.lower()
        except Exception:
            return raw

    @property
    def display_site(self) -> str:
        raw = self.display_url
        try:
            parts = urlsplit(raw if "://" in raw else f"https://{raw}")
            netloc = parts.netloc or raw
            if parts.path and parts.path != "/":
                return netloc + parts.path
            return netloc
        except Exception:
            return raw


def login_db_path(profile: BrowserProfile) -> Path:
    return Path(profile.path) / LOGIN_DB_NAME


def helium_key(helium_ud: Path) -> bytes:
    local_state = Path(helium_ud) / "Local State"
    if not local_state.exists():
        raise VaultError("Не найден Local State Helium — ключ шифрования недоступен.")
    try:
        return winutil.os_crypt_key(local_state)
    except Exception as exc:
        raise VaultError(f"Не удалось получить ключ шифрования Helium: {exc}") from exc


def normalize_url(url: str) -> str:
    """Проверяет и нормализует адрес сайта для сохранения в Login Data."""
    raw = (url or "").strip()
    if not raw:
        raise VaultError("Укажите адрес сайта, например https://example.com")
    if any(ch.isspace() for ch in raw):
        raise VaultError("Адрес сайта не должен содержать пробелы.")
    if "://" not in raw:
        raw = "https://" + raw
    try:
        parts = urlsplit(raw)
    except ValueError as exc:
        raise VaultError("Некорректный адрес сайта.") from exc
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise VaultError("Адрес должен начинаться с http:// или https://")
    netloc = (parts.netloc or "").lower()
    if not netloc:
        raise VaultError("Укажите корректный адрес сайта, например https://example.com")
    path = parts.path or ""
    if path == "/":
        path = ""
    return urlunsplit((scheme, netloc, path, parts.query, ""))


def _decode_blob(blob: bytes | None, key: bytes | None) -> tuple[str | None, str]:
    if not blob:
        return None, "empty"
    scheme = crypto.blob_scheme(blob)
    if scheme != "v10":
        return None, scheme
    if key is None:
        return None, "locked"
    dec = crypto.decrypt_blob(key, blob)
    if dec is None:
        return None, "failed"
    return dec.decode("utf-8", errors="replace"), "v10"


def load_entries(db_path: Path, key: bytes | None) -> list[VaultEntry]:
    """Читает записи из Login Data (через временную копию, можно при запущенном Helium)."""
    db_path = Path(db_path)
    if not db_path.exists():
        return []
    entries: list[VaultEntry] = []
    with sqlite_util.open_db_copy(db_path) as con:
        if not sqlite_util.table_exists(con, "logins"):
            return []
        rows = con.execute("SELECT * FROM logins").fetchall()
    for raw in rows:
        row = dict(raw)
        if row.get("blacklisted_by_user"):
            continue
        blob = row.get("password_value")
        plain, scheme = _decode_blob(blob, key)
        if plain is None and scheme == "empty":
            continue
        try:
            entry_id = int(row.get("id") or 0)
        except (TypeError, ValueError):
            entry_id = 0
        entries.append(
            VaultEntry(
                id=entry_id,
                origin_url=str(row.get("origin_url") or ""),
                action_url=str(row.get("action_url") or ""),
                signon_realm=str(row.get("signon_realm") or ""),
                username=str(row.get("username_value") or ""),
                password=plain,
                scheme=scheme,
                date_created=int(row.get("date_created") or 0),
                date_modified=int(row.get("date_password_modified") or row.get("date_created") or 0),
                times_used=int(row.get("times_used") or 0),
                date_last_used=int(row.get("date_last_used") or 0),
            )
        )
    entries.sort(key=lambda e: (e.display_host.lower(), e.display_site.lower(), e.username.lower()))
    return entries


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path = Path(db_path)
    if not db_path.exists():
        raise VaultError("Не найден файл Login Data профиля Helium. Запустите Helium один раз, чтобы он его создал.")
    try:
        con = sqlite3.connect(str(db_path), timeout=4)
        con.execute("PRAGMA busy_timeout = 4000")
    except sqlite3.Error as exc:
        raise VaultError(f"Не удалось открыть Login Data: {exc}") from exc
    if not sqlite_util.table_exists(con, "logins"):
        con.close()
        raise VaultError("В Login Data нет таблицы logins.")
    return con


def _existing_keys(con: sqlite3.Connection, exclude_id: int | None = None) -> set[tuple[str, str]]:
    keys: set[tuple[str, str]] = set()
    for rec in con.execute(
        "SELECT id, origin_url, signon_realm, username_value FROM logins"
    ).fetchall():
        if exclude_id is not None and int(rec[0] or 0) == int(exclude_id):
            continue
        username = rec[3] or ""
        origin = rec[1] or ""
        realm = rec[2] or ""
        if origin:
            keys.add((passwords._norm_url(origin), username))
        if realm:
            keys.add((passwords._norm_url(realm), username))
    return keys


def _check_duplicate(
    con: sqlite3.Connection, url: str, username: str, exclude_id: int | None = None
) -> None:
    keys = _existing_keys(con, exclude_id)
    for candidate in (url, passwords._default_realm(url)):
        if (passwords._norm_url(candidate), username) in keys:
            raise VaultError("Пароль для этого сайта и логина уже сохранён.")


def add_entry(
    db_path: Path, key: bytes, url: str, username: str, password: str
) -> int:
    """Добавляет новую запись. Возвращает id строки."""
    clean_url = normalize_url(url)
    username = (username or "").strip()
    if not password:
        raise VaultError("Введите пароль.")
    con = _connect(db_path)
    try:
        _check_duplicate(con, clean_url, username)
        cols = sqlite_util.column_names(con, "logins")
        now = passwords.win_epoch_us()
        values = {
            "origin_url": clean_url,
            "action_url": clean_url,
            "username_element": passwords._COLUMN_DEFAULTS["username_element"],
            "username_value": username,
            "password_element": passwords._COLUMN_DEFAULTS["password_element"],
            "password_value": crypto.encrypt_blob_v10(key, password.encode("utf-8")),
            "submit_element": passwords._COLUMN_DEFAULTS["submit_element"],
            "signon_realm": passwords._default_realm(clean_url),
            "date_created": now,
            "blacklisted_by_user": 0,
            "scheme": 0,
            "password_type": 0,
            "times_used": 0,
            "form_data": None,
            "display_name": "",
            "icon_url": "",
            "federation_url": "",
            "skip_zero_click": 1,
            "generation_upload_status": 0,
            "possible_username_pairs": None,
            "date_last_used": 0,
            "moving_blocked_for": None,
            "date_password_modified": now,
            "sender_email": None,
            "sender_name": None,
            "date_received": None,
            "sharing_notification_displayed": 0,
            "keychain_identifier": None,
            "sender_profile_image_url": None,
            "date_last_filled": 0,
            "actor_login_approved": 0,
        }
        use_cols = [c for c in cols if c in values and c != "id"]
        if not use_cols or "origin_url" not in use_cols or "password_value" not in use_cols:
            raise VaultError("Неожиданная схема таблицы logins — запись не может быть добавлена.")
        sql = (
            f"INSERT INTO logins ({', '.join('[' + c + ']' for c in use_cols)}) "
            f"VALUES ({', '.join('?' for _ in use_cols)})"
        )
        try:
            cur = con.execute(sql, [values[c] for c in use_cols])
            new_id = int(cur.lastrowid)
            row = con.execute("SELECT password_value FROM logins WHERE id=?", (new_id,)).fetchone()
            if not row or crypto.decrypt_blob(key, row[0]) != password.encode("utf-8"):
                con.rollback()
                raise VaultError("Не удалось проверить шифрование новой записи.")
            con.commit()
            return new_id
        except sqlite3.IntegrityError as exc:
            con.rollback()
            raise VaultError("Пароль для этого сайта и логина уже сохранён.") from exc
        except sqlite3.OperationalError as exc:
            con.rollback()
            if "locked" in str(exc).lower():
                raise VaultError("Файл Login Data занят — закройте Helium и повторите.") from exc
            raise VaultError(f"Ошибка записи Login Data: {exc}") from exc
    finally:
        con.close()


def update_entry(
    db_path: Path, key: bytes, entry_id: int, url: str, username: str, password: str
) -> None:
    """Изменяет существующую запись по id."""
    clean_url = normalize_url(url)
    username = (username or "").strip()
    if not password:
        raise VaultError("Введите пароль.")
    con = _connect(db_path)
    try:
        row = con.execute(
            "SELECT id, origin_url, action_url, signon_realm, username_value FROM logins WHERE id=?",
            (int(entry_id),),
        ).fetchone()
        if row is None:
            raise VaultError("Запись не найдена — возможно, она уже удалена. Обновите список.")
        _check_duplicate(con, clean_url, username, exclude_id=int(entry_id))
        cols = sqlite_util.column_names(con, "logins")
        old_origin = str(row[1] or "")
        old_action = str(row[2] or "")
        url_changed = passwords._norm_url(clean_url) != passwords._norm_url(old_origin)
        action_url = clean_url if (not old_action or url_changed) else old_action
        now = passwords.win_epoch_us()
        updates = {
            "origin_url": clean_url,
            "action_url": action_url,
            "signon_realm": passwords._default_realm(clean_url),
            "username_value": username,
            "password_value": crypto.encrypt_blob_v10(key, password.encode("utf-8")),
            "date_password_modified": now,
        }
        use = [(c, v) for c, v in updates.items() if c in cols]
        if not any(c == "password_value" for c, _ in use):
            raise VaultError("Неожиданная схема таблицы logins — запись не может быть изменена.")
        sql = f"UPDATE logins SET {', '.join('[' + c + '] = ?' for c, _ in use)} WHERE id = ?"
        try:
            con.execute(sql, [v for _, v in use] + [int(entry_id)])
            check = con.execute(
                "SELECT password_value FROM logins WHERE id=?", (int(entry_id),)
            ).fetchone()
            if not check or crypto.decrypt_blob(key, check[0]) != password.encode("utf-8"):
                con.rollback()
                raise VaultError("Не удалось проверить шифрование записи.")
            con.commit()
        except sqlite3.IntegrityError as exc:
            con.rollback()
            raise VaultError("Пароль для этого сайта и логина уже сохранён.") from exc
        except sqlite3.OperationalError as exc:
            con.rollback()
            if "locked" in str(exc).lower():
                raise VaultError("Файл Login Data занят — закройте Helium и повторите.") from exc
            raise VaultError(f"Ошибка записи Login Data: {exc}") from exc
    finally:
        con.close()


def delete_entry(db_path: Path, entry_id: int) -> bool:
    con = _connect(db_path)
    try:
        try:
            cur = con.execute("DELETE FROM logins WHERE id=?", (int(entry_id),))
            con.commit()
            return cur.rowcount > 0
        except sqlite3.OperationalError as exc:
            con.rollback()
            if "locked" in str(exc).lower():
                raise VaultError("Файл Login Data занят — закройте Helium и повторите.") from exc
            raise VaultError(f"Ошибка записи Login Data: {exc}") from exc
    finally:
        con.close()


def import_csv(db_path: Path, key: bytes, csv_path: str | Path) -> passwords.PasswordInsertStats:
    """Импортирует CSV-экспорт паролей Chrome в Login Data Helium."""
    try:
        rows = crypto.parse_chrome_csv(csv_path)
    except Exception as exc:
        raise VaultError(f"Не удалось прочитать CSV: {exc}") from exc
    records: list[passwords.LoginRecord] = []
    passwords.merge_csv_records(records, rows)
    if not records:
        raise VaultError("В CSV не найдено записей с URL и паролем.")
    try:
        stats = passwords.insert_helium_logins(Path(db_path), records, key)
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower():
            raise VaultError("Файл Login Data занят — закройте Helium и повторите.") from exc
        raise VaultError(f"Не удалось импортировать пароли: {exc}") from exc
    if stats.failed and not stats.inserted and not stats.skipped_existing:
        detail = stats.errors[0] if stats.errors else "неизвестная ошибка"
        if "locked" in detail.lower():
            raise VaultError("Файл Login Data занят — закройте Helium и повторите.")
        raise VaultError(f"Не удалось импортировать пароли: {detail}")
    return stats


def generate_password(length: int = 20) -> str:
    """Генерирует стойкий пароль (без неоднозначных символов)."""
    length = max(12, min(64, int(length)))
    upper = "ABCDEFGHJKLMNPQRSTUVWXYZ"
    lower = "abcdefghijkmnopqrstuvwxyz"
    digits = "23456789"
    symbols = "!@#$%^&*-_=+?"
    pools = [upper, lower, digits, symbols]
    chars = [secrets.choice(pool) for pool in pools]
    alphabet = "".join(pools)
    chars += [secrets.choice(alphabet) for _ in range(length - len(chars))]
    rng = secrets.SystemRandom()
    rng.shuffle(chars)
    return "".join(chars)


def format_us(ts_us: int) -> str:
    """Win-время (микросекунды с 1601) → локальная дата и время."""
    if not ts_us:
        return "—"
    try:
        unix = ts_us / 1_000_000.0 - 11644473600.0
        return datetime.fromtimestamp(unix).strftime("%d.%m.%Y %H:%M")
    except Exception:
        return "—"


def backup_login_data(backup_root: Path, profile_dir: Path, reason: str) -> Path:
    """Лёгкая резервная копия только Login Data перед изменением паролей."""
    backup_root = Path(backup_root)
    backup_root.mkdir(parents=True, exist_ok=True)
    profile_dir = Path(profile_dir)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = f"{stamp}_Helium_{profile_dir.name}_passwords"
    dest = backup_root / base
    i = 2
    while dest.exists():
        dest = backup_root / f"{base}_{i}"
        i += 1
    (dest / "profile").mkdir(parents=True)
    src = profile_dir / LOGIN_DB_NAME
    copied: list[str] = []
    for candidate in [src] + [Path(str(src) + suf) for suf in ("-wal", "-shm", "-journal")]:
        if candidate.exists() and candidate.is_file():
            target = dest / "profile" / candidate.name
            target.write_bytes(candidate.read_bytes())
            copied.append(candidate.name)
    meta = {
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "helium_profile": str(profile_dir),
        "reason": reason,
        "files": copied,
    }
    (dest / "backup_info.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return dest
