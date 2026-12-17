# bot/services/reports.py
"""
Еженедельные авто-отчёты партнёрам (Спринт 5).

Собирает дельту за неделю по Redis-счётчикам каждого оффера (views, clicks, routes, promo, CTR)
относительно предыдущего снапшота `ad:snap:{offer_id}` и отправляет:
  - напрямую партнёру, если у оффера задан `partner_chat_id`;
  - сводку админу (`ADMIN_ID`) для пересылки остальным партнёрам.

Идемпотентность авто-рассылки: ключ `ad:report:week:{YYYY}-W{WW}` не даёт отправить отчёт дважды
за одну календарную неделю. Расписание задаётся через .env (PARTNER_REPORT_*).
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from redis.exceptions import RedisError

from bot.config import settings
from bot.services import offers
from bot.utils.textfmt import esc

logger = logging.getLogger(__name__)

_SNAP_PREFIX = "ad:snap:"
_WEEK_KEY_PREFIX = "ad:report:week:"
_FIELDS = ("views", "clicks", "routes", "promo")


def _local_now() -> datetime:
    tz = timezone(timedelta(hours=settings.QUOTA_UTC_OFFSET_HOURS))
    return datetime.now(tz)


def current_week_id(now: datetime | None = None) -> str:
    dt = now or _local_now()
    iso = dt.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _ctr(views: int, clicks: int, routes: int) -> str:
    return f"{100 * (clicks + routes) / views:.1f}%" if views > 0 else "—"


async def compute_weekly_rows(
    r, offers_list: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """Возвращает статистику (недельная дельта + всего) по каждому офферу."""
    all_offers = offers_list if offers_list is not None else await offers.list_offers(r)
    if not all_offers:
        return []
    total_stats = await offers.get_stats(r, [o["id"] for o in all_offers])
    async with r.pipeline(transaction=False) as pipe:
        for o in all_offers:
            pipe.hgetall(f"{_SNAP_PREFIX}{o['id']}")
        snaps = await pipe.execute()

    rows: list[dict[str, Any]] = []
    for o, snap in zip(all_offers, snaps, strict=True):
        oid = o["id"]
        tot = total_stats[oid]
        snap = snap or {}
        delta = {k: max(tot[k] - int(snap.get(k, 0)), 0) for k in _FIELDS}
        rows.append({"offer": o, "week": delta, "total": tot})
    return rows


async def save_snapshots(r, rows: list[dict[str, Any]], week_id: str) -> None:
    """Фиксирует текущие итоговые счётчики как базу для следующей недели."""
    if not rows:
        return
    async with r.pipeline(transaction=False) as pipe:
        for row in rows:
            oid = row["offer"]["id"]
            tot = row["total"]
            pipe.hset(
                f"{_SNAP_PREFIX}{oid}",
                mapping={**{k: str(tot[k]) for k in _FIELDS}, "week": week_id},
            )
        await pipe.execute()


def format_partner_report(row: dict[str, Any], week_id: str) -> str:
    """Готовый отчёт для одного партнёра (по docs/sales/partner-report-template.md)."""
    o = row["offer"]
    w, t = row["week"], row["total"]
    title = offers.offer_title(o, "ru") or o["id"]
    w_ctr = _ctr(w["views"], w["clicks"], w["routes"])
    t_ctr = _ctr(t["views"], t["clicks"], t["routes"])
    slot = o.get("slot") or "nearby"
    lines = [
        f"📊 <b>Отчёт Best Places Bot · {esc(week_id)}</b>",
        f"Партнёр: <b>{esc(title)}</b> (<code>{esc(o['id'])}</code> · {esc(o['city'])}, {slot})",
        "",
        "<b>За неделю:</b>",
        f"• Показы: <b>{w['views']}</b>",
        f"• Маршруты: <b>{w['routes']}</b> · Клики: <b>{w['clicks']}</b> · CTR: <b>{w_ctr}</b>",
        f"• Промокоды: <b>{w['promo']}</b>",
        "",
        f"<i>Всего с запуска: 👁 {t['views']} · 🗺 {t['routes']} · 👆 {t['clicks']} · 🎁 {t['promo']} · CTR {t_ctr}</i>",
    ]
    return "\n".join(lines)


def format_admin_digest(rows: list[dict[str, Any]], week_id: str) -> str:
    """Сводный еженедельный отчёт админу по всем офферам."""
    if not rows:
        return f"📊 Отчёт {week_id}: активных офферов нет."
    lines = [f"📊 <b>Еженедельный отчёт по офферам · {esc(week_id)}</b>"]
    for row in rows:
        o = row["offer"]
        w, t = row["week"], row["total"]
        flag = "✅" if o.get("active", True) else "⏸"
        w_ctr = _ctr(w["views"], w["clicks"], w["routes"])
        lines.append(
            f"{flag} <b>{esc(o['id'])}</b> ({esc(o['city'])}): "
            f"нед 👁 {w['views']} · 🗺 {w['routes']} · 👆 {w['clicks']} · 🎁 {w['promo']} (CTR {w_ctr}) "
            f"| всего 👁 {t['views']}"
        )
    return "\n".join(lines)


async def send_weekly_reports(
    bot: Bot, r, *, force: bool = False, commit: bool = True, now: datetime | None = None
) -> dict[str, int]:
    """Отправляет еженедельные отчёты партнёрам (с partner_chat_id) и сводку админу.

    Возвращает {"partners": N, "admin": 0|1, "skipped": 0|1}.
    """
    week_id = current_week_id(now)
    week_key = f"{_WEEK_KEY_PREFIX}{week_id}"
    if not force and await r.get(week_key):
        return {"partners": 0, "admin": 0, "skipped": 1}

    rows = await compute_weekly_rows(r)
    if not rows:
        return {"partners": 0, "admin": 0, "skipped": 1}

    sent_partners = 0
    for row in rows:
        chat_id = row["offer"].get("partner_chat_id")
        if not chat_id:
            continue
        try:
            await bot.send_message(
                int(chat_id),
                format_partner_report(row, week_id),
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
            sent_partners += 1
        except (TelegramAPIError, ValueError) as e:
            logger.warning("partner report send failed (%s → %s): %s", row["offer"]["id"], chat_id, e)

    sent_admin = 0
    if settings.ADMIN_ID:
        try:
            await bot.send_message(
                settings.ADMIN_ID,
                format_admin_digest(rows, week_id),
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
            sent_admin = 1
        except TelegramAPIError as e:
            logger.warning("admin digest send failed: %s", e)

    if commit:
        await save_snapshots(r, rows, week_id)
        await r.set(week_key, "1", ex=90 * 86400)

    return {"partners": sent_partners, "admin": sent_admin, "skipped": 0}


async def weekly_report_loop(bot: Bot, r) -> None:
    """Фоновая задача: раз в час проверяет день/час и один раз в неделю рассылает отчёты."""
    while True:
        try:
            now = _local_now()
            if (
                now.weekday() == settings.PARTNER_REPORT_WEEKDAY
                and now.hour >= settings.PARTNER_REPORT_HOUR
            ):
                res = await send_weekly_reports(bot, r, now=now)
                if not res["skipped"]:
                    logger.info("Weekly partner reports sent: %s", res)
        except asyncio.CancelledError:
            raise
        except (RedisError, Exception) as e:  # noqa: BLE001
            logger.warning("weekly_report_loop error: %s", e)
        await asyncio.sleep(3600)
