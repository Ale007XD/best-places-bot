"""Кэш AI-контента гайдов: site/generated/guides/<lang>/<city_id>.json. Файлы коммитятся в репозиторий,
поэтому сборка и деплой сайта (GitHub Pages) LLM не вызывают — $0 COGS на деплой, генерация только
по команде. Схема строгая, как у bot/services/specialties.py: лишние ключи — ошибка.

Структура файла:
{
  "city_id": "nha_trang",
  "lang": "zh",
  "generated_at": "2026-12-19",
  "intro": "...",                    # 2–3 предложения от LLM (или шаблон)
  "meta_title": "...", "meta_description": "...",
  "faq": [{"q": "...", "a": "..."}],
  "dishes_zh": {"<dish_id>": {"title": "...", "desc": "...", "tip": "..."}}  # только для zh
}
"""

import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

from seo.config import GENERATED_DIR

_REQUIRED = {"city_id", "lang", "generated_at", "intro", "meta_title", "meta_description", "faq"}
_SLUG = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)*$")


def validate(data: Any) -> list[str]:
    """Проверка файла-кэша; пустой список — файл корректен (стиль specialties.validate)."""
    if not isinstance(data, dict):
        return ["корень: ожидался объект"]
    errs: list[str] = []
    missing = _REQUIRED - set(data)
    if missing:
        errs.append(f"нет ключей {sorted(missing)}")
    extra = set(data) - _REQUIRED - {"dishes_zh"}
    if extra:
        errs.append(f"лишние ключи {sorted(extra)}")
    if not (isinstance(data.get("city_id"), str) and _SLUG.match(data.get("city_id") or "")):
        errs.append("city_id: слаг")
    if data.get("lang") not in ("ru", "en", "zh"):
        errs.append("lang: ru|en|zh")
    if not (isinstance(data.get("faq"), list) and len(data["faq"]) <= 6):
        errs.append("faq: список до 6 вопросов")
        return errs
    for i, item in enumerate(data["faq"]):
        if not isinstance(item, dict) or not isinstance(item.get("q"), str) or not isinstance(item.get("a"), str):
            errs.append(f"faq[{i}]: нужны строки q/a")
    return errs


def path(lang: str, city_id: str) -> Path:
    return GENERATED_DIR / "guides" / lang / f"{city_id}.json"


def load(lang: str, city_id: str) -> dict[str, Any] | None:
    """Загруженный кэш или None; битые файлы не роняют сборку — warning и пропуск."""
    p = path(lang, city_id)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        print(f"warning: {p}: не JSON, пропущен", file=sys.stderr)
        return None
    errs = validate(data)
    if errs:
        print(f"warning: {p}: {'; '.join(errs)}, пропущен", file=sys.stderr)
        return None
    return data


def save(lang: str, city_id: str, data: dict[str, Any]) -> Path:
    """Запись кэша с обязательными полями схемы."""
    out = {
        "city_id": city_id,
        "lang": lang,
        "generated_at": data.get("generated_at") or date.today().isoformat(),
        "intro": data["intro"],
        "meta_title": data["meta_title"],
        "meta_description": data["meta_description"],
        "faq": data.get("faq", []),
    }
    if lang == "zh" and data.get("dishes_zh"):
        out["dishes_zh"] = data["dishes_zh"]
    errs = validate(out)
    if errs:
        raise ValueError(f"{city_id}/{lang}: {'; '.join(errs)}")
    p = path(lang, city_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return p


# --- Кэш отдельных страниц блюд: site/generated/dishes/<lang>/<dish_id>.json ---

_DISH_REQUIRED = {
    "dish_id",
    "city_id",
    "lang",
    "generated_at",
    "dish_name",
    "h1",
    "meta_title",
    "meta_description",
    "summary",
    "origin",
    "ingredients",
    "how_to_eat",
    "comparison",
    "faq",
}


def validate_dish(data: Any) -> list[str]:
    """Проверка кэша отдельной страницы блюда; пустой список — файл корректен."""
    if not isinstance(data, dict):
        return ["корень: ожидался объект"]
    errs: list[str] = []
    missing = _DISH_REQUIRED - set(data)
    if missing:
        errs.append(f"нет ключей {sorted(missing)}")
    extra = set(data) - _DISH_REQUIRED
    if extra:
        errs.append(f"лишние ключи {sorted(extra)}")
    for slug_key in ("dish_id", "city_id"):
        if not (isinstance(data.get(slug_key), str) and _SLUG.match(data.get(slug_key) or "")):
            errs.append(f"{slug_key}: слаг")
    if data.get("lang") not in ("ru", "en", "zh"):
        errs.append("lang: ru|en|zh")
    for text_key in (
        "dish_name",
        "h1",
        "meta_title",
        "meta_description",
        "summary",
        "origin",
        "ingredients",
        "how_to_eat",
        "comparison",
    ):
        val = data.get(text_key)
        if not (isinstance(val, str) and val.strip()):
            errs.append(f"{text_key}: нужна непустая строка")
    if not (isinstance(data.get("faq"), list) and 1 <= len(data["faq"]) <= 6):
        errs.append("faq: список из 1..6 вопросов")
        return errs
    for i, item in enumerate(data["faq"]):
        if not isinstance(item, dict) or not isinstance(item.get("q"), str) or not isinstance(item.get("a"), str):
            errs.append(f"faq[{i}]: нужны строки q/a")
    return errs


def dish_path(lang: str, dish_id: str) -> Path:
    return GENERATED_DIR / "dishes" / lang / f"{dish_id}.json"


def load_dish(lang: str, dish_id: str) -> dict[str, Any] | None:
    """Загруженный кэш страницы блюда или None; битые файлы пропускаются с warning."""
    p = dish_path(lang, dish_id)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        print(f"warning: {p}: не JSON, пропущен", file=sys.stderr)
        return None
    errs = validate_dish(data)
    if errs:
        print(f"warning: {p}: {'; '.join(errs)}, пропущен", file=sys.stderr)
        return None
    return data


def save_dish(lang: str, dish_id: str, data: dict[str, Any]) -> Path:
    """Запись кэша страницы блюда с валидацией схемы."""
    out = {
        "dish_id": dish_id,
        "city_id": data["city_id"],
        "lang": lang,
        "generated_at": data.get("generated_at") or date.today().isoformat(),
        "dish_name": data["dish_name"],
        "h1": data["h1"],
        "meta_title": data["meta_title"],
        "meta_description": data["meta_description"],
        "summary": data["summary"],
        "origin": data["origin"],
        "ingredients": data["ingredients"],
        "how_to_eat": data["how_to_eat"],
        "comparison": data["comparison"],
        "faq": data.get("faq", []),
    }
    errs = validate_dish(out)
    if errs:
        raise ValueError(f"{dish_id}/{lang}: {'; '.join(errs)}")
    p = dish_path(lang, dish_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return p
