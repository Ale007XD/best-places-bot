"""Конвейер словаря специалитетов: модель предлагает блюда → источники проверяются автоматически →
изменения готовы для PR (verified всегда false: вычитывает человек).

    python -m scripts.ai.dictionary city <id|next> [--write] [--report FILE]
    python -m scripts.ai.dictionary tokens [--write] [--limit N] [--report FILE]

city   — новый город из bot/data/city_backlog.json (или первый ещё не добавленный): блюда, английские
         тексты, ссылки. Каждая ссылка скачивается; остаётся та, что открылась и где встречается
         название блюда; блюдо без двух таких ссылок на разных сайтах отбрасывается.
tokens — venue_tokens (слова из названий заведений) для блюд, где поля ещё нет; их использует
         «Найти блюдо». Общие слова (cafe, quán, ร้าน…) отбрасываются.
Без --write ничего не пишется (сухой прогон). В промпты идёт только содержимое репозитория.
"""

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import httpx

from scripts.ai.llm import Client, LLMError, QuotaExhausted

ROOT = Path(__file__).resolve().parent.parent.parent
BACKLOG = ROOT / "bot" / "data" / "city_backlog.json"
SOURCE_RULES = ROOT / "bot" / "data" / "source_rules.json"

GENERIC = frozenset({
    "cafe", "coffee", "quan", "nha hang", "restaurant", "bar", "food", "shop", "house", "kitchen",
    "bistro", "quan an", "an uong", "ca phe", "ร้าน", "อาหาร", "กาแฟ",
})  # fmt: skip
DISH_KEYS = {
    "id", "title_ru", "title_local", "title_ascii", "short_desc", "how_to_eat", "search_tokens",
    "cuisine_tags", "title_en", "short_desc_en", "how_to_eat_en", "venue_tokens", "sources",
    "locality_type",
}  # fmt: skip
MIN_SOURCES = 3
MAX_DISCOVERY_PROBES = 12
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
WIKI_UA = "NearbyNinjaBot/1.0 (https://github.com/Ale007XD/best-places-bot)"
_SKIP_EXTS = (".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".mp3", ".mp4")


def _load_rules_doc(path: Path | None = None) -> dict[str, Any]:
    p = path or SOURCE_RULES
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def load_source_rules(path: Path | None = None) -> tuple[int, frozenset[str]]:
    """Читает min_sources и стоп-лист доменов из bot/data/source_rules.json (минимум хардкода)."""
    data = _load_rules_doc(path)
    if not data:
        return MIN_SOURCES, frozenset()
    min_src = max(1, int(data.get("min_sources") or MIN_SOURCES))
    blocked = frozenset(str(d).strip().lower().removeprefix("www.") for d in (data.get("blocked_domains") or []) if d)
    return min_src, blocked


def _domain(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def _canonical_roots(path: Path | None = None) -> tuple[str, ...]:
    roots = _load_rules_doc(path).get("canonical_roots")
    if roots:
        return tuple(str(r).strip().lower().removeprefix("www.") for r in roots if r)
    return ("wikipedia.org", "wikivoyage.org")


def _site_key(url: str, roots: tuple[str, ...] | None = None) -> str:
    """Ключ независимого сайта (поддомены из canonical_roots считаются одним сайтом)."""
    dom = _domain(url)
    for root in roots if roots is not None else _canonical_roots():
        if dom == root or dom.endswith("." + root):
            return root
    return dom


def _ua_for(url: str) -> str:
    return WIKI_UA if _site_key(url) in ("wikipedia.org", "wikivoyage.org") else UA


def is_blocked_domain(url: str, blocked: frozenset[str] | None = None) -> bool:
    if blocked is None:
        _, blocked = load_source_rules()
    dom = _domain(url)
    return any(dom == b or dom.endswith("." + b) for b in blocked)


def _specialties():
    """bot.services.specialties требует переменные окружения bot.config — задаём заглушки."""
    import os

    os.environ.setdefault("BOT_TOKEN", "0:ai-pipeline")
    os.environ.setdefault("FSQ_API_KEY", "ai-pipeline")
    from bot.services import specialties
    from bot.utils.textnorm import fold

    return specialties, fold


def next_city(dictionary: dict[str, Any], backlog: dict[str, Any]) -> dict[str, Any] | None:
    have = set(dictionary["cities"])
    return next((c for c in backlog["cities"] if c["id"] not in have), None)


def city_messages(city: dict[str, Any]) -> list[dict[str, str]]:
    system = (
        "Ты помогаешь составить справочник «что попробовать» для Telegram-бота по поиску кафе. Нужны только "
        "блюда и напитки, которые реально едят местные жители и которые есть в обычных кафе и на уличных "
        "точках. Ничего не выдумывай: если не уверен в самом блюде — не включай его. Тексты — своими словами."
    )
    user = f"""Город: id {city["id"]}, {city["name_ru"]} / {city["name_en"]} ({city["country_code"]}).
{city.get("hint", "")}
Дай 5–7 реальных блюд этого города/региона (если надёжных меньше — меньше, но не пустой список).
Поле sources оставь пустым [] (реальные независимые источники подбираются и проверяются автоматически после твоего ответа; выдумывать URL нельзя).
Поля блюда: id (латиница, цифры, подчёркивания), title_ru («Транскрипция (пояснение)»), title_local (как в
меню, местным письмом), title_ascii, short_desc и how_to_eat (по 1–2 предложения на русском, 10–220 / 10–160 знаков;
how_to_eat только подтверждённое), title_en, short_desc_en, how_to_eat_en, search_tokens (1–8 написаний
блюда), cuisine_tags (до 6), venue_tokens (1–6 отличительных слов из НАЗВАНИЙ заведений этого блюда;
латиница без диакритики + местное письмо; без общих слов вроде cafe, quán, ร้าน), locality_type (одно из:
city_origin, city_specialty, regional, local_favorite, generic — не завышай!), sources ([]).
Верни ТОЛЬКО JSON: {{"specialties": [ ... ], "notes": {{"<id блюда>": "тип и обоснование"}}}}"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def sanitize_dish(dish: dict[str, Any]) -> dict[str, Any]:
    """Только известные поля; verified принудительно false — подтверждает человек."""
    clean = {k: v for k, v in dish.items() if k in DISH_KEYS}
    clean["verified"] = False
    if "venue_tokens" in clean:
        clean["venue_tokens"] = [t for t in clean["venue_tokens"] if isinstance(t, str)]
    return clean


def build_city(city: dict[str, Any], dishes: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "name_ru": city["name_ru"], "name_en": city["name_en"], "country_code": city["country_code"],
        "center": city["center"], "radius_km": city["radius_km"],
        "specialties": [sanitize_dish(d) for d in dishes if isinstance(d, dict)],
    }  # fmt: skip


def check_payload(city: dict[str, Any]):
    """Проверка ответа модели той же схемой, что и для файла словаря."""
    specialties, _fold = _specialties()

    def check(data: Any) -> list[str]:
        if not isinstance(data, dict) or not isinstance(data.get("specialties"), list) or not data["specialties"]:
            return ['нужен объект {"specialties": [...], "notes": {...}} с блюдами']
        probe = {
            "schema_version": specialties.SCHEMA_VERSION,
            "cities": {city["id"]: build_city(city, data["specialties"])},
        }
        return specialties.validate(probe)

    return check


def _is_skipped_url(url: str, blocked: frozenset[str], skip_domains: frozenset[str]) -> bool:
    clean = url.split("#", 1)[0]
    dom = _domain(clean)
    if not dom or is_blocked_domain(clean, blocked):
        return True
    if any(dom == s or dom.endswith("." + s) for s in skip_domains):
        return True
    return clean.lower().endswith(_SKIP_EXTS)


def _fetch_page(
    http: httpx.Client,
    url: str,
    fold,
    blocked: frozenset[str],
    cache: dict[str, tuple[str, str | None, str]],
    timeout: float = 8.0,
) -> tuple[str, str | None, str]:
    """Возвращает (final_url, folded_text | None, error_reason). Кэширует загрузку по URL без #fragment."""
    clean_url = url.split("#", 1)[0]
    if clean_url in cache:
        return cache[clean_url]
    if is_blocked_domain(clean_url, blocked):
        res = (clean_url, None, "домен в стоп-листе (туроператор/агрегатор)")
        cache[clean_url] = res
        return res
    try:
        r = http.get(
            clean_url,
            headers={"User-Agent": _ua_for(clean_url), "Accept-Language": "en-US,en;q=0.9"},
            follow_redirects=True,
            timeout=timeout,
        )
    except httpx.HTTPError as e:
        res = (clean_url, None, f"не открылась ({type(e).__name__})")
        cache[clean_url] = res
        return res
    final_url = (str(r.url) if getattr(r, "url", None) else clean_url).split("#", 1)[0]
    if is_blocked_domain(final_url, blocked):
        res = (final_url, None, "домен в стоп-листе (туроператор/агрегатор)")
    elif r.status_code >= 400:
        res = (final_url, None, f"HTTP {r.status_code}")
    elif "html" not in r.headers.get("content-type", "html").lower():
        res = (final_url, None, "не HTML")
    else:
        res = (final_url, fold(r.text[:250_000]), "")
    cache[clean_url] = res
    return res


def _search_wikipedia(
    http: httpx.Client,
    query: str,
    lang: str,
    needles: list[str],
    fold,
    blocked: frozenset[str],
    skip_domains: frozenset[str],
) -> tuple[list[str], list[str]]:
    """Возвращает (urls_статей, urls_внешних_ссылок_из_статьи) через Wikipedia MediaWiki API."""
    if not query or not lang:
        return [], []
    try:
        r = http.get(
            f"https://{lang}.wikipedia.org/w/api.php",
            params={"action": "query", "list": "search", "srsearch": query, "format": "json", "srlimit": 3},
            headers={"User-Agent": WIKI_UA},
            timeout=6.0,
        )
        if r.status_code != 200:
            return [], []
        hits = (r.json().get("query") or {}).get("search") or []
    except (httpx.HTTPError, ValueError):
        return [], []

    articles, ext_https, ext_http = [], [], []
    non_food_wiki = (
        "film",
        "movie",
        "martial arts",
        "starring",
        "directed by",
        "album",
        "video game",
        "television series",
    )
    for h in hits[:3]:
        title = str(h.get("title") or "").strip()
        if not title or title.lower().startswith("list of "):
            continue
        snippet = fold(title + " " + str(h.get("snippet") or ""))
        if any(nf in snippet for nf in non_food_wiki):
            continue
        if not any(n in snippet for n in needles):
            continue
        articles.append(f"https://{lang}.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}")
        try:
            r2 = http.get(
                f"https://{lang}.wikipedia.org/w/api.php",
                params={"action": "query", "titles": title, "prop": "extlinks", "ellimit": 30, "format": "json"},
                headers={"User-Agent": WIKI_UA},
                timeout=6.0,
            )
            if r2.status_code == 200:
                for page in ((r2.json().get("query") or {}).get("pages") or {}).values():
                    for el in page.get("extlinks") or []:
                        u = str(el.get("*") or el.get("url") or "").split("#", 1)[0]
                        if not u.startswith(("http://", "https://")) or _is_skipped_url(u, blocked, skip_domains):
                            continue
                        (ext_https if u.startswith("https://") else ext_http).append(u)
        except (httpx.HTTPError, ValueError):
            pass
        break
    return articles, ext_https[:10] + ext_http[:4]


def _search_bing_news(
    http: httpx.Client,
    query: str,
    blocked: frozenset[str],
    skip_domains: frozenset[str],
) -> list[str]:
    """Возвращает живые URL новостей/статей по запросу из Bing News RSS (без API-ключей)."""
    if not query:
        return []
    try:
        r = http.get(
            "https://www.bing.com/news/search",
            params={"q": query, "format": "rss"},
            headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
            timeout=6.0,
        )
        if r.status_code != 200 or "<rss" not in r.text[:400]:
            return []
        root = ET.fromstring(r.text)
    except (httpx.HTTPError, ET.ParseError):
        return []

    out: list[str] = []
    for item in root.findall(".//item")[:8]:
        link = (item.findtext("link") or "").strip()
        if "bing.com/news/apiclick" in link:
            qs = parse_qs(urlparse(link).query)
            if qs.get("url"):
                link = qs["url"][0]
        link = link.split("#", 1)[0]
        if link.startswith(("http://", "https://")) and not _is_skipped_url(link, blocked, skip_domains):
            out.append(link)
    return out


def discover_sources(
    http: httpx.Client,
    city: dict[str, Any],
    dish: dict[str, Any],
    *,
    blocked: frozenset[str],
    skip_domains: frozenset[str],
    country_cfg: dict[str, Any],
) -> list[str]:
    """Детерминированный поиск живых источников в Python: Wikipedia + Bing News RSS + ссылки из Wikipedia."""
    specialties, fold = _specialties()
    needles = [n for n in (*specialties.dish_needles(dish), fold(dish.get("title_en", ""))) if len(n) >= 3]
    ascii_name = str(dish.get("title_ascii") or dish.get("title_en") or "").strip()
    local_name = str(dish.get("title_local") or "").strip()
    wiki_lang = str(country_cfg.get("wiki_lang") or "").strip().lower()
    country_en = str(country_cfg.get("country_en") or city.get("name_en") or "").strip()

    en_art, en_ext = _search_wikipedia(http, ascii_name, "en", needles, fold, blocked, skip_domains)
    loc_art, loc_ext = (
        _search_wikipedia(http, local_name, wiki_lang, needles, fold, blocked, skip_domains)
        if wiki_lang and wiki_lang != "en" and local_name
        else ([], [])
    )
    news = _search_bing_news(http, f'"{ascii_name}" {country_en}' if ascii_name else "", blocked, skip_domains)
    # Порядок: статья Wikipedia → свежие статьи Bing News → проверенные ссылки из Wikipedia
    seen: set[str] = set()
    ordered: list[str] = []
    for u in (*en_art, *loc_art, *news, *en_ext, *loc_ext):
        if u not in seen:
            seen.add(u)
            ordered.append(u)
    return ordered


def verify_sources(
    http: httpx.Client,
    dish: dict[str, Any],
    *,
    blocked: frozenset[str] | None = None,
    extra_urls: list[str] | None = None,
    page_cache: dict[str, tuple[str, str | None, str]] | None = None,
    context_needles: tuple[str, ...] = (),
    target_sites: int | None = None,
    max_extra_probes: int = MAX_DISCOVERY_PROBES,
) -> tuple[list[str], list[str]]:
    """(рабочие ссылки, строки отчёта). Рабочая: не в стоп-листе, открылась (< 400), HTML и содержит название блюда."""
    specialties, fold = _specialties()
    if blocked is None:
        _, blocked = load_source_rules()
    cache = page_cache if page_cache is not None else {}
    needles = [n for n in (*specialties.dish_needles(dish), fold(dish.get("title_en", ""))) if len(n) >= 3]
    ctx = tuple(fold(c) for c in context_needles if c and fold(c))
    kept, report = [], []
    seen_final: set[str] = set()
    kept_sites: set[str] = set()

    def _check(url: str, *, silent_miss: bool = False, require_ctx: bool = False) -> None:
        if silent_miss and _site_key(url) in kept_sites:
            return
        final_url, text, err = _fetch_page(http, url, fold, blocked, cache)
        if final_url in seen_final:
            return
        if err:
            if not silent_miss:
                report.append(f"✗ {final_url} — {err}")
            return
        assert text is not None
        if not any(n in text for n in needles):
            if not silent_miss:
                report.append(f"✗ {final_url} — название блюда на странице не найдено")
            return
        if require_ctx and ctx and not any(c in text for c in ctx):
            return
        site = _site_key(final_url)
        if silent_miss and site in kept_sites:
            return
        seen_final.add(final_url)
        kept_sites.add(site)
        kept.append(final_url)
        report.append(f"✓ {final_url}")

    for url in dish.get("sources", []):
        _check(url, silent_miss=False, require_ctx=False)

    probes = 0
    for url in extra_urls or ():
        if target_sites is not None and len(kept_sites) >= target_sites:
            break
        if probes >= max_extra_probes:
            break
        if _site_key(url) in kept_sites:
            continue
        probes += 1
        _check(url, silent_miss=True, require_ctx=bool(ctx))
    return kept, report


def enough_sources(urls: list[str], *, min_sources: int | None = None, blocked: frozenset[str] | None = None) -> bool:
    cfg_min, cfg_blocked = load_source_rules()
    need = cfg_min if min_sources is None else min_sources
    bl = cfg_blocked if blocked is None else blocked
    clean = [u for u in urls if not is_blocked_domain(u, bl)]
    return len(clean) >= need and len({_site_key(u) for u in clean}) >= need


def run_city(
    dictionary: dict[str, Any], city: dict[str, Any], llm: Client, http: httpx.Client
) -> tuple[dict[str, Any], str]:
    """Возвращает (новый словарь, отчёт в Markdown). Исходный словарь не изменяется."""
    specialties, _fold = _specialties()
    rules = _load_rules_doc()
    min_src, blocked = load_source_rules()
    skip_domains = frozenset(
        str(d).strip().lower().removeprefix("www.") for d in (rules.get("skip_search_domains") or []) if d
    )
    cc = str(city.get("country_code") or "").upper()
    country_cfg = (rules.get("country_search") or {}).get(cc) or {}
    context_needles = tuple(
        x for x in (*(country_cfg.get("context") or ()), city.get("name_en", ""), city.get("name_ru", "")) if x
    )

    # Один быстрый JSON-запрос к LLM без web_search — работает и на Gemini, и на OpenRouter :free;
    # реальные живые URL добирает детерминированный Python-поиск (Wikipedia + Bing News RSS).
    payload = llm.json(city_messages(city), check_payload(city))
    grounding_urls = list(getattr(llm, "last_grounding_urls", []) or [])
    model_used = str(getattr(llm, "last_model", "") or "")
    primary_err = str(getattr(llm, "last_primary_error", "") or "")
    notes = payload.get("notes") if isinstance(payload.get("notes"), dict) else {}
    header = f"## {city['name_ru']} ({city['id']}) — предложено блюд: {len(payload['specialties'])}"
    meta_parts = []
    if model_used:
        meta_parts.append(f"model: {model_used}")
    if grounding_urls:
        meta_parts.append(f"grounding URLs: {len(grounding_urls)}")
    if primary_err:
        meta_parts.append(f"fallback after: {primary_err}")
    if meta_parts:
        header += f" ({', '.join(meta_parts)})"
    kept_dishes, lines = [], [header, ""]
    page_cache: dict[str, tuple[str, str | None, str]] = {}
    for dish in payload["specialties"]:
        good, report = verify_sources(
            http, dish, blocked=blocked, extra_urls=grounding_urls, page_cache=page_cache, target_sites=min_src
        )
        if not enough_sources(good, min_sources=min_src, blocked=blocked):
            discovered = discover_sources(
                http, city, dish, blocked=blocked, skip_domains=skip_domains, country_cfg=country_cfg
            )
            if discovered:
                good, report = verify_sources(
                    http,
                    dish,
                    blocked=blocked,
                    extra_urls=[*grounding_urls, *discovered],
                    page_cache=page_cache,
                    context_needles=context_needles,
                    target_sites=min_src,
                )
        ok = enough_sources(good, min_sources=min_src, blocked=blocked)
        status = "принято (verified=false)" if ok else f"ОТБРОШЕНО: нужно ≥ {min_src} независимых источников"
        lines += [
            f"### {dish.get('title_local')} — {status}",
            f"Тип/обоснование модели: {notes.get(dish.get('id'), '—')}",
            *[f"- {r}" for r in report],
            "",
        ]
        if ok:
            kept_dishes.append({**dish, "sources": good})
    if not kept_dishes:
        err = LLMError("ни одно блюдо не прошло проверку источников")
        err.report = "\n".join(lines)  # type: ignore[attr-defined]
        raise err
    merged = json.loads(json.dumps(dictionary))
    merged["cities"][city["id"]] = build_city(city, kept_dishes)
    errors = specialties.validate(merged)
    if errors:
        raise LLMError("словарь после добавления некорректен: " + "; ".join(errors[:5]))
    lines.append(
        f"Добавлено блюд: {len(kept_dishes)}. Поставить verified=true можно только после ручной проверки ссылок."
    )
    return merged, "\n".join(lines)


def tokens_messages(batch: list[tuple[str, dict[str, Any], str]]) -> list[dict[str, str]]:
    items = [
        {
            "ref": ref,
            "город": city_name,
            "title_local": d["title_local"],
            "title_ascii": d["title_ascii"],
            "search_tokens": d["search_tokens"],
        }
        for ref, d, city_name in batch
    ]
    system = "Ты помогаешь настроить поиск заведений по названию. Ничего не выдумывай."
    user = (
        "Для каждого блюда дай venue_tokens: 1–6 отличительных слов, которые встречаются в НАЗВАНИЯХ заведений, "
        'специализирующихся на блюде (например, для «Phở bò» — "pho", а не "pho bo"). Латиница строчными без '
        "диакритики плюс местное письмо. Запрещены общие слова: cafe, coffee, quán, nhà hàng, restaurant, bar, food, "
        "ร้าน, อาหาร, กาแฟ. Если по названию заведения блюдо не опознать — верни пустой список.\n"
        f"Блюда: {json.dumps(items, ensure_ascii=False)}\n"
        'Верни ТОЛЬКО JSON: {"venue_tokens": {"<ref>": ["..."]}}'
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def check_tokens(refs: set[str]):
    _s, fold = _specialties()

    def check(data: Any) -> list[str]:
        vt = data.get("venue_tokens") if isinstance(data, dict) else None
        if not isinstance(vt, dict) or set(vt) - refs:
            return ['нужен {"venue_tokens": {ref: [...]}} только для переданных ref']
        errs = []
        for ref, tokens in vt.items():
            if (
                not isinstance(tokens, list)
                or len(tokens) > 6
                or not all(isinstance(t, str) and 2 <= len(t.strip()) <= 40 for t in tokens)
            ):
                errs.append(f"{ref}: до 6 строк по 2..40 символов")
            elif [t for t in tokens if fold(t) in GENERIC]:
                errs.append(f"{ref}: общие слова запрещены: {[t for t in tokens if fold(t) in GENERIC]}")
        return errs

    return check


def run_tokens(
    dictionary: dict[str, Any], llm: Client, limit: int = 8, batch_size: int = 8
) -> tuple[dict[str, Any], str]:
    merged = json.loads(json.dumps(dictionary))
    todo = [
        (f"{cid}:{d['id']}", d, c["name_ru"])
        for cid, c in merged["cities"].items()
        for d in c["specialties"]
        if "venue_tokens" not in d
    ]
    lines = [f"## venue_tokens: блюд без поля — {len(todo)}", ""]
    by_ref = {ref: d for ref, d, _ in todo}
    added = 0
    for i in range(0, min(len(todo), limit * batch_size), batch_size):
        batch = todo[i : i + batch_size]
        data = llm.json(tokens_messages(batch), check_tokens({ref for ref, _d, _c in batch}))
        for ref, tokens in data["venue_tokens"].items():
            if tokens:
                by_ref[ref]["venue_tokens"] = [t.strip() for t in tokens]
                lines.append(f"- {ref}: {', '.join(tokens)}")
                added += 1
    lines.append(
        f"\nДобавлено полей: {added}. Проверьте, что слова действительно встречаются в названиях заведений (`python -m bot.diag dish <город:блюдо>`)."
    )
    specialties, _fold = _specialties()
    errors = specialties.validate(merged)
    if errors:
        raise LLMError("словарь после добавления некорректен: " + "; ".join(errors[:5]))
    return merged, "\n".join(lines)


def main(argv: list[str] | None = None, client: Client | None = None, http: httpx.Client | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("city")
    c.add_argument("city_id")
    t = sub.add_parser("tokens")
    t.add_argument("--limit", type=int, default=8, help="максимум запросов к модели")
    for p in (c, t):
        p.add_argument("--write", action="store_true")
        p.add_argument("--report", default="")
    args = ap.parse_args(argv)
    specialties, _fold = _specialties()
    dictionary = json.loads(specialties.DATA_PATH.read_text(encoding="utf-8"))
    try:
        llm = client or Client.from_env()
        if args.cmd == "city":
            backlog = json.loads(BACKLOG.read_text(encoding="utf-8"))
            city = (
                next_city(dictionary, backlog)
                if args.city_id == "next"
                else next((x for x in backlog["cities"] if x["id"] == args.city_id), None)
            )
            if city is None:
                print("в бэклоге нет подходящего города — всё уже добавлено")
                return 0
            merged, report = run_city(dictionary, city, llm, http or httpx.Client())
        else:
            merged, report = run_tokens(dictionary, llm, limit=args.limit)
    except QuotaExhausted as e:
        print(f"::warning::{e}")
        return 0
    except LLMError as e:
        fail_report = getattr(e, "report", "")
        if fail_report:
            print(fail_report)
            if args.report:
                Path(args.report).write_text(fail_report + "\n", encoding="utf-8")
        print(f"::error::{e}")
        return 1
    print(report)
    if args.report:
        Path(args.report).write_text(report + "\n", encoding="utf-8")
    if args.write:
        specialties.DATA_PATH.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"записано: {specialties.DATA_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
