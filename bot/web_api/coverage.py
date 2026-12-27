"""Динамический расчёт гео-покрытия Web API по bot/data/specialties.json."""

from typing import Any, NamedTuple

from bot.config import settings
from bot.services import specialties
from bot.utils.geospatial import calculate_distance


class CoverageMatch(NamedTuple):
    city_id: str
    city: dict[str, Any]
    distance_m: float
    in_city_radius: bool


def verified_dishes_all(city: dict[str, Any]) -> list[dict[str, Any]]:
    """Все блюда с verified=True (без учёта SPECIALTIES_SHOW_UNVERIFIED и лимита MAX_DISHES)."""
    shown = [d for d in city.get("specialties", []) if d.get("verified") is True]
    shown.sort(
        key=lambda d: specialties._LOCALITY_RANK.get(  # noqa: SLF001
            d.get("locality_type", ""), specialties._LOCALITY_DEFAULT  # noqa: SLF001
        )
    )
    return shown


def verified_cities(data: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Города словаря, у которых есть хотя бы одно блюдо с verified=True."""
    src = data if data is not None else specialties.load()
    return {
        cid: city
        for cid, city in src.get("cities", {}).items()
        if verified_dishes_all(city)
    }


def check_coverage(
    lat: float,
    lon: float,
    data: dict[str, Any] | None = None,
) -> CoverageMatch | None:
    """Проверяет, попадает ли точка в расширенную зону покрытия ближайшего verified-города."""
    cities = verified_cities(data)
    if not cities:
        return None
    best: tuple[float, str, dict[str, Any]] | None = None
    for cid, city in cities.items():
        center = city.get("center") or {}
        clat, clon = float(center["lat"]), float(center["lon"])
        dist_m = float(calculate_distance(lat, lon, clat, clon))
        if best is None or dist_m < best[0]:
            best = (dist_m, cid, city)
    assert best is not None
    dist_m, cid, city = best
    radius_km = float(city["radius_km"])
    max_km = max(radius_km * float(settings.WEB_API_COVERAGE_FACTOR), float(settings.WEB_API_MIN_COVERAGE_KM))
    if dist_m > max_km * 1000.0:
        return None
    return CoverageMatch(
        city_id=cid,
        city=city,
        distance_m=dist_m,
        in_city_radius=(dist_m <= radius_km * 1000.0),
    )
