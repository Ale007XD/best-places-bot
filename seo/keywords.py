"""Подбор ключевых фраз: python -m seo keywords [--refresh] [--out seo/keywords] [--min-score 30].

Семантика строится вокруг городских гайдов (главный контент-актив) — матрица «город × интент × язык»
плюс бот-ключи для лендинга. Объём запроса из API не берётся (платно, чуждо философии $0 COGS):
вместо абсолютных чисел — «оценка приоритета» 0–100 из сигналов, которые бесплатны и проверяемы.

Сигналы оценки:
  • базовый спрос интента (шаблоны «что попробовать в N» имеют устойчивый поисковый спрос);
  • размер города — прокси аудитории: radius_km словаря specialties (Nячанг ≠ Хошимин);
  • близость к контенту: совпадение с блюдами/токенами города (ключ с «bún cá» для нас сильнее);
  • конкуренция: чем длиннее и специфичнее фраза, тем ниже конкуренция (long-tail принцип);
  • живой спрос: фраза реально встречается в автоподсказках (+15).

Расширение --refresh — живые автоподсказки ПО ВСЕМ НАШИМ ПОИСКОВИКАМ, бесплатно и без ключей:
Google Suggest и DuckDuckGo (все языки), Яндекс suggest-ff (ru — семантика именно Яндекса),
Baidu suggestion (zh — формулировки материкового поиска). Офлайн — только матрица-база;
сбой любого источника тихо пропускается (гео-блокировки бывают).

Выход: seo/keywords/<lang>.json (полные данные) и keywords.csv (для таблиц), Markdown-сводка
в stdout. В CI обновляет артефакт; человек коммитит файлы по желанию — они нужны для rank.py.
"""

import argparse
import csv
import json
import logging
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx

from seo import engines
from seo.config import Config, ru_in_city
from seo.config import load as load_config

logger = logging.getLogger(__name__)

# Интенты: (шаблон ru, en, zh, вес спроса 0-40); для ru {city} уже включает предлог («в Ханое», «на Пхукете»)
_INTENTS = [
    ("что попробовать {city}", "what to try in {city}", "{city}必吃", 40),
    ("где поесть {city}", "where to eat in {city}", "{city}美食", 36),
    ("лучшая еда {city}", "best food in {city}", "{city}最好吃的", 34),
    ("уличная еда {city}", "street food in {city}", "{city}街头小吃", 28),
    ("кафе {city}", "cafes in {city}", "{city}咖啡馆", 24),
    ("рестораны {city}", "restaurants in {city}", "{city}餐厅推荐", 22),
    ("национальная кухня {city}", "local food in {city}", "{city}当地菜", 18),
]
# Бот-ключи для лендинга (не города): (ru, en, zh, вес)
_BOT_KEYS = [
    ("бот где поесть рядом", "telegram bot find food near me", "找附近美食的Telegram机器人", 30),
    ("найти кафе рядом с мной", "find cafes near me", "查找附近咖啡馆", 26),
    ("телеграм бот рестораны поблизости", "nearby restaurants telegram", "附近餐厅推荐机器人", 20),
    ("выбрать куда пойти поесть", "where should i eat", "今天吃什么", 14),
    # фокус проекта — специалитеты и локальная кухня двух стран: цель — лендинг (страна > города)
    ("что попробовать во вьетнаме", "what to try in vietnam", "越南必吃特色美食", 36),
    ("что попробовать в таиланде", "what to try in thailand", "泰国必吃特色美食", 36),
    ("вьетнамская кухня что попробовать", "vietnamese dishes to try", "越南当地特色菜", 24),
    ("тайская кухня что попробовать", "thai dishes to try", "泰国当地特色菜", 24),
]
_LANG_CODES = {"ru": "ru", "en": "en", "zh": "zh-CN"}
_CITY_SIZE = {"": 10}  # пустой город (бот-ключи)


@dataclass
class Keyword:
    """Ключевая фраза с оценкой приоритета и привязкой к странице сайта."""

    phrase: str
    lang: str
    intent: str
    score: int
    page: str  # целевая страница (путь на сайте)
    source: str  # base | suggest
    city_id: str = ""

    @property
    def row(self) -> list[str]:
        return [self.lang, self.phrase, self.score, self.page, self.intent, self.source]


def _city_size_weight(radius_km: Any) -> int:
    """radius_km из словаря как прокси размера города → вес 6–20."""
    try:
        r = float(radius_km)
    except (TypeError, ValueError):
        return 10
    return max(6, min(20, int(60 / max(r, 2))))


def _closeness(cfg: Config, city_id: str, phrase: str) -> int:
    """Близость фразы к контенту: совпадения с названиями блюд/токенами города (0–10)."""
    city = next((c for c in cfg.cities if c.id == city_id), None)
    if not city:
        return 0
    p = phrase.lower()
    hits = 0
    for d in city.dishes:
        tokens = d.get("search_tokens", []) + [d.get("title_local", ""), d.get("title_en", d.get("title_ru", ""))]
        for t in tokens:
            if t and str(t).lower() in p:
                hits += 1
                break
    return min(10, hits * 2)


