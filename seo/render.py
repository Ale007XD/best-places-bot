"""Рендер страниц SEO-движка. Два механизма:

  • page()/chrome() — полный каркас страницы, совместимый с scripts/build_site.py (те же классы
    стилей: .top/.wrap/.brand/.lang/.faq-list/.dish/.sources/.btn), но с SEO-обвесом: hreflang
    на все языки + x-default, og:locale, twitter:card, JSON-LD. Используется для страниц, которые
    движок генерирует целиком (гайды с AI-контентом, zh-страницы).
  • patch_head() — точечная правка <head> уже собранных страниц (лендинг ru/en, terms/privacy):
    замена пары hreflang ru/en на полный набор, добавление og:image/og:locale/twitter:card
    и JSON-LD. Строковая хирургия безопасна: сборка детерминирована, не совпало — правки нет,
    сборка остаётся как была (а аудит покажет, что не хватает).
"""

import html
import json
import posixpath
from typing import Any

from seo.config import LANG_NAMES, OG_LOCALES, Config


def esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def rel(src: str, dst: str) -> str:
    """Относительная ссылка между страницами (сайт живёт под /<repo>/, абсолютные пути нельзя)."""
    start = posixpath.dirname(src) or "."
    return posixpath.relpath(dst, start)


def home_rel(src: str, lang: str) -> str:
    """Относительная ссылка на главную языка: EN живёт в корне (/), остальные — /{lang}/index.html."""
    if lang == "en":
        start = posixpath.dirname(src) or "."
        r = posixpath.relpath(".", start)
        return "./" if r == "." else f"{r}/"
    return rel(src, f"{lang}/index.html")


def home_url(cfg: Config, lang: str) -> str:
    """Абсолютный URL главной языка: EN — корень сайта /, остальные — /{lang}/index.html."""
    return cfg.url("") if lang == "en" else cfg.url(f"{lang}/index.html")


def bot_url(cfg: Config, tag: str) -> str:
    return f"https://t.me/{cfg.bot_username}?start={tag}"


def hreflang_links(cfg: Config, path: str, existing_langs: dict[str, str]) -> str:
    """Полный набор alternate: только языки, где страница реально существует, + x-default (en).

    Ссылаться hreflang на несуществующую страницу нельзя (404 в Search Console):
    город без zh-кэша получает набор ru/en, а не ru/en/zh. Порядок — cfg.langs,
    набор — ключи existing_langs."""
    rows = [
        f'<link rel="alternate" hreflang="{code}" href="{cfg.url(existing_langs[code])}">'
        for code in cfg.langs
        if code in existing_langs
    ]
    if "en" in existing_langs:
        rows.append(f'<link rel="alternate" hreflang="x-default" href="{cfg.url(existing_langs["en"])}">')
    return "".join(rows)


def og_block(
    cfg: Config,
    path: str,
    title: str,
    description: str,
    *,
    langs: tuple[str, ...] | None = None,
    lang: str | None = None,
    canonical: str | None = None,
) -> str:
    """OG + Twitter Card; og:locale плюс чередование на те языки, где страница существует."""
    langs = langs if langs is not None else cfg.langs
    page_lang = lang or path[:2]
    canonical_url = canonical or cfg.url(path)
    parts = [
        '<meta property="og:type" content="website">',
        f'<meta property="og:title" content="{esc(title)}">',
        f'<meta property="og:description" content="{esc(description)}">',
        f'<meta property="og:url" content="{canonical_url}">',
        f'<meta property="og:image" content="{cfg.url("static/og.png")}">',
        '<meta property="og:image:width" content="1200"><meta property="og:image:height" content="630">',
        f'<meta property="og:locale" content="{OG_LOCALES.get(page_lang, "en_US")}">',
    ]
    for code in langs:
        if code != page_lang:
            parts.append(f'<meta property="og:locale:alternate" content="{OG_LOCALES.get(code, "en_US")}">')
    parts.append('<meta name="twitter:card" content="summary_large_image">')
    parts.append(f'<meta name="twitter:title" content="{esc(title)}">')
    parts.append(f'<meta name="twitter:description" content="{esc(description)}">')
    parts.append(f'<meta name="twitter:image" content="{cfg.url("static/og.png")}">')
    return "".join(parts)


def jsonld(*objects: dict[str, Any]) -> str:
    body = "".join(
        f'<script type="application/ld+json">{json.dumps(o, ensure_ascii=False)}</script>'
        for o in objects
        if o
    )
    return body


