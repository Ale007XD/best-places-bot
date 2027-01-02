# bot/handlers/community_handlers.py
"""
Отметки «был здесь» 👍/👎 и «🚫 Закрыто» — во всех видах выдачи.

  • classic/compact: callback vu:/vd:/cl:<place_id> под карточками — счётчики на кнопках;
  • rich (базовая выдача из OSM/Geoapify с сохранённым видом): перерисовка Rich-сообщения на
    месте — «✓ 👍 19», счётчик в строке метаданных; «🚫» (cx:) сначала заменяет ряд кнопок места
    на «Точно закрыто? Да / Отмена» на 5 секунд (cl: / cn:), после подтверждения блок места
    сворачивается в серую строку;
  • виджет платной выдачи: @router.widget_query() — v:<i>:<u|d|x> (оценки) и
    t:<i>:<lat>,<lon>:<название> (смена вкладки → синхронизация кнопок 🗺/📤 под виджетом).
"""

import asyncio
import logging
import time

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WidgetQuery,
)
from redis.exceptions import RedisError

from bot.config import settings
from bot.handlers import account_handlers as acc
from bot.services import cards, community
from bot.services import results_view as rv
from bot.services.cards import vote_label
from bot.services.translator import get_string
from bot.utils import links
from bot.utils.textfmt import clean, truncate

logger = logging.getLogger(__name__)

router = Router()

CONFIRM_SEC = 5
_tasks: set[asyncio.Task] = set()  # сильные ссылки на отложенные откаты подтверждения