def _competition_weight(phrase: str) -> int:
    """Специфичность = ниже конкуренция: 0–15 за длину фразы и наличие локальных уточнений."""
    w = min(10, len(phrase.split()) - 1)
    if re.search(r"[а-яё]{6,}|[a-z]{6,}", phrase.lower()):
        w += 3
    if len(phrase) > 30:
        w += 2
    return min(15, w)


def base_matrix(cfg: Config) -> list[Keyword]:
    """Базовая матрица: город × интент × язык + бот-ключи; страница-цель по смыслу ключа."""
    out: list[Keyword] = []
    for lang in cfg.langs:
        for city in cfg.cities:
            size = _city_size_weight(
                next(
                    (
                        c.get("radius_km")
                        for c in _specialties_cities()
                        if c.get("id", "") == city.id
                    ),
                    10,
                )
            )
            name = city.name(lang)
            for ru_t, en_t, zh_t, demand in _INTENTS:
                tpl = {"ru": ru_t, "en": en_t, "zh": zh_t}[lang]
                phrase = tpl.format(city=ru_in_city(name) if lang == "ru" else name)
                score = (
                    demand
                    + size
                    + _closeness(cfg, city.id, phrase)
                    + _competition_weight(phrase)
                )
                out.append(
                    Keyword(
                        phrase=phrase,
                        lang=lang,
                        intent=tpl.format(city="{city}"),
                        score=min(100, score),
                        page=f"{lang}/guide/{city.id}.html",
                        source="base",
                        city_id=city.id,
                    )
                )
        for ru_t, en_t, zh_t, demand in _BOT_KEYS:
            phrase = {"ru": ru_t, "en": en_t, "zh": zh_t}[lang]
            out.append(
                Keyword(
                    phrase=phrase,
                    lang=lang,
                    intent="bot",
                    score=min(100, demand + _competition_weight(phrase)),
                    page=f"{lang}/index.html",
                    source="base",
                )
            )
    return out


def _specialties_cities() -> list[dict[str, Any]]:
    """Города из словаря с радиусом (для оценки размера города)."""
    from seo.config import SPECIALTIES_PATH

    try:
        data = json.loads(SPECIALTIES_PATH.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return []
    return [{"id": cid, **c} for cid, c in data.get("cities", {}).items()]


def suggest_google(http: httpx.Client, query: str, lang: str) -> list[str]:
    """Google Suggest (client=firefox — открытый endpoint, без ключа)."""
    try:
        r = http.get(
            "https://suggestqueries.google.com/complete/search",
            params={"client": "firefox", "hl": _LANG_CODES.get(lang, "en"), "q": query},
            timeout=10,
        )
        r.raise_for_status()
        data = r.json()
        return [s for s in (data[1] if isinstance(data, list) and len(data) > 1 else []) if isinstance(s, str)][:10]
    except (httpx.HTTPError, ValueError, IndexError):
        return []


def suggest_ddg(http: httpx.Client, query: str) -> list[str]:
    """DuckDuckGo autocomplete (локальные ключи по городам находит лучше Google)."""
    try:
        r = http.get(
            "https://duckduckgo.com/ac/",
            params={"q": query, "type": "list"},
            timeout=10,
        )
        r.raise_for_status()
        data = r.json()
        if isinstance(data, list) and len(data) > 1 and isinstance(data[1], list):
            return [s for s in data[1] if isinstance(s, str)][:10]
        return []
    except (httpx.HTTPError, ValueError, IndexError):
        return []


# Яндекс и Baidu — их семантика (ru и zh), сами функции в seo/engines.py рядом с остальным
# кодом конкретных поисковиков; формат подсказок у всех одинаковый — единый parse_suggest.


def _seed_for_suggest(cfg: Config, lang: str) -> list[tuple[str, dict[str, Any]]]:
    """Сиды для автоподсказок: 3 главных интента на город + бот-интенты (с.RequestParam).

    Городские сиды собирают подсказки под гайды; страна-уровневые («что попробовать во
    Вьетнаме») — под лендинг: фокус проекта — специалитеты двух стран целиком."""
    seeds: list[tuple[str, dict[str, Any]]] = []
    for city in cfg.cities:
        name = city.name(lang)
        name_p = ru_in_city(name) if lang == "ru" else name
        for tpl in ("что попробовать {}", "где поесть {}", "лучшая еда {}") if lang == "ru" else (
            "what to try in {}", "where to eat in {}", "best food in {}"
        ) if lang == "en" else ("{}必吃", "{}美食", "{}小吃"):
            seed_city = name_p
            seeds.append((tpl.format(seed_city), {"city_id": city.id, "page": f"{lang}/guide/{city.id}.html"}))
    for phrase in ({"ru": ("бот где поесть рядом", "что попробовать во вьетнаме", "что попробовать в таиланде"), "en": ("telegram food bot", "what to try in vietnam", "what to try in thailand"), "zh": ("Telegram 美食机器人", "越南必吃", "泰国必吃")}[lang]):
        seeds.append((phrase, {"city_id": "", "page": f"{lang}/index.html"}))
    return seeds


_CJK = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff]")
#食品-глоссарий: подсказка без этих слов — шум, даже если формально связана с городом
_FOOD_WORDS = re.compile(
    r"еда|еды|еду|поесть|перекус|кафе|ресторан|кофе|лапш|суп|кухн|блюд|вкусн|завтрак|обед|ужин|десерт|выпечк|морож|фо\b|бун\b|ном\b|бань|чае|сока|морепродукт|"
    r"food|eat|cafe|café|restaurant|coffee|noodle|soup|dish|cuisine|breakfast|dinner|lunch|dessert|pho\b|bun\b|banh|seafood|drink|"
    r"吃|美食|小吃|咖啡|餐厅|馆|菜|面|汤|饮|必吃",
    re.IGNORECASE,
)


