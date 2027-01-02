# bot/services/offers.py
"""
Реестр гиперлокальных партнёрских офферов (bot/data/offers.json + живые правки в Redis)
и счётчики показов/кликов/маршрутов/промокодов.

Не зависит от полноты OSM: координаты, радиус и промокод вносятся из данных партнёра.
Инварианты:
  • радиус оффера ≤ 3000 м (MAX_RADIUS_M);
  • не более одного активного оффера одной категории в пересекающейся зоне;
  • обязательная пометка «Реклама» / «Партнёр» в UI (политика Telegram);
  • счётчики Redis (ad:views:{id}, ad:clicks:{id}, ad:routes:{id}, ad:promo:{id}) не протухают.
"""

import json
import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from redis.exceptions import RedisError

from bot.config import settings
from bot.utils.geospatial import calculate_distance, fmt_distance
from bot.utils.textfmt import clean, truncate

logger = logging.getLogger(__name__)

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "offers.json"
MAX_RADIUS_M = 3000
MIN_RADIUS_M = 50
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,39}$")

CATEGORIES = frozenset({"exchange", "rental", "tour", "food", "transfer", "sim"})
_CAT_ALIASES = {
    "обменник": "exchange",
    "прокат": "rental",
    "экскурсия": "tour",
    "еда": "food",
    "трансфер": "transfer",
    "сим": "sim",
}

_EXTRA_KEY = "offers:extra"  # hash offer_id -> json (добавлены через /offers add)
_TOGGLE_KEY = "offers:toggle"  # hash offer_id -> "1" | "0" (переключены через /offers toggle)


def bot_ads_allowed(lang_code: str) -> bool:
    """Разрешены ли B2B-слоты, CPA и купоны внутри Telegram-бота для языка пользователя."""
    disabled = {
        part.strip().lower()
        for part in (settings.BOT_ADS_DISABLED_LANGS or "").split(",")
        if part.strip()
    }
    return (lang_code or "").strip().lower() not in disabled


def normalize_category(raw: object) -> str:
    s = str(raw or "").strip().lower()
    return _CAT_ALIASES.get(s, s)


def validate_offer(o: Any, *, idx: int | str = 0) -> list[str]:
    """Валидация одного оффера. Возвращает список ошибок (пустой — валидно)."""
    errs: list[str] = []
    if not isinstance(o, dict):
        return [f"offer[{idx}]: должен быть объектом"]
    oid = o.get("id")
    if not isinstance(oid, str) or not _ID_RE.match(oid):
        errs.append(f"offer[{idx}]: некорректный id ({oid!r})")
    tag = str(oid or idx)

    if not isinstance(o.get("city"), str) or not o["city"].strip():
        errs.append(f"{tag}: пустой city")
    lat, lon = o.get("lat"), o.get("lon")
    if not isinstance(lat, int | float) or not (-90 <= float(lat) <= 90):
        errs.append(f"{tag}: некорректный lat")
    if not isinstance(lon, int | float) or not (-180 <= float(lon) <= 180):
        errs.append(f"{tag}: некорректный lon")

    rad = o.get("radius_m")
    if not isinstance(rad, int) or isinstance(rad, bool) or not (MIN_RADIUS_M <= rad <= MAX_RADIUS_M):
        errs.append(f"{tag}: radius_m должен быть от {MIN_RADIUS_M} до {MAX_RADIUS_M}")

    cat = normalize_category(o.get("category"))
    if cat not in CATEGORIES:
        errs.append(f"{tag}: неизвестная категория {o.get('category')!r}")

    if not isinstance(o.get("text_ru"), str) or not o["text_ru"].strip():
        errs.append(f"{tag}: пустой text_ru")
    url = o.get("url")
    if not isinstance(url, str) or not url.startswith("https://"):
        errs.append(f"{tag}: url должен начинаться с https://")
    if "active" in o and not isinstance(o["active"], bool):
        errs.append(f"{tag}: active должен быть true/false")
    if "dish_ids" in o:
        dids = o["dish_ids"]
        if not isinstance(dids, list) or not all(isinstance(x, str) and x.strip() for x in dids):
            errs.append(f"{tag}: dish_ids должен быть списком строк")
    return errs