def _with_counts(
    markup: InlineKeyboardMarkup, pid: str, up: int, down: int, mine: str
) -> InlineKeyboardMarkup:
    """Обновляет счётчики на кнопках 👍/👎 этой карточки; свой голос помечается ✅."""
    rows = []
    for row in markup.inline_keyboard:
        new_row = []
        for b in row:
            if b.callback_data == f"vu:{pid}":
                b = InlineKeyboardButton(
                    text=vote_label("👍", up, mine == "up"), callback_data=b.callback_data
                )
            elif b.callback_data == f"vd:{pid}":
                b = InlineKeyboardButton(
                    text=vote_label("👎", down, mine == "down"), callback_data=b.callback_data
                )
            new_row.append(b)
        rows.append(new_row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


# --- Rich: перерисовка сохранённого вида ---


async def _rich_view(callback: CallbackQuery, redis_conn) -> tuple[Message, dict] | None:
    """Сохранённый вид Rich-выдачи этого сообщения (есть только у базовой выдачи OSM/Geoapify)."""
    msg = callback.message if isinstance(callback.message, Message) else None
    if msg is None or getattr(msg, "rich_message", None) is None:
        return None
    view = await rv.load_view(redis_conn, msg.chat.id, msg.message_id)
    return (msg, view) if view else None


async def _redraw(bot: Bot, redis_conn, chat_id: int, message_id: int, view: dict) -> None:
    await rv.save_view(redis_conn, chat_id, message_id, view)
    try:
        await cards.edit_rich(bot, chat_id, message_id, cards.render_view(view))
    except TelegramAPIError as e:
        logger.warning("rich redraw failed: %s", e)


@router.callback_query(F.data.startswith(("vu:", "vd:")))
async def vote(
    callback: CallbackQuery, lang_code: str, redis_conn, analytics=None, bot: Bot | None = None
):
    data = callback.data or ""
    pid = data[3:]
    direction = "up" if data.startswith("vu:") else "down"
    uid = callback.from_user.id

    # Не чаще раза в ~0.6 с на пользователя — защита от накрутки кликами.
    if not await redis_conn.set(f"throttle:vote:{uid}", 1, nx=True, px=600):
        await callback.answer()
        return

    try:
        res = await community.record_vote(redis_conn, uid, pid, direction)
    except RedisError:
        logger.exception("vote failed")
        await callback.answer()
        return

    text = get_string("vote_thanks", lang=lang_code).format(up=res.up, down=res.down)
    if res.rewarded:
        text += "\n" + get_string("vote_reward", lang=lang_code)
    await callback.answer(text)

    rich = await _rich_view(callback, redis_conn)
    bot_inst = bot or getattr(callback, "bot", None)
    if rich is not None and bot_inst is not None:
        # Rich-выдача: «✓ 👍 19» и счётчик в строке метаданных — на месте
        msg, view = rich
        vp = rv.find_place(view, pid)
        if vp is not None:
            vp["up"], vp["down"] = res.up, res.down
            view.setdefault("mine", {})[pid] = direction
            await _redraw(bot_inst, redis_conn, msg.chat.id, msg.message_id, view)
    else:
        # Счётчики прямо на кнопках карточки (в личном чате карточка принадлежит одному человеку)
        msg = callback.message if isinstance(callback.message, Message) else None
        if msg is not None and msg.reply_markup is not None:
            try:
                await msg.edit_reply_markup(
                    reply_markup=_with_counts(msg.reply_markup, pid, res.up, res.down, direction)
                )
            except TelegramBadRequest as e:
                if "message is not modified" not in str(e):
                    logger.warning("vote markup update failed: %s", e)

    if analytics and res.changed:
        await analytics.track_feature_use("vote", direction)

    if direction == "up" and res.changed:
        await _maybe_send_vote_coupon(callback, pid, uid, lang_code, redis_conn, rich)


async def _maybe_send_vote_coupon(
    callback: CallbackQuery, pid: str, uid: int, lang_code: str, redis_conn, rich
) -> None:
    """Купон-промокод по кнопке «был здесь» (👍): не чаще раза в сутки на пару (user, offer)."""
    from bot.services import offers
    from bot.utils.textfmt import esc

    if not offers.bot_ads_allowed(lang_code):
        return

    lat = lon = None
    if rich is not None:
        vp = rv.find_place(rich[1], pid)
        if vp and vp.get("lat") is not None and vp.get("lon") is not None:
            lat, lon = float(vp["lat"]), float(vp["lon"])
    if lat is None:
        try:
            meta = await redis_conn.hgetall(f"place:meta:{pid}")
            if meta.get("lat") and meta.get("lon"):
                lat, lon = float(meta["lat"]), float(meta["lon"])
        except (RedisError, ValueError):
            return
    if lat is None or lon is None:
        return
    picked = offers.pick_vote_coupon(await offers.list_offers(redis_conn), lat, lon)
    if picked is None:
        return
    offer, dist_m = picked
    oid = offer["id"]
    if not await redis_conn.set(f"coupon:sent:{uid}:{oid}", 1, nx=True, ex=86400):
        return
    await offers.track_promo(redis_conn, oid)
    msg = callback.message if isinstance(callback.message, Message) else None
    if msg is None:
        return
    title = offers.offer_title(offer, lang_code) or oid
    text = offers.offer_text(offer, lang_code)
    promo = offer.get("promo_code") or ""
    body = (
        f"🎁 <b>{esc(get_string('ad_vote_coupon_title', lang=lang_code))}</b> "
        f"<i>({esc(get_string('ad_label', lang=lang_code))})</i>\n"
        f"{esc(title)} · {dist_m} {esc(get_string('unit_m', lang=lang_code))}"
    )
    if text:
        body += f"\n{esc(text)}"
    body += f"\n{esc(get_string('ad_promo_label', lang=lang_code))}: <code>{esc(promo)}</code>"
    mk = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=get_string("ad_btn_route", lang=lang_code),
                    callback_data=f"ad:r:{oid}",
                ),
                InlineKeyboardButton(
                    text=get_string("ad_btn_contact", lang=lang_code),
                    callback_data=f"ad:c:{oid}",
                ),
            ]
        ]
    )
    try:
        await msg.answer(body, parse_mode="HTML", disable_web_page_preview=True, reply_markup=mk)
    except TelegramAPIError as e:
        logger.warning("vote coupon send failed: %s", e)


