"""AI-генерация контента гайдов: site/generated/guides/<lang>/<city>.json.

    python -m seo generate [--cities id ...] [--langs ru,en,zh] [--force] [--dry-run]

Три режима, от лучших к аварийным (движок никогда не должен остаться без контента):
  1. LLM (scripts/ai/llm.py: OpenRouter/Gemini) — интро, мета, FAQ по каждому городу; для zh ещё
     и переводы карточек блюд. В промптах — только данные репозитория.
  2. Шаблон (--no-llm или нет ключей) — детерминированные тексты из полей словаря: честно, скучно,
     но валидно; ru/en используют готовые поля, zh без LLM не генерируется (тексты-кальки хуже
     шаблона: молча пропускаем и объясняем в логе).
  3. Ничего не делать, если кэш свеж и --force не задан (--dry-run печатает план).

Результат коммитится (site/generated/), поэтому квота free-тарифа расходуется только на изменения.
"""

import argparse
import logging
from datetime import date
from typing import Any

from seo import generated, llm, prompts
from seo.config import Config
from seo.config import load as load_config

logger = logging.getLogger(__name__)


def _template_guide(cfg: Config, city_id: str, lang: str) -> dict[str, Any] | None:
    """Шаблонный гайд без LLM: ru/en — из полей словаря; zh — пропускаем (нет полей)."""
    city = next((c for c in cfg.cities if c.id == city_id), None)
    if not city:
        return None
    if lang == "zh":
        return None
    c = cfg.content(lang)["guides"]
    name = city.name_ru if lang == "ru" else city.name_en
    intro = {
        "ru": (
            "{name} — {n} проверенных местных блюд и напитков в нашем словаре: от повседневных "
            "завтраков до вечерних уличных лотков. Карточки ниже собраны по источникам и вычитаны "
            "вручную; кнопка под списком найдёт каждое из них рядом с вами."
        ),
        "en": (
            "{name}: {n} verified local dishes and drinks in our dictionary — from everyday "
            "breakfasts to evening street stalls. Every card below is source-checked and reviewed; "
            "the button under the list finds each one near you."
        ),
    }[lang].format(name=name, n=len(city.dishes))
    meta_description = {
        "ru": f"{name}: {c['lead']} Карточки с описанием, подсказкой «как едят местные» и источниками.",
        "en": f"{name}: {c['lead']} Every card has a description, a local serving tip and sources.",
    }[lang][:170]
    return {
        "city_id": city_id,
        "lang": lang,
        "generated_at": date.today().isoformat(),
        "intro": intro,
        "meta_title": f"{name} — {c['title']}"[:70],
        "meta_description": meta_description,
        "faq": _template_faq(cfg, city, lang),
    }


def _template_faq(cfg: Config, city: Any, lang: str) -> list[dict[str, str]]:
    """Честный FAQ без LLM: только факты репозитория (блюда словаря, режим бота, языки).

    Никаких выдуманных деталей — то, что проверяемо: бот бесплатный, даёт три ближайшие точки,
    языки ru/en/zh, команда /language существует (bot/handlers/user_handlers.py).
    """
    from seo.config import ru_in_city

    def short(title: str) -> str:
        # «Као Лау (толстая лапша со свининой по-хойански)» → «Као Лау»: в ответе перечисляем
        # короткие имена, описания уже в карточках ниже.
        import re

        return re.sub(r"\s*\([^)]*\)\s*$", "", title).strip()

    top = [short(d["title_ru"] if lang == "ru" else d.get("title_en") or d["title_ru"]) for d in city.dishes[:3]]
    top_str = ", ".join(top[:-1]) + f' и {top[-1]}' if len(top) > 1 else (top[0] if top else "")
    if lang == "ru":
        name_in = ru_in_city(city.name_ru)
        return [
            {
                "q": f"Что попробовать {name_in} в первую очередь?",
                "a": (
                    f"Начните с {top_str} — фирменных блюд города из нашего вычитанного словаря. "
                    "Полный список с описаниями и подсказками — ниже на этой странице."
                ),
            },
            {
                "q": "Как найти эти блюда рядом со мной?",
                "a": (
                    "Откройте бота NearbyNinja и отправьте свою геолокацию: он бесплатно подберёт "
                    "три ближайшие точки — кафе, ресторан или бар, — где готовят блюда из словаря."
                ),
            },
            {
                "q": "На каких языках работает бот?",
                "a": "Бот отвечает на русском, английском и китайском — переключить можно командой /language.",
            },
        ]
    if top_str:
        top_str = ", ".join(top[:-1]) + f" and {top[-1]}" if len(top) > 1 else top[0]
    return [
        {
            "q": f"What to try first in {city.name_en}?",
            "a": (
                f"Start with {top_str} — the city's signature dishes from our verified dictionary. "
                "The full list with descriptions and serving tips is below on this page."
            ),
        },
        {
            "q": "How do I find these dishes nearby?",
            "a": (
                "Open the NearbyNinja bot and share your location: it will pick three nearest spots "
                "— a cafe, restaurant or bar — serving dishes from the dictionary, free of charge."
            ),
        },
        {
            "q": "Which languages does the bot support?",
            "a": "The bot replies in Russian, English and Chinese — switch anytime with the /language command.",
        },
    ]


