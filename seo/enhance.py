"""Пост-обработка собранного сайта: python -m seo enhance [--site _site] [--today [ISO-дата]].

Запускается ПОСЛЕ scripts.build_site (та же директория _site) и добавляет всё, что базовая
сборка не делает — без изменения её кода:

  1. JSON-LD: лендинг — SoftwareApplication + FAQPage + WebSite; гайды — Article + ItemList +
     BreadcrumbList; в head строковой правкой (patch_head) либо в полном рендере.
  2. hreflang: пара ru/en → полный набор (все языки сайта + x-default) на всех страницах.
  3. og:image/og:locale/twitter:card через patch_head на страницах базовой сборки.
  4. Гайды с AI-контентом (site/generated/guides/*): страница перегенерируется целиком —
     h1 с ключевым заголовком, интро, блюда h2, FAQ, перелинковка с другими городами.
  5. zh-страницы: лендинг/terms/privacy из site/content/zh.json + гайды из кэша с dishes_zh
     (без них город в zh пропускается — никаких машинных кальк с английского).
  6. sitemap.xml: все страницы (включая новые) + <lastmod> по дате git-коммита исходников,
     robots.txt, корневой редирект и 404 — с учётом всех языков.
  7. Поисковики вне Google (seo/engines.py): мета-верификация Яндекс.Вебмастера и Baidu
     (секреты YANDEX_VERIFICATION / BAIDU_VERIFICATION — на все страницы, включая корневой
     редирект), meta keywords на zh-страницах (Baidu читает, Google/Яндекс игнорируют),
     push собранных URL в Baidu (BAIDU_PUSH_TOKEN). Яндекс.Метрика отключена (docs/PRIVACY.md).
     Ничего не задано — тихо пропускается, сборка не меняется.

Идемпотентно: повторный запуск поверх _site даёт тот же результат (страницы движка
пересоздаются, правки head применяются заново — регекс не находит уже обновлённый фрагмент).
"""

import argparse
import json
import logging
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path
from typing import Any

from seo import engines, generated, render
from seo.config import BASE_LANGS, GENERATED_DIR, SITE_DIR, Config, ru_in_city
from seo.config import load as load_config

logger = logging.getLogger(__name__)

# Пара hreflang из build_site.py: порядок зависит от языка страницы (текущий язык первым)
_HREFLANG_PAIR = re.compile(
    r'<link rel="alternate" hreflang="(?:ru|en)" href="[^"]+">'
    r'<link rel="alternate" hreflang="(?:ru|en)" href="[^"]+">'
)
_OG_URL = re.compile(r'<meta property="og:url" content="[^"]+">')
_SCRIPT_TAG = re.compile(r"<script.*?</script>", re.DOTALL)


_OG_BLOCK = re.compile(
    r'<meta property="og:type" content="[^"]*">'
    r'<meta property="og:title" content="[^"]*">'
    r'<meta property="og:description" content="[^"]*">'
    r'<meta property="og:url" content="[^"]*">'
)
_LANG_SPAN = re.compile(r'<span class="lang">.*?</span>', re.DOTALL)


def _lang_switch_html(cfg: Config, lang: str, path: str, *, alts: dict[str, str] | None = None) -> str:
    """Переключатель языков в шапке для всех языков сайта (включая zh)."""
    from seo.config import LANG_NAMES

    mapping = alts if alts is not None else {code: path.replace(path.split("/")[0], code, 1) for code in cfg.langs}
    parts = []
    for code in cfg.langs:
        if code == lang or code not in mapping:
            continue
        href = render.home_rel(path, "en") if mapping[code] == "" else render.rel(path, mapping[code])
        parts.append(f'<a href="{render.esc(href)}" hreflang="{code}" lang="{code}">{render.esc(LANG_NAMES[code])}</a>')
    return f'<span class="lang">{" · ".join(parts)}</span>'


def patch_head(
    html_text: str, cfg: Config, lang: str, path: str, schemas: list[dict[str, Any]], *, description: str | None = None
) -> str:
    """Правки <head> и переключателя языков страницы базовой сборки. Не нашли паттерн — не трогаем."""
    if lang not in cfg.langs:  # например zh-страниц нет, а langs = ru/en — страница без изменений
        return html_text
    title = re.search(r"<title>(.*?)</title>", html_text, re.DOTALL)
    desc = re.search(r'<meta name="description" content="([^"]*)">', html_text)
    if not (title and desc):
        return html_text
    if description and desc.group(1).strip() != description:
        # замена описания (юридические страницы базовой сборки носили title вместо описания)
        html_text = html_text[: desc.start(1)] + description + html_text[desc.end(1) :]
        desc = re.search(r'<meta name="description" content="([^"]*)">', html_text)
    # полный набор уже стоит (маркер — x-default, которого в базовой сборке нет) — не трогаем:
    # регекс пары ru/en находит и начало ПОЛНОГО набора, повторная замена дублировала zh/x-default
    m = _HREFLANG_PAIR.search(html_text)
    if m and 'hreflang="x-default"' not in html_text:
        alts = {code: path.replace(path.split("/")[0], code, 1) for code in cfg.langs}
        html_text = html_text[: m.start()] + render.hreflang_links(cfg, path, alts) + html_text[m.end() :]
    if 'property="og:image"' not in html_text:
        block = render.og_block(cfg, path, title.group(1), desc.group(1), lang=lang)
        og_seq = _OG_BLOCK.search(html_text)
        if og_seq:
            html_text = html_text[: og_seq.start()] + block + html_text[og_seq.end() :]
        else:
            og = _OG_URL.search(html_text)
            if og:
                for prop in ("og:type", "og:title", "og:description", "og:url"):
                    block = re.sub(rf'<meta property="{prop}" content="[^"]*">', "", block)
                html_text = html_text[: og.end()] + block + html_text[og.end() :]
    if "application/ld+json" not in html_text:
        html_text = html_text.replace("</head>", render.jsonld(*schemas) + "</head>")
    sw = _LANG_SPAN.search(html_text)
    if sw:
        new_sw = _lang_switch_html(cfg, lang, path)
        if sw.group(0) != new_sw:
            html_text = html_text[: sw.start()] + new_sw + html_text[sw.end() :]
    return html_text


def lastmod_for(source: Path, today: str) -> str:
    """Дата последнего изменения исходника из git (сборка без истории — сегодня: выкладка=обновление)."""
    try:
        rel_source = source.resolve().relative_to(SITE_DIR.parent)
    except (ValueError, OSError):
        return today
    try:
        r = subprocess.run(
            ["git", "log", "-1", "--format=%cI", "--", str(rel_source)],
            capture_output=True,
            text=True,
            cwd=SITE_DIR.parent,
            check=True,
        )
        stamp = r.stdout.strip()
        return stamp[:10] if stamp else today
    except (subprocess.CalledProcessError, FileNotFoundError, OSError):
        return today


