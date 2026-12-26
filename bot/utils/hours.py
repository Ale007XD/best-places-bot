# bot/utils/hours.py
"""
Лёгкий парсер OSM-тега `opening_hours` без внешних зависимостей.

Поддерживает основные форматы из OpenStreetMap:
  - "24/7"
  - "07:00-22:00"
  - "Mo-Su 07:00-22:00", "Mo-Fr 08:00-18:00; Sa-Su 09:00-21:00"
  - ночные интервалы через полночь ("Mo-Su 18:00-02:00")
  - списки дней и интервалов ("Mo,We,Fr 10:00-14:00, 17:00-22:00")
  - выходные ("Su off", "Mo-Sa 09:00-22:00; Su off")

Если строка отсутствует или не распознана — возвращает state="unknown" (место никогда не скрывается).
"""

import re
from datetime import datetime, timedelta, timezone
from typing import Literal, NamedTuple

from bot.config import settings
from bot.services.translator import get_string
from bot.utils.textfmt import clean, truncate

HoursState = Literal["open", "closed", "unknown"]

_DAYS = {"mo": 0, "tu": 1, "we": 2, "th": 3, "fr": 4, "sa": 5, "su": 6}
_DAY_TOKEN_RE = re.compile(r"^(mo|tu|we|th|fr|sa|su)(?:-(mo|tu|we|th|fr|sa|su))?$")
_TIME_RANGE_RE = re.compile(r"^(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})$")


class HoursStatus(NamedTuple):
    state: HoursState
    raw: str


def _local_now(tz_offset: float | None = None) -> datetime:
    offset = settings.QUOTA_UTC_OFFSET_HOURS if tz_offset is None else tz_offset
    tz = timezone(timedelta(hours=offset))
    return datetime.now(tz)


def _parse_days(spec: str) -> set[int] | None:
    days: set[int] = set()
    for part in spec.split(","):
        tok = part.strip().lower()
        if not tok:
            continue
        m = _DAY_TOKEN_RE.match(tok)
        if not m:
            return None
        d1 = _DAYS[m.group(1)]
        if m.group(2) is None:
            days.add(d1)
        else:
            d2 = _DAYS[m.group(2)]
            cur = d1
            for _ in range(7):
                days.add(cur)
                if cur == d2:
                    break
                cur = (cur + 1) % 7
    return days or None


def _parse_time_ranges(spec: str) -> list[tuple[int, int]] | None:
    ranges: list[tuple[int, int]] = []
    for part in spec.split(","):
        m = _TIME_RANGE_RE.match(part.strip())
        if not m:
            return None
        h1, m1, h2, m2 = (int(g) for g in m.groups())
        if not (0 <= h1 <= 24 and 0 <= m1 < 60 and 0 <= h2 <= 24 and 0 <= m2 < 60):
            return None
        ranges.append((h1 * 60 + m1, h2 * 60 + m2))
    return ranges or None


def _in_ranges(minute: int, ranges: list[tuple[int, int]], prev_day: bool = False) -> bool:
    for start, end in ranges:
        if start == end:
            return True
        if start < end:
            if not prev_day and start <= minute < end:
                return True
        else:
            # Интервал через полночь (например 18:00-02:00)
            if not prev_day and minute >= start:
                return True
            if prev_day and minute < end:
                return True
    return False


def parse_opening_hours(
    raw: object, now: datetime | None = None, *, tz_offset: float | None = None
) -> HoursStatus:
    """Определяет статус работы (open / closed / unknown) по OSM-строке opening_hours."""
    text = clean(raw)
    if not text:
        return HoursStatus("unknown", "")
    low = text.lower().strip()
    if low == "24/7":
        return HoursStatus("open", text)

    dt = now or _local_now(tz_offset)
    today = dt.weekday()
    yesterday = (today - 1) % 7
    minute = dt.hour * 60 + dt.minute

    rules = [r.strip() for r in text.split(";") if r.strip()]
    parsed_any = False
    state: HoursState | None = None

    for rule in rules:
        low_rule = rule.lower()
        # Отделяем часть дней от части времени/off
        tokens = low_rule.split(None, 1)
        if len(tokens) == 1:
            if tokens[0] == "off":
                days, rest = set(range(7)), "off"
            else:
                days, rest = set(range(7)), tokens[0]
        else:
            maybe_days = _parse_days(tokens[0])
            if maybe_days is not None:
                days, rest = maybe_days, tokens[1].strip()
            else:
                days, rest = set(range(7)), low_rule

        if rest == "off":
            parsed_any = True
            if today in days:
                state = "closed"
            continue

        ranges = _parse_time_ranges(rest)
        if ranges is None:
            continue
        parsed_any = True
        if today in days:
            if _in_ranges(minute, ranges, prev_day=False):
                state = "open"
            elif state is None:
                state = "closed"
        if yesterday in days and _in_ranges(minute, ranges, prev_day=True):
            state = "open"

    if not parsed_any:
        return HoursStatus("unknown", text)
    return HoursStatus(state or "closed", text)


_DAY_LABELS: dict[str, dict[str, str]] = {
    "ru": {
        "mo": "Пн",
        "tu": "Вт",
        "we": "Ср",
        "th": "Чт",
        "fr": "Пт",
        "sa": "Сб",
        "su": "Вс",
        "ph": "Праздн.",
        "off": "выходной",
    },
    "zh": {
        "mo": "周一",
        "tu": "周二",
        "we": "周三",
        "th": "周四",
        "fr": "周五",
        "sa": "周六",
        "su": "周日",
        "ph": "节假日",
        "off": "休息",
    },
}
_DAY_WORD_RE = re.compile(r"\b(mo|tu|we|th|fr|sa|su|ph|off)\b", re.IGNORECASE)


def _localize_raw(raw: str, lang: str) -> str:
    labels = _DAY_LABELS.get(lang)
    if not labels:
        return raw
    return _DAY_WORD_RE.sub(lambda m: labels[m.group(1).lower()], raw)


def format_hours(
    raw: object,
    lang: str,
    now: datetime | None = None,
    max_len: int = 36,
    *,
    lat: float | None = None,
    lon: float | None = None,
    tz_offset: float | None = None,
) -> str:
    """Форматирует часы работы для карточки: «07:00-22:00 (открыто)» или сырой текст при unknown.

    Если `now` и `tz_offset` не заданы, но переданы координаты, берёт `tz_offset` города
    из `bot/data/specialties.json` (фолбэк — `QUOTA_UTC_OFFSET_HOURS`)."""
    eff_tz = tz_offset
    if now is None and eff_tz is None and lat is not None and lon is not None:
        from bot.services import specialties

        eff_tz = specialties.tz_offset_for_point(lat, lon)
    st = parse_opening_hours(raw, now=now, tz_offset=eff_tz)
    if not st.raw:
        return ""
    display = _localize_raw(st.raw, lang) if st.state != "unknown" else st.raw
    short = truncate(display, max_len)
    if st.state == "open":
        return f"{short} ({get_string('hours_open', lang=lang)})"
    if st.state == "closed":
        return f"{short} ({get_string('hours_closed', lang=lang)})"
    return short
