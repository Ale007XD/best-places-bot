"""Сверка `venue_tokens` из bot/data/specialties.json с реальными вывесками заведений в Overpass.

Показывает по каждому городу и блюду, сколько реальных кафе/ресторанов/баров матчит каждый токен
(через тот же `bot.utils.textnorm.matches`, что использует бот), подсвечивает мёртвые (`ZERO`),
слабые (`LOW`) и слишком общие (`NOISY`) токены, а для `ZERO`/`LOW` предлагает кандидаты из
`search_tokens` / `title_ascii`, которые реально встречаются в вывесках.

Примеры:
  python -m scripts.audit_venue_tokens --country VN --overpass-url http://127.0.0.1:8088/api/interpreter
  python -m scripts.audit_venue_tokens --city nha_trang,da_nang --report /tmp/vt.md
  python -m scripts.audit_venue_tokens --country VN --save-dump /tmp/vn_venues.json
  python -m scripts.audit_venue_tokens --dump /tmp/vn_venues.json --report /tmp/vt.md
"""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
SPECIALTIES_PATH = ROOT / "bot" / "data" / "specialties.json"
DEFAULT_OVERPASS_URL = "http://127.0.0.1:8088/api/interpreter"
MAX_RADIUS_M = 10_000
NOISY_RATIO = 0.15
NOISY_MIN_VENUES = 20
UA = "best-places-bot/1.0 (venue-tokens-audit)"


def _textnorm():
    from bot.utils.textnorm import fold, matches, place_dish_text

    return fold, matches, place_dish_text


def build_overpass_names_query(lat: float, lon: float, radius_m: int, timeout: int = 25) -> str:
    return (
        f"[out:json][timeout:{timeout}][maxsize:67108864];"
        f'nwr["amenity"~"^(restaurant|cafe|bar|pub|fast_food|food_court|ice_cream)$"]["name"](around:{radius_m},{lat:.5f},{lon:.5f});'
        f"out tags;"
    )


def _merge_cuisine(existing: str, incoming: str) -> str:
    seen: list[str] = []
    for raw in (existing, incoming):
        for part in raw.split(";"):
            val = part.strip()
            if val and val.casefold() not in {x.casefold() for x in seen}:
                seen.append(val)
    return ";".join(seen)


def fetch_city_venue_names(
    http: httpx.Client, overpass_url: str, lat: float, lon: float, radius_m: int
) -> list[str | dict[str, str]]:
    """Забирает список уникальных заведений (название + опционально OSM cuisine) одним запросом Overpass."""
    query = build_overpass_names_query(lat, lon, radius_m)
    resp = http.post(overpass_url, data={"data": query}, headers={"User-Agent": UA}, timeout=35.0)
    resp.raise_for_status()
    venues: list[str | dict[str, str]] = []
    seen_idx: dict[str, int] = {}
    for el in resp.json().get("elements") or []:
        tags = el.get("tags") or {}
        name = str(tags.get("name") or "").strip()
        if not name:
            continue
        cuisine = str(tags.get("cuisine") or "").strip()
        key = name.casefold()
        if key not in seen_idx:
            seen_idx[key] = len(venues)
            venues.append({"name": name, "cuisine": cuisine} if cuisine else name)
        elif cuisine:
            idx = seen_idx[key]
            cur = venues[idx]
            if isinstance(cur, dict):
                cur["cuisine"] = _merge_cuisine(cur["cuisine"], cuisine)
            else:
                venues[idx] = {"name": cur, "cuisine": cuisine}
    return venues


def audit_city_venues(
    city_id: str, city_cfg: dict[str, Any], venue_names: list[str | dict[str, Any]]
) -> dict[str, Any]:
    """Чистый анализ совпадений venue_tokens по списку заведений (строки или {name, cuisine/osm_tags})."""
    fold, matches, place_dish_text = _textnorm()
    clean_venues: list[tuple[str, str]] = []
    for item in venue_names:
        if isinstance(item, dict):
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            clean_venues.append((name, place_dish_text(item)))
        elif isinstance(item, str):
            name = item.strip()
            if not name:
                continue
            clean_venues.append((name, name))
    total_venues = len(clean_venues)

    rows: list[dict[str, Any]] = []
    for dish in city_cfg.get("specialties") or []:
        tokens = [t.strip() for t in (dish.get("venue_tokens") or []) if isinstance(t, str) and t.strip()]
        spellings = [
            s
            for s in (dish.get("title_local") or "", *(dish.get("search_tokens") or []), *tokens)
            if isinstance(s, str) and s.strip()
        ]
        per_token: dict[str, int] = {}
        matched_names: list[str] = []
        matched_set: set[str] = set()
        noisy_tokens: list[str] = []

        for tok in tokens:
            cnt = 0
            for raw_name, haystack in clean_venues:
                if matches(haystack, [tok], spellings):
                    cnt += 1
                    if raw_name not in matched_set:
                        matched_set.add(raw_name)
                        matched_names.append(raw_name)
            per_token[tok] = cnt
            if total_venues >= NOISY_MIN_VENUES and cnt / total_venues > NOISY_RATIO:
                noisy_tokens.append(tok)

        matched_total = len(matched_names)
        if not tokens:
            status = "NO_TOKENS"
        elif noisy_tokens:
            status = "NOISY"
        elif matched_total == 0:
            status = "ZERO"
        elif matched_total <= 2:
            status = "LOW"
        else:
            status = "OK"

        suggestions: list[dict[str, Any]] = []
        if status in ("ZERO", "LOW", "NO_TOKENS"):
            existing_folded = {fold(t) for t in tokens}
            candidates: list[str] = []
            for raw_cand in (
                *(dish.get("search_tokens") or []),
                dish.get("title_ascii") or "",
                dish.get("title_local") or "",
            ):
                c = str(raw_cand).strip()
                if len(c) >= 3 and fold(c) not in existing_folded and c not in candidates:
                    candidates.append(c)
            for cand in candidates:
                hits = sum(1 for _raw_name, haystack in clean_venues if matches(haystack, [cand], spellings))
                if hits > 0:
                    suggestions.append({"token": cand, "hits": hits})
            suggestions.sort(key=lambda x: x["hits"], reverse=True)

        rows.append(
            {
                "dish_id": dish["id"],
                "title_local": dish.get("title_local") or dish["id"],
                "verified": bool(dish.get("verified")),
                "venue_tokens": tokens,
                "per_token": per_token,
                "matched_total": matched_total,
                "noisy_tokens": noisy_tokens,
                "status": status,
                "samples": matched_names[:3],
                "suggestions": suggestions[:3],
            }
        )

    return {
        "city_id": city_id,
        "name_ru": city_cfg.get("name_ru") or city_id,
        "country_code": city_cfg.get("country_code") or "",
        "venues_scanned": total_venues,
        "dishes": rows,
    }