def _lastmod_source(cfg: Config, rel_page: str) -> Path:
    """Исходник, определяющий дату страницы: контент языка, кэш генерации или словарь блюд."""
    if rel_page == "index.html":
        return SITE_DIR / "content" / "en.json"
    parts = rel_page.split("/")
    lang = parts[0] if parts[0] in cfg.langs else ""
    if not lang:
        return SITE_DIR.parent / "scripts" / "build_site.py"
    if len(parts) == 2:  # index/terms/privacy
        return SITE_DIR / "content" / f"{lang}.json"
    if rel_page.endswith("guide/index.html"):
        return SITE_DIR / "content" / f"{lang}.json"
    if len(parts) >= 3 and parts[1] == "guide":  # guide/<city>.html
        gen = GENERATED_DIR / "guides" / lang / f"{Path(rel_page).stem}.json"
        return gen if gen.is_file() else SITE_DIR.parent / "bot" / "data" / "specialties.json"
    if len(parts) >= 3 and parts[1] == "dish":  # dish/<dish_id>.html
        gen = GENERATED_DIR / "dishes" / lang / f"{Path(rel_page).stem}.json"
        return gen if gen.is_file() else SITE_DIR.parent / "bot" / "data" / "specialties.json"
    return SITE_DIR / "content" / f"{lang}.json"


def _patch_built_pages(cfg: Config, site: Path) -> int:
    """terms/privacy/consent ru/en базовой сборки: hreflang, og (без дублей), JSON-LD и переключатель языков."""
    patched = 0
    for lang in BASE_LANGS:
        for kind in ("terms", "privacy", "consent"):
            p = site / lang / f"{kind}.html"
            if p.is_file():
                schema = {
                    "@context": "https://schema.org",
                    "@type": "WebPage",
                    "name": cfg.content(lang)[kind]["title"],
                    "inLanguage": lang,
                    "isPartOf": {"@type": "WebSite", "name": cfg.brand, "url": cfg.base + "/"},
                }
                legal_desc = {
                    (
                        "terms",
                        "ru",
                    ): "Правила использования бота NearbyNinja и покупки внутри Telegram: ограничения, возвраты и поддержка.",
                    (
                        "terms",
                        "en",
                    ): "NearbyNinja bot terms of use and purchases inside Telegram: limits, refunds and support.",
                    (
                        "privacy",
                        "ru",
                    ): "Политика конфиденциальности NearbyNinja: какие данные обрабатывают сайт и бот, кто их получает и как их удалить.",
                    (
                        "privacy",
                        "en",
                    ): "NearbyNinja privacy policy: what data the website and bot process, who receives it and how to delete it.",
                    (
                        "consent",
                        "ru",
                    ): "Отдельное согласие на обработку геолокации в Web Finder NearbyNinja: цели, состав данных, получатели, срок и отзыв.",
                    (
                        "consent",
                        "en",
                    ): "Separate consent for geolocation processing in NearbyNinja Web Finder: purpose, data, recipients, retention and revocation.",
                }.get((kind, lang))
                text = p.read_text(encoding="utf-8")
                new = patch_head(text, cfg, lang, f"{lang}/{kind}.html", [schema], description=legal_desc)
                if new != text:
                    p.write_text(new, encoding="utf-8")
                    patched += 1
    return patched


def _dish_texts(d: dict[str, Any], lang: str, gen: dict[str, Any] | None) -> tuple[str, str, str]:
    """(title, desc, tip) блюда на языке; заголовок включает локальное название (title_local)."""
    local = str(d.get("title_local") or "").strip()

    def _with_local(alt: str) -> str:
        alt_s = alt.strip()
        if not local:
            return alt_s
        if not alt_s or alt_s.casefold() == local.casefold() or local.casefold() in alt_s.casefold():
            return alt_s or local
        return f"{local} — {alt_s}"

    if lang == "zh" and gen and gen.get("dishes_zh", {}).get(d["id"]):
        z = gen["dishes_zh"][d["id"]]
        return _with_local(z["title"]), z["desc"], z["tip"]
    if lang == "ru":
        return _with_local(d["title_ru"]), d["short_desc"], d["how_to_eat"]
    return (
        _with_local(d.get("title_en") or d["title_ru"]),
        d.get("short_desc_en") or d["short_desc"],
        d.get("how_to_eat_en") or d["how_to_eat"],
    )


def _dish_aka(d: dict[str, Any], title: str, lang: str) -> str:
    """Строка альтернативных написаний блюда из title_ascii и search_tokens (для поиска по латинице)."""
    low_title = title.casefold()
    seen: list[str] = []
    for tok in (d.get("title_ascii"), *(d.get("search_tokens") or ())):
        s = str(tok or "").strip()
        if not s or s.casefold() in low_title or any(s.casefold() == x.casefold() for x in seen):
            continue
        seen.append(s)
        if len(seen) >= 4:
            break
    if not seen:
        return ""
    label = {"ru": "Пишут также", "en": "Also written", "zh": "常见拼写"}.get(lang, "Also written")
    return f'<p class="dish-aka"><strong>{render.esc(label)}:</strong> {render.esc(", ".join(seen))}</p>'


# Шаблоны фраз официанту (синхронизированы с bot/services/specialties.py; проверяется в scripts/test_site.py,
# чтобы seo/ оставался без зависимости от bot.config/pydantic_settings).
_ORDER_TEMPLATES: dict[str, dict[str, str]] = {
    "VN": {
        "normal": "Cho tôi {qty} phần {local}, cảm ơn!",
        "mild": "Cho tôi {qty} phần {local}, không cay, cảm ơn!",
        "mild_short": "Không cay",
    },
    "TH": {
        "normal": "ขอ {local} {qty} ที่ ขอบคุณครับ/ค่ะ",
        "mild": "ขอ {local} {qty} ที่ ไม่เผ็ด ขอบคุณครับ/ค่ะ",
        "mild_short": "ไม่เผ็ด",
    },
    "ID": {
        "normal": "Saya pesan {qty} porsi {local}, terima kasih!",
        "mild": "Saya pesan {qty} porsi {local}, tidak pedas, terima kasih!",
        "mild_short": "Tidak pedas",
    },
    "MY": {
        "normal": "Saya mahu {qty} {local}, terima kasih!",
        "mild": "Saya mahu {qty} {local}, tidak pedas, terima kasih!",
        "mild_short": "Tidak pedas",
    },
}
_DEFAULT_ORDER_TEMPLATE: dict[str, str] = {
    "normal": "{qty} {local}, please!",
    "mild": "{qty} {local}, not spicy, please!",
    "mild_short": "Not spicy",
}


def _dish_order_html(country_code: str, d: dict[str, Any], g: dict[str, Any]) -> str:
    """Блок фразы для заказа официанту и «не остро» (как в scripts/build_site.py)."""
    local = " ".join(str(d.get("title_local") or "").split())
    if not local:
        return ""
    tpl = _ORDER_TEMPLATES.get(str(country_code or "").upper(), _DEFAULT_ORDER_TEMPLATE)
    ord_text = tpl["normal"].format(qty=1, local=local)
    mild_text = tpl["mild_short"]
    return (
        f'<p class="order-phrase"><strong>{render.esc(g["order_phrase"])}:</strong> '
        f'<span class="order-local">{render.esc(ord_text)}</span> '
        f'<span class="order-mild">· {render.esc(g["not_spicy"])}: <em>{render.esc(mild_text)}</em></span></p>'
    )


