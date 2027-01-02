"""Пост про гайд города для Telegram-канала: ru + en, без LLM ($0), текст из кэша гайдов и словаря.

    python -m scripts.guide_post [--city hanoi] [--dry-run]

Город по умолчанию — по неделе (ротация по всем городам с гайдами ru+en), поэтому состояние
хранить не нужно. Режим доставки — approval: черновик приходит админу в личку бота с кнопками
«✅ Опубликовать в канал» / «❌ Отклонить» (обработчик ann:ok/ann:no — bot/handlers/account_handlers.py,
публикует ровно показанный текст). Окружение: TELEGRAM_BOT_TOKEN, ADMIN_ID.
"""

import argparse
import html
import os
import sys
from datetime import date
from typing import Any
from urllib.parse import quote

import httpx

from scripts.ai.announce import deliver
from scripts.ai.llm import LLMError
from seo import generated
from seo.config import Config, load

DISHES_IN_POST = 3
MAX_POST = 3500  # лимит Telegram — 4096 знаков

LABELS = {
    "ru": {"flag": "🇷🇺", "try": "Что попробовать:", "guide": "Полный гайд на сайте", "bot": "Найти рядом в боте"},
    "en": {"flag": "🇬🇧", "try": "What to try:", "guide": "Full guide on the site", "bot": "Find nearby in the bot"},
}


def pick_city(cfg: Config, forced: str | None, today: date) -> str:
    ready = sorted(c.id for c in cfg.cities if all(generated.load(lang, c.id) for lang in ("ru", "en")))
    if not ready:
        raise LLMError("нет городов с готовыми гайдами ru+en (python -m seo generate)")
    if forced:
        if forced not in ready:
            raise LLMError(f"город {forced} без гайдов ru+en; доступны: {', '.join(ready)}")
        return forced
    return ready[(today.toordinal() // 7) % len(ready)]


def part(cfg: Config, city_id: str, lang: str) -> str:
    guide: dict[str, Any] = generated.load(lang, city_id) or {}
    city = next(c for c in cfg.cities if c.id == city_id)
    key = "title_ru" if lang == "ru" else "title_en"
    dishes = [str(d.get(key) or d.get("title_ru") or "").strip() for d in city.dishes[:DISHES_IN_POST]]
    lb = LABELS[lang]
    guide_url = cfg.url(f"{lang}/guide/{city_id}.html")
    bot_url = f"https://t.me/{cfg.bot_username}?start={quote('site_ch_' + city_id)}"
    lines = [
        f"{lb['flag']} <b>{html.escape(str(guide.get('meta_title') or city.name(lang)), quote=False)}</b>",
        html.escape(str(guide.get("intro", "")).strip(), quote=False),
        "",
        f"🍜 {lb['try']}",
        *[f"• {html.escape(d, quote=False)}" for d in dishes if d],
        "",
        f'📖 <a href="{guide_url}">{lb["guide"]}</a>',
        f'📍 <a href="{bot_url}">{lb["bot"]}</a>',
    ]
    return "\n".join(lines)


def compose(cfg: Config, city_id: str) -> str:
    text = part(cfg, city_id, "ru") + "\n\n———\n\n" + part(cfg, city_id, "en")
    if len(text) > MAX_POST:
        raise LLMError(f"пост длиннее {MAX_POST} знаков ({len(text)})")
    return text


def main(argv: list[str] | None = None, http: httpx.Client | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--city", default=os.environ.get("CITY") or None, help="id города (по умолчанию — ротация по неделе)"
    )
    ap.add_argument("--dry-run", action="store_true", default=os.environ.get("DRY_RUN") == "true")
    args = ap.parse_args(argv)
    cfg = load()
    try:
        city_id = pick_city(cfg, args.city, date.today())
        text = compose(cfg, city_id)
    except LLMError as e:
        print(f"::error::{e}")
        return 1
    print(f"город: {city_id}\n\n{text}")
    if args.dry_run:
        return 0
    token, admin = os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("ADMIN_ID", "")
    if not token:
        print("::error::нет TELEGRAM_BOT_TOKEN")
        return 1
    try:
        done = deliver(http or httpx.Client(timeout=30), token, text, "approval", admin, "")
    except LLMError as e:
        print(f"::error::{html.escape(str(e))}")
        return 1
    print(f"::notice::{done}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
