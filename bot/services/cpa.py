# bot/services/cpa.py
"""
Декларативный CPA-слой: базовые сети, шаблоны URL и порядок задаются в bot/data/cpa.json
без хардкода названий сетей в Python, а живые ссылки и смена партнёров на лету управляются
через Redis (`/cpa`) и запасной слой `CPA_SHORT_URLS` в `.env`.

Приоритет резолва ссылки для сети:
  1. Redis-оверрайд (`cpa:overrides` через `/cpa set|on|off|del`) — позволяет менять партнёра
     и добавлять новые сети прямо из Telegram без SSH и рестарта.
  2. Прямая партнёрка (`direct_env`, например `CPA_AIRALO_REF`, `CPA_GYG_PARTNER_ID`).
  3. `CPA_SHORT_URLS` в `.env` (`airalo=https://...,gettransfer=...` или JSON-объект).
  4. Поле `short_url` в `bot/data/cpa.json`.
  5. Стандартный редирект Travelpayouts (`tp.media/r?marker=...&p=...&u=...`).

Счётчики Redis (не протухают):
  cpa:views:{city_id}
  cpa:clicks:{city_id}:{network}
  cpa:overrides (hash: network -> JSON {url, label_ru, label_en, active})
"""

import json
import logging
import re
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
REDIS_OVERRIDES_KEY = "cpa:overrides"
_NET_RE = re.compile(r"^[a-z0-9_]{1,24}$")


@lru_cache(maxsize=1)
def load() -> dict[str, Any]:
    if not DATA_PATH.exists():
        return {"networks": {}, "cities": {}}
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))


