"""IndexNow: сообщить Яндексу и Bing об адресах сайта без Вебмастера (ключ-файл вместо подтверждения прав).

    python -m seo indexnow --write-key --site _site     # при сборке: кладёт <ключ>.txt в корень сборки
    python -m seo indexnow --submit [--dry-run]         # после деплоя: отправляет URL из живого sitemap.xml

Ключ — любая строка из a-z A-Z 0-9 - длиной 8–128; он публичный по замыслу протокола (лежит файлом на
сайте), не секрет. Источник: переменная INDEXNOW_KEY или site/config.json → seo.indexnow_key.
Сайт живёт в подкаталоге github.io (/best-places-bot/), поэтому файл ключа лежит там же, а в каждом
запросе передаётся keyLocation; по правилам протокола такой ключ годится только для URL этого каталога.
Google IndexNow не поддерживает. Отправка не гарантирует индексацию — это только уведомление.
"""

import argparse
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

from seo.config import SITE_DIR, Config
from seo.config import load as load_config

logger = logging.getLogger(__name__)

KEY_RE = re.compile(r"[A-Za-z0-9-]{8,128}")
ENDPOINTS = ("https://yandex.com/indexnow", "https://www.bing.com/indexnow")
OK_CODES = (200, 202)  # 202 — ключ ждёт проверки поисковиком, повторная отправка позже подтвердит


def get_key() -> str:
    key = os.environ.get("INDEXNOW_KEY", "").strip()
    if not key:
        try:
            section = json.loads((SITE_DIR / "config.json").read_text(encoding="utf-8")).get("seo", {})
            key = str(section.get("indexnow_key", "") or "").strip()
        except (ValueError, OSError):
            key = ""
    return key if KEY_RE.fullmatch(key) else ""


def key_url(cfg: Config, key: str) -> str:
    return cfg.url(f"{key}.txt")


def write_key(cfg: Config, site: Path, key: str) -> Path:
    path = site / f"{key}.txt"
    path.write_text(key, encoding="utf-8")
    return path


def sitemap_urls(xml: str, cfg: Config) -> list[str]:
    """URL из sitemap, только в каталоге ключа (иначе поисковик отклонит весь запрос)."""
    prefix = cfg.site_url + "/"
    seen: dict[str, None] = {}
    for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml):
        if loc.startswith(prefix):
            seen[loc] = None
    return list(seen)


def _get(client: httpx.Client, url: str, attempts: int = 4, delay: float = 15.0) -> httpx.Response | None:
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


def submit(cfg: Config, key: str, urls: list[str], client: httpx.Client, endpoints: tuple[str, ...] = ENDPOINTS) -> bool:
    payload = {
        "host": urlparse(cfg.site_url).netloc,
        "key": key,
        "keyLocation": key_url(cfg, key),
        "urlList": urls,
    }
    ok = True
    for ep in endpoints:
        try:
            r = client.post(ep, json=payload, headers={"Content-Type": "application/json; charset=utf-8"})
        except httpx.HTTPError as e:
            print(f"✗ {ep}: {e.__class__.__name__}")
            ok = False
            continue
        good = r.status_code in OK_CODES
        note = " (ключ ждёт проверки, это нормально для первой отправки)" if r.status_code == 202 else ""
        print(f"{'✓' if good else '✗'} {ep}: HTTP {r.status_code}{note}" + ("" if good else f" {r.text[:200]}"))
        ok = ok and good
    return ok


def main(argv: list[str] | None = None, client: httpx.Client | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--write-key", action="store_true", help="записать файл ключа в корень сборки (--site)")
    ap.add_argument("--submit", action="store_true", help="отправить URL из sitemap в Яндекс и Bing")
    ap.add_argument("--site", default="_site", help="директория сборки для --write-key")
    ap.add_argument("--sitemap", default=None, help="адрес или путь sitemap.xml (по умолчанию — живой)")
    ap.add_argument("--dry-run", action="store_true", help="показать, что отправится, ничего не слать")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")
    if not (args.write_key or args.submit):
        ap.print_help()
        return 2
    cfg = load_config()
    key = get_key()
    if not key:
        print("::warning::IndexNow: ключ не задан (INDEXNOW_KEY или site/config.json → seo.indexnow_key) — пропуск")
        return 0

    if args.write_key:
        p = write_key(cfg, Path(args.site), key)
        print(f"indexnow: ключ → {p} (адрес: {key_url(cfg, key)})")

    if args.submit:
        http = client or httpx.Client(timeout=30)
        sm = args.sitemap or cfg.url("sitemap.xml")
        if sm.startswith("http"):
            r = _get(http, sm)
            xml = r.text if r is not None else ""
        else:
            xml = Path(sm).read_text(encoding="utf-8")
        urls = sitemap_urls(xml, cfg)
        if not urls:
            print("::error::IndexNow: не удалось получить URL из sitemap.xml (сайт ещё не задеплоен?)")
            return 1
        if not args.dry_run:
            r = _get(http, key_url(cfg, key))
            if r is None or r.text.strip() != key:
                print(f"::error::IndexNow: файл ключа недоступен или не совпадает: {key_url(cfg, key)}")
                return 1
        print(f"indexnow: URL к отправке — {len(urls)}")
        if args.dry_run:
            print("\n".join(urls[:5]) + ("\n…" if len(urls) > 5 else ""))
            return 0
        return 0 if submit(cfg, key, urls, http) else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