def _generate_llm(cl, cfg: Config, city_id: str, lang: str) -> dict[str, Any] | None:
    """Один город × один язык через LLM; None — модель не справилась (упадёт наверх вызывающий)."""
    city = next((c for c in cfg.cities if c.id == city_id), None)
    if not city:
        return None
    country = city.country_code
    system = prompts.GUIDE_SYSTEM[lang]
    user = prompts.guide_user(
        lang, city.name_ru if lang == "ru" else city.name_en, country, city.dishes
    )
    data = llm.complete_json(cl, system, user, lambda d: prompts.guide_check(d, lang))
    out: dict[str, Any] = {
        "city_id": city_id,
        "lang": lang,
        "generated_at": date.today().isoformat(),
        "intro": str(data["intro"]).strip(),
        "meta_title": str(data["meta_title"]).strip(),
        "meta_description": str(data["meta_description"]).strip(),
        "faq": [{"q": i["q"].strip(), "a": i["a"].strip()} for i in data["faq"]],
    }
    if lang == "zh":
        dishes_zh = _generate_dishes_zh(cl, city.dishes)
        if dishes_zh is None:
            logger.warning("%s: zh-перевод блюд не получен, гайд без карточек zh", city_id)
            return None  # без карточек zh-страница была бы калькой с en — лучше пропустить
        out["dishes_zh"] = dishes_zh
    return out


def _generate_dishes_zh(cl, dishes: list[dict[str, Any]]) -> dict[str, dict[str, str]] | None:
    """Перевод карточек блюд на zh одним запросом (экономим суточный лимит free-тарифа)."""
    data = llm.complete_json(
        cl, prompts.DISH_ZH_SYSTEM, prompts.dish_zh_user(dishes), prompts.dish_zh_check
    )
    out: dict[str, dict[str, str]] = {}
    known = {d["id"] for d in dishes}
    for item in data:
        did = item.get("id")
        if did not in known:
            continue
        out[did] = {
            "title": item["title_zh"].strip(),
            "desc": item["short_desc_zh"].strip(),
            "tip": item["how_to_eat_zh"].strip(),
        }
    return out if len(out) == len(dishes) else None


def run(
    cfg: Config,
    cities: list[str] | None,
    langs: list[str] | None,
    *,
    force: bool = False,
    dry_run: bool = False,
    use_llm: bool = True,
) -> int:
    """Генерация; возвращает число обновлённых файлов. Ошибки городов/языков не фатальны."""
    targets = [c.id for c in cfg.cities if not cities or c.id in cities]
    langs = langs or list(cfg.langs)
    unknown = [c for c in (cities or []) if c not in targets]
    if unknown:
        logger.warning("нет таких городов с verified-блюдами: %s", ", ".join(unknown))
    cl = None
    if use_llm and not dry_run:
        cl = llm.client()
        if cl is None:
            logger.warning("LLM недоступен (нет GEMINI_API_KEY/OPENROUTER_API_KEY) — шаблонный режим")
    made = 0
    for city_id in targets:
        for lang in langs:
            existing = generated.load(lang, city_id)
            if existing and not force:
                logger.info("кэш есть: %s/%s (%s), пропускаю", lang, city_id, existing["generated_at"])
                continue
            if dry_run:
                print(f"план: сгенерировать {lang}/{city_id} (кэш {'устарел' if force else 'отсутствует'})")
                continue
            data: dict[str, Any] | None = None
            if cl is not None:
                try:
                    data = _generate_llm(cl, cfg, city_id, lang)
                    logger.info("LLM: %s/%s готов", lang, city_id)
                except llm.LLMError as e:
                    logger.warning("LLM не справился (%s/%s): %s", lang, city_id, e)
            if data is None and lang in ("ru", "en"):
                data = _template_guide(cfg, city_id, lang)
                if data:
                    logger.info("шаблон: %s/%s", lang, city_id)
            if data is None:
                logger.warning("%s/%s: пропущен (нет ни LLM, ни шаблона)", lang, city_id)
                continue
            p = generated.save(lang, city_id, data)
            made += 1
            print(f"ok: {lang}/{city_id} → {p.relative_to(generated.GENERATED_DIR)}")
    return made


