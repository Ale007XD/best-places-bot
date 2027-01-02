"""Безопасность Web API: доверенные прокси, извлечение IP, rate limit, URL-валидация и логи."""

import hashlib
import hmac
import ipaddress
import logging
import math
import os
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from fastapi import Request
from redis.exceptions import RedisError

from bot.config import settings

logger = logging.getLogger("bot.web_api")

ALLOWED_WEB_PROVIDERS = frozenset({"overpass", "overture", "geoapify"})
ALLOWED_DEGRADED_PROVIDERS = frozenset({"overpass", "overture"})
_RL_SALT = os.urandom(32)

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


def anonymize_rate_limit_id(ip: str, day_bucket: int) -> str:
    """Короткий HMAC-SHA256 с эфемерной солью и суточным окном: сырой IP не пишется в Redis."""
    digest = hmac.new(_RL_SALT, f"{day_bucket}:{ip}".encode(), hashlib.sha256).hexdigest()
    return digest[:16]


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    degraded: bool
    retry_after: int


def _parse_provider_set(raw: str) -> frozenset[str]:
    return frozenset(item.strip().lower() for item in (raw or "").split(",") if item.strip())


def resolve_web_providers(*, degraded: bool) -> frozenset[str]:
    """Разрешённые провайдеры для Web API (fsq и mapbox запрещены жёстко)."""
    allowed = _parse_provider_set(settings.WEB_API_PROVIDERS) & ALLOWED_WEB_PROVIDERS
    if degraded:
        degraded_allowed = (
            _parse_provider_set(settings.WEB_API_DEGRADED_PROVIDERS) & ALLOWED_DEGRADED_PROVIDERS
        )
        return allowed & degraded_allowed
    return allowed


def safe_https_url(raw: Any) -> str | None:
    """Пропускает только корректные внешние URL со схемой https://."""
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        return None
    parts = urlsplit(cleaned)
    if parts.scheme.lower() != "https" or not parts.netloc:
        return None
    return cleaned


def parse_trusted_proxies(raw: str | None = None) -> tuple[IPNetwork, ...]:
    """Разбирает список доверенных IP/CIDR через запятую."""
    src = settings.WEB_API_TRUSTED_PROXIES if raw is None else raw
    nets: list[IPNetwork] = []
    for item in (src or "").split(","):
        text = item.strip()
        if not text:
            continue
        try:
            nets.append(ipaddress.ip_network(text, strict=False))
        except ValueError:
            logger.warning("WEB_API_TRUSTED_PROXIES: пропуск некорректной записи %r", text)
    return tuple(nets)


def _is_trusted(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, trusted_nets: tuple[IPNetwork, ...]) -> bool:
    return any(ip in net for net in trusted_nets)


def extract_client_ip(request: Request) -> str:
    """Извлекает IP клиента с проверкой доверенных прокси (без доверия спуфинг-заголовкам)."""
    peer_host = request.client.host if request.client else ""
    try:
        peer_ip = ipaddress.ip_address(peer_host)
    except ValueError:
        return peer_host or "unknown"

    trusted_nets = parse_trusted_proxies()
    if not trusted_nets or not _is_trusted(peer_ip, trusted_nets):
        return str(peer_ip)

    header_name = (settings.WEB_API_REAL_IP_HEADER or "CF-Connecting-IP").strip()
    if header_name.lower() == "x-forwarded-for":
        raw_xff = request.headers.get("X-Forwarded-For", "")
        parts = [p.strip() for p in raw_xff.split(",") if p.strip()]
        for entry in reversed(parts):
            try:
                cand_ip = ipaddress.ip_address(entry)
            except ValueError:
                return str(peer_ip)
            if not _is_trusted(cand_ip, trusted_nets):
                return str(cand_ip)
        return str(peer_ip)

    raw_ip = request.headers.get(header_name, "").strip()
    if not raw_ip:
        return str(peer_ip)
    try:
        return str(ipaddress.ip_address(raw_ip))
    except ValueError:
        return str(peer_ip)


class InMemoryRateLimiter:
    """Локальный лимитер на случай отказа Redis (с вытеснением старых окон и потолком записей)."""

    def __init__(self, max_entries: int = 4096) -> None:
        self.max_entries = max(1, max_entries)
        self._counts: dict[tuple[str, str, int], int] = {}

    def hit(self, scope: str, ip: str, epoch_min: int, limit: int) -> bool:
        self._evict(epoch_min)
        key = (scope, ip, epoch_min)
        if key not in self._counts and len(self._counts) >= self.max_entries:
            oldest = next(iter(self._counts))
            del self._counts[oldest]
        count = self._counts.get(key, 0) + 1
        self._counts[key] = count
        return count <= limit

    def _evict(self, current_epoch_min: int) -> None:
        stale = [k for k in self._counts if k[2] < current_epoch_min]
        for k in stale:
            del self._counts[k]

    def __len__(self) -> int:
        return len(self._counts)


async def check_rate_limit(
    redis_conn: Any | None,
    *,
    scope: str,
    ip: str,
    limit: int,
    fallback_limiter: InMemoryRateLimiter,
    now: float | None = None,
) -> RateLimitResult:
    """Трёхрежимный лимитер: Redis (штатно) или строгий in-memory при отказе Redis."""
    ts = time.time() if now is None else now
    epoch_min = int(ts // 60)
    day_bucket = int(ts // 86400)
    anon_id = anonymize_rate_limit_id(ip, day_bucket)
    retry_after = max(1, int(math.ceil((epoch_min + 1) * 60 - ts)))
    effective_limit = max(1, int(limit))

    if redis_conn is not None:
        key = f"web:rl:{scope}:{anon_id}:{epoch_min}"
        try:
            count = int(await redis_conn.incr(key))
            if count == 1:
                await redis_conn.expire(key, 70)
            return RateLimitResult(
                allowed=(count <= effective_limit),
                degraded=False,
                retry_after=retry_after,
            )
        except RedisError as exc:
            logger.warning("rate limit redis error (%s), switching to degraded limiter", type(exc).__name__)

    degraded_limit = max(effective_limit // 3, 5)
    allowed = fallback_limiter.hit(scope, anon_id, epoch_min, degraded_limit)
    return RateLimitResult(allowed=allowed, degraded=True, retry_after=retry_after)


def log_request(method: str, path: str, status_code: int, duration_ms: float) -> None:
    """Безопасный access-лог строго без query string (lat/lon не попадают в логи)."""
    logger.info("web_api %s %s %d %.1fms", method, path, status_code, duration_ms)
