# bot/services/cards.py
"""
Карточки мест: фото (или заглушка) + подпись + кнопки. Одно сообщение на место.

Чтобы карточки «не плыли»:
  • название — одна строка, обрезается до NAME_MAX; полное название при обрезке уходит
    в сворачиваемую цитату (<blockquote expandable> — «под кат»);
  • адрес/категория/полное название ограничены по длине, весь текст — не больше 1024
    символов (лимит подписи Telegram);
  • внешние строки чистятся (bidi/нулевой ширины/переводы строк) и экранируются;
  • кнопки без названий мест, поэтому длинные имена на них не влияют.

Ниже (раздел «Rich Messages / виджет») — новая выдача:
  • render_free_rich_card — базовая выдача (Geoapify/OSM): блоки мест с кнопками прямо под
    каждым местом (Bot API 10.3), свёрнутый блок «Что попробовать здесь», один синий CTA;
  • render_paid_widget — платная выдача (Foursquare) в личке: HTML-виджет (Bot API 10.4) с
    вкладками 1·2·3 и мгновенными оценками; render_paid_rich_card — его фолбэк (группы,
    старые клиенты, ошибка виджета);
  • render_text_fallback — обычный HTML-текст + сетка кнопок, если Rich не отправился;
  • render_inline_rich — карточка одного места для inline-режима и «поделиться».
"""

import html
import json
import logging
import re
import zlib
from functools import cache
from pathlib import Path
from typing import Any, NamedTuple

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.types import (
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputRichMessage,
    Message,
)

from bot.config import settings
from bot.keyboards.inline_keyboards import RADII
from bot.services import community, specialties
from bot.services.results_view import localize_category, view_place
from bot.services.translator import get_string
from bot.utils import links
from bot.utils.geospatial import (
    bearing_to_direction,
    calculate_bearing,
    calculate_distance,
    fmt_distance,
)
from bot.utils.textfmt import clean, esc, truncate

logger = logging.getLogger(__name__)

NAME_MAX = 38
CATEGORY_MAX = 28
ADDRESS_MAX = 140
FULLNAME_MAX = 200
CAPTION_LIMIT = 1024

_ASSETS = Path(__file__).resolve().parent.parent / "assets"
_CAFE = re.compile(
    r"caf[eé]|coffee|tea\b|bakery|dessert|juice|ice cream|кафе|кофе|чай|кондитер|морожен|咖啡|茶|甜品|冰淇淋",
    re.IGNORECASE,
)
_BAR = re.compile(
    r"\bbar\b|pub\b|cocktail|brewery|wine|lounge|nightclub|бар\b|паб|пивн|酒吧|酒馆|啤酒",
    re.IGNORECASE,
)


def placeholder_name(primary_type: str | None) -> str:
    t = primary_type or ""
    if _BAR.search(t):
        return "bar"
    if _CAFE.search(t):
        return "cafe"
    return "restaurant"


def build_caption(
    lang_code: str,
    idx: int | None,
    place: dict[str, Any],
    user_lat: float,
    user_lon: float,
    compact: bool = False,
) -> str:
    """
    Подпись карточки (idx=None — без номера, для inline). ≤ CAPTION_LIMIT, валидный HTML.
    compact=True — карточка целиком в одной сворачиваемой цитате (для режима «одно сообщение»:
    видны имя, рейтинг·расстояние и категория, остальное — «под катом»).
    """
    def _(key: str) -> str:
        return get_string(key, lang=lang_code)

    full_name = clean(place.get("name")) or "—"
    name = truncate(full_name, NAME_MAX)
    lines = [f"<b>{f'{idx}. ' if idx is not None else ''}{esc(name)}</b>"]

    # ⭐/🥷 рейтинг · 🚶 расстояние
    meta = []
    rating = place.get("rating")
    if isinstance(rating, int | float):
        total = int(place.get("user_ratings_total") or 0)
        if place.get("rating_src") == "community":
            pct = place.get("community_pct")
            if pct is None:
                v = place.get("votes") or {}
                pct = community.community_pct(int(v.get("up", 0)), int(v.get("down", 0)))
            if pct is not None:
                meta.append(f"🥷 {pct}%" + (f" ({total})" if total else ""))
            else:
                meta.append(f"🥷 {rating:.1f}" + (f" ({total})" if total else ""))
        else:
            meta.append(f"⭐️ {rating:.1f}" + (f" ({total})" if total else ""))
    if place.get("likely_closed"):
        meta.append(_("likely_closed_badge"))

    direction = ""
    if place.get("lat") is not None and place.get("lon") is not None:
        plat, plon = float(place["lat"]), float(place["lon"])
        dist = calculate_distance(user_lat, user_lon, plat, plon)
        meta.append(f"🚶 {fmt_distance(dist)} {_('unit_m')}")
        direction = bearing_to_direction(_, calculate_bearing(user_lat, user_lon, plat, plon))
    if meta:
        lines.append(" · ".join(meta))

    category = truncate(localize_category(place.get("primary_type"), lang_code), CATEGORY_MAX)
    if category:
        lines.append(f"🍴 {esc(category)}")

    # «Под кат»: полное название (если обрезали), направление, адрес.
    extra = []
    if full_name != name:
        extra.append(esc(truncate(full_name, FULLNAME_MAX)))
    address = truncate(clean(place.get("vicinity")), ADDRESS_MAX)
    if direction:
        extra.append(f"🧭 {esc(direction)}")
    if address:
        extra.append(f"📍 {esc(address)}")
    if extra:
        lines.append("<blockquote expandable>" + "\n".join(extra) + "</blockquote>")

    if compact:
        # без вложенных цитат: всё тело — одна expandable-цитата
        body = "\n".join(
            [ln for ln in lines if not ln.startswith("<blockquote")] + extra
        )
        return f"<blockquote expandable>{body}</blockquote>"

    caption = "\n".join(lines)
    if len(caption) > CAPTION_LIMIT:  # страховка: режем сворачиваемую часть
        caption = "\n".join(lines[:-1]) if extra else truncate(caption, CAPTION_LIMIT)
    return caption


