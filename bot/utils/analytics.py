# bot/utils/analytics.py
from datetime import UTC, datetime
from typing import Any

import redis.asyncio as redis

STATS_TTL = 90 * 24 * 3600  # ключи статистики живут 90 дней


class Analytics:
    def __init__(self, redis_conn: redis.Redis):
        # redis-py типизирует async-методы как «Awaitable | значение», и mypy 2.x ругается на await:
        self.r: Any = redis_conn

    async def _incr(self, key: str):
        await self.r.incr(key)
        await self.r.expire(key, STATS_TTL)

    def _get_today_str(self) -> str:
        """Returns today's date (UTC) in format YYYY-MM-DD."""
        return datetime.now(tz=UTC).date().isoformat()

    async def track_user(self, user_id: int):
        """Tracks user_id in a daily sorted set."""
        key = f"stats:users:daily:{self._get_today_str()}"
        await self.r.sadd(key, user_id)
        await self.r.expire(key, STATS_TTL)

    async def track_search_request(self):
        """Tracks number of searches in a daily counter."""
        await self._incr(f"stats:searches:daily:{self._get_today_str()}")

    async def track_empty_result(self):
        """Tracks number of empty results in a daily counter."""
        await self._incr(f"stats:empty_results:daily:{self._get_today_str()}")

    async def track_share_button_click(self):
        """Tracks share button clicks in a daily counter."""
        await self._incr(f"stats:shares:daily:{self._get_today_str()}")

    async def track_feedback_request(self):
        """Tracks feedback requests in a daily counter."""
        await self._incr(f"stats:feedback:daily:{self._get_today_str()}")

    async def track_feature_use(self, feature: str, value):
        """Tracks feature usage in a daily hash."""
        key = f"stats:features:{feature}:{self._get_today_str()}"
        await self.r.hincrby(key, str(value), 1)
        await self.r.expire(key, STATS_TTL)

    async def track_purchase(self, product: str, stars: int):
        """Покупка за Stars: счётчик по товару + сумма Stars за день."""
        today = self._get_today_str()
        key = f"stats:features:purchase:{today}"
        await self.r.hincrby(key, product, 1)
        await self.r.expire(key, STATS_TTL)
        rkey = f"stats:stars:daily:{today}"
        await self.r.incrby(rkey, stars)
        await self.r.expire(rkey, STATS_TTL)

    async def track_search_quality(
        self,
        *,
        n_results: int,
        rating_available: bool,
        relaxed: bool,
        from_cache: bool,
        fsq_ok: bool,
        used_osm: bool,
        latency_ms: int,
        rated: bool = False,
    ):
        """Метрики качества: полнота выдачи, доля мест без рейтинга, причины фолбэка, задержка."""
        key = f"stats:quality:{self._get_today_str()}"
        async with self.r.pipeline(transaction=False) as pipe:
            pipe.hincrby(key, "searches", 1)
            pipe.hincrby(key, "latency_ms_sum", latency_ms)
            lat_key = f"stats:latency:{self._get_today_str()}"
            pipe.lpush(lat_key, int(latency_ms))
            pipe.ltrim(lat_key, 0, 199)
            pipe.expire(lat_key, STATS_TTL)
            if n_results >= 3:
                pipe.hincrby(key, "results3", 1)
            if not rating_available:
                pipe.hincrby(key, "no_rating", 1)
            if relaxed:
                pipe.hincrby(key, "relaxed", 1)
            if rated:
                pipe.hincrby(key, "rated", 1)
            if from_cache:
                pipe.hincrby(key, "cache_hits", 1)
            else:
                pipe.hincrby(key, "api_searches", 1)  # прокси стоимости: поиски с обращением к API
            if not fsq_ok:
                pipe.hincrby(key, "fsq_failed", 1)
            if used_osm:
                pipe.hincrby(key, "osm_used", 1)
            pipe.expire(key, STATS_TTL)
            await pipe.execute()

    async def get_latency_p95(self) -> int | None:
        """95-й перцентиль задержки поисков за сегодня (по последним 200 замерам), мс."""
        raw = await self.r.lrange(f"stats:latency:{self._get_today_str()}", 0, 199)
        if not raw:
            return None
        vals = sorted(int(x) for x in raw)
        return vals[min(int(len(vals) * 0.95), len(vals) - 1)]

    async def track_search_failure(self):
        key = f"stats:quality:{self._get_today_str()}"
        await self.r.hincrby(key, "unavailable", 1)
        await self.r.expire(key, STATS_TTL)

    async def get_quality_stats(self) -> dict[str, str]:
        return await self.r.hgetall(f"stats:quality:{self._get_today_str()}")

    async def get_today_stats(self) -> dict:
        """Gets today's statistics."""
        today = self._get_today_str()

        pipe = self.r.pipeline()
        pipe.scard(f"stats:users:daily:{today}")
        pipe.get(f"stats:searches:daily:{today}")
        pipe.get(f"stats:empty_results:daily:{today}")
        pipe.get(f"stats:feedback:daily:{today}")
        pipe.hgetall(f"stats:features:radius:{today}")
        pipe.hgetall(f"stats:features:rating:{today}")
        pipe.hgetall(f"stats:features:purchase:{today}")
        pipe.get(f"stats:stars:daily:{today}")
        pipe.hgetall(f"stats:features:paywall:{today}")

        results = await pipe.execute()

        return {
            "active_users": results[0],
            "searches": int(results[1] or 0),
            "empty_results": int(results[2] or 0),
            "feedback": int(results[3] or 0),
            "radius_usage": results[4],
            "rating_usage": results[5],
            "purchases": results[6],
            "stars": int(results[7] or 0),
            "paywall": results[8],
        }

    # --- Отдельная статистика публичного Web API (web:stats:*, не смешивается со stats:*) ---

    async def track_web_search(
        self,
        *,
        city_id: str | None,
        dish_id: str | None,
        n_results: int,
        from_cache: bool,
        provider: str,
        latency_ms: int,
    ) -> None:
        """Счётчики веб-поиска за сегодня (TTL 90 дней, отдельные ключи web:stats:*)."""
        today = self._get_today_str()
        key = f"web:stats:searches:daily:{today}"
        try:
            async with self.r.pipeline(transaction=False) as pipe:
                pipe.hincrby(key, "searches", 1)
                pipe.hincrby(key, "latency_ms_sum", max(0, int(latency_ms)))
                if dish_id:
                    pipe.hincrby(key, "dish", 1)
                    dkey = f"web:stats:dishes:{today}"
                    pipe.hincrby(dkey, dish_id, 1)
                    pipe.expire(dkey, STATS_TTL)
                if n_results == 0:
                    pipe.hincrby(key, "empty", 1)
                if from_cache:
                    pipe.hincrby(key, "cache_hits", 1)
                pipe.expire(key, STATS_TTL)
                if city_id:
                    ckey = f"web:stats:cities:{today}"
                    pipe.hincrby(ckey, city_id, 1)
                    pipe.expire(ckey, STATS_TTL)
                if provider:
                    pkey = f"web:stats:providers:{today}"
                    pipe.hincrby(pkey, provider, 1)
                    pipe.expire(pkey, STATS_TTL)
                await pipe.execute()
        except redis.RedisError:
            pass

    async def track_web_search_failure(self) -> None:
        today = self._get_today_str()
        key = f"web:stats:searches:daily:{today}"
        try:
            async with self.r.pipeline(transaction=False) as pipe:
                pipe.hincrby(key, "unavailable", 1)
                pipe.expire(key, STATS_TTL)
                await pipe.execute()
        except redis.RedisError:
            pass

    async def track_web_pageview(self, *, page: str, source: str | None = None) -> None:
        """Агрегированные просмотры статических страниц (без IP, cookie и идентификаторов)."""
        today = self._get_today_str()
        pkey = f"web:stats:pageviews:daily:{today}"
        try:
            async with self.r.pipeline(transaction=False) as pipe:
                pipe.hincrby(pkey, "total", 1)
                pipe.hincrby(pkey, page, 1)
                pipe.expire(pkey, STATS_TTL)
                if source:
                    skey = f"web:stats:sources:daily:{today}"
                    pipe.hincrby(skey, source, 1)
                    pipe.expire(skey, STATS_TTL)
                await pipe.execute()
        except redis.RedisError:
            pass

    async def get_web_today_stats(self) -> dict[str, Any]:
        """Сводка веб-поиска и просмотров за сегодня (отдельно от статистики Telegram-бота)."""
        today = self._get_today_str()
        async with self.r.pipeline(transaction=False) as pipe:
            pipe.hgetall(f"web:stats:searches:daily:{today}")
            pipe.hgetall(f"web:stats:cities:{today}")
            pipe.hgetall(f"web:stats:providers:{today}")
            pipe.hgetall(f"web:stats:dishes:{today}")
            pipe.hgetall(f"web:stats:pageviews:daily:{today}")
            raw, cities, providers, dishes, pageviews = await pipe.execute()
        raw = raw or {}
        pv = pageviews or {}
        return {
            "searches": int(raw.get("searches", 0)),
            "dish": int(raw.get("dish", 0)),
            "empty": int(raw.get("empty", 0)),
            "cache_hits": int(raw.get("cache_hits", 0)),
            "unavailable": int(raw.get("unavailable", 0)),
            "latency_ms_sum": int(raw.get("latency_ms_sum", 0)),
            "pageviews": int(pv.get("total", 0)),
            "cities": {str(k): int(v) for k, v in (cities or {}).items()},
            "providers": {str(k): int(v) for k, v in (providers or {}).items()},
            "dishes": {str(k): int(v) for k, v in (dishes or {}).items()},
        }