def guide_page(
    cfg: Config,
    lang: str,
    city: Any,
    gen: dict[str, Any],
    page_langs: tuple[str, ...] | None = None,
    *,
    date_modified: str | None = None,
) -> str:
    """Полная страница гайда города: h1 с ключом, интро, блюда h2, FAQ, перелинковка, CTA.

    page_langs — в каких языках существует ЭТОТ город (для hreflang/переключателя в chrome).
    """
    c = cfg.content(lang)
    g = c["guides"]
    name = city.name_ru if lang == "ru" else city.name_en if lang == "en" else city.name_zh
    path = f"{lang}/guide/{city.id}.html"
    index_path = f"{lang}/guide/index.html"
    h1 = {
        "ru": f"Что попробовать {ru_in_city(name)}",
        "en": f"What to try in {name}",
        "zh": f"{city.name_zh}美食指南",
    }[lang]
    meta_title = (gen.get("meta_title") or f"{h1} — {cfg.brand}")[:70]
    meta_description = (gen.get("meta_description") or f"{name}: {g['lead']}")[:170]
    blocks: list[str] = [f'<p class="lede">{render.esc(gen.get("intro", ""))}</p>']
    titles: list[str] = []
    dish_urls: list[str] = []
    city_btn_label = {"ru": "🗺 Карта города", "en": "🗺 City map", "zh": "🗺 城市地图"}[lang]
    dish_btn_label = {"ru": "🔎 Найти рядом", "en": "🔎 Find nearby", "zh": "🔎 附近查找"}[lang]
    finder_css = render.rel(path, "static/finder.css")
    finder_js = render.rel(path, "static/finder.js")
    for d in city.dishes:
        title, desc, tip = _dish_texts(d, lang, gen)
        titles.append(title)
        aka_html = _dish_aka(d, title, lang)
        ord_html = _dish_order_html(city.country_code, d, g)
        srcs = "".join(
            f'<li><a href="{render.esc(u)}" rel="nofollow noopener">{render.esc(u)}</a></li>'
            for u in d.get("sources", [])
        )
        anchor = d["id"].replace("_", "-")
        has_dish_page = generated.load_dish(lang, d["id"]) is not None
        dish_rel = f"{lang}/dish/{d['id']}.html"
        dish_urls.append(cfg.url(dish_rel) if has_dish_page else f"{cfg.url(path)}#{anchor}")
        img = d.get("image") or {}
        photo = ""
        if img.get("url"):
            credit = f"{img.get('author') or 'Wikimedia Commons'} · {img.get('license') or 'CC'}"
            if img.get("source_url"):
                cap = f'<a href="{render.esc(img["source_url"])}" rel="nofollow noopener">{render.esc(credit)}</a>'
            else:
                cap = render.esc(credit)
            photo = (
                f'<figure class="dish-photo">'
                f'<img src="{render.esc(img["url"])}" alt="{render.esc(title)}" loading="lazy" decoding="async">'
                f"<figcaption>{cap}</figcaption></figure>"
            )
        more_label = {"ru": "Подробнее о блюде →", "en": "Full dish guide →", "zh": "菜品详解 →"}[lang]
        more_link = (
            f'<a class="btn btn-secondary dish-more" href="{render.esc(render.rel(path, dish_rel))}">'
            f"{render.esc(more_label)}</a>"
            if has_dish_page
            else ""
        )
        find_btn = (
            f'<div class="dish-actions">'
            f'<button type="button" class="btn btn-secondary dish-find" '
            f'data-city="{render.esc(city.id)}" data-dish="{render.esc(d["id"])}" '
            f'data-dish-title="{render.esc(title)}">{render.esc(dish_btn_label)}</button>'
            f"{more_link}</div>"
        )
        blocks.append(
            f'<div class="dish" id="{anchor}"><h2>{render.esc(title)}</h2>{aka_html}{photo}<p>{render.esc(desc)}</p>'
            f'<p class="tip"><strong>{render.esc(g["how_to_eat"])}:</strong> {render.esc(tip)}</p>{ord_html}'
            f'{find_btn}<ul class="sources">{srcs}</ul></div>'
        )
    others = [c2 for c2 in cfg.cities if c2.id != city.id]
    if lang == "zh":  # не у всех городов есть zh-страница: перелинковка только на существующие
        others = [c2 for c2 in others if (g2 := generated.load("zh", c2.id)) and g2.get("dishes_zh")]
    if others:
        links = " · ".join(
            f'<a href="{render.esc(render.rel(path, f"{lang}/guide/{c2.id}.html"))}">{render.esc(c2.name(lang))}</a>'
            for c2 in others
        )
        more = {"ru": "Гиды по другим городам", "en": "Guides to other cities", "zh": "其他城市美食指南"}[lang]
        blocks.append(f'<p class="note">{render.esc(more)}: {links}</p>')
    if gen.get("faq"):
        faq_h = {"ru": "Частые вопросы", "en": "FAQ", "zh": "常见问题"}[lang]
        blocks.append(f"<h2>{render.esc(faq_h)}</h2>{render.faq_block(gen['faq'])}")
    cta = f'<a class="btn" href="{render.esc(render.bot_url(cfg, f"site_guide_{lang}_{city.id}"))}"><span>{render.esc(g["open_bot"])}</span>{render._ICONS["arrow"]}</a>'  # noqa: SLF001
    back = f'<a class="back-link" href="{render.esc(render.rel(path, index_path))}">← {render.esc(g["back"])}</a>'
    city_bar = (
        f'<div class="guide-finder-bar">'
        f'<button type="button" class="btn btn-secondary city-find" data-city="{render.esc(city.id)}">'
        f"{render.esc(city_btn_label)}</button></div>"
    )
    policy_date = json.loads((SITE_DIR / "config.json").read_text(encoding="utf-8")).get("policy_date", "")
    article_attrs = (
        f'data-city="{render.esc(city.id)}" '
        f'data-city-lat="{city.center_lat}" '
        f'data-city-lon="{city.center_lon}" '
        f'data-endpoint="{render.esc(cfg.web_endpoint)}" '
        f'data-bot="{render.esc(cfg.bot_username)}" '
        f'data-privacy-url="{render.esc(render.rel(path, f"{lang}/privacy.html"))}" '
        f'data-consent-url="{render.esc(render.rel(path, f"{lang}/consent.html"))}" '
        f'data-consent-version="{render.esc(policy_date)}"'
    )
    body = (
        f'<main class="wrap"><article {article_attrs}><h1>{render.esc(h1)}</h1>{city_bar}'
        + "".join(blocks)
        + f'<div class="article-actions">{cta}{back}</div></article></main>'
        + f'<script src="{render.esc(finder_js)}" defer></script>'
    )
    schemas = [
        render.schema_breadcrumbs(cfg, lang, name, path),
        render.schema_itemlist(cfg, h1, titles, dish_urls),
        render.schema_article(cfg, lang, h1, meta_description, path, date_modified=date_modified),
    ]
    if gen.get("faq"):
        schemas.append(
            {
                "@context": "https://schema.org",
                "@type": "FAQPage",
                "mainEntity": [
                    {"@type": "Question", "name": i["q"], "acceptedAnswer": {"@type": "Answer", "text": i["a"]}}
                    for i in gen["faq"]
                ],
            }
        )
    head_extra = f'<link rel="stylesheet" href="{render.esc(finder_css)}">' + render.jsonld(*schemas)
    return render.chrome(
        cfg,
        lang,
        path,
        meta_title,
        meta_description,
        body,
        head_extra=head_extra,
        page_langs=page_langs,
    )


