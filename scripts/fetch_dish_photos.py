"""scripts/fetch_dish_photos.py — подбор свободных фото блюд из Wikimedia Commons.

Принцип: лучше без фото, чем нерелевантное фото.
Для каждого блюда без поля `image` в bot/data/specialties.json:
1. Если в `sources` есть статья Wikipedia (en/vi/th) — берёт её главное фото (pageimages).
2. Иначе ищет точную статью по `title_local` / `title_ascii` в en/vi/th Wikipedia (exact title).
3. Иначе ищет на Wikimedia Commons строго по `intitle:` (имя файла обязано содержать название блюда).
4. Проверяет лицензию (только CC0 / Public domain / CC BY / CC BY-SA), формат (JPEG/PNG/WebP),
   размеры и отсутствие нерелевантных слов (map/flag/logo/building/temple).
5. Записывает объект `image: {url, author, license, source_url}` в bot/data/specialties.json.

Запуск:
  python -m scripts.fetch_dish_photos [--dry-run] [--city <id>]
"""

from __future__ import annotations

import argparse
import html
import json
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any

import httpx

SPEC_PATH = Path("bot/data/specialties.json")
UA = "NearbyNinjaBot/1.0 (https://nearbyninja.top; Wikimedia Commons image lookup)"

_BAD_TITLE_RE = re.compile(
    r"\b(map|flag|logo|icon|coat[ _]of[ _]arms|locator|blank|diagram|chart|emblem|"
    r"seal|stamp|sign|billboard|menu|portrait|statue|temple|pagoda|beach|street|"
    r"bridge|building|hotel|resort|boat|river|mountain|panorama|skyline|tomb|chedi|wat|"
    r"mall|market[ _]entrance|ubnd|poster|book|cover|painting|manuscript)\b",
    re.I,
)
_ALLOWED_LICENSES = ("cc0", "public domain", "pd", "cc by", "cc-by")
_BLOCKED_LICENSES = ("non-free", "fair use", "copyrighted", "nc", "nd")
_TAG_RE = re.compile(r"<[^>]+>")


def _clean_html(raw: str) -> str:
    txt = html.unescape(_TAG_RE.sub("", raw or "")).strip()
    txt = re.sub(r"\s+", " ", txt)
    return txt[:80]


def _license_ok(short_name: str) -> bool:
    low = (short_name or "").strip().lower()
    if not low:
        return False
    if any(b in low for b in _BLOCKED_LICENSES):
        return False
    return any(a in low for a in _ALLOWED_LICENSES)


def _filename_ok(title: str) -> bool:
    low = title.lower()
    if not low.endswith((".jpg", ".jpeg", ".png", ".webp")):
        return False
    return not _BAD_TITLE_RE.search(title)


def _get_json(client: httpx.Client, url: str, params: dict[str, Any]) -> dict[str, Any] | None:
    for attempt in range(3):
        r = client.get(url, params=params)
        if r.status_code == 200:
            return r.json()
        if r.status_code in (429, 503):
            time.sleep(1.5 * (attempt + 1))
            continue
        return None
    return None


def _commons_imageinfo(client: httpx.Client, file_title: str) -> dict[str, Any] | None:
    if not file_title.lower().startswith("file:"):
        file_title = "File:" + file_title
    if not _filename_ok(file_title):
        return None
    data = _get_json(
        client,
        "https://commons.wikimedia.org/w/api.php",
        {
            "action": "query",
            "titles": file_title,
            "prop": "imageinfo",
            "iiprop": "url|extmetadata|mime|size",
            "iiurlwidth": 800,
            "format": "json",
        },
    )
    if not data:
        return None
    pages = data.get("query", {}).get("pages", {})
    for page in pages.values():
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        info = infos[0]
        if info.get("mime", "") not in ("image/jpeg", "image/png", "image/webp"):
            continue
        w, h = int(info.get("width") or 0), int(info.get("height") or 0)
        if w < 400 or h < 250 or not (0.55 <= (w / h) <= 2.4):
            continue
        meta = info.get("extmetadata") or {}
        lic = _clean_html(meta.get("LicenseShortName", {}).get("value", ""))
        if not _license_ok(lic):
            continue
        author = _clean_html(meta.get("Artist", {}).get("value", "")) or "Wikimedia Commons"
        thumb = info.get("thumburl") or info.get("url")
        src = info.get("descriptionurl")
        if thumb and src:
            return {"url": thumb, "author": author, "license": lic, "source_url": src}
    return None


