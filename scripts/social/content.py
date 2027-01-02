"""Подбор блюда по ротации и сборка текстов для Threads, Instagram, ВК и Telegram (без LLM, $0 COGS).

Работает только поверх seo.config и стандартной библиотеки — не тянет aiogram/redis/bot.config.
"""

from __future__ import annotations

import html
import re
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from seo.config import SITE_DIR, City, Config, ru_in_city

THREADS_MAX_WEIGHT = 500
THREADS_MAX_LINKS = 5
IG_MAX_CAPTION = 2200
VK_MAX_TEXT = 4000
TG_MAX_CAPTION = 1024
ALT_MAX_LEN = 1000
SUPPORTED_LANGS = ("ru", "en")

DEFAULT_FEATURED_DIR = SITE_DIR / "static" / "featured"

COUNTRY_NAMES_RU = {
    "VN": "Вьетнам",
    "TH": "Таиланд",
    "ID": "Индонезия",
    "LK": "Шри-Ланка",
    "SG": "Сингапур",
    "MY": "Малайзия",
    "KH": "Камбоджа",
    "LA": "Лаос",
    "PH": "Филиппины",
    "JP": "Япония",
    "KR": "Корея",
    "CN": "Китай",
}

COUNTRY_NAMES_EN = {
    "VN": "Vietnam",
    "TH": "Thailand",
    "ID": "Indonesia",
    "LK": "Sri Lanka",
    "SG": "Singapore",
    "MY": "Malaysia",
    "KH": "Cambodia",
    "LA": "Laos",
    "PH": "Philippines",
    "JP": "Japan",
    "KR": "South Korea",
    "CN": "China",
}

_URL_RE = re.compile(r"https?://\S+")
_TAG_STRIP_RE = re.compile(r"[^0-9a-zA-Zа-яА-ЯёЁ]+")
_SOC_PAYLOAD_RE = re.compile(r"^soc_[a-z0-9_]{1,40}$")


class SocialError(RuntimeError):
    """Ошибка подготовки контента или рендера для соцсетей."""


def threads_weighted_len(text: str) -> int:
    """Оценка длины поста Threads с консервативным весом эмодзи по байтам UTF-8."""
    total = 0
    for ch in text:
        cp = ord(ch)
        if cp > 0xFFFF or (0x2600 <= cp <= 0x27BF):
            total += len(ch.encode("utf-8"))
        else:
            total += 1
    return total


def count_links(text: str) -> int:
    """Количество уникальных HTTP(S)-ссылок в тексте (правило Threads: не больше 5)."""
    return len(set(_URL_RE.findall(text)))


def sanitize_topic_tag(tag: str) -> str:
    """Очистка topic_tag для Threads: без точек и амперсандов, не длиннее 50 символов."""
    cleaned = tag.replace(".", " ").replace("&", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:50].strip()


def _hashtag(raw: str) -> str:
    cleaned = _TAG_STRIP_RE.sub("", raw.lower())
    return f"#{cleaned}" if cleaned else ""


def _trim_text(text: str, limit: int) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if limit <= 0:
        return ""
    if len(clean) <= limit:
        return clean
    if limit == 1:
        return "…"
    cut = clean[: limit - 1].rsplit(" ", 1)[0].strip()
    if len(cut) < limit // 2:
        cut = clean[: limit - 1].strip()
    return cut.rstrip(" ,;:-") + "…"


def _trim_weighted(text: str, limit: int) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if limit <= 0:
        return ""
    if threads_weighted_len(clean) <= limit:
        return clean
    words = clean.split(" ")
    kept: list[str] = []
    for word in words:
        candidate = " ".join([*kept, word])
        if threads_weighted_len(candidate + "…") > limit:
            break
        kept.append(word)
    if kept:
        return " ".join(kept).rstrip(" ,;:-") + "…"
    out = ""
    for ch in clean:
        if threads_weighted_len(out + ch + "…") > limit:
            break
        out += ch
    return out.rstrip() + "…" if out else ""


def _country_name(code: str, lang: str) -> str:
    table = COUNTRY_NAMES_RU if lang == "ru" else COUNTRY_NAMES_EN
    return table.get(code.upper(), code.upper())


def _safe_slug(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9_]+", "_", raw.lower()).strip("_")
    return slug or "city"