def parse_short_urls_env(raw: str | None = None) -> dict[str, str]:
    """Разбирает `CPA_SHORT_URLS` из `.env`: `net=https://...,net2=https://...` или JSON-словарь."""
    text = (settings.CPA_SHORT_URLS if raw is None else raw or "").strip()
    if not text:
        return {}
    out: dict[str, str] = {}
    if text.startswith("{"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                for k, v in obj.items():
                    nk = str(k).strip().lower()
                    nv = str(v).strip()
                    if _NET_RE.match(nk) and nv.startswith("https://"):
                        out[nk] = nv
        except ValueError:
            logger.warning("CPA_SHORT_URLS: невалидный JSON")
        return out
    for part in text.split(","):
        item = part.strip()
        if not item or "=" not in item:
            continue
        k, v = item.split("=", 1)
        nk, nv = k.strip().lower(), v.strip()
        if _NET_RE.match(nk) and nv.startswith("https://"):
            out[nk] = nv
    return out


def network_ids(overrides: dict[str, dict[str, Any]] | None = None) -> tuple[str, ...]:
    """Список всех CPA-сетей: из cpa.json + динамических из Redis и CPA_SHORT_URLS."""
    ids: list[str] = list((load().get("networks") or {}).keys())
    seen = set(ids)
    for src in (overrides or {}, parse_short_urls_env()):
        for net in src:
            if net not in seen:
                ids.append(net)
                seen.add(net)
    return tuple(ids)


def label_for(
    network: str,
    lang: str,
    overrides: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Подпись кнопки сети: Redis-оверрайд → локаль по label_key → label_ru/label_en из cpa.json."""
    ov = (overrides or {}).get(network) or {}
    if lang == "ru" and ov.get("label_ru"):
        return str(ov["label_ru"])
    if lang != "ru" and (ov.get("label_en") or ov.get("label_ru")):
        return str(ov.get("label_en") or ov.get("label_ru"))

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


def _city_meta(city_id: str) -> dict[str, Any] | None:
    """Метаданные города для CPA: из cpa.json, а если там нет — автофолбэк из specialties.json."""
    data = load()
    explicit = (data.get("cities") or {}).get(city_id)
    if explicit:
        return explicit
    sp_city = (specialties.load().get("cities") or {}).get(city_id)
    if not sp_city:
        return None
    cc = str(sp_city.get("country_code") or "").upper()
    slugs = data.get("country_slugs") or {}
    country = str(slugs.get(cc) or cc.lower() or "vietnam")
    name_en = str(sp_city.get("name_en") or city_id.replace("_", " ").title())
    name_ru = str(sp_city.get("name_ru") or name_en)
    return {
        "name_ru": name_ru,
        "name_en": name_en,
        "country": country,
        "tripster_slug": city_id,
        "gyg_query": name_en,
        "klook_slug": city_id.replace("_", "-"),
    }


def build_url(
    city_id: str,
    network: str,
    overrides: dict[str, dict[str, Any]] | None = None,
) -> str | None:
    """Партнёрская ссылка с UTM/sub_id для города и сети, или None если сеть не настроена/выключена."""
    data = load()
    city = _city_meta(city_id)
    if not city:
        return None

    ov = (overrides or {}).get(network)
    if ov is not None and ov.get("active") is False:
        return None

    sub_id = f"{city_id}_{network}"

    # 1. Живой оверрайд из Redis (/cpa set) — работает даже для новых сетей, которых нет в cpa.json
    ov_url = str((ov or {}).get("url") or "").strip()
    if ov_url:
        return _append_query(ov_url, {"sub_id": sub_id})

    cfg = (data.get("networks") or {}).get(network) or {}
    mode = str(cfg.get("mode") or "tp")
    utm = _utm(city_id, network)

    # 2. Прямая партнёрка (если режим direct / direct_or_tp и задана env-переменная)
    direct_env = str(cfg.get("direct_env") or "").strip()
    direct_val = str(getattr(settings, direct_env, "") or "").strip() if direct_env else ""
    template = str(cfg.get("url_template") or "").strip()
    if direct_val and mode in ("direct", "direct_or_tp") and template:
        direct_param = str(cfg.get("direct_param") or "ref")
        base = _render_template(template, city_id, city)
        return _append_query(base, {direct_param: direct_val, **utm})

    # 3. Запасной слой коротких ссылок из .env (CPA_SHORT_URLS)
    env_short = parse_short_urls_env().get(network, "")
    if env_short:
        return _append_query(env_short, {"sub_id": sub_id})

    if not cfg or mode == "direct":
        return None

    # 4. Короткая ссылка из cpa.json + динамический sub_id
    short_url = str(cfg.get("short_url") or "").strip()
    if short_url:
        return _append_query(short_url, {"sub_id": sub_id})

    # 5. Стандартный редирект Travelpayouts (tp.media/r?marker=...&p=...&u=...)
    tp_marker = (settings.CPA_TRAVELPAYOUTS_MARKER or "").strip()
    promo_id = int(cfg.get("tp_promo_id") or 0)
    if tp_marker and promo_id > 0 and template:
        base = _append_query(_render_template(template, city_id, city), utm)
        return _tp_wrap(base, tp_marker, promo_id, sub_id)

    return None


def links_for_point(
    lat: float,
    lon: float,
    lang: str,
    overrides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Набор активных CPA-ссылок для города точки (макс. 3 кнопки в 1 ряд) или None."""
    city = specialties.detect_city(lat, lon)
    if not city:
        return None
    cid = city["id"]
    data = load()
    city_cfg = _city_meta(cid)
    if not city_cfg:
        return None

    order_cfg = data.get("order") or {}
    base_order = list(order_cfg.get(lang) or order_cfg.get("default") or [])
    order = base_order + [n for n in network_ids(overrides) if n not in base_order]
    nets = data.get("networks") or {}
    items: list[dict[str, str]] = []
    for net in order:
        cfg = nets.get(net) or {}
        if lang in (cfg.get("exclude_langs") or ()):
            continue
        url = build_url(cid, net, overrides=overrides)
        if not url:
            continue
        items.append(
            {
                "network": net,
                "label": label_for(net, lang, overrides=overrides),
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


# --- Динамические оверрайды CPA в Redis (/cpa) ---


async def get_overrides(r) -> dict[str, dict[str, Any]]:
    """Читает все CPA-оверрайды из Redis (без TTL). При ошибке Redis — пустой словарь."""
    if r is None:
        return {}
    try:
        raw = await r.hgetall(REDIS_OVERRIDES_KEY)
    except RedisError as e:
        logger.warning("cpa overrides read failed: %s", e)
        return {}
    out: dict[str, dict[str, Any]] = {}
    for k, v in (raw or {}).items():
        try:
            obj = json.loads(v)
            if isinstance(obj, dict):
                out[str(k)] = obj
        except ValueError:
            continue
    return out


async def set_override(
    r,
    network: str,
    url: str,
    label_ru: str = "",
    label_en: str = "",
) -> list[str]:
    """Задаёт или обновляет URL (и опционально подпись) CPA-сети в Redis. Возвращает список ошибок."""
    net = network.strip().lower()
    clean_url = url.strip()
    errs: list[str] = []
    if not _NET_RE.match(net):
        errs.append("имя сети: только латиница/цифры/_ до 24 символов")
    if not clean_url.startswith("https://") or len(clean_url) < 12:
        errs.append("URL должен начинаться с https://")
    if errs or r is None:
        return errs or ["Redis недоступен"]

    prev = (await get_overrides(r)).get(net) or {}
    entry: dict[str, Any] = {**prev, "url": clean_url, "active": True}
    if label_ru.strip():
        entry["label_ru"] = label_ru.strip()[:32]
    if label_en.strip():
        entry["label_en"] = label_en.strip()[:32]
    await r.hset(REDIS_OVERRIDES_KEY, net, json.dumps(entry, ensure_ascii=False))
    return []


async def set_active(r, network: str, active: bool) -> bool:
    """Включает или ставит на паузу любую сеть (включая статическую из cpa.json или .env)."""
    net = network.strip().lower()
    if not _NET_RE.match(net) or r is None:
        return False
    overrides = await get_overrides(r)
    known = set(network_ids(overrides))
    if net not in known:
        return False
    entry = {**(overrides.get(net) or {}), "active": bool(active)}
    await r.hset(REDIS_OVERRIDES_KEY, net, json.dumps(entry, ensure_ascii=False))
    return True


async def delete_override(r, network: str) -> bool:
    """Удаляет Redis-оверрайд сети (возврат к .env / cpa.json)."""
    net = network.strip().lower()
    if r is None or not net:
        return False
    return bool(await r.hdel(REDIS_OVERRIDES_KEY, net))


async def links_for_point_async(r, lat: float, lon: float, lang: str) -> dict[str, Any] | None:
    overrides = await get_overrides(r)
    return links_for_point(lat, lon, lang, overrides=overrides)


async def build_url_async(r, city_id: str, network: str) -> str | None:
    overrides = await get_overrides(r)
    return build_url(city_id, network, overrides=overrides)


def describe_network(
    network: str,
    overrides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Сводка состояния сети для админ-команды `/cpa`: статус, источник, ссылка, подпись."""
    sample_city = next(iter((load().get("cities") or {}).keys()), "nha_trang")
    ov = (overrides or {}).get(network)
    env_short = parse_short_urls_env().get(network, "")
    cfg = (load().get("networks") or {}).get(network) or {}

    if ov is not None and ov.get("active") is False:
        source = "пауза (Redis)"
    elif ov and ov.get("url"):
        source = "Redis (/cpa)"
    elif cfg.get("direct_env") and str(getattr(settings, str(cfg["direct_env"]), "") or "").strip():
        source = f"env ({cfg['direct_env']})"
    elif env_short:
        source = "env (CPA_SHORT_URLS)"
    elif cfg.get("short_url"):
        source = "cpa.json"
    elif settings.CPA_TRAVELPAYOUTS_MARKER and int(cfg.get("tp_promo_id") or 0) > 0:
        source = f"tp.media (p={cfg['tp_promo_id']})"
    else:
        source = "не настроена"

    url = build_url(sample_city, network, overrides=overrides)
    return {
        "network": network,
        "active": bool(url),
        "paused": bool(ov is not None and ov.get("active") is False),
        "source": source,
        "url": url or "",
        "label_ru": label_for(network, "ru", overrides=overrides),
    }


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
    overrides = await get_overrides(r)
    nets = network_ids(overrides)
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
