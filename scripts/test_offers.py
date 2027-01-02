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
        lang="ru",
        tier="free",
        places=[{"place_id": "osm:n/1", "name": "Cafe", "lat": LAT, "lon": LON}],
        user_lat=LAT,
        user_lon=LON,
        ref_link="",
        kind="all",
        radius=200,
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
        lang="ru",
        tier="free",
        places=[{"place_id": "osm:n/1", "name": "Cafe", "lat": LAT, "lon": LON}],
        user_lat=LAT,
        user_lon=LON,
        ref_link="",
        kind="all",
        radius=200,
        dishes=dishes,
        partner=partner,
    )
    html_rich = cards.render_free_rich_card(view)
    assert "<hr/><blockquote>" in html_rich and "<cite>Реклама</cite>" in html_rich
    assert "Партнёр рядом" in html_rich and "<mark>BEST10</mark>" in html_rich
    assert 'data="ad:r:nt-exch-01"' in html_rich and 'data="ad:c:nt-exch-01"' in html_rich
    assert 'data="ad:p:nt-exch-01"' not in html_rich  # Вариант 1: 2 широкие кнопки, промокод в тексте
    # Слот 2 внутри специалитетов
    assert "у партнёра в" in html_rich and 'data="ad:r:nt-food-01"' in html_rich

    # Text fallback тоже содержит цитату с плашкой и 2 кнопки
    txt, mk = cards.render_text_fallback(view)
    assert "<blockquote>" in txt and "Партнёр рядом" in txt and "<code>BEST10</code>" in txt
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

        # Callback ad:p: (промокод — обратная совместимость со старыми сообщениями)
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

    # 3. /offers list показывает сводку счётчиков (и валидный Telegram HTML без сырых <id>/<json>)
    await oh.cmd_offers(admin_msg, SimpleNamespace(args="list"), r)
    out = admin_msg.answer.await_args.args[0]
    assert "nt-exch-01" in out and "👁 2" in out and "👆 1" in out and "🗺 1" in out
    assert "<id>" not in out and "<json>" not in out and "&lt;id&gt;" in out

    # 4. /offers toggle выключает оффер
    await oh.cmd_offers(admin_msg, SimpleNamespace(args="toggle nt-exch-01"), r)
    assert "выключен" in admin_msg.answer.await_args.args[0]
    assert offers.pick_nearby(await offers.list_offers(r), LAT, LON) is None

    # 5. /offers del удаляет из Redis
    await oh.cmd_offers(admin_msg, SimpleNamespace(args="del nt-exch-01"), r)
    assert await offers.get_offer(r, "nt-exch-01") is None


