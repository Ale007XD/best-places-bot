# bot/handlers/inline_handlers.py
"""
Inline-режим: `@бот` в любом чате.

  • пустой запрос — 3 ближайших места от пользователя. Точка: геопозиция inline (BotFather →
    /setinlinegeo → Enable; её передают, по имеющимся сведениям, только мобильные клиенты после
    разрешения, Desktop — нет) → иначе последняя геопозиция, присланная боту (user_lastloc,
    TTL LASTLOC_TTL_HOURS) → иначе подсказка;
  • токены в запросе: радиус («1км», «500м», «r2000» — «прилипает» к 200/500/1000/2000/3000;
    без него — радиус из user_prefs, иначе INLINE_DEFAULT_RADIUS) и категория («кафе», «бар»,
    «ресторан», «cafe», «pub»…);
  • остальной текст — координаты / ссылка Google Maps / фильтр найденных рядом по названию /
    адрес (геокодер) — как и в обычном диалоге.

Выдача в inline — всегда БАЗОВАЯ (без платных рейтингов и фото Foursquare): запросы идут на
каждый символ, расходовать Premium-кредиты на них нельзя. Количество обращений к API
ограничивают кэш по точке и single-flight; геокодер — свой троттлинг. Если поиск не успевает
за бюджет времени (inline-запросы быстро «протухают»), отдаётся «⏳ Ищу…», а поиск
дорабатывает в фоне и наполняет кэш — повторный запрос отвечает мгновенно.
"""

import asyncio
import hashlib
import logging

from aiogram import Bot, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQuery,
    InlineQueryResultArticle,
    InlineQueryResultsButton,
    InputRichMessageContent,
    InputTextMessageContent,
    LinkPreviewOptions,
)
from redis.exceptions import RedisError

from bot.config import settings
from bot.handlers import account_handlers as acc
from bot.services import cards, offers, specialties
from bot.services.results_view import localize_category
from bot.services.translator import get_string
from bot.utils import geocoder, links
from bot.utils.attribution import attribution
from bot.utils.geospatial import calculate_distance, fmt_distance
from bot.utils.places_service import SearchUnavailable, search_places
from bot.utils.querytools import parse_query, snap_radius
from bot.utils.textfmt import clean, esc, truncate
from bot.utils.textnorm import matches as text_matches
from bot.utils.textnorm import place_dish_text

logger = logging.getLogger(__name__)

router = Router()

INLINE_RADII = (100, 200, 500, 1000)  # допустимые значения радиуса в user_prefs
INLINE_BUDGET_SEC = 5.5
GEOCODE_THROTTLE_MS = 1500


def _note(lang: str, key: str) -> InlineQueryResultArticle:
    """Служебная «карточка» (нет геопозиции / ищу / ошибка / пусто)."""
    title = get_string(f"inline_{key}_title", lang=lang)
    desc = get_string(f"inline_{key}_desc", lang=lang)
    return InlineQueryResultArticle(
        id=f"note-{key}",
        title=title,
        description=desc,
        input_message_content=InputTextMessageContent(message_text=f"{title}\n{desc}"),
    )


def _result_for(
    place: dict,
    lang: str,
    lat: float,
    lon: float,
    ref: str,
    bot_username: str,
    credit: str = "",
    rich: bool = False,
) -> InlineQueryResultArticle:
    def _(key: str) -> str:
        return get_string(key, lang=lang)
    name = truncate(clean(place.get("name")) or "—", 60)

    meta = []
    rating = place.get("rating")
    if isinstance(rating, int | float):
        icon = "🥷" if place.get("rating_src") == "community" else "⭐️"
        meta.append(f"{icon} {rating:.1f}")
    if place.get("lat") is not None and place.get("lon") is not None:
        d = calculate_distance(lat, lon, float(place["lat"]), float(place["lon"]))
        meta.append(f"🚶 {fmt_distance(d)} {_('unit_m')}")
    if place.get("primary_type"):
        meta.append(truncate(localize_category(place["primary_type"], lang), 28))

    photo = place.get("photo_url")
    key = str(place.get("place_id") or name)
    if rich:
        return InlineQueryResultArticle(
            id=hashlib.md5(key.encode()).hexdigest(),
            title=name,
            description=" · ".join(meta) or None,
            thumbnail_url=photo,
            input_message_content=InputRichMessageContent(
                rich_message=cards.render_inline_rich(
                    place, lang, lat, lon, ref, bot_username, credit
                )
            ),
        )
    buttons = [InlineKeyboardButton(text=_("btn_map"), url=links.map_url(place), style="primary")]
    if bot_username:
        buttons.append(
            InlineKeyboardButton(text=_("inline_open_in_bot"), url=f"https://t.me/{bot_username}")
        )
    return InlineQueryResultArticle(
        id=hashlib.md5(key.encode()).hexdigest(),
        title=name,
        description=" · ".join(meta) or None,
        thumbnail_url=photo,
        input_message_content=InputTextMessageContent(
            message_text=cards.build_caption(lang, None, place, lat, lon)
            + (f"\n\n{credit}" if credit else ""),
            parse_mode="HTML",
            link_preview_options=LinkPreviewOptions(
                url=photo, show_above_text=True, prefer_large_media=True
            )
            if photo
            else LinkPreviewOptions(is_disabled=True),
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[buttons]),
    )