_DISH_LABELS: dict[str, dict[str, str]] = {
    "ru": {
        "origin": "Происхождение и региональные особенности",
        "ingredients": "Состав и подача",
        "how_to_eat": "Как правильно есть",
        "order": "Как заказать и найти на вывесках",
        "signage": "Что искать в меню и на вывесках",
        "comparison": "Чем отличается от похожих блюд",
        "faq": "Частые вопросы",
        "sources": "Проверенные источники",
        "updated": "Актуальность данных",
        "related_city": "Другие блюда этого города",
        "related_other": "Другие региональные блюда",
        "back_city": "Все блюда: {city}",
        "find_dish": "🔎 Найти это блюдо рядом",
        "city_map": "🗺 Карта города",
        "badge_city_origin": "Историческая родина: {city}",
        "badge_city_specialty": "Визитная карточка: {city}",
        "badge_default": "Местное блюдо: {city}",
    },
    "en": {
        "origin": "Regional origin and significance",
        "ingredients": "Ingredients and how it is served",
        "how_to_eat": "How to eat it like a local",
        "order": "How to order and spot it on menus",
        "signage": "Words to look for on menus and signs",
        "comparison": "How it differs from similar dishes",
        "faq": "Frequently asked questions",
        "sources": "Verified sources",
        "updated": "Last updated",
        "related_city": "More dishes in this city",
        "related_other": "More regional dishes",
        "back_city": "Full {city} food guide",
        "find_dish": "🔎 Find this dish nearby",
        "city_map": "🗺 City map",
        "badge_city_origin": "City of origin: {city}",
        "badge_city_specialty": "Signature dish of {city}",
        "badge_default": "Local dish of {city}",
    },
    "zh": {
        "origin": "起源与地方特色",
        "ingredients": "食材与搭配",
        "how_to_eat": "地道吃法",
        "order": "点菜短语与招牌识别",
        "signage": "菜单和招牌常见写法",
        "comparison": "与相似菜品的区别",
        "faq": "常见问题",
        "sources": "核实来源",
        "updated": "数据更新日期",
        "related_city": "同城其他特色菜",
        "related_other": "更多地区特色美食",
        "back_city": "返回{city}美食指南",
        "find_dish": "🔎 附近查找这道菜",
        "city_map": "🗺 城市地图",
        "badge_city_origin": "发源地：{city}",
        "badge_city_specialty": "{city}招牌特色菜",
        "badge_default": "{city}当地美食",
    },
}


def _dish_signage_tokens(d: dict[str, Any]) -> list[str]:
    """Локальное название, латиница и токены вывесок без дублей (для поиска в меню и на улице)."""
    seen: list[str] = []
    for raw in (
        d.get("title_local"),
        d.get("title_ascii"),
        *(d.get("venue_tokens") or ()),
        *(d.get("search_tokens") or ()),
    ):
        tok = str(raw or "").strip()
        if not tok or any(tok.casefold() == x.casefold() for x in seen):
            continue
        seen.append(tok)
        if len(seen) >= 6:
            break
    return seen


def dish_page(
    cfg: Config,
    lang: str,
    city: Any,
    d: dict[str, Any],
    gen: dict[str, Any],
    *,
    page_langs: tuple[str, ...] | None = None,
    date_modified: str | None = None,
    other_dishes: list[tuple[str, str, str]] | None = None,
) -> str:
    """Самостоятельная страница блюда (/{lang}/dish/{dish_id}.html) с Web Finder и JSON-LD."""
    c = cfg.content(lang)
    g = c["guides"]
    lbl = _DISH_LABELS[lang]
    city_name = city.name(lang)
    did = d["id"]
    path = f"{lang}/dish/{did}.html"
    city_path = f"{lang}/guide/{city.id}.html"
    guides_index_path = f"{lang}/guide/index.html"

    dish_name = str(gen["dish_name"]).strip()
    h1 = str(gen["h1"]).strip()
    title_limit = 40 if lang == "zh" else 65
    meta_title = str(gen["meta_title"]).strip()[:title_limit]
    meta_description = str(gen["meta_description"]).strip()[:160]

    loc_type = str(d.get("locality_type") or "city_specialty")
    badge_key = f"badge_{loc_type}" if f"badge_{loc_type}" in lbl else "badge_default"
    badge_html = f'<p class="dish-badge">{render.esc(lbl[badge_key].format(city=city_name))}</p>'

    breadcrumbs = (
        f'<nav class="breadcrumbs" aria-label="Breadcrumb">'
        f'<a href="{render.esc(render.home_rel(path, lang))}">{render.esc(cfg.brand)}</a> · '
        f'<a href="{render.esc(render.rel(path, guides_index_path))}">{render.esc(g["title"])}</a> · '
        f'<a href="{render.esc(render.rel(path, city_path))}">{render.esc(city_name)}</a> · '
        f"<span>{render.esc(dish_name)}</span></nav>"
    )

    action_bar = (
        f'<div class="dish-actions">'
        f'<button type="button" class="btn dish-find" '
        f'data-city="{render.esc(city.id)}" data-dish="{render.esc(did)}" '
        f'data-dish-title="{render.esc(dish_name)}">{render.esc(lbl["find_dish"])}</button>'
        f'<button type="button" class="btn btn-secondary city-find" data-city="{render.esc(city.id)}">'
        f"{render.esc(lbl['city_map'])}</button></div>"
    )

    img = d.get("image") or {}
    photo = ""
    if img.get("url"):
        credit = f"{img.get('author') or 'Wikimedia Commons'} · {img.get('license') or 'CC'}"
        if img.get("source_url"):
            cap = f'<a href="{render.esc(img["source_url"])}" rel="nofollow noopener">{render.esc(credit)}</a>'
        else:
            cap = render.esc(credit)
        photo = (
            f'<figure class="dish-photo">'
            f'<img src="{render.esc(img["url"])}" alt="{render.esc(dish_name)}" loading="lazy" decoding="async">'
            f"<figcaption>{cap}</figcaption></figure>"
        )

    ord_html = _dish_order_html(city.country_code, d, g)
    signage_tokens = _dish_signage_tokens(d)
    signage_html = (
        f'<p class="dish-aka"><strong>{render.esc(lbl["signage"])}:</strong> '
        f"{render.esc(', '.join(signage_tokens))}</p>"
        if signage_tokens
        else ""
    )

    srcs = "".join(
        f'<li><a href="{render.esc(u)}" rel="nofollow noopener">{render.esc(u)}</a></li>' for u in d.get("sources", [])
    )
    updated_html = (
        f'<p class="note">{render.esc(lbl["updated"])}: {render.esc(date_modified)}</p>' if date_modified else ""
    )

    related_html = ""
    if other_dishes:
        same_city = [(od_id, od_name) for od_id, od_cid, od_name in other_dishes if od_cid == city.id and od_id != did]
        other_cities = [(od_id, od_name) for od_id, od_cid, od_name in other_dishes if od_cid != city.id]
        parts: list[str] = []
        if same_city:
            links = " · ".join(
                f'<a href="{render.esc(render.rel(path, f"{lang}/dish/{od_id}.html"))}">{render.esc(od_name)}</a>'
                for od_id, od_name in same_city
            )
            parts.append(f'<p class="note"><strong>{render.esc(lbl["related_city"])}:</strong> {links}</p>')
        if other_cities:
            links = " · ".join(
                f'<a href="{render.esc(render.rel(path, f"{lang}/dish/{od_id}.html"))}">{render.esc(od_name)}</a>'
                for od_id, od_name in other_cities[:8]
            )
            parts.append(f'<p class="note"><strong>{render.esc(lbl["related_other"])}:</strong> {links}</p>')
        related_html = "".join(parts)

    faq_html = f"<h2>{render.esc(lbl['faq'])}</h2>{render.faq_block(gen['faq'])}" if gen.get("faq") else ""
    cta = f'<a class="btn" href="{render.esc(render.bot_url(cfg, f"site_dish_{lang}_{city.id}"))}"><span>{render.esc(g["open_bot"])}</span>{render._ICONS["arrow"]}</a>'  # noqa: SLF001
    back = f'<a class="back-link" href="{render.esc(render.rel(path, city_path))}">← {render.esc(lbl["back_city"].format(city=city_name))}</a>'

    finder_css = render.rel(path, "static/finder.css")
    finder_js = render.rel(path, "static/finder.js")
    policy_date = json.loads((SITE_DIR / "config.json").read_text(encoding="utf-8")).get("policy_date", "")
    article_attrs = (
        f'data-city="{render.esc(city.id)}" '
        f'data-city-lat="{city.center_lat}" '
        f'data-city-lon="{city.center_lon}" '
        f'data-endpoint="{render.esc(cfg.web_endpoint)}" '
        f'data-bot="{render.esc(cfg.bot_username)}" '
        f'data-privacy-url="{render.esc(render.rel(path, f"{lang}/privacy.html"))}" '
        f'data-consent-url="{render.esc(render.rel(path, f"{lang}/consent.html"))}" '
        f'data-consent-version="{render.esc(policy_date)}"'
    )
    body = (
        f'<main class="wrap"><article {article_attrs}>'
        f"{breadcrumbs}{badge_html}"
        f"<h1>{render.esc(h1)}</h1>"
        f'<p class="lede">{render.esc(gen["summary"])}</p>'
        f"{action_bar}{photo}"
        f"<h2>{render.esc(lbl['origin'])}</h2><p>{render.esc(gen['origin'])}</p>"
        f"<h2>{render.esc(lbl['ingredients'])}</h2><p>{render.esc(gen['ingredients'])}</p>"
        f"<h2>{render.esc(lbl['how_to_eat'])}</h2><p>{render.esc(gen['how_to_eat'])}</p>"
        f"<h2>{render.esc(lbl['order'])}</h2>{ord_html}{signage_html}"
        f"<h2>{render.esc(lbl['comparison'])}</h2><p>{render.esc(gen['comparison'])}</p>"
        f"{faq_html}"
        f'<h2>{render.esc(lbl["sources"])}</h2><ul class="sources">{srcs}</ul>{updated_html}'
        f"{related_html}"
        f'<div class="article-actions">{cta}{back}</div>'
        f"</article></main>"
        f'<script src="{render.esc(finder_js)}" defer></script>'
    )

    schemas: list[dict[str, Any]] = [
        render.schema_dish_breadcrumbs(cfg, lang, city_name, city_path, dish_name, path),
        render.schema_article(cfg, lang, h1, meta_description, path, date_modified=date_modified),
    ]
    if gen.get("faq"):
        schemas.append(
            {
                "@context": "https://schema.org",
                "@type": "FAQPage",
                "mainEntity": [
                    {"@type": "Question", "name": i["q"], "acceptedAnswer": {"@type": "Answer", "text": i["a"]}}
                    for i in gen["faq"]
                ],
            }
        )
    head_extra = f'<link rel="stylesheet" href="{render.esc(finder_css)}">' + render.jsonld(*schemas)
    return render.chrome(
        cfg,
        lang,
        path,
        meta_title,
        meta_description,
        body,
        head_extra=head_extra,
        page_langs=page_langs,
    )


