# bot/services/products.py
"""Каталог товаров за Telegram Stars (валюта XTR) и их выдача.

Поддерживает два режима витрины:
  - COSMETIC_KEYS (при выключенном paywall, QUOTA_ENABLED=false): 100%-маржинальная косметика
    и поддержка проекта (заморозка серии, угостить кофе, бейдж «Друг бота»).
  - PAYWALL_KEYS (при QUOTA_ENABLED=true): пакеты поисков, Pro и заморозка серии.
"""

import time

from bot.config import settings
from bot.services import quota

PACK_SIZE = 20

# ключ товара → имя настройки с ценой в Stars
_PRICE_SETTING = {
    "pack20": "STARS_PRICE_PACK20",
    "pro_week": "STARS_PRICE_PRO_WEEK",
    "pro_month": "STARS_PRICE_PRO_MONTH",
    "freeze": "STARS_PRICE_FREEZE",
    "tip_coffee": "STARS_PRICE_TIP_COFFEE",
    "tip_supporter": "STARS_PRICE_TIP_SUPPORTER",
}
PRODUCT_KEYS = tuple(_PRICE_SETTING)
PAYWALL_KEYS = ("pack20", "pro_week", "pro_month", "freeze")
COSMETIC_KEYS = ("freeze", "tip_coffee", "tip_supporter")


def price(key: str) -> int:
    return int(getattr(settings, _PRICE_SETTING[key]))


async def supporter_badge(r, uid: int) -> str:
    """Возвращает бейдж поддержки пользователя (или пустую строку)."""
    if r is None:
        return ""
    return str(await r.hget(f"user_supporter:{uid}", "badge") or "")


async def grant(r, uid: int, key: str) -> dict:
    """Выдаёт товар. Возвращает детали для сообщения пользователю."""
    if key == "pack20":
        balance = await quota.add_credits(r, uid, PACK_SIZE)
        return {"amount": PACK_SIZE, "balance": balance}
    if key in ("pro_week", "pro_month"):
        until = await quota.grant_pro(r, uid, 7 if key == "pro_week" else 30)
        return {"pro_until": until}
    if key == "freeze":
        return {"freezes": await quota.add_freezes(r, uid, 1)}
    if key in ("tip_coffee", "tip_supporter"):
        stars = price(key)
        badge = "🌟" if key == "tip_supporter" else "☕"
        skey = f"user_supporter:{uid}"
        cur_badge = await r.hget(skey, "badge")
        final_badge = "🌟" if cur_badge == "🌟" else badge
        total = int(await r.hincrby(skey, "stars", stars))
        await r.hset(skey, mapping={"badge": final_badge, "updated_at": str(int(time.time()))})
        return {"stars": stars, "total_stars": total, "badge": final_badge}
    raise ValueError(f"unknown product: {key}")
