"""Фабрика FastAPI-приложения для публичного read-only HTTP API."""

import json
import logging
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import redis.asyncio as aioredis
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError

from bot.config import settings
from bot.services import cpa, offers, results_view, specialties
from bot.utils import attribution as attr_util
from bot.utils import http as http_util
from bot.utils import overture_api, places_service
from bot.utils.analytics import Analytics
from bot.utils.places_service import SearchUnavailable
from bot.web_api import coverage, schemas, security

logger = logging.getLogger("bot.web_api")

_SITE_CONFIG_PATH = Path(__file__).resolve().parents[2] / "site" / "config.json"
_MAX_WEB_PLACES = 3
_NO_STORE = {"Cache-Control": "no-store"}
_PUBLIC_CACHE = {"Cache-Control": "public, max-age=600"}
_PAGE_PATH_RE = re.compile(r"^[a-z0-9/_-]{1,64}$")
_ALLOWED_PAGE_SOURCES = frozenset(
    {
        "google",
        "yandex",
        "bing",
        "chatgpt",
        "perplexity",
        "claude",
        "reddit",
        "direct",
        "internal",
        "other",
    }
)


def _bot_username() -> str:
    configured = (settings.WEB_API_BOT_USERNAME or "").strip().lstrip("@")
    if configured:
        return configured
    try:
        if _SITE_CONFIG_PATH.is_file():
            data = json.loads(_SITE_CONFIG_PATH.read_text(encoding="utf-8"))
            name = str(data.get("bot_username") or "").strip().lstrip("@")
            if name:
                return name
    except (OSError, ValueError):
        pass
    return "NearbyNinjaBot"


def _cors_origins() -> list[str]:
    return [o.strip() for o in (settings.WEB_API_CORS_ORIGINS or "").split(",") if o.strip()]


def _rewrite_query_for_web(url: str) -> str:
    parts = urlsplit(url)
    items = parse_qsl(parts.query, keep_blank_values=True)
    new_items: list[tuple[str, str]] = []
    has_utm_medium = False
    for k, v in items:
        if k == "utm_medium":
            new_items.append((k, "web"))
            has_utm_medium = True
        elif k == "sub_id":
            new_items.append((k, v if v.endswith("_web") else f"{v}_web"))
        elif k == "u":
            inner = security.safe_https_url(v)
            new_items.append((k, _rewrite_query_for_web(inner) if inner else v))
        else:
            new_items.append((k, v))
    if not has_utm_medium and any(k.startswith("utm_") for k, _ in items):
        new_items.append(("utm_medium", "web"))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(new_items), parts.fragment))


def _rewrite_cpa_url_for_web(url: str) -> str | None:
    safe = security.safe_https_url(url)
    if not safe:
        return None
    return security.safe_https_url(_rewrite_query_for_web(safe))


def _city_summary(cid: str, city: dict[str, Any], dishes_count: int, lang: str) -> schemas.CitySummary:
    center = city.get("center") or {}
    name = str(city["name_ru"] if lang == "ru" else city.get("name_en") or city["name_ru"])
    return schemas.CitySummary(
        id=cid,
        name=name,
        country_code=str(city.get("country_code") or ""),
        center=schemas.GeoCenter(lat=float(center["lat"]), lon=float(center["lon"])),
        radius_km=float(city["radius_km"]),
        dishes_count=dishes_count,
        guide_path=f"/{lang}/guide/{cid}.html",
    )


def _dish_schema(dish: dict[str, Any], lang: str) -> schemas.SpecialtyDish:
    ru = lang == "ru"
    short_desc = str(dish["short_desc"] if ru else dish.get("short_desc_en") or dish["short_desc"])
    how_to_eat = str(dish["how_to_eat"] if ru else dish.get("how_to_eat_en") or dish["how_to_eat"])
    img_raw = dish.get("image")
    image: schemas.DishImage | None = None
    if isinstance(img_raw, dict):
        img_url = security.safe_https_url(img_raw.get("url"))
        if img_url:
            image = schemas.DishImage(
                url=img_url,
                author=img_raw.get("author"),
                license=img_raw.get("license"),
                source_url=security.safe_https_url(img_raw.get("source_url")),
            )
    return schemas.SpecialtyDish(
        id=str(dish["id"]),
        title=specialties.dish_title(dish, lang),
        title_local=str(dish.get("title_local") or ""),
        title_ascii=str(dish.get("title_ascii") or ""),
        short_desc=short_desc,
        how_to_eat=how_to_eat,
        locality_type=str(dish.get("locality_type") or "city_specialty"),
        cuisine_tags=[str(t) for t in dish.get("cuisine_tags") or []],
        sources=[u for s in (dish.get("sources") or []) if (u := security.safe_https_url(s))],
        image=image,
    )


