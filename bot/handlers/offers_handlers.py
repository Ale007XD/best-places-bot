# bot/handlers/offers_handlers.py
"""
Админ-управление реестром офферов (/offers) без редеплоя и обработка кликов по слотам
(ad:r:<id> — маршрут, ad:c:<id> — контакт, ad:p:<id> — промокод).
"""

import json
import logging

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from bot.config import settings
from bot.services import cpa, offers, reports
from bot.services.translator import get_string
from bot.utils.textfmt import esc

logger = logging.getLogger(__name__)

router = Router()

_ADD_EXAMPLE = (
    '{"id":"nt-exch-01","city":"nha_trang","lat":12.2388,"lon":109.1967,'
    '"radius_m":400,"category":"exchange","title_ru":"Обмен у Чо Дам",'
    '"text_ru":"Обмен без комиссии по промокоду","url":"https://t.me/partner",'
    '"promo_code":"BEST10","active":true}'
)


def _is_admin(message: Message) -> bool:
    return bool(settings.ADMIN_ID and message.from_user and message.from_user.id == settings.ADMIN_ID)


def _msg_of(callback: CallbackQuery) -> Message | None:
    return callback.message if isinstance(callback.message, Message) else None


@router.message(Command("offers"))
async def cmd_offers(message: Message, command: CommandObject, redis_conn):
    """Админ: /offers [list | toggle <id> | add <json> | del <id> | report [id|send]]."""
    if not _is_admin(message):
        return
    raw_args = (command.args or "").strip()
    parts = raw_args.split(None, 1)
    action = parts[0].lower() if parts else "list"
    rest = parts[1].strip() if len(parts) > 1 else ""

    if action == "toggle":
        if not rest:
            await message.answer("Использование: /offers toggle <offer_id>")
            return
        state = await offers.toggle_offer(redis_conn, rest)
        if state is None:
            await message.answer(f"Оффер {rest!r} не найден.")
            return
        await message.answer(f"Оффер {rest}: {'✅ включён' if state else '⏸ выключен'}.")
        return

    if action == "del":
        if not rest:
            await message.answer("Использование: /offers del <offer_id>")
            return
        ok = await offers.delete_offer(redis_conn, rest)
        await message.answer(
            f"Оффер {rest} удалён из Redis."
            if ok
            else f"Оффер {rest!r} не найден в Redis (статические из JSON отключайте через /offers toggle)."
        )
        return

    if action == "add":
        if not rest:
            await message.answer(f"Использование:\n/offers add {_ADD_EXAMPLE}")
            return
        try:
            obj = json.loads(rest)
        except ValueError as e:
            await message.answer(f"Невалидный JSON: {e}")
            return
        errs = await offers.add_offer(redis_conn, obj)
        if errs:
            await message.answer("Ошибки валидации:\n• " + "\n• ".join(errs))
            return
        await message.answer(f"✅ Оффер {obj['id']} добавлен (активен={obj.get('active', True)}).")
        return

    if action == "report":
        week_id = reports.current_week_id()
        if rest.lower() == "send":
            bot = message.bot
            if bot is None:
                await message.answer("Bot instance недоступен.")
                return
            res = await reports.send_weekly_reports(bot, redis_conn, force=True, commit=True)
            await message.answer(
                f"📤 Отчёты {week_id} отправлены: партнёрам {res['partners']}, админу {res['admin']}."
            )
            return
        rows = await reports.compute_weekly_rows(redis_conn)
        if rest:
            matched = [row for row in rows if row["offer"]["id"] == rest]
            if not matched:
                await message.answer(f"Оффер {rest!r} не найден.")
                return
            await message.answer(reports.format_partner_report(matched[0], week_id), parse_mode="HTML")
            return
        await message.answer(reports.format_admin_digest(rows, week_id), parse_mode="HTML")
        return

    # list (по умолчанию)
    all_offers = await offers.list_offers(redis_conn)
    cpa_stats = await cpa.get_stats(redis_conn)
    if not all_offers and not cpa_stats:
        await message.answer(
            "📢 Реестр офферов пуст.\n"
            f"Добавить без редеплоя:\n/offers add {_ADD_EXAMPLE}"
        )
        return
    lines: list[str] = []
    if all_offers:
        stats = await offers.get_stats(redis_conn, [o["id"] for o in all_offers])
        lines.append(f"📢 Офферы ({len(all_offers)}):")
        for o in all_offers:
            oid = o["id"]
            st = stats[oid]
            flag = "✅" if o.get("active", True) else "⏸"
            ctr = f"{100 * (st['clicks'] + st['routes']) / st['views']:.1f}%" if st["views"] else "—"
            slot = f", {o['slot']}" if o.get("slot") else ""
            lines.append(
                f"{flag} <b>{esc(oid)}</b> ({esc(o['city'])}, {o['radius_m']} м, {esc(o['category'])}{slot})\n"
                f"   👁 {st['views']} · 👆 {st['clicks']} · 🗺 {st['routes']} · 🎁 {st['promo']} · CTR {ctr}"
            )
    if cpa_stats:
        lines.append("\n🧭 CPA-статистика:")
        overrides = await cpa.get_overrides(redis_conn)
        nets = cpa.network_ids(overrides)
        for cid, st in cpa_stats.items():
            clicks = " · ".join(f"{n}: {st[n]}" for n in nets if st.get(n))
            lines.append(f"• <b>{esc(cid)}</b>: 👁 {st['views']}" + (f" · {clicks}" if clicks else ""))
    lines.append(
        "\n<code>/offers toggle &lt;id&gt;</code> · <code>/offers add &lt;json&gt;</code> · "
        "<code>/offers del &lt;id&gt;</code> · <code>/offers report [id|send]</code>"
    )
    await message.answer("\n".join(lines), parse_mode="HTML")


