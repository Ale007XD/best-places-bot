"""python -m scripts.test_overture — провайдер Overture (локальная SQLite): без сети.

Проверяет: формат места как у OSM-провайдеров (rating=None, source=overture), радиус и
категории (kind), сортировка по расстоянию, лимит, отсутствие базы → None (цепочка
переходит дальше), встройку в оркестратор: кэш по ячейке с отдельным ключом провайдера,
один запрос = один провайдер (Geoapify не вызывается, пока хватает Overture), изоляция
кэша между провайдерами, used_osm=False, атрибуция, лимит для truncated.
Запуск: BOT_TOKEN=x FSQ_API_KEY=x python -m scripts.test_overture
"""

import asyncio
import logging
import sqlite3
import tempfile
from pathlib import Path

import fakeredis.aioredis as fakeredis

from bot.config import settings
from bot.utils import overture_api as ovr
from bot.utils import places_service as ps
from bot.utils.attribution import attribution
from bot.utils.querytools import classify_kind
from bot.utils.venue_filter import drop_non_food

LAT, LON = 10.77690, 106.70090  # центр ячейки 10.777 / 106.701 (как в test_providers)

# Смещения по широте: 1° ≈ 111 320 м (долгота не меняется — расстояния считаются чисто)
FIXTURE = [
    # (id, name, dlat_m, category, subtype, address, locality)
    ("ovr:1", "Café A",        20, "Café",      "cafe",               "12 Lê Lợi", "Quận 1"),
    ("ovr:2", "Café B",        50, "Café",      "coffee_shop",        "14 Lê Lợi", "Quận 1"),
    ("ovr:3", "Café C",        90, "Café",      "dessert_shop",       "16 Lê Lợi", "Quận 1"),
    ("ovr:4", None,            30, "Café",      "cafe",               None,        None),
    ("ovr:5", "Ресторан Е",   150, "Restaurant","russian_restaurant",  "5 Trần Hưng Đạo", "Quận 1"),
    ("ovr:6", "Bánh Mì F",    300, "Fast food", "sandwich_shop",      "7 Trần Hưng Đạo", "Quận 1"),
    ("ovr:7", "Bar G",        400, "Bar",       "cocktail_bar",       "9 Trần Hưng Đạo", "Quận 1"),
    ("ovr:8", "Далеко H",    2200, "Café",      "cafe",               None, None),
]

_PLACE_KEYS = {
    "place_id", "name", "unnamed", "rating", "user_ratings_total", "primary_type",
    "lat", "lon", "vicinity", "locality", "photo_url", "opening_hours", "source",
    "raw_categories",
}


def make_db(path: Path) -> None:
    db = sqlite3.connect(path)
    db.executescript(
        """
        CREATE TABLE places (
            id TEXT PRIMARY KEY, name TEXT, lat REAL, lng REAL, category TEXT,
            subtype TEXT, confidence REAL, address TEXT, locality TEXT
        );
        CREATE INDEX idx_places_geo ON places (lat, lng);
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        """
    )
    db.executemany(
        "INSERT INTO places VALUES (?,?,?,?,?,?,?,?,?)",
        [
            (pid, name, LAT + d / 111_320.0, LON, cat, sub, 0.9, addr, loc)
            for pid, name, d, cat, sub, addr, loc in FIXTURE
        ],
    )
    db.execute("INSERT INTO meta VALUES ('release','2026-12-16.0')")
    db.commit()
    db.close()


