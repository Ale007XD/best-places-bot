"""Конфигурация SEO-движка: читает site/config.json (сайт), определяет языки, пути и города с гайдами.

Города берутся из bot/data/specialties.json тем же правилом, что и в scripts/build_site.py:
на сайт идут только города с вычитанными блюдами (verified=true) — непроверенное публично
не показывается. Данные пользователя в SEO-конвейер не попадают никогда, только контент репозитория.
"""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SITE_DIR = ROOT / "site"
GENERATED_DIR = SITE_DIR / "generated"
SPECIALTIES_PATH = ROOT / "bot" / "data" / "specialties.json"

BASE_LANGS = ("ru", "en")  # язык сайта у build_site.py
EXTRA_LANGS = ("zh",)      # добавляется SEO-движком, если есть site/content/zh.json
OG_LOCALES = {"ru": "ru_RU", "en": "en_US", "zh": "zh_CN"}
LANG_NAMES = {"ru": "Русский", "en": "English", "zh": "中文"}

# Китайские названия городов (в specialties.json поля name_zh нет, а валидатор его не примет).
# Новые города без записи в карте останутся с name_en — аудита не ломают, но стоит добавить.
ZH_CITY_NAMES = {
    "nha_trang": "芽庄",
    "hanoi": "河内",
    "ho_chi_minh": "胡志明市",
    "da_nang": "岘港",
    "phan_rang": "潘朗",
    "bangkok": "曼谷",
    "da_lat": "大叻",
    "phuket": "普吉岛",
    "chiang_mai": "清迈",
    "hoi_an": "会安",
    "pattaya": "芭堤雅",
    "phu_quoc": "富国岛",
    "phan_thiet": "潘切",
    "hue": "顺化",
    "koh_samui": "苏梅岛",
    "krabi": "甲米",
    "bali": "巴厘岛",
    "singapore": "新加坡",
    "kuala_lumpur": "吉隆坡",
    "penang": "槟城",
}


@dataclass(frozen=True)
class City:
    """Город из словаря специалитетов, пригодный для сайта (есть вычитанные блюда)."""

    id: str
    name_ru: str
    name_en: str
    country_code: str
    dishes: list[dict[str, Any]] = field(default_factory=list)
    center_lat: float = 0.0
    center_lon: float = 0.0
    radius_km: float = 15.0

    @property
    def name_zh(self) -> str:
        return ZH_CITY_NAMES.get(self.id, self.name_en)

    def name(self, lang: str) -> str:
        """Название города на языке страницы (ru: как в словаре; zh: иероглифы)."""
        if lang == "ru":
            return self.name_ru
        if lang == "zh":
            return self.name_zh
        return self.name_en


@dataclass(frozen=True)
class Config:
    """Всё, что нужно модулям движка. Аналог Site из scripts/build_site.py, но без рендера."""

    brand: str
    bot_username: str
    site_url: str  # без хвостового /
    repo_url: str
    channel_url: str = ""
    chat_url: str = ""
    support_url: str = ""
    web_endpoint: str = ""
    langs: tuple[str, ...] = BASE_LANGS
    cities: tuple[City, ...] = ()

    @property
    def base(self) -> str:
        return self.site_url

    def content(self, lang: str) -> dict[str, Any]:
        return json.loads((SITE_DIR / "content" / f"{lang}.json").read_text(encoding="utf-8"))

    def url(self, path: str) -> str:
        return f"{self.site_url}/{path.lstrip('/')}"


