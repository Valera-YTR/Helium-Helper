"""Пароли Chrome → Helium.

Chrome шифрует пароли двумя способами:
  * v10/v11 — ключ os_crypt из Local State, защищённый DPAPI: расшифровывается напрямую;
  * v20     — App-Bound Encryption: без внедрения в процесс Chrome не расшифровывается.
              Для них используется официальный CSV-экспорт из chrome://password-manager/settings.
Helium умеет читать v10, поэтому в его Login Data пароли записываются заново
зашифрованными ключом Helium (v10 + AES-256-GCM).
"""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from . import crypto, sqlite_util
from .profiles import BrowserProfile

LOGIN_DB_NAMES = ("Login Data", "Login Data For Account")


def win_epoch_us() -> int:
    return int((time.time() + 11644473600) * 1_000_000)


def _norm_url(url: str | None) -> str:
    if not url:
        return ""
    u = url.strip()
    parts = urlsplit(u)
    if parts.scheme and parts.netloc:
        u = f"{parts.scheme.lower()}://{parts.netloc.lower()}{parts.path or ''}"
        if parts.query:
            u += "?" + parts.query
    return u.rstrip("/")


def _origin(url: str | None) -> str:
    if not url:
        return ""
    parts = urlsplit(url.strip())
    if parts.scheme and parts.netloc:
        return f"{parts.scheme.lower()}://{parts.netloc.lower()}"
    return ""


def _default_realm(url: str | None) -> str:
    if not url:
        return ""
    parts = urlsplit(url.strip())
    if parts.scheme and parts.netloc:
        return f"{parts.scheme.lower()}://{parts.netloc.lower()}/"
    return url


@dataclass
class LoginRecord:
    row: dict
    plaintext: str | None
    status: str  # v10 | csv | csv_only | v20 | failed | unknown
    source_profile: str = ""
    source_db: str = ""


@dataclass
class ExtractStats:
    raw_rows: int = 0
    real_rows: int = 0
    unique: int = 0
    decrypted: int = 0
    v20: int = 0
    failed: int = 0
    unknown: int = 0
    db_missing: int = 0


@dataclass
class PasswordInsertStats:
    inserted: int = 0
    inserted_from_db: int = 0
    inserted_from_csv: int = 0
    inserted_csv_only: int = 0
    skipped_existing: int = 0
    skipped_no_plaintext: int = 0
    failed: int = 0
    verified: int = 0
    remaining_v20: int = 0
    remaining_failed: int = 0
    errors: list[str] = field(default_factory=list)


def read_profile_logins(profile: BrowserProfile, chrome_key: bytes | None) -> tuple[list[LoginRecord], ExtractStats]:
    records: list[LoginRecord] = []
    stats = ExtractStats()
    for db_name in LOGIN_DB_NAMES:
        db_path = profile.path / db_name
        if not db_path.exists():
            continue
        try:
            with sqlite_util.open_db_copy(db_path) as con:
                if not sqlite_util.table_exists(con, "logins"):
                    continue
                rows = con.execute("SELECT * FROM logins").fetchall()
        except Exception:
            stats.db_missing += 1
            continue
        for raw in rows:
            stats.raw_rows += 1
            row = dict(raw)
            if row.get("blacklisted_by_user"):
                continue
            blob = row.get("password_value")
            if not blob:
                continue
            stats.real_rows += 1
            scheme = crypto.blob_scheme(blob)
            plaintext: str | None = None
            if scheme == "v10":
                if chrome_key:
                    dec = crypto.decrypt_blob(chrome_key, blob)
                    if dec is not None:
                        try:
                            plaintext = dec.decode("utf-8")
                        except UnicodeDecodeError:
                            plaintext = dec.decode("utf-8", errors="replace")
                status = "v10" if plaintext is not None else "failed"
            elif scheme == "v20":
                status = "v20"
            else:
                status = "unknown"
            records.append(
                LoginRecord(
                    row=row,
                    plaintext=plaintext,
                    status=status,
                    source_profile=profile.dir_name,
                    source_db=db_name,
                )
            )
    # Deduplicate inside a profile (account DB + local DB): prefer decrypted entry.
    merged: dict[tuple[str, str], LoginRecord] = {}
    order: list[tuple[str, str]] = []
    for rec in records:
        key = (rec.row.get("origin_url") or rec.row.get("signon_realm") or "", rec.row.get("username_value") or "")
        if key not in merged:
            merged[key] = rec
            order.append(key)
        else:
            old = merged[key]
            if old.plaintext is None and rec.plaintext is not None:
                old.plaintext = rec.plaintext
                old.status = rec.status
                old.row = rec.row
                old.source_db = rec.source_db
    result = [merged[k] for k in order]
    stats.unique = len(result)
    stats.decrypted = sum(1 for r in result if r.plaintext is not None and r.status == "v10")
    stats.v20 = sum(1 for r in result if r.status == "v20")
    stats.failed = sum(1 for r in result if r.status == "failed")
    stats.unknown = sum(1 for r in result if r.status == "unknown")
    return result, stats