def _featured_pairs(cfg: Config) -> list[tuple[Any, dict[str, Any]]]:
    """(город, блюдо) витрины специалитетов — те же правило и порядок, что в
    scripts/build_site.py::Site.featured_dishes: id из site/config.json → featured_dishes,
    фолбэк — первые блюда городов по порядку словаря."""
    ids = json.loads((SITE_DIR / "config.json").read_text(encoding="utf-8")).get("featured_dishes") or []
    pairs: list[tuple[Any, dict[str, Any]]] = []
    if ids:
        for did in ids:
            for city in cfg.cities:
                dish = next((d for d in city.dishes if d.get("id") == did), None)
                if dish:
                    pairs.append((city, dish))
                    break
    if not pairs:  # список не задан или устарел
        for city in cfg.cities:
            if city.dishes and len(pairs) < 6:
                pairs.append((city, city.dishes[0]))
    return pairs[:6]


def _featured_target(lang: str, city: Any, dish: dict[str, Any]) -> str:
    """Целевой путь карточки витрины: отдельная страница блюда, если она сгенерирована, иначе якорь в гайде."""
    if generated.load_dish(lang, dish["id"]) is not None:
        return f"{lang}/dish/{dish['id']}.html"
    return f"{lang}/guide/{city.id}.html#{dish['id'].replace('_', '-')}"


def _featured_dishes(cfg: Config, lang: str) -> list[tuple[str, str]]:
    """Витрина специалитетов лендинга: [(название блюда, абсолютный URL)] для ItemList в JSON-LD."""
    out: list[tuple[str, str]] = []
    for city, dish in _featured_pairs(cfg):
        gen = generated.load(lang, city.id) or {}
        if lang == "zh" and not gen.get("dishes_zh", {}).get(dish["id"]):
            continue
        title, _, _ = _dish_texts(dish, lang, gen)
        out.append((title, cfg.url(_featured_target(lang, city, dish))))
    return out[:6]


def _short_card_title(title: str) -> str:
    """Короткий заголовок для карточки витрины на лендинге (без пояснения в скобках)."""
    return re.sub(r"\s*\([^)]*\)\s*$", "", title).strip()


def _featured_cards(cfg: Config, lang: str, c: dict[str, Any], out_rel: str) -> str:
    """HTML витрины специалитетов для лендинга — тот же набор блюд и ссылок, что в ItemList."""
    cards = []
    for city, d in _featured_pairs(cfg):
        gen = generated.load(lang, city.id) or {}
        if lang == "zh" and not gen.get("dishes_zh", {}).get(d["id"]):
            continue  # без вычитанного zh-текста на zh-лендинг не ставим
        title, _, _ = _dish_texts(d, lang, gen)
        short_title = _short_card_title(title)
        href = render.rel(out_rel, _featured_target(lang, city, d))
        img = d.get("image") or {}
        photo = ""
        local_img = SITE_DIR / "static" / "featured" / f"{d['id']}.jpg"
        img_src = render.rel(out_rel, f"static/featured/{d['id']}.jpg") if local_img.is_file() else img.get("url", "")
        if img_src:
            credit = f"{img.get('author') or 'Wikimedia Commons'} · {img.get('license') or 'CC'}"
            if img.get("source_url"):
                cap = f'<a href="{render.esc(img["source_url"])}" rel="nofollow noopener">{render.esc(credit)}</a>'
            else:
                cap = render.esc(credit)
            photo = (
                f'<figure class="card-photo">'
                f'<img src="{render.esc(img_src)}" alt="{render.esc(short_title)}" loading="lazy" decoding="async">'
                f"<figcaption>{cap}</figcaption></figure>"
            )
        country = c["dishes"].get(f"country_{city.country_code.lower()}", city.country_code)
        cards.append(
            f'<div class="dish-card">{photo}'
            f'<div class="card-body"><h3><a href="{render.esc(href)}">{render.esc(short_title)}</a></h3>'
            f'<p class="card-city">{render.esc(city.name(lang))} · {render.esc(country)}</p></div></div>'
        )
    if not cards:
        return ""
    return (
        f'<section id="dishes"><h2>{render.esc(c["dishes"]["title"])}</h2>'
        f'<p class="lede">{render.esc(c["dishes"]["lead"])}</p>'
        f'<div class="dish-grid">{"".join(cards)}</div></section>'
    )