# Явный словарь предложного падежа и предлога («в» / «на» для островов) для городов словаря;
# для неизвестных будущих городов остаётся суффиксный fallback.
RU_PREPOSITIONAL = {
    "Нячанг": "Нячанге",
    "Ханой": "Ханое",
    "Хошимин": "Хошимине",
    "Дананг": "Дананге",
    "Фанранг": "Фанранге",
    "Бангкок": "Бангкоке",
    "Чиангмай": "Чиангмае",
    "Пхукет": "Пхукете",
    "Хойан": "Хойане",
    "Далат": "Далате",
    "Паттайя": "Паттайе",
    "Фукуок": "Фукуоке",
    "Фантьет": "Фантьете",
    "Хюэ": "Хюэ",
    "Ко Самуи": "Ко Самуи",
    "Краби": "Краби",
    "Бали": "Бали",
    "Сингапур": "Сингапуре",
    "Куала-Лумпур": "Куала-Лумпуре",
    "Пенанг": "Пенанге",
}
_RU_NA_CITIES = {"Пхукет", "Фукуок", "Ко Самуи", "Бали", "Пенанг"}
_PREP_SUFFIXES = (("нг", "нге"), ("й", "е"), ("к", "ке"), ("т", "те"), ("н", "не"), ("я", "е"))


def ru_prepositional(name: str) -> str:
    """Предложный падеж русского названия города (Хюэ → Хюэ, Паттайя → Паттайе, Нячанг → Нячанге)."""
    if name in RU_PREPOSITIONAL:
        return RU_PREPOSITIONAL[name]
    low = name.lower()
    for suffix, repl in _PREP_SUFFIXES:
        if low.endswith(suffix):
            return name[: -len(suffix)] + repl
    return name + "е"


def ru_in_city(name: str) -> str:
    """Форма с предлогом «в» или «на» (для островов): Пхукет → «на Пхукете», Хюэ → «в Хюэ»."""
    prep = "на" if name in _RU_NA_CITIES else "в"
    return f"{prep} {ru_prepositional(name)}"


def visible_dishes(city: dict[str, Any]) -> list[dict[str, Any]]:
    """Только verified=true — правило сайта из scripts/build_site.py (непроверенное не публикуем)."""
    return [d for d in city.get("specialties", []) if d.get("verified")]


def load_cities() -> tuple[City, ...]:
    data = json.loads(SPECIALTIES_PATH.read_text(encoding="utf-8"))
    out: list[City] = []
    for cid, c in data.get("cities", {}).items():
        dishes = visible_dishes(c)
        if not dishes:
            continue
        center = c.get("center") or {}
        out.append(
            City(
                id=cid,
                name_ru=str(c.get("name_ru", cid)),
                name_en=str(c.get("name_en", cid)),
                country_code=str(c.get("country_code", "")),
                dishes=dishes,
                center_lat=float(center.get("lat", 0.0)),
                center_lon=float(center.get("lon", 0.0)),
                radius_km=float(c.get("radius_km", 15.0)),
            )
        )
    return tuple(out)


def load() -> Config:
    """Конфиг из site/config.json + языки: ru/en всегда, zh — если есть контент и/или генерация."""
    cfg = json.loads((SITE_DIR / "config.json").read_text(encoding="utf-8"))
    langs = list(BASE_LANGS)
    forced = [x.strip() for x in os.environ.get("SEO_LANGS", "").split(",") if x.strip()]
    for lang in EXTRA_LANGS:
        has_content = (SITE_DIR / "content" / f"{lang}.json").is_file()
        # zh-страницы (лендинг/легалы/гайды) без файла контента собрать нельзя: метки и тексты
        # берутся оттуда; кэш генерации сам по себе язык не активирует
        if has_content or lang in forced:
            langs.append(lang)
    return Config(
        brand=str(cfg["brand"]),
        bot_username=str(cfg["bot_username"]),
        site_url=str(cfg["site_url"]).rstrip("/"),
        repo_url=str(cfg.get("repo_url", "")),
        channel_url=str(cfg.get("channel_url", "")),
        chat_url=str(cfg.get("chat_url", "")),
        support_url=str(cfg.get("support_url", "")),
        web_endpoint=str(cfg.get("web_endpoint", "")).rstrip("/"),
        langs=tuple(langs),
        cities=load_cities(),
    )