async def test_cpa_top3_and_vote_coupon():
    from bot.config import settings
    from bot.handlers import community_handlers as ch
    from bot.services import cpa

    r = fakeredis.FakeRedis(decode_responses=True)

    # 1. Без маркеров CPA-слой выключен (никаких немонетизированных ссылок)
    old_tp, old_trs, old_gyg = (
        settings.CPA_TRAVELPAYOUTS_MARKER,
        settings.CPA_TRAVELPAYOUTS_TRS,
        settings.CPA_GYG_PARTNER_ID,
    )
    try:
        settings.CPA_TRAVELPAYOUTS_MARKER = ""
        settings.CPA_TRAVELPAYOUTS_TRS = ""
        settings.CPA_GYG_PARTNER_ID = ""
        assert cpa.links_for_point(LAT, LON, "ru") is None

        # С маркерами появляются UTM-ссылки с обязательным p=<promo_id> (без missing argument: p)
        settings.CPA_TRAVELPAYOUTS_MARKER = "123456"
        settings.CPA_TRAVELPAYOUTS_TRS = "998877"
        settings.CPA_GYG_PARTNER_ID = "GYG99"
        cpa_data = cpa.links_for_point(LAT, LON, "ru")
        assert cpa_data is not None and cpa_data["city_id"] == "nha_trang"
        assert len(cpa_data["items"]) == 3
        u_tr = cpa.build_url("nha_trang", "tripster")
        u_kl = cpa.build_url("nha_trang", "klook")
        u_ai = cpa.build_url("nha_trang", "airalo")
        assert u_tr and "p=652" in u_tr and "trs=998877" in u_tr
        assert u_kl and "p=4110" in u_kl and "trs=998877" in u_kl
        assert u_ai and "p=8310" in u_ai and "trs=998877" in u_ai
        u = cpa.build_url("nha_trang", "gyg")
        assert u and "partner_id=GYG99" in u and "utm_campaign=cpa_nha_trang" in u

        # Спонсорская карточка top3 + CPA-блок рендерятся в Rich-карточке
        top3_offer = {**SAMPLE_DISH_PARTNER, "id": "nt-top3-01", "slot": "top3"}
        assert offers.pick_sponsored_top3([top3_offer, SAMPLE_EXCHANGE], LAT, LON)[0]["id"] == "nt-top3-01"
        assert offers.pick_nearby([top3_offer], LAT, LON) is None  # top3 не дублируется в Слоте 1
        view = rv.build_view(
            lang="ru",
            tier="free",
            places=[{"place_id": "osm:n/1", "name": "Cafe", "lat": LAT, "lon": LON}],
            user_lat=LAT,
            user_lon=LON,
            ref_link="",
            kind="all",
            radius=200,
            sponsored=rv.partner_view(top3_offer, 110, "ru"),
            cpa=cpa_data,
        )
        h = cards.render_free_rich_card(view)
        assert "⭐ Bánh Căn 51 · 110 м" in h and 'data="cpa:nha_trang:tripster"' in h

        # CPA callback инкрементирует cpa:clicks и отдаёт прямую ссылку и в тексте, и на кнопке
        cb_msg = SimpleNamespace(answer=AsyncMock())
        cb_cpa = SimpleNamespace(data="cpa:nha_trang:gyg", message=cb_msg, answer=AsyncMock())
        orig_msg_of = oh._msg_of
        oh._msg_of = lambda cb: cb.message
        try:
            await oh.cpa_action(cb_cpa, "ru", r)
            await cpa.track_view(r, "nha_trang")
        finally:
            oh._msg_of = orig_msg_of
        sent_text = cb_msg.answer.call_args.args[0]
        assert '<a href="https://www.getyourguide.com/' in sent_text
        assert "🧭 🧭" not in sent_text
        cs = await cpa.get_stats(r)
        assert cs["nha_trang"]["views"] == 1 and cs["nha_trang"]["gyg"] == 1, cs
    finally:
        settings.CPA_TRAVELPAYOUTS_MARKER = old_tp
        settings.CPA_TRAVELPAYOUTS_TRS = old_trs
        settings.CPA_GYG_PARTNER_ID = old_gyg

    # 2. Купон по кнопке «был здесь» (👍) + анти-спам (1 раз в сутки) + гейт BOT_ADS_DISABLED_LANGS="ru"
    assert offers.bot_ads_allowed("ru") is False
    assert offers.bot_ads_allowed("en") is True
    await offers.add_offer(r, {**SAMPLE_EXCHANGE, "coupon_on_vote": True})
    await r.hset("place:meta:osm:n/55", mapping={"lat": str(LAT), "lon": str(LON), "name": "Test Cafe"})
    vote_msg = SimpleNamespace(chat=SimpleNamespace(id=10), message_id=5, reply_markup=None, answer=AsyncMock())
    cb_v = SimpleNamespace(data="vu:osm:n/55", from_user=SimpleNamespace(id=77), message=vote_msg, answer=AsyncMock())
    # По умолчанию для "ru" купон/реклама в Telegram-боте отключены (запрет ФАС с 01.01.2027)
    await ch.vote(cb_v, "ru", r)
    st_ru = (await offers.get_stats(r, ["nt-exch-01"]))["nt-exch-01"]
    assert st_ru["promo"] == 0, st_ru
    # Для "en" купон отправляется штатно (и _maybe_send_vote_coupon инкрементирует ad:promo)
    await ch._maybe_send_vote_coupon(cb_v, "osm:n/55", 77, "en", r, None)
    st = (await offers.get_stats(r, ["nt-exch-01"]))["nt-exch-01"]
    assert st["promo"] == 1, st
    # Повторный вызов за сутки не начисляет купон второй раз
    await ch._maybe_send_vote_coupon(cb_v, "osm:n/55", 77, "en", r, None)
    st2 = (await offers.get_stats(r, ["nt-exch-01"]))["nt-exch-01"]
    assert st2["promo"] == 1, st2
    # При пустом BOT_ADS_DISABLED_LANGS купон работает и для "ru" (другой пользователь)
    old_disabled = settings.BOT_ADS_DISABLED_LANGS
    try:
        settings.BOT_ADS_DISABLED_LANGS = ""
        assert offers.bot_ads_allowed("ru") is True
        await ch._maybe_send_vote_coupon(cb_v, "osm:n/55", 78, "ru", r, None)
        st3 = (await offers.get_stats(r, ["nt-exch-01"]))["nt-exch-01"]
        assert st3["promo"] == 2, st3
    finally:
        settings.BOT_ADS_DISABLED_LANGS = old_disabled