def _build_landing(
    cfg: Config,
    site: Path,
    lang: str,
    *,
    out_rel: str | None = None,
    canonical: str | None = None,
) -> bool:
    """Единый рендер лендинга для /, /en/index.html, /ru/index.html и /zh/index.html."""
    if lang not in cfg.langs or not (SITE_DIR / "content" / f"{lang}.json").is_file():
        return False
    out_rel = out_rel or f"{lang}/index.html"
    canonical = canonical or render.home_url(cfg, lang)
    c = cfg.content(lang)
    bot = cfg.bot_username
    cta = render.bot_url(cfg, f"site_{lang}")
    steps = "".join(
        f'<li class="step"><h3>{render.esc(s["title"])}</h3><p>{render.esc(s["text"])}</p></li>'
        for s in c["how"]["steps"]
    )
    if lang == "zh":
        ready_cities = [city for city in cfg.cities if (g2 := generated.load("zh", city.id)) and g2.get("dishes_zh")]
    else:
        ready_cities = list(cfg.cities)
    guides_index_rel = render.rel(out_rel, f"{lang}/guide/index.html")
    pain_parts = []
    for i in c["pains"]["items"]:
        if i.get("id") == "guides" and not ready_cities:
            continue
        extra_link = ""
        if i.get("id") == "guides" and ready_cities:
            extra_link = (
                f'<br><a class="pain-link" href="{render.esc(guides_index_rel)}">'
                f"{render.esc(c['guides']['pain_link'])} ({len(ready_cities)}) →</a>"
            )
        pain_parts.append(
            f'<div class="pain-item"><p class="pain">{render.esc(i["pain"])}</p>'
            f"<p>{render.esc(i['fix'].replace('{bot}', bot))}{extra_link}</p></div>"
        )
    pains = "".join(pain_parts)
    guides_sec = ""
    if ready_cities:
        by_id = {city.id: city for city in ready_cities}
        featured = [by_id[cid] for cid in ("hanoi", "ho_chi_minh", "bangkok", "phuket") if cid in by_id]
        if not featured:
            featured = ready_cities[:4]
        pills = "".join(
            f'<a class="btn btn-secondary" href="{render.esc(render.rel(out_rel, f"{lang}/guide/{city.id}.html"))}">'
            f"{render.esc(city.name(lang))}</a>"
            for city in featured
        )
        pills += (
            f'<a class="btn btn-secondary" href="{render.esc(guides_index_rel)}">'
            f"{render.esc(c['guides']['all_link'])} ({len(ready_cities)}) →</a>"
        )
        guides_sec = (
            f'<section id="guides"><h2>{render.esc(c["guides"]["popular_title"])}</h2>'
            f'<p class="lede">{render.esc(c["guides"]["popular_lead"])}</p>'
            f'<div class="guide-links">{pills}</div></section>'
        )
    p = c["pricing"]
    money_enabled = json.loads((SITE_DIR / "config.json").read_text(encoding="utf-8")).get("money_enabled")
    pricing = (
        f'<div class="tier"><h3>{render.esc(p["free_title"])}</h3><p>{render.esc(p["free_text"])}</p></div>'
        if not money_enabled
        else ""
    ) + f'<div class="tier"><h3>{render.esc(p["paid_title"])}</h3><p>{render.esc(p["paid_text"])}</p></div>'
    faq = "".join(
        f"<details><summary><span>{render.esc(i['q'])}</span>{render._ICONS['plus']}</summary>"
        f"<p>{render.esc(i['a'].replace('{bot}', bot))}</p></details>"
        for i in c["faq"]["items"]
    )
    comm = ""
    for key, url_key in (("channel", "channel_url"), ("chat", "chat_url"), ("support", "support_url")):
        url = getattr(cfg, url_key, "")
        if url:
            comm += f'<a class="btn btn-secondary" href="{render.esc(url)}">{render.esc(c["community"][key])}</a>'
    community = (
        f'<section id="community"><h2>{render.esc(c["community"]["title"])}</h2><div class="comm-links">{comm}</div></section>'
        if comm
        else ""
    )
    dishes_sec = _featured_cards(cfg, lang, c, out_rel)
    cta2 = (
        f'<a class="btn btn-secondary" href="#dishes">{render.esc(c["hero"]["cta_secondary"])}</a>'
        if dishes_sec
        else ""
    )
    body = f"""<main class="wrap">
<section class="hero"><h1>{render.esc(c["hero"]["h1"])}</h1><p class="lead">{render.esc(c["hero"]["lead"])}</p>
<div class="cta-row"><a class="btn" href="{render.esc(cta)}"><span>{render.esc(c["hero"]["cta"])}</span>{render._ICONS["arrow"]}</a>{cta2}</div><p class="note">{render.esc(c["hero"]["cta_note"])}</p></section>
{dishes_sec}
<section id="pains"><h2>{render.esc(c["pains"]["title"])}</h2><p class="lede">{render.esc(c["pains"]["lead"])}</p><div class="pain-list">{pains}</div></section>
{guides_sec}
<section id="how"><h2>{render.esc(c["how"]["title"])}</h2><ol class="steps">{steps}</ol></section>
<section id="pricing"><h2>{render.esc(p["title"])}</h2><div class="tier-grid">{pricing}</div></section>
<section id="faq"><h2>{render.esc(c["faq"]["title"])}</h2><div class="faq-list">{faq}</div></section>
{community}
</main>"""
    schemas = [
        render.schema_software(cfg, lang),
        render.schema_faqpage(lang),
        render.schema_website(cfg),
    ]
    featured_items = _featured_dishes(cfg, lang)
    if featured_items:
        schemas.append(
            render.schema_itemlist(
                cfg, c["dishes"]["title"], [t for t, _ in featured_items], [u for _, u in featured_items]
            )
        )
    page = render.chrome(
        cfg,
        lang,
        out_rel,
        c["meta"]["title"],
        c["meta"]["description"],
        body,
        head_extra=render.jsonld(*schemas),
        canonical=canonical,
    )
    target = site / out_rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(page, encoding="utf-8")
    return True