def bot_start_url(bot_username: str, platform_code: str, city_id: str) -> str:
    """Формирует deep-link с меткой вида soc_th_hanoi (соответствует фильтру в user_handlers.py)."""
    prefix = f"soc_{_safe_slug(platform_code)}_"
    max_city = 44 - len(prefix)  # len("soc_") == 4, хвост <= 40 → всего <= 44
    city_part = _safe_slug(city_id)[:max_city].rstrip("_")
    payload = f"{prefix}{city_part}"
    if not _SOC_PAYLOAD_RE.fullmatch(payload):
        payload = f"soc_{_safe_slug(platform_code)[:10]}"
    return f"https://t.me/{bot_username}?start={quote(payload, safe='_')}"


def eligible_dishes(cfg: Config, *, require_image: bool = True) -> list[tuple[City, dict[str, Any]]]:
    """Все вычитанные блюда (опционально только с заполненным image.url), стабильно отсортированные."""
    pool: list[tuple[City, dict[str, Any]]] = []
    for city in sorted(cfg.cities, key=lambda c: c.id):
        for dish in sorted(city.dishes, key=lambda d: str(d.get("id", ""))):
            if require_image:
                img = dish.get("image") or {}
                if not (isinstance(img, dict) and str(img.get("url") or "").strip()):
                    continue
            pool.append((city, dish))
    return pool


