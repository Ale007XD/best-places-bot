"""python -m scripts.test_cards_ui — тесты Rich-карточек, виджета и микросостояний (без сети, fakeredis).

Запуск: PYTHONPATH=. BOT_TOKEN=x FSQ_API_KEY=x python -m scripts.test_cards_ui
"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import fakeredis.aioredis as fakeredis
from aiogram.types import InputRichMessage

from bot.handlers import account_handlers as acc
from bot.handlers import community_handlers as ch
from bot.services import cards, community
from bot.services import results_view as rv

# Нячанг (есть в bot/data/specialties.json)
LAT, LON = 12.2388, 109.1967

FREE_PLACES = [
    {
        "place_id": "gp:place1",
        "name": "Quán Cơm Tấm Bà Năm",
        "primary_type": "Вьетнамская кухня",
        "vicinity": "ул. Thống Nhất, 42, Nha Trang",
        "lat": LAT + 0.0011,
        "lon": LON + 0.0007,
        "votes": {"up": 18, "down": 0},
        "source": "geoapify",
    },
    {
        "place_id": "gp:place2",
        "name": "Highlands Coffee",
        "primary_type": "Кофейня",
        "vicinity": "ул. Ngô Gia Tự, 15, Nha Trang",
        "lat": LAT,
        "lon": LON + 0.0017,
        "votes": {"up": 9, "down": 1},
        "source": "geoapify",
    },
    {
        "place_id": "osm:n12345",
        "name": "Bún Cá Sứa 87",
        "primary_type": "Уличная еда",
        "vicinity": "",  # пустой адрес не должен выводить заглушку
        "lat": LAT - 0.0014,
        "lon": LON + 0.0012,
        "votes": {"up": 0, "down": 0},  # нули не выводятся
        "source": "osm",
    },
]

PAID_PLACES = [
    {
        "place_id": "fsq_aaa111",
        "name": "Lanterns Vietnamese Restaurant — Best Local Cuisine",
        "primary_type": "Vietnamese Restaurant",
        "vicinity": "30A Nguyễn Thiện Thuật, Nha Trang, Khánh Hòa",
        "lat": LAT + 0.0010,
        "lon": LON + 0.0005,
        "rating": 4.45,  # 8.9 в шкале FSQ
        "user_ratings_total": 312,
        "price": 2,
        "photo_url": "https://fastly.4sqi.net/img/general/600x400/1.jpg",
        "votes": {"up": 5, "down": 1},
        "source": "fsq",
    },
    {
        "place_id": "fsq_bbb222",
        "name": "Rainforest Coffee",
        "primary_type": "Coffee Shop",
        "vicinity": "79B Củ Chi, Nha Trang",
        "lat": LAT - 0.0008,
        "lon": LON + 0.0010,
        "rating": 4.2,
        "user_ratings_total": 88,
        "price": 1,
        "photo_url": "https://fastly.4sqi.net/img/general/600x400/2.jpg",
        "source": "fsq",
    },
    {
        "place_id": "fsq_ccc333",
        "name": "Skylight Rooftop Bar",
        "primary_type": "Cocktail Bar",
        "vicinity": "38 Trần Phú, Nha Trang",
        "lat": LAT + 0.0020,
        "lon": LON - 0.0005,
        "rating": 4.6,
        "user_ratings_total": 510,
        "price": 3,
        "source": "fsq",
    },
]


def test_free_rich_card():
    dishes = cards.dishes_block("ru", LAT, LON, show_unverified=True)
    assert dishes is not None and dishes["items"] and dishes["items"][0]["data"], "Nha Trang should have specialties"

    view = rv.build_view(
        lang="ru",
        tier="free",
        places=FREE_PLACES,
        user_lat=LAT,
        user_lon=LON,
        ref_link="https://t.me/NearbyNinjaBot?start=ref_1",
        kind="all",
        radius=200,
        cta={"text": "⭐ Открыть рейтинги и фото · от 50 Stars", "data": "unlock"},
        dishes=dishes,
        footer=["🗺 Powered by Geoapify · © OpenStreetMap contributors"],
    )
    assert view["storable"] is True, "OSM/Geoapify view is storable"

    html_code = cards.render_free_rich_card(view)
    assert "<h3>Кафе, рестораны и бары · до 200 м</h3>" in html_code
    assert "Базовый поиск · без рейтингов и фото" not in html_code
    assert "Quán Cơm Tấm Bà Năm" in html_code
    assert "👍 18" in html_code
    assert "👍 0" not in html_code and "👎 0" not in html_code
    # Под каждым заведением свой ряд кнопок, в т.ч. cx: для подтверждения закрытия
    assert 'data="cx:gp:place1"' in html_code
    assert 'data="vu:osm:n12345"' in html_code
    # Свёрнутый блок специалитетов: сверху (перед местами), короткая кнопка-ссылка в локальном названии
    assert "<details><summary>" in html_code
    assert html_code.index("<details><summary>") < html_code.index("Quán Cơm Tấm Bà Năm")
    assert 'data="try_here"' in html_code
    assert 'style="link"' in html_code and 'data="dish:nha_trang:' in html_code
    assert "</tg-button> — " in html_code
    # Метка «⏳ не подтверждено» показывается для verified=False и скрыта для verified=True
    unverified_dishes = {
        **dishes,
        "items": [{**dishes["items"][0], "verified": False}],
    }
    verified_dishes = {
        **dishes,
        "items": [{**dishes["items"][0], "verified": True}],
    }
    assert "⏳ не подтверждено" in cards.render_free_rich_card({**view, "dishes": unverified_dishes})
    assert "⏳ не подтверждено" not in cards.render_free_rich_card({**view, "dishes": verified_dishes})
    # Синий CTA
    assert 'style="primary"' in html_code and 'data="unlock"' in html_code
    # Кнопки радиуса (200 м — отключена как активная)
    assert 'type="disabled">✓ 200 м</tg-button>' in html_code
    assert 'data="rr:500"' in html_code

    # Фото конкретного блюда при поиске по блюду (с фолбэком without_photos)
    dish_view = {
        **view,
        "dish": "Bánh căn",
        "dish_photo": {"url": "https://upload.wikimedia.org/a.jpg", "credit": "CC"},
    }
    assert '<img src="https://upload.wikimedia.org/a.jpg"/>' in cards.render_free_rich_card(dish_view, True)
    assert '<img src="https://upload.wikimedia.org/a.jpg"/>' not in cards.render_free_rich_card(dish_view, False)

    # Rich-карточка «Что попробовать здесь»: аккордеон по блюдам (1-е открыто, фото + кнопка внутри)
    import re

    city_obj = {"id": "nha_trang", "name_ru": "Нячанг", "name_en": "Nha Trang"}
    sample_dishes = [
        {
            "id": "d1",
            "title_ru": "Блюдо 1",
            "title_en": "Dish 1",
            "title_local": "Món 1",
            "short_desc": "Описание 1",
            "how_to_eat": "Есть так",
            "verified": True,
            "image": {"url": "https://upload.wikimedia.org/1.jpg"},
        },
        {
            "id": "d2",
            "title_ru": "Блюдо 2",
            "title_en": "Dish 2",
            "title_local": "Món 2",
            "short_desc": "Описание 2",
            "how_to_eat": "Есть сяк",
            "verified": True,
            "image": {"url": "https://upload.wikimedia.org/2.jpg"},
        },
        {
            "id": "d3",
            "title_ru": "Блюдо 3",
            "title_en": "Dish 3",
            "title_local": "Món 3",
            "short_desc": "Описание 3",
            "how_to_eat": "Есть ещё",
            "verified": False,
        },
    ]
    th_html = cards.render_try_here_rich("ru", city_obj, sample_dishes)
    assert "<tg-slideshow>" not in th_html and "Wikimedia Commons" in th_html
    assert th_html.count("<details open>") == 1
    open_blocks = re.findall(r"<details open><summary>(.*?)</summary>(.*?)</details>", th_html)
    assert len(open_blocks) == 1
    assert "<b>Món 1</b> — Блюдо 1" in open_blocks[0][0]
    assert '<img src="https://upload.wikimedia.org/1.jpg"/>' in open_blocks[0][1]
    assert 'data="dish:nha_trang:d1"' in open_blocks[0][1]
    assert "🔎 Найти рядом" in open_blocks[0][1]
    assert 'data="ord:nha_trang:d1"' in open_blocks[0][1]
    assert "🗣️ Официанту" in open_blocks[0][1]
    closed_blocks = re.findall(r"<details><summary>(.*?)</summary>(.*?)</details>", th_html)
    assert len(closed_blocks) == 2
    assert "<b>Món 2</b> — Блюдо 2" in closed_blocks[0][0]
    assert '<img src="https://upload.wikimedia.org/2.jpg"/>' in closed_blocks[0][1]
    assert 'data="dish:nha_trang:d2"' in closed_blocks[0][1]
    assert 'data="ord:nha_trang:d2"' in closed_blocks[0][1]
    assert "⏳ не подтверждено" in closed_blocks[1][0]
    assert "<img " not in closed_blocks[1][1] and 'data="dish:nha_trang:d3"' in closed_blocks[1][1]
    assert 'data="ord:nha_trang:d3"' in closed_blocks[1][1]
    # Без фото (фолбэк при битом URL) — нет <img> и подвала Wikimedia
    th_no_photo = cards.render_try_here_rich("ru", city_obj, sample_dishes, with_photos=False)
    assert "<img " not in th_no_photo and "Wikimedia Commons" not in th_no_photo
    # Локализация кнопок поиска блюда и фразы официанту в en/zh
    en_try = cards.render_try_here_rich("en", city_obj, sample_dishes)
    zh_try = cards.render_try_here_rich("zh", city_obj, sample_dishes)
    assert "🔎 Find nearby" in en_try and "🗣️ Waiter phrase" in en_try
    assert "🔎 查找附近" in zh_try and "🗣️ 给服务员看" in zh_try

    # Кнопка «Официанту» в выдаче поиска по конкретному блюду
    dish_ref_view = {**dish_view, "dish_ref": "nha_trang:d1"}
    dish_ref_html = cards.render_free_rich_card(dish_ref_view, True)
    assert 'data="ord:nha_trang:d1"' in dish_ref_html and "🗣️ Официанту" in dish_ref_html
    assert 'data="ord:' not in cards.render_free_rich_card({**view, "dishes": None}, True)

    # Карточка «Покажите экран официанту» (Rich + текстовый фолбэк) для VN и TH
    vn_city_obj = {"id": "hanoi", "country_code": "VN", "name_ru": "Ханой", "name_en": "Hanoi"}
    th_city_obj = {"id": "bangkok", "country_code": "TH", "name_ru": "Бангкок", "name_en": "Bangkok"}
    vn_dish = {"id": "pho_bo_hanoi", "title_ru": "Фо Бо", "title_en": "Pho Bo", "title_local": "Phở bò"}
    th_dish = {"id": "pad_thai_bangkok", "title_ru": "Пад Тай", "title_en": "Pad Thai", "title_local": "ผัดไทย"}
    w_vn = cards.render_waiter_rich("ru", vn_city_obj, vn_dish, qty=1, mild=False)
    assert "<h2>Cho tôi 1 phần Phở bò, cảm ơn!</h2>" in w_vn
    assert 'type="disabled">✓ 1 порция</tg-button>' in w_vn
    assert 'data="ord:20:hanoi:pho_bo_hanoi"' in w_vn
    assert 'data="ord:11:hanoi:pho_bo_hanoi"' in w_vn
    w_th_mild = cards.render_waiter_rich("en", th_city_obj, th_dish, qty=2, mild=True)
    assert "<h2>ขอ ผัดไทย 2 ที่ ไม่เผ็ด ขอบคุณครับ/ค่ะ</h2>" in w_th_mild
    assert 'type="disabled">✓ 2 portions</tg-button>' in w_th_mild
    assert 'data="ord:11:bangkok:pad_thai_bangkok"' in w_th_mild
    assert 'data="ord:20:bangkok:pad_thai_bangkok"' in w_th_mild and 'style="primary"' in w_th_mild
    wt_text, wt_mk = cards.render_waiter_text("zh", vn_city_obj, vn_dish, qty=2, mild=True)
    assert "Cho tôi 2 phần Phở bò, không cay, cảm ơn!" in wt_text
    assert "请把屏幕给服务员看" in wt_text and "不要辣" in wt_text
    wt_cbs = [b.callback_data for row in wt_mk.inline_keyboard for b in row]
    assert wt_cbs == ["ord:11:hanoi:pho_bo_hanoi", "ord:21:hanoi:pho_bo_hanoi", "ord:20:hanoi:pho_bo_hanoi"]

    # Фолбэк на обычный HTML-текст + сетка
    text, markup = cards.render_text_fallback(view)
    assert "───" in text
    assert len(markup.inline_keyboard) >= 5
    assert any(b.style == "primary" for row in markup.inline_keyboard for b in row)


def test_paid_widget_and_rich_fallback():
    for lang in ("ru", "en", "zh"):
        view = rv.build_view(
            lang=lang,
            tier="paid",
            places=PAID_PLACES,
            user_lat=LAT,
            user_lon=LON,
            ref_link="https://t.me/NearbyNinjaBot?start=ref_1",
            kind="all",
            radius=500,
            footer=["📍 Powered by Foursquare"],
        )
        assert view["storable"] is False, "FSQ view must never be stored in Redis"

        bundle = cards.render_paid_widget(view)
        zlen = cards.widget_size(bundle.html)
        assert zlen <= cards.WIDGET_COMPRESSED_LIMIT, f"{lang}: compressed {zlen} > 4096"
        assert len(bundle.html.encode()) <= 32768
        assert len(bundle.public_data.encode()) <= cards.WIDGET_DATA_LIMIT
        assert len(bundle.chat_data.encode()) <= cards.WIDGET_DATA_LIMIT
        assert len(bundle.caption) <= cards.CAPTION_LIMIT
        pub = json.loads(bundle.public_data)
        assert len(pub["p"]) == 3 and pub["p"][0]["r"] == 8.9 and pub["p"][0]["$"] == 2
        assert bundle.markup.inline_keyboard[0][0].style == "primary"

        # Rich-фолбэк для платной выдачи (группы / ошибка виджета)
        rich_paid = cards.render_paid_rich_card(view)
        assert "<tg-slideshow>" in rich_paid
        assert "<table bordered striped compact>" in rich_paid
        assert 'style="success"' in rich_paid and 'style="danger"' in rich_paid
        # Без фото-фолбэк
        rich_no_photo = cards.render_paid_rich_card(view, with_photos=False)
        assert "<tg-slideshow>" not in rich_no_photo and "<img " not in rich_no_photo


def test_inline_rich():
    rm = cards.render_inline_rich(
        PAID_PLACES[0],
        "ru",
        LAT,
        LON,
        "https://t.me/NearbyNinjaBot?start=ref_1",
        "NearbyNinjaBot",
        "📍 Powered by Foursquare",
    )
    assert isinstance(rm, InputRichMessage)
    assert rm.html and 'style="primary"' in rm.html
    assert "8.9" in rm.html and "NearbyNinjaBot" in rm.html


async def test_microstates_and_widget_queries():
    r = fakeredis.FakeRedis(decode_responses=True)

    # 1. Layouts (+ legacy cards → classic)
    await cards.set_layout(r, "cards")
    assert await cards.get_layout(r) == "classic"
    for mode in cards.LAYOUTS:
        await cards.set_layout(r, mode)
        assert await cards.get_layout(r) == mode

    # 2. Privacy: FSQ view не сохраняется; OSM/Geoapify сохраняется
    fsq_view = rv.build_view(
        lang="ru",
        tier="paid",
        places=PAID_PLACES,
        user_lat=LAT,
        user_lon=LON,
        ref_link="",
        kind="all",
        radius=200,
    )
    assert await rv.save_view(r, 100, 1, fsq_view) is False
    assert await rv.load_view(r, 100, 1) is None

    free_view = rv.build_view(
        lang="ru",
        tier="free",
        places=FREE_PLACES,
        user_lat=LAT,
        user_lon=LON,
        ref_link="",
        kind="all",
        radius=200,
    )
    assert await rv.save_view(r, 100, 2, free_view) is True

    # 3. Rich microstate: vote 👍 updates in-place with ✓ 👍
    bot = SimpleNamespace(
        edit_message_text=AsyncMock(),
        edit_message_widget_data=AsyncMock(),
        edit_message_reply_markup=AsyncMock(),
    )
    msg = SimpleNamespace(chat=SimpleNamespace(id=100), message_id=2, rich_message=object(), reply_markup=None)
    # _rich_view проверяет isinstance(msg, Message); подменим локально для юнит-теста без pydantic Message
    orig_rich_view = ch._rich_view

    async def fake_rich_view(cb, redis_conn):
        v = await rv.load_view(redis_conn, cb.message.chat.id, cb.message.message_id)
        return (cb.message, v) if v else None

    ch._rich_view = fake_rich_view
    try:
        cb = SimpleNamespace(
            data="vu:gp:place1", from_user=SimpleNamespace(id=42), message=msg, answer=AsyncMock(), bot=bot
        )
        await ch.vote(cb, "ru", r, bot=bot)
        assert bot.edit_message_text.await_count == 1
        edited_rm = bot.edit_message_text.await_args.kwargs["rich_message"]
        assert "✓ 👍 1" in edited_rm.html

        # 4. Closed confirm (cx:) → confirm buttons → cancel (cn:) → back → confirm (cl:) → grey line
        cb_ask = SimpleNamespace(
            data="cx:osm:n12345", from_user=SimpleNamespace(id=42), message=msg, answer=AsyncMock(), bot=bot
        )
        await ch.closed_ask(cb_ask, "ru", r, bot=bot)
        assert "Точно закрыто? Да" in bot.edit_message_text.await_args.kwargs["rich_message"].html

        cb_cn = SimpleNamespace(
            data="cn:osm:n12345", from_user=SimpleNamespace(id=42), message=msg, answer=AsyncMock(), bot=bot
        )
        await ch.closed_cancel(cb_cn, r, bot=bot)
        assert "Точно закрыто? Да" not in bot.edit_message_text.await_args.kwargs["rich_message"].html

        cb_cl = SimpleNamespace(
            data="cl:osm:n12345", from_user=SimpleNamespace(id=42), message=msg, answer=AsyncMock(), bot=bot
        )
        await ch.closed_report(cb_cl, "ru", r, bot=bot)
        assert "<s>3. Bún Cá Sứa 87</s>" in bot.edit_message_text.await_args.kwargs["rich_message"].html
    finally:
        ch._rich_view = orig_rich_view

    # 5. Widget query: vote v:0:u & tab sync t:1:...
    await rv.save_widget(r, 100, 99, [p["place_id"] for p in PAID_PLACES], "ru")
    acc.ref_link = AsyncMock(return_value="https://t.me/NearbyNinjaBot?start=ref_7")
    wq = SimpleNamespace(
        data="v:0:u",
        from_user=SimpleNamespace(id=7),
        chat=SimpleNamespace(id=100),
        message_id=99,
        answer=AsyncMock(),
    )
    await ch.widget_query(wq, bot, "ru", r)
    wq.answer.assert_awaited_once()
    ans_data = json.loads(wq.answer.await_args.kwargs["data"])
    assert ans_data["v"][0] == [1, 0, 1, 0]
    bot.edit_message_widget_data.assert_awaited_once()

    wq_tab = SimpleNamespace(
        data="t:1:12.238,109.1977:Rainforest Coffee",
        from_user=SimpleNamespace(id=7),
        chat=SimpleNamespace(id=100),
        message_id=99,
        answer=AsyncMock(),
    )
    await ch.widget_query(wq_tab, bot, "ru", r)
    wq_tab.answer.assert_awaited_once()
    bot.edit_message_reply_markup.assert_awaited_once()
    mk = bot.edit_message_reply_markup.await_args.kwargs["reply_markup"]
    assert "12.238,109.1977" in mk.inline_keyboard[0][0].url

    # 6. Check community votes actually persisted
    votes_snap = await rv.votes_snapshot(r, 7, [p["place_id"] for p in PAID_PLACES])
    assert votes_snap[0] == [1, 0, 1, 0]
    assert await community.record_vote(r, 7, "fsq_aaa111", "up")


async def test_sprint1_free_stack():
    from bot.config import settings
    from bot.utils import foursquare_api as fsq
    from bot.utils import overpass_api as op
    from bot.utils.analytics import Analytics

    # 1. FSQ_PREMIUM_ENABLED=False → 0 платных уровней, но бесплатный base работает
    old_prem = settings.FSQ_PREMIUM_ENABLED
    try:
        settings.FSQ_PREMIUM_ENABLED = False
        assert fsq.ratings_available() is False
        assert fsq._first_tier(True) == "base"
    finally:
        settings.FSQ_PREMIUM_ENABLED = old_prem

    # 2. Overpass _normalize сохраняет opening_hours и не отбрасывает места без часов
    with_h = op._normalize(
        {
            "type": "node",
            "id": 1,
            "lat": LAT,
            "lon": LON,
            "tags": {"name": "A", "amenity": "cafe", "opening_hours": "07:00-22:00"},
        }
    )
    no_h = op._normalize({"type": "node", "id": 2, "lat": LAT, "lon": LON, "tags": {"name": "B", "amenity": "cafe"}})
    assert with_h is not None and with_h["opening_hours"] == "07:00-22:00"
    assert no_h is not None and no_h["opening_hours"] is None

    # 3. Карточка показывает 🕒 только при наличии opening_hours (без заглушек)
    v = rv.build_view(
        lang="ru",
        tier="free",
        places=[with_h, no_h],
        user_lat=LAT,
        user_lon=LON,
        ref_link="",
        kind="all",
        radius=200,
    )
    h = cards.render_free_rich_card(v)
    assert "🕒 07:00-22:00" in h and "неизвестны" not in h

    # 4. Аналитика считает p95 задержки
    r = fakeredis.FakeRedis(decode_responses=True)
    an = Analytics(r)
    for ms in (80, 120, 150, 210, 290, 450):
        await an.track_search_quality(
            n_results=3,
            rating_available=False,
            relaxed=False,
            from_cache=False,
            fsq_ok=True,
            used_osm=True,
            latency_ms=ms,
            rated=False,
        )
    p95 = await an.get_latency_p95()
    assert p95 == 450, p95


def test_ux_invariants():
    import re
    from datetime import datetime

    from bot.keyboards import inline_keyboards as kb
    from bot.keyboards.inline_keyboards import RADII
    from bot.services import specialties
    from bot.services.translator import get_string
    from bot.utils import places_service
    from bot.utils.textfmt import _DANGLING_WORDS, clean, truncate

    # 1. Word-boundary, bracket-safe & dangling-word-free truncation
    def _assert_clean_trunc(raw: str, cut: str, limit: int) -> None:
        if not cut.endswith("…"):
            assert cut == raw, (raw, cut)
            return
        body = cut[:-1]
        assert body and len(cut) <= limit, (raw, cut, limit)
        assert body.count("(") <= body.count(")"), f"unclosed '(' in {cut!r} (from {raw!r})"
        assert body.count("[") <= body.count("]"), f"unclosed '[' in {cut!r} (from {raw!r})"
        assert body[-1] not in " ,;:—–-([{«„“", f"dangling tail in {cut!r} (from {raw!r})"
        if " " in body and len(body) < len(raw) and raw[len(body)] != " ":
            # Verify we did not cut mid-word (allow single-token strings without spaces)
            assert raw[len(body)] in ' ,.;:!?)]}»"—–-', f"mid-word cut: {cut!r} vs {raw!r}"
        if " " in body:
            last_word = body.rsplit(" ", 1)[1].casefold()
            assert last_word not in _DANGLING_WORDS, f"dangling word {last_word!r} in {cut!r} (from {raw!r})"

    samples = [
        "Пряный суп из Хюэ: рисовая лапша, говядина и свиная рулька в бульоне с лемонграссом, процеженной пастой mắm ruốc и маслом аннато; часто добавляют крабовые котлетки chả cua.",
        "Хюэская классика (исторически с островка Cồn Hến): остывший рис с мелкими пресноводными моллюсками, шкварками, хрустящей лапшой и арахисом.",
        "Нежные паровые рисовые лепёшки в маленьких керамических чашечках (bánh bèo chén). Сверху — сушёная креветка tôm chấy, шкварки и зелёный лук.",
        "Прозрачные упругие пельмени из тапиоки с маленькой креветкой и свининой. Хюэская классика — на пару в банановом листе (bánh bột lọc gói).",
        "Историческая родина блюда (наследие тямов): плотные хрустящие рисовые лепёшки из глиняных форм — без топпинга или с яйцом и морепродуктами.",
    ]
    for s in samples:
        _assert_clean_trunc(s, truncate(s, 120), 120)

    data = specialties.load()
    for cid, city in data["cities"].items():
        lat, lon = city["center"]["lat"], city["center"]["lon"]
        for lang in ("ru", "en"):
            block = cards.dishes_block(lang, lat, lon, show_unverified=True)
            assert block is not None, f"{cid} missing dishes_block"
            assert len(block["items"]) <= 3, f"{cid}/{lang}: too many inline dishes ({len(block['items'])})"
            for it in block["items"]:
                desc = it.get("desc") or ""
                if desc.endswith("…"):
                    body = desc[:-1]
                    assert body.count("(") <= body.count(")"), f"{cid}/{lang}: {desc!r}"
                    assert body.count("[") <= body.count("]"), f"{cid}/{lang}: {desc!r}"
                    assert body[-1] not in " ,;:—–-([{«„“", f"{cid}/{lang}: {desc!r}"
                    if " " in body:
                        last_word = body.rsplit(" ", 1)[1].casefold()
                        assert last_word not in _DANGLING_WORDS, f"{cid}/{lang}: dangling {last_word!r} in {desc!r}"

    # Check exact truncation invariant against raw cleaned descriptions for every dish
    for _cid, city in data["cities"].items():
        for d in city["specialties"]:
            for lang, field in (("ru", "short_desc"), ("en", "short_desc_en")):
                raw = clean(d[field] if lang == "ru" else d.get(field) or d["short_desc"])
                _assert_clean_trunc(raw, truncate(raw, 120), 120)

    # 2. Uniform directional arrows (all 8 compass points use emoji presentation U+FE0F)
    for bearing in range(0, 360, 45):
        arr = rv.arrow(bearing)
        assert arr.endswith("\ufe0f"), f"non-emoji arrow {arr!r} at bearing {bearing}"
        assert arr not in ("↑", "→", "↓", "←"), f"bare text arrow {arr!r}"

    # 3. No raw OSM English categories or day tokens in ru / zh cards
    osm_places = [
        {
            "place_id": "osm:n1",
            "name": "Test Bar",
            "primary_type": "Bar",
            "vicinity": "1 Test St",
            "lat": LAT + 0.0005,
            "lon": LON,
            "opening_hours": "We-Su 18:00-23:00",
            "source": "osm",
        },
        {
            "place_id": "osm:n2",
            "name": "Test Rest",
            "primary_type": "Restaurant",
            "vicinity": "2 Test St",
            "lat": LAT + 0.0008,
            "lon": LON,
            "opening_hours": "Mo-Sa 09:00-22:00; Su off",
            "source": "osm",
        },
        {
            "place_id": "osm:n3",
            "name": "Test Cafe",
            "primary_type": "Café",
            "vicinity": "3 Test St",
            "lat": LAT + 0.0010,
            "lon": LON,
            "source": "osm",
        },
    ]
    v_ru = rv.build_view(
        lang="ru",
        tier="free",
        places=osm_places,
        user_lat=LAT,
        user_lon=LON,
        ref_link="",
        kind="all",
        radius=200,
    )
    h_ru = cards.render_free_rich_card(v_ru)
    assert "<p></p>" not in h_ru, h_ru
    assert get_string("rich_sub_free", lang="ru") not in h_ru, h_ru
    assert "Бар ·" in h_ru and "Ресторан ·" in h_ru and "Кафе ·" in h_ru, h_ru
    assert "Bar ·" not in h_ru and "Restaurant ·" not in h_ru and "Café ·" not in h_ru, h_ru
    assert "Ср-Вс" in h_ru and "Пн-Сб" in h_ru and "выходной" in h_ru, h_ru
    assert "We-Su" not in h_ru and "Mo-Sa" not in h_ru and "Su off" not in h_ru, h_ru
    assert ">📤<" not in h_ru, h_ru
    # Every place button row has at most 4 buttons
    place_rows = re.findall(r"<tg-button-row>(.*?)</tg-button-row>", cards._places_html(v_ru))
    assert len(place_rows) == len(osm_places), place_rows
    for row_html in place_rows:
        n_btns = row_html.count("<tg-button ")
        assert n_btns <= 4, f"too many buttons ({n_btns}) in row: {row_html}"

    # Text fallback omits redundant free subtitle too
    fb_txt, _fb_mk = cards.render_text_fallback(v_ru)
    assert get_string("rich_sub_free", lang="ru") not in fb_txt

    v_zh = rv.build_view(
        lang="zh",
        tier="free",
        places=osm_places,
        user_lat=LAT,
        user_lon=LON,
        ref_link="",
        kind="all",
        radius=200,
    )
    h_zh = cards.render_free_rich_card(v_zh)
    assert "酒吧 ·" in h_zh and "餐厅 ·" in h_zh and "咖啡馆 ·" in h_zh, h_zh
    assert "周三-周日" in h_zh and "We-Su" not in h_zh, h_zh

    assert cards.placeholder_name("Кафе") == "cafe"
    assert cards.placeholder_name("Мороженое") == "cafe"
    assert cards.placeholder_name("Бар") == "bar"
    assert cards.placeholder_name("咖啡馆") == "cafe"
    assert cards.placeholder_name("酒吧") == "bar"

    # 4. Radius parity: every EXPAND_STEPS value is represented in RADII and highlighted
    assert set(places_service.EXPAND_STEPS) <= set(RADII), (places_service.EXPAND_STEPS, RADII)
    for r_step in places_service.EXPAND_STEPS:
        vr = rv.build_view(
            lang="ru",
            tier="free",
            places=osm_places,
            user_lat=LAT,
            user_lon=LON,
            ref_link="",
            kind="all",
            radius=r_step,
        )
        hr = cards.render_free_rich_card(vr)
        assert f'type="disabled">✓ {r_step} м</tg-button>' in hr, f"radius {r_step} not active"

    # 5. Closed places by opening_hours are demoted below open/unknown places
    now_fri = datetime(2026, 12, 25, 14, 40)
    timed_places = [
        {
            "place_id": "test_closed",
            "name": "Closed Bar",
            "primary_type": "Bar",
            "lat": LAT + 0.00045,  # ~50m
            "lon": LON,
            "opening_hours": "We-Su 18:00-23:00",
        },
        {
            "place_id": "test_open",
            "name": "Open Rest",
            "primary_type": "Restaurant",
            "lat": LAT + 0.0015,  # ~167m
            "lon": LON,
            "opening_hours": "07:00-22:00",
        },
        {
            "place_id": "test_unknown",
            "name": "Unknown Cafe",
            "primary_type": "Café",
            "lat": LAT + 0.0018,  # ~200m
            "lon": LON,
        },
    ]
    sel = places_service.select_places(timed_places, LAT, LON, 500, 0.0, now=now_fri)
    assert [p["place_id"] for p in sel.places] == ["test_open", "test_unknown", "test_closed"], sel.places
    # When all places are closed, they are still returned (never empty)
    only_closed = [timed_places[0]]
    sel_closed = places_service.select_places(only_closed, LAT, LON, 500, 0.0, now=now_fri)
    assert [p["place_id"] for p in sel_closed.places] == ["test_closed"], sel_closed.places

    # 6. Header conciseness & <details> button clarity
    dishes = cards.dishes_block("ru", LAT, LON, show_unverified=True)
    assert dishes is not None and len(dishes["items"]) <= 3
    v_full = rv.build_view(
        lang="ru",
        tier="free",
        places=osm_places,
        user_lat=LAT,
        user_lon=LON,
        ref_link="",
        kind="all",
        radius=200,
        dishes=dishes,
    )
    h_full = cards.render_free_rich_card(v_full)
    assert get_string("no_rating_note", lang="ru") not in h_full
    m = re.search(r"<details><summary>(.*?)</summary>(.*?)</details>", h_full)
    assert m is not None, h_full
    summary_text, details_body = m.group(1), m.group(2)
    more_btn = get_string("rich_try_here_more", lang="ru")
    assert more_btn in details_body and more_btn != summary_text, (summary_text, details_body)
    assert get_string("try_here_btn", lang="ru") not in details_body

    # 7. Compact kind buttons in params keyboard (single emoji prefix, short labels)
    for lang, max_len in (("ru", 10), ("en", 10), ("zh", 6)):
        for kind in kb.KINDS:
            mk = kb.get_params_keyboard(lambda k, _lang=lang: get_string(k, lang=_lang), 100, 0.0, kind=kind)
            kind_row = mk.inline_keyboard[1]
            for btn in kind_row:
                parts = btn.text.split(" ")
                assert len(parts) == 2, f"{lang}/{kind}: unexpected kind button {btn.text!r}"
                assert len(btn.text) <= max_len, f"{lang}/{kind}: too wide {btn.text!r}"
                assert not btn.text.startswith(("✅ 🍽", "✅ ☕", "✅ 🍝", "✅ 🍸")), btn.text

    # 8. Rating filter row & summary hidden when ratings are disabled (free stack)
    from bot.config import settings
    from bot.handlers import user_handlers as uh

    def _ru(k: str) -> str:
        return get_string(k, lang="ru")

    mk_hidden = kb.get_params_keyboard(_ru, 100, 4.5, rating_locked=True, show_rating=False)
    assert len(mk_hidden.inline_keyboard) == 4
    cbs_hidden = [b.callback_data or "" for row in mk_hidden.inline_keyboard for b in row]
    assert not any(c.startswith("minrating_") or c == "unlock" for c in cbs_hidden), cbs_hidden

    mk_shown = kb.get_params_keyboard(_ru, 100, 4.5, rating_locked=False, show_rating=True)
    assert len(mk_shown.inline_keyboard) == 5
    assert any(b.callback_data == "minrating_4.5" for b in mk_shown.inline_keyboard[2])
    mk_locked = kb.get_params_keyboard(_ru, 100, 4.5, rating_locked=True, show_rating=True)
    assert len(mk_locked.inline_keyboard) == 5
    assert [b.callback_data for b in mk_locked.inline_keyboard[2]] == ["unlock"]

    old_prem, old_key = settings.FSQ_PREMIUM_ENABLED, settings.FSQ_API_KEY
    sample_data = {"radius": 100, "min_rating": 4.5, "kind": "all", "rating_locked": False}
    try:
        settings.FSQ_PREMIUM_ENABLED = False
        settings.FSQ_API_KEY = "test-key"
        txt_off = uh._params_text("ru", 100, 4.5, None, False, "all", show_rating=uh._ratings_on())
        mk_off = uh._params_markup("ru", sample_data)
        assert "⭐️" not in txt_off, txt_off
        assert len(mk_off.inline_keyboard) == 4
        assert not any(
            (b.callback_data or "").startswith("minrating_") or b.callback_data == "unlock"
            for row in mk_off.inline_keyboard
            for b in row
        )

        settings.FSQ_PREMIUM_ENABLED = True
        txt_on = uh._params_text("ru", 100, 4.5, None, False, "all", show_rating=uh._ratings_on())
        mk_on = uh._params_markup("ru", sample_data)
        assert "⭐️ 4.5+" in txt_on, txt_on
        assert len(mk_on.inline_keyboard) == 5
        assert any(b.callback_data == "minrating_4.5" for b in mk_on.inline_keyboard[2])
        mk_on_locked = uh._params_markup("ru", {**sample_data, "rating_locked": True})
        assert [b.callback_data for b in mk_on_locked.inline_keyboard[2]] == ["unlock"]
    finally:
        settings.FSQ_PREMIUM_ENABLED = old_prem
        settings.FSQ_API_KEY = old_key


def main():
    test_free_rich_card()
    test_paid_widget_and_rich_fallback()
    test_inline_rich()
    test_ux_invariants()
    asyncio.run(test_microstates_and_widget_queries())
    asyncio.run(test_sprint1_free_stack())
    print("test_cards_ui: ALL PASSED")


if __name__ == "__main__":
    main()
