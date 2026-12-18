# scripts/city_audit.py
"""
Чек-лист готовности городов к запуску (Спринт 6).

Все bbox, пороги GO (go_threshold_pct) и эталонный город читаются из
bot/data/expansion_cities.json — без хардкода в Python.

Запуск:
  python -m scripts.city_audit                 # оффлайн-аудит по данным репозитория
  python -m scripts.city_audit phan_rang       # один город
  python -m scripts.city_audit --live da_nang  # + живой замер Overpass по bbox
"""

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
EXPANSION_PATH = ROOT / "bot" / "data" / "expansion_cities.json"
SPECIALTIES_PATH = ROOT / "bot" / "data" / "specialties.json"
CPA_PATH = ROOT / "bot" / "data" / "cpa.json"
OFFERS_PATH = ROOT / "bot" / "data" / "offers.json"


def _load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


async def live_overpass_food_count(
    overpass_url: str, bbox: list[float], timeout: float = 25.0
) -> tuple[int | None, float]:
    """Живой замер числа food-POI в bbox через настроенное зеркало Overpass."""
    s, w, n, e = bbox
    query = (
        f"[out:json][timeout:20][maxsize:67108864];"
        f'(nwr["amenity"~"^(restaurant|cafe|bar|pub|fast_food)$"]({s},{w},{n},{e}););'
        f"out count;"
    )
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(overpass_url, data={"data": query})
            resp.raise_for_status()
            els = resp.json().get("elements") or []
            total = int((els[0].get("tags") or {}).get("total", 0)) if els else 0
            return total, (time.perf_counter() - t0) * 1000
    except Exception:  # noqa: BLE001
        return None, (time.perf_counter() - t0) * 1000


def evaluate_cities(
    city_filter: str | None = None,
    live_counts: dict[str, tuple[int | None, float]] | None = None,
) -> list[dict[str, Any]]:
    """Собирает чек-лист готовности городов из JSON-конфигов репозитория."""
    exp = _load_json(EXPANSION_PATH)
    specs = (_load_json(SPECIALTIES_PATH).get("cities") or {})
    cpa_cities = (_load_json(CPA_PATH).get("cities") or {})
    static_offers = (_load_json(OFFERS_PATH).get("offers") or [])

    cities = exp.get("cities") or {}
    bench_id = str(exp.get("benchmark_city") or "nha_trang")
    go_pct = float(exp.get("go_threshold_pct") or 50.0)
    bench_total = int(((cities.get(bench_id) or {}).get("osm_baseline") or {}).get("food_total") or 1)

    rows: list[dict[str, Any]] = []
    ordered = sorted(cities.items(), key=lambda kv: int(kv[1].get("priority", 99)))
    for cid, cfg in ordered:
        if city_filter and cid != city_filter:
            continue
        base = cfg.get("osm_baseline") or {}
        food_total = int(base.get("food_total") or 0)
        latency_ms: float | None = None
        if live_counts and cid in live_counts and live_counts[cid][0] is not None:
            food_total = int(live_counts[cid][0] or 0)
            latency_ms = round(live_counts[cid][1], 1)

        rel_pct = round(100.0 * food_total / bench_total, 1)
        osm_go = rel_pct >= go_pct

        spec_city = specs.get(cid) or {}
        dishes = spec_city.get("specialties") or []
        verified_dishes = sum(1 for d in dishes if d.get("verified") is True)
        has_cpa = cid in cpa_cities
        active_offers = sum(1 for o in static_offers if o.get("city") == cid and o.get("active", True))

        if osm_go and has_cpa and verified_dishes > 0:
            status = "READY" if active_offers > 0 else "NEEDS_PARTNERS"
        elif osm_go:
            status = "NEEDS_CONTENT"
        else:
            status = "MANUAL_FALLBACK"

        rows.append(
            {
                "city_id": cid,
                "name_ru": cfg.get("name_ru") or cid,
                "tier": int(cfg.get("tier") or 2),
                "food_total": food_total,
                "rel_pct": rel_pct,
                "osm_go": osm_go,
                "go_threshold_pct": go_pct,
                "verified_dishes": verified_dishes,
                "total_dishes": len(dishes),
                "has_cpa": has_cpa,
                "active_offers": active_offers,
                "latency_ms": latency_ms,
                "status": status,
            }
        )
    return rows


def format_table(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "Городов не найдено."
    lines = [
        f"{'Город':<14} {'Tier':<4} {'POI':>5} {'% этал.':>8} {'OSM':<8} {'Блюда(✓)':>9} {'CPA':<4} {'Офферы':>6} {'Статус'}",
        "-" * 78,
    ]
    for r in rows:
        osm = "GO" if r["osm_go"] else "FALLBACK"
        dishes = f"{r['verified_dishes']}/{r['total_dishes']}"
        cpa_s = "✓" if r["has_cpa"] else "—"
        lat_s = f" ({r['latency_ms']} мс)" if r["latency_ms"] is not None else ""
        lines.append(
            f"{r['city_id']:<14} T{r['tier']:<3} {r['food_total']:>5} {r['rel_pct']:>7.1f}% "
            f"{osm:<8} {dishes:>9} {cpa_s:<4} {r['active_offers']:>6} {r['status']}{lat_s}"
        )
    return "\n".join(lines)


async def _main() -> None:
    args = sys.argv[1:]
    live = "--live" in args
    rest = [a for a in args if not a.startswith("-")]
    city_filter = rest[0] if rest else None

    live_counts: dict[str, tuple[int | None, float]] = {}
    if live:
        import os

        url = (os.getenv("OVERPASS_URL") or "https://overpass.private.coffee/api/interpreter").split(",")[0].strip()
        exp = _load_json(EXPANSION_PATH)
        for cid, cfg in (exp.get("cities") or {}).items():
            if city_filter and cid != city_filter:
                continue
            live_counts[cid] = await live_overpass_food_count(url, cfg["bbox"])

    print(format_table(evaluate_cities(city_filter, live_counts or None)))


if __name__ == "__main__":
    asyncio.run(_main())