def pick_dish(
    cfg: Config,
    *,
    dish_ref: str | None = None,
    city_id: str | None = None,
    today: date | None = None,
    interval_days: int = 3,
    require_image: bool = True,
) -> tuple[City, dict[str, Any]]:
    """Выбирает блюдо: явно по city_id:dish_id / dish_id либо по ротации от даты."""
    ref = (dish_ref or "").strip()
    if ref:
        all_dishes = eligible_dishes(cfg, require_image=False)
        if ":" in ref:
            want_city, want_dish = (part.strip() for part in ref.split(":", 1))
            for city, dish in all_dishes:
                if city.id == want_city and str(dish.get("id", "")) == want_dish:
                    return city, dish
            raise SocialError(f"блюдо {ref!r} не найдено среди verified-блюд")
        matches = [(c, d) for c, d in all_dishes if str(d.get("id", "")) == ref]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            opts = ", ".join(f"{c.id}:{d['id']}" for c, d in matches)
            raise SocialError(f"неоднозначный id {ref!r}; укажите city:dish ({opts})")
        raise SocialError(f"блюдо {ref!r} не найдено среди verified-блюд")

    pool = eligible_dishes(cfg, require_image=require_image)
    if city_id:
        want = city_id.strip()
        pool = [(c, d) for c, d in pool if c.id == want]
        if not pool:
            raise SocialError(f"для города {want!r} нет подходящих verified-блюд")
    if not pool:
        raise SocialError("нет подходящих verified-блюд для публикации")
    day = today or date.today()
    step = max(1, int(interval_days))
    return pool[(day.toordinal() // step) % len(pool)]


@dataclass(frozen=True)
class PostBundle:
    """Готовый пакет текстов и метаданных для одного блюда на одном языке."""

    lang: str
    city_id: str
    city_name: str
    country_code: str
    country_name: str
    dish_id: str
    dish_title: str
    title_local: str
    short_desc: str
    how_to_eat: str
    image_url: str
    image_author: str
    image_license: str
    image_source_url: str
    local_photo_path: str | None
    guide_url: str
    bot_username: str
    site_url: str
    brand: str
    threads_text: str
    threads_topic: str
    instagram_caption: str
    vk_text: str
    vk_link: str
    telegram_html: str
    alt_texts: tuple[str, str, str]

    @property
    def rel_dir(self) -> str:
        return f"{self.lang}/{self.city_id}/{self.dish_id}"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["alt_texts"] = list(self.alt_texts)
        data["rel_dir"] = self.rel_dir
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PostBundle:
        alts = tuple(str(x) for x in data["alt_texts"][:3])
        if len(alts) != 3:
            raise SocialError("в манифесте должно быть ровно 3 alt_texts")
        return cls(
            lang=str(data["lang"]),
            city_id=str(data["city_id"]),
            city_name=str(data["city_name"]),
            country_code=str(data["country_code"]),
            country_name=str(data["country_name"]),
            dish_id=str(data["dish_id"]),
            dish_title=str(data["dish_title"]),
            title_local=str(data["title_local"]),
            short_desc=str(data["short_desc"]),
            how_to_eat=str(data["how_to_eat"]),
            image_url=str(data.get("image_url", "")),
            image_author=str(data.get("image_author", "")),
            image_license=str(data.get("image_license", "")),
            image_source_url=str(data.get("image_source_url", "")),
            local_photo_path=str(data["local_photo_path"]) if data.get("local_photo_path") else None,
            guide_url=str(data["guide_url"]),
            bot_username=str(data["bot_username"]),
            site_url=str(data["site_url"]),
            brand=str(data["brand"]),
            threads_text=str(data["threads_text"]),
            threads_topic=str(data["threads_topic"]),
            instagram_caption=str(data["instagram_caption"]),
            vk_text=str(data["vk_text"]),
            vk_link=str(data["vk_link"]),
            telegram_html=str(data["telegram_html"]),
            alt_texts=(alts[0], alts[1], alts[2]),
        )


def _site_host(site_url: str) -> str:
    return urlsplit(site_url).netloc or site_url.replace("https://", "").rstrip("/")


def _compose_threads(
    *,
    lang: str,
    hook: str,
    desc: str,
    tip: str,
    guide_url: str,
    bot_url: str,
    attribution: str,
) -> str:
    tail_lines = [guide_url, bot_url]
    if attribution:
        tail_lines.append(attribution)
    tail = "\n".join(tail_lines)
    label_tip = "Как есть: " if lang == "ru" else "Tip: "

    parts = [hook]
    if desc:
        parts.append(desc)
    if tip:
        parts.append(f"{label_tip}{tip}")
    body = "\n\n".join(parts)
    candidate = f"{body}\n\n{tail}"
    if threads_weighted_len(candidate) <= THREADS_MAX_WEIGHT:
        return candidate

    # Ужимаем описание и совет, не трогая заголовок, ссылки и атрибуцию.
    overhead = threads_weighted_len(f"{hook}\n\n\n\n{tail}")
    budget = THREADS_MAX_WEIGHT - overhead
    if budget <= 16:
        short_hook = _trim_weighted(hook, max(10, THREADS_MAX_WEIGHT - threads_weighted_len(tail) - 2))
        return f"{short_hook}\n\n{tail}" if short_hook else tail

    if desc and tip:
        desc_budget = int(budget * 0.6)
        tip_budget = budget - desc_budget - len(label_tip) - 2
        trimmed_desc = _trim_weighted(desc, desc_budget)
        trimmed_tip = _trim_weighted(tip, tip_budget) if tip_budget >= 20 else ""
        parts = [hook, trimmed_desc]
        if trimmed_tip:
            parts.append(f"{label_tip}{trimmed_tip}")
    elif desc:
        parts = [hook, _trim_weighted(desc, budget)]
    else:
        parts = [hook, _trim_weighted(f"{label_tip}{tip}", budget)]
    result = "\n\n".join(p for p in parts if p) + f"\n\n{tail}"
    if threads_weighted_len(result) > THREADS_MAX_WEIGHT:
        # Крайний случай с большим количеством эмодзи в заголовке.
        safe_hook = _trim_weighted(hook, max(10, THREADS_MAX_WEIGHT - threads_weighted_len(tail) - 2))
        result = f"{safe_hook}\n\n{tail}"
    return result


def _compose_telegram(
    *,
    lang: str,
    title: str,
    title_local: str,
    city_name: str,
    desc: str,
    tip: str,
    guide_url: str,
    bot_url: str,
    attribution: str,
) -> str:
    esc = lambda s: html.escape(s, quote=False)  # noqa: E731
    if lang == "ru":
        tip_lbl = "Как есть:"
        guide_lbl = "Полный гайд"
        bot_lbl = "Найти рядом в боте"
    else:
        tip_lbl = "How to eat:"
        guide_lbl = "Full guide"
        bot_lbl = "Find nearby in bot"

    header = f"🍜 <b>{esc(title)}</b> — {esc(city_name)}"
    if title_local and title_local.lower() != title.lower():
        header += f"\n<i>{esc(title_local)}</i>"

    links_block = f'📖 <a href="{esc(guide_url)}">{guide_lbl}</a> · 📍 <a href="{esc(bot_url)}">{bot_lbl}</a>'
    if attribution:
        links_block += f"\n{esc(attribution)}"

    def render(d: str, t: str) -> str:
        blocks = [header]
        if d:
            blocks.append(esc(d))
        if t:
            blocks.append(f"<b>{tip_lbl}</b> {esc(t)}")
        blocks.append(links_block)
        return "\n\n".join(blocks)

    text = render(desc, tip)
    if len(text) <= TG_MAX_CAPTION:
        return text

    # Подрезаем текст с запасом на HTML-сущности (&amp;, &lt;, &gt;).
    d_lim = min(len(desc), 280)
    t_lim = min(len(tip), 180)
    while d_lim >= 0 or t_lim >= 0:
        d_val = _trim_text(desc, d_lim) if desc and d_lim > 20 else ""
        t_val = _trim_text(tip, t_lim) if tip and t_lim > 20 else ""
        candidate = render(d_val, t_val)
        if len(candidate) <= TG_MAX_CAPTION:
            return candidate
        d_lim -= 40
        t_lim -= 30
    return render("", "")


def _build_hashtags(city: City, country_name: str, dish: dict[str, Any], lang: str) -> list[str]:
    tags: list[str] = []
    if lang == "ru":
        candidates = [
            f"еда{city.name_ru}",
            city.name_ru,
            country_name,
            f"чтопопробовать{country_name}",
            "местнаякухня",
            "путешествия",
            city.name_en,
            "nearbyninja",
        ]
    else:
        candidates = [
            f"{city.name_en}food",
            city.name_en,
            f"{country_name}food",
            country_name,
            "localfood",
            "streetfood",
            "foodie",
            "nearbyninja",
        ]
    for raw in candidates:
        tag = _hashtag(raw)
        if tag and tag not in tags:
            tags.append(tag)
    for ctag in dish.get("cuisine_tags") or []:
        if len(tags) >= 8:
            break
        tag = _hashtag(str(ctag))
        if tag and tag not in tags:
            tags.append(tag)
    return tags[:8]


def build_bundle(
    cfg: Config,
    city: City,
    dish: dict[str, Any],
    *,
    lang: str = "ru",
    featured_dir: Path | None = None,
) -> PostBundle:
    """Собирает PostBundle для указанных города, блюда и языка (ru или en)."""
    if lang not in SUPPORTED_LANGS:
        raise SocialError(f"неподдерживаемый язык {lang!r}; доступны: {', '.join(SUPPORTED_LANGS)}")

    dish_id = str(dish.get("id") or "").strip()
    if not dish_id:
        raise SocialError("у блюда отсутствует id")

    city_name = city.name(lang)
    country_code = city.country_code.upper()
    country_name = _country_name(country_code, lang)

    title_local = str(dish.get("title_local") or dish.get("title_ascii") or "").strip()
    if lang == "ru":
        dish_title = str(dish.get("title_ru") or title_local).strip()
        short_desc = str(dish.get("short_desc") or "").strip()
        how_to_eat = str(dish.get("how_to_eat") or "").strip()
        hook = f"{dish_title} — что попробовать {ru_in_city(city.name_ru)}"
        topic = sanitize_topic_tag(f"Еда {ru_in_city(city.name_ru)}")
    else:
        dish_title = str(dish.get("title_en") or title_local or dish.get("title_ru") or "").strip()
        short_desc = str(dish.get("short_desc_en") or dish.get("short_desc") or "").strip()
        how_to_eat = str(dish.get("how_to_eat_en") or dish.get("how_to_eat") or "").strip()
        hook = f"{dish_title} — must-try in {city.name_en}"
        topic = sanitize_topic_tag(f"{city.name_en} Food")

    img_meta = dish.get("image") if isinstance(dish.get("image"), dict) else {}
    image_url = str(img_meta.get("url") or "").strip()
    image_author = str(img_meta.get("author") or "").strip()
    image_license = str(img_meta.get("license") or "").strip()
    image_source_url = str(img_meta.get("source_url") or "").strip()

    fdir = featured_dir if featured_dir is not None else DEFAULT_FEATURED_DIR
    candidate_local = fdir / f"{dish_id}.jpg"
    local_photo_path = str(candidate_local) if candidate_local.is_file() else None

    if image_author and image_license:
        attribution = (
            f"Фото: {image_author} ({image_license})" if lang == "ru" else f"Photo: {image_author} ({image_license})"
        )
    else:
        attribution = ""

    guide_url = cfg.url(f"{lang}/guide/{city.id}.html")
    host = _site_host(cfg.site_url)
    th_bot = bot_start_url(cfg.bot_username, "th", city.id)
    vk_bot = bot_start_url(cfg.bot_username, "vk", city.id)
    tg_bot = bot_start_url(cfg.bot_username, "tg", city.id)

    threads_text = _compose_threads(
        lang=lang,
        hook=hook,
        desc=short_desc,
        tip=how_to_eat,
        guide_url=guide_url,
        bot_url=th_bot,
        attribution=attribution,
    )

    hashtags = _build_hashtags(city, country_name, dish, lang)
    if lang == "ru":
        ig_lines = [
            f"🍜 {hook}",
            *([f"На вывеске и в меню: {title_local}"] if title_local else []),
            "",
            short_desc,
            *(["", f"Как есть: {how_to_eat}"] if how_to_eat else []),
            "",
            f"📍 Найти 3 места рядом в Telegram: @{cfg.bot_username}",
            f"📖 Полный гайд по городу: {host}",
            *(["", attribution] if attribution else []),
            "",
            " ".join(hashtags),
        ]
        vk_lines = [
            f"🍜 {hook}",
            *([f"В меню ищите: {title_local}"] if title_local else []),
            "",
            short_desc,
            *(["", f"Как есть: {how_to_eat}"] if how_to_eat else []),
            "",
            f"📍 Найти рядом в боте: {vk_bot}",
            f"📖 Полный гайд: {guide_url}",
            *(["", attribution] if attribution else []),
            "",
            " ".join(hashtags[:5]),
        ]
        alt_texts = (
            _trim_text(f"{dish_title} ({title_local}) — местное блюдо, {city_name}, {country_name}", ALT_MAX_LEN),
            _trim_text(f"Карточка блюда {dish_title}: {short_desc} {how_to_eat}", ALT_MAX_LEN),
            _trim_text(f"Как найти {dish_title} рядом через Telegram-бот @{cfg.bot_username}", ALT_MAX_LEN),
        )
    else:
        ig_lines = [
            f"🍜 {hook}",
            *([f"Local name: {title_local}"] if title_local else []),
            "",
            short_desc,
            *(["", f"How to eat: {how_to_eat}"] if how_to_eat else []),
            "",
            f"📍 Find 3 places nearby on Telegram: @{cfg.bot_username}",
            f"📖 Full city food guide: {host}",
            *(["", attribution] if attribution else []),
            "",
            " ".join(hashtags),
        ]
        vk_lines = [
            f"🍜 {hook}",
            *([f"Local name: {title_local}"] if title_local else []),
            "",
            short_desc,
            *(["", f"How to eat: {how_to_eat}"] if how_to_eat else []),
            "",
            f"📍 Find nearby in the bot: {vk_bot}",
            f"📖 Full guide: {guide_url}",
            *(["", attribution] if attribution else []),
            "",
            " ".join(hashtags[:5]),
        ]
        alt_texts = (
            _trim_text(f"{dish_title} ({title_local}) — local specialty in {city_name}, {country_name}", ALT_MAX_LEN),
            _trim_text(f"Dish guide for {dish_title}: {short_desc} {how_to_eat}", ALT_MAX_LEN),
            _trim_text(f"How to find {dish_title} nearby with Telegram bot @{cfg.bot_username}", ALT_MAX_LEN),
        )

    instagram_caption = (
        _trim_text("\n".join(ig_lines), IG_MAX_CAPTION)
        if len("\n".join(ig_lines)) > IG_MAX_CAPTION
        else "\n".join(ig_lines)
    )
    vk_text = (
        _trim_text("\n".join(vk_lines), VK_MAX_TEXT) if len("\n".join(vk_lines)) > VK_MAX_TEXT else "\n".join(vk_lines)
    )
    telegram_html = _compose_telegram(
        lang=lang,
        title=dish_title,
        title_local=title_local,
        city_name=city_name,
        desc=short_desc,
        tip=how_to_eat,
        guide_url=guide_url,
        bot_url=tg_bot,
        attribution=attribution,
    )

    return PostBundle(
        lang=lang,
        city_id=city.id,
        city_name=city_name,
        country_code=country_code,
        country_name=country_name,
        dish_id=dish_id,
        dish_title=dish_title,
        title_local=title_local,
        short_desc=short_desc,
        how_to_eat=how_to_eat,
        image_url=image_url,
        image_author=image_author,
        image_license=image_license,
        image_source_url=image_source_url,
        local_photo_path=local_photo_path,
        guide_url=guide_url,
        bot_username=cfg.bot_username,
        site_url=cfg.site_url,
        brand=cfg.brand,
        threads_text=threads_text,
        threads_topic=topic,
        instagram_caption=instagram_caption,
        vk_text=vk_text,
        vk_link=guide_url,
        telegram_html=telegram_html,
        alt_texts=alt_texts,
    )
