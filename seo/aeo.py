"""AEO-инструментарий NearbyNinja: проверка доступности для OAI-SearchBot и бенчмарк видимости.

    python -m seo aeo check-bots [--site https://nearbyninja.top] [--api https://api.nearbyninja.top] [--report FILE]
    python -m seo aeo list [--lang ru|en] [--category informational|comparison|product_tool]
    python -m seo aeo init-run [--runs 3] [--engine chatgpt] [--out seo/reports/aeo-run-YYYY-MM-DD.csv]
    python -m seo aeo score <run.csv> [--prev <prev.csv>] [--out seo/reports/aeo-report-YYYY-MM-DD.md]

Философия: $0 COGS, без платных API и без скрапинга ChatGPT. Живую выдачу проверяем вручную в
Temporary Chat / Unpersonalized и сводим результаты в воспроизводимый Markdown-отчёт.
"""

import argparse
import csv
import json
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from seo.config import ROOT
from seo.config import load as load_config

logger = logging.getLogger(__name__)

PROMPTS_PATH = ROOT / "seo" / "aeo_prompts.json"
REPORTS_DIR = ROOT / "seo" / "reports"

# Официальный User-Agent поискового робота OpenAI (https://developers.openai.com/api/docs/bots)
OAI_SEARCHBOT_UA = (
    "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; OAI-SearchBot/1.0; +https://openai.com/searchbot"
)

CSV_FIELDS = (
    "prompt_id",
    "run",
    "engine",
    "lang",
    "category",
    "city_id",
    "dish_id",
    "target_url",
    "prompt",
    "citation",
    "mention",
    "recommendation",
    "cited_url",
    "notes",
)

_WAF_MARKERS = (
    "just a moment...",
    "attention required! | cloudflare",
    "checking your browser before accessing",
    "cf-browser-verification",
    "enable javascript and cookies to continue",
)


def load_prompts(path: Path | None = None) -> dict[str, Any]:
    return json.loads((path or PROMPTS_PATH).read_text(encoding="utf-8"))


def validate_prompts(data: Any, known_cities: dict[str, set[str]] | None = None) -> list[str]:
    """Проверка seo/aeo_prompts.json: уникальные id, допустимые категории/языки, реальные города/блюда."""
    if not isinstance(data, dict) or not isinstance(data.get("prompts"), list) or not data["prompts"]:
        return ["корень: нужен объект с непустым списком prompts"]
    errs: list[str] = []
    seen: set[str] = set()
    for i, item in enumerate(data["prompts"]):
        if not isinstance(item, dict):
            errs.append(f"prompts[{i}]: ожидался объект")
            continue
        pid = str(item.get("id") or "").strip()
        if not pid or pid in seen:
            errs.append(f"prompts[{i}]: пустой или дублирующийся id {pid!r}")
        seen.add(pid)
        if item.get("lang") not in ("ru", "en", "zh"):
            errs.append(f"{pid}: недопустимый lang {item.get('lang')!r}")
        if item.get("category") not in ("informational", "comparison", "product_tool"):
            errs.append(f"{pid}: недопустимая category {item.get('category')!r}")
        if not str(item.get("prompt") or "").strip():
            errs.append(f"{pid}: пустой prompt")
        turl = str(item.get("target_url") or "").strip()
        if not turl.startswith("https://"):
            errs.append(f"{pid}: target_url должен начинаться с https://")
        cid = item.get("city_id")
        did = item.get("dish_id")
        if known_cities is not None and cid is not None:
            if cid not in known_cities:
                errs.append(f"{pid}: неизвестный city_id {cid!r}")
            elif did is not None and did not in known_cities[cid]:
                errs.append(f"{pid}: блюдо {did!r} не найдено в городе {cid!r}")
    return errs


# --- 1. Проверка доступности сайта и Web API для OAI-SearchBot ---


@dataclass(frozen=True)
class BotCheckResult:
    name: str
    url: str
    ok: bool
    status: int | None
    detail: str


def _looks_like_waf(headers: dict[str, str], body: str) -> bool:
    low_headers = {k.lower(): v.lower() for k, v in headers.items()}
    if low_headers.get("cf-mitigated"):
        return True
    low_body = body[:4096].lower()
    return any(m in low_body for m in _WAF_MARKERS)