def _build_zh_legal(cfg: Config, site: Path) -> int:
    """zh terms/privacy — секции из zh.json; terms_text подставляем из локали бота (zh есть)."""
    lang = "zh"
    if lang not in cfg.langs:
        return 0
    made = 0
    c = cfg.content(lang)
    terms_text = ""
    loc = Path("bot/locales/zh.json")
    if loc.is_file():
        try:
            terms_text = json.loads(loc.read_text(encoding="utf-8")).get("terms_text", "")
        except ValueError:
            terms_text = ""
    for kind in ("terms", "privacy", "consent"):
        parts = [f"<h1>{render.esc(c[kind]['title'])}</h1>"]
        if kind in ("privacy", "consent"):
            cfg_json = json.loads((SITE_DIR / "config.json").read_text(encoding="utf-8"))
            parts.append(
                f'<p class="note">{render.esc(c[kind]["updated"].format(date=cfg_json.get("policy_date", "")))}. '
                f"{render.esc(c[kind]['note'])}</p>"
            )
        for sec in c[kind]["sections"]:
            parts.append(f"<h2>{render.esc(sec['h'])}</h2>")
            for para in sec["p"]:
                # заменяем плейсхолдер ВНЕ f-строки: '{{terms_text}}' внутри f-выражения не разворачивается
                text = para.replace("{terms_text}", terms_text)
                parts.append(f"<p>{render.esc(text)}</p>")
        body = '<main class="wrap"><article>' + "".join(parts) + "</article></main>"
        meta_desc = (
            f"{c[kind]['title']} — NearbyNinja. "
            + {
                "terms": {
                    "ru": "Правила использования бота и покупки внутри Telegram.",
                    "en": "Rules for using the bot and purchases inside Telegram.",
                    "zh": "使用机器人和在 Telegram 内购买的规则。",
                }[lang],
                "privacy": {
                    "ru": "Какие данные обрабатывают сайт и бот, кто их получает и как их удалить.",
                    "en": "What data the website and bot process, who receives it and how to delete it.",
                    "zh": "网站与机器人处理哪些数据、谁会收到、以及如何删除。",
                }[lang],
                "consent": {
                    "ru": "Отдельное согласие на обработку геолокации в Web Finder.",
                    "en": "Separate consent for geolocation processing in Web Finder.",
                    "zh": "网页搜索位置数据单独授权说明：处理目的、数据范围、接收方、保存期限及撤回方式。",
                }[lang],
            }[kind]
        )[:160]
        schema = {
            "@context": "https://schema.org",
            "@type": "WebPage",
            "name": c[kind]["title"],
            "inLanguage": lang,
            "isPartOf": {"@type": "WebSite", "name": cfg.brand, "url": cfg.base + "/"},
        }
        page = render.chrome(
            cfg, lang, f"{lang}/{kind}.html", c[kind]["title"], meta_desc, body, head_extra=render.jsonld(schema)
        )
        (site / lang / f"{kind}.html").write_text(page, encoding="utf-8")
        made += 1
    return made


def _guide_index(
    cfg: Config,
    site: Path,
    lang: str,
    lang_dishes: list[tuple[str, str, str]] | None = None,
) -> None:
    """Индекс гайдов (все языки — движок перегенерирует его ради консистентного хедера и schema)."""
    c = cfg.content(lang)
    g = c["guides"]
    path = f"{lang}/guide/index.html"
    rows = ""
    titles: list[str] = []
    city_urls: list[str] = []
    for city in cfg.cities:
        gen = generated.load(lang, city.id)
        if lang == "zh" and not gen:
            continue  # в zh нет карточек — город не показываем, страница не создаётся
        city_rel = f"{lang}/guide/{city.id}.html"
        rows += (
            f'<a class="city-row" href="{render.esc(render.rel(path, city_rel))}">'
            f'<span class="city-name">{render.esc(city.name(lang))}</span>'
            f'<span class="city-meta"><span>{len(city.dishes)}</span>{render._ICONS["chev"]}</span></a>'
        )
        titles.append(city.name(lang))
        city_urls.append(cfg.url(city_rel))
    if not rows:
        return
    # хаб-текст: иероглифам счётчик городов/блюд не помеха, а странице — объём и контекст
    n_dishes = sum(len(c.dishes) for c in cfg.cities)
    hub = {
        "ru": (
            f"{len(titles)} городов, {n_dishes} проверенных блюд: что попробовать, как едят местные и где искать рядом с собой. "
            "Каждая карточка — описание, подсказка по подаче и проверенные источники; кнопка под списком найдёт блюдо рядом с вами."
        ),
        "en": (
            f"{len(titles)} cities, {n_dishes} verified dishes: what to try, how locals eat it and where to find it nearby. "
            "Every card pairs a description with a serving tip and checked sources; the button under the list finds the dish near you."
        ),
        "zh": (
            f"{len(titles)}个城市、{n_dishes}道核实过的美食：吃什么、当地人怎么吃、以及如何在附近找到供应的店。"
            "每张卡片都带描述、吃法提示和核实过的来源。"
        ),
    }[lang]
    dishes_sec = ""
    if lang_dishes:
        dish_h = {
            "ru": "Подробные гиды по блюдам",
            "en": "Individual dish guides",
            "zh": "单品美食详解",
        }[lang]
        pills = "".join(
            f'<a class="btn btn-secondary" href="{render.esc(render.rel(path, f"{lang}/dish/{did}.html"))}">'
            f"{render.esc(dname)}</a>"
            for did, _cid, dname in lang_dishes
        )
        dishes_sec = f'<h2>{render.esc(dish_h)}</h2><div class="guide-links">{pills}</div>'
    body = (
        f'<main class="wrap"><article><h1>{render.esc(g["title"])}</h1>'
        f'<p class="lede">{render.esc(g["lead"])}</p>'
        f'<p>{render.esc(hub)}</p><div class="city-list">{rows}</div>{dishes_sec}</article></main>'
    )
    meta_description = f"{g['lead']} {hub}"[:160]
    schema = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": g["title"],
        "inLanguage": lang,
        "mainEntity": {
            "@type": "ItemList",
            "itemListElement": [
                {"@type": "ListItem", "position": i + 1, "name": t, "url": city_urls[i]} for i, t in enumerate(titles)
            ],
        },
    }
    page = render.chrome(cfg, lang, path, g["title"], meta_description, body, head_extra=render.jsonld(schema))
    (site / path).parent.mkdir(parents=True, exist_ok=True)
    (site / path).write_text(page, encoding="utf-8")


def _sitemap(cfg: Config, site: Path, today: str) -> str:
    """Пересборка sitemap.xml: включаем корень / вместо en/index.html, исключаем 404/app и юр. страницы."""
    urls = []
    for page in sorted(site.rglob("*.html")):
        rel_p = page.relative_to(site).as_posix()
        if (
            rel_p.startswith("app/")
            or rel_p == "404.html"
            or rel_p == "en/index.html"
            or rel_p.endswith(("terms.html", "privacy.html", "consent.html"))
        ):
            continue
        mod = lastmod_for(_lastmod_source(cfg, rel_p), today)
        loc = cfg.url("") if rel_p == "index.html" else cfg.url(rel_p)
        urls.append(f"<url><loc>{loc}</loc><lastmod>{mod}</lastmod></url>")
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(urls)
        + "</urlset>\n"
    )
    (site / "sitemap.xml").write_text(xml, encoding="utf-8")
    return xml


def _write_404(cfg: Config, site: Path) -> None:
    """404 со ссылками на все языковые главные (корень / — EN)."""
    default = "en" if "en" in cfg.langs else cfg.langs[0]
    names = {"ru": "Русский", "en": "English", "zh": "中文"}
    langs_links = " · ".join(
        f'<a href="{render.esc(render.home_url(cfg, code))}">{names.get(code, code)}</a>' for code in cfg.langs
    )
    not_found = f"""<!doctype html>
<html lang="{default}"><head><meta charset="utf-8"><title>404</title><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body><p>404 · {langs_links}</p></body></html>
"""
    (site / "404.html").write_text(not_found, encoding="utf-8")


