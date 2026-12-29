"""Генератор 3-слайдовых каруселей JPEG (1080×1350, 4:5) на Pillow в палитре NearbyNinja.

Слайды:
  1. Обложка с фото блюда (или картой-сеткой при отсутствии фото), городом, названием и атрибуцией CC.
  2. Карточка-гид: название в меню (для показа в кафе), «Что это», «Как есть».
  3. CTA: как найти 3 места рядом в Telegram-боте за 1 тап.

Все файлы сохраняются как baseline RGB JPEG (< 8 МБ) для максимальной совместимости с Meta/VK/Telegram.
"""

from __future__ import annotations

import io
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from PIL import Image, ImageDraw, ImageFont

from scripts.social.content import PostBundle, SocialError
from scripts.social.http import HttpError, Transport, urllib_transport

CARD_W = 1080
CARD_H = 1350
MAX_JPEG_BYTES = 8_000_000

BG_DARK = "#0f172a"
GRID_COLOR = "#1c2a44"
CARD_BG = "#16243d"
CARD_BORDER = "#243b61"
ACCENT = "#2481cc"
ACCENT_LIGHT = "#93c5fd"
TEXT_WHITE = "#ffffff"
TEXT_LIGHT = "#e2e8f0"
TEXT_MUTED = "#94a3b8"

_FONT_BOLD_CANDIDATES = (
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/chinese/NotoSansSC-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
)

_FONT_REGULAR_CANDIDATES = (
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "C:/Windows/Fonts/arial.ttf",
)

# Шрифты для нелатинских/некириллических письменностей (Тайланд, Шри-Ланка, Бали).
# Вьетнамские диакритики (U+1E00..U+1EFF) и латинский балийский/индонезийский
# покрываются основными NotoSans / DejaVuSans.
_SCRIPT_FONT_CANDIDATES: dict[str, dict[bool, tuple[str, ...]]] = {
    "thai": {
        True: (
            "/usr/share/fonts/truetype/noto/NotoSansThai-Bold.ttf",
            "/usr/share/fonts/opentype/tlwg/Loma-Bold.otf",
            "/usr/share/fonts/truetype/tlwg/Loma-Bold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSansThai-Regular.ttf",
            "/usr/share/fonts/opentype/tlwg/Loma.otf",
            "/System/Library/Fonts/Thonburi.ttc",
            "C:/Windows/Fonts/leelawdb.ttf",
        ),
        False: (
            "/usr/share/fonts/truetype/noto/NotoSansThai-Regular.ttf",
            "/usr/share/fonts/opentype/tlwg/Loma.otf",
            "/usr/share/fonts/truetype/tlwg/Loma.ttf",
            "/System/Library/Fonts/Thonburi.ttc",
            "C:/Windows/Fonts/leelawui.ttf",
        ),
    },
    "sinhala": {
        True: (
            "/usr/share/fonts/truetype/noto/NotoSansSinhala-Bold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSansSinhala-Regular.ttf",
            "/usr/share/fonts/truetype/sinhala/lklug.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSerifBold.ttf",
            "/System/Library/Fonts/Supplemental/Sinhala MN.ttc",
            "C:/Windows/Fonts/iskpotab.ttf",
        ),
        False: (
            "/usr/share/fonts/truetype/noto/NotoSansSinhala-Regular.ttf",
            "/usr/share/fonts/truetype/sinhala/lklug.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSerif.ttf",
            "/System/Library/Fonts/Supplemental/Sinhala MN.ttc",
            "C:/Windows/Fonts/iskpota.ttf",
        ),
    },
    "tamil": {
        True: (
            "/usr/share/fonts/truetype/noto/NotoSansTamil-Bold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSansTamil-Regular.ttf",
            "/usr/share/fonts/truetype/lohit-tamil/Lohit-Tamil.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
            "/System/Library/Fonts/Supplemental/Tamil MN.ttc",
            "C:/Windows/Fonts/latha.ttf",
        ),
        False: (
            "/usr/share/fonts/truetype/noto/NotoSansTamil-Regular.ttf",
            "/usr/share/fonts/truetype/lohit-tamil/Lohit-Tamil.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
            "/System/Library/Fonts/Supplemental/Tamil MN.ttc",
            "C:/Windows/Fonts/latha.ttf",
        ),
    },
    "balinese": {
        True: (
            "/usr/share/fonts/truetype/noto/NotoSansBalinese-Bold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSansBalinese-Regular.ttf",
        ),
        False: (
            "/usr/share/fonts/truetype/noto/NotoSansBalinese-Regular.ttf",
        ),
    },
}


