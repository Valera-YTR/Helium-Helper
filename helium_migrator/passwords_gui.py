"""Окно «Helium Helper — Пароли» — собственный менеджер паролей в составе программы.

Это дополнение к Helium, а не форк и не патч браузера: окно читает и пишет
`Login Data` выбранного профиля Helium (v10 + DPAPI-ключ из Local State).
Helium сразу использует эти записи для автозаполнения, а его обновления
не затрагивают формат хранилища и нашу программу.
"""
from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

from . import extension_install as extinst
from . import migrate, passwords, profiles, ui_kit as ui, vault, winutil
from .profiles import BrowserProfile

WINDOW_TITLE = "Helium Helper — Пароли"
DEFAULT_HINT = "Записи меняются при закрытом Helium. Перед каждым изменением создаётся резервная копия Login Data."


class Field(tk.Frame):
    """Поле ввода в стиле темы: подложка FIELD и тонкая рамка фокуса."""

    def __init__(
        self,
        parent: tk.Misc,
        textvariable: tk.StringVar,
        *,
        show: str = "",
        bg: str = ui.FIELD,
        font_key: str = "body",
    ) -> None:
        super().__init__(
            parent, bg=bg, highlightthickness=1,
            highlightbackground=ui.HAIRLINE_STRONG, highlightcolor=ui.ACCENT,
        )
        self._bg = bg
        self.entry = tk.Entry(
            self,
            textvariable=textvariable,
            show=show,
            bg=bg,
            fg=ui.TEXT,
            disabledbackground=bg,
            disabledforeground=ui.TEXT_DISABLED,
            readonlybackground=bg,
            insertbackground=ui.TEXT,
            insertwidth=1,
            selectbackground="#28395a",
            selectforeground=ui.TEXT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=ui.font_for(font_key),
        )
        self.entry.pack(fill="x", expand=True, padx=10, pady=8)
        self.entry.bind("<FocusIn>", self._focus_in, add="+")
        self.entry.bind("<FocusOut>", self._focus_out, add="+")

    def _focus_in(self, _e) -> None:
        self.configure(highlightbackground=ui.ACCENT, highlightcolor=ui.ACCENT)

    def _focus_out(self, _e) -> None:
        self.configure(highlightbackground=ui.HAIRLINE_STRONG, highlightcolor=ui.ACCENT)

    def set_enabled(self, enabled: bool) -> None:
        self.entry.configure(state="normal" if enabled else "disabled")
        self.configure(highlightbackground=ui.HAIRLINE_STRONG)

    def bind_entry(self, sequence: str, func) -> None:
        self.entry.bind(sequence, func, add="+")


