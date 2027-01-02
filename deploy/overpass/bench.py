"""Замер скорости зеркала Overpass (GO-критерий Спринта 1: p95 < 300 мс на выборках Нячанга).

Запуск:
    python3 deploy/overpass/bench.py http://127.0.0.1:8088/api/interpreter
"""

import json
import sys
import time
import urllib.parse
import urllib.request

# Точки туристического ядра Нячанга (центр, север, юг, набережная, рынок Чо Дам)
POINTS = (
    (12.2388, 109.1967),
    (12.2450, 109.1950),
    (12.2320, 109.1975),
    (12.2535, 109.1920),
    (12.2260, 109.1990),
)
ROUNDS = 4  # 5 точек × 4 прогона = 20 запросов


def _query(lat: float, lon: float, radius: int = 600) -> str:
    flt = '["amenity"~"^(restaurant|cafe|bar|pub|fast_food)$"]'
    around = f"(around:{radius},{lat},{lon})"
    return f"[out:json][timeout:8][maxsize:67108864];(node{around}{flt};way{around}{flt};);out center 300;"


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8088/api/interpreter"
    times_ms: list[float] = []
    counts: list[int] = []
    for _ in range(ROUNDS):
        for lat, lon in POINTS:
            body = urllib.parse.urlencode({"data": _query(lat, lon)}).encode()
            req = urllib.request.Request(url, data=body, headers={"User-Agent": "best-places-bench/1.0"})
            t0 = time.perf_counter()
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode())
            times_ms.append((time.perf_counter() - t0) * 1000)
            counts.append(len(data.get("elements", [])))

    times_ms.sort()
    p50 = times_ms[len(times_ms) // 2]
    p95 = times_ms[min(int(len(times_ms) * 0.95), len(times_ms) - 1)]
    mx = times_ms[-1]
    print(
        f"n={len(times_ms)} avg_places={sum(counts) / len(counts):.1f} p50={p50:.0f}ms p95={p95:.0f}ms max={mx:.0f}ms"
    )
    if p95 >= 300:
        print("FAIL: p95 >= 300 ms")
        return 1
    print("GO: p95 < 300 ms")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
