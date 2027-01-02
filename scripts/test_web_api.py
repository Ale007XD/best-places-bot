"""Тесты публичного read-only HTTP API (bot/web_api) и изоляции провайдеров.

Соблюдает docs/testing-rules.md: только синтетические города test_city_* (country_code="XX")
и океанские координаты (0.0, 0.0) / (0.1, 0.1). Сеть не используется.
"""

import asyncio
import copy
import logging
from typing import Any
from urllib.parse import parse_qs, urlsplit

import fakeredis.aioredis as fakeredis
import httpx
from redis.exceptions import RedisError

from bot.config import settings
from bot.services import cpa, offers, specialties
from bot.utils import overture_api
from bot.utils import places_service as ps
from bot.web_api import app as web_app_mod
from bot.web_api import coverage, security

LAT, LON = 0.0, 0.0
FAR_LAT, FAR_LON = 4.0, 4.0


def _synthetic_dish(
    did: str,
    *,
    verified: bool = True,
    locality_type: str = "city_specialty",
    venue_tokens: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "id": did,
        "title_ru": f"Блюдо {did}",
        "title_en": f"Dish {did}",
        "title_local": f"Local {did}",
        "title_ascii": did.replace("_", " "),
        "short_desc": f"Описание синтетического блюда {did} для автотестов.",
        "short_desc_en": f"Synthetic dish description for {did} testing.",
        "how_to_eat": "Подавать горячим в рамках синтетического теста.",
        "how_to_eat_en": "Serve warm in this synthetic test fixture.",
        "search_tokens": [did.replace("_", " ")],
        "venue_tokens": venue_tokens or [did.replace("_", " ")],
        "cuisine_tags": ["test_food"],
        "locality_type": locality_type,
        "verified": verified,
        "sources": ["https://example.org/source"] if verified else [],
    }


def _synthetic_dict() -> dict[str, Any]:
    ten_dishes = [
        _synthetic_dish(
            f"test_dish_{i:02d}",
            locality_type="generic" if i < 2 else "city_origin" if i >= 8 else "city_specialty",
            venue_tokens=["alpha"] if i == 8 else [f"tok{i}"],
        )
        for i in range(10)
    ]
    ten_dishes.append(_synthetic_dish("test_dish_unverified", verified=False, venue_tokens=["secret"]))
    return {
        "schema_version": "1.0",
        "cities": {
            "test_city_alpha": {
                "name_ru": "Тест Альфа",
                "name_en": "Test Alpha",
                "country_code": "XX",
                "center": {"lat": LAT, "lon": LON},
                "radius_km": 10,
                "specialties": ten_dishes,
            },
            "test_city_draft": {
                "name_ru": "Тест Черновик",
                "name_en": "Test Draft",
                "country_code": "XX",
                "center": {"lat": 0.1, "lon": 0.1},
                "radius_km": 10,
                "specialties": [_synthetic_dish("draft_only", verified=False)],
            },
        },
    }


def _place(
    pid: str,
    name: str,
    source: str,
    dlat: float = 0.0005,
    *,
    opening_hours: str | None = None,
) -> dict[str, Any]:
    return {
        "place_id": pid,
        "name": name,
        "unnamed": False,
        "rating": None,
        "user_ratings_total": 0,
        "primary_type": "Restaurant",
        "lat": LAT + dlat,
        "lon": LON,
        "vicinity": "1 Test St, Test Alpha",
        "locality": "Test Alpha",
        "photo_url": None,
        "opening_hours": opening_hours,
        "source": source,
        "raw_categories": ["restaurant"],
    }


class _BrokenRedis:
    async def ping(self) -> bool:
        raise RedisError("redis down")

    async def incr(self, _key: str) -> int:
        raise RedisError("redis down")

    async def expire(self, _key: str, _ttl: int) -> bool:
        raise RedisError("redis down")

    async def get(self, _key: str):
        raise RedisError("redis down")

    async def setex(self, _key: str, _ttl: int, _val: str) -> bool:
        raise RedisError("redis down")

    async def hgetall(self, _key: str) -> dict[str, str]:
        raise RedisError("redis down")

    async def mget(self, _keys: list[str]) -> list[None]:
        raise RedisError("redis down")

    async def aclose(self) -> None:
        return None