def validate(data: Any) -> list[str]:
    """Валидация всего реестра offers.json, включая проверку на дубликаты в зоне."""
    if not isinstance(data, dict) or not isinstance(data.get("offers"), list):
        return ["offers.json: ожидается объект со списком offers"]
    errs: list[str] = []
    seen_ids: set[str] = set()
    active_list: list[dict[str, Any]] = []
    for i, o in enumerate(data["offers"]):
        oe = validate_offer(o, idx=i)
        errs.extend(oe)
        if oe:
            continue
        oid = o["id"]
        if oid in seen_ids:
            errs.append(f"{oid}: дублирующийся id")
        seen_ids.add(oid)
        if o.get("active", True):
            active_list.append(o)

    # Инвариант: не более одного активного оффера одной категории в пересекающейся зоне.
    for i, a in enumerate(active_list):
        ca = normalize_category(a["category"])
        for b in active_list[i + 1 :]:
            if normalize_category(b["category"]) != ca:
                continue
            dist = calculate_distance(float(a["lat"]), float(a["lon"]), float(b["lat"]), float(b["lon"]))
            if dist < max(int(a["radius_m"]), int(b["radius_m"])):
                errs.append(
                    f"{a['id']} и {b['id']}: пересечение активных офферов категории {ca!r} ({dist} м)"
                )
    return errs


@lru_cache(maxsize=1)
def load_static() -> list[dict[str, Any]]:
    """Статический реестр из bot/data/offers.json (кэшируется в памяти)."""
    if not DATA_PATH.exists():
        return []
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    errs = validate(data)
    if errs:
        logger.error("offers.json invalid: %s", "; ".join(errs))
        return []
    return list(data["offers"])


async def list_offers(r=None) -> list[dict[str, Any]]:
    """Все офферы: статика из offers.json + добавленные в Redis + флаги toggle."""
    by_id: dict[str, dict[str, Any]] = {o["id"]: dict(o) for o in load_static()}
    toggles: dict[str, str] = {}
    if r is not None:
        try:
            extra = await r.hgetall(_EXTRA_KEY)
            toggles = await r.hgetall(_TOGGLE_KEY)
        except RedisError as e:
            logger.warning("offers redis load failed: %s", e)
            extra = {}
        for oid, raw in extra.items():
            try:
                obj = json.loads(raw)
            except ValueError:
                continue
            if not validate_offer(obj, idx=oid):
                by_id[obj["id"]] = obj
    for oid, flag in toggles.items():
        if oid in by_id:
            by_id[oid]["active"] = flag == "1"
    return list(by_id.values())


async def get_offer(r, offer_id: str) -> dict[str, Any] | None:
    for o in await list_offers(r):
        if o["id"] == offer_id:
            return o
    return None


async def add_offer(r, offer: dict[str, Any]) -> list[str]:
    """Валидирует и добавляет оффер в Redis без редеплоя. Возвращает ошибки (пусто = успех)."""
    errs = validate_offer(offer)
    if errs:
        return errs
    existing = await list_offers(r)
    merged = [o for o in existing if o["id"] != offer["id"]] + [offer]
    errs = validate({"offers": merged})
    if errs:
        return errs
    await r.hset(_EXTRA_KEY, offer["id"], json.dumps(offer, ensure_ascii=False))
    await r.hdel(_TOGGLE_KEY, offer["id"])
    return []


async def toggle_offer(r, offer_id: str) -> bool | None:
    """Переключает active у оффера в Redis. Возвращает новое значение или None, если id не найден."""
    cur = await get_offer(r, offer_id)
    if cur is None:
        return None
    new_val = not bool(cur.get("active", True))
    await r.hset(_TOGGLE_KEY, offer_id, "1" if new_val else "0")
    return new_val