def check_bots(
    site_url: str,
    api_url: str = "",
    *,
    client: Any | None = None,
) -> list[BotCheckResult]:
    """Проверяет живой сайт и Web API от лица OAI-SearchBot (без записи в файлы)."""
    base = site_url.rstrip("/")
    api = api_url.rstrip("/")
    targets: list[tuple[str, str, list[str]]] = [
        ("robots.txt", f"{base}/robots.txt", ["OAI-SearchBot", "Sitemap:"]),
        ("sitemap.xml", f"{base}/sitemap.xml", ["<urlset", "/dish/"]),
        ("llms.txt", f"{base}/llms.txt", ["## Dish Guides", "Web Finder"]),
        ("city_guide_en", f"{base}/en/guide/nha_trang.html", ['class="order-phrase"', "dateModified"]),
        (
            "dish_page_en",
            f"{base}/en/dish/nem_nuong_nha_trang.html",
            ['class="order-phrase"', "dish-find", "dateModified"],
        ),
        ("dish_page_ru", f"{base}/ru/dish/cao_lau_hoi_an.html", ['class="order-phrase"', "dish-find", "FAQPage"]),
    ]
    if api:
        targets.append(("api_openapi", f"{api}/openapi.json", ['"openapi"', "/v1/search"]))

    results: list[BotCheckResult] = []
    owns_client = client is None
    http = client or httpx.Client(headers={"User-Agent": OAI_SEARCHBOT_UA}, timeout=15, follow_redirects=True)
    try:
        for name, url, markers in targets:
            try:
                resp = http.get(url)
            except httpx.HTTPError as exc:
                results.append(BotCheckResult(name, url, False, None, f"сетевая ошибка: {type(exc).__name__}"))
                continue
            status = int(resp.status_code)
            text = resp.text or ""
            hdrs = dict(resp.headers)
            if status != 200:
                results.append(BotCheckResult(name, url, False, status, f"HTTP {status}"))
                continue
            if _looks_like_waf(hdrs, text):
                results.append(BotCheckResult(name, url, False, status, "похоже на WAF/бот-челлендж"))
                continue
            missing = [m for m in markers if m not in text]
            if missing:
                results.append(
                    BotCheckResult(name, url, False, status, f"нет ожидаемых маркеров: {', '.join(missing)}")
                )
                continue
            results.append(BotCheckResult(name, url, True, status, "OK"))
    finally:
        if owns_client:
            http.close()
    return results


def format_bot_report(results: list[BotCheckResult], site_url: str, api_url: str = "") -> str:
    passed = sum(1 for r in results if r.ok)
    lines = [
        f"# OAI-SearchBot Readiness — {site_url}",
        f"*{date.today().isoformat()} · проверок: {len(results)} · пройдено: {passed} · проблем: {len(results) - passed}*",
        "",
        f"User-Agent: `{OAI_SEARCHBOT_UA}`",
        "",
        "| Проверка | Статус | HTTP | Детали | URL |",
        "|---|---|---:|---|---|",
    ]
    for r in results:
        icon = "✅" if r.ok else "🔴"
        code = str(r.status) if r.status is not None else "—"
        lines.append(f"| `{r.name}` | {icon} | {code} | {r.detail} | {r.url} |")
    if api_url:
        lines += ["", f"Web API проверен на `{api_url}`."]
    lines.append("")
    return "\n".join(lines)


# --- 2. Инициализация и подсчёт AEO-бенчмарка (CSV → Markdown) ---


def init_run_csv(out_path: Path, *, runs: int = 3, engine: str = "chatgpt", prompts_path: Path | None = None) -> int:
    """Создаёт шаблон CSV для ручного прогона бенчмарка (26 промптов × runs)."""
    data = load_prompts(prompts_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rows = 0
    with out_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(CSV_FIELDS))
        w.writeheader()
        for item in data["prompts"]:
            for r in range(1, max(1, runs) + 1):
                w.writerow(
                    {
                        "prompt_id": item["id"],
                        "run": r,
                        "engine": engine,
                        "lang": item["lang"],
                        "category": item["category"],
                        "city_id": item.get("city_id") or "",
                        "dish_id": item.get("dish_id") or "",
                        "target_url": item["target_url"],
                        "prompt": item["prompt"],
                        "citation": "",
                        "mention": "",
                        "recommendation": "",
                        "cited_url": "",
                        "notes": "",
                    }
                )
                rows += 1
    return rows


