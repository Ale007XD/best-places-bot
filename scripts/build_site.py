"""Собирает статический сайт в каталог _site/ (его выкладывает GitHub Pages через Actions).

    python -m scripts.build_site [--out _site] [--check]

Страницы: лендинг RU/EN, условия, конфиденциальность, гиды «что попробовать» по городам, sitemap,
robots, 404 и корневой редирект по языку браузера. Всё берётся из репозитория: тексты —
site/content/*.json, настройки — site/config.json, текст «Покупки» — из локалей бота,
гиды — из bot/data/specialties.json (только блюда с verified=true и ссылками на источники:
непроверенное на публичный сайт не попадает).
"""

import argparse
import html
import json
import os
import posixpath
import re
import shutil
import sys
from pathlib import Path
from typing import Any

os.environ.setdefault("BOT_TOKEN", "0:site-build")  # bot.config требует поля окружения
os.environ.setdefault("FSQ_API_KEY", "site-build")

from bot.services import specialties
from bot.services.translator import get_string

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "site"
LANGS = ("ru", "en")


def esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def load_config() -> dict[str, Any]:
    return json.loads((SRC / "config.json").read_text(encoding="utf-8"))


def load_content(lang: str) -> dict[str, Any]:
    return json.loads((SRC / "content" / f"{lang}.json").read_text(encoding="utf-8"))