def detect_script(text: str) -> str:
    """Определяет письменность строки для выбора шрифта (thai/sinhala/tamil/balinese/default)."""
    for ch in str(text or ""):
        cp = ord(ch)
        if 0x0E00 <= cp <= 0x0E7F:
            return "thai"
        if 0x0D80 <= cp <= 0x0DFF:
            return "sinhala"
        if 0x0B80 <= cp <= 0x0BFF:
            return "tamil"
        if 0x1B00 <= cp <= 0x1B7F:
            return "balinese"
    return "default"


def load_font(
    size: int,
    *,
    bold: bool = False,
    script: str = "default",
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Подбирает шрифт под письменность (кириллица/латиница/вьетнамский, тайский, сингальский, тамильский, балийский)."""
    candidates: list[str] = []
    if script != "default" and script in _SCRIPT_FONT_CANDIDATES:
        env_script = f"SOCIAL_FONT_{script.upper()}_{'BOLD' if bold else 'REGULAR'}"
        val = os.environ.get(env_script, "").strip()
        if val:
            candidates.append(val)
        candidates.extend(_SCRIPT_FONT_CANDIDATES[script][bold])

    env_key = "SOCIAL_FONT_BOLD" if bold else "SOCIAL_FONT_REGULAR"
    env_path = os.environ.get(env_key, "").strip()
    if env_path:
        candidates.append(env_path)
    candidates.extend(_FONT_BOLD_CANDIDATES if bold else _FONT_REGULAR_CANDIDATES)

    for path in candidates:
        if path and Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def load_font_for_text(
    text: str,
    size: int,
    *,
    bold: bool = False,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Выбирает шрифт автоматически по письменности переданного текста."""
    return load_font(size, bold=bold, script=detect_script(text))


def wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: Any,
    max_width: int,
    *,
    max_lines: int | None = None,
) -> list[str]:
    """Переносит текст по пиксельной ширине с обрезкой многоточием при превышении max_lines."""
    clean = " ".join(str(text or "").split())
    if not clean:
        return []
    words = clean.split(" ")
    lines: list[str] = []
    cur = ""
    for word in words:
        trial = word if not cur else f"{cur} {word}"
        if draw.textlength(trial, font=font) <= max_width:
            cur = trial
            continue
        if cur:
            lines.append(cur)
        # Если отдельное слово шире строки — режем по символам.
        if draw.textlength(word, font=font) > max_width:
            chunk = ""
            for ch in word:
                if chunk and draw.textlength(chunk + ch, font=font) > max_width:
                    lines.append(chunk)
                    chunk = ch
                else:
                    chunk += ch
            cur = chunk
        else:
            cur = word
    if cur:
        lines.append(cur)

    if max_lines is not None and len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and draw.textlength(last + "…", font=font) > max_width:
            last = last[:-1].rstrip(" ,;:-")
        lines[-1] = (last or "") + "…"
    return lines


