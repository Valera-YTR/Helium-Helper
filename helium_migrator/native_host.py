"""Native messaging host расширения «Пароли Helium Helper».

Расширение внутри Helium не имеет доступа к файлу `Login Data`, поэтому
сохранение и обновление паролей из диалога «Сохранить пароль?» и из менеджера
расширения передаётся сюда. Хост работает с тем же `Login Data` профиля
Helium (v10 + DPAPI-ключ из `Local State`), что и встроенный менеджер паролей,
поэтому сохранённые пароли сразу доступны классическому автозаполнению Chrome
и видны в окне «Helium Helper — Пароли».

Пока Helium запущен, Chromium держит `Login Data` заблокированным для других
процессов, поэтому изменения сначала складываются в очередь (DPAPI-шифрованный
файл рядом с хостом), а отдельный фоновый процесс дописывает их в `Login Data`
сразу после закрытия браузера.

Протокол native messaging: 4 байта длины (little-endian) + JSON UTF-8.
Действия:
  ping       — проверка связи;
  check      — есть ли уже такая пара логин/пароль (exists) или есть запись
               с тем же сайтом и логином (action=update/new);
  save       — добавить или обновить одну запись;
  save-many  — то же для списка записей (импорт);
  remove     — удалить записи сайта с указанным логином.

Перед первой записью в Login Data создаётся резервная копия файла.
"""
from __future__ import annotations

import contextlib
import json
import msvcrt
import os
import sqlite3
import struct
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from . import migrate, paths, vault, winutil

HOST_NAME = "com.heliumhelper.passwords"
MAX_MESSAGE = 8 * 1024 * 1024
MAX_IMPORT = 5000
PENDING_FILENAME = "pending_sync.dat"
LOG_FILENAME = "pending_sync.log"
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000


def _read_message(stream) -> dict | None:
    raw = stream.read(4)
    if len(raw) < 4:
        return None
    (length,) = struct.unpack("<I", raw)
    if length <= 0 or length > MAX_MESSAGE:
        return None
    data = stream.read(length)
    if len(data) < length:
        return None
    try:
        obj = json.loads(data.decode("utf-8"))
    except Exception:
        return None
    return obj if isinstance(obj, dict) else None


def _write_message(stream, obj: dict) -> None:
    payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    stream.write(struct.pack("<I", len(payload)))
    stream.write(payload)
    stream.flush()


def _host_of(url: str) -> str:
    try:
        parts = urlsplit(str(url or "").strip())
        if parts.scheme.lower() not in ("http", "https"):
            return ""
        return (parts.hostname or "").lower()
    except Exception:
        return ""


def _host_matches(entry_url: str, page_host: str) -> bool:
    h = _host_of(entry_url)
    p = str(page_host or "").lower()
    if not h or not p:
        return False
    if h == p:
        return True
    if h.replace(".", "").isdigit() or ":" in h:
        return False
    return p.endswith("." + h)


def _profile_paths(config: dict | None = None) -> tuple[Path, Path, str]:
    cfg = config or {}
    ud_raw = cfg.get("helium_user_data") or os.environ.get("HELIUM_MIGRATOR_HELIUM_DIR")
    helium_ud = Path(ud_raw) if ud_raw else winutil.helium_user_data()
    profile = str(cfg.get("profile") or "Default")
    profile_dir = helium_ud / profile
    return helium_ud, profile_dir / "Login Data", profile


def _sync_queue_path(helium_ud: Path, config: dict | None = None) -> Path:
    raw = (config or {}).get("sync_queue")
    if raw:
        return Path(raw)
    return Path(helium_ud) / "HeliumHelper" / "PasswordExtensionHost" / PENDING_FILENAME


def _backup(profile_dir: Path, reason: str) -> None:
    try:
        vault.backup_login_data(migrate.default_backup_root(), profile_dir, reason)
    except Exception:
        # Резервная копия не должна отменять сохранение пароля пользователем.
        pass


