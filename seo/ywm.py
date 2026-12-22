"""Яндекс.Вебмастер по API: python -m seo rank --gsc yandex [--days 28] — позиции в Яндексе.

Пара к seo/gsc.py (Google): тот же снапшот CSV, тот же разбор в rank, та же динамика через
прошлый снапшот (--prev подхватывается сам). Источник — метод API Вебмастера v4
search-queries/popular: топ запросов (до 3000, страницами по 500), по которым сайт показывался
в поиске Яндекса, с показами, кликами и средней позицией показа. API бесплатный, $0.

Настройка (один раз): oauth.yandex.ru → создать приложение с правом «Яндекс.Вебмастер:
получение информации о сайте» (webmaster:hostinfo) → получить OAuth-токен (живёт ~год) →
YANDEX_WEBMASTER_TOKEN. Токен — секрет: только окружение/секрет CI, в site/config.json его не
кладём (файл в git). Сайт должен быть добавлен и подтверждён в Вебмастере тем же аккаунтом.

Важно для сайтов на github.io: Вебмастер учитывает сайт целиком по хосту
(ale007xd.github.io), а не по папке проекта. Снапшот тогда содержит запросы всех проектов
этого хоста; покрытие картой ключей в rank от этого не страдает (чужие запросы просто не
совпадут с ключами), а суммы показов — общие на хост. Подтверждать права тоже нужно на хост
(корневая страница ale007xd.github.io). Свой домен снимает оба ограничения.

Хост выбирается автоматически по site_url из конфига (схема + домен); явно — переменной
YANDEX_WEBMASTER_HOST или site/config.json → seo.yandex_webmaster_host (host_id вида
https:example.com:443). Явный запрос `--gsc yandex` без токена — понятная ошибка, exit 1; все
ошибки, в т.ч. сетевые, — SystemExit одной строкой, без traceback.
"""

import logging
import os
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from seo.config import Config
from seo.gsc import seo_section, window, write_snapshot

logger = logging.getLogger(__name__)

_API = "https://api.webmaster.yandex.net/v4"
_PAGE = 500  # максимум limit у search-queries/popular
_MAX_ROWS = 3000  # API отдаёт не больше ТОП-3000 запросов
_DAYS_LAG = 3  # статистика Вебмастера тоже запаздывает на несколько дней
_PREFIX = "ywm-api"
_INDICATORS = ("TOTAL_SHOWS", "TOTAL_CLICKS", "AVG_SHOW_POSITION")


def _settings() -> tuple[str, str]:
    """Токен — только окружение (секрет); host_id — окружение сильнее site/config.json."""
    token = os.environ.get("YANDEX_WEBMASTER_TOKEN", "").strip()
    host = os.environ.get("YANDEX_WEBMASTER_HOST", str(seo_section().get("yandex_webmaster_host", "") or "")).strip()
    return token, host


def _get(http: httpx.Client, path: str, params: Any = None) -> dict[str, Any]:
    r = http.get(f"{_API}{path}", params=params)
    if r.status_code == 401:
        raise SystemExit("Яндекс.Вебмастер: токен недействителен или истёк — выпустите новый (YANDEX_WEBMASTER_TOKEN)")
    if r.status_code != 200:
        raise SystemExit(
            f"Яндекс.Вебмастер отклонил запрос {path.split('/hosts/')[0]}… ({r.status_code}): {r.text[:200]}"
        )
    return r.json()


def pick_host(hosts: list[dict[str, Any]], site_url: str) -> str | None:
    """host_id сайта из списка Вебмастера: совпадение схемы и домена с site_url, подтверждённые выше."""
    want = urlsplit(site_url)
    want_key = (want.scheme.lower(), (want.hostname or "").lower())
    matches = []
    for h in hosts:
        url = urlsplit(str(h.get("ascii_host_url") or h.get("unicode_host_url") or ""))
        if (url.scheme.lower(), (url.hostname or "").lower()) == want_key:
            matches.append(h)
    matches.sort(key=lambda h: not h.get("verified"))
    return str(matches[0]["host_id"]) if matches else None


def map_query(q: dict[str, Any]) -> dict[str, Any]:
    """Запрос API → словарь полей парсера CSV (CTR в процентах, позиция показа до 0.1)."""
    ind = q.get("indicators") or {}
    shows = int(round(float(ind.get("TOTAL_SHOWS") or 0)))
    clicks = int(round(float(ind.get("TOTAL_CLICKS") or 0)))
    return {
        "query": str(q.get("query_text", "")).strip().lower(),
        "impressions": shows,
        "clicks": clicks,
        "ctr": round(clicks * 100 / shows, 1) if shows else 0.0,
        "position": round(float(ind.get("AVG_SHOW_POSITION") or 0), 1),
    }


def _popular(http: httpx.Client, uid: str, host_id: str, start: str, end: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    path = f"/user/{uid}/hosts/{quote(host_id, safe='')}/search-queries/popular"
    for offset in range(0, _MAX_ROWS, _PAGE):
        params = [("order_by", "TOTAL_SHOWS"), *[("query_indicator", i) for i in _INDICATORS]]
        params += [("date_from", start), ("date_to", end), ("offset", offset), ("limit", _PAGE)]
        page = _get(http, path, params).get("queries") or []
        rows += [map_query(q) for q in page if q.get("query_text")]
        if len(page) < _PAGE:
            break
    return rows


def fetch(cfg: Config, *, days: int = 28) -> Path:
    """Снапшот запросов Яндекса за окно days → seo/reports/ywm-api-<дата>.csv (формат экспорта GSC)."""
    token, host_id = _settings()
    if not token:
        raise SystemExit(
            "нет токена Яндекс.Вебмастера: задайте YANDEX_WEBMASTER_TOKEN (OAuth, право webmaster:hostinfo) — "
            "см. seo/README.md (раздел «Окружение»)"
        )
    start, end = window(days, _DAYS_LAG)
    headers = {"Authorization": f"OAuth {token}"}
    try:
        with httpx.Client(timeout=30, headers=headers) as http:
            uid = str(_get(http, "/user")["user_id"])
            if not host_id:
                host_id = pick_host(_get(http, f"/user/{uid}/hosts").get("hosts") or [], cfg.site_url) or ""
            if not host_id:
                raise SystemExit(
                    f"в Яндекс.Вебмастере нет сайта для {cfg.site_url}: добавьте и подтвердите хост "
                    "(для github.io — корень хоста) или задайте YANDEX_WEBMASTER_HOST"
                )
            rows = _popular(http, uid, host_id, start.isoformat(), end.isoformat())
    except httpx.HTTPError as e:
        raise SystemExit(f"API Яндекс.Вебмастера недоступен ({type(e).__name__}): повторите позже") from None
    if not rows:
        raise SystemExit(
            f"за {start}…{end} показов в Яндексе нет: снимите окно шире или дайте Вебмастеру накопить данные"
        )
    out = write_snapshot(_PREFIX, rows)
    logger.info("yandex api: %d запросов (%s) за %s…%s → %s", len(rows), host_id, start, end, out)
    return out