def _cover_crop(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    """Масштабирует и центрированно обрезает фото под точный размер target_w × target_h."""
    src = img.convert("RGB")
    sw, sh = src.size
    if sw <= 0 or sh <= 0:
        raise SocialError("пустое изображение блюда")
    scale = max(target_w / sw, target_h / sh)
    nw = max(target_w, round(sw * scale))
    nh = max(target_h, round(sh * scale))
    resized = src.resize((nw, nh), Image.Resampling.LANCZOS)
    left = (nw - target_w) // 2
    top = (nh - target_h) // 2
    return resized.crop((left, top, left + target_w, top + target_h))


def _draw_grid_bg(img: Image.Image) -> None:
    d = ImageDraw.Draw(img)
    for x in range(0, CARD_W, 60):
        d.line([(x, 0), (x, CARD_H)], fill=GRID_COLOR, width=1)
    for y in range(0, CARD_H, 60):
        d.line([(0, y), (CARD_W, y)], fill=GRID_COLOR, width=1)


def _apply_vertical_gradient(
    base: Image.Image,
    y_start: int,
    y_end: int,
    alpha_start: int,
    alpha_end: int,
) -> Image.Image:
    """Накладывает плавный тёмно-синий градиент на полосу [y_start, y_end]."""
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    span = max(1, y_end - y_start)
    for y in range(max(0, y_start), min(base.height, y_end)):
        t = (y - y_start) / span
        alpha = round(alpha_start + (alpha_end - alpha_start) * t)
        od.line([(0, y), (base.width, y)], fill=(15, 23, 42, max(0, min(255, alpha))))
    return Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")


def _draw_badge(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    font: Any,
    *,
    bg: str = ACCENT,
    fg: str = TEXT_WHITE,
    pad_x: int = 24,
    pad_y: int = 12,
    radius: int = 999,
) -> int:
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    box = [x, y, x + tw + pad_x * 2, y + th + pad_y * 2]
    draw.rounded_rectangle(box, radius=radius, fill=bg)
    draw.text((x + pad_x - bbox[0], y + pad_y - bbox[1]), text, font=font, fill=fg)
    return box[2]


def _draw_pin_emblem(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int = 86) -> None:
    """Круглая эмблема-пин в стиле scripts/seo_og.py."""
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=ACCENT)
    draw.ellipse([cx - r + 18, cy - r + 18, cx + r - 18, cy + r - 18], outline=TEXT_LIGHT, width=6)
    draw.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], fill=TEXT_LIGHT)


def load_photo(
    bundle: PostBundle,
    *,
    transport: Transport | None = None,
    fetch_photo: bool = True,
    strict_photo: bool = False,
) -> Image.Image | None:
    """Загружает фото блюда: сначала локальный файл, затем Wikimedia URL (если разрешено)."""
    if bundle.local_photo_path:
        p = Path(bundle.local_photo_path)
        if p.is_file():
            try:
                with Image.open(p) as im:
                    return im.convert("RGB")
            except OSError as exc:
                if strict_photo:
                    raise SocialError(f"не удалось прочитать локальное фото {p}: {exc}") from exc

    if not fetch_photo or not bundle.image_url:
        if strict_photo:
            raise SocialError("фото блюда недоступно (нет локального файла или выключена загрузка)")
        return None

    http = transport or urllib_transport
    try:
        resp = http("GET", bundle.image_url, timeout=30.0)
        if resp.status_code != 200 or not resp.body:
            raise SocialError(f"HTTP {resp.status_code} при загрузке фото блюда")
        with Image.open(io.BytesIO(resp.body)) as im:
            return im.convert("RGB")
    except (HttpError, OSError, SocialError) as exc:
        if strict_photo:
            raise SocialError(f"не удалось загрузить фото {bundle.image_url}: {exc}") from exc
        return None