def _log(config: dict | None, text: str) -> None:
    try:
        helium_ud, _, _ = _profile_paths(config)
        path = _sync_queue_path(helium_ud, config).with_name(LOG_FILENAME)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > 128 * 1024:
            path.write_text("", encoding="utf-8")
        with path.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
    except Exception:
        pass


def _normalize_username(raw) -> str:
    return str(raw or "").strip()[:512]


def _clean_password(raw) -> str:
    password = str(raw or "")
    if not password:
        raise vault.VaultError("Введите пароль.")
    if len(password) > 4096:
        raise vault.VaultError("Слишком длинный пароль.")
    return password


def _matching(entries: list[vault.VaultEntry], host: str, username: str | None = None):
    out = []
    for e in entries:
        if e.scheme != "v10" or e.password is None:
            continue
        if not _host_matches(e.origin_url or e.signon_realm, host):
            continue
        if username is not None and e.username != username:
            continue
        out.append(e)
    return out


# ------------------------------------------------------------------ очередь синхронизации

def _lock_path(queue_path: Path, suffix: str) -> Path:
    return queue_path.with_name(queue_path.name + suffix)


def _open_lock_file(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    f = open(lock_path, "a+b")
    if f.seek(0, os.SEEK_END) == 0:
        f.write(b"\0")
        f.flush()
    return f


def _try_lock_file(f, timeout: float) -> bool:
    deadline = time.time() + timeout
    while True:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            if time.time() >= deadline:
                return False
            time.sleep(0.05)


def _unlock_file(f) -> None:
    try:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass


@contextlib.contextmanager
def _queue_guard(queue_path: Path, timeout: float = 5.0):
    lock_file = _open_lock_file(_lock_path(queue_path, ".lock"))
    try:
        if not _try_lock_file(lock_file, timeout):
            raise vault.VaultError("Очередь синхронизации паролей занята.")
        try:
            yield
        finally:
            _unlock_file(lock_file)
    finally:
        lock_file.close()


@contextlib.contextmanager
def _worker_guard(queue_path: Path, timeout: float = 3.0):
    lock_file = _open_lock_file(_lock_path(queue_path, ".worker.lock"))
    got = False
    try:
        got = _try_lock_file(lock_file, timeout)
        yield got
    finally:
        if got:
            _unlock_file(lock_file)
        lock_file.close()


def _read_pending(queue_path: Path) -> list[dict]:
    if not queue_path.is_file():
        return []
    try:
        raw = queue_path.read_bytes()
        if not raw:
            return []
        decoded = winutil.dpapi_unprotect(raw)
        if not decoded:
            return []
        obj = json.loads(decoded.decode("utf-8"))
        items = obj.get("items") if isinstance(obj, dict) else None
        return [it for it in (items or []) if isinstance(it, dict)]
    except Exception:
        return []


def _write_pending(queue_path: Path, items: list[dict]) -> None:
    queue_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"version": 1, "items": items}, ensure_ascii=False).encode("utf-8")
    blob = winutil.dpapi_protect(payload)
    tmp = queue_path.with_name(queue_path.name + f".{os.getpid()}.tmp")
    tmp.write_bytes(blob)
    os.replace(tmp, queue_path)


