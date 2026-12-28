# bot/services/results_view.py
"""
Модель представления выдачи для Rich-карточек и виджета + хранение состояния сообщения.

Карточка строится из «вида» (view) — простого JSON-словаря: шапка, три места в готовом для
показа виде, голоса, подвал. Рендереры в services/cards.py — чистые функции view → HTML,
поэтому микросостояния (✓ 👍 19, подтверждение «Точно закрыто?», серая строка закрытого места)
делаются перерисовкой того же вида без повторного поиска.

Хранение (Redis):
  ui:r:{chat}:{msg} — вид Rich-выдачи, VIEW_TTL. Пишется ТОЛЬКО если все места из открытых
                      источников (OSM/Geoapify/Overture, см. community.is_storable_place_id): данные
                      Foursquare/Mapbox на сервере не храним. Без сохранённого вида кнопки
                      работают как раньше (запись голоса + всплывающее уведомление).
  ui:w:{chat}:{msg} — для виджета: ТОЛЬКО place_id трёх мест (id хранить разрешено, как и в
                      отметках) + язык. Названия/рейтинги Foursquare живут в public_data
                      самого виджета — у Telegram, не у нас.
"""

import json
import logging
from typing import Any

from bot.services import community
from bot.services.translator import get_string
from bot.utils import hours, links
from bot.utils.geospatial import calculate_bearing, calculate_distance, fmt_distance
from bot.utils.textfmt import clean, truncate

logger = logging.getLogger(__name__)

VIEW_TTL = 2 * 86400
WIDGET_TTL = 7 * 86400

NAME_MAX = 40
CATEGORY_MAX = 28
STREET_MAX = 40

_ARROWS = ("⬆️", "↗️", "➡️", "↘️", "⬇️", "↙️", "⬅️", "↖️")

_CATEGORY_KEYS: dict[str, str] = {
    "restaurant": "cat_restaurant",
    "cafe": "cat_cafe",
    "café": "cat_cafe",
    "bar": "cat_bar",
    "pub": "cat_pub",
    "fast food": "cat_fast_food",
    "fast_food": "cat_fast_food",
    "food court": "cat_food_court",
    "food_court": "cat_food_court",
    "ice cream": "cat_ice_cream",
    "ice_cream": "cat_ice_cream",
    "beer garden": "cat_beer_garden",
    "biergarten": "cat_beer_garden",
}


def localize_category(raw: object, lang: str) -> str:
    """Локализует стандартные метки типа OSM/Geoapify/Overture только для отображения."""
    cleaned = clean(raw)
    if not cleaned:
        return ""
    key = _CATEGORY_KEYS.get(cleaned.casefold())
    return get_string(key, lang=lang) if key else cleaned


def arrow(bearing: float) -> str:
    """Азимут → стрелка (8 румбов): 140 м ↗️."""
    return _ARROWS[int(bearing / 45 + 0.5) % 8]


def street_of(vicinity: object) -> str:
    """Короткий адрес: первый сегмент до запятой («35 Hàng Thùng» из полного адреса)."""
    s = clean(vicinity)
    return truncate(s.split(",")[0].strip(), STREET_MAX) if s else ""


def view_place(
    place: dict[str, Any], user_lat: float, user_lon: float, lang: str, ref_link: str
) -> dict[str, Any]:
    """Место → словарь для показа (без пустых полей: их сегменты просто не рендерятся)."""
    vp: dict[str, Any] = {
        "pid": place.get("place_id") or "",
        "name": truncate(clean(place.get("name")) or "—", NAME_MAX),
        "cat": truncate(localize_category(place.get("primary_type"), lang), CATEGORY_MAX),
        "street": street_of(place.get("vicinity")),
        "map": links.map_url(place),
        "share": links.share_url(place, ref_link, lang),
    }
    if place.get("lat") is not None and place.get("lon") is not None:
        plat, plon = float(place["lat"]), float(place["lon"])
        vp["dist"] = fmt_distance(calculate_distance(user_lat, user_lon, plat, plon))
        vp["arrow"] = arrow(calculate_bearing(user_lat, user_lon, plat, plon))
        vp["lat"], vp["lon"] = round(plat, 5), round(plon, 5)
    rating = place.get("rating")
    if isinstance(rating, int | float):
        vp["rating"] = float(rating)
        vp["rsrc"] = place.get("rating_src") or "provider"
        vp["rn"] = int(place.get("user_ratings_total") or 0)
    price = place.get("price")
    if isinstance(price, int) and 1 <= price <= 4:
        vp["price"] = price
    if place.get("photo_url"):
        vp["photo"] = place["photo_url"]
    if place.get("opening_hours"):
        h_lat = float(place["lat"]) if place.get("lat") is not None else user_lat
        h_lon = float(place["lon"]) if place.get("lon") is not None else user_lon
        formatted = hours.format_hours(place["opening_hours"], lang, lat=h_lat, lon=h_lon)
        if formatted:
            vp["hours"] = formatted
    if place.get("likely_closed"):
        vp["likely_closed"] = True
    votes = place.get("votes") or {}
    vp["up"], vp["down"] = int(votes.get("up", 0)), int(votes.get("down", 0))
    return vp


def kind_title(lang: str, kind: str) -> str:
    return get_string(f"rich_kind_{kind}", lang=lang)