def schema_website(cfg: Config) -> dict[str, Any]:
    return {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": cfg.brand,
        "url": cfg.base + "/",
        "inLanguage": list(cfg.langs),
    }


def schema_software(cfg: Config, lang: str) -> dict[str, Any]:
    """Лендинг — веб-гайды с браузерным поиском и Telegram-бот: SoftwareApplication (бесплатный)."""
    content = cfg.content(lang)
    return {
        "@context": "https://schema.org",
        "@type": "SoftwareApplication",
        "name": cfg.brand,
        "url": cfg.base + "/",
        "applicationCategory": "FoodApplication",
        "operatingSystem": ["Web", "Telegram"],
        "description": content["meta"]["description"],
        "inLanguage": lang,
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
    }


def schema_faqpage(lang: str) -> dict[str, Any]:
    items = cfg_content_faq(lang)
    if not items:
        return {}
    return {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": q,
                "acceptedAnswer": {"@type": "Answer", "text": a},
            }
            for q, a in items
        ],
    }


def cfg_content_faq(lang: str) -> list[tuple[str, str]]:
    """FAQ из контента сайта; кэш конфига не тянем — файл маленький, читаем при рендере."""
    from seo.config import SITE_DIR

    try:
        c = json.loads((SITE_DIR / "content" / f"{lang}.json").read_text(encoding="utf-8"))
        return [(i["q"], i["a"]) for i in c["faq"]["items"]]
    except (KeyError, ValueError, OSError):
        return []


def schema_article(
    cfg: Config,
    lang: str,
    title: str,
    description: str,
    path: str,
    *,
    date_modified: str | None = None,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "Article",
        "headline": title[:110],
        "description": description,
        "inLanguage": lang,
        "mainEntityOfPage": cfg.url(path),
        "publisher": {"@type": "Organization", "name": cfg.brand, "url": cfg.base + "/"},
    }
    if date_modified:
        data["dateModified"] = date_modified
    return data


def schema_itemlist(cfg: Config, name: str, dish_titles: list[str], urls: list[str] | None = None) -> dict[str, Any]:
    items = []
    for i, t in enumerate(dish_titles):
        entry: dict[str, Any] = {"@type": "ListItem", "position": i + 1, "name": t}
        if urls and i < len(urls) and urls[i]:
            entry["url"] = urls[i]
        items.append(entry)
    return {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": name,
        "itemListElement": items,
    }


def schema_breadcrumbs(cfg: Config, lang: str, city_name: str, path: str) -> dict[str, Any]:
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": cfg.brand, "item": home_url(cfg, lang)},
            {
                "@type": "ListItem",
                "position": 2,
                "name": cfg.content(lang)["guides"]["title"],
                "item": cfg.url(f"{lang}/guide/index.html"),
            },
            {"@type": "ListItem", "position": 3, "name": city_name, "item": cfg.url(path)},
        ],
    }


def schema_dish_breadcrumbs(
    cfg: Config,
    lang: str,
    city_name: str,
    city_path: str,
    dish_name: str,
    dish_path: str,
) -> dict[str, Any]:
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": cfg.brand, "item": home_url(cfg, lang)},
            {
                "@type": "ListItem",
                "position": 2,
                "name": cfg.content(lang)["guides"]["title"],
                "item": cfg.url(f"{lang}/guide/index.html"),
            },
            {"@type": "ListItem", "position": 3, "name": city_name, "item": cfg.url(city_path)},
            {"@type": "ListItem", "position": 4, "name": dish_name, "item": cfg.url(dish_path)},
        ],
    }


# Baidu рекомендует полный код региона zh-CN (Google/Яндекс понимают оба) — см. seo/engines.py
_HTML_LANG = {"zh": "zh-CN"}

_ICONS = {
    "pin": '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<path d="M12 21s-6-5.2-6-10a6 6 0 1 1 12 0c0 4.8-6 10-6 10Z"/><circle cx="12" cy="11" r="2.2"/></svg>',
    "arrow": '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<path d="M5 12h14"/><path d="m13 6 6 6-6 6"/></svg>',
    "chev": '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>',
    "plus": '<svg class="ico-plus" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>',
}