def _generate_dish_llm(cl, city: Any, dish: dict[str, Any], lang: str) -> dict[str, Any]:
    city_name = city.name(lang)
    system = prompts.DISH_PAGE_SYSTEM[lang]
    user = prompts.dish_page_user(lang, city_name, city.country_code, dish)
    data = llm.complete_json(cl, system, user, lambda d: prompts.dish_page_check(d, lang))
    return {
        "dish_id": dish["id"],
        "city_id": city.id,
        "lang": lang,
        "generated_at": date.today().isoformat(),
        "dish_name": str(data["dish_name"]).strip(),
        "h1": str(data["h1"]).strip(),
        "meta_title": str(data["meta_title"]).strip(),
        "meta_description": str(data["meta_description"]).strip(),
        "summary": str(data["summary"]).strip(),
        "origin": str(data["origin"]).strip(),
        "ingredients": str(data["ingredients"]).strip(),
        "how_to_eat": str(data["how_to_eat"]).strip(),
        "comparison": str(data["comparison"]).strip(),
        "faq": [{"q": i["q"].strip(), "a": i["a"].strip()} for i in data["faq"]],
    }


def run_dishes(
    cfg: Config,
    dish_ids: list[str] | None,
    langs: list[str] | None,
    *,
    force: bool = False,
    dry_run: bool = False,
    use_llm: bool = True,
) -> int:
    """Генерация кэшей отдельных страниц блюд (site/generated/dishes/<lang>/<dish_id>.json)."""
    dish_map: dict[str, tuple[Any, dict[str, Any]]] = {
        d["id"]: (c, d) for c in cfg.cities for d in c.dishes
    }
    if dish_ids:
        targets = [did for did in dish_ids if did in dish_map]
        unknown = [did for did in dish_ids if did not in dish_map]
        if unknown:
            logger.warning("нет таких verified-блюд: %s", ", ".join(unknown))
    else:
        targets = [
            did
            for did, (_c, d) in dish_map.items()
            if d.get("locality_type") in ("city_origin", "city_specialty") and (d.get("image") or {}).get("url")
        ]
    langs = langs or list(cfg.langs)
    cl = None
    if use_llm and not dry_run:
        cl = llm.client()
        if cl is None:
            logger.warning("LLM недоступен (нет GEMINI_API_KEY/OPENROUTER_API_KEY) — генерация страниц блюд пропущена")
            return 0
    made = 0
    for did in targets:
        city, dish = dish_map[did]
        for lang in langs:
            existing = generated.load_dish(lang, did)
            if existing and not force:
                logger.info("кэш блюда есть: %s/%s (%s), пропускаю", lang, did, existing["generated_at"])
                continue
            if dry_run:
                print(f"план: сгенерировать блюдо {lang}/{did} ({city.id})")
                continue
            if cl is None:
                continue
            try:
                data = _generate_dish_llm(cl, city, dish, lang)
                p = generated.save_dish(lang, did, data)
                made += 1
                print(f"ok: dish {lang}/{did} → {p.relative_to(generated.GENERATED_DIR)}")
            except (llm.LLMError, ValueError) as e:
                logger.warning("LLM не справился с блюдом (%s/%s): %s", lang, did, e)
    return made


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cities", nargs="*", help="id городов (по умолчанию все с verified-блюдами)")
    parser.add_argument("--dishes", nargs="*", help="сгенерировать страницы отдельных блюд (пустой флаг = все региональные с фото)")
    parser.add_argument("--langs", nargs="*", help="языки: ru en zh (по умолчанию из конфига)")
    parser.add_argument("--force", action="store_true", help="перегенерировать даже при свежем кэше")
    parser.add_argument("--dry-run", action="store_true", help="показать план, ничего не писать")
    parser.add_argument("--no-llm", action="store_true", help="шаблонный режим без LLM")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")
    cfg = load_config()
    if args.dishes is not None:
        made = run_dishes(
            cfg,
            args.dishes or None,
            args.langs,
            force=args.force,
            dry_run=args.dry_run,
            use_llm=not args.no_llm,
        )
    else:
        made = run(
            cfg,
            args.cities,
            args.langs,
            force=args.force,
            dry_run=args.dry_run,
            use_llm=not args.no_llm,
        )
    print(f"\nобновлено файлов: {made}" + ("" if made else " (всё было свежо)"))
    print("изменения коммитятся вручную: git add site/generated && git commit -m \"seo: guides refresh\"")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
