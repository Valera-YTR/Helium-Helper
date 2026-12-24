"""Закладки Chromium: чтение, слияние, контрольная сумма MD5, запись."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

ROOT_ORDER = ("bookmark_bar", "other", "synced")


class BookmarksError(Exception):
    pass


def win_epoch_us() -> str:
    return str(int((time.time() + 11644473600) * 1_000_000))


def _update_checksum(md5, node: dict) -> None:
    md5.update(str(node.get("id", "")).encode("utf-8"))
    md5.update(str(node.get("name", "")).encode("utf-16-le"))
    if node.get("type") == "folder":
        md5.update(b"folder")
        for child in node.get("children", []) or []:
            _update_checksum(md5, child)
    else:
        md5.update(b"url")
        md5.update(str(node.get("url", "")).encode("utf-8"))


def compute_checksum(roots: dict) -> str:
    md5 = hashlib.md5()
    for key in ROOT_ORDER:
        node = roots.get(key)
        if node:
            _update_checksum(md5, node)
    return md5.hexdigest()


def load_bookmarks(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as exc:
        raise BookmarksError(f"не удалось прочитать {path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("roots"), dict):
        raise BookmarksError(f"файл {path} не является файлом закладок Chromium")
    return data


def load_source_bookmarks(profile_dir: Path) -> tuple[dict, Path] | None:
    """Return (document, path) preferring Bookmarks, falling back to Bookmarks.bak."""
    for name in ("Bookmarks", "Bookmarks.bak"):
        p = Path(profile_dir) / name
        if not p.exists():
            continue
        try:
            data = load_bookmarks(p)
        except BookmarksError:
            continue
        if _count_children(data.get("roots", {})) > 0:
            return data, p
    return None


def _count_children(roots: dict) -> int:
    total = 0
    for key in ROOT_ORDER:
        node = roots.get(key)
        if node:
            total += len(node.get("children", []) or [])
    return total


def count_bookmarks(doc: dict) -> tuple[int, int]:
    """Returns (folders, urls)."""
    folders = urls = 0

    def walk(node: dict) -> None:
        nonlocal folders, urls
        if node.get("type") == "folder":
            folders += 1
            for child in node.get("children", []) or []:
                walk(child)
        else:
            urls += 1

    for key in ROOT_ORDER:
        node = doc.get("roots", {}).get(key)
        if node:
            walk(node)
    return folders, urls


def _collect_urls(node: dict, out: set[str]) -> None:
    if node.get("type") == "url":
        url = node.get("url")
        if url:
            out.add(url)
    else:
        for child in node.get("children", []) or []:
            _collect_urls(child, out)


def _max_id(node: dict) -> int:
    best = 0
    try:
        best = int(node.get("id", 0))
    except (TypeError, ValueError):
        best = 0
    for child in node.get("children", []) or []:
        try:
            best = max(best, int(child.get("id", 0)))
        except (TypeError, ValueError):
            pass
        if child.get("type") == "folder":
            best = max(best, _max_id(child))
    return best


def default_document() -> dict:
    now = win_epoch_us()
    return {
        "checksum": "",
        "roots": {
            "bookmark_bar": {
                "children": [],
                "date_added": now,
                "date_last_used": "0",
                "date_modified": "0",
                "guid": "0bc5d13f-2cba-5d74-951f-3f233fe6c908",
                "id": "1",
                "name": "Панель закладок",
                "type": "folder",
            },
            "other": {
                "children": [],
                "date_added": now,
                "date_last_used": "0",
                "date_modified": "0",
                "guid": "82b081ec-3dd3-529c-8475-ab6c344590dd",
                "id": "2",
                "name": "Другие закладки",
                "type": "folder",
            },
            "synced": {
                "children": [],
                "date_added": now,
                "date_last_used": "0",
                "date_modified": "0",
                "guid": "4cf2e351-0e85-532b-bb37-df045d8f8d0f",
                "id": "3",
                "name": "Мобильные закладки",
                "type": "folder",
            },
        },
        "version": 1,
    }


@dataclass
class BookmarkMergeStats:
    added_urls: int = 0
    added_folders: int = 0
    skipped_duplicates: int = 0
    skipped_empty_sources: int = 0
    top_folder: str = ""
    source_details: list[str] = field(default_factory=list)


class _IdGen:
    def __init__(self, start: int):
        self.value = start

    def next(self) -> str:
        self.value += 1
        return str(self.value)


def _unique_name(base: str, existing: set[str]) -> str:
    if base not in existing:
        return base
    i = 2
    while f"{base} ({i})" in existing:
        i += 1
    return f"{base} ({i})"


def _transform_children(children: list[dict], ids: _IdGen, seen_urls: set[str], stats: BookmarkMergeStats) -> list[dict]:
    result: list[dict] = []
    now = win_epoch_us()
    for src in children or []:
        if src.get("type") == "url":
            url = src.get("url")
            if not url or url in seen_urls:
                stats.skipped_duplicates += 1
                continue
            seen_urls.add(url)
            result.append(
                {
                    "date_added": str(src.get("date_added") or now),
                    "date_last_used": str(src.get("date_last_used") or "0"),
                    "guid": str(uuid.uuid4()),
                    "id": ids.next(),
                    "name": str(src.get("name") or url),
                    "type": "url",
                    "url": url,
                }
            )
            stats.added_urls += 1
        elif src.get("type") == "folder":
            sub = _transform_children(src.get("children", []) or [], ids, seen_urls, stats)
            if not sub:
                stats.skipped_empty_sources += 1
                continue
            date_added = str(src.get("date_added") or now)
            result.append(
                {
                    "children": sub,
                    "date_added": date_added,
                    "date_last_used": str(src.get("date_last_used") or "0"),
                    "date_modified": str(src.get("date_modified") or date_added),
                    "guid": str(uuid.uuid4()),
                    "id": ids.next(),
                    "name": str(src.get("name") or "Папка"),
                    "type": "folder",
                }
            )
            stats.added_folders += 1
    return result


def merge_into_target(
    target: dict,
    sources: list[tuple[str, dict]],
    top_name: str = "Из Chrome",
) -> tuple[dict, BookmarkMergeStats]:
    """Merges source bookmark documents into target document (in place, checksum updated).

    Each source is (display_label, document).
    """
    roots = target.setdefault("roots", {})
    if not roots.get("bookmark_bar"):
        roots.update(default_document()["roots"])
    bar = roots["bookmark_bar"]
    bar_children = bar.setdefault("children", [])

    # Existing URLs anywhere in the target are treated as duplicates.
    seen_urls: set[str] = set()
    for key in ROOT_ORDER:
        node = roots.get(key)
        if node:
            _collect_urls(node, seen_urls)

    max_id = 0
    for key in ROOT_ORDER:
        node = roots.get(key)
        if node:
            max_id = max(max_id, _max_id(node))
    ids = _IdGen(max_id)

    stats = BookmarkMergeStats()
    multi = len(sources) > 1
    top_children: list[dict] = []
    used_names: set[str] = {str(c.get("name", "")) for c in bar_children}
    now = win_epoch_us()

    for label, src_doc in sources:
        before_urls = stats.added_urls
        before_folders = stats.added_folders
        src_roots = src_doc.get("roots", {}) or {}
        src_bar = src_roots.get("bookmark_bar") or {}
        src_other = src_roots.get("other") or {}
        src_synced = src_roots.get("synced") or {}

        items: list[dict] = []
        items.extend(_transform_children(src_bar.get("children", []) or [], ids, seen_urls, stats))

        other_children = _transform_children(src_other.get("children", []) or [], ids, seen_urls, stats)
        if other_children:
            items.append(
                {
                    "children": other_children,
                    "date_added": str(src_other.get("date_added") or now),
                    "date_last_used": "0",
                    "date_modified": now,
                    "guid": str(uuid.uuid4()),
                    "id": ids.next(),
                    "name": "Другие закладки",
                    "type": "folder",
                }
            )
            stats.added_folders += 1

        synced_children = _transform_children(src_synced.get("children", []) or [], ids, seen_urls, stats)
        if synced_children:
            items.append(
                {
                    "children": synced_children,
                    "date_added": str(src_synced.get("date_added") or now),
                    "date_last_used": "0",
                    "date_modified": now,
                    "guid": str(uuid.uuid4()),
                    "id": ids.next(),
                    "name": "Мобильные закладки",
                    "type": "folder",
                }
            )
            stats.added_folders += 1

        stats.source_details.append(
            f"{label}: +{stats.added_urls - before_urls} закладок, +{stats.added_folders - before_folders} папок"
        )
        if not items:
            continue

        if multi:
            name = _unique_name(label, used_names)
            used_names.add(name)
            top_children.append(
                {
                    "children": items,
                    "date_added": now,
                    "date_last_used": "0",
                    "date_modified": now,
                    "guid": str(uuid.uuid4()),
                    "id": ids.next(),
                    "name": name,
                    "type": "folder",
                }
            )
            stats.added_folders += 1
        else:
            top_children.extend(items)

    if not top_children:
        return target, stats

    folder_name = _unique_name(top_name, used_names)
    top_folder = {
        "children": top_children,
        "date_added": now,
        "date_last_used": "0",
        "date_modified": now,
        "guid": str(uuid.uuid4()),
        "id": ids.next(),
        "name": folder_name,
        "type": "folder",
    }
    stats.added_folders += 1
    stats.top_folder = folder_name
    bar_children.append(top_folder)
    bar["date_modified"] = now

    target["checksum"] = compute_checksum(roots)
    target["version"] = target.get("version", 1)
    return target, stats


def save_bookmarks_atomic(path: Path, doc: dict) -> None:
    path = Path(path)
    payload = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
    fd, tmp = tempfile.mkstemp(prefix="Bookmarks.tmp.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