def _shape(value: Any) -> Any:
    """Структура без текстов: ключи словарей и длины списков — для проверки паритета языков."""
    if isinstance(value, dict):
        return {k: _shape(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_shape(v) for v in value]
    return None


def check_content() -> list[str]:
    """RU и EN должны совпадать по структуре (ключи, число пунктов)."""
    ru, en = load_content("ru"), load_content("en")
    return [] if _shape(ru) == _shape(en) else ["site/content: структура ru и en различается"]


def guide_cities() -> list[dict[str, Any]]:
    """Города с вычитанными блюдами (verified=true, с источниками) — только они идут на сайт."""
    out = []
    for cid, city in specialties.load()["cities"].items():
        dishes = specialties.visible_dishes(city, show_unverified=False)
        if dishes:
            out.append({**city, "id": cid, "_dishes": dishes})
    return out


class Site:
    def __init__(self, config: dict[str, Any]):
        self.cfg = config
        self.base = config["site_url"].rstrip("/")
        self.pages: dict[str, str] = {}
        self.cities = guide_cities()

    # --- ссылки ---
    def bot_url(self, tag: str) -> str:
        return f"https://t.me/{self.cfg['bot_username']}?start={tag}"

    @staticmethod
    def rel(src: str, dst: str) -> str:
        """Относительная ссылка между страницами (сайт лежит под /<repo>/, абсолютные пути нельзя)."""
        start = posixpath.dirname(src) or "."
        return posixpath.relpath(dst, start)

    # --- каркас страницы ---
    def page(
        self,
        lang: str,
        path: str,
        title: str,
        description: str,
        body: str,
        *,
        root: str | None = None,
        head_extra: str = "",
        body_extra: str = "",
    ) -> None:
        c = load_content(lang)
        other = "en" if lang == "ru" else "ru"
        canonical = f"{self.base}/{path}"
        alt_path = path.replace(f"{lang}/", f"{other}/", 1)
        alts = "".join(
            f'<link rel="alternate" hreflang="{code}" href="{self.base}/{p}">'
            for code, p in ((lang, path), (other, alt_path))
        )
        nav = ""
        if self.cities:
            nav += f'<a href="{self.rel(path, f"{lang}/guide/index.html")}">{esc(c["nav"]["guides"])}</a>'
        nav += "".join(
            f'<a href="{self.rel(path, f"{lang}/index.html")}#{anchor}">{esc(c["nav"][key])}</a>'
            for key, anchor in (("pains", "pains"), ("how", "how"), ("faq", "faq"))
        )
        if self.cfg.get("channel_url") or self.cfg.get("chat_url") or self.cfg.get("support_url"):
            nav += f'<a href="{self.rel(path, f"{lang}/index.html")}#community">{esc(c["nav"]["community"])}</a>'
        switch = f'<a href="{self.rel(path, alt_path)}" hreflang="{other}" lang="{other}">{esc(load_content(other)["lang_name"])}</a>'
        css = self.rel(path, "static/style.css")
        icon = self.rel(path, "static/favicon.svg")
        pin_svg = (
            '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<path d="M12 21s-6-5.2-6-10a6 6 0 1 1 12 0c0 4.8-6 10-6 10Z"/>'
            '<circle cx="12" cy="11" r="2.2"/></svg>'
        )
        endpoint = str(self.cfg.get("web_endpoint") or "").rstrip("/")
        kit_tag = (
            f'<script src="{esc(self.rel(path, "static/kit.js"))}" data-endpoint="{esc(endpoint)}" defer></script>\n'
            if endpoint
            else ""
        )
        self.pages[path] = f"""<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
<link rel="canonical" href="{canonical}">{alts}
<meta property="og:type" content="website"><meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(description)}"><meta property="og:url" content="{canonical}">
<link rel="icon" href="{icon}" type="image/svg+xml">
<link rel="stylesheet" href="{css}">
{head_extra}</head>
<body>
<header class="top"><div class="wrap">
<a class="brand" href="{self.rel(path, f"{lang}/index.html")}">{pin_svg}<span>{esc(self.cfg["brand"])}</span></a>
<nav class="main">{nav}</nav><span class="lang">{switch}</span>
</div></header>
{body}
{self.footer(lang, path)}
{kit_tag}{body_extra}</body>
</html>
"""

    def footer(self, lang: str, path: str) -> str:
        c = load_content(lang)["footer"]
        links = [
            (self.rel(path, f"{lang}/terms.html"), c["terms"]),
            (self.rel(path, f"{lang}/privacy.html"), c["privacy"]),
            (self.rel(path, f"{lang}/consent.html"), c["consent"]),
        ]
        if self.cities:
            links.append((self.rel(path, f"{lang}/guide/index.html"), c["guides"]))
        links.append((self.cfg["repo_url"], c["source"]))
        anchors = "".join(f'<a href="{esc(h)}">{esc(t)}</a>' for h, t in links)
        return (
            f'<footer><div class="wrap"><nav class="footer-links">{anchors}</nav>'
            f'<p class="small">{esc(c["attribution"])}</p><p class="small">{esc(c["disclaimer"])}</p></div></footer>'
        )

    # --- страницы ---
    def featured_dishes(self) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """Витрина специалитетов на лендинге: пары (город, блюдо) с id из site/config.json →
        featured_dishes. Список не задан/устарел — первые блюда городов по порядку."""
        ids = self.cfg.get("featured_dishes") or []
        out: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for did in ids:
            for city in self.cities:
                dish = next((d for d in city["_dishes"] if d.get("id") == did), None)
                if dish:
                    out.append((city, dish))
                    break
        if not out:
            for city in self.cities:
                if city["_dishes"] and len(out) < 6:
                    out.append((city, city["_dishes"][0]))
        return out[:6]

    def landing(self, lang: str) -> None:
        c = load_content(lang)
        bot = self.cfg["bot_username"]  # в текстах стоит «@{bot}»

        def fill(text: str) -> str:
            return text.replace("{bot}", bot)

        cta = self.bot_url(f"site_{lang}")
        featured_pairs = self.featured_dishes()
        cta2 = (
            f'<a class="btn btn-secondary" href="#dishes">{esc(c["hero"]["cta_secondary"])}</a>'
            if featured_pairs
            else ""
        )
        arrow_svg = (
            '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<path d="M5 12h14"/><path d="m13 6 6 6-6 6"/></svg>'
        )
        plus_svg = (
            '<svg class="ico-plus" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            'stroke-width="1.6" stroke-linecap="round" aria-hidden="true">'
            '<path d="M12 5v14M5 12h14"/></svg>'
        )
        steps = "".join(
            f'<li class="step"><h3>{esc(s["title"])}</h3><p>{esc(s["text"])}</p></li>' for s in c["how"]["steps"]
        )
        items = [i for i in c["pains"]["items"] if i.get("id") != "guides" or self.cities]
        guides_index_rel = self.rel(f"{lang}/index.html", f"{lang}/guide/index.html")
        pain_parts = []
        for i in items:
            extra_link = ""
            if i.get("id") == "guides" and self.cities:
                extra_link = (
                    f'<br><a class="pain-link" href="{esc(guides_index_rel)}">'
                    f"{esc(c['guides']['pain_link'])} ({len(self.cities)}) →</a>"
                )
            pain_parts.append(
                f'<div class="pain-item"><p class="pain">{esc(i["pain"])}</p>'
                f"<p>{esc(fill(i['fix']))}{extra_link}</p></div>"
            )
        pains = "".join(pain_parts)
        guides_sec = ""
        if self.cities:
            ru = lang == "ru"
            by_id = {city["id"]: city for city in self.cities}
            featured = [by_id[cid] for cid in ("hanoi", "ho_chi_minh", "bangkok", "phuket") if cid in by_id]
            if not featured:
                featured = self.cities[:4]
            pills = "".join(
                f'<a class="btn btn-secondary" href="{esc(self.rel(f"{lang}/index.html", lang + "/guide/" + city["id"] + ".html"))}">'
                f"{esc(city['name_ru'] if ru else city['name_en'])}</a>"
                for city in featured
            )
            pills += (
                f'<a class="btn btn-secondary" href="{esc(guides_index_rel)}">'
                f"{esc(c['guides']['all_link'])} ({len(self.cities)}) →</a>"
            )
            guides_sec = (
                f'<section id="guides"><h2>{esc(c["guides"]["popular_title"])}</h2>'
                f'<p class="lede">{esc(c["guides"]["popular_lead"])}</p>'
                f'<div class="guide-links">{pills}</div></section>'
            )
        dishes_sec = ""
        if featured_pairs:
            dc = c["dishes"]
            cards = []
            for city, d in featured_pairs:
                guide_path = f"{lang}/guide/{city['id']}.html#{d['id'].replace('_', '-')}"
                href = self.rel(f"{lang}/index.html", guide_path)
                name = city["name_ru"] if lang == "ru" else city["name_en"]
                country = dc.get(f"country_{(city.get('country_code') or '').lower()}", city.get("country_code") or "")
                title = specialties.dish_title(d, lang)
                short_title = re.sub(r"\s*\([^)]*\)\s*$", "", title).strip()
                img = d.get("image") or {}
                photo = ""
                local_img = SRC / "static" / "featured" / f"{d['id']}.jpg"
                img_src = (
                    self.rel(f"{lang}/index.html", f"static/featured/{d['id']}.jpg")
                    if local_img.is_file()
                    else img.get("url", "")
                )
                if img_src:
                    credit = f"{img.get('author') or 'Wikimedia Commons'} · {img.get('license') or 'CC'}"
                    if img.get("source_url"):
                        cap = f'<a href="{esc(img["source_url"])}" rel="nofollow noopener">{esc(credit)}</a>'
                    else:
                        cap = esc(credit)
                    photo = (
                        f'<figure class="card-photo">'
                        f'<img src="{esc(img_src)}" alt="{esc(short_title)}" loading="lazy" decoding="async">'
                        f"<figcaption>{cap}</figcaption></figure>"
                    )
                cards.append(
                    f'<div class="dish-card">{photo}'
                    f'<div class="card-body"><h3><a href="{esc(href)}">{esc(short_title)}</a></h3>'
                    f'<p class="card-city">{esc(name)} · {esc(country)}</p></div></div>'
                )
            dishes_sec = (
                f'<section id="dishes"><h2>{esc(dc["title"])}</h2>'
                f'<p class="lede">{esc(dc["lead"])}</p>'
                f'<div class="dish-grid">{"".join(cards)}</div></section>'
            )
        p = c["pricing"]
        pricing = (
            f'<div class="tier"><h3>{esc(p["free_title"])}</h3><p>{esc(p["free_text"])}</p></div>'
            if not self.cfg.get("money_enabled")
            else ""
        ) + f'<div class="tier"><h3>{esc(p["paid_title"])}</h3><p>{esc(p["paid_text"])}</p></div>'
        faq = "".join(
            f"<details><summary><span>{esc(i['q'])}</span>{plus_svg}</summary><p>{esc(fill(i['a']))}</p></details>"
            for i in c["faq"]["items"]
        )
        comm = ""
        labels = c["community"]
        for key, url in (("channel", "channel_url"), ("chat", "chat_url"), ("support", "support_url")):
            if self.cfg.get(url):
                comm += f'<a class="btn btn-secondary" href="{esc(self.cfg[url])}">{esc(labels[key])}</a>'
        community = (
            f'<section id="community"><h2>{esc(labels["title"])}</h2><div class="comm-links">{comm}</div></section>'
            if comm
            else ""
        )
        body = f"""<main class="wrap">
<section class="hero"><h1>{esc(c["hero"]["h1"])}</h1><p class="lead">{esc(c["hero"]["lead"])}</p>
<div class="cta-row"><a class="btn" href="{esc(cta)}"><span>{esc(c["hero"]["cta"])}</span>{arrow_svg}</a>{cta2}</div><p class="note">{esc(c["hero"]["cta_note"])}</p></section>
{dishes_sec}
<section id="pains"><h2>{esc(c["pains"]["title"])}</h2><p class="lede">{esc(c["pains"]["lead"])}</p><div class="pain-list">{pains}</div></section>
{guides_sec}
<section id="how"><h2>{esc(c["how"]["title"])}</h2><ol class="steps">{steps}</ol></section>
<section id="pricing"><h2>{esc(p["title"])}</h2><div class="tier-grid">{pricing}</div></section>
<section id="faq"><h2>{esc(c["faq"]["title"])}</h2><div class="faq-list">{faq}</div></section>
{community}
</main>"""
        self.page(lang, f"{lang}/index.html", c["meta"]["title"], c["meta"]["description"], body)

    def legal(self, lang: str, kind: str) -> None:
        c = load_content(lang)[kind]
        terms_text = get_string("terms_text", lang=lang)
        parts = [f"<h1>{esc(c['title'])}</h1>"]
        if kind in ("privacy", "consent"):
            date = self.cfg["policy_date"]
            parts.append(f'<p class="note">{esc(c["updated"].format(date=date))}. {esc(c["note"])}</p>')
        for sec in c["sections"]:
            parts.append(f"<h2>{esc(sec['h'])}</h2>")
            for para in sec["p"]:
                parts.append(f"<p>{esc(para.replace('{terms_text}', terms_text))}</p>")
        body = '<main class="wrap"><article>' + "".join(parts) + "</article></main>"
        self.page(lang, f"{lang}/{kind}.html", c["title"], c["title"], body)

    def guides(self, lang: str) -> None:
        if not self.cities:
            return
        g = load_content(lang)["guides"]
        ru = lang == "ru"
        index_path = f"{lang}/guide/index.html"
        chev_svg = (
            '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<path d="m9 6 6 6-6 6"/></svg>'
        )
        arrow_svg = (
            '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<path d="M5 12h14"/><path d="m13 6 6 6-6 6"/></svg>'
        )
        rows = "".join(
            f'<a class="city-row" href="{self.rel(index_path, lang + "/guide/" + c["id"] + ".html")}">'
            f'<span class="city-name">{esc(c["name_ru"] if ru else c["name_en"])}</span>'
            f'<span class="city-meta"><span>{len(c["_dishes"])}</span>{chev_svg}</span></a>'
            for c in self.cities
        )
        body = f'<main class="wrap"><article><h1>{esc(g["title"])}</h1><p class="lede">{esc(g["lead"])}</p><div class="city-list">{rows}</div></article></main>'
        self.page(lang, index_path, g["title"], g["lead"], body)
        city_btn_label = "🗺 Карта города" if ru else "🗺 City map"
        dish_btn_label = "🔎 Найти рядом" if ru else "🔎 Find nearby"
        endpoint = str(self.cfg.get("web_endpoint") or "").rstrip("/")
        for city in self.cities:
            name = city["name_ru"] if ru else city["name_en"]
            path = f"{lang}/guide/{city['id']}.html"
            finder_css = self.rel(path, "static/finder.css")
            finder_js = self.rel(path, "static/finder.js")
            center = city.get("center") or {}
            blocks = []
            for d in city["_dishes"]:
                desc = d["short_desc"] if ru else d.get("short_desc_en") or d["short_desc"]
                tip = d["how_to_eat"] if ru else d.get("how_to_eat_en") or d["how_to_eat"]
                srcs = "".join(
                    f'<li><a href="{esc(u)}" rel="nofollow noopener">{esc(u)}</a></li>' for u in d.get("sources", [])
                )
                img = d.get("image") or {}
                photo = ""
                if img.get("url"):
                    alt = specialties.dish_title(d, lang)
                    credit = f"{img.get('author') or 'Wikimedia Commons'} · {img.get('license') or 'CC'}"
                    if img.get("source_url"):
                        cap = f'<a href="{esc(img["source_url"])}" rel="nofollow noopener">{esc(credit)}</a>'
                    else:
                        cap = esc(credit)
                    photo = (
                        f'<figure class="dish-photo">'
                        f'<img src="{esc(img["url"])}" alt="{esc(alt)}" loading="lazy" decoding="async">'
                        f"<figcaption>{cap}</figcaption></figure>"
                    )
                dish_heading = specialties.dish_title(d, lang)
                aka_seen: list[str] = []
                low_head = dish_heading.casefold()
                for tok in (d.get("title_ascii"), *(d.get("search_tokens") or ())):
                    tok_s = str(tok or "").strip()
                    if (
                        not tok_s
                        or tok_s.casefold() in low_head
                        or any(tok_s.casefold() == s.casefold() for s in aka_seen)
                    ):
                        continue
                    aka_seen.append(tok_s)
                    if len(aka_seen) >= 4:
                        break
                aka_label = "Пишут также" if ru else "Also written"
                aka_html = (
                    f'<p class="dish-aka"><strong>{aka_label}:</strong> {esc(", ".join(aka_seen))}</p>'
                    if aka_seen
                    else ""
                )
                find_btn = (
                    f'<div class="dish-actions">'
                    f'<button type="button" class="btn btn-secondary dish-find" '
                    f'data-city="{esc(city["id"])}" data-dish="{esc(d["id"])}" '
                    f'data-dish-title="{esc(dish_heading)}">{esc(dish_btn_label)}</button>'
                    f"</div>"
                )
                ord_text = specialties.order_phrase(city, d)
                mild_text = specialties.mild_phrase(city)
                ord_html = (
                    f'<p class="order-phrase"><strong>{esc(g["order_phrase"])}:</strong> '
                    f'<span class="order-local">{esc(ord_text)}</span> '
                    f'<span class="order-mild">· {esc(g["not_spicy"])}: <em>{esc(mild_text)}</em></span></p>'
                )
                anchor = d["id"].replace("_", "-")
                blocks.append(
                    f'<div class="dish" id="{esc(anchor)}"><h3>{esc(dish_heading)}</h3>{aka_html}{photo}<p>{esc(desc)}</p>'
                    f'<p class="tip"><strong>{esc(g["how_to_eat"])}:</strong> {esc(tip)}</p>{ord_html}{find_btn}<ul class="sources">{srcs}</ul></div>'
                )
            city_bar = (
                f'<div class="guide-finder-bar">'
                f'<button type="button" class="btn btn-secondary city-find" data-city="{esc(city["id"])}">'
                f"{esc(city_btn_label)}</button></div>"
            )
            article_attrs = (
                f'data-city="{esc(city["id"])}" '
                f'data-city-lat="{center.get("lat", 0.0)}" '
                f'data-city-lon="{center.get("lon", 0.0)}" '
                f'data-endpoint="{esc(endpoint)}" '
                f'data-bot="{esc(self.cfg["bot_username"])}" '
                f'data-privacy-url="{esc(self.rel(path, f"{lang}/privacy.html"))}" '
                f'data-consent-url="{esc(self.rel(path, f"{lang}/consent.html"))}" '
                f'data-consent-version="{esc(self.cfg["policy_date"])}"'
            )
            cid = city["id"]
            cta = f'<a class="btn" href="{esc(self.bot_url(f"site_guide_{lang}_{cid}"))}"><span>{esc(g["open_bot"])}</span>{arrow_svg}</a>'
            back = f'<a class="back-link" href="{self.rel(path, index_path)}">← {esc(g["back"])}</a>'
            title = f"{name} — {g['title']}"
            body = (
                f'<main class="wrap"><article {article_attrs}><h1>{esc(name)}</h1>{city_bar}'
                f'{"".join(blocks)}<div class="article-actions">{cta}{back}</div></article></main>'
            )
            self.page(
                lang,
                path,
                title,
                f"{name}: {g['lead']}",
                body,
                head_extra=f'<link rel="stylesheet" href="{esc(finder_css)}">\n',
                body_extra=f'<script src="{esc(finder_js)}" defer></script>\n',
            )

    def llms_txt(self) -> str:
        """Компактный llms.txt со ссылками на гайды, бота и OpenAPI-схему Web API."""
        en_desc = load_content("en")["meta"]["description"]
        langs = tuple(self.cfg.get("languages") or LANGS)
        endpoint = str(self.cfg.get("web_endpoint") or "").rstrip("/")
        lines = [
            f"# {self.cfg['brand']}",
            "",
            f"> {en_desc}",
            "",
            "## What It Does",
            "- Curated regional dish guides with verified descriptions, how-to-eat tips, and local-language waiter order phrases (including mild/not-spicy phrasing).",
            "- Interactive browser Web Finder directly on every city guide page (no Telegram or app install required) plus Telegram bot for on-the-go discovery.",
            f"- Available in {', '.join(langs)} across {len(self.cities)} cities.",
            "",
            "## Links",
            f"- Website: {self.base}/",
            *(f"- Home ({lg}): {self.base}/{lg}/index.html" for lg in langs),
            f"- Telegram bot: https://t.me/{self.cfg['bot_username']}",
        ]
        if endpoint:
            lines.append(f"- Public Read-Only Web API (OpenAPI 3.1): {endpoint}/openapi.json")
        lines += ["", "## City Guides Index"]
        for lg in langs:
            lines.append(f"- [{lg}] {self.base}/{lg}/guide/index.html")
        if self.cities:
            lines += ["", "## Cities"]
            for city in self.cities:
                cid = city["id"]
                name_en = city.get("name_en") or cid
                cc = city.get("country_code") or ""
                count = len(city.get("_dishes") or ())
                guide_urls = " · ".join(f"{self.base}/{lg}/guide/{cid}.html" for lg in langs)
                lines.append(f"- {name_en} (`{cid}`, {cc}, {count} dishes): {guide_urls}")
        lines.append("")
        return "\n".join(lines)

    def extras(self) -> dict[str, str]:
        urls = "".join(f"<url><loc>{self.base}/{p}</loc></url>" for p in sorted(self.pages))
        sitemap = f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n'
        robots = f"User-agent: OAI-SearchBot\nAllow: /\n\nUser-agent: *\nAllow: /\nSitemap: {self.base}/sitemap.xml\n"
        redirect = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{esc(self.cfg["brand"])}</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="canonical" href="{self.base}/en/index.html">
<link rel="alternate" hreflang="ru" href="{self.base}/ru/index.html"><link rel="alternate" hreflang="en" href="{self.base}/en/index.html">
<script>var l=((navigator.languages&&navigator.languages[0])||navigator.language||"en").toLowerCase();location.replace((l.indexOf("ru")===0?"ru":"en")+"/index.html");</script>
<noscript><meta http-equiv="refresh" content="0; url=en/index.html"></noscript></head>
<body><p><a href="ru/index.html">Русский</a> · <a href="en/index.html">English</a></p></body></html>
"""
        not_found_links = [
            f'<a href="{self.base}/ru/index.html">Русский</a>',
            f'<a href="{self.base}/en/index.html">English</a>',
        ]
        if "zh" in (self.cfg.get("languages") or ()):
            not_found_links.append(f'<a href="{self.base}/zh/index.html">中文</a>')
        not_found = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>404</title><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body><p>404 · {" · ".join(not_found_links)}</p></body></html>
"""
        return {
            "sitemap.xml": sitemap,
            "robots.txt": robots,
            "llms.txt": self.llms_txt(),
            "index.html": redirect,
            "404.html": not_found,
            ".nojekyll": "",
        }


def build(out: Path, config: dict[str, Any] | None = None) -> list[str]:
    """Собирает сайт в out; возвращает список созданных файлов (относительные пути)."""
    site = Site(config or load_config())
    for lang in LANGS:
        site.landing(lang)
        site.legal(lang, "terms")
        site.legal(lang, "privacy")
        site.legal(lang, "consent")
        site.guides(lang)
    # заглушка Mini App для партнёрки Telegram: вне sitemap, пробрасывает startapp в /start
    app = (SRC / "app" / "index.html").read_text(encoding="utf-8")
    app = app.replace("__BOT_USERNAME__", esc(site.cfg["bot_username"]))
    files = {**site.pages, **site.extras(), "app/index.html": app}
    if out.exists():
        shutil.rmtree(out)
    for rel_path, content in files.items():
        target = out / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    shutil.copytree(SRC / "static", out / "static")
    return sorted(
        [
            *files,
            *(f"static/{p.relative_to(SRC / 'static').as_posix()}" for p in (SRC / "static").rglob("*") if p.is_file()),
        ]
    )


_HREF = re.compile(r'(?:href|src)="([^"]+)"')


def check(out: Path) -> list[str]:
    """Проверка собранного сайта: внутренние ссылки ведут на существующие файлы, у страниц есть
    title и lang, на сайт не попали фигурные плейсхолдеры."""
    errors: list[str] = []
    for page in sorted(out.rglob("*.html")):
        rel_page = page.relative_to(out).as_posix()
        text = page.read_text(encoding="utf-8")
        if "<title>" not in text or '<html lang="' not in text:
            errors.append(f"{rel_page}: нет title или lang")
        if re.search(r"\{[a-z_]+\}", re.sub(r"<script.*?</script>", "", text, flags=re.DOTALL)):
            errors.append(f"{rel_page}: остался плейсхолдер {{...}}")
        for href in _HREF.findall(text):
            if href.startswith(("http://", "https://", "mailto:", "tg:", "#", "data:")):
                continue
            target = posixpath.normpath(posixpath.join(posixpath.dirname(rel_page), href.split("#")[0].split("?")[0]))
            if not (out / target).exists():
                errors.append(f"{rel_page}: битая ссылка {href}")
    return errors


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="_site")
    parser.add_argument("--check", action="store_true", help="после сборки проверить ссылки и структуру")
    args = parser.parse_args()
    errs = check_content()
    if errs:
        sys.exit("\n".join(errs))
    out = Path(args.out)
    files = build(out)
    print(f"собрано {len(files)} файлов в {out}/")
    if args.check:
        problems = check(out)
        if problems:
            sys.exit("\n".join(problems))
        print("проверка: ок")


if __name__ == "__main__":
    main()