async def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="ovr_test_"))
    db_path = tmp / "overture_places.db"
    make_db(db_path)

    # 1. радиус: только места ближе 100 м, отсортированы по расстоянию
    places = await ovr.find_places_overture(LAT, LON, 100, db_path=str(db_path))
    assert places is not None, "база есть — None означает сбой"
    assert [p["place_id"] for p in places] == ["overture:ovr:1", "overture:ovr:4", "overture:ovr:2", "overture:ovr:3"], places
    assert all(p["rating"] is None for p in places)

    # 2. формат места — как у OSM-провайдеров (взаимозаменяемость в оркестраторе)
    a = places[0]
    assert set(a) == _PLACE_KEYS, set(a) ^ _PLACE_KEYS
    assert a["source"] == "overture" and a["unnamed"] is False
    assert a["primary_type"] == "Café" and a["opening_hours"] is None
    assert a["vicinity"] == "12 Lê Lợi" and a["locality"] == "Quận 1"
    assert a["raw_categories"] == ["cafe", "Café"]
    assert classify_kind(a) == "cafe", "метка типа должна работать в classify_kind"

    # 3. безымянное кафе: unnamed=True, метка подставится оркестратором
    d = next(p for p in places if p["place_id"] == "overture:ovr:4")
    assert d["unnamed"] is True and not d["name"] and d["vicinity"] is None

    # 4. категории (kind) — серверный фильтр по меткам типа
    bars = await ovr.find_places_overture(LAT, LON, 600, kind="bar", db_path=str(db_path))
    assert [p["place_id"] for p in bars] == ["overture:ovr:7"], bars
    rest = await ovr.find_places_overture(LAT, LON, 600, kind="restaurant", db_path=str(db_path))
    assert [p["place_id"] for p in rest] == ["overture:ovr:5", "overture:ovr:6"], rest

    # 5. лимит и длина — дальнее место не попадает
    top2 = await ovr.find_places_overture(LAT, LON, 100, limit=2, db_path=str(db_path))
    assert len(top2) == 2 and top2[0]["place_id"] == "overture:ovr:1"
    wide = await ovr.find_places_overture(LAT, LON, 2500, db_path=str(db_path))
    assert len(wide) == len(FIXTURE), wide

    # 6. нет файла → None (провайдер пропускается, не пустой список)
    assert await ovr.find_places_overture(LAT, LON, 200, db_path=str(tmp / "nope.db")) is None
    assert ovr.overture_available(str(tmp / "nope.db")) is False

    # 7. чистка: обычные места Overture не режутся контуром non-food
    assert drop_non_food(list(places)) == places

    # --- встройка в оркестратор ---
    redis = fakeredis.FakeRedis(decode_responses=True)
    settings.OVERTURE_ENABLED = True
    settings.OVERTURE_DB = str(db_path)
    settings.GEOAPIFY_API_KEY = "secret-key"
    settings.BASE_PROVIDERS = "overture"

    calls = {"gp": 0, "op": 0}

    async def fake_gp(lat, lon, radius, api_key, kind="all", lang_code="en", **_kw):
        calls["gp"] += 1
        return []

    async def fake_op(lat, lon, radius, url, limit=300, kind="all"):
        calls["op"] += 1
        return None

    ps.find_places_geoapify = fake_gp
    ps.find_places_overpass = fake_op

    # 8. базовый поиск обслуживает Overture целиком, без вызова сетевых провайдеров
    r1 = await ps.search_places(LAT, LON, 200, 0, "en", redis, with_ratings=False)
    assert r1.provider == "overture" and not r1.from_cache, r1
    assert not r1.used_osm and not r1.rating_available, "Overture — не OSM и без рейтингов"
    assert not calls["gp"] and not calls["op"], "сетевые провайдеры не должны вызываться"
    assert len(r1.places) >= 3 and {p["source"] for p in r1.places} == {"overture"}
    assert r1.radius_used >= 200

    # 9. кэш по ячейке: соседняя точка той же ячейки — без нового запроса к базе
    r2 = await ps.search_places(LAT + 0.0004, LON + 0.0004, 200, 0, "en", redis, with_ratings=False)
    assert r2.from_cache and r2.provider == "overture"
    await ps.search_places(LAT, LON, 200, 0, "en", redis, with_ratings=False, kind="bar")
    # категория — часть ключа кэша: новый запрос (другой kind)
    assert len([k async for k in redis.scan_iter("places:*")]) >= 2

    # 10. изоляция источников: после Overture Geoapифай обслуживает своим ключом
    settings.BASE_PROVIDERS = "geoapify,overture"
    r3 = await ps.search_places(LAT + 0.01, LON, 200, 0, "en", redis, with_ratings=False)
    assert r3.provider == "geoapify" and calls["gp"] == 1, "свой ключ кэша, без подмены Overture"

    # 11. лимит провайдера → корректный truncated в dish-поиске
    assert ps.provider_limit("overture") == ovr.DEFAULT_LIMIT == 500
    assert ps.is_truncated("overture", 500) and not ps.is_truncated("overture", 100)

    # 12. атрибуция
    assert "Overture Maps Foundation" in attribution("overture")

    # 13. умный выбор радиуса: Overpass набрал 3 места только в 500 м, Overture — в 100 м → берём Overture
    far_op_places = [
        {
            "place_id": f"osm:node/{i}",
            "name": f"OSM Far {i}",
            "unnamed": False,
            "rating": None,
            "user_ratings_total": 0,
            "primary_type": "Café",
            "lat": LAT + (350 + i * 20) / 111_320.0,
            "lon": LON,
            "vicinity": f"{i} Street",
            "locality": None,
            "photo_url": None,
            "opening_hours": None,
            "source": "overpass",
            "raw_categories": [],
        }
        for i in range(3)
    ]

    async def fake_op_far(lat, lon, radius, url, limit=300, kind="all"):
        return list(far_op_places)

    ps.find_places_overpass = fake_op_far
    settings.BASE_PROVIDERS = "overpass,overture"
    await redis.flushdb()
    r4 = await ps.search_places(LAT, LON, 100, 0, "en", redis, with_ratings=False)
    assert r4.provider == "overture" and r4.radius_used == 100 and not r4.used_osm, r4

    # 14. умный выбор радиуса: Overpass сам набрал 3 места в 100 м → оставляем Overpass (свежее + часы)
    near_op_places = [
        {**p, "place_id": f"osm:node/near{i}", "lat": LAT + (30 + i * 15) / 111_320.0}
        for i, p in enumerate(far_op_places)
    ]

    async def fake_op_near(lat, lon, radius, url, limit=300, kind="all"):
        return list(near_op_places)

    ps.find_places_overpass = fake_op_near
    await redis.flushdb()
    r5 = await ps.search_places(LAT, LON, 100, 0, "en", redis, with_ratings=False)
    assert r5.provider == "overpass" and r5.radius_used == 100 and r5.used_osm, r5

    # 15. overture:* разрешено хранить (CDLA Permissive 2.0): meta и storable-вид не вычищаются
    from bot.services import community
    from bot.services import results_view as rv

    assert community.is_storable_place_id("overture:ovr:1") is True
    assert community.is_storable_place_id("4b5a1d2ef964a5207bb528e3") is False
    assert community.is_storable_place_id("poi.123") is False
    await redis.flushdb()
    await community.remember_places(redis, [
        {"place_id": "overture:ovr:1", "name": "Café A", "lat": LAT, "lon": LON},
        {"place_id": "4b5a1d2ef964a5207bb528e3", "name": "FSQ", "lat": LAT, "lon": LON},
    ])
    metas = sorted([k async for k in redis.scan_iter("place:meta:*")])
    assert metas == ["place:meta:overture:ovr:1"], metas
    assert await community.purge_foreign_meta(redis) == (1, 0)
    await redis.hset("place:meta:4b5a1d2ef964a5207bb528e3", mapping={"name": "FSQ"})
    assert await community.purge_foreign_meta(redis) == (2, 1)
    view = rv.build_view(
        lang="en",
        tier="free",
        places=r1.places,
        user_lat=LAT,
        user_lon=LON,
        ref_link="",
        kind="all",
        radius=200,
    )
    assert view["storable"] is True, "Overture view (CDLA 2.0) should be storable"

    settings.BASE_PROVIDERS = "overture,geoapify,fsq"
    print("OK: провайдер Overture — радиус, категории, формат, кэш, изоляция, атрибуция, умный радиус, хранение")


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(main())