def partner_view(offer: dict[str, Any], dist_m: int, lang: str) -> dict[str, Any]:
    """Партнёрский оффер → компактный словарь для Слота 1 («Партнёр рядом»)."""
    from bot.services import offers

    return {
        "id": offer["id"],
        "dist": dist_m,
        "title": offers.offer_title(offer, lang),
        "text": offers.offer_text(offer, lang),
        "url": offer["url"],
        "map": offers.offer_map_url(offer),
        "promo": clean(offer.get("promo_code") or ""),
    }


def build_view(
    *,
    lang: str,
    tier: str,  # "free" | "paid"
    places: list[dict[str, Any]],
    user_lat: float,
    user_lon: float,
    ref_link: str,
    kind: str,
    radius: int,
    label: str | None = None,
    dish: str | None = None,
    dish_ref: str | None = None,
    dish_photo: dict[str, str] | None = None,
    notes: list[str] | None = None,
    cta: dict[str, str] | None = None,
    dishes: dict[str, Any] | None = None,
    sponsored: dict[str, Any] | None = None,
    partner: dict[str, Any] | None = None,
    cpa: dict[str, Any] | None = None,
    footer: list[str] | None = None,
) -> dict[str, Any]:
    """Вид выдачи. notes/footer — уже экранированные строки (inline-разметка допустима)."""
    vps = [view_place(p, user_lat, user_lon, lang, ref_link) for p in places]
    return {
        "v": 1,
        "lang": lang,
        "tier": tier,
        "kind": kind,
        "radius": radius,
        "label": label,
        "dish": dish,
        "dish_ref": dish_ref,
        "dish_photo": dish_photo,
        "notes": notes or [],
        "places": vps,
        "mine": {},  # pid → "up" | "down"
        "closed": [],  # pid, отмеченные этим пользователем как закрытые
        "confirm": {},  # pid → unix-время запроса подтверждения «Точно закрыто?»
        "cta": cta,  # {"text", "data"} — акцентная кнопка апселла или None
        "dishes": dishes,  # {"summary", "items": [...], "partner": ...} или None
        "sponsored": sponsored,  # Спонсорская карточка в топ-3 или None
        "partner": partner,  # Слот 1 («Партнёр рядом») или None
        "cpa": cpa,  # CPA-ссылки города (Tripster/GYG/Klook/Airalo) или None
        "footer": footer or [],
        "storable": all(community.is_storable_place_id(vp["pid"]) for vp in vps),
    }


def find_place(view: dict[str, Any], pid: str) -> dict[str, Any] | None:
    return next((vp for vp in view.get("places", []) if vp.get("pid") == pid), None)


# --- хранение ---


def _rkey(chat_id: int, message_id: int) -> str:
    return f"ui:r:{chat_id}:{message_id}"


def _wkey(chat_id: int, message_id: int) -> str:
    return f"ui:w:{chat_id}:{message_id}"


async def save_view(r, chat_id: int, message_id: int, view: dict[str, Any]) -> bool:
    """Сохраняет вид, если это разрешено (только OSM/Geoapify/Overture). True — сохранён."""
    if not view.get("storable"):
        return False
    try:
        await r.set(_rkey(chat_id, message_id), json.dumps(view, ensure_ascii=False), ex=VIEW_TTL)
        return True
    except Exception:  # noqa: BLE001 — без сохранённого вида кнопки всё равно работают
        logger.warning("view save failed")
        return False


async def load_view(r, chat_id: int, message_id: int) -> dict[str, Any] | None:
    try:
        raw = await r.get(_rkey(chat_id, message_id))
        return json.loads(raw) if raw else None
    except Exception:  # noqa: BLE001
        logger.warning("view load failed")
        return None


async def save_widget(r, chat_id: int, message_id: int, pids: list[str], lang: str) -> None:
    try:
        await r.set(
            _wkey(chat_id, message_id), json.dumps({"p": pids, "l": lang}), ex=WIDGET_TTL
        )
    except Exception:  # noqa: BLE001
        logger.warning("widget state save failed")


async def load_widget(r, chat_id: int, message_id: int) -> dict[str, Any] | None:
    try:
        raw = await r.get(_wkey(chat_id, message_id))
        return json.loads(raw) if raw else None
    except Exception:  # noqa: BLE001
        logger.warning("widget state load failed")
        return None


async def votes_snapshot(r, uid: int, pids: list[str]) -> list[list[int]]:
    """[[up, down, mine(1/-1/0), closed_by_me(0/1)], …] — живые данные из community-ключей."""
    async with r.pipeline(transaction=False) as pipe:
        for pid in pids:
            pipe.hgetall(f"place:votes:{pid}")
            pipe.hget(f"place:voters:{pid}", str(uid))
            pipe.hexists(f"place:closed:{pid}", str(uid))
        rows = await pipe.execute()
    out = []
    for i in range(len(pids)):
        h, mine, closed = rows[3 * i] or {}, rows[3 * i + 1], rows[3 * i + 2]
        up, down = max(int(h.get("up", 0)), 0), max(int(h.get("down", 0)), 0)
        out.append([up, down, 1 if mine == "u" else -1 if mine == "d" else 0, int(bool(closed))])
    return out
