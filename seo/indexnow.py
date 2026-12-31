"""IndexNow: сообщить Яндексу и Bing об адресах сайта без Вебмастера (ключ-файл вместо подтверждения прав).

    python -m seo indexnow --write-key --site _site     # при сборке: кладёт <ключ>.txt в корень сборки и в каждый каталог со страницами
    python -m seo indexnow --submit [--dry-run]         # после деплоя: отправляет URL из живого sitemap.xml

Ключ — любая строка из a-z A-Z 0-9 - длиной 8–128; он публичный по замыслу протокола (лежит файлом на
сайте), не секрет. Источник: переменная INDEXNOW_KEY или site/config.json → seo.indexnow_key.
Сайт живёт в подкаталоге github.io, поэтому ключ лежит в подкаталоге и в каждом запросе передаётся
keyLocation. Bing принимает URL из вложенных каталогов с корневым ключом сайта; Яндекс по своей
документации принимает только страницы «в том же каталоге, что и ключ» и на вложенные отвечает 422.
Поэтому сначала идёт один общий запрос, а при 422/403 — повтор по каталогам: URL группируются по
каталогу, и каждая группа уходит со своим ключ-файлом из этого же каталога.
Google IndexNow не поддерживает. Отправка не гарантирует индексацию — это только уведомление.
Отказ поисковика не роняет сборку: это предупреждение (::warning::), сайт уже выложен.
"""

import argparse
import json
import logging
import os
import re
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlparse

import httpx

from seo.config import SITE_DIR, Config
from seo.config import load as load_config

logger = logging.getLogger(__name__)

KEY_RE = re.compile(r"[A-Za-z0-9-]{8,128}")
ENDPOINTS = ("https://yandex.com/indexnow", "https://www.bing.com/indexnow")
OK_CODES = (200, 202)  # 202 — ключ ждёт проверки поисковиком, повторная отправка позже подтвердит
RETRY_CODES = (403, 422)  # URL вне каталога ключа / ключ не подошёл — пробуем по каталогам


def get_key() -> str:
    key = os.environ.get("INDEXNOW_KEY", "").strip()
    if not key:
        try:
            cfg_json = json.loads((SITE_DIR / "config.json").read_text(encoding="utf-8"))
            key = str(cfg_json.get("seo", {}).get("indexnow_key", "") or "").strip()
        except (ValueError, OSError):
            key = ""
    return key if KEY_RE.fullmatch(key) else ""


def key_url(cfg: Config, key: str) -> str:
    return cfg.url(f"{key}.txt")


def write_key(site: Path, key: str) -> int:
    """Файл ключа — в корень сборки и в каждый каталог, где лежит .html (для Яндекса). Возвращает число файлов."""
    dirs = {site} | {f.parent for f in site.rglob("*.html")}
    for d in dirs:
        (d / f"{key}.txt").write_text(key, encoding="utf-8")
    return len(dirs)


_URL_BLOCK = re.compile(r"<url>(.*?)</url>", re.DOTALL)
_LOC_TAG = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
_LASTMOD_TAG = re.compile(r"<lastmod>\s*([^<\s]+)\s*</lastmod>")


def sitemap_urls(
    xml: str,
    cfg: Config,
    *,
    since_days: int | None = None,
    today: date | None = None,
) -> list[str]:
    """URL из sitemap в пределах сайта/каталога ключа; при since_days — только свежие по lastmod."""
    base = cfg.site_url.rstrip("/")
    prefix = base + "/"
    cutoff = (today or date.today()) - timedelta(days=since_days) if since_days is not None else None
    seen: dict[str, None] = {}
    blocks = _URL_BLOCK.findall(xml)
    entries = blocks if blocks else [xml]
    for block in entries:
        locs = _LOC_TAG.findall(block)
        if not locs:
            continue
        if blocks and cutoff is not None:
            lm = _LASTMOD_TAG.search(block)
            if lm:
                try:
                    mod_date = date.fromisoformat(lm.group(1)[:10])
                except ValueError:
                    mod_date = None
                if mod_date is not None and mod_date < cutoff:
                    continue
        for loc in locs:
            if loc == base or loc == prefix or loc.startswith(prefix):
                seen[loc] = None
    return list(seen)


def url_dir(url: str) -> str:
    """Каталог страницы: …/a/b/ → …/a/b/, …/a/b.html → …/a/ (с завершающим слешем)."""
    return url.rsplit("/", 1)[0] + "/"


def group_by_dir(urls: list[str]) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for u in urls:
        groups.setdefault(url_dir(u), []).append(u)
    return groups


def _get(
    client: httpx.Client, url: str, attempts: int = 4, delay: float = 15.0
) -> httpx.Response | None:
    """GET с повтором: сразу после деплоя CDN GitHub Pages может отдавать 404 несколько секунд."""
    for i in range(attempts):
        try:
            r = client.get(url, follow_redirects=True)
            if r.status_code == 200:
                return r
            logger.warning("GET %s → %s", url, r.status_code)
        except httpx.HTTPError as e:
            logger.warning("GET %s: %s", url, e.__class__.__name__)
        if i < attempts - 1:
            time.sleep(delay)
    return None