async def delete_offer(r, offer_id: str) -> bool:
    """Удаляет динамический оффер из Redis (статические из JSON только отключаются через toggle)."""
    removed = int(await r.hdel(_EXTRA_KEY, offer_id))
    await r.hdel(_TOGGLE_KEY, offer_id)
    return removed > 0


# --- Подбор офферов для слотов ---


def offer_title(offer: dict[str, Any], lang: str) -> str:
    ru = lang == "ru"
    title = offer.get("title_ru") if ru else offer.get("title_en") or offer.get("title_ru")
    return truncate(clean(title), 44)


def offer_text(offer: dict[str, Any], lang: str) -> str:
    ru = lang == "ru"
    text = offer.get("text_ru") if ru else offer.get("text_en") or offer.get("text_ru")
    return truncate(clean(text), 90)


def offer_map_url(offer: dict[str, Any]) -> str:
    return f"https://www.google.com/maps/search/?api=1&query={offer['lat']},{offer['lon']}"


def pick_nearby(
    offers: list[dict[str, Any]], lat: float, lon: float
) -> tuple[dict[str, Any], int] | None:
    """Слот 1 («Партнёр рядом»): лучший активный оффер (не top3/inline), в чей радиус попала точка."""
    best_by_cat: dict[str, tuple[int, int, dict[str, Any]]] = {}
    for o in offers:
        if not o.get("active", True) or o.get("slot") in ("top3", "inline"):
            continue
        dist = calculate_distance(lat, lon, float(o["lat"]), float(o["lon"]))
        if dist > int(o["radius_m"]):
            continue
        cat = normalize_category(o.get("category"))
        prio = int(o.get("priority", 0))
        cand = (-prio, dist, o)
        if cat not in best_by_cat or cand[:2] < best_by_cat[cat][:2]:
            best_by_cat[cat] = cand
    if not best_by_cat:
        return None
    _, dist, chosen = min(best_by_cat.values(), key=lambda x: (x[0], x[1]))
    return chosen, fmt_distance(dist)


def pick_sponsored_top3(
    offers: list[dict[str, Any]], lat: float, lon: float
) -> tuple[dict[str, Any], int] | None:
    """Спонсорская карточка в топ-3 выдачи (оффер с slot="top3" в радиусе точки)."""
    cands: list[tuple[int, int, dict[str, Any]]] = []
    for o in offers:
        if not o.get("active", True) or o.get("slot") != "top3":
            continue
        dist = calculate_distance(lat, lon, float(o["lat"]), float(o["lon"]))
        if dist > int(o["radius_m"]):
            continue
        cands.append((-int(o.get("priority", 0)), dist, o))
    if not cands:
        return None
    _, dist, chosen = min(cands, key=lambda x: (x[0], x[1]))
    return chosen, fmt_distance(dist)


_INLINE_TOURIST_CATS = frozenset({"exchange", "sim", "transfer", "rental"})


def pick_inline_pin(
    offers: list[dict[str, Any]], lat: float, lon: float
) -> tuple[dict[str, Any], int] | None:
    """Слот 3 («Inline-закреп»): первый пункт inline-выдачи @бота у туристических точек.

    Приоритет — офферы с slot="inline"; иначе туристические категории (обмен, SIM, трансфер, прокат).
    """
    cands: list[tuple[int, int, int, dict[str, Any]]] = []
    for o in offers:
        if not o.get("active", True) or o.get("slot") == "top3":
            continue
        slot = o.get("slot") or ""
        cat = normalize_category(o.get("category"))
        if slot != "inline" and cat not in _INLINE_TOURIST_CATS:
            continue
        dist = calculate_distance(lat, lon, float(o["lat"]), float(o["lon"]))
        if dist > int(o["radius_m"]):
            continue
        tier = 0 if slot == "inline" else 1
        cands.append((tier, -int(o.get("priority", 0)), dist, o))
    if not cands:
        return None
    _, _, dist, chosen = min(cands, key=lambda x: (x[0], x[1], x[2]))
    return chosen, fmt_distance(dist)


