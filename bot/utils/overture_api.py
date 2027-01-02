# bot/utils/overture_api.py
"""
Overture Maps Places — локальный статичный провайдер (SQLite, без сети, ключей и квот).

Данные — выжимка ежемесячного релиза Overture Maps Foundation (лицензия CDLA
Permissive 2.0: хранить и кэшировать разрешено, в отличие от Foursquare). Базу
собирает scripts/overture_sync.py; между релизами она не меняется.

Что даёт: название, координаты, тип (Café / Restaurant / Bar…), подкатегорию
taxonomy (japanese_restaurant, dessert_shop…) и адрес. Чего нет: рейтингов
(места показываются «ближайшими», как у Geoapify/Overpass) и часов работы
(статус «неизвестно»). Свежесть — до месяца: только что открывшиеся места
появятся после следующей выжимки, закрывшиеся до этого — отметкой «закрыто»
от пользователей (community-механика оркестратора).

Оркестратор кэширует ответы по ячейке, как у OSM-провайдеров: единого механизма
проще не делать, а перечитывать SQLite из кэша Redis быстрее только символически.
Доступность: файла нет — провайдер молча пропускается, цепочка идёт дальше
(Geoapify → FSQ → Mapbox); таймаутов и retry у локальной базы не бывает.

Атрибуция: © Overture Maps Foundation (лицензия CDLA Permissive 2.0).
"""

import asyncio
import logging
import math
import sqlite3
import time
from pathlib import Path
from typing import Any

from bot.config import settings
from bot.utils.geospatial import calculate_distance

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LIMIT = 500  # потолок одного запроса: как «глубокий» лимит Geoapify

# kind → метки типа в БД (метки те же, что у Overpass/Geoapify — см. scripts/overture_sync.py)
KIND_CATEGORIES: dict[str, tuple[str, ...]] = {
    "cafe": ("Café",),
    "restaurant": ("Restaurant", "Fast food", "Food court"),
    "bar": ("Bar",),
}
KIND_CATEGORIES["all"] = tuple(dict.fromkeys(cat for cats in KIND_CATEGORIES.values() for cat in cats))

_SQL_SELECT = (
    "SELECT id, name, lat, lng, category, subtype, address, locality FROM places "
    "WHERE lat BETWEEN ? AND ? AND lng BETWEEN ? AND ? "
    "AND category IN ({ph}) ORDER BY abs(lat - ?) + abs(lng - ?) LIMIT ?"
)

# Проверка доступности с кэшем: stat на каждый поиск не нужен, состояния меняются
# только когда scripts/overture_sync.py заменяет файл (раз в месяц).
_availability_cache: tuple[float, str, bool] = (0.0, "", False)
_AVAILABILITY_TTL_SEC = 60.0


def _db_path(db_path: str | None = None) -> Path:
    """Путь к базе: настройка относительна корня проекта, либо абсолютная."""
    raw = Path(db_path or settings.OVERTURE_DB).expanduser()
    return raw.resolve() if raw.is_absolute() else (ROOT / raw).resolve()


def overture_available(db_path: str | None = None) -> bool:
    """База существует и это файл. Результат кэшируется на минуту."""
    global _availability_cache
    path = _db_path(db_path)
    now = time.monotonic()
    key = str(path)
    if _availability_cache[1] == key and now - _availability_cache[0] < _AVAILABILITY_TTL_SEC:
        return _availability_cache[2]
    ok = path.is_file()
    if ok != _availability_cache[2] or _availability_cache[1] != key:
        logger.info("Overture DB %s: %s", key, "доступна" if ok else "не найдена — провайдер пропускается")
    _availability_cache = (now, key, ok)
    return ok


def _row_to_place(row: tuple[Any, ...]) -> dict[str, Any]:
    """Строка БД → формат места оркестратора (как у Geoapify/Overpass, поле rating=None)."""
    pid, name, lat, lng, category, subtype, address, locality = row
    return {
        "place_id": f"overture:{pid}",
        "name": name or "",
        "unnamed": not name,
        "rating": None,
        "user_ratings_total": 0,
        "primary_type": category,
        "lat": lat,
        "lon": lng,
        "vicinity": address,
        "locality": locality,
        "photo_url": None,
        "opening_hours": None,  # в Overture часов работы нет — статус «неизвестно»
        "source": "overture",
        "raw_categories": [c for c in (subtype, category) if c],
    }


def _search_sync(
    db_path: Path, lat: float, lon: float, radius: int, categories: tuple[str, ...], limit: int
) -> list[dict[str, Any]]:
    """Прямоугольник по индексу (lat, lng) → точный радиус → сортировка по расстоянию."""
    dlat = radius / 111_320.0
    dlon = radius / (111_320.0 * max(math.cos(math.radians(lat)), 0.2))
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
    try:
        ph = ", ".join("?" for _ in categories)
        rows = con.execute(
            _SQL_SELECT.format(ph=ph),
            (
                lat - dlat,
                lat + dlat,
                lon - dlon,
                lon + dlon,
                *categories,
                lat,
                lon,
                limit,
            ),
        ).fetchall()
    finally:
        con.close()
    places = []
    for row in rows:
        d = calculate_distance(lat, lon, float(row[2]), float(row[3]))
        if d <= radius:
            places.append((d, row))
    places.sort(key=lambda x: x[0])
    return [_row_to_place(row) for _, row in places]


async def find_places_overture(
    lat: float,
    lon: float,
    radius: int,
    kind: str = "all",
    limit: int = DEFAULT_LIMIT,
    db_path: str | None = None,
) -> list[dict[str, Any]] | None:
    """Заведения вокруг точки, ближайшие первыми.

    None — база недоступна (файла нет / сбой чтения): цепочка провайдеров идёт дальше.
    [] — база есть, но в радиусе нет заведений.
    """
    path = _db_path(db_path)
    if not overture_available(str(path)):
        return None
    categories = KIND_CATEGORIES.get(kind, KIND_CATEGORIES["all"])
    try:
        return await asyncio.to_thread(_search_sync, path, lat, lon, radius, categories, limit)
    except sqlite3.Error as e:
        logger.warning("Overture DB failed: %s", e)
        return None