def _to_place_card(vp: dict[str, Any]) -> schemas.PlaceCard:
    return schemas.PlaceCard(
        pid=str(vp.get("pid") or ""),
        name=str(vp.get("name") or "—"),
        cat=vp.get("cat") or None,
        street=vp.get("street") or None,
        dist=vp.get("dist"),
        arrow=vp.get("arrow") or None,
        lat=vp.get("lat"),
        lon=vp.get("lon"),
        hours=vp.get("hours") or None,
        likely_closed=bool(vp.get("likely_closed", False)),
        up=int(vp.get("up", 0)),
        down=int(vp.get("down", 0)),
        rating=vp.get("rating"),
        rsrc=vp.get("rsrc") or None,
        map=security.safe_https_url(vp.get("map")),
        share=security.safe_https_url(vp.get("share")),
    )


def _to_partner_card(offer: dict[str, Any], dist_m: int, lang: str) -> schemas.PartnerCard | None:
    pv = results_view.partner_view(offer, dist_m, lang)
    safe_url = security.safe_https_url(pv.get("url"))
    if not safe_url:
        return None
    return schemas.PartnerCard(
        id=str(pv["id"]),
        dist=int(pv["dist"]),
        title=str(pv.get("title") or ""),
        text=str(pv.get("text") or ""),
        url=safe_url,
        map=security.safe_https_url(pv.get("map")),
        promo=pv.get("promo") or None,
        sponsored=True,
    )


async def _safe_incr(redis_conn: Any | None, key: str) -> bool:
    if redis_conn is None:
        return False
    try:
        await redis_conn.incr(key)
        return True
    except RedisError as exc:
        logger.warning("web_api counter incr failed (%s)", type(exc).__name__)
        return False