def _parse_flag(raw: Any) -> int | None:
    s = str(raw if raw is not None else "").strip().lower()
    if not s:
        return None
    if s in ("1", "true", "yes", "да", "y"):
        return 1
    if s in ("0", "false", "no", "нет", "n"):
        return 0
    return None


def _summarize_rows(rows: list[dict[str, str]]) -> dict[str, Any]:
    completed: list[dict[str, Any]] = []
    for row in rows:
        cit = _parse_flag(row.get("citation"))
        men = _parse_flag(row.get("mention"))
        rec = _parse_flag(row.get("recommendation"))
        if cit is None and men is None and rec is None:
            continue  # незаполненная строка шаблона
        completed.append(
            {
                "prompt_id": (row.get("prompt_id") or "").strip(),
                "lang": (row.get("lang") or "").strip() or "unknown",
                "category": (row.get("category") or "").strip() or "unknown",
                "prompt": (row.get("prompt") or "").strip(),
                "citation": cit or 0,
                "mention": men or 0,
                "recommendation": rec or 0,
                "cited_url": (row.get("cited_url") or "").strip(),
            }
        )

    def agg(subset: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(subset)
        if not n:
            return {"n": 0, "citation": 0.0, "mention": 0.0, "recommendation": 0.0}
        return {
            "n": n,
            "citation": 100.0 * sum(x["citation"] for x in subset) / n,
            "mention": 100.0 * sum(x["mention"] for x in subset) / n,
            "recommendation": 100.0 * sum(x["recommendation"] for x in subset) / n,
        }

    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_lang: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_prompt: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for x in completed:
        by_cat[x["category"]].append(x)
        by_lang[x["lang"]].append(x)
        by_prompt[x["prompt_id"]].append(x)

    cited_no_mention: list[str] = []
    zero_visibility: list[str] = []
    for pid, items in sorted(by_prompt.items()):
        c_sum = sum(i["citation"] for i in items)
        m_sum = sum(i["mention"] for i in items)
        r_sum = sum(i["recommendation"] for i in items)
        if c_sum > 0 and m_sum == 0:
            cited_no_mention.append(f"`{pid}` — {items[0]['prompt']}")
        elif c_sum == 0 and m_sum == 0 and r_sum == 0:
            zero_visibility.append(f"`{pid}` — {items[0]['prompt']}")

    return {
        "total_rows": len(rows),
        "completed": len(completed),
        "overall": agg(completed),
        "by_category": {k: agg(v) for k, v in sorted(by_cat.items())},
        "by_lang": {k: agg(v) for k, v in sorted(by_lang.items())},
        "cited_no_mention": cited_no_mention,
        "zero_visibility": zero_visibility,
    }


def _load_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _fmt_delta(curr: float, prev: float | None) -> str:
    if prev is None:
        return ""
    diff = curr - prev
    sign = "+" if diff >= 0 else ""
    return f" ({sign}{diff:.1f} п.п.)"


def score_csv(run_path: Path, *, prev_path: Path | None = None) -> tuple[dict[str, Any], str]:
    """Считает метрики AEO-прогона и возвращает (словарь метрик, Markdown-отчёт)."""
    summary = _summarize_rows(_load_csv(run_path))
    prev = _summarize_rows(_load_csv(prev_path)) if prev_path else None
    ov = summary["overall"]
    pov = prev["overall"] if prev else None

    lines = [
        f"# AEO Benchmark Report — {run_path.name}",
        f"*{date.today().isoformat()} · заполнено прогонов: {summary['completed']} / {summary['total_rows']}*",
        "",
        "## Итоговые метрики",
        "",
        "| Метрика | Значение |" + (" Динамика vs прошлый |" if pov else ""),
        "|---|---:|" + ("---:|" if pov else ""),
    ]
    for label, key in (
        ("Citation (URL в источниках)", "citation"),
        ("Mention (бренд упомянут)", "mention"),
        ("Recommendation (сервис рекомендован)", "recommendation"),
    ):
        val = f"{ov[key]:.1f}%"
        if pov:
            lines.append(f"| {label} | {val} | {_fmt_delta(ov[key], pov[key]).strip()} |")
        else:
            lines.append(f"| {label} | {val} |")

    lines += [
        "",
        "## Разбивка по категориям",
        "",
        "| Категория | Прогонов | Citation | Mention | Recommendation |",
        "|---|---:|---:|---:|---:|",
    ]
    for cat, m in summary["by_category"].items():
        lines.append(
            f"| `{cat}` | {m['n']} | {m['citation']:.1f}% | {m['mention']:.1f}% | {m['recommendation']:.1f}% |"
        )

    lines += [
        "",
        "## Разбивка по языкам",
        "",
        "| Язык | Прогонов | Citation | Mention | Recommendation |",
        "|---|---:|---:|---:|---:|",
    ]
    for lg, m in summary["by_lang"].items():
        lines.append(f"| `{lg}` | {m['n']} | {m['citation']:.1f}% | {m['mention']:.1f}% | {m['recommendation']:.1f}% |")

    lines += ["", "## Цитируют, но не упоминают бренд (приоритет доработки)", ""]
    if summary["cited_no_mention"]:
        lines += [f"- {row}" for row in summary["cited_no_mention"]]
    else:
        lines.append("— нет таких запросов в этом прогоне.")

    lines += ["", "## Нулевая видимость (кандидаты на усиление контента / внешние упоминания)", ""]
    if summary["zero_visibility"]:
        lines += [f"- {row}" for row in summary["zero_visibility"]]
    else:
        lines.append("— нет запросов с нулевой видимостью.")
    lines.append("")
    return summary, "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)

    p_bots = sub.add_parser("check-bots", help="проверить доступность живого сайта и Web API для OAI-SearchBot")
    p_bots.add_argument("--site", help="URL сайта (по умолчанию из site/config.json)")
    p_bots.add_argument("--api", help="URL Web API (по умолчанию из site/config.json)")
    p_bots.add_argument("--report", help="сохранить Markdown-отчёт в файл")

    p_list = sub.add_parser("list", help="вывести набор контрольных промптов")
    p_list.add_argument("--lang", choices=("ru", "en"))
    p_list.add_argument("--category", choices=("informational", "comparison", "product_tool"))

    p_init = sub.add_parser("init-run", help="создать шаблон CSV для нового прогона бенчмарка")
    p_init.add_argument("--runs", type=int, default=3, help="число независимых прогонов на промпт (по умолчанию 3)")
    p_init.add_argument("--engine", default="chatgpt", help="имя поискового агента (chatgpt, perplexity...)")
    p_init.add_argument("--out", help="путь CSV (по умолчанию seo/reports/aeo-run-YYYY-MM-DD.csv)")

    p_score = sub.add_parser("score", help="посчитать метрики по заполненному CSV-прогону")
    p_score.add_argument("csv_file", help="путь к заполненному CSV")
    p_score.add_argument("--prev", help="прошлый CSV для расчёта динамики")
    p_score.add_argument("--out", help="сохранить Markdown-отчёт в файл")

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    if args.action == "check-bots":
        cfg = load_config()
        site_url = (args.site or cfg.site_url).rstrip("/")
        api_url = (args.api if args.api is not None else cfg.web_endpoint).rstrip("/")
        results = check_bots(site_url, api_url)
        md = format_bot_report(results, site_url, api_url)
        print(md)
        if args.report:
            out = Path(args.report)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(md, encoding="utf-8")
        return 0 if all(r.ok for r in results) else 1

    if args.action == "list":
        data = load_prompts()
        items = data["prompts"]
        if args.lang:
            items = [i for i in items if i["lang"] == args.lang]
        if args.category:
            items = [i for i in items if i["category"] == args.category]
        for idx, item in enumerate(items, 1):
            print(f"{idx:2d}. [{item['lang']}/{item['category']}] {item['prompt']}")
        return 0

    if args.action == "init-run":
        out = Path(args.out or REPORTS_DIR / f"aeo-run-{date.today().isoformat()}.csv")
        n = init_run_csv(out, runs=args.runs, engine=args.engine)
        print(f"создан шаблон бенчмарка: {out} ({n} строк)")
        return 0

    if args.action == "score":
        prev = Path(args.prev) if args.prev else None
        _summary, md = score_csv(Path(args.csv_file), prev_path=prev)
        print(md)
        if args.out:
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(md, encoding="utf-8")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
