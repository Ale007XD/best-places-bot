"""Промпты SEO-движка. В промпты кладётся ТОЛЬКО контент репозитория (данные блюд, названия городов,
тексты сайта) — правило scripts/ai/llm.py: бесплатные endpoint'ы могут логировать запросы. Данных
пользователей в гайдах нет по построению.

Два генератора:
  • гайд города — интро, мета, FAQ по городу (ru/en/zh);
  • китайские тексты блюд — title_zh/short_desc_zh/how_to_eat_zh (в specialties.json этих полей нет,
    и валидатор их не пустит, поэтому zh-тексты живут в site/generated/).
"""

from typing import Any

GUIDE_SYSTEM = {
    "ru": (
        "Ты пишешь раздел «Что попробовать в городе» для сайта Telegram-бота, который подбирает "
        "посетителям три ближайших кафе, ресторана или бара. Пишешь просто и конкретно, как друг, "
        "который давно живёт в городе. Стилистика сайта: без клише («гастрономический рай», "
        "«жемчужина»), без превосходных степеней, без эмодзи и Markdown. Ничего не выдумывай: "
        "только факты из входных данных. Название города пиши ТОЧНО как во входных данных, "
        "без изменений букв. Ответ — строгий JSON без пояснений."
    ),
    "en": (
        "You write the 'What to try in <city>' section for the website of a Telegram bot that "
        "suggests three walkable cafes, restaurants and bars nearby. Plain, concrete language, "
        "like a local friend. No cliches ('hidden gem', 'food paradise'), no superlatives, no "
        "emoji, no Markdown. Invent nothing: only facts from the input data. Spell the city name "
        "EXACTLY as in the input. Answer with strict JSON only."
    ),
    "zh": (
        "你为一个 Telegram 机器人网站撰写“在<城市>吃什么”栏目，该机器人会推荐附近三家步行可达的"
        "咖啡馆、餐厅和酒吧。语言简洁具体，像当地朋友的口吻。不用套话和最高级形容，不用表情符号，"
        "不用 Markdown。不得编造：只使用输入数据中的事实。城市名称必须与输入完全一致，一个字都不能改。"
        "只输出严格的 JSON，不要解释。"
    ),
}

DISH_ZH_SYSTEM = (
    "Ты переводишь кулинарные карточки блюд для китайскоязычной страницы сайта (упрощённые "
    "иероглифы). Названия блюд передавай узнаваемо: там, где в китайской кухне есть устоявшееся "
    "название похожего блюда или известная транскрипция (напр. «越南河粉 phở», «越南面包 bánh mì»), "
    "используй её; для местного диалектного названия давай иероглифы/пиньинь по смыслу из описания. "
    "Не выдумывай факты. Ответ — строгий JSON без пояснений."
)


def guide_user(lang: str, city_name: str, country: str, dishes: list[dict[str, Any]]) -> str:
    """Промпт генерации гайда города: только данные репозитория (город, страна, блюда)."""
    dish_lines = []
    for d in dishes:
        dish_lines.append(
            "- {title} | local: {loc} | desc: {desc} | how_to_eat: {tip}".format(
                title=d.get("title_ru") if lang == "ru" else d.get("title_en") or d.get("title_ru"),
                loc=d.get("title_local", ""),
                desc=d.get("short_desc_en") or d.get("short_desc", ""),
                tip=d.get("how_to_eat_en") or d.get("how_to_eat", ""),
            )
        )
    return (
        "Город: {city} ({country}). Язык ответа: {lang_name}.\n"
        "Блюда (проверенный словарь проекта):\n{dishes}\n\n"
        "Верни JSON:\n"
        '{{"intro": "2-3 предложения о еде в этом городе на основе списка блюд (без выдумок '
        'о достопримечательностях)",\n'
        '  "meta_title": "заголовок до 60 знаков с названием города",\n'
        '  "meta_description": "описание до 155 знаков, конкретное, с названием города",\n'
        '  "faq": [{{"q": "...", "a": "..."}}, {{"q": "...", "a": "..."}}, {{"q": "...", "a": "..."}}]}}\n'
        "FAQ — 3 практических вопроса туриста про еду в этом городе; ответы до 2 предложений, "
        "только то, что следует из данных."
    ).format(
        city=city_name,
        country=country,
        lang_name={"ru": "русский", "en": "English", "zh": "简体中文"}[lang],
        dishes="\n".join(dish_lines),
    )