def pick_vote_coupon(
    offers: list[dict[str, Any]], lat: float, lon: float
) -> tuple[dict[str, Any], int] | None:
    """Купон-промокод по кнопке «был здесь» (👍): ближайший активный оффер с промокодом."""
    cands: list[tuple[int, int, int, dict[str, Any]]] = []
    for o in offers:
        if not o.get("active", True) or not (o.get("promo_code") or "").strip():
            continue
        dist = calculate_distance(lat, lon, float(o["lat"]), float(o["lon"]))
        if dist > int(o["radius_m"]):
            continue
        pref = 0 if o.get("coupon_on_vote") else 1
        cands.append((pref, -int(o.get("priority", 0)), dist, o))
    if not cands:
        return None
    _, _, dist, chosen = min(cands, key=lambda x: (x[0], x[1], x[2]))
    return chosen, fmt_distance(dist)


def pick_for_dishes(
    offers: list[dict[str, Any]], lat: float, lon: float, dish_ids: set[str]
) -> tuple[dict[str, Any], str, int] | None:
    """Слот 2 («Специалити-блок»): активный оффер партнёра, привязанный к одному из блюд города."""
    if not dish_ids:
        return None
    cands: list[tuple[int, int, dict[str, Any], str]] = []
    for o in offers:
        if not o.get("active", True):
            continue
        matched = [d for d in o.get("dish_ids") or [] if d in dish_ids]
        if not matched:
            continue
        dist = calculate_distance(lat, lon, float(o["lat"]), float(o["lon"]))
        if dist > int(o["radius_m"]):
            continue
        cands.append((-int(o.get("priority", 0)), dist, o, matched[0]))
    if not cands:
        return None
    _, dist, chosen, dish_id = min(cands, key=lambda x: (x[0], x[1]))
    return chosen, dish_id, fmt_distance(dist)


# --- Счётчики Redis (не протухают; очистка — экспортом) ---


async def _incr(r, key: str) -> None:
    if r is None:
        return
    try:
        await r.incr(key)
    except RedisError as e:
        logger.warning("ad counter %s failed: %s", key, e)


async def track_view(r, offer_id: str) -> None:
    await _incr(r, f"ad:views:{offer_id}")


async def track_click(r, offer_id: str) -> None:
    await _incr(r, f"ad:clicks:{offer_id}")


async def track_route(r, offer_id: str) -> None:
    await _incr(r, f"ad:routes:{offer_id}")


async def track_promo(r, offer_id: str) -> None:
    await _incr(r, f"ad:promo:{offer_id}")


async def get_stats(r, offer_ids: list[str]) -> dict[str, dict[str, int]]:
    """Сводка счётчиков по списку offer_id: {id: {views, clicks, routes, promo}}."""
    if r is None or not offer_ids:
        return {oid: {"views": 0, "clicks": 0, "routes": 0, "promo": 0} for oid in offer_ids}
    async with r.pipeline(transaction=False) as pipe:
        for oid in offer_ids:
            pipe.get(f"ad:views:{oid}")
            pipe.get(f"ad:clicks:{oid}")
            pipe.get(f"ad:routes:{oid}")
            pipe.get(f"ad:promo:{oid}")
        rows = await pipe.execute()
    out: dict[str, dict[str, int]] = {}
    for i, oid in enumerate(offer_ids):
        out[oid] = {
            "views": int(rows[4 * i] or 0),
            "clicks": int(rows[4 * i + 1] or 0),
            "routes": int(rows[4 * i + 2] or 0),
            "promo": int(rows[4 * i + 3] or 0),
        }
    return out
