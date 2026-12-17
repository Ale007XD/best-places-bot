# bot/services/cpa.py
"""
Автоматический CPA-слой (Спринт 3): Travelpayouts (Tripster, Klook, Airalo) + GetYourGuide.

Ссылки строятся по городу точки поиска (через specialties.detect_city) с обязательной UTM-разметкой
и партнёрскими маркерами из .env. Если маркеры не заданы — CPA-блок не показывается вовсе
(никаких «пустых» или немонетизированных ссылок).

Счётчики Redis (не протухают):
  cpa:views:{city_id}
  cpa:clicks:{city_id}:{network}
"""

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from redis.exceptions import RedisError

from bot.config import settings
from bot.services import specialties
from bot.services.translator import get_string

logger = logging.getLogger(__name__)

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "cpa.json"
NETWORKS = ("tripster", "gyg", "klook", "airalo")


@lru_cache(maxsize=1)
def load() -> dict[str, Any]:
    if not DATA_PATH.exists():
        return {"cities": {}}
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))


def _utm(city_id: str, network: str) -> dict[str, str]:
    return {
        "utm_source": "bestplacesbot",
        "utm_medium": "telegram",
        "utm_campaign": f"cpa_{city_id}",
        "utm_content": network,
    }


def _tp_wrap(target_url: str, marker: str, network: str, sub_id: str) -> str | None:
    """Обёртка редиректа Travelpayouts: promo_id (p) и redirect_url читаются из bot/data/cpa.json."""
    tp_cfg = load().get("travelpayouts") or {}
    promo_id = (tp_cfg.get("promo_ids") or {}).get(network)
    if not promo_id:
        return None
    redirect_url = str(tp_cfg.get("redirect_url") or "").strip()
    if not redirect_url:
        return None
    params: dict[str, Any] = {"marker": marker, "p": promo_id, "u": target_url, "sub_id": sub_id}
    trs = (settings.CPA_TRAVELPAYOUTS_TRS or "").strip()
    if trs:
        params["trs"] = trs
    return f"{redirect_url}?{urlencode(params)}"


def build_url(city_id: str, network: str) -> str | None:
    """Партнёрская ссылка с UTM для города и сети, или None если маркер или promo_id не задан."""
    city = load().get("cities", {}).get(city_id)
    if not city:
        return None
    utm = _utm(city_id, network)
    tp_marker = (settings.CPA_TRAVELPAYOUTS_MARKER or "").strip()
    gyg_id = (settings.CPA_GYG_PARTNER_ID or "").strip()
    airalo_ref = (settings.CPA_AIRALO_REF or "").strip()

    if network == "tripster" and tp_marker:
        slug = city.get("tripster_slug") or city_id
        base = f"https://experience.tripster.ru/experience/{slug}/?{urlencode(utm)}"
        return _tp_wrap(base, tp_marker, "tripster", f"{city_id}_tripster")

    if network == "gyg" and gyg_id:
        q = urlencode({"q": city.get("gyg_query") or city["name_en"], "partner_id": gyg_id, **utm})
        return f"https://www.getyourguide.com/s/?{q}"

    if network == "klook" and tp_marker:
        slug = city.get("klook_slug") or city_id
        base = f"https://www.klook.com/en-US/city/{slug}/?{urlencode(utm)}"
        return _tp_wrap(base, tp_marker, "klook", f"{city_id}_klook")

    if network == "airalo" and (airalo_ref or tp_marker):
        country = city.get("country") or "vietnam"
        params = dict(utm)
        if airalo_ref:
            params["ref"] = airalo_ref
        base = f"https://www.airalo.com/{country}-esim?{urlencode(params)}"
        return (
            _tp_wrap(base, tp_marker, "airalo", f"{city_id}_airalo")
            if tp_marker and not airalo_ref
            else base
        )

    return None


def links_for_point(lat: float, lon: float, lang: str) -> dict[str, Any] | None:
    """Набор активных CPA-ссылок для города точки (макс. 3 кнопки в 1 ряд) или None."""
    city = specialties.detect_city(lat, lon)
    if not city:
        return None
    cid = city["id"]
    city_cfg = load().get("cities", {}).get(cid)
    if not city_cfg:
        return None

    # Для русскоязычных приоритет: Tripster → Airalo → GYG/Klook; для остальных: GYG → Klook → Airalo
    order = ("tripster", "airalo", "gyg", "klook") if lang == "ru" else ("gyg", "klook", "airalo", "tripster")
    items: list[dict[str, str]] = []
    for net in order:
        url = build_url(cid, net)
        if not url:
            continue
        items.append(
            {
                "network": net,
                "label": get_string(f"cpa_btn_{net}", lang=lang),
                "data": f"cpa:{cid}:{net}",
                "url": url,
            }
        )
        if len(items) >= 3:
            break
    if not items:
        return None
    city_name = city_cfg["name_ru"] if lang == "ru" else city_cfg["name_en"]
    return {"city_id": cid, "city_name": city_name, "items": items}


# --- Redis-счётчики (без TTL) ---


async def track_view(r, city_id: str) -> None:
    if r is None:
        return
    try:
        await r.incr(f"cpa:views:{city_id}")
    except RedisError as e:
        logger.warning("cpa view counter failed: %s", e)


async def track_click(r, city_id: str, network: str) -> None:
    if r is None:
        return
    try:
        await r.incr(f"cpa:clicks:{city_id}:{network}")
    except RedisError as e:
        logger.warning("cpa click counter failed: %s", e)


async def get_stats(r) -> dict[str, dict[str, int]]:
    """Сводка CPA по всем городам с ненулевыми показами или кликами."""
    if r is None:
        return {}
    cities = list(load().get("cities", {}))
    async with r.pipeline(transaction=False) as pipe:
        for cid in cities:
            pipe.get(f"cpa:views:{cid}")
            for net in NETWORKS:
                pipe.get(f"cpa:clicks:{cid}:{net}")
        rows = await pipe.execute()
    step = 1 + len(NETWORKS)
    out: dict[str, dict[str, int]] = {}
    for i, cid in enumerate(cities):
        chunk = rows[i * step : (i + 1) * step]
        views = int(chunk[0] or 0)
        clicks = {net: int(chunk[1 + j] or 0) for j, net in enumerate(NETWORKS)}
        if views or any(clicks.values()):
            out[cid] = {"views": views, **clicks}
    return out
