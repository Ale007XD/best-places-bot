# scripts/test_community.py
"""
Тесты Спринта 4: народные рейтинги (%), бейдж «⚠️ Похоже, закрыто», понижение в выдаче
до порога скрытия, rate limit жалоб, атрибуция OSM и переживание flush кэша.

Запуск:
  BOT_TOKEN=1:x ADMIN_ID=1 python -m scripts.test_community
"""

import asyncio

import fakeredis.aioredis as fakeredis

from bot.config import settings
from bot.services import cards, community, cpa, offers
from bot.services import results_view as rv
from bot.utils import attribution, places_service

LAT, LON = 12.2388, 109.1967


async def test_community_rating_likely_closed_and_flush():
    r = fakeredis.FakeRedis(decode_responses=True)

    # 1. Один голос на пользователя + смена мнения + расчёт %
    v1 = await community.record_vote(r, 101, "osm:n/1", "up")
    assert v1.up == 1 and v1.down == 0 and v1.changed and v1.first_vote
    # Повторный такой же голос ничего не меняет
    v1_dup = await community.record_vote(r, 101, "osm:n/1", "up")
    assert v1_dup.up == 1 and not v1_dup.changed and not v1_dup.first_vote
    # Ещё 2 голоса: 2 👍 + 1 👎 → 67% (3)
    await community.record_vote(r, 102, "osm:n/1", "up")
    await community.record_vote(r, 103, "osm:n/1", "down")
    assert community.community_pct(2, 1) == 67

    # 2. Одна жалоба «закрыто» (< порога 2): НЕ скрыто, но likely_closed=True + понижение в выдаче
    c1 = await community.report_closed(r, 201, "osm:n/2")
    assert c1.total == 1 and not c1.hidden and c1.first
    assert "osm:n/2" not in await community.closed_ids(r, ["osm:n/1", "osm:n/2"])

    raw = [
        {"place_id": "osm:n/2", "name": "Likely Closed Cafe", "lat": LAT + 0.0001, "lon": LON, "primary_type": "Cafe"},
        {"place_id": "osm:n/1", "name": "Open Popular Cafe", "lat": LAT + 0.0005, "lon": LON, "primary_type": "Cafe"},
    ]
    enriched = await community.attach_votes(r, raw)
    by_id = {p["place_id"]: p for p in enriched}
    assert by_id["osm:n/1"]["community_pct"] == 67
    assert by_id["osm:n/1"].get("likely_closed") is None
    assert by_id["osm:n/2"]["likely_closed"] is True and by_id["osm:n/2"]["closed_reports"] == 1

    # Понижение в выдаче: Open Popular Cafe идёт ВЫШЕ более близкого Likely Closed Cafe
    sel = places_service.select_places(enriched, LAT, LON, radius=500, min_rating=0.0)
    assert [p["place_id"] for p in sel.places] == ["osm:n/1", "osm:n/2"]

    # Карточки Rich + classic + compact показывают 🥷 67% (3), ⚠️ Похоже, закрыто и атрибуцию OSM
    footer = [attribution.attribution("overpass")]
    view = rv.build_view(
        lang="ru",
        tier="free",
        places=sel.places,
        user_lat=LAT,
        user_lon=LON,
        ref_link="",
        kind="all",
        radius=500,
        footer=footer,
    )
    rich_html = cards.render_free_rich_card(view)
    assert "🥷 67% (3)" in rich_html, rich_html
    assert "⚠️ Похоже, закрыто" in rich_html, rich_html
    assert "© OpenStreetMap contributors" in rich_html, rich_html

    cap_open = cards.build_caption("ru", 1, by_id["osm:n/1"], LAT, LON)
    cap_closed = cards.build_caption("ru", 2, by_id["osm:n/2"], LAT, LON)
    assert "🥷 67% (3)" in cap_open
    assert "⚠️ Похоже, закрыто" in cap_closed

    # 3. Вторая независимая жалоба достигает порога → место скрывается
    c2 = await community.report_closed(r, 202, "osm:n/2")
    assert c2.total == 2 and c2.hidden
    assert "osm:n/2" in await community.closed_ids(r, ["osm:n/1", "osm:n/2"])

    # 4. Rate limit жалоб на пользователя (CLOSED_DAILY_LIMIT)
    old_lim = settings.CLOSED_DAILY_LIMIT
    try:
        settings.CLOSED_DAILY_LIMIT = 2
        assert not (await community.report_closed(r, 303, "osm:n/10")).limited
        assert not (await community.report_closed(r, 303, "osm:n/11")).limited
        res_lim = await community.report_closed(r, 303, "osm:n/12")
        assert res_lim.limited and res_lim.total == 0
    finally:
        settings.CLOSED_DAILY_LIMIT = old_lim

    # 5. Безопасный flush кэша: places:v5 / region:v1 / geo:v2 / ui:r очищены,
    # а голоса, жалобы, офферы и CPA-счётчики полностью переживают flush!
    await r.set("places:v5:abc", "cached")
    await r.set("region:v1:xyz", "Nha Trang")
    await r.set("geo:v2:q1", "[]")
    await r.set("ui:r:1:2", "{}")
    await offers.track_view(r, "nt-test-01")
    await cpa.track_view(r, "nha_trang")

    dry = await community.flush_search_cache(r, apply=False)
    assert dry == {"places:v5:*": 1, "region:v1:*": 1, "geo:v2:*": 1, "ui:r:*": 1}
    assert await r.get("places:v5:abc") == "cached"

    done = await community.flush_search_cache(r, apply=True)
    assert done == {"places:v5:*": 1, "region:v1:*": 1, "geo:v2:*": 1, "ui:r:*": 1}
    assert await r.get("places:v5:abc") is None
    assert await r.get("region:v1:xyz") is None
    assert await r.get("geo:v2:q1") is None
    assert await r.get("ui:r:1:2") is None

    # Голоса, жалобы, офферы и CPA пережили flush
    assert await r.hgetall("place:votes:osm:n/1") == {"up": "2", "down": "1"}
    assert "osm:n/2" in await community.closed_ids(r, ["osm:n/2"])
    assert (await offers.get_stats(r, ["nt-test-01"]))["nt-test-01"]["views"] == 1
    assert (await cpa.get_stats(r))["nha_trang"]["views"] == 1