async def test_sprint5_declarative_cpa_inline_and_reports():
    from bot.config import settings
    from bot.handlers import inline_handlers as ih
    from bot.services import cpa, reports

    r = fakeredis.FakeRedis(decode_responses=True)

    # 1. Декларативный CPA: прямой CPA_KLOOK_AID и короткая ссылка short_url с динамическим sub_id
    old_klook = settings.CPA_KLOOK_AID
    try:
        settings.CPA_KLOOK_AID = "KLOOK777"
        u_kl = cpa.build_url("nha_trang", "klook")
        assert u_kl and "aid=KLOOK777" in u_kl and "tp.media" not in u_kl, u_kl
    finally:
        settings.CPA_KLOOK_AID = old_klook

    # Подставим short_url в кэшированный конфиг сети gettransfer — работает без правки Python
    cfg = cpa.load()
    orig_short = cfg["networks"]["gettransfer"]["short_url"]
    try:
        cfg["networks"]["gettransfer"]["short_url"] = "https://tp.st/TestShort"
        u_gt = cpa.build_url("nha_trang", "gettransfer")
        assert u_gt == "https://tp.st/TestShort?sub_id=nha_trang_gettransfer", u_gt
        assert cpa.label_for("gettransfer", "ru") == "🚕 Трансфер"
    finally:
        cfg["networks"]["gettransfer"]["short_url"] = orig_short

    # 2. Слот 3 («Inline-закреп»): slot="inline" не попадает в Слот 1, но идёт первым в inline
    inline_off = {**SAMPLE_EXCHANGE, "id": "nt-inline-01", "slot": "inline", "partner_chat_id": 55501}
    assert offers.pick_nearby([inline_off], LAT, LON) is None
    picked = offers.pick_inline_pin([inline_off, SAMPLE_DISH_PARTNER], LAT, LON)
    assert picked is not None and picked[0]["id"] == "nt-inline-01"
    article = ih._result_for_offer(inline_off, picked[1], "ru", "NearbyNinjaBot")
    assert article.id.startswith("ad-") and "Реклама" in article.title
    assert SAMPLE_EXCHANGE["promo_code"] in article.input_message_content.message_text

    # 3. Еженедельные авто-отчёты: дельта, CTR, отправка партнёру + админу и идемпотентность
    await offers.add_offer(r, inline_off)
    for _ in range(10):
        await offers.track_view(r, "nt-inline-01")
    await offers.track_route(r, "nt-inline-01")
    await offers.track_click(r, "nt-inline-01")
    await offers.track_promo(r, "nt-inline-01")

    fake_bot = SimpleNamespace(send_message=AsyncMock())
    res1 = await reports.send_weekly_reports(fake_bot, r, force=False, commit=True)
    assert res1 == {"partners": 1, "admin": 1, "skipped": 0}, res1
    # В сообщении партнёру — недельная дельта 10 показов и CTR 20.0%
    partner_call = fake_bot.send_message.call_args_list[0]
    assert partner_call.args[0] == 55501 and "20.0%" in partner_call.args[1]

    # Повторный запуск в ту же неделю пропускается (идемпотентность)
    res2 = await reports.send_weekly_reports(fake_bot, r, force=False, commit=True)
    assert res2["skipped"] == 1

    # Новые события после снапшота попадают в дельту следующей недели (а всего = сумма)
    await offers.track_view(r, "nt-inline-01")
    await offers.track_view(r, "nt-inline-01")
    rows = await reports.compute_weekly_rows(r)
    row = next(x for x in rows if x["offer"]["id"] == "nt-inline-01")
    assert row["week"]["views"] == 2 and row["total"]["views"] == 12

    # /offers report <id> отдаёт готовый отчёт админу
    admin_msg = SimpleNamespace(from_user=SimpleNamespace(id=1), bot=fake_bot, answer=AsyncMock())
    await oh.cmd_offers(admin_msg, SimpleNamespace(args="report nt-inline-01"), r)
    assert "nt-inline-01" in admin_msg.answer.await_args.args[0]