def create_app(redis_conn: Any | None = None) -> FastAPI:
    """Создаёт FastAPI-приложение. При передаче redis_conn чужой инстанс не закрывается."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owns_redis = redis_conn is None
        app.state.fallback_limiter = security.InMemoryRateLimiter(max_entries=4096)
        if owns_redis:
            app.state.redis = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
        else:
            app.state.redis = redis_conn
        try:
            yield
        finally:
            if owns_redis:
                try:
                    await app.state.redis.aclose()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("web_api redis close failed (%s)", type(exc).__name__)
                await http_util.close_client()

    app = FastAPI(
        title="NearbyNinja Public Web API",
        description="Read-only public HTTP API for dish and venue lookup on city guide pages.",
        version="1.0.0",
        lifespan=lifespan,
    )

    origins = _cors_origins()
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Content-Type"],
            expose_headers=["Retry-After"],
            max_age=600,
        )

    @app.middleware("http")
    async def _safe_access_log(request: Request, call_next):
        started = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        security.log_request(request.method, request.url.path, response.status_code, elapsed_ms)
        return response

    def _get_redis(request: Request) -> Any | None:
        return getattr(request.app.state, "redis", None)

    def _get_limiter(request: Request) -> security.InMemoryRateLimiter:
        limiter = getattr(request.app.state, "fallback_limiter", None)
        if limiter is None:
            limiter = security.InMemoryRateLimiter(max_entries=4096)
            request.app.state.fallback_limiter = limiter
        return limiter

    @app.get("/v1/health", response_model=schemas.HealthResponse)
    async def health(request: Request):
        r = _get_redis(request)
        redis_ok = False
        if r is not None:
            try:
                redis_ok = bool(await r.ping())
            except RedisError:
                redis_ok = False
        overture_ok = bool(settings.OVERTURE_ENABLED and overture_api.overture_available())
        cities_count = len(coverage.verified_cities())
        payload = schemas.HealthResponse(
            status="ok" if redis_ok else "degraded",
            redis=redis_ok,
            overture=overture_ok,
            cities=cities_count,
        )
        return JSONResponse(
            content=payload.model_dump(),
            status_code=200 if redis_ok else 503,
            headers=_NO_STORE,
        )

    @app.get("/v1/cities", response_model=schemas.CitiesResponse)
    async def list_cities(lang: schemas.LangCode = "en"):
        v_cities = coverage.verified_cities()
        items = [
            _city_summary(cid, city, len(coverage.verified_dishes_all(city)), lang) for cid, city in v_cities.items()
        ]
        return JSONResponse(
            content=schemas.CitiesResponse(cities=items).model_dump(),
            headers=_PUBLIC_CACHE,
        )

    @app.get("/v1/specialties", response_model=schemas.SpecialtiesResponse)
    async def get_specialties(
        city: str | None = None,
        lat: float | None = Query(default=None, ge=-90.0, le=90.0),
        lon: float | None = Query(default=None, ge=-180.0, le=180.0),
        lang: schemas.LangCode = "en",
    ):
        if lat is not None or lon is not None:
            if lat is None or lon is None:
                raise HTTPException(status_code=422, detail="both_lat_and_lon_required")
            detected = specialties.detect_city(lat, lon)
            if not detected:
                return JSONResponse(
                    content=schemas.SpecialtiesResponse(supported=False, city=None, dishes=[]).model_dump(),
                    headers=_NO_STORE,
                )
            dishes = coverage.verified_dishes_all(detected)
            if not dishes:
                return JSONResponse(
                    content=schemas.SpecialtiesResponse(supported=False, city=None, dishes=[]).model_dump(),
                    headers=_NO_STORE,
                )
            resp = schemas.SpecialtiesResponse(
                supported=True,
                city=_city_summary(detected["id"], detected, len(dishes), lang),
                dishes=[_dish_schema(d, lang) for d in dishes],
            )
            return JSONResponse(content=resp.model_dump(), headers=_NO_STORE)

        if city:
            data = specialties.load()
            city_obj = data.get("cities", {}).get(city)
            if not city_obj:
                raise HTTPException(status_code=404, detail="city_not_found")
            dishes = coverage.verified_dishes_all(city_obj)
            if not dishes:
                raise HTTPException(status_code=404, detail="city_not_found")
            resp = schemas.SpecialtiesResponse(
                supported=True,
                city=_city_summary(city, city_obj, len(dishes), lang),
                dishes=[_dish_schema(d, lang) for d in dishes],
            )
            return JSONResponse(content=resp.model_dump(), headers=_PUBLIC_CACHE)

        raise HTTPException(status_code=422, detail="city_or_coords_required")

    async def _execute_search(
        request: Request,
        *,
        lat: float,
        lon: float,
        radius: int,
        kind: schemas.PlaceKind,
        dish: str | None,
        city: str | None,
        lang: schemas.LangCode,
    ):
        cov = coverage.check_coverage(lat, lon)
        if cov is None:
            return JSONResponse(
                content=schemas.SearchResponse(
                    supported=False,
                    reason="outside_coverage",
                    places=[],
                    attribution="",
                ).model_dump(),
                headers=_NO_STORE,
            )

        r = _get_redis(request)
        client_ip = security.extract_client_ip(request)
        rl = await security.check_rate_limit(
            r,
            scope="search",
            ip=client_ip,
            limit=settings.WEB_API_RATE_LIMIT_PER_MIN,
            fallback_limiter=_get_limiter(request),
        )
        if not rl.allowed:
            return JSONResponse(
                status_code=429,
                content={"detail": "rate_limit_exceeded"},
                headers={**_NO_STORE, "Retry-After": str(rl.retry_after)},
            )

        data = specialties.load()
        dish_tokens: tuple[str, ...] = ()
        dish_spellings: tuple[str, ...] = ()
        resolved_dish_id: str | None = None
        resolved_dish_title: str | None = None
        target_city_id: str | None = None

        if dish is not None and dish.strip():
            raw_dish = dish.strip()
            if ":" in raw_dish:
                ref = raw_dish
            elif city and city.strip():
                ref = specialties.dish_ref(city.strip(), raw_dish)
            elif cov.in_city_radius:
                ref = specialties.dish_ref(cov.city_id, raw_dish)
            else:
                return JSONResponse(
                    status_code=404,
                    content={"detail": "dish_not_found"},
                    headers=_NO_STORE,
                )
            resolved = specialties.get_dish(ref, data)
            if resolved is None:
                return JSONResponse(
                    status_code=404,
                    content={"detail": "dish_not_found"},
                    headers=_NO_STORE,
                )
            dish_city, dish_obj = resolved
            if dish_obj.get("verified") is not True:
                return JSONResponse(
                    status_code=404,
                    content={"detail": "dish_not_found"},
                    headers=_NO_STORE,
                )
            target_city_id = str(dish_city["id"])
            resolved_dish_id = str(dish_obj["id"])
            resolved_dish_title = specialties.dish_title(dish_obj, lang)
            dish_tokens = specialties.venue_needles(dish_obj)
            dish_spellings = specialties.venue_spellings(dish_obj)
        elif city and city.strip() in data.get("cities", {}):
            target_city_id = city.strip()
        elif cov.in_city_radius:
            target_city_id = cov.city_id

        effective_providers = security.resolve_web_providers(degraded=rl.degraded)
        search_started = time.perf_counter()
        try:
            result = await places_service.search_places(
                lat=lat,
                lon=lon,
                radius=radius,
                min_rating=0.0,
                lang_code=lang,
                redis_conn=r,
                with_ratings=False,
                kind=kind,
                dish_tokens=dish_tokens,
                dish_spellings=dish_spellings,
                allowed_providers=effective_providers,
                allow_emergency=False,
            )
        except SearchUnavailable:
            if not rl.degraded and r is not None:
                await Analytics(r).track_web_search_failure()
            return JSONResponse(
                status_code=503,
                content={"detail": "search_unavailable"},
                headers=_NO_STORE,
            )

        latency_ms = int((time.perf_counter() - search_started) * 1000)
        top_places = result.places[:_MAX_WEB_PLACES]
        if not rl.degraded and r is not None:
            await Analytics(r).track_web_search(
                city_id=target_city_id,
                dish_id=resolved_dish_id,
                n_results=len(top_places),
                from_cache=result.from_cache,
                provider=result.provider,
                latency_ms=latency_ms,
            )
        bot_url = f"https://t.me/{_bot_username()}?start=web_{target_city_id or 'near'}"
        place_cards = [_to_place_card(results_view.view_place(p, lat, lon, lang, bot_url)) for p in top_places]

        partner_card: schemas.PartnerCard | None = None
        all_offers = await offers.list_offers(None if rl.degraded else r)
        picked_offer = offers.pick_nearby(all_offers, lat, lon)
        if picked_offer is not None:
            offer_obj, dist_m = picked_offer
            partner_card = _to_partner_card(offer_obj, dist_m, lang)
            if partner_card is not None and not rl.degraded:
                await _safe_incr(r, f"web:ad:served:{partner_card.id}")

        cpa_payload: schemas.CpaPayload | None = None
        overrides = {} if rl.degraded else await cpa.get_overrides(r)
        raw_cpa = cpa.links_for_point(lat, lon, lang, overrides=overrides)
        if raw_cpa:
            cpa_items: list[schemas.CpaLinkItem] = []
            for item in raw_cpa.get("items") or []:
                web_url = _rewrite_cpa_url_for_web(str(item.get("url") or ""))
                if not web_url:
                    continue
                cpa_items.append(
                    schemas.CpaLinkItem(
                        network=str(item.get("network") or ""),
                        label=str(item.get("label") or ""),
                        url=web_url,
                    )
                )
            if cpa_items:
                cpa_city_id = str(raw_cpa["city_id"])
                cpa_payload = schemas.CpaPayload(
                    city_id=cpa_city_id,
                    city_name=str(raw_cpa["city_name"]),
                    items=cpa_items,
                )
                if not rl.degraded:
                    await _safe_incr(r, f"web:cpa:served:{cpa_city_id}")

        attr_text = attr_util.attribution(result.provider, top_places)
        resp = schemas.SearchResponse(
            supported=True,
            reason=None,
            city_id=target_city_id,
            dish_id=resolved_dish_id,
            dish_title=resolved_dish_title,
            provider=result.provider,
            radius_asked=result.radius_asked or radius,
            radius_used=result.radius_used or radius,
            degraded=rl.degraded,
            places=place_cards,
            partner=partner_card,
            cpa=cpa_payload,
            attribution=attr_text,
            bot_url=bot_url,
        )
        return JSONResponse(content=resp.model_dump(), headers=_NO_STORE)

    @app.get("/v1/search", response_model=schemas.SearchResponse)
    async def search(
        request: Request,
        lat: float = Query(..., ge=-90.0, le=90.0),
        lon: float = Query(..., ge=-180.0, le=180.0),
        radius: int = Query(default=500, ge=100, le=1000),
        kind: schemas.PlaceKind = "all",
        dish: str | None = None,
        city: str | None = None,
        lang: schemas.LangCode = "en",
    ):
        return await _execute_search(
            request,
            lat=lat,
            lon=lon,
            radius=radius,
            kind=kind,
            dish=dish,
            city=city,
            lang=lang,
        )

    @app.post("/v1/search", response_model=schemas.SearchResponse)
    async def search_post(request: Request, payload: schemas.SearchRequest):
        return await _execute_search(
            request,
            lat=payload.lat,
            lon=payload.lon,
            radius=payload.radius,
            kind=payload.kind,
            dish=payload.dish,
            city=payload.city,
            lang=payload.lang,
        )

    @app.post("/v1/events", response_model=schemas.EventResponse)
    async def record_event(request: Request, payload: schemas.EventRequest):
        r = _get_redis(request)
        client_ip = security.extract_client_ip(request)
        rl = await security.check_rate_limit(
            r,
            scope="events",
            ip=client_ip,
            limit=settings.WEB_API_RATE_LIMIT_PER_MIN,
            fallback_limiter=_get_limiter(request),
        )
        if not rl.allowed:
            return JSONResponse(
                status_code=429,
                content={"detail": "rate_limit_exceeded"},
                headers={**_NO_STORE, "Retry-After": str(rl.retry_after)},
            )
        if rl.degraded or r is None:
            return JSONResponse(
                status_code=202,
                content=schemas.EventResponse(recorded=False).model_dump(),
                headers=_NO_STORE,
            )

        ev_type = payload.type
        item_id = payload.id.strip()
        if ev_type == "pageview":
            if not _PAGE_PATH_RE.match(item_id):
                raise HTTPException(status_code=422, detail="invalid_page_id")
            src = (payload.source or "").strip().lower() or None
            if src is not None and src not in _ALLOWED_PAGE_SOURCES:
                raise HTTPException(status_code=422, detail="invalid_page_source")
            await Analytics(r).track_web_pageview(page=item_id, source=src)
            return JSONResponse(
                status_code=200,
                content=schemas.EventResponse(recorded=True).model_dump(),
                headers=_NO_STORE,
            )
        if ev_type in ("ad_view", "ad_click"):
            known_offers = {str(o["id"]) for o in await offers.list_offers(r)}
            if item_id not in known_offers:
                raise HTTPException(status_code=422, detail="unknown_offer_id")
            suffix = "views" if ev_type == "ad_view" else "clicks"
            redis_key = f"web:ad:{suffix}:{item_id}"
        else:
            known_cities = specialties.load().get("cities", {})
            if item_id not in known_cities:
                raise HTTPException(status_code=422, detail="unknown_city_id")
            if ev_type == "cpa_view":
                redis_key = f"web:cpa:views:{item_id}"
            else:
                network = (payload.network or "").strip()
                overrides = await cpa.get_overrides(r)
                if not network or network not in cpa.network_ids(overrides):
                    raise HTTPException(status_code=422, detail="unknown_cpa_network")
                redis_key = f"web:cpa:clicks:{item_id}:{network}"

        ok = await _safe_incr(r, redis_key)
        return JSONResponse(
            status_code=200 if ok else 202,
            content=schemas.EventResponse(recorded=ok).model_dump(),
            headers=_NO_STORE,
        )

    return app