@router.message(Command("cpa"))
async def cmd_cpa(message: Message, command: CommandObject, redis_conn):
    """Админ: /cpa [list | set <net> <https://url> [подпись] | on <net> | off <net> | del <net>]."""
    if not _is_admin(message):
        return
    raw_args = (command.args or "").strip()
    parts = raw_args.split(None, 1)
    action = parts[0].lower() if parts else "list"
    rest = parts[1].strip() if len(parts) > 1 else ""

    if action == "set":
        # Формат: /cpa set <net> <https://url> [Подпись RU | Label EN]
        tokens = rest.split(None, 2)
        if len(tokens) < 2:
            await message.answer(
                "Использование:\n"
                "<code>/cpa set airalo https://airalo.tpk.lu/JZRsOXHP</code>\n"
                "<code>/cpa set holafly https://... 📶 eSIM | 📶 eSIM</code>",
                parse_mode="HTML",
            )
            return
        net, url = tokens[0].lower(), tokens[1]
        label_ru = label_en = ""
        if len(tokens) == 3:
            if "|" in tokens[2]:
                l_ru, l_en = tokens[2].split("|", 1)
                label_ru, label_en = l_ru.strip(), l_en.strip()
            else:
                label_ru = label_en = tokens[2].strip()
        errs = await cpa.set_override(redis_conn, net, url, label_ru=label_ru, label_en=label_en)
        if errs:
            await message.answer("Ошибки:\n• " + "\n• ".join(errs))
            return
        lbl = cpa.label_for(net, "ru", overrides=await cpa.get_overrides(redis_conn))
        await message.answer(
            f"✅ CPA-сеть <b>{esc(net)}</b> ({esc(lbl)}) сохранена в Redis:\n<code>{esc(url)}</code>",
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
        return

    if action in ("on", "off"):
        net = rest.split()[0].lower() if rest else ""
        if not net:
            await message.answer(f"Использование: /cpa {action} <network>")
            return
        ok = await cpa.set_active(redis_conn, net, active=(action == "on"))
        if not ok:
            await message.answer(f"Сеть {net!r} не найдена (для новой используйте /cpa set {net} https://...).")
            return
        await message.answer(f"CPA-сеть {net}: {'✅ включена' if action == 'on' else '⏸ на паузе'}.")
        return

    if action == "del":
        net = rest.split()[0].lower() if rest else ""
        if not net:
            await message.answer("Использование: /cpa del <network>")
            return
        ok = await cpa.delete_override(redis_conn, net)
        await message.answer(
            f"Оверрайд CPA-сети {net} удалён из Redis (возврат к .env / cpa.json)."
            if ok
            else f"Для сети {net!r} нет оверрайда в Redis."
        )
        return

    # list (по умолчанию)
    overrides = await cpa.get_overrides(redis_conn)
    stats = await cpa.get_stats(redis_conn)
    nets = cpa.network_ids(overrides)
    totals = {n: sum(st.get(n, 0) for st in stats.values()) for n in nets}
    lines = ["🧭 <b>CPA-сети</b> (приоритет: Redis → direct → CPA_SHORT_URLS → cpa.json → tp.media):"]
    for n in nets:
        info = cpa.describe_network(n, overrides=overrides)
        flag = "✅" if info["active"] else ("⏸" if info["paused"] else "⚪️")
        clicks = f" · 👆 {totals[n]}" if totals.get(n) else ""
        lines.append(
            f"{flag} <b>{esc(n)}</b> ({esc(info['label_ru'])}) — <i>{esc(info['source'])}</i>{clicks}"
        )
    lines.append(
        "\n<code>/cpa set &lt;net&gt; &lt;https://url&gt; [подпись]</code>\n"
        "<code>/cpa off &lt;net&gt;</code> · <code>/cpa on &lt;net&gt;</code> · <code>/cpa del &lt;net&gt;</code>"
    )
    await message.answer("\n".join(lines), parse_mode="HTML", disable_web_page_preview=True)


# --- Трекинг кликов/маршрутов/промокодов по кнопкам слотов ---


@router.callback_query(F.data.startswith(("ad:r:", "ad:c:", "ad:p:")))
async def ad_action(callback: CallbackQuery, lang_code: str, redis_conn):
    """Инкремент счётчика в Redis + выдача прямой ссылки/промокода пользователю."""
    data = callback.data or ""
    kind, oid = data[3], data[5:]
    offer = await offers.get_offer(redis_conn, oid) if oid else None
    if offer is None:
        await callback.answer()
        return

    def _(key: str) -> str:
        return get_string(key, lang=lang_code)

    title = offers.offer_title(offer, lang_code)
    text = offers.offer_text(offer, lang_code)
    promo = offer.get("promo_code") or ""

    if kind == "p":
        await offers.track_promo(redis_conn, oid)
        msg_text = _("ad_promo_alert").format(promo=promo, title=title or oid)
        await callback.answer(msg_text[:200], show_alert=True)
        return

    msg = _msg_of(callback)
    if kind == "r":
        await offers.track_route(redis_conn, oid)
        await callback.answer()
        if msg is not None:
            map_url = offers.offer_map_url(offer)
            btn = InlineKeyboardButton(text=_("ad_open_route"), url=map_url)
            body = f"<b>🗺 {esc(title or oid)}</b> <i>({esc(_('ad_label'))})</i>"
            if text:
                body += f"\n{esc(text)}"
            if promo:
                body += f"\n🎁 {esc(_('ad_promo_label'))}: <code>{esc(promo)}</code>"
            body += f'\n🔗 <a href="{esc(map_url)}">{esc(_("ad_open_route"))}</a>'
            await msg.answer(
                body,
                parse_mode="HTML",
                disable_web_page_preview=True,
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[btn]]),
            )
        return

    # kind == "c" (контакт / переход по URL партнёра)
    await offers.track_click(redis_conn, oid)
    await callback.answer()
    if msg is not None:
        contact_url = offer["url"]
        btn = InlineKeyboardButton(text=_("ad_open_contact"), url=contact_url)
        body = f"<b>💬 {esc(title or oid)}</b> <i>({esc(_('ad_label'))})</i>"
        if text:
            body += f"\n{esc(text)}"
        if promo:
            body += f"\n🎁 {esc(_('ad_promo_label'))}: <code>{esc(promo)}</code>"
        body += f'\n🔗 <a href="{esc(contact_url)}">{esc(_("ad_open_contact"))}</a>'
        await msg.answer(
            body,
            parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[btn]]),
        )


@router.callback_query(F.data.startswith("cpa:"))
async def cpa_action(callback: CallbackQuery, lang_code: str, redis_conn):
    """Клик по CPA-кнопке (cpa:<city_id>:<network>): инкремент в Redis + прямая UTM-ссылка."""
    parts = (callback.data or "").split(":", 2)
    if len(parts) != 3:
        await callback.answer()
        return
    _, city_id, network = parts
    overrides = await cpa.get_overrides(redis_conn)
    url = cpa.build_url(city_id, network, overrides=overrides)
    if not url:
        await callback.answer()
        return
    await cpa.track_click(redis_conn, city_id, network)
    await callback.answer()
    msg = _msg_of(callback)
    if msg is not None:
        label = cpa.label_for(network, lang_code, overrides=overrides)
        open_txt = get_string("cpa_open_link", lang=lang_code)
        btn = InlineKeyboardButton(text=f"{label} · {open_txt}", url=url)
        await msg.answer(
            f"<b>{esc(label)}</b> <i>({esc(get_string('ad_label', lang=lang_code))})</i>\n"
            f'🔗 <a href="{esc(url)}">{esc(open_txt)} →</a>',
            parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[btn]]),
        )