def test_opening_hours_parser():
    from datetime import datetime

    from bot.utils import hours

    # Понедельник 10:30
    mon_day = datetime(2026, 12, 14, 10, 30)
    # Понедельник 23:30
    mon_late = datetime(2026, 12, 14, 23, 30)
    # Воскресенье 12:00
    sun_noon = datetime(2026, 12, 20, 12, 0)
    # Вторник 01:00 (для ночного интервала понедельника 18:00-02:00)
    tue_night = datetime(2026, 12, 15, 1, 0)

    assert hours.parse_opening_hours("24/7", mon_late).state == "open"
    assert hours.parse_opening_hours("07:00-22:00", mon_day).state == "open"
    assert hours.parse_opening_hours("07:00-22:00", mon_late).state == "closed"
    assert hours.parse_opening_hours("Mo-Sa 09:00-22:00; Su off", sun_noon).state == "closed"
    assert hours.parse_opening_hours("Mo-Su 18:00-02:00", tue_night).state == "open"
    assert hours.parse_opening_hours("sunrise-sunset", mon_day).state == "unknown"
    assert hours.parse_opening_hours(None, mon_day).state == "unknown"

    assert hours.format_hours("07:00-22:00", "ru", mon_day) == "07:00-22:00 (открыто)"
    assert hours.format_hours("07:00-22:00", "ru", mon_late) == "07:00-22:00 (закрыто)"
    assert hours.format_hours("07:00-22:00", "en", mon_day) == "07:00-22:00 (open)"
    assert hours.format_hours("We-Su 18:00-23:00", "ru", mon_day) == "Ср-Вс 18:00-23:00 (закрыто)"
    assert (
        hours.format_hours("Mo-Sa 09:00-22:00; Su off", "ru", sun_noon)
        == "Пн-Сб 09:00-22:00; Вс выходной (закрыто)"
    )
    assert hours.format_hours("We-Su 18:00-23:00", "zh", mon_day) == "周三-周日 18:00-23:00 (已打烊)"
    assert hours.format_hours("sunrise-sunset", "ru", mon_day) == "sunrise-sunset"
    assert hours.format_hours("", "ru", mon_day) == ""

    # Часовой пояс города: _local_now уважает tz_offset и specialties.tz_offset_for_point
    from bot.services import specialties

    assert specialties.tz_offset_for_point(LAT, LON) == 7.0
    assert specialties.tz_offset_for_point(0.0, 0.0) is None
    t_utc0 = hours._local_now(0)
    t_utc8 = hours._local_now(8)
    assert t_utc0.utcoffset().total_seconds() == 0
    assert t_utc8.utcoffset().total_seconds() == 8 * 3600


async def test_concurrent_vote_and_closed_atomicity():
    r = fakeredis.FakeRedis(decode_responses=True)
    # 5 одновременных нажатий 👍 от одного пользователя должны дать ровно up=1
    await asyncio.gather(*(community.record_vote(r, 901, "osm:n/race", "up") for _ in range(5)))
    assert await r.hgetall("place:votes:osm:n/race") == {"up": "1"}
    # 5 одновременных жалоб «закрыто» от одного пользователя дают ровно total=1
    results = await asyncio.gather(*(community.report_closed(r, 901, "osm:n/race") for _ in range(5)))
    assert all(res.total == 1 for res in results)


