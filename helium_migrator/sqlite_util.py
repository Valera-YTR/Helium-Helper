"""Копирование SQLite-баз (включая WAL/SHM) для безопасного чтения."""
from __future__ import annotations

import shutil
import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path

SIDECARS = ("-wal", "-shm", "-journal")


def copy_db_to_temp(db_path: Path) -> tuple[Path, Path]:
    """Copies db + sidecar files into a new temp folder. Returns (db_copy, temp_dir)."""
    db_path = Path(db_path)
    tmp = Path(tempfile.mkdtemp(prefix="hm_db_"))
    dest = tmp / db_path.name
    shutil.copy2(db_path, dest)
    for suf in SIDECARS:
        side = Path(str(db_path) + suf)
        if side.exists():
            try:
                shutil.copy2(side, tmp / (db_path.name + suf))
            except OSError:
                pass
    return dest, tmp


@contextmanager
def open_db_copy(db_path: Path):
    """Read-only access to a consistent copy of a possibly locked browser database."""
    db_copy, tmp = copy_db_to_temp(db_path)
    con = sqlite3.connect(str(db_copy))
    con.row_factory = sqlite3.Row
    try:
        yield con
    finally:
        try:
            con.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def table_columns(con: sqlite3.Connection, table: str) -> list[sqlite3.Row]:
    return con.execute(f"PRAGMA table_info([{table}])").fetchall()


def column_names(con: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in table_columns(con, table)]


def table_exists(con: sqlite3.Connection, table: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None