class SearchField(tk.Frame):
    """Строка поиска с иконкой и подсказкой-плейсхолдером."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        bg: str = ui.FIELD,
        on_change=None,
        placeholder: str = "Поиск по сайту или логину",
    ) -> None:
        super().__init__(
            parent, bg=bg, highlightthickness=1,
            highlightbackground=ui.HAIRLINE_STRONG, highlightcolor=ui.ACCENT,
            height=34,
        )
        self._bg = bg
        self._on_change = on_change
        self._placeholder = placeholder
        self.var = tk.StringVar()
        icon = tk.Canvas(self, width=16, height=16, bg=bg, highlightthickness=0, bd=0)
        icon.pack(side="left", padx=(10, 4))
        ui.draw_icon(icon, "search", 0, 0, 16, ui.TEXT_3, 1.5)
        self.entry = tk.Entry(
            self,
            textvariable=self.var,
            bg=bg,
            fg=ui.TEXT,
            insertbackground=ui.TEXT,
            insertwidth=1,
            selectbackground="#28395a",
            selectforeground=ui.TEXT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=ui.font_for("body"),
        )
        self.entry.pack(side="left", fill="x", expand=True, padx=(0, 10), pady=7)
        self._ph_label = tk.Label(
            self, text=placeholder, bg=bg, fg=ui.TEXT_3, font=ui.font_for("body"),
            anchor="w", cursor="xterm",
        )
        self._ph_label.bind("<Button-1>", lambda _e: self.entry.focus_set())
        self.entry.bind("<FocusIn>", self._focus_in, add="+")
        self.entry.bind("<FocusOut>", self._focus_out, add="+")
        self.entry.bind("<Escape>", self._on_escape, add="+")
        self.var.trace_add("write", self._on_var)
        self._sync_placeholder()

    def get(self) -> str:
        return self.var.get()

    def clear(self) -> None:
        self.var.set("")

    def _on_var(self, *_args) -> None:
        self._sync_placeholder()
        if self._on_change is not None:
            self._on_change()

    def _sync_placeholder(self) -> None:
        if self.var.get():
            self._ph_label.place_forget()
        else:
            self._ph_label.place(in_=self.entry, x=1, rely=0.5, anchor="w")

    def _on_escape(self, _e) -> str:
        if self.var.get():
            self.clear()
        else:
            nxt = self.entry.tk_focusNext()
            if nxt is not None:
                nxt.focus_set()
        return "break"

    def _focus_in(self, _e) -> None:
        self.configure(highlightbackground=ui.ACCENT, highlightcolor=ui.ACCENT)

    def _focus_out(self, _e) -> None:
        self.configure(highlightbackground=ui.HAIRLINE_STRONG, highlightcolor=ui.ACCENT)


class PasswordManagerWindow(tk.Toplevel):
    """Дополнение к Helium: локальный менеджер паролей профиля."""

    def __init__(self, app: tk.Misc | None = None, initial_profile: str | None = None) -> None:
        super().__init__(app)
        self.app = app
        self._alive = True
        self.title(WINDOW_TITLE)
        self.configure(bg=ui.PAGE)
        self.minsize(1000, 700)

        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(1160, max(1000, sw - 160)), min(800, max(700, sh - 120))
        x, y = (sw - w) // 2, max(0, (sh - h) // 2 - 20)
        if app is not None:
            try:
                px, py = app.winfo_rootx(), app.winfo_rooty()
                pw, ph = app.winfo_width(), app.winfo_height()
                if pw > 50 and ph > 50:
                    x = px + (pw - w) // 2
                    y = py + (ph - h) // 2
            except tk.TclError:
                pass
        x = max(0, min(x, max(0, sw - w - 20)))
        y = max(0, min(y, max(0, sh - h - 60)))
        self.geometry(f"{w}x{h}+{x}+{y}")

        ico = ui.ASSETS / "app.ico"
        if ico.exists():
            try:
                self.iconbitmap(default=str(ico))
            except tk.TclError:
                pass
        self._logo: tk.PhotoImage | None = None

        self.helium_ud = winutil.helium_user_data()
        self.backup_root = migrate.default_backup_root()
        self.helium_profiles: list[BrowserProfile] = profiles.list_helium_profiles(self.helium_ud)
        self.profile: BrowserProfile | None = None

        self.entries: list[vault.VaultEntry] = []
        self.filtered: list[vault.VaultEntry] = []
        self.selected_id: int | None = None
        self.mode = "empty"  # empty | new | edit
        self._key: bytes | None = None
        self._key_error = ""
        self._db_error = ""
        self.helium_running: list[tuple[int, str]] = []
        self.ext_status: extinst.InstallStatus | None = None
        self._closing = False
        self._close_result: list[tuple[int, str]] | None = None
        self._busy = False

        self.profile_var = tk.StringVar(value="")
        self.site_var = tk.StringVar(value="")
        self.login_var = tk.StringVar(value="")
        self.password_var = tk.StringVar(value="")
        self.ext_status_var = tk.StringVar(value="Проверка расширения…")
        self.show_password_var = tk.BooleanVar(value=False)
        self.helium_status_var = tk.StringVar(value="Проверка состояния Helium…")
        self.count_var = tk.StringVar(value="")
        self.list_status_var = tk.StringVar(value=DEFAULT_HINT)
        self.editor_title_var = tk.StringVar(value="Пароли")
        self.editor_hint_var = tk.StringVar(value="")
        self.editor_msg_var = tk.StringVar(value="")

        self._build_ui()
        self._select_initial_profile(initial_profile)
        self._refresh_extension_status()
        self._bind_shortcuts()
        self.protocol("WM_DELETE_WINDOW", self.close)

        self._refresh_helium_status(reload_on_closed=False)
        self._reload(select_first=True)
        ui.apply_dark_titlebar(self)
        self.after(2000, self._poll_helium)

    # ------------------------------------------------------------------ build
    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self._build_header()
        self._build_statusbar()
        self._build_content()
        self._build_footer()

    def _build_header(self) -> None:
        header = tk.Frame(self, bg=ui.PAGE)
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(14, 0))
        header.columnconfigure(1, weight=1)

        self._logo = ui.load_photo("logo_48.png")
        if self._logo is not None:
            tk.Label(header, image=self._logo, bg=ui.PAGE, bd=0).grid(
                row=0, column=0, rowspan=2, sticky="w"
            )
        else:
            tk.Label(header, text="🔑", bg=ui.PAGE, fg=ui.TEXT, font=ui.font_for("wordmark")).grid(
                row=0, column=0, rowspan=2, sticky="w"
            )
        titles = tk.Frame(header, bg=ui.PAGE)
        titles.grid(row=0, column=1, rowspan=2, sticky="w", padx=(12, 12))
        tk.Label(
            titles, text="Helium Helper — Пароли", bg=ui.PAGE, fg=ui.TEXT,
            font=ui.font_for("wordmark"), anchor="w",
        ).pack(anchor="w")
        tk.Label(
            titles,
            text="Менеджер паролей: записи в Login Data и расширении, переживают обновления Helium",
            bg=ui.PAGE, fg=ui.TEXT_3, font=ui.font_for("label"), anchor="w",
        ).pack(anchor="w")

        prof = tk.Frame(header, bg=ui.PAGE)
        prof.grid(row=0, column=2, rowspan=2, sticky="e")
        tk.Label(
            prof, text="Профиль Helium", bg=ui.PAGE, fg=ui.TEXT_3,
            font=ui.font_for("small"), anchor="w",
        ).pack(anchor="w")
        labels = [p.label for p in self.helium_profiles]
        self.profile_combo = ui.SelectBox(
            prof, self.profile_var, values=labels, command=None, bg=ui.PAGE,
            height=36, min_width=260,
        )
        self.profile_combo.pack(anchor="e", pady=(4, 0))
        self.profile_combo.bind("<<ComboboxSelected>>", self._on_profile_changed)

    def _build_statusbar(self) -> None:
        bar = tk.Frame(self, bg=ui.PAGE)
        bar.grid(row=1, column=0, sticky="ew", padx=24, pady=(10, 0))
        bar.columnconfigure(1, weight=1)
        self._status_dot = tk.Canvas(bar, width=10, height=10, bg=ui.PAGE, highlightthickness=0, bd=0)
        self._status_dot.grid(row=0, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
        self._dot_id = self._status_dot.create_oval(1, 1, 9, 9, fill=ui.TEXT_3, outline="")
        self.helium_status_label = tk.Label(
            bar, textvariable=self.helium_status_var, bg=ui.PAGE, fg=ui.TEXT_2,
            font=ui.font_for("label"), justify="left", anchor="w",
        )
        self.helium_status_label.grid(row=0, column=1, sticky="ew", padx=(0, 12))
        self.refresh_btn = ui.Button(
            bar, "Обновить", self._on_refresh, kind="ghost", size="sm", bg=ui.PAGE, icon="refresh"
        )
        self.refresh_btn.grid(row=0, column=2, padx=(0, 4))
        self.close_btn = ui.Button(
            bar, "Закрыть Helium", self._close_helium, kind="secondary", size="sm", bg=ui.PAGE
        )
        self.close_btn.grid(row=0, column=3)

    def _build_content(self) -> None:
        content = tk.Frame(self, bg=ui.PAGE)
        content.grid(row=2, column=0, sticky="nsew", padx=24, pady=(10, 0))
        content.grid_rowconfigure(0, weight=1)
        content.grid_columnconfigure(0, weight=5, uniform="pw_cols")
        content.grid_columnconfigure(1, weight=4, uniform="pw_cols")

        # ---------------- список
        list_card = ui.Card(
            content, bg=ui.CARD, page_bg=ui.PAGE, radius=14, outline=ui.HAIRLINE,
            padding=(14, 12), fit_height=False,
        )
        list_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        self.list_card = list_card
        lb = list_card.body
        lb.columnconfigure(0, weight=1)
        lb.rowconfigure(1, weight=1)

        top = tk.Frame(lb, bg=ui.CARD)
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(0, weight=1)
        self.search = SearchField(top, bg=ui.FIELD, on_change=self._on_search_changed)
        self.search.grid(row=0, column=0, sticky="ew")
        self.count_label = tk.Label(
            top, textvariable=self.count_var, bg=ui.CARD, fg=ui.TEXT_3,
            font=ui.font_for("label"), anchor="e",
        )
        self.count_label.grid(row=0, column=1, sticky="e", padx=(12, 2))

        inset = ui.Card(
            lb, bg=ui.INSET, page_bg=ui.CARD, radius=10, outline=ui.HAIRLINE,
            padding=(2, 2), fit_height=False,
        )
        inset.grid(row=1, column=0, sticky="nsew", pady=(10, 8))
        ib = inset.body
        ib.columnconfigure(0, weight=1)
        ib.rowconfigure(0, weight=1)
        self.list = ui.PasswordList(
            ib, bg=ui.INSET, height=300, on_select=self._on_entry_selected,
            on_activate=self._on_entry_activated,
            empty_text="Паролей пока нет — нажмите «Новый пароль»",
        )
        self.list.grid(row=0, column=0, sticky="nsew")

        tools = tk.Frame(lb, bg=ui.CARD)
        tools.grid(row=2, column=0, sticky="ew")
        self.new_btn = ui.Button(
            tools, "Новый пароль", self._on_new_entry, kind="secondary", size="md",
            bg=ui.CARD, icon="plus",
        )
        self.new_btn.pack(side="left")
        self.import_btn = ui.Button(
            tools, "Импорт CSV…", self._import_csv, kind="secondary", size="md",
            bg=ui.CARD, icon="file",
        )
        self.import_btn.pack(side="left", padx=(6, 0))

        self.list_status_label = tk.Label(
            lb, textvariable=self.list_status_var, bg=ui.CARD, fg=ui.TEXT_3,
            font=ui.font_for("small"), anchor="w", justify="left",
        )
        self.list_status_label.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        list_card.bind(
            "<Configure>",
            lambda e: self.list_status_label.configure(wraplength=max(200, e.width - 48)),
            add="+",
        )

        # ---------------- редактор
        editor_card = ui.Card(
            content, bg=ui.CARD, page_bg=ui.PAGE, radius=14, outline=ui.HAIRLINE,
            padding=(18, 14), fit_height=False,
        )
        editor_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        self.editor_card = editor_card
        eb = editor_card.body
        eb.columnconfigure(0, weight=1)
        eb.rowconfigure(10, weight=1)

        tk.Label(
            eb, textvariable=self.editor_title_var, bg=ui.CARD, fg=ui.TEXT,
            font=ui.font_for("h1"), anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self.editor_hint_label = tk.Label(
            eb, textvariable=self.editor_hint_var, bg=ui.CARD, fg=ui.TEXT_3,
            font=ui.font_for("small"), anchor="w", justify="left",
        )
        self.editor_hint_label.grid(row=1, column=0, sticky="ew", pady=(4, 12))

        tk.Label(
            eb, text="Сайт", bg=ui.CARD, fg=ui.TEXT_2, font=ui.font_for("label"), anchor="w",
        ).grid(row=2, column=0, sticky="w")
        self.site_field = Field(eb, self.site_var, bg=ui.FIELD)
        self.site_field.grid(row=3, column=0, sticky="ew", pady=(4, 10))
        self.site_entry = self.site_field.entry

        login_head = tk.Frame(eb, bg=ui.CARD)
        login_head.grid(row=4, column=0, sticky="ew")
        login_head.columnconfigure(0, weight=1)
        tk.Label(
            login_head, text="Логин", bg=ui.CARD, fg=ui.TEXT_2, font=ui.font_for("label"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self.copy_login_btn = ui.Button(
            login_head, "Копировать", self._copy_login, kind="ghost", size="sm",
            bg=ui.CARD, icon="copy",
        )
        self.copy_login_btn.grid(row=0, column=1, sticky="e")
        self.login_field = Field(eb, self.login_var, bg=ui.FIELD)
        self.login_field.grid(row=5, column=0, sticky="ew", pady=(2, 10))
        self.login_entry = self.login_field.entry

        pw_head = tk.Frame(eb, bg=ui.CARD)
        pw_head.grid(row=6, column=0, sticky="ew")
        pw_head.columnconfigure(0, weight=1)
        tk.Label(
            pw_head, text="Пароль", bg=ui.CARD, fg=ui.TEXT_2, font=ui.font_for("label"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self.show_check = ui.CheckLabel(
            pw_head, self.show_password_var, "Показать", bg=ui.CARD,
            command=self._toggle_show, font_key="label", fg=ui.TEXT_2,
        )
        self.show_check.grid(row=0, column=1, sticky="e")
        self.password_field = Field(eb, self.password_var, show="•", bg=ui.FIELD)
        self.password_field.grid(row=7, column=0, sticky="ew", pady=(2, 8))
        self.password_entry = self.password_field.entry

        pw_tools = tk.Frame(eb, bg=ui.CARD)
        pw_tools.grid(row=8, column=0, sticky="ew")
        self.gen_btn = ui.Button(
            pw_tools, "Сгенерировать", self._generate_password, kind="secondary", size="sm",
            bg=ui.CARD, icon="refresh",
        )
        self.gen_btn.pack(side="left")
        self.copy_password_btn = ui.Button(
            pw_tools, "Копировать пароль", self._copy_password, kind="ghost", size="sm",
            bg=ui.CARD, icon="copy",
        )
        self.copy_password_btn.pack(side="right")

        self.editor_msg_label = tk.Label(
            eb, textvariable=self.editor_msg_var, bg=ui.CARD, fg=ui.TEXT_3,
            font=ui.font_for("small"), anchor="w", justify="left",
        )
        self.editor_msg_label.grid(row=9, column=0, sticky="ew", pady=(10, 0))
        editor_card.bind(
            "<Configure>",
            lambda e: (
                self.editor_msg_label.configure(wraplength=max(180, e.width - 52)),
                self.editor_hint_label.configure(wraplength=max(180, e.width - 52)),
            ),
            add="+",
        )

        actions = tk.Frame(eb, bg=ui.CARD)
        actions.grid(row=11, column=0, sticky="ew", pady=(8, 0))
        actions.columnconfigure(0, weight=1)
        self.save_btn = ui.Button(
            actions, "Сохранить", self._save_entry, kind="primary", size="md",
            bg=ui.CARD, icon="check",
        )
        self.save_btn.grid(row=0, column=0, sticky="w")
        self.delete_btn = ui.Button(
            actions, "Удалить", self._delete_entry, kind="danger", size="md",
            bg=ui.CARD, icon="trash",
        )
        self.delete_btn.grid(row=0, column=1, sticky="e")

    def _build_footer(self) -> None:
        footer = tk.Frame(self, bg=ui.PAGE)
        footer.grid(row=3, column=0, sticky="ew", padx=24, pady=(8, 12))
        footer.columnconfigure(0, weight=1)

        extbar = tk.Frame(footer, bg=ui.PAGE)
        extbar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        extbar.columnconfigure(0, weight=1)
        ext_titles = tk.Frame(extbar, bg=ui.PAGE)
        ext_titles.grid(row=0, column=0, sticky="w")
        tk.Label(
            ext_titles, text="Расширение «Пароли Helium Helper» в Helium", bg=ui.PAGE,
            fg=ui.TEXT_2, font=ui.font_for("label"), anchor="w",
        ).pack(anchor="w")
        self.ext_status_label = tk.Label(
            ext_titles, textvariable=self.ext_status_var, bg=ui.PAGE, fg=ui.TEXT_3,
            font=ui.font_for("small"), anchor="w", justify="left",
        )
        self.ext_status_label.pack(anchor="w")

        ext_btns = tk.Frame(extbar, bg=ui.PAGE)
        ext_btns.grid(row=0, column=1, sticky="e", padx=(12, 0))
        self.install_ext_btn = ui.Button(
            ext_btns, "Установить расширение", self._install_extension, kind="secondary", size="sm",
            bg=ui.PAGE, icon="plus",
        )
        self.install_ext_btn.pack(side="left")
        self.open_ext_btn = ui.Button(
            ext_btns, "Открыть в Helium", self._open_extension, kind="ghost", size="sm",
            bg=ui.PAGE, icon="external",
        )
        self.open_ext_btn.pack(side="left", padx=(6, 0))

        self.footer_label = tk.Label(
            footer,
            text=(
                "Пароли хранятся локально: в Login Data профиля Helium (шифрование ключом Windows/DPAPI) "
                "и в отдельном шифрованном хранилище расширения «Пароли Helium Helper» внутри Helium. "
                "Установка расширения не патчит файлы браузера и переживает его обновления."
            ),
            bg=ui.PAGE, fg=ui.TEXT_3, font=ui.font_for("small"), anchor="w", justify="left",
        )
        self.footer_label.grid(row=1, column=0, sticky="ew")
        footer.bind(
            "<Configure>",
            lambda e: self.footer_label.configure(wraplength=max(300, e.width - 4)),
            add="+",
        )

    def _bind_shortcuts(self) -> None:
        self.bind("<Control-f>", self._shortcut_search)
        self.bind("<Control-n>", self._shortcut_new)
        self.bind("<Control-s>", self._shortcut_save)

    def _shortcut_search(self, _e) -> str:
        self.search.entry.focus_set()
        self.search.entry.select_range(0, "end")
        return "break"

    def _shortcut_new(self, _e) -> str:
        if not self.new_btn.cget("state") == "disabled":
            self._on_new_entry()
        return "break"

    def _shortcut_save(self, _e) -> str:
        if self.save_btn.cget("state") != "disabled":
            self._save_entry()
        return "break"

    # ------------------------------------------------------------------ helpers
    def _select_initial_profile(self, initial_profile: str | None) -> None:
        names = [p.dir_name for p in self.helium_profiles]
        chosen: BrowserProfile | None = None
        wanted = initial_profile
        if not wanted and self.app is not None and hasattr(self.app, "_selected_target_profile"):
            try:
                p = self.app._selected_target_profile()
                if p is not None:
                    wanted = p.dir_name
            except Exception:
                wanted = None
        if wanted:
            chosen = next((p for p in self.helium_profiles if p.dir_name == wanted), None)
        if chosen is None:
            last = profiles.last_used_profile_name(self.helium_ud)
            chosen = next((p for p in self.helium_profiles if p.dir_name == last), None)
        if chosen is None and self.helium_profiles:
            chosen = self.helium_profiles[0]
        self.profile = chosen
        labels = [p.label for p in self.helium_profiles]
        self.profile_combo.configure(values=labels)
        if chosen is not None:
            self.profile_var.set(chosen.label)
        else:
            self.profile_var.set("")

    def _db_path(self) -> Path | None:
        if self.profile is None:
            return None
        return vault.login_db_path(self.profile)

    def _set_dot(self, color: str) -> None:
        try:
            self._status_dot.itemconfigure(self._dot_id, fill=color)
        except tk.TclError:
            pass

    def _set_list_status(self, text: str, tone: str = "muted") -> None:
        colors = {
            "muted": ui.TEXT_3, "ok": ui.POSITIVE, "warn": ui.WARNING, "err": ui.NEGATIVE,
            "info": ui.TEXT_2,
        }
        self.list_status_var.set(text)
        self.list_status_label.configure(fg=colors.get(tone, ui.TEXT_3))

    def _set_editor_msg(self, text: str, tone: str = "muted") -> None:
        colors = {
            "muted": ui.TEXT_3, "ok": ui.POSITIVE, "warn": ui.WARNING, "err": ui.NEGATIVE,
        }
        self.editor_msg_var.set(text)
        self.editor_msg_label.configure(fg=colors.get(tone, ui.TEXT_3))

    def _entry_by_id(self, entry_id: int | None) -> vault.VaultEntry | None:
        if entry_id is None:
            return None
        return next((e for e in self.entries if e.id == entry_id), None)

    def _site_for_entry(self, entry: vault.VaultEntry) -> str:
        return entry.display_site or entry.display_url or "—"

    # ------------------------------------------------------------------ data
    def _reload(self, select_first: bool = False, select_id: int | None = None) -> None:
        if not self._alive:
            return
        prev_id = select_id if select_id is not None else self.selected_id
        self.entries = []
        self._key = None
        self._key_error = ""
        self._db_error = ""
        if self.profile is None:
            self._apply_filter(select_id=None)
            self._show_empty_editor("Профили Helium не найдены", "Запустите Helium хотя бы один раз, чтобы появился профиль.")
            self._update_write_state()
            return
        try:
            self._key = vault.helium_key(self.helium_ud)
        except vault.VaultError as exc:
            self._key_error = str(exc)
        db_path = self._db_path()
        if db_path is None or not db_path.exists():
            self._db_error = "В профиле Helium ещё нет файла Login Data — запустите Helium один раз."
        else:
            try:
                self.entries = vault.load_entries(db_path, self._key)
            except Exception as exc:
                self._db_error = f"Не удалось прочитать Login Data: {exc}"
                self.entries = []

        keep_selection = prev_id if self._entry_by_id(prev_id) is not None else None
        self._apply_filter(select_id=keep_selection)
        if keep_selection is not None:
            self._load_entry_into_editor(keep_selection)
        elif select_first and self.filtered:
            first_id = self.filtered[0].id
            self.selected_id = first_id
            self.mode = "edit"
            self.list.select_id(first_id, emit=False)
            self._load_entry_into_editor(first_id)
        elif self.mode == "new":
            pass  # оставляем черновик нового пароля как есть
        else:
            self._clear_selection_and_editor()
        self._update_write_state()

    def _apply_filter(self, select_id: int | None = None) -> None:
        query = self.search.get().strip().lower()
        if query:
            self.filtered = [
                e for e in self.entries
                if query in e.display_site.lower()
                or query in e.display_url.lower()
                or query in e.username.lower()
            ]
        else:
            self.filtered = list(self.entries)
        items = [
            {
                "id": e.id,
                "site": self._site_for_entry(e),
                "username": e.username,
                "locked": e.password is None,
            }
            for e in self.filtered
        ]
        self.list.set_items(items)
        total = len(self.entries)
        if query:
            self.count_var.set(f"Найдено: {len(self.filtered)} из {total}")
        else:
            self.count_var.set(f"Паролей: {total}")
        if select_id is not None and any(e.id == select_id for e in self.filtered):
            self.list.select_id(select_id, emit=False)
        elif self.selected_id is not None and not any(e.id == self.selected_id for e in self.filtered):
            try:
                self.list._selected = None
                self.list._draw()
            except Exception:
                pass

    def _on_search_changed(self) -> None:
        self._apply_filter()
        query = self.search.get().strip()
        if query and not self.filtered:
            self._set_list_status("По запросу ничего не найдено.", "muted")
        elif query:
            self._set_list_status(f"Показано {len(self.filtered)} из {len(self.entries)}.", "muted")
        elif not (self._key_error or self._db_error):
            self._set_list_status(DEFAULT_HINT, "muted")

    def _on_profile_changed(self, _event=None) -> None:
        label = self.profile_var.get()
        prof = next((p for p in self.helium_profiles if p.label == label), None)
        if prof is None or (self.profile is not None and prof.dir_name == self.profile.dir_name):
            return
        self.profile = prof
        self.mode = "empty"
        self.selected_id = None
        self._refresh_extension_status()
        self._set_list_status(DEFAULT_HINT, "muted")
        self._set_editor_msg("", "muted")
        self._reload(select_first=True)

    def _on_refresh(self) -> None:
        self._refresh_helium_status(reload_on_closed=False)
        self._refresh_extension_status()
        self._reload()
        if self._key_error or self._db_error:
            self._set_list_status(self._key_error or self._db_error, "warn")
        elif self.mode != "new":
            self._set_list_status(
                f"Список обновлён: {len(self.entries)} {self._plural_entries(len(self.entries))}.",
                "muted",
            )

    @staticmethod
    def _plural_entries(n: int) -> str:
        n = abs(int(n))
        if n % 10 == 1 and n % 100 != 11:
            return "запись"
        if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
            return "записи"
        return "записей"

    # ------------------------------------------------------------------ editor state
    def _show_empty_editor(self, title: str = "Выберите запись", hint: str = "") -> None:
        self.mode = "empty"
        self.selected_id = None
        self.editor_title_var.set(title)
        self.editor_hint_var.set(hint)
        self._set_editor_msg("", "muted")
        self.site_var.set("")
        self.login_var.set("")
        self.password_var.set("")
        self.show_password_var.set(False)
        self._apply_show_password()
        self._set_fields_enabled(False)
        self._update_write_state()

    def _clear_selection_and_editor(self) -> None:
        self.selected_id = None
        if self.entries:
            self._show_empty_editor(
                "Выберите запись",
                "Выберите пароль в списке слева или нажмите «Новый пароль».",
            )
        else:
            self._show_empty_editor(
                "Добавьте первый пароль",
                "Нажмите «Новый пароль» — запись сохранится в Login Data Helium, и браузер сразу начнёт её подставлять.",
            )

    def _set_fields_enabled(self, enabled: bool) -> None:
        for field in (self.site_field, self.login_field, self.password_field):
            field.set_enabled(enabled)
        self.show_check.set_enabled(enabled)
        self.gen_btn.set_enabled(enabled)
        self.copy_login_btn.set_enabled(enabled)
        self.copy_password_btn.set_enabled(enabled)

    def _apply_show_password(self) -> None:
        self.password_entry.configure(show="" if self.show_password_var.get() else "•")

    def _load_entry_into_editor(self, entry_id: int) -> None:
        entry = self._entry_by_id(entry_id)
        if entry is None:
            return
        self.mode = "edit"
        self.selected_id = entry.id
        self.list.select_id(entry.id, emit=False)
        self.editor_title_var.set(self._site_for_entry(entry))
        hint_parts: list[str] = []
        if entry.date_modified:
            hint_parts.append(f"изменён {vault.format_us(entry.date_modified)}")
        if entry.times_used:
            hint_parts.append(f"использован: {entry.times_used}")
        if entry.date_created and not entry.date_modified:
            hint_parts.append(f"создан {vault.format_us(entry.date_created)}")
        hint = " · ".join(hint_parts) if hint_parts else "Сохранённая запись"
        self.editor_hint_var.set(hint)
        self.site_var.set(entry.origin_url or entry.signon_realm or "")
        self.login_var.set(entry.username or "")
        self.password_var.set(entry.password or "")
        self.show_password_var.set(False)
        self._apply_show_password()
        self._set_fields_enabled(True)
        if entry.password is None:
            if entry.scheme == "locked":
                self._set_editor_msg(
                    "Ключ шифрования недоступен: пароль не расшифрован. Введите новый пароль и сохраните.",
                    "warn",
                )
            else:
                self._set_editor_msg(
                    f"Пароль в формате «{entry.scheme}» не удалось расшифровать. Введите новый пароль и сохраните.",
                    "warn",
                )
        else:
            self._set_editor_msg("", "muted")
        self._update_write_state()

    def _on_entry_selected(self, entry_id: int) -> None:
        entry = self._entry_by_id(entry_id)
        if entry is None:
            return
        self._load_entry_into_editor(entry_id)
        if self.helium_running:
            self._set_list_status(DEFAULT_HINT, "muted")

    def _on_entry_activated(self, entry_id: int) -> None:
        if self._entry_by_id(entry_id) is not None:
            self._load_entry_into_editor(entry_id)
            self.site_entry.focus_set()

    def _on_new_entry(self) -> None:
        if self.helium_running:
            return
        self.mode = "new"
        self.selected_id = None
        self.list.select_id(None, emit=False)
        self.editor_title_var.set("Новый пароль")
        self.editor_hint_var.set(
            "Запись будет добавлена в Login Data Helium и сразу станет доступна для автозаполнения."
        )
        self.site_var.set("")
        self.login_var.set("")
        self.password_var.set("")
        self.show_password_var.set(False)
        self._apply_show_password()
        self._set_editor_msg("", "muted")
        self._set_fields_enabled(True)
        self._update_write_state()
        self.site_entry.focus_set()

    def _toggle_show(self) -> None:
        self._apply_show_password()

    def _generate_password(self) -> None:
        pwd = vault.generate_password(20)
        self.password_var.set(pwd)
        self.show_password_var.set(True)
        self._apply_show_password()
        self._set_editor_msg("Сгенерирован пароль из 20 символов — сохраните запись.", "info")

    def _copy_to_clipboard(self, value: str, what: str) -> None:
        if not value:
            self._set_editor_msg(f"Нечего копировать: поле «{what}» пустое.", "warn")
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(value)
            self.update_idletasks()
            self._set_editor_msg(f"{what} скопирован в буфер обмена.", "ok")
        except tk.TclError as exc:
            self._set_editor_msg(f"Не удалось скопировать: {exc}", "err")

    def _copy_login(self) -> None:
        self._copy_to_clipboard(self.login_var.get(), "Логин")

    def _copy_password(self) -> None:
        self._copy_to_clipboard(self.password_var.get(), "Пароль")

    # ------------------------------------------------------------------ writes
    def _refresh_helium_status(self, reload_on_closed: bool = True) -> None:
        if not self._alive:
            return
        try:
            running = winutil.find_helium_processes()
        except Exception:
            running = []
        was_running = bool(self.helium_running)
        self._set_helium_status(running)
        if was_running and not running and reload_on_closed:
            self._reload()

    def _set_helium_status(self, running: list[tuple[int, str]]) -> None:
        self.helium_running = running
        if running:
            pids = sorted({pid for pid, _path in running})
            self.helium_status_var.set(
                f"Helium запущен (процессов: {len(pids)}). Чтобы менять пароли, закройте его — чтение и копирование работают."
            )
            self.helium_status_label.configure(fg=ui.TEXT_2)
            self._set_dot(ui.WARNING)
            if not self._closing:
                self.close_btn.set_enabled(True)
        else:
            self.helium_status_var.set("Helium не запущен — можно добавлять, изменять и удалять пароли.")
            self.helium_status_label.configure(fg=ui.TEXT_2)
            self._set_dot(ui.POSITIVE)
            self.close_btn.set_enabled(False)
        self._update_write_state()
        self._refresh_extension_status()

    def _update_write_state(self) -> None:
        if not self._alive:
            return
        writable = bool(
            not self.helium_running and not self._closing and not self._busy
            and self._key is not None and self.profile is not None and not self._db_error
        )
        self.save_btn.set_enabled(writable and self.mode in ("new", "edit"))
        self.delete_btn.set_enabled(writable and self.mode == "edit" and self.selected_id is not None)
        self.new_btn.set_enabled(writable)
        self.import_btn.set_enabled(writable)
        ext_installable = bool(
            not self.helium_running and not self._closing and not self._busy
            and self.profile is not None
        )
        self.install_ext_btn.set_enabled(ext_installable)
        self.open_ext_btn.set_enabled(bool(
            self.profile is not None and not self._busy and not self._closing
            and self.ext_status is not None and self.ext_status.installed
        ))
        if not writable and self._key_error:
            self._set_list_status(self._key_error, "warn")
        elif not writable and self._db_error:
            self._set_list_status(self._db_error, "warn")

    def _poll_helium(self) -> None:
        if not self._alive:
            return
        if not self._closing:
            try:
                running = winutil.find_helium_processes()
            except Exception:
                running = self.helium_running
            was_running = bool(self.helium_running)
            was_there = bool(self.helium_running)
            if bool(running) != was_running or (was_there and not running):
                self._set_helium_status(running)
                if not running:
                    self._reload()
                    self._set_list_status(
                        "Helium закрыт — список обновлён. Можно менять пароли.", "info"
                    )
        if self._alive:
            self.after(2000, self._poll_helium)

    def _close_helium(self) -> None:
        if self._closing or not self.helium_running:
            self._refresh_helium_status(reload_on_closed=False)
            return
        self._closing = True
        self._close_result = None
        self.close_btn.set_enabled(False)
        self.helium_status_var.set("Закрываю окна Helium…")
        self.helium_status_label.configure(fg=ui.WARNING)
        self._set_dot(ui.WARNING)
        self._update_write_state()

        def work() -> None:
            remaining = winutil.close_helium_gracefully(12.0)
            self._close_result = remaining

        threading.Thread(target=work, daemon=True, name="pw-close-helium").start()
        self.after(150, self._poll_close)

    def _poll_close(self) -> None:
        if not self._alive:
            return
        if self._close_result is None:
            self.after(150, self._poll_close)
            return
        remaining = self._close_result
        self._close_result = None
        self._closing = False
        if not remaining:
            self._set_helium_status([])
            self._reload()
            self._set_list_status("Helium закрыт — можно менять пароли.", "info")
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
            self.after(1200, self._after_force_kill)

    def _after_force_kill(self) -> None:
        if not self._alive:
            return
        try:
            running = winutil.find_helium_processes()
        except Exception:
            running = []
        self._set_helium_status(running)
        if running:
            messagebox.showwarning(
                parent=self,
                title="Helium всё ещё запущен",
                message=(
                    "Не удалось завершить все процессы Helium. Закройте его вручную "
                    "и нажмите «Обновить»."
                ),
            )
        else:
            self._reload()
            self._set_list_status("Helium закрыт — можно менять пароли.", "info")

    def _make_backup(self, reason: str) -> bool:
        if self.profile is None:
            return False
        try:
            vault.backup_login_data(self.backup_root, self.profile.path, reason)
            return True
        except Exception as exc:
            self._set_editor_msg(f"Не удалось создать резервную копию Login Data: {exc}", "err")
            return False

    def _save_entry(self) -> None:
        if self._busy or self.helium_running or self._closing:
            return
        if self._key is None:
            self._set_editor_msg(self._key_error or "Ключ шифрования Helium недоступен.", "err")
            return
        db_path = self._db_path()
        if db_path is None:
            return
        site = self.site_var.get().strip()
        login = self.login_var.get().strip()
        password = self.password_var.get()
        if not site:
            self._set_editor_msg("Укажите адрес сайта, например https://example.com", "err")
            self.site_entry.focus_set()
            return
        if not password:
            self._set_editor_msg("Введите пароль.", "err")
            self.password_entry.focus_set()
            return
        mode = self.mode
        if mode not in ("new", "edit"):
            return
        self._busy = True
        self._update_write_state()
        try:
            try:
                clean_url = vault.normalize_url(site)
            except vault.VaultError as exc:
                self._set_editor_msg(str(exc), "err")
                return
            reason = "add" if mode == "new" else "update"
            if not self._make_backup(reason):
                return
            try:
                if mode == "edit" and self.selected_id is not None:
                    vault.update_entry(db_path, self._key, self.selected_id, clean_url, login, password)
                    saved_id = self.selected_id
                    ok_text = "Изменения сохранены."
                else:
                    saved_id = vault.add_entry(db_path, self._key, clean_url, login, password)
                    ok_text = "Пароль сохранён — Helium сразу начнёт его подставлять."
            except vault.VaultError as exc:
                self._set_editor_msg(str(exc), "err")
                return
            except Exception as exc:
                self._set_editor_msg(f"Не удалось сохранить пароль: {exc}", "err")
                return
            self._busy = False
            self.selected_id = saved_id
            self.mode = "edit"
            self._reload(select_id=saved_id)
            self._set_editor_msg(ok_text, "ok")
            self._set_list_status(DEFAULT_HINT, "muted")
        finally:
            self._busy = False
            self._update_write_state()

    def _delete_entry(self) -> None:
        if self._busy or self.helium_running or self._closing:
            return
        if self.mode != "edit" or self.selected_id is None:
            return
        entry = self._entry_by_id(self.selected_id)
        if entry is None:
            return
        if self._key is None:
            self._set_editor_msg(self._key_error or "Ключ шифрования Helium недоступен.", "err")
            return
        db_path = self._db_path()
        if db_path is None:
            return
        name = self._site_for_entry(entry)
        login = entry.username or "логин не указан"
        if not messagebox.askyesno(
            parent=self,
            title="Удалить пароль?",
            message=f"Удалить пароль для {name} ({login})?\n\nПеред удалением будет создана резервная копия Login Data.",
            icon="warning",
        ):
            return
        self._busy = True
        self._update_write_state()
        try:
            if not self._make_backup("delete"):
                return
            try:
                vault.delete_entry(db_path, entry.id)
            except vault.VaultError as exc:
                self._set_editor_msg(str(exc), "err")
                return
            except Exception as exc:
                self._set_editor_msg(f"Не удалось удалить пароль: {exc}", "err")
                return
            self._busy = False
            self._reload(select_first=True)
            self._set_list_status(f"Пароль для {name} удалён.", "info")
        finally:
            self._busy = False
            self._update_write_state()

    def _import_csv(self) -> None:
        if self._busy or self.helium_running or self._closing:
            return
        if self._key is None:
            self._set_list_status(self._key_error or "Ключ шифрования Helium недоступен.", "err")
            return
        db_path = self._db_path()
        if db_path is None:
            return
        initial = Path.home() / "Downloads"
        if not initial.is_dir():
            initial = Path.home()
        path = filedialog.askopenfilename(
            parent=self,
            title="Выберите CSV с паролями (экспорт Chrome)",
            initialdir=str(initial),
            filetypes=[("CSV-файлы", "*.csv"), ("Все файлы", "*.*")],
        )
        if not path:
            return
        self._busy = True
        self._update_write_state()
        try:
            if not self._make_backup("import_csv"):
                return
            try:
                stats = vault.import_csv(db_path, self._key, path)
            except vault.VaultError as exc:
                self._set_list_status(str(exc), "err")
                return
            except Exception as exc:
                self._set_list_status(f"Не удалось импортировать CSV: {exc}", "err")
                return
            self._busy = False
            self._reload()
            parts = [f"добавлено: {stats.inserted}"]
            if stats.skipped_existing:
                parts.append(f"уже было: {stats.skipped_existing}")
            if stats.failed:
                parts.append(f"ошибок: {stats.failed}")
            if stats.skipped_no_plaintext:
                parts.append(f"без пароля: {stats.skipped_no_plaintext}")
            summary = "Импорт CSV — " + ", ".join(parts) + "."
            if stats.inserted:
                self._set_list_status(summary, "ok")
            elif stats.failed:
                detail = stats.errors[0] if stats.errors else ""
                self._set_list_status(summary + (f" {detail}" if detail else ""), "err")
            else:
                self._set_list_status(summary, "warn")
        finally:
            self._busy = False
            self._update_write_state()

    # ------------------------------------------------------------------ extension
    def _refresh_extension_status(self) -> None:
        if not self._alive:
            return
        self.ext_status = None
        if self.profile is None:
            self.ext_status_var.set("профиль Helium не выбран")
            self.install_ext_btn.configure(text="Установить расширение")
            self._update_write_state()
            return
        try:
            st = extinst.install_status(self.helium_ud, self.profile.dir_name)
        except Exception as exc:
            self.ext_status_var.set(f"ошибка проверки расширения: {exc}")
            self.install_ext_btn.configure(text="Установить расширение")
            self._update_write_state()
            return
        self.ext_status = st
        if st.installed and not st.needs_update:
            self.ext_status_var.set(
                f"установлено в профиль «{self.profile.dir_name}» · версия {st.version}"
            )
            btn_text = "Переустановить"
        elif st.installed:
            self.ext_status_var.set(
                f"установлено в профиль «{self.profile.dir_name}» · доступно обновление до {st.version}"
            )
            btn_text = "Обновить расширение"
        elif st.entry_path:
            self.ext_status_var.set("файлы расширения не найдены — нажмите «Установить расширение»")
            btn_text = "Восстановить расширение"
        else:
            if self.helium_running:
                self.ext_status_var.set(
                    "не установлено · закройте Helium и нажмите «Установить расширение»"
                )
            else:
                self.ext_status_var.set(
                    "не установлено · нажмите «Установить расширение»"
                )
            btn_text = "Установить расширение"
        self.install_ext_btn.configure(text=btn_text)
        self._update_write_state()

    def _install_extension(self) -> None:
        if self._busy or self._closing or self.profile is None:
            return
        if self.helium_running:
            messagebox.showinfo(
                parent=self,
                title="Helium запущен",
                message=(
                    "Чтобы установить или обновить расширение, закройте Helium "
                    "(кнопка «Закрыть Helium»), затем нажмите «Установить расширение»."
                ),
            )
            return
        self._busy = True
        self._update_write_state()
        self._set_list_status("Устанавливаю расширение в профиль Helium…", "muted")
        try:
            st = extinst.install_extension(
                self.helium_ud, self.profile.dir_name, backup_root=self.backup_root
            )
        except extinst.ExtensionInstallError as exc:
            self._busy = False
            self._set_list_status(f"Расширение не установлено: {exc}", "err")
            messagebox.showerror(
                parent=self, title="Не удалось установить расширение", message=str(exc)
            )
            self._refresh_extension_status()
            return
        except Exception as exc:
            self._busy = False
            self._set_list_status(f"Расширение не установлено: {exc}", "err")
            messagebox.showerror(
                parent=self, title="Не удалось установить расширение", message=str(exc)
            )
            self._refresh_extension_status()
            return
        self._busy = False
        self._refresh_extension_status()
        self._set_list_status(
            f"Расширение установлено в профиль «{self.profile.dir_name}» (native-хост для записи в Login Data зарегистрирован). "
            "Откройте менеджер паролей кнопкой «Открыть в Helium» или через иконку расширения в Helium.",
            "ok",
        )
        backup_line = f"\n\nРезервная копия профиля: {st.backup_dir}" if st.backup_dir else ""
        warnings = ""
        if st.registry_warnings:
            warnings = "\n\nПредупреждения записи в реестр: " + "; ".join(st.registry_warnings[:3])
        messagebox.showinfo(
            parent=self,
            title="Расширение установлено",
            message=(
                "Менеджер паролей «Пароли Helium Helper» установлен в Helium как расширение "
                f"в профиль «{self.profile.dir_name}».\n\n"
                "1. Запустите Helium (или нажмите «Открыть в Helium»).\n"
                "2. На панели расширений нажмите иконку «Пароли Helium Helper» → «Открыть менеджер» "
                "и создайте мастер-пароль.\n"
                "3. Пароли, сохранённые в расширении, дублируются в Login Data профиля Helium "
                "и доступны классическому автозаполнению Chrome. Пока Helium открыт, изменения "
                "копятся в очереди и дописываются в Login Data сразу после его закрытия."
                + backup_line
                + warnings
            ),
        )

    def _open_extension(self) -> None:
        if self.profile is None:
            return
        if self.ext_status is None or not self.ext_status.installed:
            self._set_list_status(
                "Расширение ещё не установлено в этот профиль — нажмите «Установить расширение».", "warn"
            )
            return
        try:
            extinst.open_vault_in_helium(self.profile.dir_name)
        except extinst.ExtensionInstallError as exc:
            messagebox.showerror(
                parent=self, title="Не удалось открыть Helium", message=str(exc)
            )
            return
        self._set_list_status("Открываю «Пароли Helium Helper» в Helium…", "info")

    # ------------------------------------------------------------------ close
    def close(self) -> None:
        if not self._alive:
            return
        self._alive = False
        if self.app is not None and hasattr(self.app, "_on_password_window_closed"):
            try:
                self.app._on_password_window_closed()
            except Exception:
                pass
        try:
            self.destroy()
        except tk.TclError:
            pass
