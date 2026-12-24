"""Шифрование Chromium (v10/v11) и разбор CSV-экспорта паролей Chrome."""
from __future__ import annotations

import csv
import os
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def decrypt_blob(key: bytes, blob: bytes) -> bytes | None:
    """Decrypts os_crypt 'v10'/'v11' blob (12-byte nonce + AES-256-GCM).

    Returns None for v20/App-Bound or undecryptable data.
    """
    if not blob or len(blob) < 3 + 12 + 16:
        return None
    if blob[:3] not in (b"v10", b"v11"):
        return None
    nonce = blob[3:15]
    ciphertext = blob[15:]
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, None)
    except Exception:
        return None


def encrypt_blob_v10(key: bytes, plaintext: bytes) -> bytes:
    nonce = os.urandom(12)
    return b"v10" + nonce + AESGCM(key).encrypt(nonce, plaintext, None)


def blob_scheme(blob: bytes | None) -> str:
    if not blob:
        return "empty"
    prefix = blob[:3]
    if prefix in (b"v10", b"v11"):
        return "v10"
    if prefix == b"v20":
        return "v20"
    return "unknown"


def find_chrome_csv_exports(directory: str | Path, limit: int = 25) -> list[dict]:
    """Finds recent CSV files in directory that parse as Chrome password exports.

    Returns list of {"path": Path, "rows": int, "mtime": float}, newest first.
    """
    directory = Path(directory)
    if not directory.is_dir():
        return []
    files: list[Path] = []
    try:
        for p in directory.glob("*.csv"):
            try:
                if p.is_file():
                    files.append(p)
            except OSError:
                continue
    except OSError:
        return []
    files.sort(key=lambda p: _safe_mtime(p), reverse=True)
    result: list[dict] = []
    for p in files[:limit]:
        try:
            rows = parse_chrome_csv(p)
        except Exception:
            continue
        result.append({"path": p, "rows": len(rows), "mtime": _safe_mtime(p)})
    return result


def _safe_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def parse_chrome_csv(path: str | Path) -> list[dict]:
    """Parses Chrome password export CSV (name,url,username,password,note)."""
    rows: list[dict] = []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        sample = f.read(4096)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = ","
        reader = csv.reader(f, delimiter=delimiter)
        try:
            header = next(reader)
        except StopIteration:
            return rows
        names = [h.strip().lower() for h in header]
        index = {name: i for i, name in enumerate(names)}
        if "url" not in index or "password" not in index:
            raise ValueError(
                "CSV не похож на экспорт паролей Chrome: нужны колонки url и password"
            )
        for raw in reader:
            if not raw or all(not cell.strip() for cell in raw):
                continue

            def get(name: str) -> str:
                i = index.get(name)
                if i is None or i >= len(raw):
                    return ""
                return raw[i]

            url = get("url").strip()
            password = get("password")
            username = get("username")
            if not url or not password:
                continue
            rows.append(
                {
                    "name": get("name"),
                    "url": url,
                    "username": username,
                    "password": password,
                    "note": get("note"),
                }
            )
    return rows