def _inject_engines(cfg: Config, site: Path, meta: engines.EngineMeta) -> int:
    """Яндекс/Baidu-теги на все страницы сборки. Верификация — в head (Вебмастер проверяет
    введённый URL, поэтому корневой редирект тоже несёт тег), meta keywords — только zh-страницы.
    Метрика намеренно не вставляется (см. docs/PRIVACY.md). Идемпотентно: маркер — имя мета-тега."""
    head_rows = engines.head_tags(meta)
    injected = 0
    for page in sorted(site.rglob("*.html")):
        rel_p = page.relative_to(site).as_posix()
        text = page.read_text(encoding="utf-8")
        new = text
        add_head = "".join(tag for marker, tag in head_rows if f'name="{marker}"' not in new)
        if rel_p.startswith("zh/") and 'name="keywords"' not in new:
            kw = engines.meta_keywords(cfg, "zh", rel_p)
            if kw:
                add_head += f'<meta name="keywords" content="{render.esc(kw)}">'
        if add_head and "</head>" in new:
            new = new.replace("</head>", add_head + "</head>", 1)
        if new != text:
            page.write_text(new, encoding="utf-8")
            injected += 1
    return injected


def _update_llms_txt(cfg: Config, site: Path, built: list[tuple[Any, dict[str, Any], tuple[str, ...]]]) -> None:
    """Идемпотентно добавляет секцию ## Dish Guides в llms.txt, если собраны страницы блюд."""
    if not built:
        return
    p = site / "llms.txt"
    if not p.is_file():
        return
    base = p.read_text(encoding="utf-8")
    marker = "\n## Dish Guides\n"
    if marker in base:
        base = base.split(marker, 1)[0]
    lines = [base.rstrip("\n"), "", "## Dish Guides"]
    for city, dish, langs in built:
        did = dish["id"]
        title_en = str(dish.get("title_en") or dish.get("title_local") or did)
        urls = " · ".join(f"{cfg.url(f'{lg}/dish/{did}.html')}" for lg in langs)
        lines.append(f"- {title_en} ({city.name_en}, `{did}`): {urls}")
    lines.append("")
    p.write_text("\n".join(lines), encoding="utf-8")


def run(cfg: Config, site: Path, *, today: str | None = None) -> dict[str, int]:
    """Вся пост-обработка; возвращает счётчики для лога/CI."""
    today = today or date.today().isoformat()
    stats: dict[str, int] = {}
    stats["patched_head"] = _patch_built_pages(cfg, site)
    landings = 0
    if "en" in cfg.langs:
        if _build_landing(cfg, site, "en", out_rel="index.html", canonical=cfg.url("")):
            landings += 1
        if _build_landing(cfg, site, "en", out_rel="en/index.html", canonical=cfg.url("")):
            landings += 1
    for lang in cfg.langs:
        if lang == "en":
            continue
        if _build_landing(cfg, site, lang, out_rel=f"{lang}/index.html", canonical=cfg.url(f"{lang}/index.html")):
            landings += 1
    stats["landings"] = landings
    stats["zh_legal"] = _build_zh_legal(cfg, site)
    guides_made = 0
    # в каких языках существует страница города: ru/en строит базовая сборка у всех городов,
    # zh — только при кэше переводов блюд; hreflang/переключатель ссылаются лишь на существующее
    zh_ready = {c.id for c in cfg.cities if (g := generated.load("zh", c.id)) and g.get("dishes_zh")}
    # гайды ru/en с AI-кэшем → полная замена; zh-гайды только из кэша с dishes_zh
    for lang in cfg.langs:
        for city in cfg.cities:
            gen = generated.load(lang, city.id)
            if not gen or (lang == "zh" and not gen.get("dishes_zh")):
                continue
            page_langs = tuple(lg for lg in cfg.langs if lg != "zh" or city.id in zh_ready)
            rel_guide = f"{lang}/guide/{city.id}.html"
            mod = lastmod_for(_lastmod_source(cfg, rel_guide), today)
            page = guide_page(cfg, lang, city, gen, page_langs, date_modified=mod)
            (site / rel_guide).parent.mkdir(parents=True, exist_ok=True)
            (site / rel_guide).write_text(page, encoding="utf-8")
            guides_made += 1
    stats["guides"] = guides_made

    # самостоятельные страницы блюд (site/generated/dishes/<lang>/<dish_id>.json)
    dish_caches: dict[tuple[str, str], dict[str, Any]] = {}
    dish_langs_map: dict[str, list[str]] = {}
    dish_meta: list[tuple[Any, dict[str, Any]]] = []
    for city in cfg.cities:
        for d in city.dishes:
            did = d["id"]
            found_langs: list[str] = []
            for lang in cfg.langs:
                gd = generated.load_dish(lang, did)
                if gd and gd.get("city_id") == city.id:
                    dish_caches[(lang, did)] = gd
                    found_langs.append(lang)
            if found_langs:
                dish_langs_map[did] = found_langs
                dish_meta.append((city, d))
    dishes_made = 0
    dishes_by_lang: dict[str, list[tuple[str, str, str]]] = {}
    for lang in cfg.langs:
        lang_dishes = [
            (d["id"], city.id, str(dish_caches[(lang, d["id"])]["dish_name"]))
            for city, d in dish_meta
            if (lang, d["id"]) in dish_caches
        ]
        dishes_by_lang[lang] = lang_dishes
        for city, d in dish_meta:
            did = d["id"]
            gd = dish_caches.get((lang, did))
            if not gd:
                continue
            rel_dish = f"{lang}/dish/{did}.html"
            mod = lastmod_for(_lastmod_source(cfg, rel_dish), today)
            page = dish_page(
                cfg,
                lang,
                city,
                d,
                gd,
                page_langs=tuple(dish_langs_map[did]),
                date_modified=mod,
                other_dishes=lang_dishes,
            )
            (site / rel_dish).parent.mkdir(parents=True, exist_ok=True)
            (site / rel_dish).write_text(page, encoding="utf-8")
            dishes_made += 1
    stats["dishes"] = dishes_made
    _update_llms_txt(cfg, site, [(city, d, tuple(dish_langs_map[d["id"]])) for city, d in dish_meta])

    for lang in cfg.langs:
        _guide_index(cfg, site, lang, dishes_by_lang.get(lang))
    _write_404(cfg, site)
    xml = _sitemap(cfg, site, today)
    # поисковики вне Google: верификация/keywords — и push в Baidu, если настроен (Метрика отключена)
    meta = engines.load(cfg)
    stats["engine_pages"] = _inject_engines(cfg, site, meta)
    stats["baidu_push"] = 1 if engines.push_baidu(meta, cfg, site, xml) else 0
    # og-карточка для соцсетей: генерируется один раз скриптом scripts/seo_og.py
    if (SITE_DIR / "static" / "og.png").is_file():
        shutil.copy(SITE_DIR / "static" / "og.png", site / "static" / "og.png")
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", default="_site", help="директория сборки (как в build_site)")
    # без значения (--today в CI) — «сегодня»: и флаг, и дата работают, а не только дата
    parser.add_argument(
        "--today", nargs="?", const=True, default=None, help="дата для lastmod (ISO); без значения — сегодня"
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")
    site = Path(args.site)
    if not site.is_dir():
        return 1
    stats = run(load_config(), site, today=args.today if isinstance(args.today, str) else None)
    for key, val in sorted(stats.items()):
        print(f"{key}: {val}")
    print(f"enhance: готово → {site}/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
