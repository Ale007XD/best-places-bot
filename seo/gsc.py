"""Search Console по API: python -m seo rank --gsc api [--days 28] — ручной экспорт CSV не нужен.

Владелец подтверждает сайт в Search Console (мета google-site-verification уже в конфиге),
создаёт в Google Cloud сервисный аккаунт и добавляет его e-mail в пользователи ресурса
(Настройки ресурса → «Пользователи и разрешения», право «Просмотр и анализ» достаточно). Дальше
модуль сам подписывает JWT (RS256) приватным ключом сервисного аккаунта, меняет его на
access-token и забирает поисковую аналитику: dimensions=query, до 25 000 строк на страницу,
пагинация startRow. Новых pip-зависимостей нет: подпись — openssl (dgst -sha256 -sign), HTTP —
httpx, как весь движок; в Windows openssl нет в PATH — задайте путь (GSC_OPENSSL_BIN или
seo.gsc_openssl_bin).

Источник ключа: переменная GSC_SA_JSON — путь к JSON-ключу ИЛИ сам JSON (значение начинается с
«{»: так секрет CI подставляется в окружение напрямую, без записи файла) — или site/config.json →
seo.gsc_sa_file (только путь: config.json лежит в git). Окружение сильнее конфига. Явный запрос
`--gsc api` без ключа завершается понятной ошибкой — это прямой запрос данных, а не амбиентный
режим (как SerpAPI без ключа, который молча пропускается). CSV-режим `--gsc файл.csv` не
меняется — полная обратная совместимость. Все ошибки (в т.ч. сетевые) — SystemExit одной
строкой, без traceback.

Выход — снапшот seo/reports/gsc-api-<дата>.csv в формате ручного экспорта GSC (шапка
Query,Impressions,Clicks,CTR,Position — те же псевдонимы колонок, что разбирает rank). Если
--prev не задан, rank сам берёт прошлый снапшот того же источника (previous_snapshot) —
динамика позиций по крону работает без ручного учёта дат. Снапшоты не секретны: это агрегаты
запросов, не данные людей. Учтите: API не отдаёт анонимизированные (редкие) запросы, поэтому
сумма показов в снапшоте меньше, чем в интерфейсе GSC, — это ожидаемо.

Хелперы write_snapshot / previous_snapshot общие с seo/ywm.py (Яндекс.Вебмастер).
"""

import base64
import csv
import json
import logging
import os
import subprocess
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from seo.config import ROOT, SITE_DIR, Config

logger = logging.getLogger(__name__)

REPORTS_DIR = ROOT / "seo" / "reports"
SNAPSHOT_HEADER = ("Query", "Impressions", "Clicks", "CTR", "Position")

_AUTH_URL = "https://oauth2.googleapis.com/token"
_SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
_QUERY_URL = "https://searchconsole.googleapis.com/webmasters/v3/sites/{site_url}/searchAnalytics/query"
_ROW_LIMIT = 25000  # максимум Search Analytics API на страницу
_MAX_PAGES = 4  # страховка пагинации: 4 × 25 000 строк этим сайтам хватит с запасом
_DAYS_LAG = 3  # данные GSC доходят с задержкой ~2–3 дня — окно заканчиваем заранее
_PREFIX = "gsc-api"


def seo_section() -> dict[str, Any]:
    """Раздел "seo" из site/config.json (пустой, если файла/раздела нет)."""
    try:
        return json.loads((SITE_DIR / "config.json").read_text(encoding="utf-8")).get("seo", {}) or {}
    except (OSError, ValueError):
        return {}


def window(days: int, lag: int) -> tuple[date, date]:
    """Окно [start, end] длиной days, заканчивающееся lag дней назад (данные консолей запаздывают)."""
    end = date.today() - timedelta(days=lag)
    return end - timedelta(days=max(1, days) - 1), end