def render_markdown(city_reports: list[dict[str, Any]]) -> str:
    lines = ["# Аудит `venue_tokens` по реальным вывескам Overpass", ""]
    totals: dict[str, int] = {"OK": 0, "LOW": 0, "ZERO": 0, "NOISY": 0, "NO_TOKENS": 0}
    for rep in city_reports:
        lines.append(f"## {rep['name_ru']} (`{rep['city_id']}`) — вывесок в выборке: {rep['venues_scanned']}")
        lines.append("")
        lines.append("| Блюдо | verified | Статус | Совпадений | Токены | Примеры / подсказки |")
        lines.append("|---|---|---|---|---|---|")
        for d in rep["dishes"]:
            totals[d["status"]] = totals.get(d["status"], 0) + 1
            ver = "✓" if d["verified"] else "—"
            tok_str = ", ".join(f"`{k}`:{v}" for k, v in d["per_token"].items()) or "—"
            extra_parts: list[str] = []
            if d["samples"]:
                extra_parts.append("; ".join(d["samples"]))
            if d["noisy_tokens"]:
                extra_parts.append("шумные: " + ", ".join(f"`{t}`" for t in d["noisy_tokens"]))
            if d["suggestions"]:
                sugg = ", ".join(f"`{s['token']}`({s['hits']})" for s in d["suggestions"])
                extra_parts.append("кандидаты: " + sugg)
            extra = " · ".join(extra_parts) or "—"
            lines.append(
                f"| `{d['dish_id']}` ({d['title_local']}) | {ver} | **{d['status']}** | {d['matched_total']} | {tok_str} | {extra} |"
            )
        lines.append("")

    summary = ", ".join(f"{k}={v}" for k, v in totals.items() if v)
    lines.append(f"**Итого:** {summary or 'нет данных'}")
    return "\n".join(lines) + "\n"


def _default_overpass_url() -> str:
    raw = os.environ.get("OVERPASS_URL", "").strip()
    if raw:
        return raw.split(",")[0].strip()
    return DEFAULT_OVERPASS_URL


def main(argv: list[str] | None = None, http: httpx.Client | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--city", default="", help="id городов через запятую (пусто = все)")
    ap.add_argument("--country", default="", help="фильтр по country_code, напр. VN")
    ap.add_argument("--overpass-url", default=_default_overpass_url(), help="URL Overpass API")
    ap.add_argument("--radius-m", type=int, default=0, help="переопределить радиус поиска (м)")
    ap.add_argument("--dump", default="", help="оффлайн JSON-дамп {city_id: [venue_names...]}")
    ap.add_argument("--save-dump", default="", help="сохранить выгруженные названия в JSON")
    ap.add_argument("--report", default="", help="сохранить Markdown-отчёт в файл")
    ap.add_argument("--json", dest="json_out", default="", help="сохранить JSON-отчёт в файл")
    args = ap.parse_args(argv)

    data = json.loads(SPECIALTIES_PATH.read_text(encoding="utf-8"))
    cities = data.get("cities") or {}

    city_filter = {c.strip() for c in args.city.split(",") if c.strip()}
    country_filter = args.country.strip().upper()

    selected: list[tuple[str, dict[str, Any]]] = []
    for cid, cfg in cities.items():
        if city_filter and cid not in city_filter:
            continue
        if country_filter and str(cfg.get("country_code") or "").upper() != country_filter:
            continue
        selected.append((cid, cfg))

    if not selected:
        print("Нет подходящих городов для аудита.", file=sys.stderr)
        return 1

    dump_data: dict[str, list[Any]] = {}
    if args.dump:
        dump_data = json.loads(Path(args.dump).read_text(encoding="utf-8"))

    owned_http = http is None
    client = http or httpx.Client(timeout=35.0)
    saved_dump: dict[str, list[Any]] = {}
    reports: list[dict[str, Any]] = []
    try:
        for cid, cfg in selected:
            if args.dump:
                names = list(dump_data.get(cid) or [])
            else:
                center = cfg["center"]
                radius_m = args.radius_m or min(int(float(cfg.get("radius_km", 8.0)) * 1000), MAX_RADIUS_M)
                names = fetch_city_venue_names(
                    client, args.overpass_url, float(center["lat"]), float(center["lon"]), radius_m
                )
            saved_dump[cid] = names
            reports.append(audit_city_venues(cid, cfg, names))
    finally:
        if owned_http:
            client.close()

    if args.save_dump:
        Path(args.save_dump).write_text(json.dumps(saved_dump, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    md = render_markdown(reports)
    print(md)
    if args.report:
        Path(args.report).write_text(md, encoding="utf-8")
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(reports, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
