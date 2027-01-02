"""Мониторинг позиций: python -m seo rank --gsc файл.csv [--prev экспорт] [--keywords seo/keywords].

Позиции в поиске — данные Google Search Console (владелец сайта экспортирует CSV: Performance →
Export → «Top queries»/«Запросы»), движок их разбирает и сопоставляет с картой ключей. Прямой
парсинг выдачи без API движется против правил и блокируется — честные пути: GSC (бесплатно) и
SerpAPI (ключ SERPAPI_KEY, когда появится бюджет) — оба поддерживаются, оба опциональны.

Экспортировать CSV руками не обязательно: `--gsc api` (или `google`) забирает данные Search
Analytics API — сервисный аккаунт Google (ключ GSC_SA_JSON), подпись JWT RS256 через openssl,
снапшот seo/reports/gsc-api-<дата>.csv того же формата (модуль seo/gsc.py); `--gsc yandex` —
то же для Яндекса через API Вебмастера (токен YANDEX_WEBMASTER_TOKEN, модуль seo/ywm.py,
снапшот ywm-api-<дата>.csv, отчёт rank-yandex-<дата>.md). Без --prev в API-режиме динамика
считается к прошлому снапшоту того же источника — по крону ничего помнить не нужно.

SerpAPI-режим проверяет ключ В ЕГО ПОИСКОВИКЕ (движок выбирается по языку ключа):
  ru → Google + Яндекс (yandex.ru), en → Google, zh → Google + Baidu — так позиция имеет смысл
для той аудитории, которая реально ищет на этом языке. Яндекс и Baidu удваивают число вызовов
SerpAPI против одного Google — квоту бесплатного тарифа расходуем осознанно (limit 20 ключей).

Режимы:
  gsc      : разбор CSV-экспорта Search Console или API-снапшот (--gsc api|yandex: seo/gsc.py, seo/ywm.py) +
             динамика к прошлому экспорту (--prev) +
             покрытие: какие ключи из seo/keywords/*.json получают показы/клики, а какие ещё нет.
  serp     : прямой чек позиций по keywords-карте, если задан SERPAPI_KEY (бесплатного аналога
             нет; без ключа режим молча пропускается с пояснением в логе).

Выход: seo/reports/rank-<дата>.md — таблицы «ключ → показы/клики/CTR/позиция → дельта» и список
страниц, куда ведут клики; в CI кладётся артефактом.
"""

import argparse
import csv
import json
import logging
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from seo import gsc as gsc_api
from seo import ywm as ywm_api
from seo.config import Config
from seo.config import load as load_config

logger = logging.getLogger(__name__)

# --gsc <значение>: эти слова вместо пути к CSV — забрать данные по API (Google / Яндекс)
_API_SOURCES = {"api": "google", "google": "google", "yandex": "yandex"}

# Поисковик для чека позиций выбирается по языку ключа — аудитория ищет на «своём» движке
_SERP_ENGINES: dict[str, tuple[str, ...]] = {"ru": ("google", "yandex"), "en": ("google",), "zh": ("google", "baidu")}

# Заголовки экспорта GSC зависят от языка интерфейса: поддерживаем RU и EN
_COL_ALIASES = {
    "query": ("Запрос", "Query", "Top queries", "Запросы"),
    "impressions": ("Показы", "Impressions"),
    "clicks": ("Клики", "Clicks"),
    "ctr": ("CTR, %", "CTR", "CTR (%)"),
    "position": ("Позиция", "Position", "Средняя позиция", "Average position"),
}


def _fix_split_header(header: list[str]) -> list[str]:
    """Склейка шапки, разорванной запятой внутри заголовка: «CTR, %» без кавычек — это две колонки
    («CTR» и « %»). Данные при этом обычно НЕ разорваны — лечим только шапку."""
    fixed = list(header)
    for i in range(len(fixed) - 1):
        if fixed[i].strip() in {"CTR", "CTR (%)"} and fixed[i + 1].strip() in {"%", "%%"}:
            fixed[i] = f"{fixed[i].strip()}, {fixed[i + 1].strip()}"
            del fixed[i + 1]
            break
    return fixed


def _fix_split_row(row: list[str], header_len: int) -> list[str]:
    """Если строка разорвана там же (CTR = «4.4» + «%» в отдельных колонках) — склеиваем."""
    if len(row) == header_len:
        return row
    if len(row) == header_len + 1:
        for i in range(len(row) - 1):
            if row[i + 1].strip() in {"%", "%%"}:
                row = row[:i] + [row[i] + row[i + 1]] + row[i + 2 :]
                return row
    return row