def _make_request(peer_host: str, headers: dict[str, str] | None = None):
    from starlette.requests import Request

    raw_headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()]
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/v1/search",
        "headers": raw_headers,
        "client": (peer_host, 12345),
    }
    return Request(scope)


async def test_provider_isolation() -> None:
    redis = fakeredis.FakeRedis(decode_responses=True)
    saved = (
        settings.BASE_PROVIDERS,
        settings.GEOAPIFY_API_KEY,
        settings.FSQ_API_KEY,
        settings.MAPBOX_TOKEN,
        settings.OVERPASS_ENABLED,
        settings.OVERTURE_ENABLED,
        ps.find_places_overpass,
        ps.find_places_geoapify,
        ps.find_places_overture,
        ps.fsq_fetch,
        ps.find_places_mapbox,
        ps.overture_available,
        ps.ratings_available,
    )
    calls = {"op": 0, "ovr": 0, "gp": 0, "fsq": 0, "mb": 0}
    try:
        settings.BASE_PROVIDERS = "overpass,overture,geoapify,fsq"
        settings.GEOAPIFY_API_KEY = "test-gp"
        settings.FSQ_API_KEY = "test-fsq"
        settings.MAPBOX_TOKEN = "test-mb"
        settings.OVERPASS_ENABLED = True
        settings.OVERTURE_ENABLED = True
        ps.overture_available = lambda *_a, **_kw: True
        ps.ratings_available = lambda: True

        assert ps._base_providers(allowed=frozenset()) == []
        assert ps._base_providers(allowed=frozenset({"overpass"})) == ["overpass"]
        assert ps._base_providers(allowed=frozenset({"overpass", "geoapify"})) == ["overpass", "geoapify"]

        async def fake_op(*_a, **_kw):
            calls["op"] += 1
            return []

        async def fake_ovr(*_a, **_kw):
            calls["ovr"] += 1
            return [_place("overture:1", "Alpha Overture", "overture")]

        async def fake_gp(*_a, **_kw):
            calls["gp"] += 1
            return [_place("osm:2", "Alpha Geoapify", "osm")]

        async def fake_fsq(*_a, **_kw):
            calls["fsq"] += 1
            raise AssertionError("FSQ must never be called when excluded by allowed_providers")

        async def fake_mb(**_kw):
            calls["mb"] += 1
            raise AssertionError("Mapbox must never be called when allow_emergency=False")

        ps.find_places_overpass = fake_op
        ps.find_places_overture = fake_ovr
        ps.find_places_geoapify = fake_gp
        ps.fsq_fetch = fake_fsq
        ps.find_places_mapbox = fake_mb

        # пустой allowed_providers → SearchUnavailable без единого вызова
        try:
            await ps.search_places(
                LAT,
                LON,
                500,
                0.0,
                "en",
                redis,
                with_ratings=False,
                allowed_providers=frozenset(),
                allow_emergency=False,
            )
            raise AssertionError("expected SearchUnavailable")
        except ps.SearchUnavailable:
            pass
        assert sum(calls.values()) == 0, calls

        # только overpass + пустой ответ + allow_emergency=False:
        # ни smart-radius Overture, ни Geoapify, ни FSQ, ни Mapbox не вызываются
        res = await ps.search_places(
            LAT,
            LON,
            200,
            0.0,
            "en",
            redis,
            with_ratings=True,
            allowed_providers=frozenset({"overpass"}),
            allow_emergency=False,
        )
        assert res.places == [] and res.provider == "overpass"
        assert calls == {"op": 1, "ovr": 0, "gp": 0, "fsq": 0, "mb": 0}, calls

        # поиск блюда с 0 совпадений: цикл добора не проваливается в Overture/Geoapify/FSQ/Mapbox
        await redis.flushall()
        calls = {"op": 0, "ovr": 0, "gp": 0, "fsq": 0, "mb": 0}
        res_dish = await ps.search_places(
            LAT,
            LON,
            500,
            0.0,
            "en",
            redis,
            with_ratings=False,
            dish_tokens=("alpha",),
            allowed_providers=frozenset({"overpass"}),
            allow_emergency=False,
        )
        assert res_dish.places == [] and calls == {"op": 1, "ovr": 0, "gp": 0, "fsq": 0, "mb": 0}, calls

        # жёсткий бан fsq и mapbox в resolve_web_providers
        saved_wp, saved_wd = settings.WEB_API_PROVIDERS, settings.WEB_API_DEGRADED_PROVIDERS
        try:
            settings.WEB_API_PROVIDERS = "overpass,geoapify,fsq,mapbox"
            settings.WEB_API_DEGRADED_PROVIDERS = "overture,overpass,geoapify,fsq,mapbox"
            assert security.resolve_web_providers(degraded=False) == frozenset({"overpass", "geoapify"})
            assert security.resolve_web_providers(degraded=True) == frozenset({"overpass"})
        finally:
            settings.WEB_API_PROVIDERS, settings.WEB_API_DEGRADED_PROVIDERS = saved_wp, saved_wd
    finally:
        (
            settings.BASE_PROVIDERS,
            settings.GEOAPIFY_API_KEY,
            settings.FSQ_API_KEY,
            settings.MAPBOX_TOKEN,
            settings.OVERPASS_ENABLED,
            settings.OVERTURE_ENABLED,
            ps.find_places_overpass,
            ps.find_places_geoapify,
            ps.find_places_overture,
            ps.fsq_fetch,
            ps.find_places_mapbox,
            ps.overture_available,
            ps.ratings_available,
        ) = saved