def _mark_closed(markup: InlineKeyboardMarkup, pid: str) -> InlineKeyboardMarkup:
    """Кнопка «🚫 Закрыто» этой карточки получает ✅ (жалоба принята)."""
    rows = []
    for row in markup.inline_keyboard:
        new_row = []
        for b in row:
            if b.callback_data == f"cl:{pid}" and not (b.text or "").endswith("✅"):
                b = InlineKeyboardButton(text=f"{b.text} ✅", callback_data=b.callback_data)
            new_row.append(b)
        rows.append(new_row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _revert_confirm(bot: Bot, redis_conn, chat_id: int, message_id: int, pid: str, ts: float):
    """Через CONFIRM_SEC без ответа «Точно закрыто?» возвращается обычный ряд кнопок."""
    await asyncio.sleep(CONFIRM_SEC)
    view = await rv.load_view(redis_conn, chat_id, message_id)
    if view and view.get("confirm", {}).get(pid) == ts:
        view["confirm"].pop(pid, None)
        await _redraw(bot, redis_conn, chat_id, message_id, view)


@router.callback_query(F.data.startswith("cx:"))
async def closed_ask(
    callback: CallbackQuery, lang_code: str, redis_conn, analytics=None, bot: Bot | None = None
):
    """«🚫» в Rich-выдаче: защита от случайного тапа — сначала подтверждение на 5 секунд."""
    pid = (callback.data or "")[3:]
    bot_inst = bot or getattr(callback, "bot", None)
    rich = await _rich_view(callback, redis_conn)
    if rich is None or bot_inst is None:  # вид не сохранён/истёк — сразу жалоба
        await _report(callback, pid, bot_inst, lang_code, redis_conn, analytics)
        return
    msg, view = rich
    await callback.answer()
    ts = time.time()
    view.setdefault("confirm", {})[pid] = ts
    await _redraw(bot_inst, redis_conn, msg.chat.id, msg.message_id, view)
    task = asyncio.create_task(
        _revert_confirm(bot_inst, redis_conn, msg.chat.id, msg.message_id, pid, ts)
    )
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


@router.callback_query(F.data.startswith("cn:"))
async def closed_cancel(callback: CallbackQuery, redis_conn, bot: Bot | None = None):
    pid = (callback.data or "")[3:]
    await callback.answer()
    bot_inst = bot or getattr(callback, "bot", None)
    rich = await _rich_view(callback, redis_conn)
    if rich is not None and bot_inst is not None:
        msg, view = rich
        view.get("confirm", {}).pop(pid, None)
        await _redraw(bot_inst, redis_conn, msg.chat.id, msg.message_id, view)


@router.callback_query(F.data.startswith("cl:"))
async def closed_report(
    callback: CallbackQuery, lang_code: str, redis_conn, analytics=None, bot: Bot | None = None
):
    """«🚫 Закрыто»: жалоба на место. Порог CLOSED_REPORTS_THRESHOLD разных людей (админ — сразу)."""
    await _report(callback, (callback.data or "")[3:], bot or getattr(callback, "bot", None), lang_code, redis_conn, analytics)


async def _report(
    callback: CallbackQuery, pid: str, bot: Bot | None, lang_code: str, redis_conn, analytics
):
    uid = callback.from_user.id
    if not pid or not await redis_conn.set(f"throttle:closed:{uid}", 1, nx=True, px=600):
        await callback.answer()
        return

    is_admin = bool(settings.ADMIN_ID) and uid == settings.ADMIN_ID
    weight = settings.CLOSED_REPORTS_THRESHOLD if is_admin else 1
    try:
        res = await community.report_closed(redis_conn, uid, pid, weight)
    except RedisError:
        logger.exception("closed report failed")
        await callback.answer()
        return

    if res.limited:
        await callback.answer(get_string("closed_limit", lang=lang_code), show_alert=True)
        return
    await callback.answer(_closed_text(res, lang_code))

    rich = await _rich_view(callback, redis_conn)
    if rich is not None and bot is not None:
        # блок места сворачивается в серую строку «— отмечено как закрытое»
        msg, view = rich
        view.get("confirm", {}).pop(pid, None)
        if pid not in view.setdefault("closed", []):
            view["closed"].append(pid)
        await _redraw(bot, redis_conn, msg.chat.id, msg.message_id, view)
    else:
        msg = callback.message if isinstance(callback.message, Message) else None
        if msg is not None and msg.reply_markup is not None:
            try:
                await msg.edit_reply_markup(reply_markup=_mark_closed(msg.reply_markup, pid))
            except TelegramBadRequest as e:
                if "message is not modified" not in str(e):
                    logger.warning("closed markup update failed: %s", e)

    if analytics and res.first:
        await analytics.track_feature_use("closed_report", "hidden" if res.hidden else "pending")


def _closed_text(res: community.ClosedResult, lang_code: str) -> str:
    if res.hidden:
        text = get_string("closed_hidden", lang=lang_code)
    elif res.first:
        text = get_string("closed_thanks", lang=lang_code).format(
            n=res.total, need=settings.CLOSED_REPORTS_THRESHOLD
        )
    else:
        text = get_string("closed_already", lang=lang_code)
    if res.rewarded:
        text += "\n" + get_string("vote_reward", lang=lang_code)
    return text


# --- Виджет платной выдачи ---


async def _answer(q: WidgetQuery, data: str | None = None) -> None:
    try:
        await q.answer(data=data)
    except TelegramAPIError as e:
        logger.warning("answerWidgetQuery failed: %s", e)


def _parse_tab(data: str) -> tuple[int, float, float, str] | None:
    """t:<i>:<lat>,<lon>:<название> → (i, lat, lon, название). data — недоверенный ввод."""
    try:
        _, i, coords, *rest = data.split(":", 3)
        lat_s, lon_s = coords.split(",", 1)
        lat, lon = float(lat_s), float(lon_s)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        return int(i), lat, lon, truncate(clean(rest[0] if rest else ""), 40)
    except (ValueError, IndexError):
        return None


@router.widget_query()
async def widget_query(q: WidgetQuery, bot: Bot, lang_code: str, redis_conn, analytics=None):
    """Запросы виджета: оценки (v:) и смена вкладки (t:). Отвечаем ВСЕГДА (иначе TIMEOUT)."""
    data = q.data or ""
    if q.chat is None or q.message_id is None:
        await _answer(q)
        return
    chat_id, message_id, uid = q.chat.id, q.message_id, q.from_user.id

    if data.startswith("t:"):  # синхронизация нижних кнопок 🗺 / 📤 с выбранной вкладкой
        tab = _parse_tab(data)
        if tab is not None:
            _, lat, lon, name = tab
            place = {"name": name, "lat": lat, "lon": lon}  # без адреса → точная ссылка по координатам
            try:
                ref = await acc.ref_link(bot, uid)
            except TelegramAPIError:
                ref = ""
            try:
                await bot.edit_message_reply_markup(
                    chat_id=chat_id,
                    message_id=message_id,
                    reply_markup=cards.widget_keyboard(
                        lang_code, links.map_url(place), links.share_url(place, ref, lang_code)
                    ),
                )
            except TelegramBadRequest as e:
                if "message is not modified" not in str(e):
                    logger.warning("widget markup sync failed: %s", e)
        await _answer(q)
        return

    st = await rv.load_widget(redis_conn, chat_id, message_id)
    parts = data.split(":")
    if not st or len(parts) != 3 or parts[0] != "v" or parts[2] not in ("u", "d", "x"):
        await _answer(q)
        return
    pids: list[str] = st.get("p", [])
    try:
        pid = pids[int(parts[1])]
    except (ValueError, IndexError):
        await _answer(q)
        return
    if not pid or not await redis_conn.set(f"throttle:vote:{uid}", 1, nx=True, px=600):
        await _answer(q)
        return

    lang = st.get("l") or lang_code
    try:
        if parts[2] == "x":
            is_admin = bool(settings.ADMIN_ID) and uid == settings.ADMIN_ID
            res = await community.report_closed(
                redis_conn, uid, pid, settings.CLOSED_REPORTS_THRESHOLD if is_admin else 1
            )
            text = (
                get_string("closed_limit", lang=lang) if res.limited else _closed_text(res, lang)
            )
            if analytics and res.first:
                await analytics.track_feature_use("closed_report", "hidden" if res.hidden else "pending")
        else:
            direction = "up" if parts[2] == "u" else "down"
            vres = await community.record_vote(redis_conn, uid, pid, direction)
            text = get_string("widget_thanks", lang=lang)
            if vres.rewarded:
                text += " " + get_string("vote_reward", lang=lang)
            if analytics and vres.changed:
                await analytics.track_feature_use("vote", direction)
        votes = await rv.votes_snapshot(redis_conn, uid, pids)
    except RedisError:
        logger.exception("widget vote failed")
        await _answer(q, cards.widget_chat_data([], get_string("widget_err", lang=lang)))
        return

    # Ответ — сразу (виджет перерисуется без ожидания), затем «тихая» правка chat_data:
    # счётчики обновятся и после пересоздания виджета, без пометки «изменено».
    await _answer(q, cards.widget_chat_data(votes, text))
    try:
        await bot.edit_message_widget_data(
            chat_id=chat_id, message_id=message_id, chat_data=cards.widget_chat_data(votes)
        )
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            logger.warning("editMessageWidgetData failed: %s", e)
    except TelegramAPIError as e:
        logger.warning("editMessageWidgetData failed: %s", e)