def collect_chrome_logins(profiles: list[BrowserProfile], chrome_key: bytes | None) -> tuple[list[LoginRecord], ExtractStats]:
    """Collects and deduplicates logins across selected Chrome profiles."""
    total = ExtractStats()
    merged: dict[tuple[str, str], LoginRecord] = {}
    order: list[tuple[str, str]] = []
    for profile in profiles:
        recs, st = read_profile_logins(profile, chrome_key)
        total.raw_rows += st.raw_rows
        total.real_rows += st.real_rows
        total.db_missing += st.db_missing
        for rec in recs:
            key = (rec.row.get("origin_url") or rec.row.get("signon_realm") or "", rec.row.get("username_value") or "")
            if key not in merged:
                merged[key] = rec
                order.append(key)
            else:
                old = merged[key]
                if old.plaintext is None and rec.plaintext is not None:
                    old.plaintext = rec.plaintext
                    old.status = rec.status
                    old.row = rec.row
                    old.source_profile = rec.source_profile
                    old.source_db = rec.source_db
    result = [merged[k] for k in order]
    total.unique = len(result)
    total.decrypted = sum(1 for r in result if r.plaintext is not None and r.status == "v10")
    total.v20 = sum(1 for r in result if r.status == "v20")
    total.failed = sum(1 for r in result if r.status == "failed")
    total.unknown = sum(1 for r in result if r.status == "unknown")
    return result, total


def merge_csv_records(records: list[LoginRecord], csv_rows: list[dict]) -> dict:
    """Fills plaintexts for records from CSV and appends CSV-only records. Returns stats."""
    csv_used = [False] * len(csv_rows)
    matched = 0
    for rec in records:
        if rec.plaintext is not None:
            continue
        row = rec.row
        origin = row.get("origin_url") or row.get("signon_realm") or ""
        action = row.get("action_url") or ""
        realm = row.get("signon_realm") or ""
        username = row.get("username_value") or ""
        cand_exact = {_norm_url(origin), _norm_url(action), _norm_url(realm)}
        cand_origin = {_origin(origin), _origin(action), _origin(realm)}
        best = -1
        for i, c in enumerate(csv_rows):
            if csv_used[i]:
                continue
            if (c.get("username") or "") != username:
                continue
            cu = _norm_url(c.get("url"))
            if cu in cand_exact or _origin(c.get("url")) in cand_origin and _origin(c.get("url")) != "":
                best = i
                break
        if best >= 0:
            csv_used[best] = True
            rec.plaintext = csv_rows[best].get("password") or ""
            rec.status = "csv"
            matched += 1

    existing_keys = {
        (_norm_url(r.row.get("origin_url") or r.row.get("signon_realm")), r.row.get("username_value") or "")
        for r in records
    }
    now = win_epoch_us()
    appended = 0
    for i, c in enumerate(csv_rows):
        if csv_used[i]:
            continue
        url = (c.get("url") or "").strip()
        username = c.get("username") or ""
        password = c.get("password") or ""
        if not url or not password:
            continue
        key = (_norm_url(url), username)
        if key in existing_keys:
            continue
        existing_keys.add(key)
        row = {
            "origin_url": url,
            "action_url": url,
            "username_element": "username",
            "username_value": username,
            "password_element": "password",
            "submit_element": "",
            "signon_realm": _default_realm(url),
            "date_created": now,
            "blacklisted_by_user": 0,
            "scheme": 0,
            "password_type": 0,
            "times_used": 0,
            "display_name": "",
            "icon_url": "",
            "federation_url": "",
            "skip_zero_click": 1,
            "generation_upload_status": 0,
            "date_last_used": 0,
            "date_password_modified": now,
            "date_last_filled": 0,
            "actor_login_approved": 0,
        }
        records.append(
            LoginRecord(row=row, plaintext=password, status="csv_only", source_db="CSV")
        )
        appended += 1
        matched += 1
    return {"matched": matched, "appended": appended}


_COLUMN_DEFAULTS = {
    "username_element": "username",
    "password_element": "password",
    "submit_element": "",
    "scheme": 0,
    "times_used": 0,
    "display_name": "",
    "icon_url": "",
    "federation_url": "",
    "skip_zero_click": 1,
    "generation_upload_status": 0,
    "date_last_used": 0,
    "date_last_filled": 0,
    "actor_login_approved": 0,
    "sharing_notification_displayed": 0,
}