def _wiki_pageimage(client: httpx.Client, lang: str, title: str) -> dict[str, Any] | None:
    data = _get_json(
        client,
        f"https://{lang}.wikipedia.org/w/api.php",
        {
            "action": "query",
            "titles": title,
            "prop": "pageimages",
            "piprop": "name",
            "redirects": 1,
            "format": "json",
        },
    )
    if not data:
        return None
    for page in data.get("query", {}).get("pages", {}).values():
        img_name = page.get("pageimage")
        if img_name:
            res = _commons_imageinfo(client, img_name)
            if res:
                return res
    return None


def _search_commons_intitle(client: httpx.Client, terms: list[str]) -> dict[str, Any] | None:
    seen: set[str] = set()
    for term in terms:
        term = term.strip()
        if not term or len(term) < 3 or term.lower() in seen:
            continue
        seen.add(term.lower())
        data = _get_json(
            client,
            "https://commons.wikimedia.org/w/api.php",
            {
                "action": "query",
                "generator": "search",
                "gsrnamespace": 6,
                "gsrsearch": f'intitle:"{term}"',
                "gsrlimit": 5,
                "prop": "imageinfo",
                "iiprop": "url|extmetadata|mime|size",
                "iiurlwidth": 800,
                "format": "json",
            },
        )
        if not data:
            continue
        pages = data.get("query", {}).get("pages", {})
        for page in sorted(pages.values(), key=lambda p: p.get("index", 999)):
            title = page.get("title", "")
            if not _filename_ok(title):
                continue
            infos = page.get("imageinfo") or []
            if not infos:
                continue
            info = infos[0]
            if info.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
                continue
            w, h = int(info.get("width") or 0), int(info.get("height") or 0)
            if w < 400 or h < 250 or not (0.55 <= (w / h) <= 2.4):
                continue
            meta = info.get("extmetadata") or {}
            lic = _clean_html(meta.get("LicenseShortName", {}).get("value", ""))
            if not _license_ok(lic):
                continue
            author = _clean_html(meta.get("Artist", {}).get("value", "")) or "Wikimedia Commons"
            thumb = info.get("thumburl") or info.get("url")
            src = info.get("descriptionurl")
            if thumb and src:
                return {"url": thumb, "author": author, "license": lic, "source_url": src}
    return None


def find_dish_photo(
    client: httpx.Client, dish: dict[str, Any], country_code: str
) -> tuple[dict[str, Any] | None, str]:
    # 1. Wikipedia URL из sources (самая высокая релевантность)
    for u in dish.get("sources", []):
        m = re.match(r"https?://([a-z]{2,3})\.wikipedia\.org/wiki/(.+?)(?:#.*)?$", u)
        if m:
            slug = urllib.parse.unquote(m.group(2))
            res = _wiki_pageimage(client, m.group(1), slug)
            if res:
                return res, "wiki-src"

    # 2. Точное совпадение заголовка в локальной / английской Wikipedia
    local = dish.get("title_local", "").strip()
    ascii_t = dish.get("title_ascii", "").strip()
    wiki_langs = ["vi", "en"] if country_code == "VN" else ["th", "en"]
    for wl in wiki_langs:
        for cand in (local, ascii_t):
            if not cand:
                continue
            res = _wiki_pageimage(client, wl, cand)
            if res:
                return res, f"wiki-{wl}"

    # 3. Строгий intitle-поиск на Wikimedia Commons (только файлы с названием блюда в имени)
    res = _search_commons_intitle(client, [local, ascii_t])
    if res:
        return res, "commons"
    return None, "none"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--city", default="")
    args = ap.parse_args()

    data = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    found = 0
    missed: list[str] = []
    with httpx.Client(headers={"User-Agent": UA}, timeout=15.0, follow_redirects=True) as client:
        for cid, city in data["cities"].items():
            if args.city and cid != args.city:
                continue
            cc = city.get("country_code", "")
            for d in city["specialties"]:
                if d.get("image"):
                    found += 1
                    continue
                img, via = find_dish_photo(client, d, cc)
                if img:
                    found += 1
                    fname = urllib.parse.unquote(img["source_url"].rsplit("/", 1)[-1])
                    print(f"[OK:{via:8}] {cid}/{d['id']}: {fname} ({img['license']})", flush=True)
                    if not args.dry_run:
                        d["image"] = img
                else:
                    missed.append(f"{cid}/{d['id']} ({d['title_local']})")
                    print(f"[MISS      ] {cid}/{d['id']}: {d['title_local']}", flush=True)
                time.sleep(0.35)
    print(f"\nFound: {found}, Missed: {len(missed)}", flush=True)
    if not args.dry_run:
        SPEC_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