def chrome(
    cfg: Config,
    lang: str,
    path: str,
    title: str,
    description: str,
    body: str,
    *,
    head_extra: str = "",
    canonical: str | None = None,
    page_langs: tuple[str, ...] | None = None,
    alts_override: dict[str, str] | None = None,
) -> str:
    """Каркас страницы — как scripts/build_site.py::Site.page, но с полным SEO-набором в head.

    page_langs — языки, в которых ЭТА страница реально существует: hreflang, переключатель
    языков и og:locale:alternate не должны ссылаться на отсутствующие версии (город без
    zh-кэша живёт только на ru/en). По умолчанию — все языки сайта.
    alts_override — явная карта {lang: relative_path} ("" означает корень сайта /)."""
    canonical = canonical or cfg.url(path)
    langs = tuple(page_langs) if page_langs else cfg.langs
    is_landing = path == "index.html" or path == f"{lang}/index.html"
    if alts_override is not None:
        alts = dict(alts_override)
    elif is_landing:
        alts = {code: ("" if code == "en" else f"{code}/index.html") for code in langs}
    else:
        alts = {code: path.replace(path.split("/")[0], code, 1) for code in langs}
    c = cfg.content(lang)
    home_href = home_rel(path, lang)
    nav = ""
    if cfg.cities:
        nav += f'<a href="{esc(rel(path, f"{lang}/guide/index.html"))}">{esc(c["nav"]["guides"])}</a>'
    nav += "".join(
        f'<a href="{esc(f"#{anchor}" if is_landing else f"{home_href}#{anchor}")}">{esc(c["nav"][key])}</a>'
        for key, anchor in (("pains", "pains"), ("how", "how"), ("faq", "faq"))
    )
    if cfg.channel_url or cfg.chat_url or cfg.support_url:
        href_comm = "#community" if is_landing else f"{home_href}#community"
        nav += f'<a href="{esc(href_comm)}">{esc(c["nav"]["community"])}</a>'
    switch_parts = []
    for code in langs:
        if code == lang or code not in alts:
            continue
        target_href = home_rel(path, "en") if alts[code] == "" else rel(path, alts[code])
        switch_parts.append(
            f'<a href="{esc(target_href)}" hreflang="{code}" lang="{code}">{esc(LANG_NAMES[code])}</a>'
        )
    switch = " · ".join(switch_parts)
    css = rel(path, "static/style.css")
    icon = rel(path, "static/favicon.svg")
    footer = _footer(cfg, lang, path)
    kit_tag = (
        f'<script src="{esc(rel(path, "static/kit.js"))}" '
        f'data-endpoint="{esc(cfg.web_endpoint.rstrip("/"))}" defer></script>\n'
        if cfg.web_endpoint
        else ""
    )
    return f"""<!doctype html>
<html lang="{_HTML_LANG.get(lang, lang)}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
<link rel="canonical" href="{canonical}">{hreflang_links(cfg, path, alts)}
{og_block(cfg, path, title, description, langs=langs, lang=lang, canonical=canonical)}
<link rel="icon" href="{icon}" type="image/svg+xml">
<link rel="stylesheet" href="{css}">
{head_extra}
</head>
<body>
<header class="top"><div class="wrap">
<a class="brand" href="{esc(home_href)}">{_ICONS["pin"]}<span>{esc(cfg.brand)}</span></a>
<nav class="main">{nav}</nav><span class="lang">{switch}</span>
</div></header>
{body}
{footer}
{kit_tag}</body>
</html>
"""


def _footer(cfg: Config, lang: str, path: str) -> str:
    c = cfg.content(lang)["footer"]
    links = [
        (rel(path, f"{lang}/terms.html"), c["terms"]),
        (rel(path, f"{lang}/privacy.html"), c["privacy"]),
        (rel(path, f"{lang}/consent.html"), c["consent"]),
        (rel(path, f"{lang}/guide/index.html"), c["guides"]),
    ]
    if cfg.repo_url:
        links.append((cfg.repo_url, c["source"]))
    anchors = "".join(f'<a href="{esc(h)}">{esc(t)}</a>' for h, t in links)
    return (
        f'<footer><div class="wrap"><nav class="footer-links">{anchors}</nav>'
        f'<p class="small">{esc(c["attribution"])}</p><p class="small">{esc(c["disclaimer"])}</p></div></footer>'
    )


def faq_block(items: list[dict[str, str]]) -> str:
    """FAQ-блок в разметке лендинга (<details>), переиспользует стили .faq-list."""
    rows = "".join(
        f'<details><summary><span>{esc(i["q"])}</span>{_ICONS["plus"]}</summary><p>{esc(i["a"])}</p></details>'
        for i in items
    )
    return f'<div class="faq-list">{rows}</div>' if rows else ""