def parse_gsc_csv(path: Path) -> list[dict[str, Any]]:
    """Экспорт Search Console → строки {query, impressions, clicks, ctr, position}."""
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        sample = f.read(4096)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        reader = csv.reader(f, dialect)
        header = next(reader, None)
        if not header:
            return rows
        # GSC-экспорт начинается с мусорной строки заголовка («Подробности о данных…») — ищем шапку
        while header and not any(alias in header for alias in _COL_ALIASES["query"]):
            header = next(reader, None)
        if not header:
            return rows
        header = _fix_split_header(header)
        idx: dict[str, int] = {}
        for key, aliases in _COL_ALIASES.items():
            for i, col in enumerate(header):
                if col.strip() in aliases:
                    idx[key] = i
                    break
        if "query" not in idx:
            return rows
        for raw in reader:
            if not raw:
                continue
            raw_fixed = _fix_split_row([c for c in raw], len(header))
            if len(raw_fixed) != len(header):
                continue
            try:
                rows.append(
                    {
                        "query": raw_fixed[idx["query"]].strip().lower(),
                        "impressions": int(float(raw_fixed[idx["impressions"]] or 0)) if "impressions" in idx else 0,
                        "clicks": int(float(raw_fixed[idx["clicks"]] or 0)) if "clicks" in idx else 0,
                        "ctr": float(str(raw_fixed[idx["ctr"]]).replace("%", "").replace(",", "."))
                        if "ctr" in idx
                        else 0.0,
                        "position": float(str(raw_fixed[idx["position"]]).replace(",", "."))
                        if "position" in idx
                        else 0.0,
                    }
                )
            except (ValueError, IndexError):
                continue
    rows.sort(key=lambda x: -x["clicks"])
    return rows


def delta(cur: float, prev: float) -> str:
    """Стрелка динамики позиции (меньше — лучше) или показов (больше — лучше)."""
    if not prev:
        return "new"
    diff = cur - prev
    return f"{diff:+g}"


def coverage(cfg: Config, gsc_rows: list[dict[str, Any]], keywords_dir: Path) -> list[dict[str, Any]]:
    """Как ключи из карты работают в поиске: показы есть/нет, позиция, целевая страница."""
    by_query = {r["query"]: r for r in gsc_rows}
    covered: list[dict[str, Any]] = []
    for lang in cfg.langs:
        p = keywords_dir / f"{lang}.json"
        if not p.is_file():
            continue
        for kw in json.loads(p.read_text(encoding="utf-8")):
            row = by_query.get(kw["phrase"].lower())
            covered.append(
                {
                    "phrase": kw["phrase"],
                    "lang": lang,
                    "page": kw["page"],
                    "score": kw["score"],
                    "impressions": row["impressions"] if row else 0,
                    "clicks": row["clicks"] if row else 0,
                    "position": row["position"] if row else None,
                }
            )
    covered.sort(key=lambda x: (-(x["impressions"]), x["phrase"]))
    return covered


def _serpapi_params(engine: str, phrase: str, key: str) -> dict[str, str]:
    """Параметры SerpAPI под конкретный поисковик (у Яндекса запрос — text, у остальных q)."""
    if engine == "yandex":
        return {"api_key": key, "engine": "yandex", "text": phrase, "domain": "yandex.ru", "num": 10}
    if engine == "baidu":
        return {"api_key": key, "engine": "baidu", "q": phrase, "num": 10}
    return {"api_key": key, "q": phrase, "num": 10}


def serp_check(cfg: Config, keywords_dir: Path, *, limit: int = 20) -> list[dict[str, Any]]:
    """Прямой чек позиций через SerpAPI (ключ SERPAPI_KEY); без ключа — пусто, не ошибка.
    Движок чека — по языку ключа: ru → Google+Яндекс, zh → Google+Baidu (см. _SERP_ENGINES)."""
    import os

    key = os.environ.get("SERPAPI_KEY", "").strip()
    if not key:
        logger.info("SERPAPI_KEY не задан — прямой чек позиций пропущен (данные берите из GSC)")
        return []
    out: list[dict[str, Any]] = []
    kws: list[dict[str, Any]] = []
    for lang in cfg.langs:
        p = keywords_dir / f"{lang}.json"
        if p.is_file():
            kws += json.loads(p.read_text(encoding="utf-8"))
    kws.sort(key=lambda k: -k["score"])
    with httpx.Client(timeout=30) as http:
        for kw in kws[:limit]:
            for engine in _SERP_ENGINES.get(kw["lang"], ("google",)):
                try:
                    r = http.get("https://serpapi.com/search.json", params=_serpapi_params(engine, kw["phrase"], key))
                    data = r.json()
                except (httpx.HTTPError, ValueError):
                    continue
                pos = 0
                for i, item in enumerate(data.get("organic_results", [])[:10], start=1):
                    if cfg.site_url.split("//")[1] in str(item.get("link", "")):
                        pos = i
                        break
                out.append({"phrase": kw["phrase"], "engine": engine, "position": pos or None})
    return out