def _spawn_worker(config: dict | None) -> bool:
    cfg_path = (config or {}).get("_config_path")
    if not cfg_path or not Path(cfg_path).is_file():
        return False
    if paths.is_frozen():
        root = Path(sys.executable).resolve().parent
        args = [sys.executable, "--config", str(cfg_path), "--flush-pending"]
    else:
        root = paths.resource_root()
        args = [
            sys.executable,
            "-X",
            "utf8",
            "-m",
            "helium_migrator.native_host",
            "--config",
            str(cfg_path),
            "--flush-pending",
        ]
    base_flags = (
        getattr(subprocess, "DETACHED_PROCESS", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    )
    for flags in (base_flags | _CREATE_BREAKAWAY_FROM_JOB, base_flags):
        try:
            subprocess.Popen(
                args,
                cwd=str(root),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=flags,
            )
            return True
        except OSError:
            continue
    return False


def _enqueue(config: dict | None, ops: list[dict]) -> int:
    """Добавляет операции в DPAPI-очередь и запускает фоновый синхронизатор."""
    if not ops:
        return 0
    helium_ud, _, _ = _profile_paths(config)
    queue_path = _sync_queue_path(helium_ud, config)
    now = int(time.time())
    new_items = [{"id": uuid.uuid4().hex, "ts": now, **op} for op in ops]
    with _queue_guard(queue_path):
        items = _read_pending(queue_path)
        items.extend(new_items)
        _write_pending(queue_path, items)
        count = len(items)
    _spawn_worker(config)
    return count


def _db_writable(db: Path, timeout: float = 0.25) -> bool:
    """Быстро проверяет, можно ли начать запись в Login Data (не заблокирован ли он Helium)."""
    try:
        con = sqlite3.connect(str(db), timeout=timeout)
    except sqlite3.Error:
        return False
    try:
        con.execute(f"PRAGMA busy_timeout = {int(timeout * 1000)}")
        con.execute("BEGIN IMMEDIATE")
        con.rollback()
        return True
    except sqlite3.Error:
        return False
    finally:
        con.close()


def _is_locked_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    if isinstance(exc, sqlite3.OperationalError) and ("locked" in text or "busy" in text):
        return True
    return isinstance(exc, vault.VaultError) and (
        "занят" in text or "locked" in text or "busy" in text
    )


# ------------------------------------------------------------------ операции с Login Data

def _check(db: Path, key: bytes | None, host: str, username: str, password: str) -> dict:
    if key is None:
        raise vault.VaultError("Не удалось получить ключ шифрования Helium из Local State.")
    entries = vault.load_entries(db, key)
    same = _matching(entries, host)
    exact = next(
        (e for e in same if e.username == username and e.password == password), None
    )
    if exact is not None:
        return {"exists": True, "action": "exists"}
    existing = next((e for e in same if e.username == username), None)
    return {"exists": False, "action": "update" if existing is not None else "new"}


def _save_one(
    db: Path, key: bytes, url: str, username: str, password: str, backed: list[bool]
) -> dict:
    clean_url = vault.normalize_url(url)
    host = _host_of(clean_url)
    username = _normalize_username(username)
    password = _clean_password(password)
    entries = vault.load_entries(db, key)
    same = _matching(entries, host)
    exact = next(
        (e for e in same if e.username == username and e.password == password), None
    )
    if exact is not None:
        return {"action": "exists", "host": host, "username": username}
    existing = next((e for e in same if e.username == username), None)
    if not backed[0]:
        _backup(db.parent, "native_host")
        backed[0] = True
    if existing is not None:
        vault.update_entry(db, key, existing.id, clean_url, username, password)
        return {"action": "updated", "host": host, "username": username}
    vault.add_entry(db, key, clean_url, username, password)
    return {"action": "saved", "host": host, "username": username}


def _remove_direct(
    db: Path, key: bytes, host: str, username: str, backed: list[bool] | None = None
) -> int:
    entries = vault.load_entries(db, key)
    targets = [e for e in _matching(entries, host, username) if e.id]
    if not targets:
        return 0
    if backed is None:
        _backup(db.parent, "native_host_remove")
    elif not backed[0]:
        _backup(db.parent, "native_host_remove")
        backed[0] = True
    removed = 0
    for e in targets:
        try:
            if vault.delete_entry(db, e.id):
                removed += 1
        except Exception as exc:
            if _is_locked_error(exc):
                raise
    return removed


def _apply_pending_item(
    db: Path, key: bytes, item: dict, backed: list[bool]
) -> dict:
    op = item.get("op")
    if op == "save":
        return _save_one(
            db,
            key,
            str(item.get("url") or ""),
            str(item.get("username") or ""),
            str(item.get("password") or ""),
            backed,
        )
    if op == "remove":
        clean_url = vault.normalize_url(str(item.get("url") or ""))
        host = _host_of(clean_url)
        username = _normalize_username(item.get("username"))
        return {"removed": _remove_direct(db, key, host, username, backed)}
    raise vault.VaultError(f"Неизвестная операция очереди: {op}")


def flush_pending(config: dict | None = None, max_seconds: float | None = None) -> dict:
    """Дописывает очередь в Login Data, как только браузер отпустит файл."""
    helium_ud, db, _profile = _profile_paths(config)
    queue_path = _sync_queue_path(helium_ud, config)
    stats = {"ok": True, "applied": 0, "failed": 0, "waited": False}
    if not queue_path.is_file():
        return stats
    with _worker_guard(queue_path, timeout=3.0) as got:
        if not got:
            return {**stats, "already_running": True}
        if not db.is_file():
            _log(config, "очередь не обработана: Login Data не найден")
            return {**stats, "ok": False, "error": "Login Data не найден"}
        try:
            key = vault.helium_key(helium_ud)
        except Exception as exc:
            _log(config, f"очередь не обработана: {exc}")
            return {**stats, "ok": False, "error": str(exc)}
        backed = [False]
        started = time.time()
        while True:
            if max_seconds is not None and time.time() - started >= max_seconds:
                break
            with _queue_guard(queue_path):
                items = _read_pending(queue_path)
            if not items:
                break
            item = items[0]
            try:
                if not _db_writable(db, 0.25):
                    stats["waited"] = True
                    time.sleep(0.75)
                    continue
                _apply_pending_item(db, key, item, backed)
                stats["applied"] += 1
            except Exception as exc:
                if _is_locked_error(exc) or not _db_writable(db, 0.05):
                    stats["waited"] = True
                    time.sleep(0.75)
                    continue
                stats["failed"] += 1
                _log(config, f"операция {item.get('op')} пропущена: {exc}")
            with _queue_guard(queue_path):
                cur = _read_pending(queue_path)
                cur = [it for it in cur if it.get("id") != item.get("id")]
                if cur:
                    _write_pending(queue_path, cur)
                else:
                    try:
                        queue_path.unlink(missing_ok=True)
                    except OSError:
                        pass
        if stats["applied"] or stats["failed"]:
            _log(
                config,
                f"очередь: применено {stats['applied']}, пропущено {stats['failed']}",
            )
        return stats


# ------------------------------------------------------------------ обработка сообщений

def handle_message(msg: dict, config: dict | None = None) -> dict:
    action = str(msg.get("action") or "")
    helium_ud, db, profile = _profile_paths(config)
    queue_path = _sync_queue_path(helium_ud, config)
    if action == "ping":
        pending = len(_read_pending(queue_path)) if queue_path.is_file() else 0
        if pending:
            _spawn_worker(config)
        return {
            "ok": True,
            "name": HOST_NAME,
            "profile": profile,
            "db": str(db),
            "db_exists": db.is_file(),
            "pending": pending,
        }
    if not db.is_file():
        raise vault.VaultError("Файл Login Data профиля Helium не найден.")
    key = vault.helium_key(helium_ud)

    if action == "check":
        clean_url = vault.normalize_url(str(msg.get("url") or ""))
        host = _host_of(clean_url)
        username = _normalize_username(msg.get("username"))
        password = _clean_password(msg.get("password"))
        return {"ok": True, **_check(db, key, host, username, password)}

    if action == "save":
        clean_url = vault.normalize_url(str(msg.get("url") or ""))
        host = _host_of(clean_url)
        username = _normalize_username(msg.get("username"))
        password = _clean_password(msg.get("password"))
        queued_op = {
            "op": "save",
            "url": clean_url,
            "username": username,
            "password": password,
        }
        if not _db_writable(db):
            _enqueue(config, [queued_op])
            return {
                "ok": True,
                "action": "queued",
                "queued": True,
                "host": host,
                "username": username,
            }
        try:
            out = _save_one(db, key, clean_url, username, password, [False])
            return {"ok": True, "queued": False, **out}
        except Exception as exc:
            if not _is_locked_error(exc):
                raise
            _enqueue(config, [queued_op])
            return {
                "ok": True,
                "action": "queued",
                "queued": True,
                "host": host,
                "username": username,
            }

    if action == "save-many":
        items = msg.get("entries")
        if not isinstance(items, list):
            items = []
        stats: dict = {
            "saved": 0,
            "updated": 0,
            "exists": 0,
            "failed": 0,
            "queued": 0,
            "errors": [],
        }
        valid: list[tuple[str, str, str]] = []
        for item in items[:MAX_IMPORT]:
            if not isinstance(item, dict):
                stats["failed"] += 1
                continue
            try:
                clean_url = vault.normalize_url(str(item.get("url") or ""))
                username = _normalize_username(item.get("username"))
                password = _clean_password(item.get("password"))
                valid.append((clean_url, username, password))
            except Exception as exc:
                stats["failed"] += 1
                if len(stats["errors"]) < 5:
                    stats["errors"].append(str(exc))
        if not valid:
            stats["ok"] = True
            return stats
        if not _db_writable(db):
            ops = [
                {"op": "save", "url": u, "username": n, "password": p}
                for u, n, p in valid
            ]
            _enqueue(config, ops)
            stats["queued"] = len(ops)
            stats["ok"] = True
            return stats
        backed = [False]
        for i, (clean_url, username, password) in enumerate(valid):
            try:
                out = _save_one(db, key, clean_url, username, password, backed)
                stats[out["action"]] = stats.get(out["action"], 0) + 1
            except Exception as exc:
                if _is_locked_error(exc):
                    ops = [
                        {"op": "save", "url": u, "username": n, "password": p}
                        for u, n, p in valid[i:]
                    ]
                    _enqueue(config, ops)
                    stats["queued"] = len(ops)
                    break
                stats["failed"] += 1
                if len(stats["errors"]) < 5:
                    stats["errors"].append(str(exc))
        stats["ok"] = True
        return stats

    if action == "remove":
        clean_url = vault.normalize_url(str(msg.get("url") or ""))
        host = _host_of(clean_url)
        username = _normalize_username(msg.get("username"))
        queued_op = {"op": "remove", "url": clean_url, "username": username}
        if not _db_writable(db):
            _enqueue(config, [queued_op])
            return {"ok": True, "queued": True, "removed": 0}
        try:
            removed = _remove_direct(db, key, host, username)
            return {"ok": True, "queued": False, "removed": removed}
        except Exception as exc:
            if not _is_locked_error(exc):
                raise
            _enqueue(config, [queued_op])
            return {"ok": True, "queued": True, "removed": 0}

    return {"ok": False, "error": f"Неизвестное действие: {action}"}


def _parse_args(argv: list[str]) -> tuple[str | None, dict]:
    config_path = None
    profile = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--config" and i + 1 < len(argv):
            config_path = argv[i + 1]
            i += 2
            continue
        if a == "--profile" and i + 1 < len(argv):
            profile = argv[i + 1]
            i += 2
            continue
        i += 1
    cfg: dict = {}
    if config_path:
        resolved = Path(config_path).resolve()
        try:
            loaded = json.loads(resolved.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg = loaded
        except Exception:
            cfg = {}
        cfg["_config_path"] = str(resolved)
    if profile:
        cfg["profile"] = profile
    return config_path, cfg


def main(argv: list[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    _config_path, cfg = _parse_args(args)
    if "--flush-pending" in args:
        flush_pending(cfg)
        return 0
    # Если в конфиге не указан путь к данным Helium, берём его из окружения
    # или из стандартного расположения (актуально для временных тестовых копий).
    msg = _read_message(sys.stdin.buffer)
    if msg is None:
        return 0
    try:
        response = handle_message(msg, cfg)
    except Exception as exc:  # noqa: BLE001 - любая ошибка должна вернуться расширению
        response = {"ok": False, "error": str(exc)}
    _write_message(sys.stdout.buffer, response)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