async def _default_radius(redis_conn, uid: int) -> int:
    """Радиус из настроек пользователя (user_prefs), иначе INLINE_DEFAULT_RADIUS."""
    try:
        raw = await redis_conn.hget(f"user_prefs:{uid}", "radius")
    except RedisError:
        raw = None
    if raw in {str(r) for r in INLINE_RADII}:
        return int(raw)
    return settings.INLINE_DEFAULT_RADIUS


async def _last_location(redis_conn, uid: int) -> tuple[float, float] | None:
    """Последняя «моя» геопозиция, присланная боту в диалоге (см. user_handlers._apply_point)."""
    try:
        raw = await redis_conn.get(f"user_lastloc:{uid}")
        if raw:
            lat, lon = str(raw).split(",", 1)
            return float(lat), float(lon)
    except (RedisError, ValueError):
        pass
    return None


async def _search_with_budget(
    lat: float, lon: float, lang: str, redis_conn, radius: int, kind: str
):
    """Поиск с ограничением по времени; по таймауту работа продолжается и наполняет кэш."""
    task = asyncio.ensure_future(
        search_places(
            lat=lat,
            lon=lon,
            radius=radius,
            min_rating=0.0,
            lang_code=lang,
            redis_conn=redis_conn,
            with_ratings=False,
            kind=kind,
        )
    )
    # Исключение «осиротевшей» задачи нужно забрать, иначе asyncio ругнётся в лог.
    task.add_done_callback(lambda t: t.cancelled() or t.exception())
    return await asyncio.wait_for(asyncio.shield(task), INLINE_BUDGET_SEC)


def _matches(place: dict, needles: tuple[str, ...], spellings: tuple[str, ...] = ()) -> bool:
    """Название, категория или OSM cuisine содержит одно из написаний (без диакритики: «Phở» = «pho»).

    spellings — написания блюда с диакритикой: «Phố» (улица) блюдом не считается."""
    return text_matches(place_dish_text(place), needles, spellings)


def _result_for_offer(
    offer: dict, dist_m: int, lang: str, bot_username: str
) -> InlineQueryResultArticle:
    """Слот 3 («Inline-закреп»): первый пункт inline-выдачи с обязательной пометкой «Реклама»."""
    def _(key: str) -> str:
        return get_string(key, lang=lang)

    title = offers.offer_title(offer, lang) or offer["id"]
    text = offers.offer_text(offer, lang)
    promo = clean(offer.get("promo_code") or "")
    ad_label = _("ad_label")
    desc_parts = [f"🚶 {dist_m} {_('unit_m')}"]
    if text:
        desc_parts.append(text)
    if promo:
        desc_parts.append(f"🎁 {promo}")

    map_url = offers.offer_map_url(offer)
    contact_url = offer["url"]
    lines = [f"<b>📢 {esc(title)} · {dist_m} {esc(_('unit_m'))}</b> <i>({esc(ad_label)})</i>"]
    if text:
        lines.append(esc(text))
    if promo:
        lines.append(f"🎁 {esc(_('ad_promo_label'))}: <code>{esc(promo)}</code>")
    body = "<blockquote>" + "\n".join(lines) + "</blockquote>"

    buttons = [
        InlineKeyboardButton(text=_("ad_btn_route"), url=map_url),
        InlineKeyboardButton(text=_("ad_btn_contact"), url=contact_url),
    ]
    if bot_username:
        buttons.append(InlineKeyboardButton(text=_("inline_open_in_bot"), url=f"https://t.me/{bot_username}"))

    return InlineQueryResultArticle(
        id=f"ad-{hashlib.md5(offer['id'].encode()).hexdigest()[:16]}",
        title=f"📢 {title} ({ad_label})",
        description=" · ".join(desc_parts),
        input_message_content=InputTextMessageContent(
            message_text=body,
            parse_mode="HTML",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[buttons]),
    )


async def _pick_inline_offer(redis_conn, lat: float, lon: float) -> tuple[dict, int] | None:
    try:
        all_offers = await offers.list_offers(redis_conn)
    except Exception:  # noqa: BLE001 — оффер никогда не должен ломать inline-выдачу
        return None
    return offers.pick_inline_pin(all_offers, lat, lon)


