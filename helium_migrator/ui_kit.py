"""Кастомные виджеты и тема для GUI переноса Chrome → Helium.

Всё нарисовано на tk.Canvas: карточки со скруглёнными углами, кнопки,
флажки, выпадающий список, список профилей, список расширений, полоса
прогресса и тонкий скроллбар. Никаких внешних зависимостей, кроме tkinter.
"""
from __future__ import annotations

import os
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from typing import Callable, Iterable, Sequence

from . import paths

# --------------------------------------------------------------------- theme
PAGE = "#0b0e14"
CARD = "#121722"
INSET = "#0c1119"
FIELD = "#1a2130"
FIELD_HOVER = "#212b3e"
ROW_HOVER = "#171f2c"
ROW_SELECTED = "#1c2739"
HAIRLINE = "#222b3a"
HAIRLINE_STRONG = "#303c52"
TEXT = "#eef1f6"
TEXT_2 = "#a8b0c0"
TEXT_3 = "#7c8699"
TEXT_DISABLED = "#515c70"
ACCENT = "#3d5be4"
ACCENT_HOVER = "#4a68f0"
ACCENT_PRESS = "#3350cf"
ACCENT_TEXT = "#8fa6ff"
ACCENT_SOFT = "#1a2542"
POSITIVE = "#4cc38a"
WARNING = "#e3a64f"
NEGATIVE = "#ef6b6e"
CHECK_BG = "#0f141d"

FONT: dict[str, tuple] = {}
_METRICS: dict[tuple, tkfont.Font] = {}
_ROOT: tk.Misc | None = None

ASSETS = paths.assets_dir()


def init_theme(root: tk.Misc) -> None:
    """Выбирает шрифты и запоминает корень для измерений."""
    global _ROOT
    _ROOT = root
    _METRICS.clear()
    try:
        families = set(tkfont.families(root))
    except tk.TclError:
        families = set()

    def pick(candidates: Sequence[str], fallback: str) -> str:
        for name in candidates:
            if name in families:
                return name
        return fallback

    ui = pick(("Segoe UI Variable Text", "Segoe UI", "Tahoma"), "TkDefaultFont")
    mono = pick(("Cascadia Mono", "Consolas", "Lucida Console"), "TkFixedFont")
    FONT.clear()
    FONT.update(
        {
            "wordmark": (ui, -20, "bold"),
            "h1": (ui, -15, "bold"),
            "h2": (ui, -13, "bold"),
            "body": (ui, -13),
            "body_bold": (ui, -13, "bold"),
            "label": (ui, -12),
            "label_bold": (ui, -12, "bold"),
            "small": (ui, -11),
            "mono": (mono, -11),
            "mono_small": (mono, -10),
            "button": (ui, -12),
            "button_primary": (ui, -13, "bold"),
        }
    )


def font_for(key: str) -> tuple:
    return FONT.get(key, FONT.get("body", ("Segoe UI", -13)))


def _metric_font(font: tuple) -> tkfont.Font:
    f = _METRICS.get(font)
    if f is None:
        try:
            f = tkfont.Font(root=_ROOT, font=font)
        except tk.TclError:
            f = tkfont.Font(root=_ROOT, font=("Segoe UI", -13))
        _METRICS[font] = f
    return f


def text_width(text: str, font: tuple) -> int:
    try:
        return int(_metric_font(font).measure(text))
    except tk.TclError:
        return len(text) * 7


def fit_text(text: str, font: tuple, max_width: float, ellipsis: str = "…") -> str:
    """Обрезает строку с многоточием по ширине в пикселях."""
    if max_width <= 2:
        return ""
    if text_width(text, font) <= max_width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if text_width(text[:mid].rstrip() + ellipsis, font) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ellipsis


def round_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, r: float, **kw):
    """Скруглённый прямоугольник сглаженным полигоном."""
    if x2 < x1:
        x1, x2 = x2, x1
    if y2 < y1:
        y1, y2 = y2, y1
    r = max(0.0, min(float(r), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    if r <= 0.5:
        return canvas.create_rectangle(x1, y1, x2, y2, **kw)
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
        x1 + r, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=24, **kw)


def draw_icon(canvas: tk.Canvas, name: str, x: float, y: float, size: float, color: str, width: float = 1.5) -> None:
    """Линейные иконки 16x16 (одна толщина, один размер)."""
    s = size / 16.0

    def P(px: float, py: float) -> tuple[float, float]:
        return (x + px * s, y + py * s)

    kw = dict(fill=color, width=width, capstyle="round", joinstyle="round")
    if name == "chevron-down":
        canvas.create_line(*P(4, 6), *P(8, 10), *P(12, 6), **kw)
    elif name == "check":
        canvas.create_line(*P(3.2, 8.4), *P(6.6, 11.8), *P(12.8, 4.6), **kw)
    elif name == "folder":
        canvas.create_line(
            *P(2, 4.5), *P(6.2, 4.5), *P(7.8, 6.5), *P(14, 6.5),
            *P(14, 13), *P(2, 13), *P(2, 4.5), **kw,
        )
    elif name == "external":
        canvas.create_line(*P(8, 3), *P(3, 3), *P(3, 13), *P(13, 13), *P(13, 8), **kw)
        canvas.create_line(*P(7, 9), *P(13, 3), **kw)
        canvas.create_line(*P(9, 3), *P(13, 3), *P(13, 7), **kw)
    elif name == "search":
        canvas.create_oval(*P(2.5, 2.5), *P(10.5, 10.5), outline=color, width=width)
        canvas.create_line(*P(9.5, 9.5), *P(13.5, 13.5), **kw)
    elif name == "refresh":
        canvas.create_arc(*P(2, 2.5), *P(14, 14.5), start=35, extent=285, style="arc", outline=color, width=width)
        canvas.create_line(*P(10.6, 1.4), *P(13.3, 4.4), *P(9.6, 5.4), **kw)
    elif name == "arrow-right":
        canvas.create_line(*P(2.5, 8), *P(13.5, 8), **kw)
        canvas.create_line(*P(9.5, 4), *P(13.5, 8), *P(9.5, 12), **kw)
    elif name == "file":
        canvas.create_line(*P(4, 2), *P(9.5, 2), *P(12.5, 5), *P(12.5, 14), *P(4, 14), *P(4, 2), **kw)
        canvas.create_line(*P(9.5, 2), *P(9.5, 5), *P(12.5, 5), **kw)
    elif name == "x":
        canvas.create_line(*P(4, 4), *P(12, 12), **kw)
        canvas.create_line(*P(12, 4), *P(4, 12), **kw)
    elif name == "plus":
        canvas.create_line(*P(8, 3), *P(8, 13), **kw)
        canvas.create_line(*P(3, 8), *P(13, 8), **kw)
    elif name == "download":
        canvas.create_line(*P(8, 2.5), *P(8, 10.5), **kw)
        canvas.create_line(*P(4.8, 7.4), *P(8, 10.6), *P(11.2, 7.4), **kw)
        canvas.create_line(*P(2.8, 11.5), *P(2.8, 13.5), *P(13.2, 13.5), *P(13.2, 11.5), **kw)
    elif name == "key":
        canvas.create_oval(*P(2, 5.5), *P(8.5, 12), outline=color, width=width)
        canvas.create_line(*P(7.4, 8.7), *P(13.5, 8.7), **kw)
        canvas.create_line(*P(11.2, 8.7), *P(11.2, 11.2), **kw)
        canvas.create_line(*P(13.4, 8.7), *P(13.4, 10.6), **kw)
    elif name == "copy":
        canvas.create_line(*P(5.5, 5.5), *P(13, 5.5), *P(13, 13), *P(5.5, 13), *P(5.5, 5.5), **kw)
        canvas.create_line(*P(3, 10.5), *P(3, 3), *P(10.5, 3), **kw)
    elif name == "trash":
        canvas.create_line(*P(3, 4.5), *P(13, 4.5), **kw)
        canvas.create_line(*P(6, 4.5), *P(6.8, 2.5), *P(9.2, 2.5), *P(10, 4.5), **kw)
        canvas.create_line(*P(4.5, 4.5), *P(5.2, 13.5), *P(10.8, 13.5), *P(11.5, 4.5), **kw)
        canvas.create_line(*P(6.8, 7), *P(7.1, 11), **kw)
        canvas.create_line(*P(9.2, 7), *P(8.9, 11), **kw)


def load_photo(name: str) -> tk.PhotoImage | None:
    path = ASSETS / name
    if not path.exists():
        return None
    try:
        return tk.PhotoImage(file=str(path))
    except tk.TclError:
        return None


def apply_dark_titlebar(window: tk.Misc) -> None:
    """Тёмный заголовок окна Windows 10/11 в тон интерфейсу (при сбое — игнор)."""
    if os.name != "nt":
        return
    try:
        import ctypes

        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetAncestor(window.winfo_id(), 2)
        if not hwnd:
            return
        dwm = ctypes.windll.dwmapi
        on = ctypes.c_int(1)
        for attr in (20, 19):
            if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), ctypes.sizeof(on)) == 0:
                break
        caption = ctypes.c_int(0x00140E0B)  # COLORREF фона #0b0e14
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), ctypes.sizeof(caption))
        text_col = ctypes.c_int(0x00F6F1EE)  # COLORREF текста #eef1f6
        dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text_col), ctypes.sizeof(text_col))
    except Exception:
        pass