def refresh_suggest(cfg: Config, base: list[Keyword]) -> list[Keyword]:
    """Живое расширение автоподсказками; сетевые ошибки тихо пропускаем (офлайн — норма)."""
    extra: list[Keyword] = []
    known = {k.phrase.lower() for k in base}
    with httpx.Client(headers={"User-Agent": "Mozilla/5.0 (compatible; NearbyNinjaSEO/1.0)"}) as http:
        for lang in cfg.langs:
            for seed, meta in _seed_for_suggest(cfg, lang):
                phrases: list[str] = []
                phrases += suggest_google(http, seed, lang)
                phrases += suggest_ddg(http, seed)
                if lang == "ru":  # Яндекс — главный поиск ru-аудитории, его подсказки честнее
                    phrases += engines.suggest_yandex(http, seed)
                elif lang == "zh":  # Baidu — формулировки китайского поиска, чистые иероглифы
                    phrases += engines.suggest_baidu(http, seed)
                time.sleep(0.3)  # вежливость к бесплатным endpoint'ам
                for p in phrases:
                    min_len = 3 if lang == "zh" else 8  # 4 иероглифа — уже валидный ключ
                    if p.lower() in known or len(p) < min_len or len(p) > 90:
                        continue
                    if lang == "zh" and not _CJK.search(p):
                        continue  # DDG подмешивает английский — для zh оставляем только иероглифы
                    if not _FOOD_WORDS.search(p):
                        continue  # подсказка не про еду («что посмотреть», мусор) — не наш ключ
                    known.add(p.lower())
                    # релевантность: подсказка без имени города/интента ближе к шуму
                    relevance = 0 if meta["city_id"] and seed.rsplit(" ", 1)[-1].lower() in p.lower() else -8
                    kw = Keyword(
                        phrase=p,
                        lang=lang,
                        intent="suggest",
                        score=max(0, min(100, 45 + relevance + _competition_weight(p) + _closeness(cfg, meta["city_id"], p))),
                        page=meta["page"],
                        source="suggest",
                        city_id=meta["city_id"],
                    )
                    extra.append(kw)
    return extra


def run(cfg: Config, out_dir: Path, *, refresh: bool, min_score: int, save: bool = True) -> list[Keyword]:
    """Сбор семантики; при save — сохраняет <lang>.json + keywords.csv (report читает без записи)."""
    base = base_matrix(cfg)
    kws = base + (refresh_suggest(cfg, base) if refresh else [])
    kws = [k for k in kws if k.score >= min_score]
    kws.sort(key=lambda k: (-k.score, k.lang, k.phrase))
    if not save:
        return kws
    out_dir.mkdir(parents=True, exist_ok=True)
    by_lang: dict[str, list[dict[str, Any]]] = {}
    for k in kws:
        by_lang.setdefault(k.lang, []).append(asdict(k))
    for lang, rows in by_lang.items():
        (out_dir / f"{lang}.json").write_text(
            json.dumps(rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
    with (out_dir / "keywords.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["lang", "phrase", "score", "page", "intent", "source", "city_id"])
        for k in kws:
            w.writerow(k.row + [k.city_id])
    print(f"ключей: {len(kws)} (по языкам: " + ", ".join(f"{lg}={len(rows)}" for lg, rows in sorted(by_lang.items())) + ")")
    print(f"сохранено: {out_dir}/<lang>.json, keywords.csv")
    return kws


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="seo/keywords", help="каталог результатов")
    parser.add_argument("--refresh", action="store_true", help="живой сбор автоподсказок Google/DDG")
    parser.add_argument("--min-score", type=int, default=30, help="порог оценки приоритета")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # логи httpx — шум для CLI
    run(load_config(), Path(args.out), refresh=args.refresh, min_score=args.min_score)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