def insert_helium_logins(
    login_db_path: Path, records: list[LoginRecord], helium_key: bytes
) -> PasswordInsertStats:
    stats = PasswordInsertStats()
    login_db_path = Path(login_db_path)
    if not login_db_path.exists():
        stats.errors.append(f"Не найден файл {login_db_path}")
        return stats
    con = sqlite3.connect(str(login_db_path))
    try:
        cols = sqlite_util.column_names(con, "logins")
        if not cols:
            stats.errors.append("В Login Data Helium нет таблицы logins")
            return stats
        existing = con.execute(
            "SELECT origin_url, username_value, signon_realm FROM logins"
        ).fetchall()
        existing_keys = {
            (_norm_url(o), u or "") for o, u, _r in existing
        } | {(_norm_url(r), u or "") for _o, u, r in existing}
        now = win_epoch_us()
        inserted_ids: list[tuple[int, str]] = []
        for rec in records:
            if rec.plaintext is None:
                stats.skipped_no_plaintext += 1
                continue
            row = rec.row
            origin = row.get("origin_url") or row.get("signon_realm") or ""
            username = row.get("username_value") or ""
            realm = row.get("signon_realm") or _default_realm(origin)
            key = (_norm_url(origin), username)
            key_realm = (_norm_url(realm), username)
            if key in existing_keys or key_realm in existing_keys:
                stats.skipped_existing += 1
                continue
            date_created = int(row.get("date_created") or now)
            values = {
                "origin_url": origin,
                "action_url": row.get("action_url") or origin,
                "username_element": row.get("username_element", _COLUMN_DEFAULTS["username_element"]),
                "username_value": username,
                "password_element": row.get("password_element", _COLUMN_DEFAULTS["password_element"]),
                "password_value": crypto.encrypt_blob_v10(helium_key, rec.plaintext.encode("utf-8")),
                "submit_element": row.get("submit_element", ""),
                "signon_realm": realm,
                "date_created": date_created,
                "blacklisted_by_user": 0,
                "scheme": row.get("scheme") if row.get("scheme") is not None else 0,
                "password_type": row.get("password_type") if row.get("password_type") is not None else 0,
                "times_used": row.get("times_used") if row.get("times_used") is not None else 0,
                "form_data": None,
                "display_name": row.get("display_name") or "",
                "icon_url": row.get("icon_url") or "",
                "federation_url": row.get("federation_url") or "",
                "skip_zero_click": row.get("skip_zero_click") if row.get("skip_zero_click") is not None else 1,
                "generation_upload_status": 0,
                "possible_username_pairs": None,
                "date_last_used": int(row.get("date_last_used") or 0),
                "moving_blocked_for": None,
                "date_password_modified": int(row.get("date_password_modified") or date_created),
                "sender_email": None,
                "sender_name": None,
                "date_received": None,
                "sharing_notification_displayed": 0,
                "keychain_identifier": None,
                "sender_profile_image_url": None,
                "date_last_filled": int(row.get("date_last_filled") or 0),
                "actor_login_approved": 0,
            }
            use_cols = [c for c in cols if c in values and c != "id"]
            sql = f"INSERT INTO logins ({', '.join('[' + c + ']' for c in use_cols)}) VALUES ({', '.join('?' for _ in use_cols)})"
            try:
                cur = con.execute(sql, [values[c] for c in use_cols])
            except sqlite3.IntegrityError:
                stats.skipped_existing += 1
                continue
            except Exception as exc:
                stats.failed += 1
                stats.errors.append(f"{origin}: {exc}")
                continue
            existing_keys.add(key)
            existing_keys.add(key_realm)
            inserted_ids.append((cur.lastrowid, rec.plaintext))
            stats.inserted += 1
            if rec.status == "csv_only":
                stats.inserted_csv_only += 1
                stats.inserted_from_csv += 1
            elif rec.status == "csv":
                stats.inserted_from_csv += 1
            else:
                stats.inserted_from_db += 1
        con.commit()

        # Verify that inserted passwords are decryptable with Helium's key.
        for row_id, plaintext in inserted_ids:
            r = con.execute("SELECT password_value FROM logins WHERE id=?", (row_id,)).fetchone()
            if r and r[0]:
                dec = crypto.decrypt_blob(helium_key, r[0])
                if dec is not None and dec.decode("utf-8", errors="replace") == plaintext:
                    stats.verified += 1
    finally:
        con.close()

    stats.remaining_v20 = sum(1 for r in records if r.plaintext is None and r.status == "v20")
    stats.remaining_failed = sum(1 for r in records if r.plaintext is None and r.status == "failed")
    return stats