def guide_check(data: Any, lang: str = "ru") -> list[str]:
    """Проверка ответа генератора гайда; пороги длины зависят от языка (иероглифы компактнее букв).
    (формат — как у bot/services/specialties.py::validate)"""
    if not isinstance(data, dict):
        return ["ожидался объект"]
    errs: list[str] = []
    limits = {
        "intro": (50, 600) if lang == "zh" else (80, 600),
        "meta_title": (6, 70) if lang == "zh" else (15, 70),
        "meta_description": (20, 170) if lang == "zh" else (70, 170),
        "faq_a": (12, 400) if lang == "zh" else (20, 400),
    }
    intro = data.get("intro")
    lo, hi = limits["intro"]
    if not isinstance(intro, str) or not lo <= len(intro.strip()) <= hi:
        errs.append(f"intro: {lo}–{hi} знаков")
    for key in ("meta_title", "meta_description"):
        v = data.get(key)
        lo, hi = limits[key]
        if not isinstance(v, str) or not lo <= len(v.strip()) <= hi:
            errs.append(f"{key}: {lo}–{hi} знаков")
    faq = data.get("faq")
    if not isinstance(faq, list) or not 1 <= len(faq) <= 5:
        return errs + ["faq: от 1 до 5"]
    lo, hi = limits["faq_a"]
    for i, item in enumerate(faq):
        if not isinstance(item, dict) or not isinstance(item.get("q"), str) or not isinstance(item.get("a"), str):
            errs.append(f"faq[{i}]: нужны строки q и a")
            continue
        if not item["q"].strip() or not lo <= len(item["a"].strip()) <= hi:
            errs.append(f"faq[{i}]: пустой вопрос или ответ вне {lo}–{hi} знаков")
    return errs


def dish_zh_user(dishes: list[dict[str, Any]]) -> str:
    """Промпт перевода карточек блюд на китайский; вход — поля из specialties.json."""
    lines = []
    for d in dishes:
        lines.append(
            "- id: {id} | title_en: {ten} | title_local: {loc} | desc_en: {desc} | tip_en: {tip}".format(
                id=d.get("id", ""),
                ten=d.get("title_en") or d.get("title_ru", ""),
                loc=d.get("title_local", ""),
                desc=d.get("short_desc_en") or d.get("short_desc", ""),
                tip=d.get("how_to_eat_en") or d.get("how_to_eat", ""),
            )
        )
    return (
        "Переведи карточки блюд на китайский (упрощённые иероглифы).\n"
        + "\n".join(lines)
        + "\n\nВерни JSON — массив объектов:\n"
        '[{"id": "<id из входа>", "title_zh": "<название блюда по-китайски>", '
        '"short_desc_zh": "<1–2 предложения>", "how_to_eat_zh": "<1 предложение>"}]'
    )


def dish_zh_check(data: Any) -> list[str]:
    if not isinstance(data, list) or not data:
        return ["ожидался непустой массив"]
    errs: list[str] = []
    for i, item in enumerate(data):
        if not isinstance(item, dict):
            errs.append(f"[{i}]: ожидался объект")
            continue
        for key in ("id", "title_zh", "short_desc_zh", "how_to_eat_zh"):
            v = item.get(key)
            if not isinstance(v, str) or not v.strip():
                errs.append(f"[{i}].{key}: обязательная строка")
    return errs


