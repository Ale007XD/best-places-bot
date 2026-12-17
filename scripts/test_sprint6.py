# scripts/test_sprint6.py
"""
Тесты Спринта 6:
  1. Stars-косметика в /buy при выключенном paywall (QUOTA_ENABLED=false), оплата tip_coffee /
     tip_supporter и бейдж поддержки в /me.
  2. Чек-лист готовности городов scripts/city_audit.py по декларативному
     bot/data/expansion_cities.json (GO >= 50% эталона vs MANUAL_FALLBACK).

Запуск:
  BOT_TOKEN=1:x ADMIN_ID=1 python -m scripts.test_sprint6
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import fakeredis.aioredis as fakeredis

from bot.handlers import account_handlers as acc
from bot.services import products, quota
from scripts import city_audit


async def test_stars_cosmetics_without_paywall():
    r = fakeredis.FakeRedis(decode_responses=True)
    await quota.set_config(r, enabled=False)

    fake_bot = SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username="NearbyNinjaBot")))
    acc._username_cache = None

    # 1. /buy при выключенном paywall показывает витрину косметики (freeze, tip_coffee, tip_supporter)
    msg = SimpleNamespace(from_user=SimpleNamespace(id=501), answer=AsyncMock())
    await acc.cmd_buy(msg, fake_bot, "ru", r)
    text = msg.answer.await_args.args[0]
    mk = msg.answer.await_args.kwargs["reply_markup"]
    cb_keys = [btn.callback_data for row in mk.inline_keyboard for btn in row if btn.callback_data]
    assert "бесплатный" in text.lower()
    assert cb_keys == ["buy_freeze", "buy_tip_coffee", "buy_tip_supporter"], cb_keys

    # 2. pre_checkout принимает tip_coffee и tip_supporter с ценами из Settings
    for key in ("tip_coffee", "tip_supporter"):
        pq = SimpleNamespace(
            invoice_payload=f"{key}:501",
            from_user=SimpleNamespace(id=501),
            currency="XTR",
            total_amount=products.price(key),
            answer=AsyncMock(),
        )
        await acc.pre_checkout(pq)
        assert pq.answer.await_args.kwargs["ok"] is True

    # 3. successful_payment начисляет бейдж (☕ → 🌟 не понижается) и идемпотентен
    sp1 = SimpleNamespace(
        invoice_payload="tip_coffee:501",
        total_amount=products.price("tip_coffee"),
        telegram_payment_charge_id="chg_coffee_1",
    )
    m1 = SimpleNamespace(from_user=SimpleNamespace(id=501), successful_payment=sp1, answer=AsyncMock())
    await acc.successful_payment(m1, "ru", r)
    assert await products.supporter_badge(r, 501) == "☕"

    sp2 = SimpleNamespace(
        invoice_payload="tip_supporter:501",
        total_amount=products.price("tip_supporter"),
        telegram_payment_charge_id="chg_sup_1",
    )
    m2 = SimpleNamespace(from_user=SimpleNamespace(id=501), successful_payment=sp2, answer=AsyncMock())
    await acc.successful_payment(m2, "ru", r)
    assert await products.supporter_badge(r, 501) == "🌟"
    assert "🌟" in m2.answer.await_args.args[0]

    # /me показывает бейдж «Друг бота»
    me_msg = SimpleNamespace(from_user=SimpleNamespace(id=501), answer=AsyncMock())
    await acc.cmd_me(me_msg, fake_bot, "ru", r)
    assert "🌟 Друг бота" in me_msg.answer.await_args.args[0]


def test_city_audit_checklist():
    rows = city_audit.evaluate_cities()
    by_id = {r["city_id"]: r for r in rows}
    assert set(by_id) >= {"nha_trang", "da_nang", "phuket", "phu_quoc", "phan_thiet", "phan_rang"}

    # Tier 1 + Фукуок проходят GO (>= 50% эталона), Фантьет и Фанранг — MANUAL_FALLBACK
    assert by_id["nha_trang"]["osm_go"] is True and by_id["nha_trang"]["rel_pct"] == 100.0
    assert by_id["da_nang"]["osm_go"] is True and by_id["da_nang"]["rel_pct"] > 150.0
    assert by_id["phu_quoc"]["osm_go"] is True
    assert by_id["phan_thiet"]["osm_go"] is False and by_id["phan_thiet"]["status"] == "MANUAL_FALLBACK"
    assert by_id["phan_rang"]["osm_go"] is False and by_id["phan_rang"]["status"] == "MANUAL_FALLBACK"

    table = city_audit.format_table(rows)
    assert "nha_trang" in table and "MANUAL_FALLBACK" in table


def main():
    asyncio.run(test_stars_cosmetics_without_paywall())
    test_city_audit_checklist()
    print("sprint6 ok")


if __name__ == "__main__":
    main()