async def test_watch_retry_exhaustion_no_phantom_reward():
    """Если все 5 WATCH-попыток словили WatchError, награда и успех НЕ засчитываются."""
    from redis.exceptions import WatchError

    r = fakeredis.FakeRedis(decode_responses=True)

    class AlwaysConflictPipe:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def watch(self, *_keys):
            return None

        async def unwatch(self):
            return None

        async def hget(self, *_args):
            return None

        async def hvals(self, *_args):
            return []

        async def get(self, *_args):
            return None

        def multi(self):
            return None

        def hset(self, *_args):
            return None

        def hincrby(self, *_args):
            return None

        def expire(self, *_args):
            return None

        def incr(self, *_args):
            return None

        async def execute(self):
            raise WatchError("conflict")

    orig_pipeline = r.pipeline
    r.pipeline = lambda *a, **kw: AlwaysConflictPipe()
    try:
        v = await community.record_vote(r, 777, "osm:n/conflict", "up")
        assert not v.changed and not v.first_vote and not v.rewarded, v

        c = await community.report_closed(r, 777, "osm:n/conflict")
        assert not c.first and not c.rewarded and not c.hidden, c
    finally:
        r.pipeline = orig_pipeline


def test_low_rating_ranks_below_unrated():
    """Низкий/отрицательный рейтинг (народный ≤ 2.5 и провайдерский < 2.5) не всплывает выше unrated."""
    def _pl(pid: str, dlat: float, rating: float | None = None, src: str | None = None) -> dict:
        p = {
            "place_id": pid,
            "name": pid,
            "lat": LAT + dlat,
            "lon": LON,
            "primary_type": "Café",
        }
        if rating is not None:
            p["rating"] = rating
        if src is not None:
            p["rating_src"] = src
        return p

    # 1. Народные оценки: 1👍0👎 (3.33) выше unrated; 1👍1👎 (2.50) и 0👍1👎 (1.67) ниже unrated
    c_up = community.community_rating(1, 0)
    c_tie = community.community_rating(1, 1)
    c_down = community.community_rating(0, 1)
    assert c_up > 2.5 and c_tie == 2.5 and c_down < 2.5, (c_up, c_tie, c_down)

    items = [
        _pl("test_osm:down", 0.0001, c_down, "community"),
        _pl("test_osm:tie", 0.0002, c_tie, "community"),
        _pl("test_osm:u1", 0.0005),
        _pl("test_osm:u2", 0.0006),
        _pl("test_osm:u3", 0.0007),
        _pl("test_osm:up", 0.0008, c_up, "community"),
    ]
    for min_r in (0.0, 4.0):
        sel = places_service.select_places(items, LAT, LON, radius=500, min_rating=min_r)
        ids = [p["place_id"] for p in sel.places]
        expected_tail = ["test_osm:tie", "test_osm:down"]
        if min_r == 0.0:
            assert ids == ["test_osm:up", "test_osm:u1", "test_osm:u2", "test_osm:u3", *expected_tail], ids
        else:
            # TOP_N=3: 1👍0👎 + два ближайших unrated (без low_rated в топе)
            assert ids == ["test_osm:up", "test_osm:u1", "test_osm:u2"], ids
            assert sel.relaxed is True

    # 2. Провайдерский низкий рейтинг (< 2.5) ниже unrated; хороший (3.5) — выше unrated
    prov_items = [
        _pl("test_fsq:low", 0.0001, 1.8),
        _pl("test_fsq:u1", 0.0004),
        _pl("test_fsq:u2", 0.0005),
        _pl("test_fsq:mid", 0.0008, 3.5),
    ]
    for min_r in (0.0, 4.0):
        sel = places_service.select_places(prov_items, LAT, LON, radius=500, min_rating=min_r)
        ids = [p["place_id"] for p in sel.places]
        if min_r == 0.0:
            assert ids == ["test_fsq:mid", "test_fsq:u1", "test_fsq:u2", "test_fsq:low"], ids
        else:
            assert ids == ["test_fsq:mid", "test_fsq:u1", "test_fsq:u2"], ids

    # 3. Если unrated меньше TOP_N, low_rated добирает оставшиеся слоты в самом конце
    sparse = [
        _pl("test_osm:down", 0.0001, c_down, "community"),
        _pl("test_osm:u1", 0.0004),
    ]
    sel = places_service.select_places(sparse, LAT, LON, radius=500, min_rating=4.0)
    assert [p["place_id"] for p in sel.places] == ["test_osm:u1", "test_osm:down"], sel.places
    assert sel.relaxed is True


def main():
    test_opening_hours_parser()
    test_low_rating_ranks_below_unrated()
    asyncio.run(test_community_rating_likely_closed_and_flush())
    asyncio.run(test_concurrent_vote_and_closed_atomicity())
    asyncio.run(test_watch_retry_exhaustion_no_phantom_reward())
    print("community ok")


if __name__ == "__main__":
    main()