def test_coverage_and_security() -> None:
    data = _synthetic_dict()
    saved_cf, saved_min = settings.WEB_API_COVERAGE_FACTOR, settings.WEB_API_MIN_COVERAGE_KM
    try:
        settings.WEB_API_COVERAGE_FACTOR = 1.5
        settings.WEB_API_MIN_COVERAGE_KM = 30.0
        # Внутри радиуса города (0, 0)
        inside = coverage.check_coverage(LAT, LON, data)
        assert inside is not None and inside.city_id == "test_city_alpha" and inside.in_city_radius is True
        # Между radius_km (10 км) и min_coverage (30 км): покрытие есть, но вне городского радиуса
        # ~0.18° ≈ 20 км
        extended = coverage.check_coverage(0.18, 0.0, data)
        assert extended is not None and extended.city_id == "test_city_alpha" and extended.in_city_radius is False
        # Черновой город без verified=True не участвует
        assert coverage.check_coverage(0.1, 0.1, data).city_id == "test_city_alpha"
        # Далеко в океане — вне покрытия
        assert coverage.check_coverage(FAR_LAT, FAR_LON, data) is None
    finally:
        settings.WEB_API_COVERAGE_FACTOR, settings.WEB_API_MIN_COVERAGE_KM = saved_cf, saved_min

    # safe_https_url
    assert security.safe_https_url("https://example.org/a") == "https://example.org/a"
    for bad in ("javascript:alert(1)", "http://example.org/a", "data:text/html,x", "", None):
        assert security.safe_https_url(bad) is None, bad

    # Доверенные прокси и извлечение IP
    saved_tp, saved_hdr = settings.WEB_API_TRUSTED_PROXIES, settings.WEB_API_REAL_IP_HEADER
    try:
        settings.WEB_API_TRUSTED_PROXIES = ""
        settings.WEB_API_REAL_IP_HEADER = "CF-Connecting-IP"
        req = _make_request("198.51.100.10", {"CF-Connecting-IP": "203.0.113.9", "X-Forwarded-For": "203.0.113.8"})
        assert security.extract_client_ip(req) == "198.51.100.10"

        settings.WEB_API_TRUSTED_PROXIES = "10.0.0.0/8,172.16.0.0/12"
        req_cf = _make_request("10.0.0.5", {"CF-Connecting-IP": "203.0.113.42"})
        assert security.extract_client_ip(req_cf) == "203.0.113.42"
        req_cf_bad = _make_request("10.0.0.5", {"CF-Connecting-IP": "not-an-ip"})
        assert security.extract_client_ip(req_cf_bad) == "10.0.0.5"
        req_untrusted = _make_request("198.51.100.99", {"CF-Connecting-IP": "203.0.113.42"})
        assert security.extract_client_ip(req_untrusted) == "198.51.100.99"

        # X-Forwarded-For читается справа налево (первый недоверенный валидный IP)
        settings.WEB_API_REAL_IP_HEADER = "X-Forwarded-For"
        req_xff = _make_request("10.0.0.5", {"X-Forwarded-For": "198.51.100.1, 203.0.113.77, 172.16.0.2"})
        assert security.extract_client_ip(req_xff) == "203.0.113.77"
    finally:
        settings.WEB_API_TRUSTED_PROXIES, settings.WEB_API_REAL_IP_HEADER = saved_tp, saved_hdr

    # InMemoryRateLimiter: потолок 4096 и вытеснение старых окон
    lim = security.InMemoryRateLimiter(max_entries=4096)
    for i in range(4096):
        assert lim.hit("search", f"10.0.{i // 256}.{i % 256}", 10, 5) is True
    assert len(lim) == 4096
    assert lim.hit("search", "192.0.2.1", 10, 5) is True
    assert len(lim) == 4096
    assert lim.hit("search", "192.0.2.2", 11, 5) is True
    assert len(lim) == 1