def parent_bg(widget: tk.Misc, default: str = PAGE) -> str:
    try:
        return str(widget.cget("bg"))
    except tk.TclError:
        return default


# -------------------------------------------------------------------- button
class Button(tk.Canvas):
    """Кнопка со скруглёнными углами: primary / secondary / ghost / link."""

    _SIZES = {
        # size: (height, radius, font_key, padx)
        "sm": (28, 6, "label", 10),
        "md": (32, 8, "button", 12),
        "lg": (44, 10, "button_primary", 20),
    }

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Callable[[], None] | None = None,
        kind: str = "secondary",
        size: str = "md",
        icon: str | None = None,
        bg: str | None = None,
        min_width: int | None = None,
        **kw,
    ) -> None:
        self._kind = kind
        self._size = size
        self._font_key = self._SIZES[size][2]
        h, radius, _fk, padx = self._SIZES[size]
        self._radius = radius
        self._padx = padx
        self._icon = icon
        self._icon_size = 16 if size != "lg" else 18
        self._text = text
        self._command = command
        self._state = "normal"
        self._hover = False
        self._pressed = False
        self._focused = False
        self._min_width = min_width or 0
        canvas_bg = bg if bg is not None else parent_bg(parent)
        super().__init__(
            parent, bg=canvas_bg, highlightthickness=0, bd=0, height=h,
            takefocus=1, cursor="hand2", **kw
        )
        self._req_w = self._compute_width()
        self.configure(width=self._req_w)
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<FocusIn>", self._on_focus)
        self.bind("<FocusOut>", self._on_blur)
        self.bind("<Return>", lambda _e: self._activate())
        self.bind("<space>", lambda _e: self._activate())
        self._draw()

    # ---- api
    def configure(self, cnf=None, **kw):
        if "text" in kw:
            self._text = kw.pop("text")
            self._req_w = self._compute_width()
            super().configure(width=self._req_w)
        if "state" in kw:
            self._state = kw.pop("state")
        if "command" in kw:
            self._command = kw.pop("command")
        if "cursor" in kw:
            pass
        if kw:
            super().configure(cnf, **kw)
        elif cnf:
            super().configure(cnf)
        self._draw()

    config = configure

    def cget(self, key):
        if key == "state":
            return self._state
        if key == "text":
            return self._text
        return super().cget(key)

    def set_enabled(self, enabled: bool) -> None:
        self._state = "normal" if enabled else "disabled"
        self._hover = False
        self._pressed = False
        try:
            self.configure(cursor="hand2" if enabled else "arrow")
        except tk.TclError:
            pass
        self._draw()

    def invoke(self) -> None:
        self._activate()

    # ---- internal
    def _compute_width(self) -> int:
        _h, _r, _fk, padx = self._SIZES[self._size]
        font = font_for(self._font_key)
        text_w = text_width(self._text, font)
        icon_w = (self._icon_size + 8) if self._icon else 0
        return max(self._min_width, text_w + icon_w + padx * 2)

    def _colors(self) -> dict:
        enabled = self._state != "disabled"
        if self._kind == "primary":
            fill = ACCENT
            hover = ACCENT_HOVER
            press = ACCENT_PRESS
            fg = "#ffffff"
            outline = ""
            if not enabled:
                fill = hover = press = "#232c40"
                fg = TEXT_DISABLED
        elif self._kind == "secondary":
            fill = FIELD
            hover = FIELD_HOVER
            press = "#141b28"
            fg = TEXT
            outline = HAIRLINE_STRONG
            if not enabled:
                fill = hover = press = "#151b27"
                fg = TEXT_DISABLED
                outline = HAIRLINE
        elif self._kind == "link":
            fill = ""
            hover = ACCENT_SOFT
            press = ACCENT_SOFT
            fg = ACCENT_TEXT
            outline = ""
            if not enabled:
                fg = TEXT_DISABLED
        elif self._kind == "danger":
            fill = ""
            hover = "#2a1a1f"
            press = "#331b21"
            fg = NEGATIVE
            outline = ""
            if not enabled:
                fg = TEXT_DISABLED
        else:  # ghost
            fill = ""
            hover = FIELD
            press = "#141b28"
            fg = TEXT_2
            outline = ""
            if not enabled:
                fg = TEXT_DISABLED
        if enabled and self._hover:
            fill = hover
            if self._kind == "ghost":
                fg = TEXT
        if enabled and self._pressed:
            fill = press
        return {"fill": fill, "fg": fg, "outline": outline}

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        self.delete("all")
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 4:
            w = self._req_w
        if h <= 4:
            h = self._SIZES[self._size][0]
        c = self._colors()
        round_rect(self, 0.5, 0.5, w - 0.5, h - 0.5, self._radius, fill=c["fill"] or self.cget("bg"), outline=c["outline"])
        if self._focused and self._state != "disabled":
            ring = ACCENT_TEXT if self._kind != "primary" else "#ffffff"
            round_rect(self, 1.5, 1.5, w - 1.5, h - 1.5, max(self._radius - 1, 2), fill="", outline=ring)
        font = font_for(self._font_key)
        text_w = text_width(self._text, font)
        icon_w = (self._icon_size + 8) if self._icon else 0
        total = text_w + icon_w
        x = max(self._padx, (w - total) / 2.0)
        cy = h / 2.0
        if self._icon:
            draw_icon(self, self._icon, x, cy - self._icon_size / 2.0, self._icon_size, c["fg"], 1.5)
            x += self._icon_size + 8
        self.create_text(x, cy, text=self._text, anchor="w", font=font, fill=c["fg"])

    def _activate(self) -> None:
        if self._state == "disabled":
            return
        if self._command is not None:
            self._command()

    def _on_enter(self, _e) -> None:
        if self._state == "disabled":
            return
        self._hover = True
        self._draw()

    def _on_leave(self, _e) -> None:
        self._hover = False
        self._pressed = False
        self._draw()

    def _on_press(self, _e) -> None:
        if self._state == "disabled":
            return
        self.focus_set()
        self._pressed = True
        self._draw()

    def _on_release(self, e) -> None:
        if self._state == "disabled":
            return
        was = self._pressed
        self._pressed = False
        inside = 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height()
        self._draw()
        if was and inside:
            self._activate()

    def _on_focus(self, _e) -> None:
        self._focused = True
        self._draw()

    def _on_blur(self, _e) -> None:
        self._focused = False
        self._draw()