async def test_cpa_redis_admin_and_env_fallback():
    from bot.config import settings
    from bot.services import cpa

    r = fakeredis.FakeRedis(decode_responses=True)
    orig_short = settings.CPA_SHORT_URLS
    admin_msg = SimpleNamespace(from_user=SimpleNamespace(id=1), answer=AsyncMock())
    try:
        # 1. Запасной слой CPA_SHORT_URLS в .env (формат k=v и JSON)
        settings.CPA_SHORT_URLS = "airalo=https://airalo.tpk.lu/ENVTEST,gettransfer=https://tp.st/GT"
        u_env = await cpa.build_url_async(r, "nha_trang", "airalo")
        assert u_env == "https://airalo.tpk.lu/ENVTEST?sub_id=nha_trang_airalo", u_env
        assert cpa.parse_short_urls_env('{"airalo":"https://tp.st/JSON"}') == {"airalo": "https://tp.st/JSON"}

        # 2. /cpa set перекрывает .env без рестарта
        await oh.cmd_cpa(admin_msg, SimpleNamespace(args="set airalo https://airalo.tpk.lu/LIVE"), r)
        assert "сохранена в Redis" in admin_msg.answer.await_args.args[0]
        u_live = await cpa.build_url_async(r, "nha_trang", "airalo")
        assert u_live == "https://airalo.tpk.lu/LIVE?sub_id=nha_trang_airalo", u_live

        # 3. Добавление нового партнёра, которого нет в cpa.json (смена CPA-партнёра на лету)
        await oh.cmd_cpa(
            admin_msg,
            SimpleNamespace(args="set holafly https://partner.example/esim 📶 Holafly | 📶 Holafly EN"),
            r,
        )
        assert "holafly" in admin_msg.answer.await_args.args[0]
        data = await cpa.links_for_point_async(r, LAT, LON, "ru")
        assert data is not None
        nets = {it["network"]: it for it in data["items"]}
        assert "holafly" in nets and nets["holafly"]["label"] == "📶 Holafly"

        # 4. /cpa off ставит сеть на паузу (перекрывает даже .env)
        await oh.cmd_cpa(admin_msg, SimpleNamespace(args="off airalo"), r)
        assert "на паузе" in admin_msg.answer.await_args.args[0]
        assert await cpa.build_url_async(r, "nha_trang", "airalo") is None

        # 5. /cpa on возвращает сеть с её Redis-ссылкой
        await oh.cmd_cpa(admin_msg, SimpleNamespace(args="on airalo"), r)
        assert (
            await cpa.build_url_async(r, "nha_trang", "airalo") == "https://airalo.tpk.lu/LIVE?sub_id=nha_trang_airalo"
        )

        # 6. /cpa del удаляет Redis-оверрайд → возврат к CPA_SHORT_URLS из .env
        await oh.cmd_cpa(admin_msg, SimpleNamespace(args="del airalo"), r)
        assert (
            await cpa.build_url_async(r, "nha_trang", "airalo")
            == "https://airalo.tpk.lu/ENVTEST?sub_id=nha_trang_airalo"
        )

        # 7. /cpa (list) показывает статус и источники
        await oh.cmd_cpa(admin_msg, SimpleNamespace(args=""), r)
        txt = admin_msg.answer.await_args.args[0]
        assert "CPA-сети" in txt and "holafly" in txt and "CPA_SHORT_URLS" in txt

        # 8. cpa_action резолвит живой Redis URL даже для новой сети
        cb_msg = SimpleNamespace(answer=AsyncMock())
        cb = SimpleNamespace(data="cpa:nha_trang:holafly", message=cb_msg, answer=AsyncMock())
        orig_msg_of = oh._msg_of
        oh._msg_of = lambda _cb: cb_msg
        try:
            await oh.cpa_action(cb, "en", r)
        finally:
            oh._msg_of = orig_msg_of
        assert "partner.example/esim" in cb_msg.answer.await_args.args[0]
        assert "Holafly EN" in cb_msg.answer.await_args.args[0]
        cs = await cpa.get_stats(r)
        assert cs["nha_trang"]["holafly"] == 1
    finally:
        settings.CPA_SHORT_URLS = orig_short


