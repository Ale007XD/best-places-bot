# bot/utils/links.py
"""Ссылки на карту и «поделиться»."""

import re
from typing import Any
from urllib.parse import quote, quote_plus

from bot.config import settings
from bot.services.translator import get_string

_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_HAS_DIGIT = re.compile(r"\d")


def site_url(lang: str, page: str) -> str:
    """Страница сайта проекта на языке пользователя (ru → ru, остальные → en); пусто, если SITE_URL не задан."""
    base = (settings.SITE_URL or "").rstrip("/")
    return f"{base}/{'ru' if lang == 'ru' else 'en'}/{page}.html" if base else ""


def map_url(place: dict[str, Any]) -> str:
    """
    Ссылка на Google Maps.

    Радиуса или границ в Google Maps URL нет (только query/query_place_id), а `/@lat,lon,z`
    задаёт лишь центр карты: если по тексту ничего не нашлось рядом, Google ищет по всему
    миру («тёзка в Китае»). Поэтому:
    • есть название и адрес с номером дома или городом → поиск по тексту с центром на месте
      (откроется карточка заведения);
    • безымянное место, место без адреса, улица без номера дома и города, либо иероглифы
      (главный источник тёзок) → по координатам: точный пин без тёзок.
    """
    unnamed = bool(place.get("unnamed"))
    name = "" if unnamed else str(place.get("name") or "").strip()
    addr = str(place.get("vicinity") or "").strip()
    locality = str(place.get("locality") or "").strip()
    lat, lon = place.get("lat"), place.get("lon")

    parts = [x for x in (name, addr) if x]
    if locality and locality.casefold() not in addr.casefold():
        parts.append(locality)
    q = ", ".join(parts)

    if lat is None or lon is None:
        return f"https://www.google.com/maps/search/?api=1&query={quote_plus(q)}"
    has_precise_addr = bool(addr) and (bool(_HAS_DIGIT.search(addr)) or bool(locality))
    if not name or not has_precise_addr or _CJK.search(name):
        return f"https://www.google.com/maps/search/?api=1&query={lat},{lon}"
    return f"https://www.google.com/maps/search/{quote(q, safe='')}/@{lat},{lon},18z"


def share_url(place: dict[str, Any], ref_link: str, lang_code: str) -> str:
    """t.me/share/url — открывает выбор получателя; в тексте название, адрес и ссылка на бота."""
    text = (
        get_string("share_text", lang=lang_code)
        .format(
            name=place.get("name") or "—",
            address=place.get("vicinity") or "",
            link=ref_link,
        )
        .rstrip(": ")
    )
    return f"https://t.me/share/url?url={quote(map_url(place), safe='')}&text={quote(text, safe='')}"