def card_keyboard(
    lang_code: str,
    place: dict[str, Any],
    ref_link: str,
    up: int = 0,
    down: int = 0,
    mine: str | None = None,
) -> InlineKeyboardMarkup:
    """🗺 Карта · 📤 Поделиться / 👍 · 👎 (со счётчиками; mine — «up»/«down» отмечает ✅)."""
    def _(key: str) -> str:
        return get_string(key, lang=lang_code)
    rows = [
        [
            InlineKeyboardButton(text=_("btn_map"), url=links.map_url(place)),
            InlineKeyboardButton(
                text=_("btn_share"), url=links.share_url(place, ref_link, lang_code)
            ),
        ]
    ]
    pid = place.get("place_id")
    # callback_data ≤ 64 байт; у экзотических id голосование просто не показываем
    if pid and len(f"vu:{pid}".encode()) <= 64:
        rows.append(
            [
                InlineKeyboardButton(
                    text=vote_label("👍", up, mine == "up"), callback_data=f"vu:{pid}"
                ),
                InlineKeyboardButton(
                    text=vote_label("👎", down, mine == "down"), callback_data=f"vd:{pid}"
                ),
            ]
        )
        rows.append([InlineKeyboardButton(text=_("btn_closed"), callback_data=f"cl:{pid}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


LAYOUTS = ("classic", "compact", "rich", "smart")
_LEGACY_LAYOUTS = {"cards": "classic"}  # старое значение в Redis/.env
_UI_KEY = "cfg:ui"


async def get_layout(r) -> str:
    """Вид выдачи: настройка админа (Redis) → иначе RESULTS_LAYOUT из окружения."""
    try:
        value = await r.hget(_UI_KEY, "layout")
    except Exception:  # noqa: BLE001 — выдача не должна зависеть от Redis-настроек
        value = None
    value = value or settings.RESULTS_LAYOUT
    value = _LEGACY_LAYOUTS.get(value, value)
    return value if value in LAYOUTS else "classic"


async def set_layout(r, layout: str) -> None:
    await r.hset(_UI_KEY, "layout", layout)


def vote_label(icon: str, count: int, chosen: bool = False) -> str:
    text = f"{icon} {count}" if count else icon
    return f"✅ {text}" if chosen else text


async def _placeholder_sources(redis_conn, name: str) -> list[Any]:
    """Сначала file_id (мгновенно), затем файл с диска (первая отправка / file_id устарел)."""
    sources: list[Any] = []
    try:
        file_id = await redis_conn.get(f"asset:ph:{name}")
        if file_id:
            sources.append(file_id)
    except Exception:  # noqa: BLE001 — кэш file_id не должен ломать отправку
        logger.warning("placeholder file_id lookup failed")
    sources.append(FSInputFile(_ASSETS / f"placeholder_{name}.jpg"))
    return sources


async def send_place_card(
    bot: Bot,
    chat_id: int,
    redis_conn,
    lang_code: str,
    idx: int,
    place: dict[str, Any],
    user_lat: float,
    user_lon: float,
    ref_link: str,
) -> Message | None:
    """Отправляет карточку: фото места → заглушка → просто текст. Никогда не роняет выдачу."""
    caption = build_caption(lang_code, idx, place, user_lat, user_lon)
    votes = place.get("votes") or {}
    markup = card_keyboard(lang_code, place, ref_link, votes.get("up", 0), votes.get("down", 0))

    name = placeholder_name(place.get("primary_type"))
    photo_url = place.get("photo_url") if settings.PHOTOS_ENABLED else None
    sources: list[Any] = [photo_url] if photo_url else []
    sources += await _placeholder_sources(redis_conn, name)

    for src in sources:
        for attempt in (1, 2):
            try:
                msg = await bot.send_photo(
                    chat_id, src, caption=caption, parse_mode="HTML", reply_markup=markup
                )
            except TelegramRetryAfter as e:
                if attempt == 1:
                    import asyncio

                    await asyncio.sleep(min(e.retry_after, 5))
                    continue
                break
            except TelegramBadRequest as e:  # битый URL фото, устаревший file_id и т.п.
                logger.warning("send_photo failed (%s): %s", type(src).__name__, e)
                break
            except TelegramAPIError as e:
                logger.error("send_photo API error: %s", e)
                break
            if isinstance(src, FSInputFile) and msg.photo:
                try:  # запоминаем file_id заглушки — следующие отправки без загрузки файла
                    await redis_conn.set(f"asset:ph:{name}", msg.photo[-1].file_id)
                except Exception:  # noqa: BLE001
                    logger.warning("placeholder file_id save failed")
            return msg

    try:
        return await bot.send_message(
            chat_id, caption, parse_mode="HTML", reply_markup=markup,
            disable_web_page_preview=True,
        )
    except TelegramAPIError as e:
        logger.error("card text fallback failed: %s", e)
        return None


# ============================ Rich Messages / виджет ============================
#
# Рендереры — чистые функции «вид → разметка» (вид строит services/results_view.build_view).
# Rich HTML: https://core.telegram.org/bots/api/rich-messages#rich-html-style


def _x(s: object) -> str:
    return html.escape(str(s or ""), quote=False)


def _xa(s: object) -> str:
    return html.escape(str(s or ""), quote=True)


def _fits(prefix: str, pid: str) -> bool:
    """callback_data ≤ 64 байт: у экзотических id кнопок голосования просто нет."""
    return bool(pid) and len(f"{prefix}:{pid}".encode()) <= 64


def _btn(
    text: str,
    *,
    url: str | None = None,
    data: str | None = None,
    style: str | None = None,
    disabled: bool = False,
    emoji_id: str = "",
) -> str:
    """<tg-button> внутри Rich Message. style: primary | success | danger | link."""
    if disabled:
        attrs = ['type="disabled"']
    elif url:
        attrs = ['type="url"', f'url="{_xa(url)}"']
    else:
        attrs = ['type="callback_data"', f'data="{_xa(data)}"']
    if style:
        attrs.append(f'style="{style}"')
    inner = _x(text)
    if emoji_id and text.startswith("⭐"):  # кастомная иконка вместо обычной звезды
        inner = f'<tg-emoji emoji-id="{_xa(emoji_id)}">⭐</tg-emoji>{_x(text[1:])}'
    return f"<tg-button {' '.join(attrs)}>{inner}</tg-button>"


def _row(buttons: list[str]) -> str:
    return f"<tg-button-row>{''.join(buttons)}</tg-button-row>" if buttons else ""


def _vote_rich(icon: str, count: int, chosen: bool) -> str:
    """«👍 18» / «✓ 👍 19» (свой голос) / «👎» (без нуля)."""
    text = f"{icon} {count}" if count else icon
    return f"✓ {text}" if chosen else text


def _tr(lang: str):
    return lambda key: get_string(key, lang=lang)


def _rating10(vp: dict[str, Any]) -> float | None:
    """Рейтинг провайдера в родной шкале Foursquare (0–10); «народный» — None."""
    if vp.get("rating") is None or vp.get("rsrc") == "community":
        return None
    return round(float(vp["rating"]) * 2, 1)


def _title(view: dict[str, Any]) -> str:
    _ = _tr(view["lang"])
    if view.get("dish"):
        return _("rich_title_dish").format(dish=view["dish"])
    kind = get_string(f"rich_kind_{view.get('kind') or 'all'}", lang=view["lang"])
    return f"{kind} · {_('rich_upto').format(r=view['radius'])}"


def _head(view: dict[str, Any]) -> str:
    _ = _tr(view["lang"])
    lines: list[str] = []
    if view["tier"] == "paid":
        lines.append(f"<i>{_x(_('rich_sub_paid'))}</i>")
    if view.get("label"):
        lines.append(f"📍 {_x(view['label'])}")
    out = f"<h3>{_x(_title(view))}</h3>"
    if lines:
        out += f"<p>{'<br>'.join(lines)}</p>"
    if view.get("notes"):  # уже экранированы (внутри возможна inline-разметка)
        out += f"<p><i>{'<br>'.join(view['notes'])}</i></p>"
    return out


def _place_text(i: int, vp: dict[str, Any], view: dict[str, Any]) -> str:
    """Строка 1: «1. Название · 140 м ↗» (+ рейтинг); строка 2: категория · улица · народный рейтинг · голоса."""
    _ = _tr(view["lang"])
    head = f"<b>{i}. {_x(vp['name'])}</b>"
    r10 = _rating10(vp) if view["tier"] == "paid" else None
    if r10 is not None:
        head += f" · ⭐ <b>{r10:.1f}</b>" + (f" <i>({vp['rn']})</i>" if vp.get("rn") else "")
    if vp.get("dist") is not None:
        head += f" · <b>{vp['dist']} {_x(_('unit_m'))}</b> {vp.get('arrow', '')}"
    meta = [_x(vp[k]) for k in ("cat", "street") if vp.get(k)]
    if vp.get("hours"):
        meta.append(f"🕒 {_x(vp['hours'])}")
    if view["tier"] == "paid" and vp.get("price"):
        meta.append("$" * vp["price"])
    if vp.get("likely_closed"):
        meta.append(f"<i>{_x(_('likely_closed_badge'))}</i>")
    up, down = int(vp.get("up") or 0), int(vp.get("down") or 0)
    if r10 is None and (up or down):
        pct = community.community_pct(up, down)
        if pct is not None:
            meta.append(f"🥷 {pct}% ({up + down})")
    mine = view.get("mine", {}).get(vp["pid"])
    if up:
        meta.append(("✓ " if mine == "up" else "") + f"👍 {up}")
    if down:
        meta.append(("✓ " if mine == "down" else "") + f"👎 {down}")
    return head + (f"<br>{' · '.join(meta)}" if meta else "")


def _place_buttons(vp: dict[str, Any], view: dict[str, Any]) -> str:
    _ = _tr(view["lang"])
    pid, paid = vp["pid"], view["tier"] == "paid"
    if pid in view.get("confirm", {}):  # «🚫» нажата: подтверждение вместо ряда (5 секунд)
        return _row(
            [
                _btn(_("rich_closed_sure"), data=f"cl:{pid}", style="danger"),
                _btn(_("rich_cancel"), data=f"cn:{pid}"),
            ]
        )
    row = [_btn(_("btn_map"), url=vp["map"], style="primary" if paid else None)]
    if _fits("vu", pid):
        mine = view.get("mine", {}).get(pid)
        # Подтверждение «Точно закрыто?» требует перерисовки — только для сохранённого вида.
        closed_cb = "cx" if view.get("storable") else "cl"
        row += [
            _btn(_vote_rich("👍", vp.get("up", 0), mine == "up"), data=f"vu:{pid}",
                 style="success" if paid else None),
            _btn(_vote_rich("👎", vp.get("down", 0), mine == "down"), data=f"vd:{pid}"),
            _btn("🚫" if not paid else _("btn_closed"), data=f"{closed_cb}:{pid}",
                 style="danger" if paid else None),
        ]  # fmt: skip
    return _row(row)


def _places_html(view: dict[str, Any]) -> str:
    _ = _tr(view["lang"])
    out = []
    for i, vp in enumerate(view["places"], start=1):
        if vp["pid"] and vp["pid"] in view.get("closed", []):
            out.append(f"<p><s>{i}. {_x(vp['name'])}</s> — <i>{_x(_('rich_closed_mark'))}</i></p>")
            continue
        out.append(f"<p>{_place_text(i, vp, view)}</p>{_place_buttons(vp, view)}")
    return "".join(out)


def _dishes_html(view: dict[str, Any]) -> str:
    """Свёрнутый в одну строку блок «Что попробовать здесь» (<details>, раскрывается тапом).

    Короткое локальное название — встроенная кнопка-ссылка (style="link", Bot API 10.3),
    перевод/пояснение рядом обычным текстом (переносится по строкам и не уходит за край)."""
    d = view.get("dishes")
    if not d:
        return ""
    parts = []
    unverified_tag = get_string("rich_unverified", lang=view["lang"])
    for it in d.get("items", []):
        label = it.get("label") or it["title"]
        alt = it.get("alt") or ""
        head = (
            _btn(f"🔎 {label}", data=it["data"], style="link")
            if it.get("data")
            else f"<b>{_x(label)}</b>"
        )
        if alt:
            head += f" — {_x(alt)}"
        if not it.get("verified", True):
            head += f" · <i>⏳ {_x(unverified_tag)}</i>"
        desc = f"<br><i>{_x(it['desc'])}</i>" if it.get("desc") else ""
        parts.append(f"<p>{head}{desc}</p>")
    sp_ad = d.get("partner")
    if sp_ad:
        _ = _tr(view["lang"])
        ad_title = _("ad_dish_title").format(dish=sp_ad["dish"], dist=sp_ad["dist"])
        lines = [f"<b>⭐ {_x(ad_title)}</b>"]
        if sp_ad.get("text"):
            lines.append(_x(sp_ad["text"]))
        if sp_ad.get("promo"):
            lines.append(f"🎁 {_x(_('ad_promo_label'))}: <mark>{_x(sp_ad['promo'])}</mark>")
        ad_body = f"<blockquote>{'<br>'.join(lines)}<cite>{_x(_('ad_label'))}</cite></blockquote>"
        ad_body += _partner_buttons(sp_ad["id"], view["lang"])
        parts.append(ad_body)
    _ = _tr(view["lang"])
    parts.append(_row([_btn(_("rich_try_here_more"), data="try_here")]))
    return f"<details><summary>{_x(d['summary'])}</summary>{''.join(parts)}</details>"


def _partner_buttons(offer_id: str, lang: str) -> str:
    """2 широкие кнопки партнёра через callback_data (не обрезаются на узких экранах, точно считают клики)."""
    _ = _tr(lang)
    return _row(
        [
            _btn(_("ad_btn_route"), data=f"ad:r:{offer_id}", style="primary"),
            _btn(_("ad_btn_contact"), data=f"ad:c:{offer_id}"),
        ]
    )


def _partner_html(view: dict[str, Any]) -> str:
    """Слот 1 («Партнёр рядом»): компактная карточка-цитата <blockquote> + <hr/> + 2 кнопки."""
    p = view.get("partner")
    if not p:
        return ""
    _ = _tr(view["lang"])
    lines = [f"<b>📢 {_x(_('ad_partner_nearby'))} · {p['dist']} {_x(_('unit_m'))}</b>"]
    line = " — ".join(x for x in (p.get("title"), p.get("text")) if x)
    if line:
        lines.append(_x(line))
    if p.get("promo"):
        lines.append(f"🎁 {_x(_('ad_promo_label'))}: <mark>{_x(p['promo'])}</mark>")
    return (
        f"<hr/><blockquote>{'<br>'.join(lines)}<cite>{_x(_('ad_label'))}</cite></blockquote>"
        + _partner_buttons(p["id"], view["lang"])
    )


def _sponsored_html(view: dict[str, Any]) -> str:
    """Спонсорская карточка в топ-3 (slot='top3'): компактная цитата с пометкой «Реклама»."""
    s = view.get("sponsored")
    if not s:
        return ""
    _ = _tr(view["lang"])
    lines = [f"<b>⭐ {_x(s.get('title') or _('ad_partner_nearby'))} · {s['dist']} {_x(_('unit_m'))}</b>"]
    if s.get("text"):
        lines.append(_x(s["text"]))
    if s.get("promo"):
        lines.append(f"🎁 {_x(_('ad_promo_label'))}: <mark>{_x(s['promo'])}</mark>")
    return (
        f"<blockquote>{'<br>'.join(lines)}<cite>{_x(_('ad_label'))}</cite></blockquote>"
        + _partner_buttons(s["id"], view["lang"])
        + "<hr/>"
    )


def _cpa_html(view: dict[str, Any]) -> str:
    """Автоматический CPA-слой (экскурсии и eSIM по городу): одна компактная строка кнопок."""
    c = view.get("cpa")
    if not c or not c.get("items"):
        return ""
    _ = _tr(view["lang"])
    title = _("cpa_header").format(city=c["city_name"])
    btns = [_btn(it["label"], data=it["data"]) for it in c["items"]]
    return f"<p><i>🧭 {_x(title)}</i></p>" + _row(btns)


def _nav_html(view: dict[str, Any]) -> str:
    """Подвал: один синий CTA + нейтральные ряды радиуса и навигации."""
    _ = _tr(view["lang"])
    out = ""
    cta = view.get("cta")
    if cta:
        out += _row(
            [_btn(cta["text"], data=cta["data"], style="primary", emoji_id=settings.UPSELL_EMOJI_ID)]
        )
    unit = _("unit_m")
    out += _row(
        [
            _btn(f"✓ {r} {unit}", disabled=True)
            if r == view.get("radius")
            else _btn(f"{r} {unit}", data=f"rr:{r}")
            for r in RADII
        ]
    )
    out += _row(
        [
            _btn(_("change_params_btn"), data="change_params"),
            _btn(_("new_location_btn"), data="new_search"),
        ]
    )
    return out


def _footer_html(view: dict[str, Any]) -> str:
    lines = [ln for ln in view.get("footer", []) if ln]
    return f"<footer>{'<br>'.join(lines)}</footer>" if lines else ""


def _dish_waiter_html(view: dict[str, Any]) -> str:
    """Кнопка «Официанту» в карточке поиска конкретного блюда."""
    ref = view.get("dish_ref") or ""
    cid, _, did = ref.partition(":")
    if not (cid and did):
        return ""
    ord_cb = specialties.order_callback(cid, did)
    if not ord_cb:
        return ""
    label = get_string("rich_order_waiter", lang=view["lang"])
    return _row([_btn(label, data=ord_cb, style="primary")])


def render_free_rich_card(view: dict[str, Any], with_photos: bool = True) -> str:
    """Базовая выдача: шапка → (фото блюда) → (официанту) → специалитеты → (спонсор) → 3 места → партнёр → CPA → CTA → подвал."""
    dp = (view.get("dish_photo") or {}).get("url") if with_photos else None
    photo_html = f'<img src="{_xa(dp)}"/>' if dp else ""
    return (
        _head(view)
        + photo_html
        + _dish_waiter_html(view)
        + _dishes_html(view)
        + _sponsored_html(view)
        + _places_html(view)
        + _partner_html(view)
        + _cpa_html(view)
        + _nav_html(view)
        + _footer_html(view)
    )


def render_paid_rich_card(view: dict[str, Any], with_photos: bool = True) -> str:
    """Фолбэк платной выдачи: фото сверху (слайдшоу), таблица сравнения, места с кнопками."""
    _ = _tr(view["lang"])
    out = _head(view)
    photos = [vp["photo"] for vp in view["places"] if vp.get("photo")] if with_photos else []
    if len(photos) == 1:
        out += f'<img src="{_xa(photos[0])}"/>'
    elif photos:
        out += "<tg-slideshow>" + "".join(f'<img src="{_xa(u)}"/>' for u in photos) + "</tg-slideshow>"
    rows = [f"<tr><th>#</th><th>{_x(_('rich_col_place'))}</th><th>⭐</th><th>🚶</th><th>💵</th></tr>"]
    for i, vp in enumerate(view["places"], start=1):
        r10 = _rating10(vp)
        dist = f"{vp['dist']} {_('unit_m')} {vp.get('arrow', '')}" if vp.get("dist") is not None else "—"
        rows.append(
            f"<tr><td>{i}</td><td>{_x(truncate(vp['name'], 22))}</td>"
            f"<td><b>{f'{r10:.1f}' if r10 is not None else '—'}</b></td>"
            f"<td>{_x(dist)}</td><td>{'$' * vp['price'] if vp.get('price') else '—'}</td></tr>"
        )
    out += f"<table bordered striped compact>{''.join(rows)}</table>"
    return out + _places_html(view) + _partner_html(view) + _nav_html(view) + _footer_html(view)


def dishes_block(
    lang: str,
    lat: float,
    lon: float,
    show_unverified: bool | None = None,
    offers_list: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Данные для свёрнутого блока «Что попробовать здесь» (bot/data/specialties.json) + Слот 2."""
    from bot.services import offers

    city = specialties.detect_city(lat, lon)
    dishes = specialties.visible_dishes(city, show_unverified) if city else []
    if not city or not dishes:
        return None
    ru = lang == "ru"
    names = [clean(d["title_local"]) for d in dishes]
    summary = f"🍜 {get_string('rich_try_here', lang=lang)}: {', '.join(names[:3])}"
    summary += "…" if len(names) > 3 else ""
    items = []
    by_id: dict[str, dict[str, Any]] = {d["id"]: d for d in dishes}
    for d in dishes[:3]:
        cb = f"{specialties.DISH_PREFIX}{city['id']}:{d['id']}"
        local = truncate(clean(d["title_local"]), 28)
        alt = clean(d["title_ru"] if ru else d.get("title_en") or d["title_ru"])
        if alt.casefold() == local.casefold():
            alt = ""
        items.append(
            {
                "label": local,
                "alt": alt,
                "title": specialties.dish_title(d, lang),
                "desc": truncate(
                    clean(d["short_desc"] if ru else d.get("short_desc_en") or d["short_desc"]), 120
                ),
                "data": cb if len(cb.encode()) <= 64 else "",
                "verified": bool(d.get("verified")),
            }
        )
    out: dict[str, Any] = {"summary": summary, "items": items}
    if offers_list:
        picked = offers.pick_for_dishes(offers_list, lat, lon, set(by_id))
        if picked is not None:
            off, dish_id, dist_m = picked
            out["partner"] = {
                "id": off["id"],
                "dish": clean(by_id[dish_id]["title_local"]),
                "dist": dist_m,
                "text": offers.offer_text(off, lang),
                "promo": clean(off.get("promo_code") or ""),
            }
    return out


def partner_plain_html(lang: str, partner: dict[str, Any]) -> str:
    """HTML-плашка Слота 1 для classic / compact / text-фолбэка (цитата + промокод)."""
    _ = _tr(lang)
    lines = [
        f"<b>📢 {esc(_('ad_partner_nearby'))} · {partner['dist']} {esc(_('unit_m'))}</b> <i>({esc(_('ad_label'))})</i>"
    ]
    line = " — ".join(x for x in (partner.get("title"), partner.get("text")) if x)
    if line:
        lines.append(esc(line))
    if partner.get("promo"):
        lines.append(f"🎁 {esc(_('ad_promo_label'))}: <code>{esc(partner['promo'])}</code>")
    return "<blockquote>" + "\n".join(lines) + "</blockquote>"


def partner_inline_row(lang: str, partner: dict[str, Any]) -> list[InlineKeyboardButton]:
    """2 широкие кнопки Слота 1 для InlineKeyboardMarkup (через callback_data для учёта кликов)."""
    _ = _tr(lang)
    oid = partner["id"]
    return [
        InlineKeyboardButton(text=_("ad_btn_route"), callback_data=f"ad:r:{oid}", style="primary"),
        InlineKeyboardButton(text=_("ad_btn_contact"), callback_data=f"ad:c:{oid}"),
    ]


def render_text_fallback(view: dict[str, Any]) -> tuple[str, InlineKeyboardMarkup]:
    """Для клиентов/ошибок без Rich: те же 3 блока HTML-текстом с «───» + сетка 3×3 кнопок."""
    _ = _tr(view["lang"])
    head = [f"<b>{esc(_title(view))}</b>"]
    if view["tier"] == "paid":
        head.append(f"<i>{esc(_('rich_sub_paid'))}</i>")
    if view.get("label"):
        head.append(f"📍 {esc(view['label'])}")
    head += [f"<i>{n}</i>" for n in view.get("notes", [])]
    blocks = []
    rows: list[list[InlineKeyboardButton]] = []
    for i, vp in enumerate(view["places"], start=1):
        blocks.append(_place_text(i, vp, view).replace("<br>", "\n"))
        row = [
            InlineKeyboardButton(text=f"{i} · 🗺", url=vp["map"]),
            InlineKeyboardButton(text=f"{i} · 📤", url=vp["share"]),
        ]
        if _fits("vu", vp["pid"]):
            row.insert(1, InlineKeyboardButton(text=f"{i} · 👍", callback_data=f"vu:{vp['pid']}"))
        rows.append(row)
    parts = ["\n".join(head)]
    if view.get("dishes"):
        parts.append(f"<blockquote expandable>{esc(view['dishes']['summary'])}</blockquote>")
        rows.insert(0, [InlineKeyboardButton(text=_("try_here_btn"), callback_data="try_here")])
    parts.append("\n───\n".join(blocks))
    if view.get("partner"):
        parts.append(partner_plain_html(view["lang"], view["partner"]))
        rows.append(partner_inline_row(view["lang"], view["partner"]))
    parts += ["\n".join(view.get("footer", []))] if view.get("footer") else []
    cta = view.get("cta")
    if cta:
        rows.append(
            [
                InlineKeyboardButton(
                    text=cta["text"],
                    callback_data=cta["data"],
                    style="primary",
                    icon_custom_emoji_id=settings.UPSELL_EMOJI_ID or None,
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(text=_("change_params_btn"), callback_data="change_params"),
            InlineKeyboardButton(text=_("new_location_btn"), callback_data="new_search"),
        ]
    )
    return "\n\n".join(parts), InlineKeyboardMarkup(inline_keyboard=rows)


def render_inline_rich(
    place: dict[str, Any],
    lang: str,
    user_lat: float,
    user_lon: float,
    ref_link: str,
    bot_username: str = "",
    credit: str = "",
) -> InputRichMessage:
    """Пересылаемая карточка одного места (inline-режим, «поделиться»). Без фото: в inline
    Rich разрешены только ранее загруженные файлы."""
    _ = _tr(lang)
    vp = view_place(place, user_lat, user_lon, lang, ref_link)
    head = f"<b>{_x(vp['name'])}</b>"
    r10 = _rating10(vp)
    if r10 is not None:
        head += f" · ⭐ <b>{r10:.1f}</b>"
    elif vp.get("rating") is not None:
        head += f" · 🥷 {vp['rating']:.1f}"
    meta = [_x(vp[k]) for k in ("cat",) if vp.get(k)]
    if vp.get("dist") is not None:
        meta.append(f"<b>{vp['dist']} {_x(_('unit_m'))}</b> {vp.get('arrow', '')}")
    if vp.get("street"):
        meta.append(_x(vp["street"]))
    row = [_btn(_("btn_map"), url=vp["map"], style="primary")]
    if bot_username:
        row.append(_btn(_("inline_open_in_bot"), url=f"https://t.me/{bot_username}"))
    body = f"<p>{head}" + (f"<br>{' · '.join(meta)}" if meta else "") + f"</p>{_row(row)}"
    if credit:
        body += f"<footer>{_x(credit)}</footer>"
    return InputRichMessage(html=body, skip_entity_detection=True)


# --- платный виджет (sendWidget) ---

WIDGET_COMPRESSED_LIMIT = 4096
WIDGET_DATA_LIMIT = 1024
_EMOJI = {"cafe": "☕", "bar": "🍸", "restaurant": "🍽"}


class WidgetBundle(NamedTuple):
    html: str
    public_data: str  # статичные данные мест (у Telegram, не на нашем сервере)
    chat_data: str  # живые голоса этого сообщения
    caption: str
    markup: InlineKeyboardMarkup


@cache
def _widget_template() -> str:
    raw = (_ASSETS / "widget_paid.html").read_text(encoding="utf-8")
    return "\n".join(ln.strip() for ln in raw.splitlines() if ln.strip())


def widget_html(lang: str) -> str:
    labels = {
        k: get_string(f"widget_{k}", lang=lang)
        for k in ("been", "closed", "sure", "cancel", "wait", "err", "src", "empty")
    }
    labels["m"] = get_string("unit_m", lang=lang)
    js = json.dumps(labels, ensure_ascii=False).replace("</", "<\\/")
    return _widget_template().replace("__L__", js)


def widget_size(html_code: str) -> int:
    """Размер так, как его считает сервер Telegram: zlib level 9."""
    return len(zlib.compress(html_code.encode(), 9))


def _public_data(view: dict[str, Any]) -> str:
    """JSON мест ≤ 1024 байт: при переполнении укорачиваем названия и убираем улицу/категорию."""
    for name_max, street, cat_max in ((32, True, 22), (24, True, 16), (20, False, 14), (14, False, 0)):
        items = []
        for vp in view["places"]:
            it: dict[str, Any] = {"n": truncate(vp["name"], name_max), "e": _EMOJI[placeholder_name(vp.get("cat"))]}
            if cat_max and vp.get("cat"):
                it["c"] = truncate(vp["cat"], cat_max)
            if vp.get("dist") is not None:
                it["d"], it["a"] = vp["dist"], vp.get("arrow", "")
                it["y"], it["x"] = vp["lat"], vp["lon"]
            r10 = _rating10(vp)
            if r10 is not None:
                it["r"] = r10
                if vp.get("rn"):
                    it["k"] = vp["rn"]
            elif vp.get("rating") is not None:
                it["g"] = round(vp["rating"], 1)
            if vp.get("price"):
                it["$"] = vp["price"]
            if street and vp.get("street"):
                it["s"] = truncate(vp["street"], 28)
            items.append(it)
        raw = json.dumps({"p": items}, ensure_ascii=False, separators=(",", ":"))
        if len(raw.encode()) <= WIDGET_DATA_LIMIT:
            return raw
    return raw


def widget_chat_data(votes: list[list[int]], text: str = "") -> str:
    """chat_data / ответ на запрос: {"v": [[up, down, mine, closed], …], "t": «спасибо…»}."""
    data: dict[str, Any] = {"v": votes}
    if text:
        data["t"] = text
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def widget_keyboard(lang: str, map_url: str, share_url: str) -> InlineKeyboardMarkup:
    """Под виджетом: ссылки выбранного места (обновляются при смене вкладки) + навигация."""
    _ = _tr(lang)
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=_("widget_open_map"), url=map_url, style="primary"),
                InlineKeyboardButton(text=_("btn_share"), url=share_url),
            ],
            [
                InlineKeyboardButton(text=_("change_params_btn"), callback_data="change_params"),
                InlineKeyboardButton(text=_("new_location_btn"), callback_data="new_search"),
            ],
        ]
    )


def widget_caption(view: dict[str, Any]) -> str:
    """Подпись (≤ 1024): видна в списке чатов, уведомлениях и у клиентов без виджетов."""
    _ = _tr(view["lang"])
    lines = [f"<b>⭐ {esc(_title(view))}</b>"]
    for i, vp in enumerate(view["places"], start=1):
        r10 = _rating10(vp)
        seg = [f"⭐ {r10:.1f}"] if r10 is not None else []
        if vp.get("dist") is not None:
            seg.append(f"{vp['dist']} {_('unit_m')}")
        lines.append(f"{i}. {esc(truncate(vp['name'], 32))}" + (f" — {' · '.join(seg)}" if seg else ""))
    tail = [*(f"<i>{n}</i>" for n in view.get("notes", [])), *view.get("footer", [])]
    caption = "\n".join(lines + ([""] + tail if tail else []))
    return caption if len(caption) <= CAPTION_LIMIT else "\n".join(lines)[:CAPTION_LIMIT]


def render_paid_widget(view: dict[str, Any], votes: list[list[int]] | None = None) -> WidgetBundle:
    """Сжатый HTML-бандл (проверяется по zlib level 9) + public_data/chat_data + подпись/кнопки."""
    code = widget_html(view["lang"])
    size = widget_size(code)
    if size > WIDGET_COMPRESSED_LIMIT:  # защита от разрастания шаблона/переводов
        raise ValueError(f"widget too large: {size} bytes compressed")
    if votes is None:
        votes = [[vp.get("up", 0), vp.get("down", 0), 0, 0] for vp in view["places"]]
    first = view["places"][0] if view["places"] else {"map": "https://maps.google.com", "share": "https://t.me"}
    return WidgetBundle(
        html=code,
        public_data=_public_data(view),
        chat_data=widget_chat_data(votes),
        caption=widget_caption(view),
        markup=widget_keyboard(view["lang"], first["map"], first["share"]),
    )


# --- отправка ---


async def send_rich(bot: Bot, chat_id: int, html_code: str) -> Message:
    return await bot.send_rich_message(
        chat_id=chat_id, rich_message=InputRichMessage(html=html_code, skip_entity_detection=True)
    )


async def edit_rich(bot: Bot, chat_id: int, message_id: int, html_code: str) -> None:
    try:
        await bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            rich_message=InputRichMessage(html=html_code, skip_entity_detection=True),
        )
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            raise


def render_try_here_rich(
    lang: str, city: dict[str, Any], dishes: list[dict[str, Any]], with_photos: bool = True
) -> str:
    """Rich-карточка «Что попробовать здесь»: аккордеон <details> по блюдам (1-е открыто)."""
    ru = lang == "ru"
    city_name = clean(city["name_ru"] if ru else city["name_en"])
    header = get_string("rich_try_here", lang=lang)
    unverified_tag = get_string("rich_unverified", lang=lang)
    find_label = get_string("rich_find_dish_nearby", lang=lang)
    waiter_label = get_string("rich_order_waiter", lang=lang)
    out = f"<h3>🍜 {_x(header)}: {_x(city_name)}</h3>"
    has_photos = False
    for i, d in enumerate(dishes):
        local = clean(d["title_local"])
        alt = clean(d["title_ru"] if ru else d.get("title_en") or d["title_ru"])
        summary = f"<b>{_x(local)}</b>"
        if alt and alt.casefold() != local.casefold():
            summary += f" — {_x(alt)}"
        if not d.get("verified"):
            summary += f" · <i>⏳ {_x(unverified_tag)}</i>"
        parts: list[str] = []
        img_url = ((d.get("image") or {}).get("url") or "") if with_photos else ""
        if img_url:
            has_photos = True
            parts.append(f'<img src="{_xa(img_url)}"/>')
        desc = clean(d["short_desc"] if ru else d.get("short_desc_en") or d["short_desc"])
        tip = clean(d["how_to_eat"] if ru else d.get("how_to_eat_en") or d["how_to_eat"])
        text_lines: list[str] = []
        if desc:
            text_lines.append(_x(desc))
        if tip:
            text_lines.append(f"<i>💡 {_x(tip)}</i>")
        if text_lines:
            parts.append(f"<p>{'<br>'.join(text_lines)}</p>")
        row_btns: list[str] = []
        cb = f"{specialties.DISH_PREFIX}{city['id']}:{d['id']}"
        if len(cb.encode()) <= 64:
            row_btns.append(_btn(find_label, data=cb, style="primary"))
        ord_cb = specialties.order_callback(city["id"], d["id"])
        if ord_cb:
            row_btns.append(_btn(waiter_label, data=ord_cb))
        if row_btns:
            parts.append(_row(row_btns))
        open_attr = " open" if i == 0 else ""
        out += f"<details{open_attr}><summary>{summary}</summary>{''.join(parts)}</details>"
    if has_photos:
        out += "<footer>📷 Wikimedia Commons (CC BY / CC BY-SA / PD)</footer>"
    return out


def render_waiter_rich(
    lang: str,
    city: dict[str, Any],
    dish: dict[str, Any],
    *,
    qty: int = 1,
    mild: bool = False,
) -> str:
    """Rich-карточка «Покажите экран официанту»: крупная фраза на местном языке + переключатели."""
    _ = _tr(lang)
    cid = str(city.get("id") or "")
    did = str(dish.get("id") or "")
    clamped = 2 if qty == 2 else 1
    phrase = specialties.order_phrase(city, dish, qty=clamped, mild=mild)
    dtitle = specialties.dish_title(dish, lang)
    meaning_key = "waiter_meaning_mild" if mild else "waiter_meaning_normal"
    meaning = _(meaning_key).format(qty=clamped, dish=clean(dish["title_local"]))

    out = (
        f"<p><i>{_x(_('waiter_card_title'))}</i></p>"
        f"<h2>{_x(phrase)}</h2>"
        f"<p><b>{_x(dtitle)}</b><br><i>{_x(meaning)}</i></p>"
    )
    cb_q1 = specialties.order_callback(cid, did, qty=1, mild=mild)
    cb_q2 = specialties.order_callback(cid, did, qty=2, mild=mild)
    cb_mild = specialties.order_callback(cid, did, qty=clamped, mild=not mild)
    if cb_q1 and cb_q2:
        q1_lbl = _("waiter_btn_qty1")
        q2_lbl = _("waiter_btn_qty2")
        out += _row(
            [
                _btn(f"✓ {q1_lbl}", disabled=True) if clamped == 1 else _btn(q1_lbl, data=cb_q1),
                _btn(f"✓ {q2_lbl}", disabled=True) if clamped == 2 else _btn(q2_lbl, data=cb_q2),
            ]
        )
    if cb_mild:
        mild_lbl = _("waiter_btn_mild")
        if mild:
            out += _row([_btn(f"✓ {mild_lbl}", data=cb_mild, style="primary")])
        else:
            out += _row([_btn(mild_lbl, data=cb_mild)])
    out += f"<footer>{_x(_('waiter_hint_tip'))}</footer>"
    return out


def render_waiter_text(
    lang: str,
    city: dict[str, Any],
    dish: dict[str, Any],
    *,
    qty: int = 1,
    mild: bool = False,
) -> tuple[str, InlineKeyboardMarkup]:
    """Текстовый HTML-фолбэк карточки «Покажите экран официанту»."""
    _ = _tr(lang)
    cid = str(city.get("id") or "")
    did = str(dish.get("id") or "")
    clamped = 2 if qty == 2 else 1
    phrase = specialties.order_phrase(city, dish, qty=clamped, mild=mild)
    dtitle = specialties.dish_title(dish, lang)
    meaning_key = "waiter_meaning_mild" if mild else "waiter_meaning_normal"
    meaning = _(meaning_key).format(qty=clamped, dish=clean(dish["title_local"]))
    text = (
        f"<i>{esc(_('waiter_card_title'))}</i>\n\n"
        f"<blockquote><b>{esc(phrase)}</b></blockquote>\n\n"
        f"<b>{esc(dtitle)}</b>\n"
        f"<i>{esc(meaning)}</i>\n\n"
        f"<i>{esc(_('waiter_hint_tip'))}</i>"
    )
    rows: list[list[InlineKeyboardButton]] = []
    cb_q1 = specialties.order_callback(cid, did, qty=1, mild=mild)
    cb_q2 = specialties.order_callback(cid, did, qty=2, mild=mild)
    cb_mild = specialties.order_callback(cid, did, qty=clamped, mild=not mild)
    if cb_q1 and cb_q2:
        q1_lbl = f"✓ {_('waiter_btn_qty1')}" if clamped == 1 else _("waiter_btn_qty1")
        q2_lbl = f"✓ {_('waiter_btn_qty2')}" if clamped == 2 else _("waiter_btn_qty2")
        rows.append(
            [
                InlineKeyboardButton(text=q1_lbl, callback_data=cb_q1),
                InlineKeyboardButton(text=q2_lbl, callback_data=cb_q2),
            ]
        )
    if cb_mild:
        mild_lbl = f"✓ {_('waiter_btn_mild')}" if mild else _("waiter_btn_mild")
        if mild:
            rows.append([InlineKeyboardButton(text=mild_lbl, callback_data=cb_mild, style="primary")])
        else:
            rows.append([InlineKeyboardButton(text=mild_lbl, callback_data=cb_mild)])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def render_view(view: dict[str, Any], with_photos: bool = True) -> str:
    if view["tier"] == "paid":
        return render_paid_rich_card(view, with_photos)
    return render_free_rich_card(view, with_photos)


async def send_results_rich(bot: Bot, chat_id: int, view: dict[str, Any]) -> Message | None:
    """Rich-выдача с каскадом фолбэков: Rich (с фото) → Rich без фото → HTML-текст + сетка."""
    attempts = [render_view(view, True)]
    has_paid_photos = view["tier"] == "paid" and any(vp.get("photo") for vp in view["places"])
    has_dish_photo = bool((view.get("dish_photo") or {}).get("url"))
    if has_paid_photos or has_dish_photo:
        attempts.append(render_view(view, False))  # битое фото не должно ронять выдачу
    for code in attempts:
        try:
            return await send_rich(bot, chat_id, code)
        except TelegramBadRequest as e:
            logger.warning("rich send failed: %s", e)
        except TelegramAPIError as e:
            logger.error("rich send API error: %s", e)
            break
    text, markup = render_text_fallback(view)
    try:
        return await bot.send_message(
            chat_id, text, parse_mode="HTML", reply_markup=markup, disable_web_page_preview=True
        )
    except TelegramAPIError as e:
        logger.error("text fallback failed: %s", e)
        return None


async def send_paid_widget(
    bot: Bot, chat_id: int, view: dict[str, Any], votes: list[list[int]] | None = None
) -> Message | None:
    """Платная выдача виджетом (только личка). None — не вышло, вызывающий шлёт Rich-фолбэк."""
    try:
        b = render_paid_widget(view, votes)
        return await bot.send_widget(
            chat_id=chat_id,
            html=b.html,
            public_data=b.public_data,
            chat_data=b.chat_data,
            caption=b.caption,
            parse_mode="HTML",
            allow_queries=True,
            reply_markup=b.markup,
        )
    except (TelegramAPIError, ValueError) as e:
        logger.warning("widget send failed, falling back to rich: %s", e)
        return None