@router.inline_query()
async def on_inline(
    query: InlineQuery, bot: Bot, lang_code: str, redis_conn, analytics=None
):
    uid = query.from_user.id
    loc = query.location
    parsed = parse_query((query.query or "").strip())
    text, kind = parsed.rest, parsed.kind
    default_radius = await _default_radius(redis_conn, uid)
    radius = snap_radius(parsed.radius or default_radius, settings.INLINE_MAX_RADIUS)

    # Кнопка над выдачей: текущий радиус + переход в бота за подсказкой (start=inline_help).
    help_button = InlineQueryResultsButton(
        text=get_string("inline_radius_btn", lang=lang_code).format(radius=radius),
        start_parameter="inline_help",
    )

    async def reply(results, *, cache: int = 20, button=help_button):
        try:
            await query.answer(
                results=results, cache_time=cache, is_personal=True, button=button
            )
        except TelegramAPIError as e:  # «query is too old» и т.п. — отвечать уже поздно
            logger.info("inline answer failed: %s", e)

    if analytics:
        await analytics.track_user(uid)
        await analytics.track_feature_use("inline", "query")

    # --- точка поиска: координаты/ссылка в тексте → геопозиция inline → последняя точка ---
    lat: float | None = None
    lon: float | None = None
    from_user_location = False
    if text:
        pt = await geocoder.parse_point(text)
        if pt:
            lat, lon = pt
            text = ""  # координаты/ссылка — это точка, а не фильтр
    if lat is None and loc is not None:
        lat, lon, from_user_location = loc.latitude, loc.longitude, True
    if lat is None and not text:
        last = await _last_location(redis_conn, uid)
        if last is None:
            await reply([_note(lang_code, "no_location")], cache=5)
            return
        (lat, lon), from_user_location = last, True
    elif lat is None and text:
        # Название без геопозиции: ищем рядом с последней точкой (если есть), иначе геокодер.
        last = await _last_location(redis_conn, uid)
        if last is not None:
            (lat, lon), from_user_location = last, True

    # --- поиск рядом ---
    result = None
    if lat is not None and lon is not None:
        try:
            result = await _search_with_budget(lat, lon, lang_code, redis_conn, radius, kind)
        except TimeoutError:
            await reply([_note(lang_code, "busy")], cache=1)
            return
        except SearchUnavailable:
            await reply([_note(lang_code, "error")], cache=3)
            return

    places = list(result.places) if result else []

    # --- текст: сначала фильтр найденного рядом, иначе адрес через геокодер ---
    if text:
        hit = specialties.resolve_dish(text, lat, lon) if lat is not None and lon is not None else None
        needles = specialties.venue_needles(hit[1]) if hit else (text,)  # блюдо города → слова из названий заведений
        spellings = specialties.venue_spellings(hit[1]) if hit else ()
        places = [p for p in places if _matches(p, needles, spellings)]
        if not places and len(text) >= 3:
            if not await redis_conn.set(f"throttle:ig:{uid}", 1, nx=True, px=GEOCODE_THROTTLE_MS):
                await reply([_note(lang_code, "busy")], cache=1)
                return
            near = (lat, lon) if lat is not None and lon is not None else None
            cands = await geocoder.geocode(text, lang_code, redis_conn, near=near, limit=1)
            if cands:
                lat, lon = cands[0].lat, cands[0].lon
                from_user_location = False
                try:
                    result = await _search_with_budget(
                        lat, lon, lang_code, redis_conn, radius, kind
                    )
                except TimeoutError:
                    await reply([_note(lang_code, "busy")], cache=1)
                    return
                except SearchUnavailable:
                    await reply([_note(lang_code, "error")], cache=3)
                    return
                places = list(result.places)

    if not places or lat is None:
        await reply([_note(lang_code, "nothing")], cache=10)
        return

    bot_username = ""
    ref = ""
    try:
        bot_username = await acc.bot_username(bot)
        ref = await acc.ref_link(bot, uid)
    except TelegramAPIError:
        logger.warning("bot username unavailable for inline")

    if lat is None or lon is None:  # недостижимо: выше точка либо найдена, либо мы уже вышли
        await reply([_note(lang_code, "no_location")], cache=5)
        return

    # Ближайшие (а не «лучшие»): в inline нет платных рейтингов, важна близость.
    def _dist(p: dict) -> float:
        if p.get("lat") is None or p.get("lon") is None:
            return float("inf")
        return calculate_distance(lat, lon, float(p["lat"]), float(p["lon"]))

    nearest = sorted(places, key=_dist)[: settings.INLINE_RESULTS]
    credit = attribution(result.provider if result else "", nearest)
    use_rich = await cards.get_layout(redis_conn) in ("rich", "smart")
    results = [
        _result_for(p, lang_code, lat, lon, ref, bot_username, credit, rich=use_rich)
        for p in nearest
    ]
    if not text and offers.bot_ads_allowed(lang_code):
        pinned = await _pick_inline_offer(redis_conn, lat, lon)
        if pinned is not None:
            off, dist_m = pinned
            results.insert(0, _result_for_offer(off, dist_m, lang_code, bot_username))
            await offers.track_view(redis_conn, off["id"])
    await reply(results, cache=30 if from_user_location else 60)
