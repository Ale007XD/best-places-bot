"""OG-карточка 1200×630 для соцсетей (site/static/og.png): тёмный фон, пин, бренд и слоган.
Шрифты: Noto Sans SC Bold (кириллица+латиница+китайский в одном файле). Запуск из корня репо:

    python3 scripts/seo_og.py   # или: python -m scripts.seo_og
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1200, 630
FONT_BOLD = "/usr/share/fonts/truetype/chinese/NotoSansSC-Bold.ttf"
PIN_SVG_PATH = Path("site/static/favicon.svg")


def draw(out_path: str = "site/static/og.png") -> Path:
    img = Image.new("RGB", (W, H), "#0f172a")
    d = ImageDraw.Draw(img)
    # мягкая «черепица»-сетка на фоне (намёк на карту)
    for x in range(0, W, 60):
        d.line([(x, 0), (x, H)], fill="#1c2a44", width=1)
    for y in range(0, H, 60):
        d.line([(0, y), (W, y)], fill="#1c2a44", width=1)
    # акцентный круг-«пин»
    cx, cy, r = W // 2, 218, 86
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill="#2481cc")
    d.ellipse([cx - r + 18, cy - r + 18, cx + r - 18, cy + r - 18], outline="#e2e8f0", width=6)
    d.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], fill="#e2e8f0")
    f_brand = ImageFont.truetype(FONT_BOLD, 96)
    f_tag = ImageFont.truetype(FONT_BOLD, 44)
    f_sub = ImageFont.truetype(FONT_BOLD, 30)
    brand = "NearbyNinja"
    tag = "Hungry? Three places nearby — in seconds"
    sub = "RU · EN · 中文 · @NearbyNinjaBot"
    for text, font, y, fill in (
        (brand, f_brand, 342, "#ffffff"),
        (tag, f_tag, 470, "#93c5fd"),
        (sub, f_sub, 548, "#e2e8f0"),
    ):
        w = d.textlength(text, font=font)
        d.text(((W - w) / 2, y), text, font=font, fill=fill)
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    img.save(p, "PNG", optimize=True)
    return p


if __name__ == "__main__":
    print("ok:", draw())