def test_cpa_thailand_and_specialties_autofallback():
    from bot.config import settings
    from bot.services import cpa, specialties

    orig_marker = settings.CPA_TRAVELPAYOUTS_MARKER
    orig_gyg = settings.CPA_GYG_PARTNER_ID
    settings.CPA_TRAVELPAYOUTS_MARKER = "M42"
    settings.CPA_GYG_PARTNER_ID = "GYG42"
    try:
        # 1. Новые города Таиланда в cpa.json
        for cid, slug in (("bangkok", "bangkok"), ("chiang_mai", "chiang-mai"), ("pattaya", "pattaya")):
            u_ai = cpa.build_url(cid, "airalo")
            u_kl = cpa.build_url(cid, "klook")
            assert u_ai and "thailand-esim" in u_ai, (cid, u_ai)
            assert u_kl and f"city%2F{slug}" in u_kl, (cid, u_kl)

        # 2. Автофолбэк из specialties.json для синтетического города (никогда не пересекается с cpa.json)
        real_sp_load = specialties.load
        try:
            specialties.load = lambda: {
                "cities": {
                    "test_autofallback_th": {
                        "name_ru": "Тест-Остров",
                        "name_en": "Test Island",
                        "country_code": "TH",
                        "center": {"lat": 0.1, "lon": 0.1},
                        "radius_km": 20.0,
                        "specialties": [],
                    }
                }
            }
            u_ai = cpa.build_url("test_autofallback_th", "airalo")
            u_gyg = cpa.build_url("test_autofallback_th", "gyg")
            assert u_ai and "thailand-esim" in u_ai and "sub_id=test_autofallback_th_airalo" in u_ai, u_ai
            assert u_gyg and "q=Test+Island" in u_gyg and "utm_campaign=cpa_test_autofallback_th" in u_gyg, u_gyg
            res = cpa.links_for_point(0.1, 0.1, "ru")
            assert res is not None and res["city_id"] == "test_autofallback_th" and res["city_name"] == "Тест-Остров", (
                res
            )
        finally:
            specialties.load = real_sp_load
    finally:
        settings.CPA_TRAVELPAYOUTS_MARKER = orig_marker
        settings.CPA_GYG_PARTNER_ID = orig_gyg


def main():
    test_validation_and_static_file()
    test_slots_rendering_and_no_placeholders()
    asyncio.run(test_redis_counters_and_admin_commands())
    asyncio.run(test_cpa_top3_and_vote_coupon())
    asyncio.run(test_sprint5_declarative_cpa_inline_and_reports())
    asyncio.run(test_cpa_redis_admin_and_env_fallback())
    test_cpa_thailand_and_specialties_autofallback()
    print("offers ok")


if __name__ == "__main__":
    main()
