"""python -m scripts.test_offers — тесты Спринта 2: offers.json, валидатор, Слоты 1–2, Redis-счётчики, /offers.

Запуск: PYTHONPATH=. BOT_TOKEN=x ADMIN_ID=1 python -m scripts.test_offers
"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import fakeredis.aioredis as fakeredis

from bot.handlers import offers_handlers as oh
from bot.services import cards, offers
from bot.services import results_view as rv

# Нячанг
LAT, LON = 12.2388, 109.1967

SAMPLE_EXCHANGE = {
    "id": "nt-exch-01",
    "city": "nha_trang",
    "lat": LAT + 0.0012,
    "lon": LON + 0.0005,
    "radius_m": 400,
    "category": "обменник",
    "title_ru": "Обмен у Чо Дам",
    "title_en": "Cho Dam Exchange",
    "text_ru": "Обмен без комиссии по промокоду",
    "text_en": "Zero-commission exchange",
    "url": "https://t.me/partner_exch",
    "promo_code": "BEST10",
    "priority": 10,
    "active": True,
}

SAMPLE_DISH_PARTNER = {
    "id": "nt-food-01",
    "city": "nha_trang",
    "lat": LAT + 0.0010,
    "lon": LON,
    "radius_m": 500,
    "category": "food",
    "title_ru": "Bánh Căn 51",
    "text_ru": "Скидка 10% по промокоду бота",
    "url": "https://t.me/partner_food",
    "promo_code": "NINJA10",
    "dish_ids": ["banh_can_nha_trang"],
    "priority": 5,
    "active": True,
}


def test_validation_and_static_file():
    # 1. Реальный bot/data/offers.json валиден
    raw = json.loads(offers.DATA_PATH.read_text(encoding="utf-8"))
    assert offers.validate(raw) == [], offers.validate(raw)

    # 2. Радиус > 3000 м отклоняется
    bad_rad = {**SAMPLE_EXCHANGE, "radius_m": 3500}
    assert any("3000" in e for e in offers.validate_offer(bad_rad))

    # 3. Неверный URL отклоняется
    bad_url = {**SAMPLE_EXCHANGE, "url": "http://insecure.example"}
    assert any("https://" in e for e in offers.validate_offer(bad_url))

    # 4. Анти-дублирование: два активных оффера одной категории в пересекающейся зоне запрещены
    dup = {**SAMPLE_EXCHANGE, "id": "nt-exch-02", "lat": LAT + 0.0015}
    errs = offers.validate({"offers": [SAMPLE_EXCHANGE, dup]})
    assert any("пересечение" in e for e in errs), errs

    # 5. Если второй неактивен — конфликта нет
    dup_off = {**dup, "active": False}
    assert offers.validate({"offers": [SAMPLE_EXCHANGE, dup_off]}) == []


def test_slots_rendering_and_no_placeholders():
    # Вне радиуса → None, плашек нет (критерий «Отсутствие заглушек»)
    far_lat, far_lon = 10.7769, 106.7009
    assert offers.pick_nearby([SAMPLE_EXCHANGE], far_lat, far_lon) is None

    view_empty = rv.build_view(
        lang="ru", tier="free",
        places=[{"place_id": "osm:n/1", "name": "Cafe", "lat": LAT, "lon": LON}],
        user_lat=LAT, user_lon=LON, ref_link="", kind="all", radius=200,
    )
    html_empty = cards.render_free_rich_card(view_empty)
    assert "Партнёр рядом" not in html_empty and "Реклама" not in html_empty

    # Внутри радиуса → Слот 1 («Партнёр рядом») и Слот 2 («Специалити-блок») рендерятся с пометкой «Реклама»
    picked = offers.pick_nearby([SAMPLE_EXCHANGE, SAMPLE_DISH_PARTNER], LAT, LON)
    assert picked is not None and picked[0]["id"] == "nt-exch-01"  # выше priority
    partner = rv.partner_view(picked[0], picked[1], "ru")

    dishes = cards.dishes_block(
        "ru", LAT, LON, show_unverified=True, offers_list=[SAMPLE_EXCHANGE, SAMPLE_DISH_PARTNER]
    )
    assert dishes is not None and dishes.get("partner", {}).get("id") == "nt-food-01"

    view = rv.build_view(
        lang="ru", tier="free",
        places=[{"place_id": "osm:n/1", "name": "Cafe", "lat": LAT, "lon": LON}],
        user_lat=LAT, user_lon=LON, ref_link="", kind="all", radius=200,
        dishes=dishes, partner=partner,
    )
    html_rich = cards.render_free_rich_card(view)
    assert "Партнёр рядом" in html_rich and "(Реклама)" in html_rich
    assert 'data="ad:r:nt-exch-01"' in html_rich and 'data="ad:c:nt-exch-01"' in html_rich
    assert 'data="ad:p:nt-exch-01"' in html_rich
    # Слот 2 внутри специалитетов
    assert "у партнёра в" in html_rich and 'data="ad:r:nt-food-01"' in html_rich

    # Text fallback тоже содержит плашку и кнопки
    txt, mk = cards.render_text_fallback(view)
    assert "Партнёр рядом" in txt and "(Реклама)" in txt
    assert any(b.callback_data == "ad:r:nt-exch-01" for row in mk.inline_keyboard for b in row)


async def test_redis_counters_and_admin_commands():
    r = fakeredis.FakeRedis(decode_responses=True)

    # 1. /offers add (валидация + добавление в Redis без редеплоя)
    admin_msg = SimpleNamespace(from_user=SimpleNamespace(id=1), answer=AsyncMock())
    await oh.cmd_offers(admin_msg, SimpleNamespace(args="add " + json.dumps(SAMPLE_EXCHANGE)), r)
    assert "✅ Оффер nt-exch-01 добавлен" in admin_msg.answer.await_args.args[0]

    # 2. Счётчики views / routes / clicks / promo
    await offers.track_view(r, "nt-exch-01")
    await offers.track_view(r, "nt-exch-01")

    # Callback ad:r: (маршрут)
    cb_msg = SimpleNamespace(answer=AsyncMock())
    cb_r = SimpleNamespace(data="ad:r:nt-exch-01", message=cb_msg, answer=AsyncMock())
    orig_msg_of = oh._msg_of
    oh._msg_of = lambda cb: cb.message
    try:
        await oh.ad_action(cb_r, "ru", r)
        cb_r.answer.assert_awaited_once()
        assert "google.com/maps" in cb_msg.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].url

        # Callback ad:c: (контакт)
        cb_c = SimpleNamespace(data="ad:c:nt-exch-01", message=cb_msg, answer=AsyncMock())
        await oh.ad_action(cb_c, "ru", r)
        assert cb_msg.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].url == "https://t.me/partner_exch"

        # Callback ad:p: (промокод)
        cb_p = SimpleNamespace(data="ad:p:nt-exch-01", message=cb_msg, answer=AsyncMock())
        await oh.ad_action(cb_p, "ru", r)
        assert "BEST10" in cb_p.answer.await_args.args[0]
        assert cb_p.answer.await_args.kwargs["show_alert"] is True
    finally:
        oh._msg_of = orig_msg_of

    st = (await offers.get_stats(r, ["nt-exch-01"]))["nt-exch-01"]
    assert st == {"views": 2, "clicks": 1, "routes": 1, "promo": 1}, st
    # Ключи не имеют TTL (-1)
    assert await r.ttl("ad:views:nt-exch-01") == -1

    # 3. /offers list показывает сводку счётчиков
    await oh.cmd_offers(admin_msg, SimpleNamespace(args="list"), r)
    out = admin_msg.answer.await_args.args[0]
    assert "nt-exch-01" in out and "👁 2" in out and "👆 1" in out and "🗺 1" in out

    # 4. /offers toggle выключает оффер
    await oh.cmd_offers(admin_msg, SimpleNamespace(args="toggle nt-exch-01"), r)
    assert "выключен" in admin_msg.answer.await_args.args[0]
    assert offers.pick_nearby(await offers.list_offers(r), LAT, LON) is None

    # 5. /offers del удаляет из Redis
    await oh.cmd_offers(admin_msg, SimpleNamespace(args="del nt-exch-01"), r)
    assert await offers.get_offer(r, "nt-exch-01") is None


def main():
    test_validation_and_static_file()
    test_slots_rendering_and_no_placeholders()
    asyncio.run(test_redis_counters_and_admin_commands())
    print("offers ok")


if __name__ == "__main__":
    main()