# ------------------------------------------------------------------- checkbox
class CheckBox(tk.Canvas):
    def __init__(
        self,
        parent: tk.Misc,
        variable: tk.BooleanVar,
        bg: str,
        command: Callable[[], None] | None = None,
        size: int = 18,
        enabled: bool = True,
    ) -> None:
        self.variable = variable
        self._command = command
        self._size = size
        self._enabled = enabled
        self._hover = False
        self._focused = False
        super().__init__(
            parent, width=size, height=size, bg=bg, highlightthickness=0, bd=0,
            takefocus=1, cursor="hand2" if enabled else "arrow",
        )
        self._trace_id = variable.trace_add("write", lambda *_: self._draw())
        self.bind("<Button-1>", self._toggle)
        self.bind("<space>", self._toggle)
        self.bind("<Return>", self._toggle)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<FocusIn>", self._focus_in)
        self.bind("<FocusOut>", self._focus_out)
        self.bind("<Destroy>", self._on_destroy)
        self._draw()

    def _on_destroy(self, _e) -> None:
        try:
            self.variable.trace_remove("write", self._trace_id)
        except Exception:
            pass

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self._hover = False
        try:
            self.configure(cursor="hand2" if enabled else "arrow")
        except tk.TclError:
            pass
        self._draw()

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        self.delete("all")
        s = self._size
        checked = bool(self.variable.get())
        if not self._enabled:
            fill = "#243154" if checked else CHECK_BG
            outline = "#243154" if checked else HAIRLINE
            mark = TEXT_DISABLED if checked else ""
        elif checked:
            fill = ACCENT_HOVER if self._hover else ACCENT
            outline = fill
            mark = "#ffffff"
        else:
            fill = "#131a26" if not self._hover else "#182131"
            outline = ACCENT_TEXT if self._hover else HAIRLINE_STRONG
            mark = ""
        round_rect(self, 0.5, 0.5, s - 0.5, s - 0.5, 4, fill=fill, outline=outline)
        if checked:
            draw_icon(self, "check", s * 0.12, s * 0.12, s * 0.76, mark, 1.8)
        if self._focused and self._enabled:
            round_rect(self, -0.5 + 1, 1, s - 1, s - 1, 4, fill="", outline=ACCENT_TEXT)

    def _toggle(self, _e=None) -> None:
        if not self._enabled:
            return
        self.variable.set(not bool(self.variable.get()))
        if self._command is not None:
            self._command()

    def _enter(self, _e) -> None:
        self._hover = True
        self._draw()

    def _leave(self, _e) -> None:
        self._hover = False
        self._draw()

    def _focus_in(self, _e) -> None:
        self._focused = True
        self._draw()

    def _focus_out(self, _e) -> None:
        self._focused = False
        self._draw()


class CheckLabel(tk.Frame):
    """Флажок с подписью в одну строку; кликабельна вся область."""

    def __init__(
        self,
        parent: tk.Misc,
        variable: tk.BooleanVar,
        text: str,
        bg: str = CARD,
        command: Callable[[], None] | None = None,
        enabled: bool = True,
        font_key: str = "body",
        fg: str = TEXT,
        gap: int = 8,
    ) -> None:
        self._bg = bg
        self.variable = variable
        self._command = command
        self._font_key = font_key
        self._fg = fg
        super().__init__(parent, bg=bg)
        self.check = CheckBox(self, variable, bg=bg, command=command, size=18, enabled=enabled)
        self.check.pack(side="left")
        self.label = tk.Label(self, text=text, bg=bg, fg=fg, font=font_for(font_key), anchor="w")
        self.label.pack(side="left", padx=(gap, 0))
        for widget in (self, self.label):
            widget.configure(cursor="hand2" if enabled else "arrow")
            widget.bind("<Button-1>", self._on_click)

    def _on_click(self, _e) -> None:
        if self.check._enabled:
            self.check._toggle()

    def set_enabled(self, enabled: bool) -> None:
        self.check.set_enabled(enabled)
        cursor = "hand2" if enabled else "arrow"
        for widget in (self, self.label):
            try:
                widget.configure(cursor=cursor)
            except tk.TclError:
                pass

    def set_text(self, text: str) -> None:
        self.label.configure(text=text)


# ---------------------------------------------------------------- select box
class SelectBox(tk.Canvas):
    """Выпадающий список с API, похожим на ttk.Combobox (values/state/bind)."""

    def __init__(
        self,
        parent: tk.Misc,
        variable: tk.StringVar,
        values: Sequence[str] = (),
        command: Callable[[], None] | None = None,
        bg: str | None = None,
        height: int = 36,
        enabled: bool = True,
        min_width: int = 160,
    ) -> None:
        self.variable = variable
        self._values: list[str] = list(values)
        self._callbacks: list[Callable] = []
        self._command = command
        self._enabled = enabled
        self._hover = False
        self._focused = False
        self._popup: tk.Toplevel | None = None
        self._height = height
        self._min_width = min_width
        super().__init__(
            parent, bg=bg if bg is not None else parent_bg(parent), height=height,
            highlightthickness=0, bd=0, width=min_width, takefocus=1,
            cursor="hand2" if enabled else "arrow",
        )
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._on_click)
        self.bind("<Return>", lambda _e: self._open())
        self.bind("<space>", lambda _e: self._open())
        self.bind("<Escape>", lambda _e: self._close_popup())
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<FocusIn>", self._focus_in)
        self.bind("<FocusOut>", self._focus_out)
        self._var_trace = variable.trace_add("write", lambda *_: self._draw())
        self.bind("<Destroy>", self._on_destroy)
        self._draw()

    def _on_destroy(self, _e) -> None:
        try:
            self.variable.trace_remove("write", self._var_trace)
        except Exception:
            pass
        self._close_popup()

    # ---- combobox-like API
    def configure(self, cnf=None, **kw):
        if "values" in kw:
            self._values = list(kw.pop("values"))
            self._draw()
        if "state" in kw:
            st = kw.pop("state")
            self._enabled = st != "disabled"
            try:
                super().configure(cursor="hand2" if self._enabled else "arrow")
            except tk.TclError:
                pass
            if not self._enabled:
                self._close_popup()
            self._draw()
        if "textvariable" in kw:
            kw.pop("textvariable")
        if kw:
            super().configure(cnf, **kw)
        elif cnf:
            super().configure(cnf)

    config = configure

    def bind(self, sequence=None, func=None, add=None):
        if sequence == "<<ComboboxSelected>>":
            if func is not None:
                self._callbacks.append(func)
            return None
        return super().bind(sequence, func, add)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        if not enabled:
            self._close_popup()
        try:
            super().configure(cursor="hand2" if enabled else "arrow")
        except tk.TclError:
            pass
        self._draw()

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        self.delete("all")
        w = self.winfo_width()
        h = self._height
        if w <= 4:
            w = self._min_width
        fill = FIELD_HOVER if (self._enabled and self._hover) else FIELD
        if not self._enabled:
            fill = "#141a26"
        outline = ACCENT_TEXT if (self._focused and self._enabled) else (HAIRLINE_STRONG if self._enabled else HAIRLINE)
        round_rect(self, 0.5, 0.5, w - 0.5, h - 0.5, 8, fill=fill, outline=outline)
        text = self.variable.get() or "—"
        fg = TEXT if self._enabled else TEXT_DISABLED
        fitted = fit_text(text, font_for("body"), w - 12 - 26 - 8)
        self.create_text(12, h / 2.0, text=fitted, anchor="w", font=font_for("body"), fill=fg)
        draw_icon(self, "chevron-down", w - 12 - 14, h / 2.0 - 7, 16, TEXT_3 if self._enabled else TEXT_DISABLED)

    def _enter(self, _e) -> None:
        self._hover = True
        self._draw()

    def _leave(self, _e) -> None:
        self._hover = False
        self._draw()

    def _focus_in(self, _e) -> None:
        self._focused = True
        self._draw()

    def _focus_out(self, _e) -> None:
        self._focused = False
        self._draw()

    def _on_click(self, _e) -> None:
        if not self._enabled:
            return
        if self._popup is not None:
            self._close_popup()
            return
        self.focus_set()
        self._open()

    def _open(self) -> None:
        if not self._enabled or self._popup is not None or not self._values:
            return
        self.update_idletasks()
        popup = tk.Toplevel(self)
        self._popup = popup
        popup.overrideredirect(True)
        try:
            popup.transient(self.winfo_toplevel())
        except tk.TclError:
            pass
        x = self.winfo_rootx()
        y = self.winfo_rooty() + self.winfo_height() + 4
        w = max(self.winfo_width(), 160)
        row_h = 32
        pad = 4
        h = pad * 2 + row_h * len(self._values)
        popup.geometry(f"{w}x{h}+{x}+{y}")
        popup.configure(bg=HAIRLINE_STRONG)
        outer = tk.Frame(popup, bg=CARD)
        outer.pack(fill="both", expand=True, padx=1, pady=1)
        current = self.variable.get()
        rows: list[tk.Frame] = []
        for idx, value in enumerate(self._values):
            selected = value == current
            row = tk.Frame(outer, bg=ROW_SELECTED if selected else CARD, height=row_h, cursor="hand2")
            row.pack(fill="x", padx=pad, pady=0)
            row.pack_propagate(False)
            lbl = tk.Label(
                row, text=fit_text(value, font_for("body"), w - 24 - 24), bg=row["bg"],
                fg=TEXT if selected else TEXT_2, font=font_for("body"), anchor="w",
            )
            lbl.pack(side="left", fill="both", expand=True, padx=(10, 0))
            if selected:
                mark = tk.Canvas(row, width=18, height=row_h, bg=row["bg"], highlightthickness=0, bd=0)
                mark.pack(side="right", padx=(0, 8))
                draw_icon(mark, "check", 2, row_h / 2 - 7, 14, ACCENT_TEXT, 1.6)

            def on_enter(_e, r=row, l=lbl, s=selected):
                if not s:
                    r.configure(bg=ROW_HOVER)
                    l.configure(bg=ROW_HOVER)

            def on_leave(_e, r=row, l=lbl, s=selected):
                if not s:
                    r.configure(bg=CARD)
                    l.configure(bg=CARD)

            def on_click(_e, v=value, idx=idx):
                self._choose(v, idx)

            for widget in (row, lbl):
                widget.bind("<Enter>", on_enter)
                widget.bind("<Leave>", on_leave)
                widget.bind("<Button-1>", on_click)
            rows.append(row)

        def on_popup_click(e):
            if not (0 <= e.x < w and 0 <= e.y < h):
                self._close_popup()

        popup.bind("<Button-1>", on_popup_click)
        popup.bind("<Escape>", lambda _e: self._close_popup())
        popup.bind("<FocusOut>", self._on_popup_focus_out)
        try:
            popup.grab_set()
            popup.focus_force()
        except tk.TclError:
            pass

    def _on_popup_focus_out(self, _e) -> None:
        def check() -> None:
            popup = self._popup
            if popup is None:
                return
            try:
                focus = popup.focus_get()
            except (KeyError, tk.TclError):
                focus = None
            if focus is None or not str(focus).startswith(str(popup)):
                self._close_popup()

        self.after(20, check)

    def _close_popup(self) -> None:
        popup = self._popup
        if popup is None:
            return
        self._popup = None
        try:
            popup.grab_release()
        except tk.TclError:
            pass
        try:
            popup.destroy()
        except tk.TclError:
            pass
        try:
            if self.winfo_exists():
                self.focus_set()
        except tk.TclError:
            pass

    def _choose(self, value: str, _idx: int) -> None:
        self._close_popup()
        changed = value != self.variable.get()
        self.variable.set(value)
        for cb in list(self._callbacks):
            try:
                cb(None)
            except Exception:
                pass
        if changed and self._command is not None:
            self._command()