async def test_endpoints_and_redis_isolation() -> None:
    synth_data = _synthetic_dict()
    synth_offer = {
        "id": "test_offer_1",
        "city": "test_city_alpha",
        "lat": LAT,
        "lon": LON,
        "radius_m": 1000,
        "category": "food",
        "title_ru": "Тест Партнёр",
        "title_en": "Test Partner",
        "text_ru": "Скидка по тестовому промокоду.",
        "text_en": "Discount with test promo code.",
        "url": "https://partner.example.org/offer",
        "promo_code": "TEST10",
        "active": True,
    }
    saved = (
        specialties.load,
        offers.load_static,
        cpa.load,
        settings.WEB_API_PROVIDERS,
        settings.WEB_API_DEGRADED_PROVIDERS,
        settings.WEB_API_RATE_LIMIT_PER_MIN,
        settings.BASE_PROVIDERS,
        settings.GEOAPIFY_API_KEY,
        settings.OVERTURE_ENABLED,
        settings.OVERPASS_ENABLED,
        settings.FSQ_API_KEY,
        settings.MAPBOX_TOKEN,
        ps.find_places_overpass,
        ps.find_places_overture,
        ps.find_places_geoapify,
        ps.fsq_fetch,
        ps.find_places_mapbox,
        overture_api.overture_available,
        ps.overture_available,
    )

    class _LogCapture(logging.Handler):
        def __init__(self) -> None:
            super().__init__()
            self.messages: list[str] = []

        def emit(self, record: logging.LogRecord) -> None:
            self.messages.append(record.getMessage())

    log_cap = _LogCapture()
    security.logger.addHandler(log_cap)
    security.logger.setLevel(logging.INFO)

    try:
        specialties.load = lambda: copy.deepcopy(synth_data)
        offers.load_static = lambda: [copy.deepcopy(synth_offer)]
        cpa.load = lambda: {
            "travelpayouts": {"redirect_url": "https://tp.media/r"},
            "country_slugs": {"XX": "testland"},
            "order": {"default": ["test_net"]},
            "networks": {
                "test_net": {
                    "mode": "tp",
                    "short_url": "https://cpa.example.org/go?utm_source=bestplacesbot&utm_medium=telegram",
                    "label_ru": "Тест CPA",
                    "label_en": "Test CPA",
                }
            },
            "cities": {
                "test_city_alpha": {
                    "name_ru": "Тест Альфа",
                    "name_en": "Test Alpha",
                    "country": "testland",
                }
            },
        }
        settings.WEB_API_PROVIDERS = "overpass,overture,geoapify,fsq,mapbox"
        settings.WEB_API_DEGRADED_PROVIDERS = "overture,overpass,geoapify"
        settings.WEB_API_RATE_LIMIT_PER_MIN = 30
        settings.BASE_PROVIDERS = "overpass,overture,geoapify,fsq"
        settings.GEOAPIFY_API_KEY = "test-gp"
        settings.FSQ_API_KEY = "test-fsq"
        settings.MAPBOX_TOKEN = "test-mb"
        settings.OVERPASS_ENABLED = True
        settings.OVERTURE_ENABLED = True
        overture_api.overture_available = lambda *_a, **_kw: True
        ps.overture_available = lambda *_a, **_kw: True

        provider_calls = {"op": 0, "ovr": 0, "gp": 0}
        four_places = [
            _place("osm:node/1", "Alpha One", "osm", 0.0002),
            _place("osm:node/2", "Alpha Two", "osm", 0.0004),
            _place("osm:node/3", "Alpha Three", "osm", 0.0006),
            _place("osm:node/4", "Alpha Four", "osm", 0.0008),
        ]

        async def fake_op(*_a, **_kw):
            provider_calls["op"] += 1
            return list(four_places)

        async def fake_ovr(*_a, **_kw):
            provider_calls["ovr"] += 1
            return list(four_places)

        async def fake_gp(*_a, **_kw):
            provider_calls["gp"] += 1
            return list(four_places)

        async def forbidden(*_a, **_kw):
            raise AssertionError("forbidden provider invoked")

        ps.find_places_overpass = fake_op
        ps.find_places_overture = fake_ovr
        ps.find_places_geoapify = fake_gp
        ps.fsq_fetch = forbidden
        ps.find_places_mapbox = forbidden

        fake_r = fakeredis.FakeRedis(decode_responses=True)
        app = web_app_mod.create_app(redis_conn=fake_r)

        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client,
        ):
            # OpenAPI 3.1
            spec = await client.get("/openapi.json")
            assert spec.status_code == 200
            oa = spec.json()
            assert oa["openapi"].startswith("3.1."), oa["openapi"]
            for path in ("/v1/health", "/v1/cities", "/v1/specialties", "/v1/search", "/v1/events"):
                assert path in oa["paths"], path

            # /v1/health
            h = await client.get("/v1/health")
            assert h.status_code == 200 and h.headers["cache-control"] == "no-store"
            assert h.json() == {"status": "ok", "redis": True, "overture": True, "cities": 1}

            # /v1/cities (только verified-город)
            cities_resp = await client.get("/v1/cities?lang=ru")
            assert cities_resp.status_code == 200
            assert cities_resp.headers["cache-control"] == "public, max-age=600"
            c_list = cities_resp.json()["cities"]
            assert len(c_list) == 1 and c_list[0]["id"] == "test_city_alpha" and c_list[0]["dishes_count"] == 10
            assert c_list[0]["guide_path"] == "/ru/guide/test_city_alpha.html"

            # /v1/specialties?city=... возвращает ВСЕ 10 verified блюд (не режет на MAX_DISHES=8)
            sp = await client.get("/v1/specialties?city=test_city_alpha&lang=en")
            assert sp.status_code == 200 and sp.headers["cache-control"] == "public, max-age=600"
            dishes = sp.json()["dishes"]
            assert len(dishes) == 10
            assert dishes[0]["id"] == "test_dish_08"  # city_origin в начале
            assert dishes[-1]["locality_type"] == "generic"  # generic в конце
            assert (await client.get("/v1/specialties?city=test_city_draft")).status_code == 404
            assert (await client.get("/v1/specialties?city=test_city_missing")).status_code == 404

            # /v1/specialties?lat=&lon= строгий detect_city + no-store
            sp_in = await client.get(f"/v1/specialties?lat={LAT}&lon={LON}&lang=en")
            assert sp_in.status_code == 200 and sp_in.headers["cache-control"] == "no-store"
            assert sp_in.json()["supported"] is True and len(sp_in.json()["dishes"]) == 10
            sp_ext = await client.get("/v1/specialties?lat=0.18&lon=0.0&lang=en")
            assert sp_ext.status_code == 200 and sp_ext.json() == {"supported": False, "city": None, "dishes": []}

            # /v1/search вне покрытия → 200 supported=false, 0 обращений к провайдерам
            out_cov = await client.get(f"/v1/search?lat={FAR_LAT}&lon={FAR_LON}&lang=en")
            assert out_cov.status_code == 200 and out_cov.headers["cache-control"] == "no-store"
            assert out_cov.json()["supported"] is False and out_cov.json()["reason"] == "outside_coverage"
            assert provider_calls["op"] == 0

            # /v1/search по verified блюду: топ-3, attribution, partner, CPA (utm_medium=web, _web), hours=None
            sr = await client.get("/v1/search?lat=0.00012&lon=0.00034&radius=500&dish=test_dish_08&lang=en")
            assert sr.status_code == 200 and sr.headers["cache-control"] == "no-store"
            data = sr.json()
            assert data["supported"] is True and data["provider"] == "overpass"
            assert len(data["places"]) == 3
            assert all(p["hours"] is None for p in data["places"])
            assert "OpenStreetMap" in data["attribution"]
            assert data["partner"]["id"] == "test_offer_1" and data["partner"]["sponsored"] is True
            cpa_url = data["cpa"]["items"][0]["url"]
            q = parse_qs(urlsplit(cpa_url).query)
            assert q["utm_medium"] == ["web"] and q["sub_id"][0].endswith("_web"), cpa_url
            assert data["bot_url"].endswith("?start=web_test_city_alpha")

            # POST /v1/search (браузерный путь: координаты в JSON-теле, не в URL query string)
            sr_post = await client.post(
                "/v1/search",
                json={"lat": 0.00056, "lon": 0.00078, "radius": 500, "dish": "test_dish_08", "lang": "en"},
            )
            assert sr_post.status_code == 200 and sr_post.headers["cache-control"] == "no-store"
            assert sr_post.json()["supported"] is True and sr_post.json()["provider"] == "overpass"
            assert len(sr_post.json()["places"]) == 3

            # unverified / unknown dish → 404
            assert (await client.get(f"/v1/search?lat={LAT}&lon={LON}&dish=test_dish_unverified")).status_code == 404
            assert (await client.get(f"/v1/search?lat={LAT}&lon={LON}&dish=unknown_dish")).status_code == 404

            # /v1/events строгая валидация и отдельные web:* ключи (включая pageview от kit.js)
            assert (await client.post("/v1/events", json={"type": "ad_view", "id": "test_offer_1"})).json() == {
                "recorded": True
            }
            assert (await client.post("/v1/events", json={"type": "ad_click", "id": "test_offer_1"})).json() == {
                "recorded": True
            }
            assert (await client.post("/v1/events", json={"type": "cpa_view", "id": "test_city_alpha"})).json() == {
                "recorded": True
            }
            assert (
                await client.post(
                    "/v1/events",
                    json={"type": "cpa_click", "id": "test_city_alpha", "network": "test_net"},
                )
            ).json() == {"recorded": True}
            assert (
                await client.post(
                    "/v1/events",
                    json={"type": "pageview", "id": "ru/guide/test_city_alpha", "source": "google"},
                )
            ).json() == {"recorded": True}
            assert (
                await client.post(
                    "/v1/events",
                    json={"type": "pageview", "id": "bad page!!", "source": "google"},
                )
            ).status_code == 422
            assert (
                await client.post(
                    "/v1/events",
                    json={"type": "pageview", "id": "home", "source": "evil_src"},
                )
            ).status_code == 422
            assert (await client.post("/v1/events", json={"type": "ad_view", "id": "evil_offer"})).status_code == 422
            assert (await client.post("/v1/events", json={"type": "cpa_view", "id": "evil_city"})).status_code == 422
            assert (
                await client.post(
                    "/v1/events",
                    json={"type": "cpa_click", "id": "test_city_alpha", "network": "evil_net"},
                )
            ).status_code == 422

        # Проверяем, что логи НЕ содержат пользовательских координат (ни GET, ни POST)
        assert log_cap.messages and not any(
            c in m for m in log_cap.messages for c in ("0.00012", "0.00034", "0.00056", "0.00078")
        ), log_cap.messages

        # Проверяем, что переданный redis_conn НЕ закрыт после остановки lifespan, и ключи бота не тронуты
        assert await fake_r.ping() is True
        all_keys = await _scan_keys(fake_r)
        forbidden_prefixes = ("stats:", "quota:", "ui:", "ad:", "cpa:views:", "cpa:clicks:", "place:")
        assert not [k for k in all_keys if k.startswith(forbidden_prefixes)], all_keys
        rl_keys = [k for k in all_keys if k.startswith("web:rl:")]
        assert rl_keys and not any("127.0.0.1" in k or "203.0.113.42" in k for k in rl_keys), rl_keys
        for expected in (
            "web:ad:served:test_offer_1",
            "web:cpa:served:test_city_alpha",
            "web:ad:views:test_offer_1",
            "web:ad:clicks:test_offer_1",
            "web:cpa:views:test_city_alpha",
            "web:cpa:clicks:test_city_alpha:test_net",
        ):
            assert expected in all_keys, all_keys

        # Отдельная статистика веб-поиска (web:stats:*, TTL 90 дней) и блок в /stats
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from bot.handlers.user_handlers import handle_stats
        from bot.utils.analytics import STATS_TTL, Analytics

        analytics = Analytics(fake_r)
        today = analytics._get_today_str()
        assert f"web:stats:searches:daily:{today}" in all_keys, all_keys
        assert f"web:stats:dishes:{today}" in all_keys, all_keys
        assert f"web:stats:pageviews:daily:{today}" in all_keys, all_keys
        assert f"web:stats:sources:daily:{today}" in all_keys, all_keys
        assert 0 < await fake_r.ttl(f"web:stats:searches:daily:{today}") <= STATS_TTL
        assert 0 < await fake_r.ttl(f"web:stats:dishes:{today}") <= STATS_TTL
        assert 0 < await fake_r.ttl(f"web:stats:pageviews:daily:{today}") <= STATS_TTL
        assert 0 < await fake_r.ttl(f"web:stats:sources:daily:{today}") <= STATS_TTL
        ws = await analytics.get_web_today_stats()
        assert ws["searches"] == 2 and ws["dish"] == 2 and ws["empty"] == 0 and ws["pageviews"] == 1, ws
        assert ws["cities"] == {"test_city_alpha": 2} and ws["providers"] == {"overpass": 2}, ws
        assert ws["dishes"] == {"test_dish_08": 2}, ws
        bs = await analytics.get_today_stats()
        assert bs["searches"] == 0, bs  # веб-поиски не смешиваются со статистикой бота

        saved_admin = settings.ADMIN_ID
        settings.ADMIN_ID = 42
        try:
            msg = SimpleNamespace(from_user=SimpleNamespace(id=42), answer=AsyncMock())
            await handle_stats(msg, analytics=analytics)
            stats_text = msg.answer.await_args.args[0]
            assert "searches: 0" in stats_text, stats_text
            assert "🌐 Веб-поиск (сегодня, поисков: 2) · просмотров: 1" in stats_text, stats_text
            assert "блюда: 2" in stats_text and "test_city_alpha: 2" in stats_text, stats_text
            assert "топ блюд: test_dish_08: 2" in stats_text, stats_text
        finally:
            settings.ADMIN_ID = saved_admin

        # Проверяем нормальный rate limit (429 + Retry-After)
        settings.WEB_API_RATE_LIMIT_PER_MIN = 2
        rl_redis = fakeredis.FakeRedis(decode_responses=True)
        rl_app = web_app_mod.create_app(redis_conn=rl_redis)
        async with (
            rl_app.router.lifespan_context(rl_app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=rl_app),
                base_url="http://test",
            ) as rl_client,
        ):
            assert (await rl_client.get(f"/v1/search?lat={LAT}&lon={LON}")).status_code == 200
            assert (await rl_client.get(f"/v1/search?lat={LAT}&lon={LON}")).status_code == 200
            blocked = await rl_client.get(f"/v1/search?lat={LAT}&lon={LON}")
            assert blocked.status_code == 429 and blocked.json() == {"detail": "rate_limit_exceeded"}
            assert int(blocked.headers["retry-after"]) >= 1

        # Проверяем деградацию при отказе Redis (in-memory лимит, 202 для events, без geoapify)
        settings.WEB_API_RATE_LIMIT_PER_MIN = 15
        settings.WEB_API_PROVIDERS = "geoapify"
        settings.WEB_API_DEGRADED_PROVIDERS = "overture,overpass"
        broken_app = web_app_mod.create_app(redis_conn=_BrokenRedis())
        async with (
            broken_app.router.lifespan_context(broken_app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=broken_app),
                base_url="http://test",
            ) as br_client,
        ):
            bh = await br_client.get("/v1/health")
            assert bh.status_code == 503 and bh.json()["status"] == "degraded"
            ev = await br_client.post("/v1/events", json={"type": "ad_view", "id": "test_offer_1"})
            assert ev.status_code == 202 and ev.json() == {"recorded": False}
            # geoapify запрещён при деградации → SearchUnavailable → 503
            ds = await br_client.get(f"/v1/search?lat={LAT}&lon={LON}")
            assert ds.status_code == 503 and ds.json() == {"detail": "search_unavailable"}
            # Порог деградированного лимитера max(15 // 3, 5) == 5
            for _ in range(4):
                assert (await br_client.get(f"/v1/search?lat={LAT}&lon={LON}")).status_code == 503
            assert (await br_client.get(f"/v1/search?lat={LAT}&lon={LON}")).status_code == 429

        # Атрибуция непуста для каждого разрешённого провайдера
        from bot.utils.attribution import attribution

        for prov in ("overpass", "overture", "geoapify"):
            assert attribution(prov, four_places[:1])
    finally:
        security.logger.removeHandler(log_cap)
        (
            specialties.load,
            offers.load_static,
            cpa.load,
            settings.WEB_API_PROVIDERS,
            settings.WEB_API_DEGRADED_PROVIDERS,
            settings.WEB_API_RATE_LIMIT_PER_MIN,
            settings.BASE_PROVIDERS,
            settings.GEOAPIFY_API_KEY,
            settings.OVERTURE_ENABLED,
            settings.OVERPASS_ENABLED,
            settings.FSQ_API_KEY,
            settings.MAPBOX_TOKEN,
            ps.find_places_overpass,
            ps.find_places_overture,
            ps.find_places_geoapify,
            ps.fsq_fetch,
            ps.find_places_mapbox,
            overture_api.overture_available,
            ps.overture_available,
        ) = saved


async def _scan_keys(r) -> set[str]:
    return {k async for k in r.scan_iter("*")}


def main() -> None:
    asyncio.run(test_provider_isolation())
    test_coverage_and_security()
    asyncio.run(test_endpoints_and_redis_isolation())
    print("web_api ok")


if __name__ == "__main__":
    main()