def _render_slide_1(bundle: PostBundle, photo: Image.Image | None) -> Image.Image:
    if photo is not None:
        img = _cover_crop(photo, CARD_W, CARD_H)
        img = _apply_vertical_gradient(img, 0, 260, 175, 0)
        img = _apply_vertical_gradient(img, 620, CARD_H, 0, 235)
    else:
        img = Image.new("RGB", (CARD_W, CARD_H), BG_DARK)
        _draw_grid_bg(img)
        d0 = ImageDraw.Draw(img)
        _draw_pin_emblem(d0, CARD_W // 2, 490, r=110)

    d = ImageDraw.Draw(img)
    pad = 64

    f_badge = load_font(28, bold=True)
    f_brand = load_font(30, bold=True)
    f_title = load_font(62, bold=True)
    local_script = detect_script(bundle.title_local)
    f_local = load_font_for_text(
        bundle.title_local,
        40 if local_script != "default" else 36,
        bold=local_script != "default",
    )
    f_meta = load_font(22, bold=False)

    badge_text = f"{bundle.city_name} · {bundle.country_name}"
    _draw_badge(d, pad, 56, badge_text, f_badge, bg=ACCENT, fg=TEXT_WHITE)

    brand_w = d.textlength(bundle.brand, font=f_brand)
    d.text((CARD_W - pad - brand_w, 66), bundle.brand, font=f_brand, fill=TEXT_WHITE)

    attr_text = ""
    if bundle.image_author and bundle.image_license:
        prefix = "Фото:" if bundle.lang == "ru" else "Photo:"
        attr_text = f"{prefix} {bundle.image_author} · {bundle.image_license}"
        while len(attr_text) > 58:
            attr_text = attr_text[:55].rstrip() + "…"

    footer_y = CARD_H - 64
    d.text((pad, footer_y), "1 / 3", font=f_meta, fill=TEXT_LIGHT)
    if attr_text:
        aw = d.textlength(attr_text, font=f_meta)
        d.text((CARD_W - pad - aw, footer_y), attr_text, font=f_meta, fill=TEXT_LIGHT)

    title_lines = wrap_text(d, bundle.dish_title, f_title, CARD_W - pad * 2, max_lines=3)
    local_lines: list[str] = []
    if bundle.title_local and bundle.title_local.lower() != bundle.dish_title.lower():
        local_lines = wrap_text(d, bundle.title_local, f_local, CARD_W - pad * 2, max_lines=2)

    title_lh = 74
    local_lh = 54 if local_script != "default" else 46
    block_h = len(title_lines) * title_lh + (len(local_lines) * local_lh + 18 if local_lines else 0)
    y = footer_y - 44 - block_h

    for line in title_lines:
        d.text((pad, y), line, font=f_title, fill=TEXT_WHITE)
        y += title_lh
    if local_lines:
        y += 18
        for line in local_lines:
            d.text((pad, y), line, font=f_local, fill=ACCENT_LIGHT)
            y += local_lh

    # Тонкая акцентная линия над заголовком.
    d.rounded_rectangle([pad, footer_y - 44 - block_h - 30, pad + 96, footer_y - 44 - block_h - 22], radius=4, fill=ACCENT)
    return img


def _render_slide_2(bundle: PostBundle) -> Image.Image:
    img = Image.new("RGB", (CARD_W, CARD_H), BG_DARK)
    _draw_grid_bg(img)
    d = ImageDraw.Draw(img)

    # Верхняя акцентная полоса
    d.rectangle([0, 0, CARD_W, 12], fill=ACCENT)

    pad = 68
    content_w = CARD_W - pad * 2

    local_script = detect_script(bundle.title_local)
    f_kicker = load_font(26, bold=True)
    f_title = load_font(46 if len(bundle.dish_title) > 36 else 52, bold=True)
    f_sec = load_font(26, bold=True)
    f_local = load_font_for_text(bundle.title_local, 46 if local_script != "default" else 42, bold=True)
    f_body = load_font(34, bold=False)
    f_meta = load_font(22, bold=False)

    if bundle.lang == "ru":
        lbl_show = "ПОКАЖИТЕ В КАФЕ"
        lbl_what = "ЧТО ЭТО"
        lbl_how = "КАК ЕСТЬ"
    else:
        lbl_show = "SHOW AT A CAFE"
        lbl_what = "WHAT IT IS"
        lbl_how = "HOW TO EAT"

    y = 72
    kicker = f"{bundle.city_name.upper()} · {bundle.country_name.upper()}"
    d.text((pad, y), kicker, font=f_kicker, fill=ACCENT_LIGHT)
    y += 48

    title_lh = 56 if len(bundle.dish_title) > 36 else 62
    title_lines = wrap_text(d, bundle.dish_title, f_title, content_w, max_lines=3)
    for line in title_lines:
        d.text((pad, y), line, font=f_title, fill=TEXT_WHITE)
        y += title_lh
    y += 32

    if bundle.title_local:
        local_lh = 60 if local_script != "default" else 52
        local_lines = wrap_text(d, bundle.title_local, f_local, content_w - 64, max_lines=2)
        card_h = 34 + 34 + len(local_lines) * local_lh + 30
        d.rounded_rectangle([pad, y, CARD_W - pad, y + card_h], radius=24, fill=CARD_BG, outline=CARD_BORDER, width=2)
        d.text((pad + 32, y + 26), lbl_show, font=f_sec, fill=ACCENT_LIGHT)
        ly = y + 66
        for line in local_lines:
            d.text((pad + 32, ly), line, font=f_local, fill=TEXT_WHITE)
            ly += local_lh
        y += card_h + 44

    if bundle.short_desc:
        d.text((pad, y), lbl_what, font=f_sec, fill=ACCENT_LIGHT)
        y += 42
        desc_lines = wrap_text(d, bundle.short_desc, f_body, content_w, max_lines=5)
        for line in desc_lines:
            d.text((pad, y), line, font=f_body, fill=TEXT_LIGHT)
            y += 46
        y += 40

    if bundle.how_to_eat:
        d.rounded_rectangle([pad, y, pad + 6, y + 180], radius=3, fill=ACCENT)
        tip_lines = wrap_text(d, bundle.how_to_eat, f_body, content_w - 30, max_lines=4)
        bar_h = 44 + len(tip_lines) * 46
        # Перерисовываем акцентную полосу точно по высоте блока.
        d.rectangle([pad, y, pad + 6, y + 180], fill=BG_DARK)
        d.rounded_rectangle([pad, y, pad + 6, y + bar_h], radius=3, fill=ACCENT)
        d.text((pad + 28, y), lbl_how, font=f_sec, fill=ACCENT_LIGHT)
        ty = y + 42
        for line in tip_lines:
            d.text((pad + 28, ty), line, font=f_body, fill=TEXT_LIGHT)
            ty += 46

    footer_y = CARD_H - 64
    d.line([(pad, footer_y - 26), (CARD_W - pad, footer_y - 26)], fill=CARD_BORDER, width=1)
    d.text((pad, footer_y), f"2 / 3 · {bundle.brand}", font=f_meta, fill=TEXT_MUTED)
    return img


def _render_slide_3(bundle: PostBundle) -> Image.Image:
    img = Image.new("RGB", (CARD_W, CARD_H), BG_DARK)
    _draw_grid_bg(img)
    d = ImageDraw.Draw(img)

    d.rectangle([0, 0, CARD_W, 12], fill=ACCENT)
    pad = 68
    content_w = CARD_W - pad * 2

    f_title = load_font(56, bold=True)
    f_step_num = load_font(30, bold=True)
    f_step = load_font(34, bold=False)
    f_cta = load_font(42, bold=True)
    f_sub = load_font(28, bold=False)
    f_meta = load_font(22, bold=False)

    _draw_pin_emblem(d, CARD_W // 2, 236, r=86)

    if bundle.lang == "ru":
        headline = "Где попробовать рядом?"
        steps = [
            "Отправь геолокацию в боте",
            "Нажми «Что попробовать»",
            "Получи 3 места рядом за секунды",
        ]
        footer_right = "Бесплатный Telegram-бот"
    else:
        headline = "Find it nearby in 1 tap"
        steps = [
            "Send your location to the bot",
            "Tap Local Specialties",
            "Get 3 nearby places instantly",
        ]
        footer_right = "Free Telegram bot"

    y = 372
    h_lines = wrap_text(d, headline, f_title, content_w, max_lines=2)
    for line in h_lines:
        lw = d.textlength(line, font=f_title)
        d.text(((CARD_W - lw) / 2, y), line, font=f_title, fill=TEXT_WHITE)
        y += 68
    y += 48

    for idx, step_text in enumerate(steps, start=1):
        row_h = 104
        d.rounded_rectangle([pad, y, CARD_W - pad, y + row_h], radius=22, fill=CARD_BG, outline=CARD_BORDER, width=2)
        cx, cy, cr = pad + 52, y + row_h // 2, 28
        d.ellipse([cx - cr, cy - cr, cx + cr, cy + cr], fill=ACCENT)
        num = str(idx)
        nb = d.textbbox((0, 0), num, font=f_step_num)
        nw, nh = nb[2] - nb[0], nb[3] - nb[1]
        d.text((cx - nw / 2 - nb[0], cy - nh / 2 - nb[1]), num, font=f_step_num, fill=TEXT_WHITE)
        sl = wrap_text(d, step_text, f_step, content_w - 132, max_lines=1)
        if sl:
            sb = d.textbbox((0, 0), sl[0], font=f_step)
            sh = sb[3] - sb[1]
            d.text((pad + 104, cy - sh / 2 - sb[1]), sl[0], font=f_step, fill=TEXT_LIGHT)
        y += row_h + 24

    y += 42
    cta_text = f"@{bundle.bot_username}"
    cb = d.textbbox((0, 0), cta_text, font=f_cta)
    cw, ch = cb[2] - cb[0], cb[3] - cb[1]
    pill_w = min(content_w, max(440, cw + 96))
    pill_h = 102
    px = (CARD_W - pill_w) // 2
    d.rounded_rectangle([px, y, px + pill_w, y + pill_h], radius=51, fill=ACCENT)
    d.text((CARD_W / 2 - cw / 2 - cb[0], y + pill_h / 2 - ch / 2 - cb[1]), cta_text, font=f_cta, fill=TEXT_WHITE)

    y += pill_h + 36
    host = urlsplit(bundle.site_url).netloc or bundle.site_url
    sub_text = f"{host}  ·  RU · EN · ZH"
    sw = d.textlength(sub_text, font=f_sub)
    d.text(((CARD_W - sw) / 2, y), sub_text, font=f_sub, fill=ACCENT_LIGHT)

    footer_y = CARD_H - 64
    d.line([(pad, footer_y - 26), (CARD_W - pad, footer_y - 26)], fill=CARD_BORDER, width=1)
    d.text((pad, footer_y), f"3 / 3 · {bundle.brand}", font=f_meta, fill=TEXT_MUTED)
    frw = d.textlength(footer_right, font=f_meta)
    d.text((CARD_W - pad - frw, footer_y), footer_right, font=f_meta, fill=TEXT_MUTED)
    return img


def _save_jpeg(img: Image.Image, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    rgb = img.convert("RGB")
    rgb.save(path, format="JPEG", quality=90, optimize=True, progressive=False)
    size = path.stat().st_size
    if size <= 0 or size >= MAX_JPEG_BYTES:
        raise SocialError(f"некорректный размер JPEG {path.name}: {size} байт")
    return path


def render_carousel(
    bundle: PostBundle,
    out_dir: Path,
    *,
    photo_image: Image.Image | None = None,
    transport: Transport | None = None,
    fetch_photo: bool = True,
    strict_photo: bool = False,
) -> list[Path]:
    """Рендерит 3 слайда (slide_1.jpg, slide_2.jpg, slide_3.jpg) в out_dir."""
    photo = photo_image
    if photo is None:
        photo = load_photo(bundle, transport=transport, fetch_photo=fetch_photo, strict_photo=strict_photo)

    slides = [
        _render_slide_1(bundle, photo),
        _render_slide_2(bundle),
        _render_slide_3(bundle),
    ]
    paths: list[Path] = []
    for idx, slide in enumerate(slides, start=1):
        paths.append(_save_jpeg(slide, out_dir / f"slide_{idx}.jpg"))
    return paths
