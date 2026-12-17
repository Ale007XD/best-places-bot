# bot/services/cpa.py
"""
Декларативный CPA-слой: все сети, шаблоны URL, promo_id и порядок задаются в bot/data/cpa.json
без хардкода названий сетей в Python.

Поддерживаемые режимы сети (поле mode в cpa.json):
  - "direct"       — прямая партнёрка (env-переменная из direct_env → query-параметр direct_param)
  - "tp"           — Travelpayouts (short_url с ?sub_id= или tp.media/r с tp_promo_id + marker + trs)
  - "direct_or_tp" — прямая партнёрка, если задан direct_env, иначе Travelpayouts

Счётчики Redis (не протухают):
  cpa:views:{city_id}
  cpa:clicks:{city_id}:{network}
"""

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from redis.exceptions import RedisError

from bot.config import settings
from bot.services import specialties
from bot.services.translator import get_string

logger = logging.getLogger(__name__)

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "cpa.json"


@lru_cache(maxsize=1)
def load() -> dict[str, Any]:
    if not DATA_PATH.exists():
        return {"networks": {}, "cities": {}}
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))


def network_ids() -> tuple[str, ...]:
    """Список всех объявленных CPA-сетей из cpa.json."""
    return tuple((load().get("networks") or {}).keys())


def label_for(network: str, lang: str) -> str:
    """Подпись кнопки сети: локаль по label_key либо label_ru / label_en из cpa.json."""
    cfg = (load().get("networks") or {}).get(network) or {}
    key = cfg.get("label_key")
    if key:
        return get_string(key, lang=lang)
    if lang == "ru":
        return str(cfg.get("label_ru") or cfg.get("label_en") or network)
    return str(cfg.get("label_en") or cfg.get("label_ru") or network)


def _utm(city_id: str, network: str) -> dict[str, str]:
    return {
        "utm_source": "bestplacesbot",
        "utm_medium": "telegram",
        "utm_campaign": f"cpa_{city_id}",
        "utm_content": network,
    }


def _append_query(url: str, extra: dict[str, Any]) -> str:
    parts = urlsplit(url)
    pairs = dict(parse_qsl(parts.query, keep_blank_values=True))
    for k, v in extra.items():
        if v is not None and v != "":
            pairs[k] = str(v)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs), parts.fragment))


def _render_template(template: str, city_id: str, city: dict[str, Any]) -> str:
    vals = {
        "city_id": quote(city_id, safe=""),
        "country": quote(str(city.get("country") or "vietnam"), safe=""),
        "name_en": quote(str(city.get("name_en") or city_id), safe=""),
        "tripster_slug": quote(str(city.get("tripster_slug") or city_id), safe=""),
        "gyg_query": quote(str(city.get("gyg_query") or city.get("name_en") or city_id), safe=""),
        "klook_slug": quote(str(city.get("klook_slug") or city_id), safe=""),
    }
    return template.format(**vals)


def _tp_wrap(target_url: str, marker: str, promo_id: int, sub_id: str) -> str | None:
    tp_cfg = load().get("travelpayouts") or {}
    redirect_url = str(tp_cfg.get("redirect_url") or "").strip()
    if not redirect_url or not promo_id:
        return None
    params: dict[str, Any] = {"marker": marker, "p": promo_id, "u": target_url, "sub_id": sub_id}
    trs = (settings.CPA_TRAVELPAYOUTS_TRS or "").strip()
    if trs:
        params["trs"] = trs
    return f"{redirect_url}?{urlencode(params)}"


def build_url(city_id: str, network: str) -> str | None:
    """Партнёрская ссылка с UTM для города и сети по конфигу cpa.json, или None если не настроена."""
    data = load()
    city = (data.get("cities") or {}).get(city_id)
    cfg = (data.get("networks") or {}).get(network)
    if not city or not cfg:
        return None

    mode = str(cfg.get("mode") or "tp")
    sub_id = f"{city_id}_{network}"
    utm = _utm(city_id, network)

    # 1. Прямая партнёрка (если режим direct / direct_or_tp и задана env-переменная)
    direct_env = str(cfg.get("direct_env") or "").strip()
    direct_val = str(getattr(settings, direct_env, "") or "").strip() if direct_env else ""
    template = str(cfg.get("url_template") or "").strip()
    if direct_val and mode in ("direct", "direct_or_tp") and template:
        direct_param = str(cfg.get("direct_param") or "ref")
        base = _render_template(template, city_id, city)
        return _append_query(base, {direct_param: direct_val, **utm})

    if mode == "direct":
        return None

    # 2. Короткая ссылка Travelpayouts (tp.st/...) из cpa.json + динамический sub_id
    short_url = str(cfg.get("short_url") or "").strip()
    if short_url:
        return _append_query(short_url, {"sub_id": sub_id})

    # 3. Стандартный редирект Travelpayouts (tp.media/r?marker=...&p=...&u=...)
    tp_marker = (settings.CPA_TRAVELPAYOUTS_MARKER or "").strip()
    promo_id = int(cfg.get("tp_promo_id") or 0)
    if tp_marker and promo_id > 0 and template:
        base = _append_query(_render_template(template, city_id, city), utm)
        return _tp_wrap(base, tp_marker, promo_id, sub_id)

    return None


def links_for_point(lat: float, lon: float, lang: str) -> dict[str, Any] | None:
    """Набор активных CPA-ссылок для города точки (макс. 3 кнопки в 1 ряд) или None."""
    city = specialties.detect_city(lat, lon)
    if not city:
        return None
    cid = city["id"]
    data = load()
    city_cfg = (data.get("cities") or {}).get(cid)
    if not city_cfg:
        return None

    order_cfg = data.get("order") or {}
    order = order_cfg.get(lang) or order_cfg.get("default") or list(network_ids())
    nets = data.get("networks") or {}
    items: list[dict[str, str]] = []
    for net in order:
        cfg = nets.get(net) or {}
        if lang in (cfg.get("exclude_langs") or ()):
            continue
        url = build_url(cid, net)
        if not url:
            continue
        items.append(
            {
                "network": net,
                "label": label_for(net, lang),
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
    cities = list(load().get("cities") or {})
    nets = network_ids()
    if not cities or not nets:
        return {}
    async with r.pipeline(transaction=False) as pipe:
        for cid in cities:
            pipe.get(f"cpa:views:{cid}")
            for net in nets:
                pipe.get(f"cpa:clicks:{cid}:{net}")
        rows = await pipe.execute()
    step = 1 + len(nets)
    out: dict[str, dict[str, int]] = {}
    for i, cid in enumerate(cities):
        chunk = rows[i * step : (i + 1) * step]
        views = int(chunk[0] or 0)
        clicks = {net: int(chunk[1 + j] or 0) for j, net in enumerate(nets)}
        if views or any(clicks.values()):
            out[cid] = {"views": views, **clicks}
    return out
