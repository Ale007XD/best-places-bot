# bot/utils/textfmt.py
"""Безопасный текст для карточек: чистка, усечение, экранирование под Telegram HTML."""

import html
import re
import unicodedata

# bidi-управляющие, нулевой ширины и BOM: ломают выравнивание и «переворачивают» строку.
# ZWJ (U+200D) оставляем — он нужен составным эмодзи.
_STRIP = dict.fromkeys(
    map(
        ord,
        "\u200b\u200c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2060\u2066\u2067\u2068\u2069\ufeff",
    ),
    None,
)
_WS = re.compile(r"\s+")
_TAIL = "\u200d\ufe0e\ufe0f"  # «хвосты» эмодзи, которые не должны оставаться после обрезки
_DANGLING_TAIL = ",;:—–-([{«„“"
_DANGLING_WORDS: frozenset[str] = frozenset(
    {
        "и",
        "а",
        "но",
        "или",
        "да",
        "в",
        "во",
        "на",
        "с",
        "со",
        "к",
        "ко",
        "у",
        "о",
        "об",
        "обо",
        "от",
        "до",
        "из",
        "изо",
        "за",
        "по",
        "под",
        "над",
        "при",
        "про",
        "без",
        "для",
        "через",
        "между",
        "как",
        "не",
        "ни",
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "with",
        "from",
        "by",
        "as",
        "into",
        "over",
        "under",
        "without",
    }
)


def clean(value: object) -> str:
    """Название/адрес из внешнего источника → одна строка без невидимых и управляющих символов."""
    s = str(value or "").translate(_STRIP)
    s = "".join(ch for ch in s if unicodedata.category(ch) not in ("Cc", "Cs", "Co"))
    return _WS.sub(" ", s).strip()


def truncate(s: str, limit: int) -> str:
    """Обрезка до limit символов с «…»: по границе слова, без висячих скобок/пунктуации и хвостов эмодзи."""
    if limit <= 1:
        return "…" if s else ""
    if len(s) <= limit:
        return s
    raw_cut = s[: limit - 1]
    cut = raw_cut
    if not s[limit - 1].isspace() and " " in cut:
        last_sp = cut.rfind(" ")
        if last_sp >= max(1, (limit - 1) // 2):
            cut = cut[:last_sp]
    for op, cl in (("(", ")"), ("[", "]")):
        while cut.count(op) > cut.count(cl):
            idx = cut.rfind(op)
            if idx >= max(1, (limit - 1) // 3):
                cut = cut[:idx]
            else:
                break
    min_keep = max(1, (limit - 1) // 2)
    while True:
        trimmed = cut.rstrip().rstrip(_TAIL).rstrip(_DANGLING_TAIL).rstrip()
        if " " in trimmed:
            head, _, last = trimmed.rpartition(" ")
            if last.casefold() in _DANGLING_WORDS and len(head) >= min_keep:
                trimmed = head
        if trimmed == cut:
            break
        cut = trimmed
    if not cut:
        cut = raw_cut.rstrip()
        while cut and cut[-1] in _TAIL:
            cut = cut[:-1]
        cut = cut.rstrip()
    return cut + "…"


def esc(s: str) -> str:
    """Экранирование для parse_mode=HTML: Telegram требует только < > &."""
    return html.escape(s, quote=False)