# --------------------------------------------------------------------- scroll
class SlimScrollbar(tk.Canvas):
    """Тонкий вертикальный скроллбар без стрелок; command — widget.yview."""

    def __init__(self, parent: tk.Misc, command: Callable, bg: str, width: int = 8) -> None:
        super().__init__(parent, width=width, bg=bg, highlightthickness=0, bd=0)
        self._command = command
        self._width = width
        self._first = 0.0
        self._last = 1.0
        self._drag_offset: float | None = None
        self._hover = False
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)

    def set(self, first, last) -> None:
        try:
            self._first = max(0.0, min(1.0, float(first)))
            self._last = max(0.0, min(1.0, float(last)))
        except (TypeError, ValueError):
            self._first, self._last = 0.0, 1.0
        self._draw()

    def _geom(self):
        w = self._width
        h = self.winfo_height()
        visible = self._last - self._first
        if visible >= 0.999 or h <= 20:
            return None
        track_h = h - 4
        thumb_h = max(28.0, track_h * visible)
        y = 2 + (track_h - thumb_h) * (self._first / max(1e-9, 1 - visible))
        return (w - 6, y, w - 2, y + thumb_h)

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        self.delete("all")
        g = self._geom()
        if g is None:
            return
        x1, y1, x2, y2 = g
        color = "#4a5b78" if self._hover else "#334057"
        round_rect(self, x1, y1, x2, y2, 2, fill=color, outline="")

    def _on_press(self, e) -> None:
        g = self._geom()
        if g is None:
            return
        x1, y1, x2, y2 = g
        if y1 <= e.y <= y2:
            self._drag_offset = e.y - y1
        else:
            self._drag_offset = (y2 - y1) / 2.0
            self._jump(e.y)

    def _on_drag(self, e) -> None:
        if self._drag_offset is not None:
            self._jump(e.y)

    def _on_release(self, _e) -> None:
        self._drag_offset = None

    def _jump(self, mouse_y: float) -> None:
        g = self._geom()
        if g is None:
            return
        _x1, y1, _x2, y2 = g
        h = self.winfo_height()
        thumb_h = y2 - y1
        span = max(1.0, (h - 4) - thumb_h)
        top = mouse_y - (self._drag_offset or 0) - 2
        frac = max(0.0, min(1.0, top / span))
        try:
            self._command("moveto", frac)
        except tk.TclError:
            pass

    def _enter(self, _e) -> None:
        self._hover = True
        self._draw()

    def _leave(self, _e) -> None:
        self._hover = False
        self._draw()


# ----------------------------------------------------------------------- card
class Card(tk.Canvas):
    """Карточка со скруглёнными углами; содержимое — в self.body (tk.Frame)."""

    def __init__(
        self,
        parent: tk.Misc,
        bg: str = CARD,
        page_bg: str = PAGE,
        radius: int = 14,
        outline: str = HAIRLINE,
        padding: tuple[int, int] = (20, 16),
        height: int | None = None,
        fit_height: bool = False,
        **kw,
    ) -> None:
        super().__init__(parent, bg=page_bg, highlightthickness=0, bd=0, **kw)
        self.fill = bg
        self.outline = outline
        self.radius = radius
        self.padx, self.pady = padding
        self._fit = fit_height
        self._bg_item = None
        self._last_size: tuple[int, int] = (0, 0)
        self._last_inner: tuple[int, int] = (0, 0)
        self.body = tk.Frame(self, bg=bg)
        self._win = self.create_window(self.padx, self.pady, window=self.body, anchor="nw")
        if height is not None:
            super().configure(height=height)
        self.body.bind("<Configure>", self._on_body)
        self.bind("<Configure>", self._on_configure)

    def _on_configure(self, _e) -> None:
        self._sync()

    def _on_body(self, _e) -> None:
        if self._fit:
            need = self.body.winfo_reqheight() + 2 * self.pady
            try:
                cur = int(self.cget("height"))
            except (tk.TclError, ValueError):
                cur = 0
            if abs(cur - need) > 1:
                super().configure(height=need)
        self._sync()

    def _sync(self) -> None:
        if not self.winfo_exists():
            return
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 4 or h <= 4:
            return
        inner_w = max(w - 2 * self.padx, 10)
        if self._fit:
            inner_h = max(self.body.winfo_reqheight(), 10)
        else:
            inner_h = max(h - 2 * self.pady, 10)
        if self._last_size != (w, h) or not self.find_withtag("card_bg"):
            self.delete("card_bg")
            item = round_rect(self, 1, 1, w - 1, h - 1, self.radius, fill=self.fill, outline=self.outline, tags="card_bg")
            self.tag_lower(item)
            self._bg_item = item
            self._last_size = (w, h)
        self.coords(self._win, self.padx, self.pady)
        if self._last_inner != (inner_w, inner_h):
            self.itemconfigure(self._win, width=inner_w, height=inner_h)
            self._last_inner = (inner_w, inner_h)