def markdown(
    cfg: Config,
    gsc_rows: list[dict[str, Any]],
    prev_rows: list[dict[str, Any]],
    cov: list[dict[str, Any]],
    serp: list[dict[str, Any]],
) -> str:
    prev = {r["query"]: r for r in prev_rows}
    lines = [
        f"# Позиции и Search Console — {cfg.site_url}",
        f"*{date.today().isoformat()} · запросов в экспорте: {len(gsc_rows)} · ключей в карте: {len(cov)}*",
        "",
        "## Топ-20 запросов экспорта",
        "",
        "| Запрос | Показы | Клики | CTR, % | Позиция | Δ позиции |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for r in gsc_rows[:20]:
        p = prev.get(r["query"])
        d = "—" if not p else delta(r["position"], p["position"])
        lines.append(
            "| {q} | {imp} | {cl} | {ctr:.1f} | {pos:.1f} | {d} |".format(
                q=r["query"][:40], imp=r["impressions"], cl=r["clicks"], ctr=r["ctr"], pos=r["position"], d=d
            )
        )
    lines += ["", "## Карта ключей: как продвигаемся", ""]
    hit = [c for c in cov if c["impressions"]]
    miss = [c for c in cov if not c["impressions"]]
    if hit:
        lines += ["Ключи с показами (страница уже видна в поиске):", ""]
        lines += ["| Ключ | Страница | Показы | Клики | Позиция |", "|---|---|---:|---:|---:|"]
        for c in hit[:25]:
            lines.append(
                f"| {c['phrase'][:44]} | {c['page']} | {c['impressions']} | {c['clicks']} | {c['position']:.1f} |"
            )
    if miss:
        lines += ["", f"Ключи без показов ({len(miss)}, страница ещё не видна — усилить перелинковку/контент):", ""]
        lines += ["| Ключ | Страница | Оценка |", "|---|---|---:|"]
        for c in miss[:25]:
            lines.append(f"| {c['phrase'][:44]} | {c['page']} | {c['score']} |")
    if serp:
        lines += [
            "",
            "## Прямой чек (SerpAPI: Google + Яндекс/Baidu по языку ключа)",
            "",
            "| Запрос | Поисковик | Позиция в топ-10 |",
            "|---|---|---|",
        ]
        for s in serp:
            lines.append(f"| {s['phrase'][:44]} | {s['engine']} | {s['position'] if s['position'] else '—'} |")
    lines.append("")
    return "\n".join(lines)


def run(cfg: Config, gsc: Path, prev: Path | None, keywords_dir: Path, out_report: Path | None, days: int = 28) -> str:
    source = _API_SOURCES.get(str(gsc).lower())
    if source:  # --gsc api|google|yandex: снапшот по API без ручного экспорта
        gsc = (ywm_api if source == "yandex" else gsc_api).fetch(cfg, days=days)
        if prev is None:  # прошлый снапшот того же источника — динамика по крону без учёта дат
            prev = gsc_api.previous_snapshot(gsc)
            if prev:
                logger.info("rank: --prev не задан — динамика к %s", prev.name)
    rows = parse_gsc_csv(gsc)
    prev_rows = parse_gsc_csv(prev) if prev else []
    cov = coverage(cfg, rows, keywords_dir)
    serp = serp_check(cfg, keywords_dir)
    md = markdown(cfg, rows, prev_rows, cov, serp)
    if source == "yandex":  # шапку не меняем (report.py режет по ней), источник — второй строкой
        head, _, rest = md.partition("\n")
        md = f"{head}\nИсточник: Яндекс.Вебмастер (статистика по хосту целиком).\n{rest}"
    name = f"rank-yandex-{date.today().isoformat()}.md" if source == "yandex" else f"rank-{date.today().isoformat()}.md"
    out_report = out_report or gsc_api.REPORTS_DIR / name
    out_report.parent.mkdir(parents=True, exist_ok=True)
    out_report.write_text(md, encoding="utf-8")
    print(md)
    print(f"отчёт: {out_report}")
    return md


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--gsc",
        required=True,
        help="CSV-экспорт Search Console (Top queries), api/google — Search Console API, yandex — API Вебмастера",
    )
    parser.add_argument(
        "--prev", default=None, help="прошлый CSV для динамики (в API-режиме по умолчанию — прошлый снапшот)"
    )
    parser.add_argument("--keywords", default="seo/keywords", help="каталог карты ключей")
    parser.add_argument("--out", default=None, help="путь отчёта (по умолчанию seo/reports/rank-<дата>.md)")
    parser.add_argument(
        "--days", type=int, default=28, help="окно API-режима (--gsc api|yandex) в днях, по умолчанию 28"
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # логи httpx — шум для CLI
    run(
        load_config(),
        Path(args.gsc),
        Path(args.prev) if args.prev else None,
        Path(args.keywords),
        Path(args.out) if args.out else None,
        days=args.days,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
