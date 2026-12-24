"""История посещений (History) и автозаполнение форм (Web Data → autofill)."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from . import sqlite_util
from .profiles import BrowserProfile


@dataclass
class HistoryStats:
    added_urls: int = 0
    added_visits: int = 0
    skipped_visits: int = 0
    profiles_used: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class AutofillStats:
    added: int = 0
    skipped: int = 0
    profiles_used: int = 0
    errors: list[str] = field(default_factory=list)


def merge_history(profiles: list[BrowserProfile], helium_profile_dir: Path) -> HistoryStats:
    stats = HistoryStats()
    target_path = Path(helium_profile_dir) / "History"
    if not target_path.exists():
        stats.errors.append("В профиле Helium нет файла History")
        return stats
    tcon = sqlite3.connect(str(target_path))
    try:
        tcols_urls = set(sqlite_util.column_names(tcon, "urls"))
        tcols_visits = set(sqlite_util.column_names(tcon, "visits"))
        has_visit_source = sqlite_util.table_exists(tcon, "visit_source")
        # Columns that must not reference ids from the source database.
        visit_forced = {
            "from_visit": 0,
            "external_referrer_url": "",
            "segment_id": 0,
            "incremented_omnibox_typed_score": 0,
            "opener_visit": 0,
            "originator_cache_guid": "",
            "originator_visit_id": 0,
            "originator_from_visit": 0,
            "originator_opener_visit": 0,
            "is_known_to_sync": 0,
            "consider_for_ntp_most_visited": 0,
            "visited_link_id": 0,
            "app_id": "",
        }
        visit_kept = {"visit_duration"}
        # Cache of target urls: url -> (id, visit_count, typed_count, last_visit_time, title)
        target_urls: dict[str, tuple[int, int, int, int, str]] = {}
        for r in tcon.execute("SELECT id, url, visit_count, typed_count, last_visit_time, title FROM urls"):
            target_urls[r[1]] = (r[0], r[2] or 0, r[3] or 0, r[4] or 0, r[5] or "")

        for profile in profiles:
            src_path = profile.path / "History"
            if not src_path.exists():
                continue
            try:
                with sqlite_util.open_db_copy(src_path) as scon:
                    if not sqlite_util.table_exists(scon, "urls") or not sqlite_util.table_exists(scon, "visits"):
                        continue
                    scols_urls = set(sqlite_util.column_names(scon, "urls"))
                    scols_visits = set(sqlite_util.column_names(scon, "visits"))
                    visit_cols = [
                        c for c in sqlite_util.column_names(scon, "visits")
                        if c in tcols_visits and c not in ("id", "url")
                    ]
                    urls = scon.execute(
                        "SELECT id, url, title, visit_count, typed_count, last_visit_time, hidden FROM urls WHERE url IS NOT NULL AND url != ''"
                    ).fetchall()
                    stats.profiles_used += 1
                    for u in urls:
                        src_url_id, url, title, visit_count, typed_count, last_visit_time, hidden = (
                            u[0], u[1], u[2] or "", u[3] or 0, u[4] or 0, u[5] or 0, u[6] or 0
                        )
                        if hidden:
                            continue
                        # Last visit time is required for Chromium's history UI.
                        if not last_visit_time:
                            row = scon.execute(
                                "SELECT MAX(visit_time) FROM visits WHERE url=?", (src_url_id,)
                            ).fetchone()
                            last_visit_time = (row[0] if row and row[0] else 0)
                        if not last_visit_time:
                            continue
                        target = target_urls.get(url)
                        existing_times: set[int] = set()
                        if target is not None:
                            tid = target[0]
                            existing_times = {
                                r[0] for r in tcon.execute("SELECT visit_time FROM visits WHERE url=?", (tid,))
                            }
                        visits = scon.execute(
                            "SELECT * FROM visits WHERE url=? ORDER BY visit_time", (src_url_id,)
                        ).fetchall()
                        new_visit_rows: list[dict] = []
                        for v in visits:
                            vd = dict(v)
                            vt = int(vd.get("visit_time") or 0)
                            if not vt or vt in existing_times:
                                stats.skipped_visits += 1
                                continue
                            existing_times.add(vt)
                            row_vals: dict = {}
                            for c in visit_cols:
                                if c in ("visit_time",):
                                    continue
                                if c in visit_forced:
                                    row_vals[c] = visit_forced[c]
                                elif c in visit_kept:
                                    val = vd.get(c)
                                    row_vals[c] = 0 if val is None else val
                                else:
                                    val = vd.get(c)
                                    if val is None:
                                        continue
                                    row_vals[c] = val
                            row_vals["visit_time"] = vt
                            # Drop CHAIN_START/CHAIN_END link markers: source visit ids are not copied.
                            transition = int(vd.get("transition") if vd.get("transition") is not None else 0)
                            row_vals["transition"] = transition & ~(0x10000000 | 0x20000000)
                            new_visit_rows.append(row_vals)
                        if not new_visit_rows:
                            continue
                        if target is None:
                            cur = tcon.execute(
                                "INSERT INTO urls (url, title, visit_count, typed_count, last_visit_time, hidden) VALUES (?, ?, 0, 0, 0, ?)",
                                (url, title[:2000] if title else "", 0),
                            )
                            tid = cur.lastrowid
                            target = (tid, 0, 0, 0, "")
                            target_urls[url] = target
                            stats.added_urls += 1
                        else:
                            tid = target[0]
                        added = 0
                        max_time = 0
                        for row_vals in new_visit_rows:
                            row_vals["url"] = tid
                            cols = list(row_vals.keys())
                            sql = (
                                f"INSERT INTO visits ({', '.join('[' + c + ']' for c in cols)}) "
                                f"VALUES ({', '.join('?' for _ in cols)})"
                            )
                            cur = tcon.execute(sql, [row_vals[c] for c in cols])
                            if has_visit_source:
                                tcon.execute(
                                    "INSERT OR IGNORE INTO visit_source (id, source) VALUES (?, 0)",
                                    (cur.lastrowid,),
                                )
                            added += 1
                            max_time = max(max_time, row_vals["visit_time"])
                        stats.added_visits += added
                        old_count, old_typed, old_last, old_title = target[1], target[2], target[3], target[4]
                        new_count = old_count + added
                        new_typed = min(new_count, old_typed + (typed_count if target[1] == 0 and target[3] == 0 else 0))
                        new_last = max(old_last, max_time)
                        new_title = old_title or title
                        tcon.execute(
                            "UPDATE urls SET visit_count=?, typed_count=?, last_visit_time=?, title=? WHERE id=?",
                            (new_count, new_typed, new_last, new_title[:2000], tid),
                        )
                        target_urls[url] = (tid, new_count, new_typed, new_last, new_title)
            except Exception as exc:
                stats.errors.append(f"{profile.dir_name}: {exc}")
        tcon.commit()
    finally:
        tcon.close()
    return stats


def merge_autofill(profiles: list[BrowserProfile], helium_profile_dir: Path) -> AutofillStats:
    stats = AutofillStats()
    target_path = Path(helium_profile_dir) / "Web Data"
    if not target_path.exists():
        stats.errors.append("В профиле Helium нет файла Web Data")
        return stats
    tcon = sqlite3.connect(str(target_path))
    try:
        if not sqlite_util.table_exists(tcon, "autofill"):
            stats.errors.append("В Web Data Helium нет таблицы autofill")
            return stats
        existing = {(r[0], r[1]) for r in tcon.execute("SELECT name, value FROM autofill")}
        for profile in profiles:
            src_path = profile.path / "Web Data"
            if not src_path.exists():
                continue
            try:
                with sqlite_util.open_db_copy(src_path) as scon:
                    if not sqlite_util.table_exists(scon, "autofill"):
                        continue
                    stats.profiles_used += 1
                    rows = scon.execute(
                        "SELECT name, value, value_lower, date_created, date_last_used, count FROM autofill"
                    ).fetchall()
                    for r in rows:
                        name, value = r[0], r[1]
                        if name is None or value is None:
                            continue
                        if (name, value) in existing:
                            stats.skipped += 1
                            continue
                        value_lower = r[2] if r[2] is not None else str(value).lower()
                        try:
                            tcon.execute(
                                "INSERT INTO autofill (name, value, value_lower, date_created, date_last_used, count) VALUES (?, ?, ?, ?, ?, ?)",
                                (name, value, value_lower, r[3] or 0, r[4] or 0, r[5] if r[5] is not None else 1),
                            )
                        except sqlite3.IntegrityError:
                            stats.skipped += 1
                            continue
                        existing.add((name, value))
                        stats.added += 1
            except Exception as exc:
                stats.errors.append(f"{profile.dir_name}: {exc}")
        tcon.commit()
    finally:
        tcon.close()
    return stats