# --------------------------------------------------------------- progress bar
class ProgressBar(tk.Canvas):
    def __init__(
        self,
        parent: tk.Misc,
        bg: str | None = None,
        height: int = 6,
        maximum: float = 5,
        value: float = 0,
        fill: str = ACCENT,
        track: str = FIELD,
    ) -> None:
        super().__init__(
            parent, bg=bg if bg is not None else parent_bg(parent), height=height,
            highlightthickness=0, bd=0,
        )
        self._height = height
        self._maximum = float(maximum)
        self._value = float(value)
        self._fill = fill
        self._track = track
        self.bind("<Configure>", lambda _e: self._draw())

    def configure(self, cnf=None, **kw):
        if "maximum" in kw:
            try:
                self._maximum = max(float(kw.pop("maximum")), 1.0)
            except (TypeError, ValueError):
                self._maximum = 1.0
        if "value" in kw:
            try:
                self._value = float(kw.pop("value"))
            except (TypeError, ValueError):
                self._value = 0.0
        if kw:
            super().configure(cnf, **kw)
        elif cnf:
            super().configure(cnf)
        self._draw()

    config = configure

    def cget(self, key):
        if key == "maximum":
            return self._maximum
        if key == "value":
            return self._value
        return super().cget(key)

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        self.delete("all")
        w = self.winfo_width()
        h = self._height
        if w <= 4:
            return
        round_rect(self, 0, 0, w, h, h / 2.0, fill=self._track, outline="")
        if self._maximum > 0 and self._value > 0:
            frac = max(0.0, min(1.0, self._value / self._maximum))
            fw = max(h, w * frac)
            round_rect(self, 0, 0, min(fw, w), h, h / 2.0, fill=self._fill, outline="")