DISH_PAGE_SYSTEM = {
    "ru": (
        "Ты редактор кулинарного гида по региональной кухне Юго-Восточной Азии (NearbyNinja). "
        "Пишешь самостоятельную страницу об одном блюде на основе проверенных фактов из входа. "
        "Не выдумывай цены, конкретные адреса ресторанов или неподтверждённые факты. Верни строгий JSON."
    ),
    "en": (
        "You are an editor of a regional food guide for Southeast Asia (NearbyNinja). "
        "Write a standalone dish guide strictly grounded in the provided verified facts. "
        "Do not invent prices, specific restaurant addresses, or unverified claims. Return strict JSON."
    ),
    "zh": (
        "你是东南亚地方美食指南（NearbyNinja）的编辑。请严格依据提供的核实信息撰写单道菜品的独立介绍页面（简体中文）。"
        "不要编造价格、具体餐厅地址或未经核实的说法。只返回严格 JSON。"
    ),
}


def dish_page_user(lang: str, city_name: str, country: str, dish: dict[str, Any]) -> str:
    """Промпт генерации самостоятельной страницы блюда (site/generated/dishes/<lang>/<dish_id>.json)."""
    return (
        f"Язык ответа: {lang}\n"
        f"Город: {city_name} ({country})\n"
        f"id: {dish['id']} | local: {dish.get('title_local', '')} | ascii: {dish.get('title_ascii', '')}\n"
        f"locality_type: {dish.get('locality_type', 'city_specialty')}\n"
        f"title_ru: {dish.get('title_ru', '')} | title_en: {dish.get('title_en', '')}\n"
        f"desc_ru: {dish.get('short_desc', '')}\n"
        f"desc_en: {dish.get('short_desc_en', '')}\n"
        f"how_to_eat_ru: {dish.get('how_to_eat', '')}\n"
        f"how_to_eat_en: {dish.get('how_to_eat_en', '')}\n"
        f"tokens: {', '.join(dish.get('search_tokens') or ())}\n\n"
        "Верни JSON-объект со следующими ключами (без лишних ключей):\n"
        '{"dish_name": "...", "h1": "...", "meta_title": "...", "meta_description": "...", '
        '"summary": "2–3 предложения прямого ответа в первом абзаце", '
        '"origin": "3–4 предложения о региональном происхождении и роли блюда в городе", '
        '"ingredients": "3–4 предложения о составе, бульоне/соусе и подаче", '
        '"how_to_eat": "3–4 предложения практической инструкции как едят местные", '
        '"comparison": "3–4 предложения чем отличается от похожих блюд", '
        '"faq": [{"q": "...", "a": "..."}, {"q": "...", "a": "..."}, {"q": "...", "a": "..."}]}'
    )


def dish_page_check(data: Any, lang: str) -> list[str]:
    if not isinstance(data, dict):
        return ["ожидался JSON-объект"]
    errs: list[str] = []
    title_hi = 40 if lang == "zh" else 65
    desc_lo = 20 if lang == "zh" else 70
    dn = str(data.get("dish_name") or "").strip()
    if len(dn) < 2:
        errs.append("dish_name: слишком короткое название")
    for key in ("h1", "summary", "origin", "ingredients", "how_to_eat", "comparison"):
        v = data.get(key)
        if not isinstance(v, str) or len(v.strip()) < 10:
            errs.append(f"{key}: слишком короткая или пустая строка")
    mt = str(data.get("meta_title") or "").strip()
    md = str(data.get("meta_description") or "").strip()
    if not (4 <= len(mt) <= title_hi):
        errs.append(f"meta_title: 4–{title_hi} знаков")
    if not (desc_lo <= len(md) <= 160):
        errs.append(f"meta_description: {desc_lo}–160 знаков")
    faq = data.get("faq")
    if not isinstance(faq, list) or not 2 <= len(faq) <= 5:
        return errs + ["faq: 2–5 вопросов"]
    for i, item in enumerate(faq):
        if not isinstance(item, dict) or not str(item.get("q", "")).strip() or not str(item.get("a", "")).strip():
            errs.append(f"faq[{i}]: нужны непустые q и a")
    return errs