def _post(
    client: httpx.Client, ep: str, host: str, key: str, key_loc: str, urls: list[str]
) -> httpx.Response | None:
    payload = {"host": host, "key": key, "keyLocation": key_loc, "urlList": urls}
    try:
        return client.post(
            ep, json=payload, headers={"Content-Type": "application/json; charset=utf-8"}
        )
    except httpx.HTTPError as e:
        print(f"✗ {ep}: {e.__class__.__name__}")
        return None


def submit_one(cfg: Config, key: str, urls: list[str], client: httpx.Client, ep: str) -> bool:
    host = urlparse(cfg.site_url).netloc
    r = _post(client, ep, host, key, key_url(cfg, key), urls)
    if r is None:
        return False
    if r.status_code in OK_CODES:
        note = (
            " (ключ ждёт проверки, это нормально для первой отправки)"
            if r.status_code == 202
            else ""
        )
        print(f"✓ {ep}: HTTP {r.status_code}, URL: {len(urls)}{note}")
        return True
    print(f"✗ {ep}: HTTP {r.status_code} {r.text[:200]}")
    if r.status_code not in RETRY_CODES:
        return False
    # Повтор по каталогам: ключ-файл лежит в каждом каталоге со страницами (см. write_key)
    groups = group_by_dir(urls)
    print(f"↻ {ep}: повтор по каталогам, групп: {len(groups)}")
    good = 0
    fails = 0
    for d, group in groups.items():
        rr = _post(client, ep, host, key, f"{d}{key}.txt", group)
        if rr is not None and rr.status_code in OK_CODES:
            good += len(group)
            fails = 0
            continue
        fails += 1
        if rr is not None and rr.status_code == 429:
            print(f"✗ {ep}: HTTP 429, слишком часто; принято {good} из {len(urls)}")
            return False
        if rr is not None:
            print(f"  ✗ {d}: HTTP {rr.status_code} {rr.text[:120]}")
        if fails >= 3:  # не долбим поисковик, если подряд отказы: причина не в каталоге
            print(f"✗ {ep}: 3 отказа подряд, повтор по каталогам остановлен")
            return False
    print(f"{'✓' if good == len(urls) else '✗'} {ep} (по каталогам): принято {good} из {len(urls)}")
    return good == len(urls)


def submit(
    cfg: Config,
    key: str,
    urls: list[str],
    client: httpx.Client,
    endpoints: tuple[str, ...] = ENDPOINTS,
) -> bool:
    results = [submit_one(cfg, key, urls, client, ep) for ep in endpoints]
    return all(results)


def main(argv: list[str] | None = None, client: httpx.Client | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--write-key", action="store_true", help="записать файлы ключа в сборку (--site)"
    )
    ap.add_argument(
        "--submit", action="store_true", help="отправить URL из sitemap в Яндекс и Bing"
    )
    ap.add_argument("--site", default="_site", help="директория сборки для --write-key")
    ap.add_argument(
        "--sitemap", default=None, help="адрес или путь sitemap.xml (по умолчанию — живой)"
    )
    ap.add_argument(
        "--dry-run", action="store_true", help="показать, что отправится, ничего не слать"
    )
    ap.add_argument(
        "--since-days",
        type=int,
        default=None,
        help="отправлять только URL с lastmod за последние N дней",
    )
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")
    if not (args.write_key or args.submit):
        ap.print_help()
        return 2
    cfg = load_config()
    key = get_key()
    if not key:
        print(
            "::warning::IndexNow: ключ не задан (INDEXNOW_KEY или site/config.json → seo.indexnow_key) — пропуск"
        )
        return 0

    if args.write_key:
        n = write_key(Path(args.site), key)
        print(
            f"indexnow: ключ → {n} файлов (корень и каталоги страниц), адрес: {key_url(cfg, key)}"
        )

    if args.submit:
        http = client or httpx.Client(timeout=30)
        sm = args.sitemap or cfg.url("sitemap.xml")
        if sm.startswith("http"):
            r = _get(http, sm)
            xml = r.text if r is not None else ""
        else:
            xml = Path(sm).read_text(encoding="utf-8")
        if args.since_days is not None:
            all_urls = sitemap_urls(xml, cfg)
            urls = sitemap_urls(xml, cfg, since_days=args.since_days)
            if not all_urls:
                print(
                    "::error::IndexNow: не удалось получить URL из sitemap.xml (сайт ещё не задеплоен?)"
                )
                return 1
            if not urls:
                print(f"indexnow: нет обновлённых URL за последние {args.since_days} дн. — пропуск")
                return 0
        else:
            urls = sitemap_urls(xml, cfg)
            if not urls:
                print(
                    "::error::IndexNow: не удалось получить URL из sitemap.xml (сайт ещё не задеплоен?)"
                )
                return 1
        if not args.dry_run:
            r = _get(http, key_url(cfg, key))
            if r is None or r.text.strip() != key:
                print(
                    f"::error::IndexNow: файл ключа недоступен или не совпадает: {key_url(cfg, key)}"
                )
                return 1
        groups = group_by_dir(urls)
        print(f"indexnow: URL к отправке — {len(urls)}, каталогов — {len(groups)}")
        if args.dry_run:
            print("\n".join(urls[:5]) + ("\n…" if len(urls) > 5 else ""))
            return 0
        if not submit(cfg, key, urls, http):
            print(
                "::warning::IndexNow: не все адреса приняты (см. лог); сайт выложен, сборка не падает"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