# --------------------------------------------------------------- profile list
class ProfileList(tk.Canvas):
    """Список профилей с мультивыбором (API в духе ttk.Treeview)."""

    HEADER_H = 24
    ROW_H = 32
    STAT_W = 78

    def __init__(
        self,
        parent: tk.Misc,
        bg: str = CARD,
        height: int = 186,
        on_select: Callable[[], None] | None = None,
        enabled: bool = True,
    ) -> None:
        super().__init__(parent, bg=bg, height=height, highlightthickness=0, bd=0, takefocus=1)
        self._bg = bg
        self._rows: list[dict] = []
        self._selected: set[str] = set()
        self._anchor: str | None = None
        self._hover: str | None = None
        self._scroll = 0
        self._enabled = enabled
        self._on_select = on_select
        self._thumb = None
        self._drag: tuple[float, float] | None = None
        self._focused = False
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._on_click)
        self.bind("<ButtonRelease-1>", lambda _e: setattr(self, "_drag", None))
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<MouseWheel>", self._on_wheel)
        self.bind("<FocusIn>", self._focus_in)
        self.bind("<FocusOut>", self._focus_out)
        self.bind("<Up>", lambda e: self._key_move(-1, e))
        self.bind("<Down>", lambda e: self._key_move(1, e))
        self.bind("<space>", lambda _e: self._key_toggle())

    # ---- treeview-like API
    def insert(self, parent: str, index, iid: str | None = None, text: str = "", values=()) -> str:
        if iid is None:
            iid = f"row{len(self._rows)}"
        row = {"iid": iid, "text": text, "values": tuple(values)}
        if index == "end" or index is None:
            self._rows.append(row)
        else:
            try:
                self._rows.insert(int(index), row)
            except (TypeError, ValueError):
                self._rows.append(row)
        self._draw()
        return iid

    def delete(self, *iids: str) -> None:
        remove = set(iids)
        self._rows = [r for r in self._rows if r["iid"] not in remove]
        self._selected -= remove
        if self._anchor in remove:
            self._anchor = None
        self._draw()

    def get_children(self) -> tuple[str, ...]:
        return tuple(r["iid"] for r in self._rows)

    def exists(self, iid: str) -> bool:
        return any(r["iid"] == iid for r in self._rows)

    def item(self, iid: str, **kw) -> dict:
        row = next((r for r in self._rows if r["iid"] == iid), None)
        if row is None:
            return {}
        if "values" in kw:
            row["values"] = tuple(kw["values"])
        if "text" in kw:
            row["text"] = kw["text"]
        self._draw()
        return {"text": row["text"], "values": row["values"]}

    def selection(self) -> tuple[str, ...]:
        return tuple(r["iid"] for r in self._rows if r["iid"] in self._selected)

    def selection_set(self, items) -> None:
        if isinstance(items, str):
            items = [items]
        valid = {r["iid"] for r in self._rows}
        new = {str(i) for i in items if str(i) in valid}
        changed = new != self._selected
        self._selected = new
        if new:
            self._anchor = next((i for i in self.selection() if i in new), None)
            self.see(self._anchor)
        self._draw()
        if changed:
            self._emit()

    def selection_remove(self, items) -> None:
        if isinstance(items, str):
            items = [items]
        rem = set(items)
        changed = bool(self._selected & rem)
        self._selected -= rem
        if changed:
            self._draw()
            self._emit()

    def see(self, iid: str) -> None:
        idx = next((i for i, r in enumerate(self._rows) if r["iid"] == iid), None)
        if idx is None:
            return
        vis = self._visible_rows()
        if idx < self._scroll:
            self._scroll = idx
        elif idx >= self._scroll + vis:
            self._scroll = idx - vis + 1
        self._clamp_scroll()
        self._draw()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self._hover = None
        try:
            self.configure(cursor="hand2" if enabled else "arrow")
        except tk.TclError:
            pass
        self._draw()

    def set_font_reinit(self) -> None:
        self._draw()

    # ---- drawing
    def _visible_rows(self) -> int:
        h = self.winfo_height()
        if h <= self.HEADER_H + 4:
            return 5
        return max(1, int((h - self.HEADER_H) // self.ROW_H))

    def _has_scroll(self) -> bool:
        return len(self._rows) > self._visible_rows()

    def _clamp_scroll(self) -> None:
        vis = self._visible_rows()
        self._scroll = max(0, min(self._scroll, max(0, len(self._rows) - vis)))

    def _content_w(self) -> int:
        w = max(self.winfo_width(), 100)
        return w - (8 if self._has_scroll() else 0)

    def _col_right(self, index: int) -> int:
        return self._content_w() - 6 - (2 - index) * self.STAT_W

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        tk.Canvas.delete(self, "all")
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 4 or h <= 4:
            return
        self._clamp_scroll()
        cw = self._content_w()
        font_h = font_for("small")
        # header
        self.create_text(32, self.HEADER_H / 2.0 + 1, text="Профиль Chrome", anchor="w", font=font_h, fill=TEXT_3)
        for i, title in enumerate(("Закладки", "Пароли", "Расширения")):
            self.create_text(self._col_right(i), self.HEADER_H / 2.0 + 1, text=title, anchor="e", font=font_h, fill=TEXT_3)
        self.create_line(0, self.HEADER_H - 0.5, w, self.HEADER_H - 0.5, fill=HAIRLINE)

        vis = self._visible_rows()
        body_font = font_for("body")
        name_w = cw - 32 - 3 * self.STAT_W - 12
        indices = range(self._scroll, min(len(self._rows), self._scroll + vis))
        mouse_y = None
        for pos, idx in enumerate(indices):
            row = self._rows[idx]
            iid = row["iid"]
            y = self.HEADER_H + pos * self.ROW_H
            if y >= h:
                break
            selected = iid in self._selected
            if self._hover == iid and self._enabled and not selected:
                round_rect(self, 2, y + 1.5, cw - 2, y + self.ROW_H - 1.5, 6, fill=ROW_HOVER, outline="")
            if selected:
                round_rect(self, 2, y + 1.5, cw - 2, y + self.ROW_H - 1.5, 6, fill=ROW_SELECTED, outline="#2b3b57")
                round_rect(self, 2, y + 7, 5, y + self.ROW_H - 7, 1.5, fill=ACCENT, outline="")
            cy = y + self.ROW_H / 2.0
            # индикатор выбора
            bx1, by1 = 12, cy - 8
            if selected:
                round_rect(self, bx1, by1, bx1 + 16, by1 + 16, 4, fill=ACCENT, outline=ACCENT)
                draw_icon(self, "check", bx1 + 2, by1 + 2, 12, "#ffffff", 1.7)
            else:
                round_rect(self, bx1 + 0.5, by1 + 0.5, bx1 + 15.5, by1 + 15.5, 4, fill="", outline=HAIRLINE_STRONG)
            name = fit_text(str(row["text"]), body_font, name_w)
            self.create_text(36, cy, text=name, anchor="w", font=body_font, fill=TEXT if selected else "#d9deea")
            values = row["values"]
            for i in range(3):
                val = values[i] if i < len(values) else ""
                txt = str(val)
                if txt == "…":
                    color = TEXT_3
                else:
                    color = TEXT if selected else TEXT_2
                self.create_text(self._col_right(i), cy, text=txt, anchor="e", font=body_font, fill=color)

        # скроллбар
        self._thumb = None
        if self._has_scroll():
            total = len(self._rows)
            track_y1, track_y2 = self.HEADER_H + 2, h - 2
            track_h = track_y2 - track_y1
            if track_h > 12:
                thumb_h = max(24.0, track_h * vis / total)
                max_scroll = max(1, total - vis)
                ty = track_y1 + (track_h - thumb_h) * (self._scroll / max_scroll)
                x2 = w - 3
                round_rect(self, x2 - 3, ty, x2, ty + thumb_h, 1.5, fill="#3a4a66", outline="")
                self._thumb = (x2 - 5, ty, x2 + 2, ty + thumb_h, track_y1, track_y2, thumb_h, max_scroll)
        if self._focused and self._enabled:
            round_rect(self, 1, self.HEADER_H, w - 2, h - 2, 6, fill="", outline=ACCENT_SOFT)

    # ---- events
    def _row_at(self, y: float) -> int | None:
        if y < self.HEADER_H:
            return None
        idx = int((y - self.HEADER_H) // self.ROW_H) + self._scroll
        if 0 <= idx < len(self._rows) and y < self.HEADER_H + self._visible_rows() * self.ROW_H:
            return idx
        return None

    def _on_click(self, e) -> None:
        if not self._enabled:
            return
        self.focus_set()
        # клик по скроллбару
        if self._thumb and e.x >= self._thumb[0]:
            tx1, ty1, tx2, ty2, track_y1, track_y2, thumb_h, max_scroll = self._thumb
            if ty1 - 2 <= e.y <= ty2 + 2:
                self._drag = (e.y - ty1, self._scroll)
            else:
                self._scroll_thumb(e.y - thumb_h / 2.0)
            return
        idx = self._row_at(e.y)
        if idx is None:
            return
        iid = self._rows[idx]["iid"]
        state = int(e.state)
        ctrl = bool(state & 0x0004)
        shift = bool(state & 0x0001)
        if shift and self._anchor and self.exists(self._anchor):
            a = next(i for i, r in enumerate(self._rows) if r["iid"] == self._anchor)
            lo, hi = sorted((a, idx))
            new = {r["iid"] for r in self._rows[lo:hi + 1]}
            if ctrl:
                new |= self._selected
        elif ctrl:
            new = set(self._selected)
            if iid in new:
                new.discard(iid)
            else:
                new.add(iid)
            self._anchor = iid
        else:
            new = {iid}
            self._anchor = iid
        if shift and not self._anchor:
            self._anchor = iid
        changed = new != self._selected
        self._selected = new
        self._draw()
        if changed:
            self._emit()

    def _scroll_thumb(self, top: float) -> None:
        if not self._thumb:
            return
        _x1, ty1, _x2, ty2, track_y1, track_y2, thumb_h, max_scroll = self._thumb
        span = max(1.0, (track_y2 - track_y1) - thumb_h)
        frac = max(0.0, min(1.0, (top - track_y1) / span))
        self._scroll = int(round(frac * max_scroll))
        self._draw()

    def _on_drag(self, e) -> None:
        if self._drag is None or not self._thumb:
            return
        _off, _start = self._drag
        _x1, ty1, _x2, ty2, track_y1, track_y2, thumb_h, max_scroll = self._thumb
        span = max(1.0, (track_y2 - track_y1) - thumb_h)
        top = e.y - _off
        frac = max(0.0, min(1.0, (top - track_y1) / span))
        new = int(round(frac * max_scroll))
        if new != self._scroll:
            self._scroll = new
            self._draw()

    def _on_motion(self, e) -> None:
        idx = self._row_at(e.y)
        hover = self._rows[idx]["iid"] if idx is not None else None
        if hover != self._hover:
            self._hover = hover
            self._draw()

    def _on_leave(self, _e) -> None:
        if self._hover is not None:
            self._hover = None
            self._draw()

    def _on_wheel(self, e) -> None:
        if not self._has_scroll():
            return
        step = -1 if e.delta > 0 else 1
        new = max(0, min(len(self._rows) - self._visible_rows(), self._scroll + step))
        if new != self._scroll:
            self._scroll = new
            self._draw()

    def _focus_in(self, _e) -> None:
        self._focused = True
        self._draw()

    def _focus_out(self, _e) -> None:
        self._focused = False
        self._draw()

    def _key_move(self, delta: int, e) -> None:
        if not self._enabled or not self._rows:
            return
        order = [r["iid"] for r in self._rows]
        cur = next((i for i in order if i in self._selected), None)
        base = order.index(cur) if cur in order else -1
        idx = max(0, min(len(order) - 1, base + delta))
        iid = order[idx]
        state = int(getattr(e, "state", 0))
        shift = bool(state & 0x0001)
        ctrl = bool(state & 0x0004)
        if shift and self._anchor and self.exists(self._anchor):
            a = order.index(self._anchor)
            lo, hi = sorted((a, idx))
            new = set(order[lo:hi + 1])
            if ctrl:
                new |= self._selected
        else:
            new = {iid}
            self._anchor = iid
        self._selected = new
        self.see(iid)
        self._draw()
        self._emit()

    def _key_toggle(self) -> None:
        if not self._enabled or not self._selected:
            return
        iid = self.selection()[0]
        self._selected.discard(iid)
        self._anchor = iid
        self._draw()
        self._emit()

    def _emit(self) -> None:
        if self._on_select is not None:
            self._on_select()


# -------------------------------------------------------------- extension list
class ExtensionList(tk.Canvas):
    """Прокручиваемый список расширений с флажками (строки рисуются на канве)."""

    ROW_H = 34

    def __init__(
        self,
        parent: tk.Misc,
        bg: str = INSET,
        height: int = 140,
        on_change: Callable[[], None] | None = None,
        enabled: bool = True,
        empty_text: str = "Нет расширений для переноса",
    ) -> None:
        super().__init__(parent, bg=bg, height=height, highlightthickness=0, bd=0, takefocus=1)
        self._bg = bg
        self._items: list[dict] = []
        self._scroll = 0
        self._hover: int | None = None
        self._on_change = on_change
        self._enabled = enabled
        self._empty_text = empty_text
        self._focused = False
        self._drag: tuple[float, int] | None = None
        self._thumb = None
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._on_click)
        self.bind("<ButtonRelease-1>", lambda _e: setattr(self, "_drag", None))
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<MouseWheel>", self._on_wheel)
        self.bind("<FocusIn>", self._focus_in)
        self.bind("<FocusOut>", self._focus_out)
        self.bind("<space>", lambda _e: self._toggle_hover_or_first())
        self.bind("<Up>", lambda e: self._key_move(-1))
        self.bind("<Down>", lambda e: self._key_move(1))

    # ---- api
    def set_items(self, items: Sequence[dict], empty_text: str | None = None) -> None:
        """items: [{"id", "name", "version", "kind" ("webstore"|"local"), "var": BooleanVar}]"""
        self._items = [dict(it) for it in items]
        if empty_text is not None:
            self._empty_text = empty_text
        self._scroll = 0
        self._hover = None
        self._draw()

    def refresh(self) -> None:
        self._draw()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        try:
            self.configure(cursor="hand2" if enabled else "arrow")
        except tk.TclError:
            pass
        self._draw()

    def set_font_reinit(self) -> None:
        self._draw()

    # ---- drawing
    def _visible_rows(self) -> int:
        h = self.winfo_height()
        return max(1, int(h // self.ROW_H))

    def _has_scroll(self) -> bool:
        return len(self._items) > self._visible_rows()

    def _clamp_scroll(self) -> None:
        self._scroll = max(0, min(self._scroll, max(0, len(self._items) - self._visible_rows())))

    def _columns(self, w: int):
        # правые колонки: ID, версия, метка «локальная» (только для локальных)
        right = w - (12 if not self._has_scroll() else 18)
        id_w = text_width("0" * 32, font_for("mono_small")) + 4
        id_x = right - id_w
        ver_right = id_x - 14
        kind_right = ver_right - 42 - 12
        name_x = 36
        name_w = max(40, kind_right - 68 - 10 - name_x)
        return name_x, name_w, kind_right, ver_right, id_x, right

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        tk.Canvas.delete(self, "all")
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 4 or h <= 4:
            return
        self._clamp_scroll()
        if not self._items:
            msg = fit_text(self._empty_text, font_for("label"), w - 24)
            self.create_text(12, h / 2.0, text=msg, anchor="w", font=font_for("label"), fill=TEXT_3)
            return
        font_name = font_for("body")
        font_meta = font_for("small")
        font_mono = font_for("mono_small")
        name_x, name_w, kind_right, ver_right, id_x, right = self._columns(w)
        vis = self._visible_rows()
        for pos, idx in enumerate(range(self._scroll, min(len(self._items), self._scroll + vis))):
            item = self._items[idx]
            y = pos * self.ROW_H
            if y >= h:
                break
            hovered = idx == self._hover and self._enabled
            if hovered:
                round_rect(self, 4, y + 1.5, w - 4, y + self.ROW_H - 1.5, 6, fill=ROW_HOVER, outline="")
            cy = y + self.ROW_H / 2.0
            checked = bool(item["var"].get())
            bx, by = 10, cy - 8
            if checked:
                fill = ACCENT_HOVER if hovered else ACCENT
                round_rect(self, bx, by, bx + 16, by + 16, 4, fill=fill, outline=fill)
                draw_icon(self, "check", bx + 2, by + 2, 12, "#ffffff", 1.7)
            else:
                outline = ACCENT_TEXT if hovered else HAIRLINE_STRONG
                round_rect(self, bx + 0.5, by + 0.5, bx + 15.5, by + 15.5, 4, fill="#131a26", outline=outline)
            name = fit_text(str(item["name"]), font_name, name_w)
            self.create_text(name_x, cy, text=name, anchor="w", font=font_name, fill=TEXT)
            if item.get("kind") != "webstore":
                self.create_text(
                    kind_right, cy, text="локальная", anchor="e", font=font_meta, fill=ACCENT_TEXT
                )
            self.create_text(
                ver_right, cy, text=str(item.get("version", "")), anchor="e", font=font_mono, fill=TEXT_3
            )
            self.create_text(
                id_x, cy, text=fit_text(str(item.get("id", "")), font_mono, right - id_x),
                anchor="w", font=font_mono, fill=TEXT_3,
            )
        # скроллбар
        self._thumb = None
        if self._has_scroll():
            total = len(self._items)
            track_y1, track_y2 = 2, h - 2
            track_h = track_y2 - track_y1
            if track_h > 12:
                thumb_h = max(24.0, track_h * vis / total)
                max_scroll = max(1, total - vis)
                ty = track_y1 + (track_h - thumb_h) * (self._scroll / max_scroll)
                x2 = w - 4
                round_rect(self, x2 - 3, ty, x2, ty + thumb_h, 1.5, fill="#3a4a66", outline="")
                self._thumb = (x2 - 6, ty, x2 + 2, ty + thumb_h, track_y1, track_y2, thumb_h, max_scroll)
        if self._focused and self._enabled and self._items:
            round_rect(self, 1, 1, w - 2, h - 2, 6, fill="", outline=ACCENT_SOFT)

    # ---- events
    def _row_at(self, y: float) -> int | None:
        if y < 0:
            return None
        idx = int(y // self.ROW_H) + self._scroll
        if 0 <= idx < len(self._items) and y < self._visible_rows() * self.ROW_H:
            return idx
        return None

    def _on_click(self, e) -> None:
        if not self._enabled:
            return
        self.focus_set()
        if self._thumb and e.x >= self._thumb[0]:
            tx1, ty1, tx2, ty2, track_y1, track_y2, thumb_h, max_scroll = self._thumb
            if ty1 - 2 <= e.y <= ty2 + 2:
                self._drag = (e.y - ty1, self._scroll)
            else:
                self._jump_thumb(e.y - thumb_h / 2.0)
            return
        idx = self._row_at(e.y)
        if idx is None:
            return
        self._toggle(idx)

    def _toggle(self, idx: int) -> None:
        item = self._items[idx]
        var: tk.BooleanVar = item["var"]
        var.set(not bool(var.get()))
        self._draw()
        if self._on_change is not None:
            self._on_change()

    def _jump_thumb(self, top: float) -> None:
        if not self._thumb:
            return
        _x1, ty1, _x2, ty2, track_y1, track_y2, thumb_h, max_scroll = self._thumb
        span = max(1.0, (track_y2 - track_y1) - thumb_h)
        frac = max(0.0, min(1.0, (top - track_y1) / span))
        self._scroll = int(round(frac * max_scroll))
        self._draw()

    def _on_drag(self, e) -> None:
        if self._drag is None or not self._thumb:
            return
        off, _start = self._drag
        _x1, ty1, _x2, ty2, track_y1, track_y2, thumb_h, max_scroll = self._thumb
        span = max(1.0, (track_y2 - track_y1) - thumb_h)
        frac = max(0.0, min(1.0, (e.y - off - track_y1) / span))
        new = int(round(frac * max_scroll))
        if new != self._scroll:
            self._scroll = new
            self._draw()

    def _on_motion(self, e) -> None:
        idx = self._row_at(e.y)
        if idx != self._hover:
            self._hover = idx
            self._draw()

    def _on_leave(self, _e) -> None:
        if self._hover is not None:
            self._hover = None
            self._draw()

    def _on_wheel(self, e) -> None:
        if not self._has_scroll():
            return
        step = -1 if e.delta > 0 else 1
        new = max(0, min(len(self._items) - self._visible_rows(), self._scroll + step))
        if new != self._scroll:
            self._scroll = new
            self._draw()

    def _focus_in(self, _e) -> None:
        self._focused = True
        self._draw()

    def _focus_out(self, _e) -> None:
        self._focused = False
        self._draw()

    def _toggle_hover_or_first(self) -> None:
        if not self._enabled or not self._items:
            return
        idx = self._hover if self._hover is not None else self._scroll
        if 0 <= idx < len(self._items):
            self._toggle(idx)

    def _key_move(self, delta: int) -> None:
        if not self._enabled or not self._items:
            return
        cur = self._hover if self._hover is not None else self._scroll
        idx = max(0, min(len(self._items) - 1, cur + delta))
        self._hover = idx
        vis = self._visible_rows()
        if idx < self._scroll:
            self._scroll = idx
        elif idx >= self._scroll + vis:
            self._scroll = idx - vis + 1
        self._clamp_scroll()
        self._draw()


# --------------------------------------------------------------- password list
class PasswordList(tk.Canvas):
    """Список сохранённых паролей (одна выбранная строка, прокрутка, клавиатура)."""

    ROW_H = 52

    def __init__(
        self,
        parent: tk.Misc,
        bg: str = INSET,
        height: int = 320,
        on_select: Callable[[int], None] | None = None,
        on_activate: Callable[[int], None] | None = None,
        empty_text: str = "Паролей пока нет",
    ) -> None:
        super().__init__(parent, bg=bg, height=height, highlightthickness=0, bd=0, takefocus=1)
        self._bg = bg
        self._items: list[dict] = []
        self._selected: int | None = None
        self._hover: int | None = None
        self._scroll = 0
        self._on_select = on_select
        self._on_activate = on_activate
        self._empty_text = empty_text
        self._focused = False
        self._thumb = None
        self._drag: tuple[float, int] | None = None
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._on_click)
        self.bind("<Double-Button-1>", self._on_double)
        self.bind("<ButtonRelease-1>", lambda _e: setattr(self, "_drag", None))
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<MouseWheel>", self._on_wheel)
        self.bind("<FocusIn>", self._focus_in)
        self.bind("<FocusOut>", self._focus_out)
        self.bind("<Up>", lambda _e: self._key_move(-1))
        self.bind("<Down>", lambda _e: self._key_move(1))
        self.bind("<Return>", lambda _e: self._key_activate())
        self.bind("<space>", lambda _e: self._key_activate())

    # ---- api
    def set_items(self, items: Sequence[dict], empty_text: str | None = None) -> None:
        """items: [{"id": int, "site": str, "username": str, "locked": bool}]"""
        self._items = [dict(it) for it in items]
        if empty_text is not None:
            self._empty_text = empty_text
        ids = {it["id"] for it in self._items}
        if self._selected not in ids:
            self._selected = None
        self._hover = None
        self._clamp_scroll()
        self._draw()

    def select_id(self, entry_id: int | None, emit: bool = False) -> None:
        self._selected = entry_id
        if entry_id is not None:
            self._ensure_visible(entry_id)
        self._draw()
        if emit and entry_id is not None and self._on_select is not None:
            self._on_select(entry_id)

    def selected_id(self) -> int | None:
        return self._selected

    # ---- geometry / drawing
    def _visible_rows(self) -> int:
        h = self.winfo_height()
        return max(1, int(h // self.ROW_H))

    def _has_scroll(self) -> bool:
        return len(self._items) > self._visible_rows()

    def _clamp_scroll(self) -> None:
        self._scroll = max(0, min(self._scroll, max(0, len(self._items) - self._visible_rows())))

    def _index_of(self, entry_id: int | None) -> int | None:
        if entry_id is None:
            return None
        for i, it in enumerate(self._items):
            if it["id"] == entry_id:
                return i
        return None

    def _ensure_visible(self, entry_id: int) -> None:
        idx = self._index_of(entry_id)
        if idx is None:
            return
        vis = self._visible_rows()
        if idx < self._scroll:
            self._scroll = idx
        elif idx >= self._scroll + vis:
            self._scroll = idx - vis + 1
        self._clamp_scroll()

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        tk.Canvas.delete(self, "all")
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 4 or h <= 4:
            return
        self._clamp_scroll()
        if not self._items:
            msg = fit_text(self._empty_text, font_for("body"), w - 48)
            self.create_text(w / 2.0, h / 2.0, text=msg, anchor="center", font=font_for("body"), fill=TEXT_3)
            return
        font_site = font_for("body_bold")
        font_user = font_for("label")
        font_mask = font_for("mono")
        font_lock = font_for("small")
        vis = self._visible_rows()
        right_pad = 14 if not self._has_scroll() else 20
        lock_text = "не расшифрован"
        mask_text = "••••••••"
        right_w = max(
            text_width(lock_text, font_lock), text_width(mask_text, font_mask)
        ) + 20
        for pos, idx in enumerate(range(self._scroll, min(len(self._items), self._scroll + vis))):
            item = self._items[idx]
            y = pos * self.ROW_H
            if y >= h:
                break
            if pos > 0:
                self.create_line(18, y, w - right_pad, y, fill=HAIRLINE)
            selected = item["id"] == self._selected
            hovered = item["id"] == self._hover
            if selected:
                round_rect(self, 4, y + 3, w - 6, y + self.ROW_H - 3, 8, fill=ROW_SELECTED, outline="")
                round_rect(self, 4, y + 11, 7, y + self.ROW_H - 11, 1.5, fill=ACCENT, outline="")
            elif hovered:
                round_rect(self, 4, y + 3, w - 6, y + self.ROW_H - 3, 8, fill=ROW_HOVER, outline="")
            x_text = 18
            site_w = max(40, w - x_text - right_w - 16)
            site = fit_text(str(item.get("site") or "—"), font_site, site_w)
            self.create_text(x_text, y + 18, text=site, anchor="w", font=font_site, fill=TEXT)
            user = str(item.get("username") or "")
            user_text = fit_text(user if user else "логин не указан", font_user, site_w)
            self.create_text(
                x_text, y + 36, text=user_text, anchor="w", font=font_user,
                fill=TEXT_2 if user else TEXT_3,
            )
            if item.get("locked"):
                self.create_text(
                    w - right_pad - 6, y + self.ROW_H / 2.0, text=lock_text, anchor="e",
                    font=font_lock, fill=WARNING,
                )
            else:
                self.create_text(
                    w - right_pad - 6, y + self.ROW_H / 2.0, text=mask_text, anchor="e",
                    font=font_mask, fill=TEXT_3,
                )
        self._thumb = None
        if self._has_scroll():
            total = len(self._items)
            track_y1, track_y2 = 4, h - 4
            track_h = track_y2 - track_y1
            if track_h > 12:
                thumb_h = max(24.0, track_h * vis / total)
                max_scroll = max(1, total - vis)
                ty = track_y1 + (track_h - thumb_h) * (self._scroll / max_scroll)
                x2 = w - 4
                round_rect(self, x2 - 3, ty, x2, ty + thumb_h, 1.5, fill="#3a4a66", outline="")
                self._thumb = (x2 - 6, ty, x2 + 2, ty + thumb_h, track_y1, track_y2, thumb_h, max_scroll)
        if self._focused and self._items:
            round_rect(self, 1, 1, w - 2, h - 2, 8, fill="", outline=ACCENT_SOFT)

    # ---- events
    def _row_at(self, y: float) -> int | None:
        if y < 0:
            return None
        idx = int(y // self.ROW_H) + self._scroll
        if 0 <= idx < len(self._items) and y < self._visible_rows() * self.ROW_H:
            return idx
        return None

    def _on_click(self, e) -> None:
        self.focus_set()
        if self._thumb and e.x >= self._thumb[0]:
            tx1, ty1, tx2, ty2, track_y1, track_y2, thumb_h, max_scroll = self._thumb
            if ty1 - 2 <= e.y <= ty2 + 2:
                self._drag = (e.y - ty1, self._scroll)
            else:
                self._jump_thumb(e.y - thumb_h / 2.0)
            return
        idx = self._row_at(e.y)
        if idx is None:
            return
        entry_id = self._items[idx]["id"]
        if entry_id != self._selected:
            self.select_id(entry_id, emit=True)

    def _on_double(self, e) -> None:
        idx = self._row_at(e.y)
        if idx is None:
            return
        entry_id = self._items[idx]["id"]
        if self._on_activate is not None:
            self._on_activate(entry_id)

    def _jump_thumb(self, top: float) -> None:
        if not self._thumb:
            return
        _x1, ty1, _x2, ty2, track_y1, track_y2, thumb_h, max_scroll = self._thumb
        span = max(1.0, (track_y2 - track_y1) - thumb_h)
        frac = max(0.0, min(1.0, (top - track_y1) / span))
        self._scroll = int(round(frac * max_scroll))
        self._draw()

    def _on_drag(self, e) -> None:
        if self._drag is None or not self._thumb:
            return
        off, _start = self._drag
        _x1, ty1, _x2, ty2, track_y1, track_y2, thumb_h, max_scroll = self._thumb
        span = max(1.0, (track_y2 - track_y1) - thumb_h)
        frac = max(0.0, min(1.0, (e.y - off - track_y1) / span))
        new = int(round(frac * max_scroll))
        if new != self._scroll:
            self._scroll = new
            self._draw()

    def _on_motion(self, e) -> None:
        idx = self._row_at(e.y)
        entry_id = self._items[idx]["id"] if idx is not None else None
        if entry_id != self._hover:
            self._hover = entry_id
            self._draw()

    def _on_leave(self, _e) -> None:
        if self._hover is not None:
            self._hover = None
            self._draw()

    def _on_wheel(self, e) -> None:
        if not self._has_scroll():
            return
        step = -1 if e.delta > 0 else 1
        new = max(0, min(len(self._items) - self._visible_rows(), self._scroll + step))
        if new != self._scroll:
            self._scroll = new
            self._draw()

    def _focus_in(self, _e) -> None:
        self._focused = True
        self._draw()

    def _focus_out(self, _e) -> None:
        self._focused = False
        self._draw()

    def _key_move(self, delta: int) -> None:
        if not self._items:
            return
        cur = self._index_of(self._selected)
        if cur is None:
            cur = self._scroll
        idx = max(0, min(len(self._items) - 1, cur + delta))
        self.select_id(self._items[idx]["id"], emit=True)
        vis = self._visible_rows()
        if idx < self._scroll:
            self._scroll = idx
        elif idx >= self._scroll + vis:
            self._scroll = idx - vis + 1
        self._clamp_scroll()
        self._draw()

    def _key_activate(self) -> None:
        if self._selected is not None and self._on_activate is not None:
            self._on_activate(self._selected)
