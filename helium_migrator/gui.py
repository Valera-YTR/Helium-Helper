"""Графический интерфейс (tkinter) для переноса данных из Chrome в Helium."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

from . import bookmarks, crypto, extension_install as extinst, extensions, migrate, passwords, profiles, ui_kit as ui, winutil
from .migrate import MigrationError, MigrationOptions
from .passwords_gui import PasswordManagerWindow

APP_TITLE = "Helium Helper"


def ru_plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


class MigratorApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(APP_TITLE)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w = min(1200, max(1000, sw - 120))
        h = min(1012, max(720, sh - 70))
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 10)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.minsize(1060, 800)
        self.configure(bg=ui.PAGE)

        ui.init_theme(self)
        self._assets: dict[str, tk.PhotoImage] = {}
        self._load_assets()
        self._set_window_icon()

        self.chrome_ud = winutil.chrome_user_data()
        self.helium_ud = winutil.helium_user_data()
        self.backup_root = migrate.default_backup_root()

        self.q: "queue.Queue[tuple]" = queue.Queue()
        self.busy = False
        self._loading = False
        self.chrome_profiles: list[profiles.BrowserProfile] = []
        self.helium_profiles: list[profiles.BrowserProfile] = []
        self.profile_stats: dict[str, dict] = {}
        self.stats_loaded = False

        self.helium_running: list[tuple[int, str]] = []
        self.ext_candidates: list[extensions.ExtensionCandidate] = []
        self.ext_vars: dict[str, tk.BooleanVar] = {}
        self.ext_selected_state: dict[str, bool] = {}
        self.ext_info: dict = {"skipped_installed": [], "warnings": []}

        # CSV: auto — последний подходящий файл из «Загрузок», manual — выбран вручную, none — не использовать.
        self.csv_state = "auto"
        self.csv_path: str | None = None
        self.csv_rows = 0

        self._option_checks: list = []
        self._src_btns: list[ui.Button] = []
        self._ext_btns: list[ui.Button] = []
        self._csv_btns: list[ui.Button] = []
        self._pw_window: tk.Toplevel | None = None
        self._pending_ext_install: str | None = None
        self._ext_install_profile: str = ""

        self._build_ui()

        self._load_profiles(initial=True)
        self._start_stats_worker()
        self._refresh_helium_status()
        self._on_profiles_changed()
        self._refresh_extension_button()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._apply_dark_titlebar()
        self.after(80, self._poll_queue)
        self.after(2500, self._periodic_status)

    # ------------------------------------------------------------------ assets
    def _load_assets(self) -> None:
        for name in ("logo_48.png", "logo_32.png", "chrome_24.png", "helium_24.png"):
            img = ui.load_photo(name)
            if img is not None:
                self._assets[name] = img

    def _set_window_icon(self) -> None:
        ico = ui.ASSETS / "app.ico"
        if ico.exists():
            try:
                self.iconbitmap(default=str(ico))
                return
            except tk.TclError:
                pass
        img = self._assets.get("logo_32.png")
        if img is not None:
            try:
                self.iconphoto(True, img)
            except tk.TclError:
                pass

    def _apply_dark_titlebar(self) -> None:
        """Тёмный заголовок окна в тон интерфейсу (Windows 10/11, при сбое — игнор)."""
        if os.name != "nt":
            return
        try:
            import ctypes

            self.update_idletasks()
            hwnd = ctypes.windll.user32.GetAncestor(self.winfo_id(), 2)
            if not hwnd:
                return
            dwm = ctypes.windll.dwmapi
            on = ctypes.c_int(1)
            for attr in (20, 19):
                if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), ctypes.sizeof(on)) == 0:
                    break
            # COLORREF = 0x00BBGGRR: фон #0b0e14 и текст #eef1f6.
            caption = ctypes.c_int(0x00140E0B)
            dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), ctypes.sizeof(caption))
            text_col = ctypes.c_int(0x00F6F1EE)
            dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text_col), ctypes.sizeof(text_col))
        except Exception:
            pass

    # ------------------------------------------------------------------ ui
    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(4, weight=1)
        self._build_header()
        self._build_route()
        self._build_manifest()
        self._build_action()
        self._build_log()

    def _build_header(self) -> None:
        header = tk.Frame(self, bg=ui.PAGE)
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(12, 0))
        logo = self._assets.get("logo_48.png")
        if logo is not None:
            tk.Label(header, image=logo, bg=ui.PAGE, bd=0).pack(side="left")
        titles = tk.Frame(header, bg=ui.PAGE)
        titles.pack(side="left", padx=(12, 0))
        tk.Label(
            titles, text="Helium Helper", bg=ui.PAGE, fg=ui.TEXT,
            font=ui.font_for("wordmark"), anchor="w",
        ).pack(anchor="w")
        tk.Label(
            titles,
            text="Закладки, пароли, расширения, история и автозаполнение",
            bg=ui.PAGE, fg=ui.TEXT_3, font=ui.font_for("label"), anchor="w",
        ).pack(anchor="w")
        self.pw_manager_btn = ui.Button(
            header, "Пароли Helium", self._open_passwords, kind="secondary", size="md",
            bg=ui.PAGE, icon="key",
        )
        self.pw_manager_btn.pack(side="right", pady=(2, 0))
        self.install_ext_btn = ui.Button(
            header, "Установить расширение", self._install_extension_click, kind="secondary",
            size="md", bg=ui.PAGE, icon="download",
        )
        self.install_ext_btn.pack(side="right", padx=(0, 8), pady=(2, 0))
        tk.Label(
            header, text="Резервная копия создаётся автоматически", bg=ui.PAGE,
            fg=ui.TEXT_3, font=ui.font_for("small"), anchor="e",
        ).pack(side="right", padx=(0, 12), pady=(6, 0))

    def _build_route(self) -> None:
        route = tk.Frame(self, bg=ui.PAGE)
        route.grid(row=1, column=0, sticky="ew", padx=24, pady=(12, 0))
        route.columnconfigure(0, weight=5)
        route.columnconfigure(1, weight=0, minsize=44)
        route.columnconfigure(2, weight=4)

        # ---- источник: Chrome
        src_card = ui.Card(
            route, bg=ui.CARD, page_bg=ui.PAGE, radius=14, outline=ui.HAIRLINE,
            padding=(18, 14), height=260,
        )
        src_card.grid(row=0, column=0, sticky="nsew")
        sbody = src_card.body
        sbody.columnconfigure(0, weight=1)
        sbody.rowconfigure(1, weight=1)

        shead = tk.Frame(sbody, bg=ui.CARD)
        shead.grid(row=0, column=0, sticky="ew")
        chrome_img = self._assets.get("chrome_24.png")
        if chrome_img is not None:
            tk.Label(shead, image=chrome_img, bg=ui.CARD, bd=0).pack(side="left")
        tk.Label(shead, text="Chrome", bg=ui.CARD, fg=ui.TEXT, font=ui.font_for("h1")).pack(
            side="left", padx=(8, 0)
        )
        tk.Label(shead, text="источник", bg=ui.CARD, fg=ui.TEXT_3, font=ui.font_for("label")).pack(
            side="left", padx=(8, 0)
        )
        self.src_count_var = tk.StringVar(value="")
        tk.Label(
            shead, textvariable=self.src_count_var, bg=ui.CARD, fg=ui.TEXT_3,
            font=ui.font_for("label"),
        ).pack(side="right")

        self.profile_tree = ui.ProfileList(
            sbody, bg=ui.CARD, height=162, on_select=self._on_profiles_changed
        )
        self.profile_tree.grid(row=1, column=0, sticky="nsew", pady=(10, 8))

        sfoot = tk.Frame(sbody, bg=ui.CARD)
        sfoot.grid(row=2, column=0, sticky="ew")
        btn_all = ui.Button(
            sfoot, "Выбрать все", self._select_all_profiles, kind="ghost", size="sm",
            bg=ui.CARD, icon="check",
        )
        btn_all.pack(side="left")
        btn_none = ui.Button(
            sfoot, "Снять выбор", self._clear_profile_selection, kind="ghost", size="sm", bg=ui.CARD
        )
        btn_none.pack(side="left", padx=(2, 0))
        tk.Label(
            sfoot, text="Ctrl или Shift + щелчок", bg=ui.CARD, fg=ui.TEXT_3,
            font=ui.font_for("small"),
        ).pack(side="left", padx=(10, 0))
        self._src_btns = [btn_all, btn_none]

        self.src_missing_label = tk.Label(
            sbody, text="", bg=ui.CARD, fg=ui.NEGATIVE, font=ui.font_for("small"),
            justify="left", anchor="w",
        )
        # Показывается только при реальной проблеме (grid в _load_profiles),
        # чтобы не занимать высоту списка профилей пустой строкой.
        src_card.bind(
            "<Configure>",
            lambda e: self.src_missing_label.configure(wraplength=max(200, e.width - 44)),
            add="+",
        )

        # ---- маршрут
        conn = tk.Canvas(route, bg=ui.PAGE, width=44, highlightthickness=0, bd=0)
        conn.grid(row=0, column=1, sticky="nsew")

        def draw_connector(e) -> None:
            conn.delete("all")
            cy = e.height / 2.0
            x1, x2 = 5, max(20, e.width - 8)
            conn.create_line(x1, cy, x2, cy, fill="#4b5c7c", width=1.5, capstyle="round")
            conn.create_line(x2 - 7, cy - 5, x2, cy, x2 - 7, cy + 5, fill="#6f83a8", width=1.5, capstyle="round", joinstyle="round")

        conn.bind("<Configure>", draw_connector)

        # ---- назначение: Helium
        dst_card = ui.Card(
            route, bg=ui.CARD, page_bg=ui.PAGE, radius=14, outline=ui.HAIRLINE,
            padding=(18, 14), height=260,
        )
        dst_card.grid(row=0, column=2, sticky="nsew")
        dbody = dst_card.body
        dbody.columnconfigure(0, weight=1)

        dhead = tk.Frame(dbody, bg=ui.CARD)
        dhead.grid(row=0, column=0, sticky="ew")
        helium_img = self._assets.get("helium_24.png")
        if helium_img is not None:
            tk.Label(dhead, image=helium_img, bg=ui.CARD, bd=0).pack(side="left")
        tk.Label(dhead, text="Helium", bg=ui.CARD, fg=ui.TEXT, font=ui.font_for("h1")).pack(
            side="left", padx=(8, 0)
        )
        tk.Label(dhead, text="назначение", bg=ui.CARD, fg=ui.TEXT_3, font=ui.font_for("label")).pack(
            side="left", padx=(8, 0)
        )

        tk.Label(
            dbody, text="Профиль Helium", bg=ui.CARD, fg=ui.TEXT_3, font=ui.font_for("small"),
            anchor="w",
        ).grid(row=1, column=0, sticky="w", pady=(12, 0))
        self.helium_var = tk.StringVar()
        self.helium_combo = ui.SelectBox(
            dbody, self.helium_var, values=[], command=None, bg=ui.CARD, height=36
        )
        self.helium_combo.grid(row=2, column=0, sticky="ew", pady=(4, 0))
        self.helium_combo.bind("<<ComboboxSelected>>", self._on_target_changed)

        status_row = tk.Frame(dbody, bg=ui.CARD)
        status_row.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        status_row.columnconfigure(1, weight=1)
        self._status_dot = tk.Canvas(status_row, width=10, height=10, bg=ui.CARD, highlightthickness=0, bd=0)
        self._status_dot.grid(row=0, column=0, sticky="w", padx=(0, 8), pady=(5, 0))
        self._dot_id = self._status_dot.create_oval(1, 1, 9, 9, fill=ui.TEXT_3, outline="")
        self.helium_status_var = tk.StringVar(value="Проверка состояния Helium…")
        self.helium_status_label = tk.Label(
            status_row, textvariable=self.helium_status_var, bg=ui.CARD, fg=ui.TEXT_2,
            font=ui.font_for("label"), justify="left", anchor="w",
        )
        self.helium_status_label.grid(row=0, column=1, sticky="ew")

        dbtns = tk.Frame(dbody, bg=ui.CARD)
        dbtns.grid(row=4, column=0, sticky="w", pady=(10, 0))
        self.close_helium_btn = ui.Button(
            dbtns, "Закрыть Helium", self._close_helium, kind="secondary", size="md", bg=ui.CARD
        )
        self.close_helium_btn.pack(side="left")
        self.refresh_btn = ui.Button(
            dbtns, "Обновить", self._refresh_helium_status, kind="ghost", size="md",
            bg=ui.CARD, icon="refresh",
        )
        self.refresh_btn.pack(side="left", padx=(4, 0))

        self.helium_hint_label = tk.Label(
            dbody,
            text=(
                "Helium должен быть закрыт во время записи. Принудительное завершение — "
                "только с вашего подтверждения."
            ),
            bg=ui.CARD, fg=ui.TEXT_3, font=ui.font_for("small"), justify="left", anchor="w",
        )
        self.helium_hint_label.grid(row=5, column=0, sticky="ew", pady=(8, 0))

        def wrap_target(e) -> None:
            wrap = max(180, e.width - 44)
            self.helium_status_label.configure(wraplength=wrap)
            self.helium_hint_label.configure(wraplength=wrap)

        dst_card.bind("<Configure>", wrap_target, add="+")

    def _build_manifest(self) -> None:
        card = ui.Card(
            self, bg=ui.CARD, page_bg=ui.PAGE, radius=14, outline=ui.HAIRLINE,
            padding=(20, 10), fit_height=True,
        )
        card.grid(row=2, column=0, sticky="ew", padx=24, pady=(12, 0))
        body = card.body
        body.columnconfigure(0, weight=1)

        def hairline() -> None:
            tk.Frame(body, bg=ui.HAIRLINE, height=1).pack(fill="x")

        tk.Label(
            body, text="Что перенести", bg=ui.CARD, fg=ui.TEXT, font=ui.font_for("h1"),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))
        hairline()

        # ---- закладки
        row_bm = tk.Frame(body, bg=ui.CARD)
        row_bm.pack(fill="x", pady=7)
        row_bm.columnconfigure(2, weight=1)
        self.bm_var = tk.BooleanVar(value=True)
        cb_bm = ui.CheckBox(row_bm, self.bm_var, bg=ui.CARD)
        cb_bm.grid(row=0, column=0, sticky="w")
        lbl_bm_title = tk.Label(
            row_bm, text="Закладки", bg=ui.CARD, fg=ui.TEXT, font=ui.font_for("body_bold")
        )
        lbl_bm_title.grid(row=0, column=1, sticky="w", padx=(8, 0))
        self.bm_summary_var = tk.StringVar(value="")
        self.bm_meta_label = tk.Label(
            row_bm, textvariable=self.bm_summary_var, bg=ui.CARD, fg=ui.TEXT_2,
            font=ui.font_for("label"), justify="left", anchor="w",
        )
        self.bm_meta_label.grid(row=0, column=2, sticky="w", padx=(12, 0))
        row_bm.bind(
            "<Configure>",
            lambda e, r=row_bm, t=lbl_bm_title, m=self.bm_meta_label: m.configure(
                wraplength=max(80, e.width - (18 + 8 + t.winfo_reqwidth() + 12 + 4))
            ),
            add="+",
        )
        hairline()

        # ---- пароли
        pw_block = tk.Frame(body, bg=ui.CARD)
        pw_block.pack(fill="x", pady=(7, 5))
        pw_block.columnconfigure(2, weight=1)
        self.pw_var = tk.BooleanVar(value=True)
        cb_pw = ui.CheckBox(pw_block, self.pw_var, bg=ui.CARD)
        cb_pw.grid(row=0, column=0, sticky="w")
        lbl_pw_title = tk.Label(
            pw_block, text="Пароли", bg=ui.CARD, fg=ui.TEXT, font=ui.font_for("body_bold")
        )
        lbl_pw_title.grid(row=0, column=1, sticky="w", padx=(8, 0))
        self.pw_summary_var = tk.StringVar(value="")
        self.pw_summary_label = tk.Label(
            pw_block, textvariable=self.pw_summary_var, bg=ui.CARD, fg=ui.TEXT_2,
            font=ui.font_for("label"), justify="left", anchor="w",
        )
        self.pw_summary_label.grid(row=0, column=2, sticky="w", padx=(12, 0))
        pw_block.bind(
            "<Configure>",
            lambda e, r=pw_block, t=lbl_pw_title, m=self.pw_summary_label: m.configure(
                wraplength=max(80, e.width - (18 + 8 + t.winfo_reqwidth() + 12 + 4))
            ),
            add="+",
        )

        pw_sub = tk.Frame(pw_block, bg=ui.CARD)
        pw_sub.grid(row=1, column=1, columnspan=2, sticky="ew", pady=(6, 0))

        csv_row = tk.Frame(pw_sub, bg=ui.CARD)
        csv_row.pack(fill="x")
        self.csv_var = tk.StringVar(value="CSV не выбран")
        self.csv_label = tk.Label(
            csv_row, textvariable=self.csv_var, bg=ui.CARD, fg=ui.TEXT_2,
            font=ui.font_for("label"), anchor="w",
        )
        self.csv_label.pack(side="left", fill="x", expand=True)

        btn_export = ui.Button(
            csv_row, "Экспорт из Chrome", self._open_export_page, kind="secondary", size="md",
            bg=ui.CARD, icon="external",
        )
        btn_export.pack(side="right")
        btn_clear = ui.Button(
            csv_row, "Убрать", self._clear_csv, kind="ghost", size="md", bg=ui.CARD
        )
        btn_clear.pack(side="right", padx=(2, 4))
        btn_find = ui.Button(
            csv_row, "Найти в «Загрузках»", self._find_csv_downloads, kind="secondary", size="md",
            bg=ui.CARD, icon="search",
        )
        btn_find.pack(side="right", padx=(0, 6))
        btn_choose = ui.Button(
            csv_row, "Выбрать CSV…", self._choose_csv, kind="secondary", size="md", bg=ui.CARD
        )
        btn_choose.pack(side="right", padx=(0, 6))
        self._csv_btns = [btn_choose, btn_find, btn_clear, btn_export]

        self.pw_hint_label = tk.Label(
            pw_sub,
            text=(
                "Пароли v10 переносятся сразу. Для v20 нажмите «Экспорт из Chrome» → "
                "«Экспорт паролей» → подтвердите Windows Hello; CSV сохранится в «Загрузки»."
            ),
            bg=ui.CARD, fg=ui.TEXT_3, font=ui.font_for("small"), justify="left", anchor="w",
        )
        self.pw_hint_label.pack(fill="x", pady=(4, 0))
        pw_sub.bind(
            "<Configure>",
            lambda e, l=self.pw_hint_label: l.configure(wraplength=max(200, e.width - 4)),
            add="+",
        )
        hairline()

        # ---- расширения
        ext_block = tk.Frame(body, bg=ui.CARD)
        ext_block.pack(fill="x", pady=(7, 5))
        ext_head = tk.Frame(ext_block, bg=ui.CARD)
        ext_head.pack(fill="x")
        self.ext_var = tk.BooleanVar(value=True)
        cb_ext = ui.CheckBox(ext_head, self.ext_var, bg=ui.CARD)
        cb_ext.pack(side="left")
        tk.Label(
            ext_head, text="Расширения", bg=ui.CARD, fg=ui.TEXT, font=ui.font_for("body_bold")
        ).pack(side="left", padx=(8, 0))
        self.extdata_var = tk.BooleanVar(value=True)
        self.extdata_check = ui.CheckLabel(
            ext_head, self.extdata_var, "Копировать данные расширений", bg=ui.CARD,
            font_key="label", fg=ui.TEXT_2,
        )
        self.extdata_check.pack(side="left", padx=(18, 0))

        self.ext_count_var = tk.StringVar(value="")
        tk.Label(
            ext_head, textvariable=self.ext_count_var, bg=ui.CARD, fg=ui.TEXT_3,
            font=ui.font_for("label"),
        ).pack(side="right")
        btn_ext_none = ui.Button(
            ext_head, "Снять все", lambda: self._ext_select_all(False), kind="ghost", size="sm",
            bg=ui.CARD,
        )
        btn_ext_none.pack(side="right", padx=(4, 0))
        btn_ext_all = ui.Button(
            ext_head, "Все", lambda: self._ext_select_all(True), kind="ghost", size="sm",
            bg=ui.CARD, min_width=48,
        )
        btn_ext_all.pack(side="right", padx=(4, 2))
        self._ext_btns = [btn_ext_all, btn_ext_none]

        ext_box = ui.Card(
            ext_block, bg=ui.INSET, page_bg=ui.CARD, radius=10, outline=ui.HAIRLINE,
            padding=(4, 4), height=110,
        )
        ext_box.pack(fill="x", pady=(6, 0))
        self.ext_list = ui.ExtensionList(
            ext_box.body, bg=ui.INSET, height=102, on_change=self._update_ext_count,
        )
        self.ext_list.pack(fill="both", expand=True)

        self.ext_note_var = tk.StringVar(value="")
        self.ext_note_label = tk.Label(
            ext_block, textvariable=self.ext_note_var, bg=ui.CARD, fg=ui.TEXT_3,
            font=ui.font_for("small"), anchor="w", justify="left",
        )
        self.ext_note_label.pack(fill="x", pady=(4, 0))
        hairline()

        # ---- история и автозаполнение
        bottom = tk.Frame(body, bg=ui.CARD)
        bottom.pack(fill="x", pady=(7, 2))
        bottom.columnconfigure(0, weight=1, uniform="bottom")
        bottom.columnconfigure(1, weight=1, uniform="bottom")

        hist_row = tk.Frame(bottom, bg=ui.CARD)
        hist_row.grid(row=0, column=0, sticky="w")
        self.hist_var = tk.BooleanVar(value=True)
        cb_hist = ui.CheckBox(hist_row, self.hist_var, bg=ui.CARD)
        cb_hist.pack(side="left")
        tk.Label(
            hist_row, text="История посещений", bg=ui.CARD, fg=ui.TEXT, font=ui.font_for("body_bold")
        ).pack(side="left", padx=(8, 0))
        tk.Label(
            hist_row, text="адреса и посещения", bg=ui.CARD, fg=ui.TEXT_3, font=ui.font_for("label")
        ).pack(side="left", padx=(10, 0))

        auto_row = tk.Frame(bottom, bg=ui.CARD)
        auto_row.grid(row=0, column=1, sticky="w", padx=(12, 0))
        self.auto_var = tk.BooleanVar(value=True)
        cb_auto = ui.CheckBox(auto_row, self.auto_var, bg=ui.CARD)
        cb_auto.pack(side="left")
        tk.Label(
            auto_row, text="Автозаполнение форм", bg=ui.CARD, fg=ui.TEXT, font=ui.font_for("body_bold")
        ).pack(side="left", padx=(8, 0))
        tk.Label(
            auto_row, text="значения полей из Web Data", bg=ui.CARD, fg=ui.TEXT_3,
            font=ui.font_for("label"),
        ).pack(side="left", padx=(10, 0))

        self._option_checks = [cb_bm, cb_pw, cb_ext, self.extdata_check, cb_hist, cb_auto]

    def _build_action(self) -> None:
        action = tk.Frame(self, bg=ui.PAGE)
        action.grid(row=3, column=0, sticky="ew", padx=24, pady=(10, 0))
        action.columnconfigure(1, weight=1)

        self.run_btn = ui.Button(
            action, "Перенести данные", self._start_migration, kind="primary", size="lg",
            bg=ui.PAGE, min_width=204,
        )
        self.run_btn.grid(row=0, column=0, sticky="w")

        status_box = tk.Frame(action, bg=ui.PAGE)
        status_box.grid(row=0, column=1, sticky="ew", padx=(16, 16))
        status_box.columnconfigure(0, weight=1)
        self.run_status_var = tk.StringVar(value="Готово к запуску")
        self.run_status_label = tk.Label(
            status_box, textvariable=self.run_status_var, bg=ui.PAGE, fg=ui.TEXT_2,
            font=ui.font_for("label"), anchor="w", justify="left",
        )
        self.run_status_label.grid(row=0, column=0, sticky="w")
        self.progress = ui.ProgressBar(status_box, bg=ui.PAGE, height=6, maximum=5, value=0)
        self.progress.grid(row=1, column=0, sticky="ew", pady=(8, 0))

        self.backup_btn = ui.Button(
            action, "Открыть папку резервных копий", self._open_backup_folder, kind="secondary",
            size="md", bg=ui.PAGE, icon="folder",
        )
        self.backup_btn.grid(row=0, column=2, sticky="e")

    def _build_log(self) -> None:
        log_card = ui.Card(
            self, bg=ui.CARD, page_bg=ui.PAGE, radius=14, outline=ui.HAIRLINE,
            padding=(16, 10), height=136,
        )
        log_card.grid(row=4, column=0, sticky="nsew", padx=24, pady=(10, 12))
        body = log_card.body
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)

        tk.Label(
            body, text="Журнал", bg=ui.CARD, fg=ui.TEXT_3, font=ui.font_for("label_bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        inset = ui.Card(
            body, bg=ui.INSET, page_bg=ui.CARD, radius=10, outline=ui.HAIRLINE,
            padding=(6, 6), fit_height=False,
        )
        inset.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        ibody = inset.body
        ibody.columnconfigure(0, weight=1)
        ibody.rowconfigure(0, weight=1)

        self.log_text = tk.Text(
            ibody, bg=ui.INSET, fg=ui.TEXT_2, insertbackground=ui.TEXT,
            selectbackground="#28395a", selectforeground=ui.TEXT, relief="flat", bd=0,
            highlightthickness=0, wrap="word", font=ui.font_for("mono"), padx=8, pady=6,
            spacing1=2, spacing2=2, spacing3=2, state="disabled", takefocus=1,
        )
        self.log_text.grid(row=0, column=0, sticky="nsew")
        self.log_scroll = ui.SlimScrollbar(ibody, command=self.log_text.yview, bg=ui.INSET, width=8)
        self.log_scroll.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=self.log_scroll.set)
        mono_bold = ui.font_for("mono")
        if len(mono_bold) >= 2:
            mono_bold = (mono_bold[0], mono_bold[1], "bold")
        self.log_text.tag_configure("section", foreground=ui.TEXT, font=mono_bold)
        self.log_text.tag_configure("warn", foreground=ui.WARNING)
        self.log_text.tag_configure("err", foreground=ui.NEGATIVE)
        self.log_text.tag_configure("ok", foreground=ui.POSITIVE)
        self.log_text.tag_configure("placeholder", foreground=ui.TEXT_3)
        self.log_text.configure(state="normal")
        self.log_text.insert(
            "end", "Здесь появится ход переноса: шаги, предупреждения и итог.\n", "placeholder"
        )
        self.log_text.configure(state="disabled")

    # ------------------------------------------------------------------ profiles
    def _load_profiles(self, initial: bool = False) -> None:
        self._loading = True
        try:
            self.chrome_profiles = profiles.list_chrome_profiles(self.chrome_ud)
            self.helium_profiles = profiles.list_helium_profiles(self.helium_ud)

            labels = [p.label for p in self.helium_profiles]
            self.helium_combo.configure(values=labels)
            if self.helium_profiles:
                last_used = profiles.last_used_profile_name(self.helium_ud)
                index = 0
                for i, p in enumerate(self.helium_profiles):
                    if p.dir_name == last_used:
                        index = i
                        break
                if self.helium_var.get() in labels:
                    index = labels.index(self.helium_var.get())
                self.helium_var.set(labels[index])
            else:
                self.helium_var.set("")
                self.helium_combo.configure(values=[])

            prev_selection = set(self.profile_tree.selection()) if not initial else set()
            for iid in self.profile_tree.get_children():
                self.profile_tree.delete(iid)
            for p in self.chrome_profiles:
                st = self.profile_stats.get(p.dir_name)
                values = (st["bm"], st["pw_real"], st["ext"]) if st else ("…", "…", "…")
                self.profile_tree.insert("", "end", iid=p.dir_name, text=p.label, values=values)

            if initial:
                last_used = profiles.last_used_profile_name(self.chrome_ud)
                wanted = ""
                dirs = {p.dir_name for p in self.chrome_profiles}
                if last_used in dirs:
                    wanted = last_used
                elif "Default" in dirs:
                    wanted = "Default"
                elif self.chrome_profiles:
                    wanted = self.chrome_profiles[0].dir_name
                if wanted:
                    self.profile_tree.selection_set(wanted)
                    self.profile_tree.see(wanted)
            else:
                valid = {p.dir_name for p in self.chrome_profiles}
                keep = [iid for iid in prev_selection if iid in valid]
                if keep:
                    self.profile_tree.selection_set(keep)
                elif self.chrome_profiles:
                    self.profile_tree.selection_set(self.chrome_profiles[0].dir_name)

            missing: list[str] = []
            if not self.chrome_ud.exists():
                missing.append(f"Не найдена папка данных Chrome: {self.chrome_ud}")
            if not self.helium_ud.exists():
                missing.append(f"Не найдена папка данных Helium: {self.helium_ud}")
            elif not self.helium_profiles:
                missing.append("В каталоге Helium не найдено ни одного профиля.")
            if self.chrome_ud.exists() and not self.chrome_profiles:
                missing.append("Не найдено ни одного профиля Chrome.")
            self.src_missing_label.configure(text="\n".join(missing))
            if missing:
                self.src_missing_label.grid(row=3, column=0, sticky="ew", pady=(6, 0))
            else:
                self.src_missing_label.grid_remove()
        finally:
            self._loading = False

    def _refresh_profile_tree_values(self) -> None:
        for p in self.chrome_profiles:
            st = self.profile_stats.get(p.dir_name)
            values = (st["bm"], st["pw_real"], st["ext"]) if st else ("…", "…", "…")
            if self.profile_tree.exists(p.dir_name):
                self.profile_tree.item(p.dir_name, values=values)

    def _start_stats_worker(self) -> None:
        def work() -> None:
            try:
                stats: dict[str, dict] = {}
                ckey = None
                try:
                    ckey = winutil.os_crypt_key(self.chrome_ud / "Local State")
                except Exception:
                    ckey = None
                for p in self.chrome_profiles:
                    bm = 0
                    loaded = bookmarks.load_source_bookmarks(p.path)
                    if loaded:
                        bm = bookmarks.count_bookmarks(loaded[0])[1]
                    pw_real = pw_v10 = pw_v20 = 0
                    try:
                        recs, _st = passwords.read_profile_logins(p, ckey)
                        pw_real = len(recs)
                        pw_v10 = sum(1 for r in recs if r.plaintext is not None)
                        pw_v20 = sum(1 for r in recs if r.status == "v20")
                    except Exception:
                        pass
                    ext_count = 0
                    try:
                        sp = json.loads((p.path / "Secure Preferences").read_text(encoding="utf-8"))
                        for entry in (
                            (sp.get("extensions", {}) or {}).get("settings", {}) or {}
                        ).values():
                            if isinstance(entry, dict) and entry.get("location") in (1, 4):
                                ext_count += 1
                    except Exception:
                        pass
                    stats[p.dir_name] = {
                        "bm": bm,
                        "pw_real": pw_real,
                        "pw_v10": pw_v10,
                        "pw_v20": pw_v20,
                        "ext": ext_count,
                    }
                self.q.put(("profile_stats", stats))
            except Exception:
                self.q.put(("profile_stats", {}))

        threading.Thread(target=work, daemon=True, name="hm-stats").start()

    def _selected_source_profiles(self) -> list[profiles.BrowserProfile]:
        selected = set(self.profile_tree.selection())
        return [p for p in self.chrome_profiles if p.dir_name in selected]

    def _selected_target_profile(self) -> profiles.BrowserProfile | None:
        label = self.helium_var.get()
        for p in self.helium_profiles:
            if p.label == label:
                return p
        return self.helium_profiles[0] if self.helium_profiles else None

    def _select_all_profiles(self) -> None:
        if self.busy:
            return
        if self.chrome_profiles:
            self.profile_tree.selection_set([p.dir_name for p in self.chrome_profiles])
        self._on_profiles_changed()

    def _clear_profile_selection(self) -> None:
        if self.busy:
            return
        self.profile_tree.selection_remove(self.profile_tree.selection())
        self._on_profiles_changed()

    def _on_target_changed(self, _event=None) -> None:
        if self._loading:
            return
        self._on_profiles_changed()

    # ------------------------------------------------------------------ summary / csv / extensions
    def _on_profiles_changed(self, _event=None) -> None:
        if self._loading or self.busy:
            return
        self._refresh_extension_button()
        selected = self._selected_source_profiles()
        self.src_count_var.set(
            f"Выбрано: {len(selected)} из {len(self.chrome_profiles)}" if self.chrome_profiles else ""
        )
        if self.csv_state == "auto":
            self._apply_csv_auto_silent()

        if not selected:
            self.bm_summary_var.set("Профили Chrome не выбраны")
            self.bm_meta_label.configure(fg=ui.TEXT_3)
            self.pw_summary_var.set("Профили Chrome не выбраны")
            self.pw_summary_label.configure(fg=ui.TEXT_3)
        elif self.stats_loaded:
            bm_total = sum(self.profile_stats.get(p.dir_name, {}).get("bm", 0) for p in selected)
            self.bm_summary_var.set(
                f"{bm_total} {ru_plural(bm_total, 'закладка', 'закладки', 'закладок')} · "
                "папка «Из Chrome» · дубликаты по URL пропускаются"
            )
            self.bm_meta_label.configure(fg=ui.TEXT_2)

            pw_real = sum(self.profile_stats.get(p.dir_name, {}).get("pw_real", 0) for p in selected)
            pw_v10 = sum(self.profile_stats.get(p.dir_name, {}).get("pw_v10", 0) for p in selected)
            pw_v20 = sum(self.profile_stats.get(p.dir_name, {}).get("pw_v20", 0) for p in selected)
            # Подстрока «паролей» и «CSV выбран» важны для теста и читаемости.
            text = (
                f"В выбранных профилях паролей: {pw_real} "
                f"(v10 — {pw_v10}, v20 — {pw_v20})."
            )
            if pw_v20:
                if self.csv_path:
                    text += f" CSV выбран (строк: {self.csv_rows}) — v20-пароли будут взяты из него."
                    color = ui.TEXT_2
                else:
                    text += " Без CSV пароли v20 не переносятся — экспортируйте их из Chrome."
                    color = ui.WARNING
                    self.pw_summary_label.configure(fg=color)
                    self.pw_summary_var.set(text)
                    self._refresh_extensions(selected)
                    return
            self.pw_summary_label.configure(fg=color if pw_v20 and self.csv_path else ui.TEXT_2)
            self.pw_summary_var.set(text)
        else:
            self.bm_summary_var.set("Подсчёт данных профилей…")
            self.bm_meta_label.configure(fg=ui.TEXT_3)
            self.pw_summary_var.set("Подсчёт данных профилей…")
            self.pw_summary_label.configure(fg=ui.TEXT_3)

        self._refresh_extensions(selected)

    def _apply_csv_auto_silent(self) -> None:
        exports = crypto.find_chrome_csv_exports(Path.home() / "Downloads")
        if exports:
            self.csv_path = str(exports[0]["path"])
            self.csv_rows = int(exports[0]["rows"])
            name = Path(self.csv_path).name
            self.csv_var.set(f"CSV из «Загрузок»: {name} (строк: {self.csv_rows})")
        else:
            self.csv_path = None
            self.csv_rows = 0
            self.csv_var.set("CSV не выбран — нужен только для паролей v20")

    def _choose_csv(self) -> None:
        if self.busy:
            return
        downloads = Path.home() / "Downloads"
        if self.csv_path:
            initial = str(Path(self.csv_path).parent)
        else:
            initial = str(downloads if downloads.is_dir() else Path.home())
        filename = filedialog.askopenfilename(
            parent=self,
            title="Выберите CSV-файл экспорта паролей Chrome",
            initialdir=initial,
            filetypes=[("CSV-файлы", "*.csv"), ("Все файлы", "*.*")],
        )
        if not filename:
            return
        try:
            rows = crypto.parse_chrome_csv(filename)
        except Exception as exc:
            messagebox.showerror(
                parent=self,
                title="Ошибка CSV",
                message=(
                    "Не удалось прочитать файл как экспорт паролей Chrome.\n\n"
                    f"{exc}\n\nОжидается CSV с колонками name, url, username, password, note."
                ),
            )
            return
        self.csv_state = "manual"
        self.csv_path = filename
        self.csv_rows = len(rows)
        self.csv_var.set(f"CSV выбран: {Path(filename).name} (строк: {self.csv_rows})")
        self._on_profiles_changed()

    def _find_csv_downloads(self) -> None:
        if self.busy:
            return
        exports = crypto.find_chrome_csv_exports(Path.home() / "Downloads")
        if not exports:
            messagebox.showinfo(
                parent=self,
                title="CSV не найден",
                message=(
                    "В папке «Загрузки» нет CSV-файлов, похожих на экспорт паролей Chrome.\n\n"
                    "Нажмите «Экспорт из Chrome» → «Экспорт паролей» "
                    "(потребуется Windows Hello), затем нажмите эту кнопку снова."
                ),
            )
            return
        self.csv_state = "auto"
        self._on_profiles_changed()

    def _clear_csv(self) -> None:
        if self.busy:
            return
        self.csv_state = "none"
        self.csv_path = None
        self.csv_rows = 0
        self.csv_var.set("CSV не выбран — нужен только для паролей v20")
        self._on_profiles_changed()

    def _open_export_page(self) -> None:
        exe = winutil.chrome_exe()
        if exe is None:
            messagebox.showinfo(
                parent=self,
                title="Chrome не найден",
                message="Не удалось найти chrome.exe. Откройте вручную: chrome://password-manager/settings",
            )
            return
        try:
            subprocess.Popen([str(exe), "chrome://password-manager/settings"])
        except Exception as exc:
            messagebox.showerror(parent=self, title="Ошибка", message=str(exc))

    # ------------------------------------------------------------------ extensions list
    def _refresh_extensions(self, selected: list[profiles.BrowserProfile]) -> None:
        for eid, var in self.ext_vars.items():
            self.ext_selected_state[eid] = bool(var.get())
        self.ext_vars = {}
        self.ext_candidates = []
        self.ext_info = {"skipped_installed": [], "warnings": []}

        target = self._selected_target_profile()
        if not selected or target is None:
            self.ext_list.set_items([], empty_text="Выберите профиль Chrome и профиль Helium")
            self._update_ext_count()
            self.ext_note_var.set("")
            return
        try:
            candidates, info = extensions.discover_extensions(selected, target.path)
        except Exception as exc:
            self.ext_info = {"skipped_installed": [], "warnings": [str(exc)]}
            self.ext_list.set_items([], empty_text="Не удалось прочитать список расширений")
            self.ext_note_var.set(f"Ошибка чтения расширений: {exc}")
            self._update_ext_count()
            return
        self.ext_candidates = sorted(
            candidates,
            key=lambda c: (0 if c.kind == "webstore" else 1, c.name.casefold(), c.id),
        )
        self.ext_info = info
        items: list[dict] = []
        for cand in self.ext_candidates:
            var = tk.BooleanVar(value=self.ext_selected_state.get(cand.id, True))
            self.ext_vars[cand.id] = var
            items.append(
                {
                    "id": cand.id,
                    "name": cand.name,
                    "version": cand.version,
                    "kind": cand.kind,
                    "var": var,
                }
            )
        empty_text = "Нет новых расширений для переноса из выбранных профилей."
        if not items and info.get("skipped_installed"):
            empty_text = "Новых расширений нет: всё из выбранных профилей уже установлено в Helium."
        self.ext_list.set_items(items, empty_text=empty_text)

        notes: list[str] = []
        skipped = sorted(set(info.get("skipped_installed", [])))
        if skipped:
            notes.append(f"Уже установлены в Helium и пропущены: {len(skipped)}")
        warnings = info.get("warnings", [])
        if warnings:
            notes.append(
                f"Предупреждений при чтении: {len(warnings)} (подробности — в журнале при запуске)"
            )
        self.ext_note_var.set("; ".join(notes))
        self._update_ext_count()

    def _ext_select_all(self, value: bool) -> None:
        if self.busy:
            return
        for var in self.ext_vars.values():
            var.set(value)
        self._update_ext_count()

    def _update_ext_count(self) -> None:
        total = len(self.ext_vars)
        self.ext_list.refresh()
        if total == 0:
            self.ext_count_var.set("")
            return
        chosen = sum(1 for v in self.ext_vars.values() if v.get())
        self.ext_count_var.set(f"Выбрано: {chosen} из {total}")

    # ------------------------------------------------------------------ helium status
    def _set_dot(self, color: str) -> None:
        try:
            self._status_dot.itemconfigure(self._dot_id, fill=color)
        except tk.TclError:
            pass

    def _refresh_helium_status(self) -> None:
        self._set_helium_status(winutil.find_helium_processes())

    def _set_helium_status(self, running: list[tuple[int, str]]) -> None:
        self.helium_running = running
        if running:
            pids = sorted({pid for pid, _path in running})
            self.helium_status_var.set(
                f"Helium запущен (процессов: {len(pids)}). Перед переносом его нужно закрыть."
            )
            self.helium_status_label.configure(fg=ui.TEXT_2)
            self._set_dot(ui.WARNING)
            if not self.busy:
                self.close_helium_btn.set_enabled(True)
        else:
            self.helium_status_var.set("Helium не запущен — можно переносить данные.")
            self.helium_status_label.configure(fg=ui.TEXT_2)
            self._set_dot(ui.POSITIVE)
            if not self.busy:
                self.close_helium_btn.set_enabled(False)

    def _periodic_status(self) -> None:
        if not self.busy:
            self._refresh_helium_status()
        self.after(2500, self._periodic_status)

    def _close_helium(self) -> None:
        if self.busy:
            return
        if not winutil.find_helium_processes():
            self._refresh_helium_status()
            return
        self.close_helium_btn.configure(state="disabled")
        self.helium_status_var.set("Закрываю окна Helium…")
        self.helium_status_label.configure(fg=ui.WARNING)
        self._set_dot(ui.WARNING)

        def work() -> None:
            remaining = winutil.close_helium_gracefully(12.0)
            self.q.put(("helium_closed", remaining))

        threading.Thread(target=work, daemon=True, name="hm-close-helium").start()

    def _handle_helium_closed(self, remaining: list[tuple[int, str]]) -> None:
        if self.busy:
            return
        if not remaining:
            self._set_helium_status([])
            return
        self._set_helium_status(remaining)
        pids = sorted({pid for pid, _path in remaining})
        if messagebox.askyesno(
            parent=self,
            title="Helium не закрылся",
            message=(
                f"Helium не закрыл окна за 12 секунд (осталось процессов: {len(pids)}).\n\n"
                "Завершить процессы принудительно? Несохранённые данные могут быть потеряны."
            ),
            icon="warning",
        ):
            for pid in pids:
                winutil.terminate_process(pid)
            self.after(1500, self._after_force_kill)

    def _after_force_kill(self) -> None:
        self._refresh_helium_status()
        if self.helium_running:
            messagebox.showwarning(
                parent=self,
                title="Helium всё ещё запущен",
                message=(
                    "Не удалось завершить все процессы Helium. Закройте его вручную "
                    "(например, через Диспетчер задач) и нажмите «Обновить»."
                ),
            )

    # ------------------------------------------------------------------ extension quick install
    def _refresh_extension_button(self) -> None:
        """Подбирает подпись кнопки расширения под выбранный профиль Helium."""
        if self.busy:
            self.install_ext_btn.set_enabled(False)
            return
        target = self._selected_target_profile()
        if target is None:
            self.install_ext_btn.configure(text="Установить расширение")
            self.install_ext_btn.set_enabled(False)
            return
        try:
            st = extinst.install_status(self.helium_ud, target.dir_name)
        except Exception:
            self.install_ext_btn.configure(text="Установить расширение")
            self.install_ext_btn.set_enabled(True)
            return
        if st.installed and not st.needs_update:
            text = "Переустановить"
        elif st.installed:
            text = "Обновить расширение"
        else:
            text = "Установить расширение"
        self.install_ext_btn.configure(text=text)
        self.install_ext_btn.set_enabled(True)

    def _install_extension_click(self) -> None:
        """Один клик: установить/обновить расширение в выбранный профиль Helium."""
        if self.busy:
            return
        target = self._selected_target_profile()
        if target is None:
            messagebox.showwarning(
                parent=self,
                title="Профиль Helium не выбран",
                message=(
                    "В каталоге Helium не найден ни один профиль. Запустите Helium один раз, "
                    "чтобы профиль создался, и повторите установку."
                ),
            )
            return
        profile_name = target.dir_name
        running = winutil.find_helium_processes()
        close_first = False
        if running:
            self._set_helium_status(running)
            if not messagebox.askyesno(
                parent=self,
                title="Helium запущен",
                message=(
                    f"Расширение устанавливается в профиль «{profile_name}» при закрытом Helium.\n\n"
                    "Закрыть Helium сейчас и продолжить установку?\n"
                    "Окна Helium получат обычный запрос на закрытие; несохранённые данные "
                    "могут быть потеряны."
                ),
                icon="warning",
            ):
                return
            close_first = True
        self._begin_extension_install(profile_name, close_first=close_first)

    def _begin_extension_install(self, profile_name: str, close_first: bool) -> None:
        self._ext_install_profile = profile_name
        self._pending_ext_install = profile_name if close_first else None
        self.busy = True
        self._set_controls_enabled(False)
        self.progress.configure(value=0, maximum=1)
        self.run_status_var.set(
            "Закрываю Helium перед установкой расширения…" if close_first else "Устанавливаю расширение…"
        )
        self.run_status_label.configure(fg=ui.TEXT_2)
        self._append_log("")
        self._append_log("— Расширение «Пароли Helium Helper» —")
        if close_first:
            self._append_log(
                f"Закрываю Helium, затем установлю расширение в профиль «{profile_name}»…"
            )
        else:
            self._append_log(f"Устанавливаю расширение в профиль «{profile_name}»…")

        helium_ud = self.helium_ud
        backup_root = self.backup_root

        def work() -> None:
            if close_first:
                try:
                    remaining = winutil.close_helium_gracefully(12.0)
                except Exception as exc:
                    self.q.put(("ext_failed", profile_name, f"Не удалось закрыть Helium: {exc}"))
                    return
                if remaining:
                    self.q.put(("ext_close_failed", profile_name, remaining))
                    return
            try:
                st = extinst.install_extension(
                    helium_ud, profile_name, backup_root=backup_root
                )
            except extinst.ExtensionInstallError as exc:
                self.q.put(("ext_failed", profile_name, str(exc)))
            except Exception as exc:
                self.q.put(("ext_failed", profile_name, f"{exc}"))
            else:
                self.q.put(("ext_installed", profile_name, st))

        threading.Thread(target=work, daemon=True, name="hm-install-extension").start()

    def _finish_extension_op(self) -> None:
        self._pending_ext_install = None
        self.busy = False
        self.progress.configure(value=self.progress.cget("maximum"))
        self._set_controls_enabled(True)

    def _on_extension_installed(self, profile_name: str, st: extinst.InstallStatus) -> None:
        self._finish_extension_op()
        self.run_status_var.set(
            f"Расширение установлено в профиль «{profile_name}» ({time.strftime('%H:%M:%S')})."
        )
        self.run_status_label.configure(fg=ui.POSITIVE)
        self._append_log(
            f"Расширение «Пароли Helium Helper» установлено в профиль «{profile_name}» "
            f"(версия {st.version})."
        )
        if st.backup_dir:
            self._append_log(f"Резервная копия профиля: {st.backup_dir}")
        if st.registry_warnings:
            self._append_log(
                "! Предупреждения записи в реестр: " + "; ".join(st.registry_warnings[:3])
            )
        if not st.native_host_ok:
            self._append_log(
                "! Native messaging host не зарегистрирован: пароли из расширения не попадут в Login Data."
            )
        backup_line = f"\n\nРезервная копия профиля: {st.backup_dir}" if st.backup_dir else ""
        warnings = ""
        if st.registry_warnings:
            warnings = "\n\nПредупреждения записи в реестр: " + "; ".join(st.registry_warnings[:3])
        open_now = messagebox.askyesno(
            parent=self,
            title="Расширение установлено",
            message=(
                "Менеджер паролей «Пароли Helium Helper» установлен в Helium как расширение "
                f"в профиль «{profile_name}».\n\n"
                "Открыть Helium с менеджером паролей сейчас?\n\n"
                "При первом запуске нажмите иконку «Пароли Helium Helper» на панели расширений "
                "Helium → «Открыть менеджер» и создайте мастер-пароль. Пароли, сохранённые в "
                "расширении, дублируются в Login Data профиля Helium и доступны классическому "
                "автозаполнению Chrome; пока Helium открыт, изменения копятся в очереди и "
                "дописываются в Login Data сразу после его закрытия."
                + backup_line
                + warnings
            ),
        )
        if not open_now:
            return
        try:
            extinst.open_vault_in_helium(profile_name)
        except Exception as exc:
            messagebox.showerror(parent=self, title="Не удалось открыть Helium", message=str(exc))

    def _on_extension_install_failed(self, profile_name: str, error_text: str) -> None:
        self._finish_extension_op()
        self.run_status_var.set("Не удалось установить расширение — подробности в журнале.")
        self.run_status_label.configure(fg=ui.NEGATIVE)
        self._append_log(f"ОШИБКА установки расширения в профиль «{profile_name}»: {error_text}")
        messagebox.showerror(
            parent=self,
            title="Не удалось установить расширение",
            message=f"Расширение не установлено в профиль «{profile_name}»:\n\n{error_text}",
        )

    def _on_extension_close_failed(self, profile_name: str, remaining: list[tuple[int, str]]) -> None:
        self._finish_extension_op()
        self._set_helium_status(remaining)
        pids = sorted({pid for pid, _path in remaining})
        self.run_status_var.set("Helium не закрылся — расширение не установлено.")
        self.run_status_label.configure(fg=ui.WARNING)
        self._append_log(
            f"! Helium не закрыл окна за 12 секунд (осталось процессов: {len(pids)}); "
            "установка расширения отменена."
        )
        messagebox.showwarning(
            parent=self,
            title="Helium не закрылся",
            message=(
                f"Helium не закрыл окна за 12 секунд (осталось процессов: {len(pids)}), "
                "поэтому расширение в профиль "
                f"«{profile_name}» не установлено.\n\n"
                "Нажмите «Закрыть Helium» (при необходимости подтвердите принудительное завершение) "
                "или закройте его вручную, затем нажмите «Установить расширение» ещё раз."
            ),
        )

    # ------------------------------------------------------------------ log / queue
    def _append_log(self, line: str) -> None:
        text = line.rstrip("\n")
        tag = None
        if text.startswith("— "):
            tag = "section"
        elif "ОШИБКА" in text or text.lstrip().startswith("Ошибка") or "Не удалось" in text:
            tag = "err"
        elif "Предупреждение" in text or text.lstrip().startswith("!"):
            tag = "warn"
        self.log_text.configure(state="normal")
        if tag:
            self.log_text.insert("end", text + "\n", tag)
        else:
            self.log_text.insert("end", text + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _set_controls_enabled(self, enabled: bool) -> None:
        self.run_btn.set_enabled(enabled)
        self.profile_tree.set_enabled(enabled)
        self.helium_combo.set_enabled(enabled)
        self.ext_list.set_enabled(enabled)
        for chk in self._option_checks:
            chk.set_enabled(enabled)
        for btn in (*self._src_btns, *self._ext_btns, *self._csv_btns, self.refresh_btn):
            btn.set_enabled(enabled)
        if enabled:
            self._refresh_helium_status()
            self._refresh_extension_button()
        else:
            self.close_helium_btn.set_enabled(False)
            self.install_ext_btn.set_enabled(False)

    def _poll_queue(self) -> None:
        try:
            while True:
                try:
                    event = self.q.get_nowait()
                except queue.Empty:
                    break
                kind = event[0]
                if kind == "log":
                    self._append_log(event[1])
                elif kind == "progress":
                    _, done, total = event
                    self.progress.configure(maximum=max(int(total), 1), value=int(done))
                elif kind == "profile_stats":
                    self.profile_stats = event[1] or {}
                    self.stats_loaded = True
                    self._refresh_profile_tree_values()
                    self._on_profiles_changed()
                elif kind == "helium_closed":
                    self._handle_helium_closed(event[1])
                elif kind == "ext_installed":
                    self._on_extension_installed(event[1], event[2])
                elif kind == "ext_failed":
                    self._on_extension_install_failed(event[1], event[2])
                elif kind == "ext_close_failed":
                    self._on_extension_close_failed(event[1], event[2])
                elif kind == "done":
                    self._on_migration_done(event[1])
                elif kind == "failed":
                    self._on_migration_failed(event[1])
        finally:
            self.after(80, self._poll_queue)

    # ------------------------------------------------------------------ migration
    def _start_migration(self) -> None:
        if self.busy:
            return
        selected = self._selected_source_profiles()
        if not selected:
            messagebox.showwarning(
                parent=self, title="Профиль не выбран", message="Выберите хотя бы один профиль Chrome."
            )
            return
        target = self._selected_target_profile()
        if target is None:
            messagebox.showwarning(
                parent=self, title="Профиль Helium не выбран", message="Выберите профиль Helium."
            )
            return
        bm = bool(self.bm_var.get())
        pw = bool(self.pw_var.get())
        ext = bool(self.ext_var.get())
        extdata = bool(self.extdata_var.get())
        hist = bool(self.hist_var.get())
        autofill = bool(self.auto_var.get())
        if not any((bm, pw, ext, hist, autofill)):
            messagebox.showwarning(
                parent=self,
                title="Ничего не выбрано",
                message="Отметьте хотя бы один раздел для переноса.",
            )
            return

        ext_ids: set[str] = set()
        if ext:
            for eid, var in self.ext_vars.items():
                if var.get():
                    ext_ids.add(eid)
            if not ext_ids:
                messagebox.showwarning(
                    parent=self,
                    title="Расширения не выбраны",
                    message=(
                        "Не выбрано ни одного расширения для переноса.\n"
                        "Отметьте расширения в списке или снимите галочку «Расширения»."
                    ),
                )
                return

        if pw and self.csv_path:
            try:
                crypto.parse_chrome_csv(self.csv_path)
            except Exception as exc:
                messagebox.showerror(
                    parent=self,
                    title="Ошибка CSV",
                    message=(
                        f"Не удалось прочитать CSV-файл:\n{exc}\n\n"
                        "Выберите другой файл или нажмите «Убрать»."
                    ),
                )
                return

        if pw and not self.csv_path and self.stats_loaded:
            pw_v20 = sum(self.profile_stats.get(p.dir_name, {}).get("pw_v20", 0) for p in selected)
            if pw_v20 > 0:
                if not messagebox.askyesno(
                    parent=self,
                    title="Пароли v20 без CSV",
                    message=(
                        f"В выбранных профилях есть пароли формата v20 (около {pw_v20} шт.), "
                        "которые нельзя расшифровать без CSV-экспорта из Chrome.\n\n"
                        "Они не будут перенесены. Продолжить без CSV?\n\n"
                        "Совет: «Экспорт из Chrome» → «Экспорт паролей» → «Найти в „Загрузках“»."
                    ),
                    icon="warning",
                ):
                    return

        if winutil.find_helium_processes():
            self._refresh_helium_status()
            messagebox.showwarning(
                parent=self,
                title="Helium запущен",
                message=(
                    "Helium сейчас запущен. Нажмите «Закрыть Helium» (или закройте его вручную), "
                    "дождитесь статуса «Helium не запущен» и повторите запуск."
                ),
            )
            return

        options = MigrationOptions(
            source_profiles=[p.dir_name for p in selected],
            target_profile=target.dir_name,
            bookmarks=bm,
            passwords=pw,
            csv_path=self.csv_path if (pw and self.csv_path) else None,
            extensions=ext,
            extension_ids=ext_ids if ext else None,
            extension_data=extdata,
            history=hist,
            autofill=autofill,
        )

        self.busy = True
        self._set_controls_enabled(False)
        self.run_btn.configure(text="Перенос выполняется…")
        self.progress.configure(value=0, maximum=5)
        self.run_status_var.set("Выполняется перенос данных…")
        self.run_status_label.configure(fg=ui.TEXT_2)
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")
        self._append_log(
            f"Старт: {time.strftime('%d.%m.%Y %H:%M:%S')}; профили Chrome: "
            + ", ".join(p.label for p in selected)
            + f"; профиль Helium: {target.label}"
        )

        def work() -> None:
            try:
                report = migrate.run_migration(
                    options,
                    log=lambda line: self.q.put(("log", line)),
                    progress=lambda done, total: self.q.put(("progress", done, total)),
                )
                self.q.put(("done", report))
            except MigrationError as exc:
                self.q.put(("failed", str(exc)))
            except Exception as exc:
                self.q.put(("failed", f"{exc}\n\n{traceback.format_exc()}"))

        threading.Thread(target=work, daemon=True, name="hm-migrate").start()

    def _on_migration_done(self, report: migrate.MigrationReport) -> None:
        self.busy = False
        self.run_btn.configure(text="Перенести данные")
        self._set_controls_enabled(True)
        self.progress.configure(value=self.progress.cget("maximum"))
        if report.ok:
            self.run_status_var.set(
                f"Готово: {time.strftime('%H:%M:%S')}. Перезапустите Helium, чтобы изменения появились."
            )
            self.run_status_label.configure(fg=ui.POSITIVE)
        else:
            self.run_status_var.set(
                f"Завершено с ошибками: {time.strftime('%H:%M:%S')}. Подробности — в журнале."
            )
            self.run_status_label.configure(fg=ui.WARNING)
        # Обновляем список расширений (установленные в Helium теперь пропускаются) и сводки.
        self._on_profiles_changed()
        self._refresh_helium_status()

        summary = self._build_summary(report)
        if report.ok:
            messagebox.showinfo(parent=self, title="Перенос завершён", message=summary)
        else:
            messagebox.showwarning(parent=self, title="Перенос завершён с ошибками", message=summary)

    def _on_migration_failed(self, error_text: str) -> None:
        self.busy = False
        self.run_btn.configure(text="Перенести данные")
        self._set_controls_enabled(True)
        self.run_status_var.set("Не удалось выполнить перенос — см. журнал.")
        self.run_status_label.configure(fg=ui.NEGATIVE)
        self._append_log("ОШИБКА: " + error_text)
        messagebox.showerror(parent=self, title="Ошибка переноса", message=error_text)

    def _build_summary(self, report: migrate.MigrationReport) -> str:
        s = report.stats
        parts: list[str] = []
        bm = s.get("bookmarks")
        if isinstance(bm, dict) and "added_urls" in bm:
            line = (
                f"Закладки: добавлено {bm.get('added_urls', 0)} закладок и "
                f"{bm.get('added_folders', 0)} папок"
            )
            if bm.get("top_folder"):
                line += f" (папка «{bm['top_folder']}»)"
            line += "."
            if bm.get("skipped_duplicates"):
                line += f" Пропущено дубликатов: {bm['skipped_duplicates']}."
            parts.append(line)
        pw = s.get("passwords")
        if isinstance(pw, dict):
            parts.append(
                f"Пароли: записано {pw.get('inserted', 0)} "
                f"(из базы Chrome: {pw.get('inserted_from_db', 0)}, из CSV: {pw.get('inserted_from_csv', 0)}; "
                f"проверено расшифровкой: {pw.get('verified', 0)}); "
                f"уже были в Helium: {pw.get('skipped_existing', 0)}."
            )
            if pw.get("remaining_v20"):
                parts.append(
                    f"  ! Не перенесено паролей v20: {pw['remaining_v20']} — нужен CSV-экспорт из Chrome."
                )
            if pw.get("remaining_failed"):
                parts.append(f"  ! Не расшифровано по другим причинам: {pw['remaining_failed']}.")
        ex = s.get("extensions")
        if isinstance(ex, dict):
            parts.append(f"Расширения: добавлено {ex.get('added', 0)}.")
            for err in (ex.get("errors") or [])[:5]:
                parts.append(f"  ! {err}")
        hs = s.get("history")
        if isinstance(hs, dict):
            parts.append(
                f"История: добавлено адресов {hs.get('added_urls', 0)}, посещений {hs.get('added_visits', 0)} "
                f"(пропущено уже имеющихся: {hs.get('skipped_visits', 0)})."
            )
        au = s.get("autofill")
        if isinstance(au, dict):
            parts.append(
                f"Автозаполнение: добавлено записей {au.get('added', 0)} "
                f"(пропущено дубликатов: {au.get('skipped', 0)})."
            )
        if report.backup_dir:
            parts.append(f"Резервная копия: {report.backup_dir}")
        if report.errors:
            parts.append("Ошибки:")
            parts.extend("  • " + e for e in report.errors[:8])
        parts.append("")
        parts.append("Перезапустите Helium, чтобы изменения вступили в силу.")
        return "\n".join(parts)

    # ------------------------------------------------------------------ misc buttons
    def _open_passwords(self) -> None:
        if self.busy:
            messagebox.showinfo(
                parent=self,
                title="Идёт перенос",
                message="Дождитесь окончания переноса данных, затем откройте менеджер паролей.",
            )
            return
        win = self._pw_window
        if win is not None:
            try:
                if win.winfo_exists():
                    win.deiconify()
                    win.lift()
                    win.focus_force()
                    return
            except tk.TclError:
                pass
        self._pw_window = PasswordManagerWindow(self)

    def _on_password_window_closed(self) -> None:
        self._pw_window = None

    def _open_backup_folder(self) -> None:
        try:
            self.backup_root.mkdir(parents=True, exist_ok=True)
            os.startfile(str(self.backup_root))  # type: ignore[attr-defined]
        except Exception as exc:
            messagebox.showerror(parent=self, title="Ошибка", message=str(exc))

    def _on_close(self) -> None:
        if self.busy:
            if not messagebox.askyesno(
                parent=self,
                title="Перенос выполняется",
                message=(
                    "Перенос данных ещё выполняется. Закрытие окна прервёт его и может оставить "
                    "профиль Helium в непредсказуемом состоянии.\n\nВсё равно закрыть?"
                ),
                icon="warning",
            ):
                return
        self.destroy()


def main() -> None:
    app = MigratorApp()
    app.mainloop()


if __name__ == "__main__":  # pragma: no cover
    main()