def write_snapshot(prefix: str, rows: list[dict[str, Any]]) -> Path:
    """Строки {query, impressions, clicks, ctr(%), position} → seo/reports/<prefix>-<дата>.csv."""
    rows = sorted(rows, key=lambda r: (-r["clicks"], -r["impressions"], r["query"]))
    out = REPORTS_DIR / f"{prefix}-{date.today().isoformat()}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(SNAPSHOT_HEADER)
        for r in rows:
            writer.writerow([r["query"], r["impressions"], r["clicks"], r["ctr"], r["position"]])
    return out


def previous_snapshot(current: Path) -> Path | None:
    """Последний снапшот того же источника (gsc-api-* / ywm-api-*) старше текущего — для --prev."""
    prefix = current.name.rsplit("-", 3)[0]  # gsc-api-2026-12-21.csv → gsc-api
    older = sorted(p for p in current.parent.glob(f"{prefix}-????-??-??.csv") if p.name < current.name)
    return older[-1] if older else None


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _settings() -> tuple[str, str]:
    """Ключ (путь или JSON) и openssl: окружение сильнее site/config.json → seo.* (как весь движок)."""
    section = seo_section()
    sa = os.environ.get("GSC_SA_JSON", str(section.get("gsc_sa_file", "") or "")).strip()
    openssl_bin = os.environ.get("GSC_OPENSSL_BIN", str(section.get("gsc_openssl_bin", "") or "")).strip()
    return sa, openssl_bin or "openssl"


def _load_key(sa_ref: str) -> dict[str, Any]:
    """JSON-ключ сервисного аккаунта: сам JSON (секрет CI) или путь к файлу."""
    try:
        if sa_ref.startswith("{"):
            sa = json.loads(sa_ref)
            where = "GSC_SA_JSON"
        else:
            sa = json.loads(Path(sa_ref).expanduser().read_text(encoding="utf-8"))
            where = sa_ref
    except FileNotFoundError:
        raise SystemExit(f"файл ключа не найден: {sa_ref}") from None
    except ValueError:
        raise SystemExit("ключ сервисного аккаунта — не JSON (GSC_SA_JSON: путь к файлу или сам JSON)") from None
    for field in ("client_email", "private_key"):
        if not isinstance(sa, dict) or field not in sa:
            raise SystemExit(f"{where}: это не JSON-ключ сервисного аккаунта Google (нет поля {field})")
    return sa


def _jwt(sa: dict[str, Any], openssl_bin: str) -> str:
    """RS256-JWT сервисного аккаунта. Подпись — openssl без новых pip-зависимостей; ключ живёт во
    временном каталоге (0700) только время подписи и стирается вместе с каталогом."""
    now = int(time.time())
    claims = {"iss": sa["client_email"], "scope": _SCOPE, "aud": _AUTH_URL, "iat": now, "exp": now + 3600}
    header = {"alg": "RS256", "typ": "JWT"}
    signing_input = ".".join(_b64url(json.dumps(part).encode()) for part in (header, claims))
    with tempfile.TemporaryDirectory() as tmp:
        key_path = Path(tmp) / "sa.key"
        key_path.write_bytes(str(sa["private_key"]).encode())
        try:
            proc = subprocess.run(
                [openssl_bin, "dgst", "-sha256", "-sign", str(key_path)],
                input=signing_input.encode(),
                capture_output=True,
                check=False,
            )
        except FileNotFoundError:
            raise SystemExit(
                f"openssl не найден ({openssl_bin!r}): задайте путь (GSC_OPENSSL_BIN или "
                "site/config.json → seo.gsc_openssl_bin) или запускайте в Linux/CI/Docker"
            ) from None
    if proc.returncode != 0:
        err = proc.stderr.decode(errors="replace")[:200]
        raise SystemExit(f"openssl не подписал JWT ключом сервисного аккаунта: {err}")
    return f"{signing_input}.{_b64url(proc.stdout)}"


