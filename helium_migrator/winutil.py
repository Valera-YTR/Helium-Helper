"""Windows helpers: paths, DPAPI, machine SID, process and registry utilities."""
from __future__ import annotations

import base64
import ctypes
import json
import os
import time
from ctypes import wintypes
from pathlib import Path
from typing import Iterable

HELIUM_REGISTRY_PATH = r"Software\imput\Helium"
CHROME_REGISTRY_PATH = r"Software\Google\Chrome"

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_TERMINATE = 0x0001
TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
WM_CLOSE = 0x0010


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


# ---------------------------------------------------------------- paths

def local_appdata() -> Path:
    return Path(os.environ["LOCALAPPDATA"])


def default_chrome_user_data() -> Path:
    return local_appdata() / "Google" / "Chrome" / "User Data"


def default_helium_user_data() -> Path:
    return local_appdata() / "imput" / "Helium" / "User Data"


def chrome_user_data() -> Path:
    override = os.environ.get("HELIUM_MIGRATOR_CHROME_DIR")
    return Path(override) if override else default_chrome_user_data()


def helium_user_data() -> Path:
    override = os.environ.get("HELIUM_MIGRATOR_HELIUM_DIR")
    return Path(override) if override else default_helium_user_data()


def helium_application_dir() -> Path:
    """Real Helium install directory (not affected by test overrides)."""
    override = os.environ.get("HELIUM_MIGRATOR_HELIUM_APP_DIR")
    if override:
        return Path(override)
    return default_helium_user_data().parent / "Application"


def helium_exe() -> Path:
    app = helium_application_dir()
    for name in ("chrome.exe", "helium.exe"):
        p = app / name
        if p.exists():
            return p
    return app / "chrome.exe"


def chrome_exe() -> Path | None:
    override = os.environ.get("HELIUM_MIGRATOR_CHROME_EXE")
    candidates = []
    if override:
        candidates.append(Path(override))
    for env in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            candidates.append(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe")
    for p in candidates:
        if p.exists():
            return p
    return None


# ---------------------------------------------------------------- DPAPI

def dpapi_protect(data: bytes) -> bytes:
    """Шифрует данные средствами Windows DPAPI (текущий пользователь)."""
    if not data:
        return b""
    buf = ctypes.create_string_buffer(data, len(data))
    data_in = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    data_out = _DATA_BLOB()
    # CRYPTPROTECT_UI_FORBIDDEN = 0x1
    ok = _crypt32.CryptProtectData(
        ctypes.byref(data_in), None, None, None, None, 0x1, ctypes.byref(data_out)
    )
    if not ok:
        raise OSError("DPAPI не смог зашифровать данные")
    try:
        return ctypes.string_at(data_out.pbData, data_out.cbData)
    finally:
        _kernel32.LocalFree(data_out.pbData)


def dpapi_unprotect(blob: bytes) -> bytes | None:
    if not blob:
        return None
    buf = ctypes.create_string_buffer(blob, len(blob))
    data_in = _DATA_BLOB(len(blob), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    data_out = _DATA_BLOB()
    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(data_in), None, None, None, None, 0, ctypes.byref(data_out)
    )
    if not ok:
        return None
    try:
        return ctypes.string_at(data_out.pbData, data_out.cbData)
    finally:
        _kernel32.LocalFree(data_out.pbData)


def os_crypt_key(local_state_path: Path) -> bytes:
    """Extract the legacy DPAPI-protected os_crypt key (32 bytes)."""
    state = json.loads(Path(local_state_path).read_text(encoding="utf-8"))
    b64 = state.get("os_crypt", {}).get("encrypted_key")
    if not b64:
        raise ValueError("В Local State нет os_crypt.encrypted_key")
    raw = base64.b64decode(b64)
    if raw[:5] != b"DPAPI":
        raise ValueError("Неожиданный формат os_crypt.encrypted_key")
    key = dpapi_unprotect(raw[5:])
    if not key:
        raise ValueError("DPAPI не смог расшифровать ключ os_crypt")
    return key


# ---------------------------------------------------------------- machine SID

def get_machine_sid() -> str:
    """Same deterministic id as Chromium's device_id_win.cc (COMPUTERNAME SID)."""
    try:
        name = ctypes.create_unicode_buffer(256)
        nsize = wintypes.DWORD(256)
        if not _kernel32.GetComputerNameW(name, ctypes.byref(nsize)):
            return ""
        sid = (ctypes.c_byte * 68)()
        sid_size = wintypes.DWORD(68)
        domain = ctypes.create_unicode_buffer(256)
        domain_size = wintypes.DWORD(256)
        use = ctypes.c_int(0)
        ok = _advapi32.LookupAccountNameW(
            None, name.value, sid, ctypes.byref(sid_size),
            domain, ctypes.byref(domain_size), ctypes.byref(use),
        )
        if not ok:
            return ""
        sid_str = wintypes.LPWSTR()
        if not _advapi32.ConvertSidToStringSidW(sid, ctypes.byref(sid_str)):
            return ""
        try:
            return sid_str.value
        finally:
            _kernel32.LocalFree(sid_str)
    except Exception:
        return ""


# ---------------------------------------------------------------- processes

def _query_process_path(pid: int) -> str:
    h = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if _kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        _kernel32.CloseHandle(h)


def list_processes() -> list[tuple[int, str, str]]:
    """Returns list of (pid, exe_name, full_exe_path)."""
    result: list[tuple[int, str, str]] = []
    snap = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE or not snap:
        return result
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = _kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            pid = int(entry.th32ProcessID)
            name = entry.szExeFile
            if pid > 4 and name.lower() in ("chrome.exe", "helium.exe"):
                result.append((pid, name, _query_process_path(pid)))
            ok = _kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(snap)
    return result


def find_helium_processes() -> list[tuple[int, str]]:
    """Helium processes: executable inside the Helium Application directory."""
    override = os.environ.get("HELIUM_MIGRATOR_HELIUM_APP_DIR")
    app_dir = str(helium_application_dir()).rstrip("\\/").lower() + os.sep
    found: list[tuple[int, str]] = []
    for pid, _name, path in list_processes():
        lp = path.lower()
        if not lp:
            continue
        # При подмене каталога (тесты) реальные процессы Helium не учитываем.
        if lp.startswith(app_dir) or (not override and "\\imput\\helium\\" in lp):
            found.append((pid, path))
    return found


def find_chrome_processes() -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for pid, _name, path in list_processes():
        lp = path.lower()
        if lp and "\\google\\chrome\\application\\" in lp:
            found.append((pid, path))
    return found


def _windows_of_processes(pids: Iterable[int]) -> list[int]:
    pid_set = set(pids)
    hwnds: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _callback(hwnd, _lparam):
        pid = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pid_set:
            hwnds.append(hwnd)
        return True

    _user32.EnumWindows(_callback, 0)
    return hwnds


def close_helium_gracefully(timeout: float = 10.0) -> list[tuple[int, str]]:
    """Ask all Helium windows to close, wait for exit. Returns remaining processes."""
    procs = find_helium_processes()
    if not procs:
        return []
    for hwnd in _windows_of_processes([pid for pid, _ in procs]):
        _user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.3)
        procs = find_helium_processes()
        if not procs:
            return []
    return procs


def terminate_process(pid: int) -> bool:
    h = _kernel32.OpenProcess(PROCESS_TERMINATE, False, int(pid))
    if not h:
        return False
    try:
        return bool(_kernel32.TerminateProcess(h, 1))
    finally:
        _kernel32.CloseHandle(h)
