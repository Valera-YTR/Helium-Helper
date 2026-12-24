"""Сборка портативного Helium Helper для Windows (PyInstaller).

Запуск из корня проекта:
    python -X utf8 tools\\build_exe.py

Результат:
    dist\\HeliumHelper.exe      — графическая программа (один файл, без консоли)
    dist\\HeliumHelperHost.exe  — native messaging host (встроен в GUI .exe и
                                 копируется рядом с профилем при установке расширения)

Требуется PyInstaller (pip install -r requirements-dev.txt).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
BUILD = ROOT / "build"
ICON = ROOT / "helium_migrator" / "assets" / "app.ico"


def _run(args: list[str]) -> None:
    print("+", " ".join(args))
    proc = subprocess.run(args, cwd=str(ROOT))
    if proc.returncode != 0:
        raise SystemExit(proc.returncode)


def _write_entries() -> tuple[Path, Path]:
    BUILD.mkdir(parents=True, exist_ok=True)
    host_entry = BUILD / "host_entry.py"
    gui_entry = BUILD / "gui_entry.py"
    host_entry.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(ROOT)!r})\n"
        "from helium_migrator.native_host import main\n"
        "if __name__ == '__main__':\n"
        "    raise SystemExit(main())\n",
        encoding="utf-8",
    )
    gui_entry.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(ROOT)!r})\n"
        "from helium_migrator.gui import main\n"
        "if __name__ == '__main__':\n"
        "    main()\n",
        encoding="utf-8",
    )
    return host_entry, gui_entry


def main() -> int:
    host_entry, gui_entry = _write_entries()
    build_dir = BUILD / "pyinstaller"
    # Чистим только сборочные каталоги, не трогая dist/backups пользователя.
    for p in (build_dir, BUILD / "HeliumHelperHost", BUILD / "HeliumHelper"):
        if p.exists():
            shutil.rmtree(p, ignore_errors=True)
    common = [
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--distpath",
        str(DIST),
        "--workpath",
        str(build_dir),
        "--specpath",
        str(build_dir),
    ]
    # 1) Native messaging host — консольный, чтобы Chrome мог общаться по stdin/stdout.
    _run(
        [
            sys.executable,
            *common,
            "--onefile",
            "--console",
            "--name",
            "HeliumHelperHost",
            "--icon",
            str(ICON),
            str(host_entry),
        ]
    )
    host_exe = DIST / "HeliumHelperHost.exe"
    if not host_exe.is_file():
        raise SystemExit("Не собран HeliumHelperHost.exe")

    # 2) GUI — один файл без консольного окна.
    add_data_sep = os.pathsep
    _run(
        [
            sys.executable,
            *common,
            "--onefile",
            "--windowed",
            "--name",
            "HeliumHelper",
            "--icon",
            str(ICON),
            "--add-data",
            f"{ROOT / 'helium_migrator' / 'assets'}{add_data_sep}helium_migrator/assets",
            "--add-data",
            f"{ROOT / 'helium_extension'}{add_data_sep}helium_extension",
            "--add-binary",
            f"{host_exe}{add_data_sep}.",
            str(gui_entry),
        ]
    )
    gui_exe = DIST / "HeliumHelper.exe"
    if not gui_exe.is_file():
        raise SystemExit("Не собран HeliumHelper.exe")
    print("\nГотово:")
    print(" ", gui_exe)
    print(" ", host_exe)
    print("  (HeliumHelperHost.exe уже встроен в HeliumHelper.exe; отдельный файл нужен только для справки)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