def _token(http: httpx.Client, jwt: str) -> str:
    grant = {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": jwt}
    r = http.post(_AUTH_URL, data=grant)
    if r.status_code != 200:
        raise SystemExit(f"Google не выдал access-token ({r.status_code}): {r.text[:200]}")
    return str(r.json()["access_token"])


def _map_row(row: dict[str, Any]) -> dict[str, Any]:
    """Строка API → словарь полей парсера CSV: CTR из доли (0.05) в проценты (5.0), как в экспорте."""
    return {
        "query": str(row["keys"][0]).strip().lower(),
        "impressions": int(row.get("impressions", 0)),
        "clicks": int(row.get("clicks", 0)),
        "ctr": round(float(row.get("ctr", 0)) * 100, 1),
        "position": round(float(row.get("position", 0)), 1),
    }


def _query(http: httpx.Client, token: str, site_url: str, start: str, end: str) -> list[dict[str, Any]]:
    """Аналитика по запросам. Ресурс-префикс GSC обычно записан с хвостовым / — пробуем его
    первым, затем как в конфиге; страницы по 25 000 строк до исчерпания выборки."""
    headers = {"Authorization": f"Bearer {token}"}
    last_err = ""
    base = site_url.rstrip("/")
    for cand in (base + "/", base):
        rows: list[dict[str, Any]] = []
        start_row = 0
        for _ in range(_MAX_PAGES):
            body = {
                "startDate": start,
                "endDate": end,
                "dimensions": ["query"],
                "rowLimit": _ROW_LIMIT,
                "startRow": start_row,
                "aggregationType": "auto",
            }
            r = http.post(_QUERY_URL.format(site_url=quote(cand, safe="")), headers=headers, json=body)
            if r.status_code in (403, 404):  # не тот вариант имени ресурса — пробуем другой
                last_err = r.text[:200]
                logger.info("gsc api: ресурс %s не ответил (%s) — пробуем другую запись", cand, r.status_code)
                break
            if r.status_code != 200:
                raise SystemExit(f"Search Console API отклонила запрос ({r.status_code}): {r.text[:200]}")
            page = r.json().get("rows", [])
            rows += [_map_row(row) for row in page]
            if len(page) < _ROW_LIMIT:
                return rows
            start_row += _ROW_LIMIT
        if rows:  # кандидат отвечал, но страниц больше страховочного лимита — отдаём что есть
            logger.warning("gsc api: больше %d страниц — взяли первые %d строк", _MAX_PAGES, len(rows))
            return rows
    raise SystemExit(
        f"Search Console не отдала ресурс {site_url} (последняя ошибка: {last_err or 'нет ответа'}). "
        "Проверьте: сайт добавлен в GSC именно с этим префиксом, e-mail сервисного аккаунта "
        "добавлен в пользователи ресурса с правом чтения, ключ свежий"
    )


def fetch(cfg: Config, *, days: int = 28) -> Path:
    """Снапшот поисковой аналитики Google за окно days (по умолчанию 28, как вкладка GSC) → CSV в
    seo/reports. rank() дальше работает со снапшотом как с обычным экспортом."""
    sa_ref, openssl_bin = _settings()
    if not sa_ref:
        raise SystemExit(
            "нет ключа сервисного аккаунта Google: задайте GSC_SA_JSON (путь к JSON-ключу или сам JSON) "
            "или site/config.json → seo.gsc_sa_file — см. seo/README.md (раздел «Окружение»)"
        )
    sa = _load_key(sa_ref)
    start, end = window(days, _DAYS_LAG)
    try:
        with httpx.Client(timeout=30) as http:
            token = _token(http, _jwt(sa, openssl_bin))
            rows = _query(http, token, cfg.site_url, start.isoformat(), end.isoformat())
    except httpx.HTTPError as e:
        raise SystemExit(f"Search Console API недоступна ({type(e).__name__}): повторите позже") from None
    if not rows:
        raise SystemExit(f"за {start}…{end} показов нет: снимите окно шире (--days 90) или дайте GSC накопить данные")
    out = write_snapshot(_PREFIX, rows)
    logger.info("gsc api: %d запросов за %s…%s → %s", len(rows), start, end, out)
    return out
