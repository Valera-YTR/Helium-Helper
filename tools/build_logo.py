"""Сборка логотипа и иконок Helium Helper (знак «Звезда + искра»).

Логотип — оригинальный знак без торговых марок браузеров: белая шестилучевая
звезда Helium на синей градиентной плитке, бирюзовая искра Helper в правом
верхнем углу и маленькая белая искра рядом.

Запуск (нужен Pillow, самой программе он не требуется):
    python -X utf8 tools\\build_logo.py

Скрипт пересобирает:
- helium_migrator/assets/logo.png, logo_48.png, logo_32.png, app.ico;
- helium_extension/icons/icon16.png, icon32.png, icon48.png, icon128.png;
- docs/logo.png и docs/social-preview.png (обложка для GitHub).
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
APP_ASSETS = ROOT / "helium_migrator" / "assets"
EXT_ICONS = ROOT / "helium_extension" / "icons"
DOCS = ROOT / "docs"

SIZE = 512
SS = 4
W = SIZE * SS

BLUE_TOP = (76, 107, 245)
BLUE_BOTTOM = (42, 71, 214)
CYAN = (103, 232, 249, 255)
WHITE = (244, 247, 255, 255)
PAGE = (11, 14, 20)


def _m(value: float) -> int:
    return int(round(value / 512 * W))


def _vertical_gradient(top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    strip = Image.new("RGB", (1, W))
    px = strip.load()
    for y in range(W):
        t = y / max(1, W - 1)
        px[0, y] = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
    return strip.resize((W, W), Image.BILINEAR).convert("RGBA")


def _sparkle(draw: ImageDraw.ImageDraw, cx: float, cy: float, outer: float, inner: float, fill) -> None:
    pts = []
    for i in range(8):
        ang = math.radians(-90 + i * 45)
        r = outer if i % 2 == 0 else inner
        pts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
    draw.polygon(pts, fill=fill)


def _helium_star(draw: ImageDraw.ImageDraw, cx: float, cy: float, R: float) -> None:
    for k in range(6):
        ang = math.radians(-90 + k * 60)
        ca, sa = math.cos(ang), math.sin(ang)

        def pt(r: float, side: float) -> tuple[float, float]:
            return (cx + (r * ca - side * sa), cy + (r * sa + side * ca))

        draw.polygon(
            [
                pt(0.08 * R, -0.10 * R),
                pt(0.58 * R, -0.17 * R),
                pt(1.00 * R, 0.0),
                pt(0.58 * R, 0.17 * R),
                pt(0.08 * R, 0.10 * R),
            ],
            fill=WHITE,
        )
    r0 = 0.16 * R
    draw.ellipse([cx - r0, cy - r0, cx + r0, cy + r0], fill=WHITE)


def _render_master() -> tuple[Image.Image, Image.Image]:
    """Возвращает (плитка со знаком, маска плитки) в разрешении W×W."""
    gradient = _vertical_gradient(BLUE_TOP, BLUE_BOTTOM)
    tile = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    mask = Image.new("L", (W, W), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle(
        [_m(24), _m(24), W - _m(24), W - _m(24)], radius=_m(112), fill=255
    )
    tile.paste(gradient, (0, 0), mask)

    # Тонкий внутренний кант и мягкий верхний блик.
    overlay = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rounded_rectangle(
        [_m(27), _m(27), W - _m(27), W - _m(27)],
        radius=_m(109),
        outline=(255, 255, 255, 26),
        width=_m(2.2),
    )
    gloss = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    gd = ImageDraw.Draw(gloss)
    gd.ellipse([_m(-140), _m(-300), W + _m(140), _m(250)], fill=(255, 255, 255, 20))
    gloss = gloss.filter(ImageFilter.GaussianBlur(_m(40)))
    gloss.putalpha(
        Image.composite(gloss.getchannel("A"), Image.new("L", (W, W), 0), mask)
    )
    tile.alpha_composite(gloss)
    tile.alpha_composite(overlay)

    draw = ImageDraw.Draw(tile)
    _helium_star(draw, _m(248), _m(270), _m(166))
    _sparkle(draw, _m(392), _m(122), _m(42), _m(13), CYAN)
    _sparkle(draw, _m(418), _m(178), _m(16), _m(6), (255, 255, 255, 205))
    return tile, mask


def _with_shadow(tile: Image.Image, mask: Image.Image) -> Image.Image:
    out = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    shadow_alpha = mask.filter(ImageFilter.GaussianBlur(_m(18))).point(
        lambda a: int(a * 0.45)
    )
    shadow = Image.new("RGBA", (W, W), (0, 0, 0, 255))
    shadow.putalpha(shadow_alpha)
    out.alpha_composite(shadow, (0, _m(12)))
    out.alpha_composite(tile)
    return out


def _resize(master: Image.Image, size: int) -> Image.Image:
    return master.resize((size, size), Image.LANCZOS)


def _font(names: tuple[str, ...], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    fonts = Path(r"C:\Windows\Fonts")
    for name in names:
        try:
            return ImageFont.truetype(str(fonts / name), size)
        except OSError:
            continue
    return ImageFont.load_default()


def build_social_preview(logo: Image.Image) -> None:
    width, height = 1280, 640
    bg = Image.new("RGB", (width, height), PAGE)
    draw = ImageDraw.Draw(bg)

    # Мягкое синее свечение за логотипом (без numpy: рисуем и размываем).
    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([-160, 10, 560, 730], fill=(61, 91, 228, 80))
    gd.ellipse([900, -240, 1420, 280], fill=(103, 232, 249, 30))
    glow = glow.filter(ImageFilter.GaussianBlur(110))
    bg = Image.alpha_composite(bg.convert("RGBA"), glow)
    draw = ImageDraw.Draw(bg)

    logo_size = 360
    bg.alpha_composite(logo.resize((logo_size, logo_size), Image.LANCZOS), (86, 140))

    x = 500
    title_f = _font(("segoeuib.ttf", "arialbd.ttf"), 92)
    sub_f = _font(("segoeui.ttf", "arial.ttf"), 36)
    feat_f = _font(("segoeui.ttf", "arial.ttf"), 25)
    small_f = _font(("segoeuib.ttf", "arialbd.ttf"), 22)

    draw.text((x, 176), "Helium Helper", font=title_f, fill=(238, 241, 246))
    draw.rectangle([x, 296, x + 86, 302], fill=(103, 232, 249))
    draw.text((x, 330), "Перенос данных из Chrome в Helium", font=sub_f, fill=(168, 176, 192))
    draw.text(
        (x, 408),
        "Закладки · Пароли · Расширения · История · Автозаполнение",
        font=feat_f,
        fill=(124, 134, 153),
    )
    draw.text(
        (x, 492),
        "Windows · Python · тёмная тема · открытый исходный код",
        font=small_f,
        fill=(86, 99, 122),
    )
    bg.convert("RGB").save(DOCS / "social-preview.png")


def main() -> None:
    for folder in (APP_ASSETS, EXT_ICONS, DOCS):
        folder.mkdir(parents=True, exist_ok=True)

    tile, mask = _render_master()
    master = _with_shadow(tile, mask)

    logo512 = _resize(master, 512)
    logo512.save(APP_ASSETS / "logo.png")
    _resize(master, 48).save(APP_ASSETS / "logo_48.png")
    _resize(master, 32).save(APP_ASSETS / "logo_32.png")
    logo512.save(DOCS / "logo.png")

    ico_sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    frames = [_resize(master, s) for s in ico_sizes]
    frames[-1].save(
        APP_ASSETS / "app.ico",
        format="ICO",
        sizes=[(s, s) for s in ico_sizes],
        append_images=frames[:-1],
    )

    for size in (16, 32, 48, 128):
        _resize(master, size).save(EXT_ICONS / f"icon{size}.png")

    build_social_preview(logo512)
    print("Готово: логотип, app.ico, иконки расширения и обложка docs/social-preview.png")


if __name__ == "__main__":
    main()
