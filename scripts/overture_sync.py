# scripts/overture_sync.py
"""
Выжимка Overture Maps Places → локальная SQLite-база бота (провайдер overture).

Overture Maps Places (theme=places) — ~99 млн POI, лицензия CDLA Permissive 2.0:
хранить, кэшировать и комбинировать с другими источниками разрешено (в отличие от
Foursquare). Рейтингов и часов работы в Overture нет — это базовый слой, как
Geoapify/Overpass, только локальный: без ключей, квот и сети.

Релизы выходят ежемесячно (GeoParquet, S3 us-west-2, анонимный доступ). Файлы релиза
географически партиционированы: регион Вьетнам+Таиланд лежит в 4 файлах из 16 —
фильтр по bbox заставляет DuckDB читать только нужные колонки и row groups.

Запуск (в месяц после релиза, ~16 числа):
  python -m scripts.overture_sync                          # свежий релиз, VN+TH, conf >= 0.7
  python -m scripts.overture_sync --release 2026-12-16.0    # конкретный релиз
  python -m scripts.overture_sync --min-confidence 0.8     # строже порог
  python -m scripts.overture_sync --report-only             # отчёт по городам из готовой БД
  python -m scripts.overture_sync --report-only --live     # + живой подсчёт OSM по bbox

Зависимости: pip install duckdb (расширение httpfs ставится само). Времени ~3–10 мин
(сетевые чтения из us-west-2), память — до 1,5 ГБ (лимит duckdb задаётся флагом).

Артефакты:
  bot/data/overture_places.db        — база провайдера (подключается ботом без сети);
  .cache/overture-<release>.parquet  — сырая выжимка (conf >= 0.5), из неё строится БД
                                       и считаются пороги в отчёте; переиспользуется;
  bot/data/overture_report.json      — отчёт полноты по городам (числа для решений).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

LOG = logging.getLogger("overture_sync")

S3_BUCKET = "overturemaps-us-west-2"
S3_BASE = f"https://{S3_BUCKET}.s3.us-west-2.amazonaws.com"
PLACES_PREFIX = "theme=places/type=place/"

DB_PATH = ROOT / "bot" / "data" / "overture_places.db"
RAW_DIR = ROOT / ".cache"
REPORT_PATH = ROOT / "bot" / "data" / "overture_report.json"
EXPANSION_PATH = ROOT / "bot" / "data" / "expansion_cities.json"

# basic_category Overture → метка типа как у Overpass/Geoapify (по ней работает
# classify_kind и серверный фильтр kind у адаптера).
FOOD_CATEGORIES: dict[str, str] = {
    "restaurant": "Restaurant",
    "fast_food_restaurant": "Fast food",
    "casual_eatery": "Restaurant",
    "food_court": "Food court",
    "food_truck_stand": "Fast food",
    "cafe": "Café",
    "coffee_shop": "Café",
    "non_alcoholic_beverage_venue": "Café",
    "smoothie_juice_bar": "Café",
    "bar": "Bar",
    "alcoholic_beverage_venue": "Bar",
    "brewery": "Bar",
    "pub": "Bar",          # в VN+TH пока не встречается — на случай будущих релизов
    "ice_cream_shop": "Café",
}

# Прямоугольники регионов (не полигоны: лишние км² Камбоджи/Лаоса безвредны —
# поиск в рантайме идёт по радиусу, а база остаётся маленькой).
REGIONS: dict[str, tuple[float, float, float, float]] = {
    "vn": (102.1, 8.3, 109.7, 23.5),   # включая Фукуок и весь юг
    "th": (97.3, 5.6, 105.8, 20.6),    # включая Пхукет и Чиангмай
}

# Города гайдов сайта — для отчёта полноты (в expansion_cities.json их нет).
MAJOR_CITY_BOXES: dict[str, tuple[float, float, float, float]] = {
    "ho_chi_minh": (10.32, 106.55, 10.96, 107.05),
    "hanoi": (20.95, 105.75, 21.10, 106.05),
    "bangkok": (13.55, 100.45, 13.95, 100.95),
    "chiang_mai": (18.72, 98.92, 19.00, 99.05),
    "da_lat": (11.85, 108.38, 11.99, 108.50),
    "hoi_an": (15.85, 108.20, 15.95, 108.39),
}

RAW_MIN_CONFIDENCE = 0.5  # ниже — мусор; сырые данные в отчёте нарезаются порогами
DEFAULT_MIN_CONFIDENCE = 0.75  # баланс полноты и отсева закрытых точек в ЮВА (0.7–0.8)

# Несуществующие места: operating_status выше не встречается у живых заведений.
_CLOSED_STATUSES = ("CLOSED", "PERMANENTLY_CLOSED")


def _s3_list(prefix: str) -> list[str]:
    """Анонимный листинг S3 (ListObjectsV2) без boto3/ключей."""
    keys: list[str] = []
    token: str | None = None
    while True:
        url = f"{S3_BASE}/?list-type=2&prefix={urllib.parse.quote(prefix)}"
        if token:
            url += "&continuation-token=" + urllib.parse.quote(token)
        with urllib.request.urlopen(url, timeout=30) as r:
            data = r.read().decode()
        import re

        keys += re.findall(r"<Key>(.*?)</Key>", data)
        m = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", data)
        if not m:
            return keys
        token = m.group(1)


def latest_release() -> str:
    """Самый свежий релиз вида 2026-12-16.0."""
    import re

    url = f"{S3_BASE}/?list-type=2&prefix=release/&delimiter=/"
    with urllib.request.urlopen(url, timeout=30) as r:
        data = r.read().decode()
    releases = re.findall(r"<Prefix>release/([\d-]+\.0)/</Prefix>", data)
    if not releases:
        raise RuntimeError("S3 не вернул список релизов Overture")
    return sorted(releases)[-1]


def _region_predicate(regions: list[str]) -> str:
    parts = []
    for code in regions:
        w, s, e, n = REGIONS[code]
        parts.append(f"(bbox.xmin BETWEEN {w} AND {e} AND bbox.ymin BETWEEN {s} AND {n})")
    return " OR ".join(parts)


def _connect(threads: int, memory_limit: str) -> Any:
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")
    con.execute("INSTALL spatial; LOAD spatial;")
    con.execute("SET s3_region='us-west-2';")
    con.execute(f"SET threads={threads};")
    con.execute(f"SET memory_limit='{memory_limit}';")
    con.execute("SET preserve_insertion_order=false;")
    RAW_DIR.mkdir(exist_ok=True)
    con.execute(f"SET temp_directory='{RAW_DIR}';")
    return con


def extract_raw(
    release: str,
    regions: list[str],
    raw_path: Path,
    threads: int,
    memory_limit: str,
) -> int:
    """S3 → сырой parquet (еда, conf >= 0.5, всё, что нужно отчёту)."""
    keys = _s3_list(f"release/{release}/{PLACES_PREFIX}")
    if not keys:
        raise RuntimeError(f"В релизе {release} нет файлов places")
    files = [f"s3://{S3_BUCKET}/{k}" for k in keys]
    LOG.info("Релиз %s: %s файлов, %s", release, len(files), ", ".join(regions))

    cats = ", ".join(f"'{c}'" for c in FOOD_CATEGORIES)
    con = _connect(threads, memory_limit)
    t0 = time.time()
    con.execute(f"""
        COPY (
            SELECT
                id,
                names."primary"       AS name,
                ST_Y(geometry)        AS lat,
                ST_X(geometry)        AS lng,
                basic_category,
                taxonomy."primary"    AS subtype,
                confidence,
                operating_status,
                addresses[1].freeform AS address,
                addresses[1].locality AS locality
            FROM read_parquet({json.dumps(files)})
            WHERE ({_region_predicate(regions)})
              AND basic_category IN ({cats})
              AND confidence >= {RAW_MIN_CONFIDENCE}
        ) TO '{raw_path}' (FORMAT PARQUET, COMPRESSION ZSTD)
    """)
    n = con.execute(f"SELECT count(*) FROM read_parquet('{raw_path}')").fetchone()[0]
    LOG.info("Сырая выжимка: %s строк за %.1f с → %s", n, time.time() - t0, raw_path)
    return int(n)


def build_sqlite(raw_path: Path, out_db: Path, min_confidence: float, release: str, regions: list[str]) -> int:
    """Сырой parquet → SQLite для бота (tmp-файл + атомарная замена, без остановки бота)."""
    con = _connect(threads=4, memory_limit="1GB")
    src = con.execute(f"""
        SELECT id, name, lat, lng,
               CASE basic_category {' '.join(f"WHEN '{k}' THEN '{v}'" for k, v in FOOD_CATEGORIES.items())} END,
               subtype, confidence, address, locality
        FROM read_parquet('{raw_path}')
        WHERE confidence >= {min_confidence}
          AND coalesce(upper(operating_status), '') NOT IN ({', '.join(f"'{s}'" for s in _CLOSED_STATUSES)})
        ORDER BY id
    """)
    tmp = out_db.with_suffix(".db.tmp")
    if tmp.exists():
        tmp.unlink()
    db = sqlite3.connect(tmp)
    db.executescript(
        """
        PRAGMA journal_mode=OFF;
        PRAGMA synchronous=OFF;
        CREATE TABLE places (
            id         TEXT PRIMARY KEY,
            name       TEXT,
            lat        REAL NOT NULL,
            lng        REAL NOT NULL,
            category   TEXT NOT NULL,   -- метка типа: Café / Restaurant / Bar / Fast food / Food court
            subtype    TEXT,            -- taxonomy Overture: japanese_restaurant, dessert_shop…
            confidence REAL,
            address    TEXT,            -- addresses[1].freeform
            locality   TEXT             -- addresses[1].locality
        );
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE INDEX idx_places_geo ON places (lat, lng);
        CREATE INDEX idx_places_cat ON places (category);
        """
    )
    total = 0
    t0 = time.time()
    while True:
        rows = src.fetchmany(50_000)
        if not rows:
            break
        db.executemany(
            "INSERT OR IGNORE INTO places VALUES (?,?,?,?,?,?,?,?,?)", rows
        )
        total += len(rows)
    db.executemany(
        "INSERT OR REPLACE INTO meta VALUES (?,?)",
        [
            ("release", release),
            ("generated_utc", datetime.now(UTC).isoformat(timespec="seconds")),
            ("regions", ",".join(regions)),
            ("min_confidence", str(min_confidence)),
            ("rows", str(total)),
            ("categories", ",".join(sorted(FOOD_CATEGORIES))),
        ],
    )
    db.execute("ANALYZE")
    db.commit()
    db.close()
    os.replace(tmp, out_db)
    LOG.info("SQLite: %s строк за %.1f с → %s (%.1f МБ)", total, time.time() - t0, out_db, out_db.stat().st_size / 1e6)
    return total


def _load_expansion_cities() -> dict[str, dict[str, Any]]:
    if not EXPANSION_PATH.exists():
        return {}
    return json.loads(EXPANSION_PATH.read_text(encoding="utf-8")).get("cities") or {}


def live_osm_food_count(bbox: tuple[float, float, float, float], timeout: float = 30.0) -> int | None:
    """Живой подсчёт food-POI в bbox через первое зеркало Overpass (как city_audit --live)."""
    s, w, n, e = bbox
    query = (
        "[out:json][timeout:25][maxsize:67108864];"
        f'(nwr["amenity"~"^(restaurant|cafe|bar|pub|fast_food)$"]({s},{w},{n},{e}););'
        "out count;"
    )
    urls = [u for u in (os.getenv("OVERPASS_URL") or "https://overpass.private.coffee/api/interpreter").split(",") if u]
    for url in urls:
        try:
            req = urllib.request.Request(url, data=f"data={query}".encode(), method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                els = json.loads(r.read()).get("elements") or []
                if els:
                    return int((els[0].get("tags") or {}).get("total", 0))
        except Exception as e:  # noqa: BLE001
            LOG.warning("Overpass %s: %s", url, type(e).__name__)
    return None


def make_report(raw_path: Path | None, db_path: Path, live: bool) -> dict[str, Any]:
    """Полнота по городам: Overture по порогам против OSM-базelines и живого OSM."""
    thresholds = (0.5, 0.6, 0.7, 0.8, 0.9)
    cities: dict[str, tuple[float, float, float, float]] = {}
    for cid, cfg in _load_expansion_cities().items():
        s, w, n, e = cfg["bbox"]
        cities[cid] = (s, w, n, e)
    cities.update(MAJOR_CITY_BOXES)

    con = _connect(threads=4, memory_limit="1GB")
    raw = f"read_parquet('{raw_path}')" if raw_path and raw_path.exists() else None
    rows_out: list[dict[str, Any]] = []
    for cid, (s, w, n, e) in cities.items():
        box = f"lat BETWEEN {s} AND {n} AND lng BETWEEN {w} AND {e}"
        entry: dict[str, Any] = {"city": cid}
        if raw:
            # пороги одним запросом + доли мест с названием и адресом
            sel = ", ".join(f"count(*) FILTER (WHERE confidence >= {t})" for t in thresholds)
            entry["thresholds"] = dict(
                zip(thresholds, con.execute(f"SELECT {sel} FROM {raw} WHERE {box}").fetchone(), strict=True)
            )
            entry["named_pct"] = con.execute(
                f"SELECT 100.0 * count(name) / count(*) FROM {raw} WHERE {box}"
            ).fetchone()[0]
            entry["address_pct"] = con.execute(
                f"SELECT 100.0 * count(address) / count(*) FROM {raw} WHERE {box}"
            ).fetchone()[0]
        # число в РАБОЧЕЙ базе (порог сборки уже применён)
        try:
            lite = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            entry["db"] = lite.execute(
                f"SELECT count(*) FROM places WHERE {box}"
            ).fetchone()[0]
            lite.close()
        except sqlite3.Error:
            entry["db"] = None
        # OSM: baseline из expansion_cities.json и/или живой замер
        cfg = _load_expansion_cities().get(cid) or {}
        entry["osm_baseline"] = (cfg.get("osm_baseline") or {}).get("food_total")
        if live:
            entry["osm_live"] = live_osm_food_count((s, w, n, e))
            time.sleep(1.0)  # вежливость к публичным зеркалам
        rows_out.append(entry)

    report: dict[str, Any] = {
        "generated_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "regions": sorted(REGIONS),
        "cities": rows_out,
    }
    if raw:
        report["category_dist"] = [
            {"basic_category": c, "n": n}
            for c, n in con.execute(
                f"SELECT basic_category, count(*) n FROM {raw} GROUP BY 1 ORDER BY 2 DESC"
            ).fetchall()
        ]
        report["operating_status_dist"] = [
            {"status": s, "n": n}
            for s, n in con.execute(
                f"SELECT coalesce(operating_status, '· (null)'), count(*) n FROM {raw} GROUP BY 1 ORDER BY 2 DESC"
            ).fetchall()
        ]
    return report


def print_report(report: dict[str, Any]) -> None:
    cities = report["cities"]
    have_live = any("osm_live" in c and c["osm_live"] is not None for c in cities)
    print(f"\n{'Город':<13} {'OSM баз.':>9} {'OVR≥.5':>8} {'OVR≥.6':>8} {'OVR≥.7':>8} {'OVR≥.8':>8} {'БД':>6} {'имя%':>6} {'адр%':>6}", end="")
    if have_live:
        print(f" {'OSM live':>9}", end="")
    print("  OVR7/OSM")
    print("-" * (100 if have_live else 88))
    for c in cities:
        t = c.get("thresholds") or {}
        osm = c.get("osm_baseline") or c.get("osm_live") or 0
        ratio = f"{t.get(0.7, 0) / osm:6.2f}" if osm else "   —  "
        line = (
            f"{c['city']:<13} {c.get('osm_baseline') or '—':>9} "
            f"{t.get(0.5, '—'):>8} {t.get(0.6, '—'):>8} {t.get(0.7, '—'):>8} {t.get(0.8, '—'):>8} "
            f"{c.get('db') if c.get('db') is not None else '—':>6} "
            f"{c.get('named_pct', 0):>6.1f} {c.get('address_pct', 0):>6.1f}"
        )
        if have_live:
            live = c.get("osm_live")
            line += f" {live if live is not None else '—':>9}"
        print(line + f" {ratio}")
    if report.get("category_dist"):
        print("\nКатегории Overture в регионе (топ-15):")
        for row in report["category_dist"][:15]:
            print(f"  {row['n']:>9}  {row['basic_category']}")
    if report.get("operating_status_dist"):
        print("\noperating_status:")
        for row in report["operating_status_dist"][:8]:
            print(f"  {row['n']:>9}  {row['status']}")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--release", default="auto", help="релиз Overture (по умолчанию самый свежий)")
    p.add_argument("--regions", default="vn,th", help="регионы через запятую: vn, th")
    p.add_argument("--min-confidence", type=float, default=DEFAULT_MIN_CONFIDENCE, help="порог БД провайдера")
    p.add_argument("--out", default=str(DB_PATH), help="путь к SQLite-базе")
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--memory-limit", default="1536MB", help="лимит памяти duckdb")
    p.add_argument("--reuse-raw", action="store_true", help="не скачивать заново, если сырой parquet есть")
    p.add_argument("--report-only", action="store_true", help="только отчёт по готовой БД/кэшу")
    p.add_argument("--live", action="store_true", help="живой подсчёт OSM по bbox (Overpass)")
    args = p.parse_args()

    regions = [r.strip().lower() for r in args.regions.split(",") if r.strip()]
    unknown = [r for r in regions if r not in REGIONS]
    if unknown:
        p.error(f"неизвестные регионы: {unknown}; доступно: {', '.join(REGIONS)}")
    out_db = Path(args.out)
    raw_path: Path | None = None

    if not args.report_only:
        release = latest_release() if args.release == "auto" else args.release
        raw_path = RAW_DIR / f"overture-{release}.parquet"
        if args.reuse_raw and raw_path.exists():
            LOG.info("Переиспользую сырую выжимку %s", raw_path)
        else:
            extract_raw(release, regions, raw_path, args.threads, args.memory_limit)
        build_sqlite(raw_path, out_db, args.min_confidence, release, regions)
    elif not args.reuse_raw and any(RAW_DIR.glob("overture-*.parquet")):
        # пороги по confidence считаем из сырой выжимки, если она ещё в кэше
        raw_path = sorted(RAW_DIR.glob("overture-*.parquet"))[-1]
        LOG.info("Отчёт по сырой выжимке %s", raw_path)

    report = make_report(raw_path, out_db, args.live)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print_report(report)
    LOG.info("Отчёт: %s", REPORT_PATH)


if __name__ == "__main__":
    main()
