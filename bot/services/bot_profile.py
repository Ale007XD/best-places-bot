"""Профиль бота в Telegram: меню команд, описание и короткое описание — по языкам.

Источник правды — bot/data/bot_profile.json. Применяется при каждом старте бота, поэтому менять
меню и описания можно правкой файла и деплоем — без ручной работы в @BotFather. (Подсказка поля
ввода inline и режим inline по-прежнему задаются только в @BotFather: у Bot API для них нет метода.)

Язык по умолчанию пишется дважды: без language_code (фолбэк) и в собственный слот. Иначе отдельный
слот этого языка никто не перезаписывает, и всё, что туда когда-то попало, показывается пользователям.
После записи профиль читается обратно и сверяется с JSON; слоты языков, которых в JSON нет, чистятся.
"""

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.types import BotCommand, BotCommandScopeChat

from bot.config import settings
from bot.services import admin_help

logger = logging.getLogger(__name__)

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "bot_profile.json"
_COMMAND = re.compile(r"^[a-z0-9_]{1,32}$")
_LANG = re.compile(r"^[a-z]{2}$")

# Bot API не умеет перечислять языковые слоты — только читать их по коду. Поэтому «чужие» слоты
# (языка нет в JSON, а в Telegram что-то лежит) ищем перебором этого списка. Он не исчерпывающий:
# защита от посторонней записи — это токен и доступ к аккаунту владельца, а не этот список.
SWEEP_CODES = (
    "af",
    "ar",
    "az",
    "be",
    "bg",
    "bn",
    "bs",
    "ca",
    "cs",
    "da",
    "de",
    "el",
    "en",
    "es",
    "et",
    "fa",
    "fi",
    "fr",
    "he",
    "hi",
    "hr",
    "hu",
    "hy",
    "id",
    "is",
    "it",
    "ja",
    "ka",
    "kk",
    "km",
    "ko",
    "ky",
    "lo",
    "lt",
    "lv",
    "mk",
    "mn",
    "ms",
    "my",
    "nb",
    "ne",
    "nl",
    "no",
    "pl",
    "pt",
    "ro",
    "ru",
    "sk",
    "sl",
    "sq",
    "sr",
    "sv",
    "sw",
    "th",
    "tl",
    "tr",
    "uk",
    "ur",
    "uz",
    "vi",
    "zh",
)
_CONCURRENCY = 4  # одновременных запросов при сверке — не упираемся во flood-limit


def validate(data: Any) -> list[str]:
    """Ограничения Bot API: команда [a-z0-9_] ≤ 32, её описание 3..256, описание ≤ 512, короткое ≤ 120."""
    if not isinstance(data, dict) or data.get("version") != 1:
        return ["корень: нужен объект с version=1"]
    langs = data.get("languages")
    default = data.get("default_language")
    if not isinstance(langs, dict) or default not in (langs or {}):
        return ["languages: нужен объект, где есть default_language"]
    errs: list[str] = []
    for lang, p in langs.items():
        tag = f"язык {lang!r}"
        if not _LANG.match(lang):
            errs.append(f"{tag}: код — две строчные буквы")
        cmds = p.get("commands")
        if not isinstance(cmds, list) or not 1 <= len(cmds) <= 100:
            errs.append(f"{tag}: commands — от 1 до 100 команд")
            cmds = []
        names = [c.get("command") for c in cmds if isinstance(c, dict)]
        if len(set(names)) != len(names):
            errs.append(f"{tag}: команды повторяются")
        for c in cmds:
            if not (isinstance(c, dict) and _COMMAND.match(str(c.get("command", "")))):
                errs.append(f"{tag}: имя команды {c!r} — [a-z0-9_], до 32 символов")
            elif not 3 <= len(str(c.get("description", ""))) <= 256:
                errs.append(f"{tag}: /{c['command']} — описание 3..256 символов")
        if not 1 <= len(str(p.get("description", ""))) <= 512:
            errs.append(f"{tag}: description — 1..512 символов")
        if not 1 <= len(str(p.get("short_description", ""))) <= 120:
            errs.append(f"{tag}: short_description — 1..120 символов")
    return errs


def load() -> dict[str, Any]:
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    errs = validate(data)
    if errs:
        raise ValueError("bot_profile.json: " + "; ".join(errs))
    return data


def _slots(data: dict[str, Any]) -> list[tuple[str | None, str]]:
    """Слоты, которыми владеет файл: (language_code для Bot API, ключ языка в JSON).

    Язык по умолчанию — это и фолбэк (language_code=None), и обычный отдельный слот со своим кодом."""
    default = data["default_language"]
    out: list[tuple[str | None, str]] = []
    for lang in data["languages"]:
        if lang == default:
            out.append((None, lang))
        out.append((lang, lang))
    return out


async def _call(make: Callable[[], Awaitable[Any]]) -> Any:
    """Вызов Bot API с одним повтором при flood-limit (сверка делает ~150 запросов подряд)."""
    try:
        return await make()
    except TelegramRetryAfter as e:
        await asyncio.sleep(e.retry_after)
        return await make()


def _admin_menu(data: dict[str, Any]) -> list[BotCommand]:
    """Команды для персонального `/` меню админа: пользовательские (ru или default) + админские."""
    langs = data["languages"]
    base_lang = "ru" if "ru" in langs else data["default_language"]
    combined: list[BotCommand] = [BotCommand(**c) for c in langs[base_lang]["commands"]]
    seen = {c.command for c in combined}
    for cmd in admin_help.bot_commands():
        if cmd.command not in seen:
            combined.append(cmd)
            seen.add(cmd.command)
    return combined[:100]


async def apply(bot: Bot, admin_id: int | None = None) -> list[str]:
    """Отправляет профиль в Telegram, затем сверяет результат. Ошибка одного вызова не останавливает остальные.

    Возвращает список проблем (пустой — всё применено и сверено)."""
    try:
        data = load()
    except (OSError, ValueError) as e:
        logger.error("bot profile: cannot load: %s", e)
        return [str(e)]
    errors: list[str] = []
    for code, lang in _slots(data):
        p = data["languages"][lang]
        label = code or "default"
        writes = (
            (
                "commands",
                lambda p=p, code=code: _call(
                    lambda: bot.set_my_commands([BotCommand(**c) for c in p["commands"]], language_code=code)
                ),
            ),
            (
                "description",
                lambda p=p, code=code: _call(lambda: bot.set_my_description(p["description"], language_code=code)),
            ),
            (
                "short_description",
                lambda p=p, code=code: _call(
                    lambda: bot.set_my_short_description(p["short_description"], language_code=code)
                ),
            ),
        )
        for what, write in writes:
            try:
                await write()
            except TelegramAPIError as e:
                errors.append(f"{label}/{what}: {e}")
                logger.warning("bot profile %s/%s failed: %s", label, what, e)

    target_admin = settings.ADMIN_ID if admin_id is None else admin_id
    if target_admin:
        try:
            menu = _admin_menu(data)
            await _call(lambda: bot.set_my_commands(menu, scope=BotCommandScopeChat(chat_id=target_admin)))
        except (OSError, ValueError, TelegramAPIError) as e:
            errors.append(f"admin/commands: {e}")
            logger.warning("bot profile admin/commands failed: %s", e)

    errors += await audit(bot, data)
    return errors


async def audit(bot: Bot, data: dict[str, Any]) -> list[str]:
    """Сверка «что в Telegram» ↔ «что в JSON».

    1) Слоты из JSON читаются обратно и сравниваются. Расхождение сразу после записи — повод
       заподозрить второго писателя с тем же токеном.
    2) Слоты языков из SWEEP_CODES, которых нет в JSON: если там есть description / short_description —
       это чужой текст, он очищается.
    Локализованные имена только показываются, автоматически не трогаются и в чужих языках не ищутся
    (это втрое больше запросов на каждом старте).
    """
    sem = asyncio.Semaphore(_CONCURRENCY)

    async def guarded(make: Callable[[], Awaitable[Any]]) -> Any:
        async with sem:
            return await _call(make)

    async def check_slot(code: str | None, lang: str) -> list[str]:
        p = data["languages"][lang]
        label = code or "default"
        try:
            cmds, desc, short = await asyncio.gather(
                guarded(lambda: bot.get_my_commands(language_code=code)),
                guarded(lambda: bot.get_my_description(language_code=code)),
                guarded(lambda: bot.get_my_short_description(language_code=code)),
            )
            name = await guarded(lambda: bot.get_my_name(language_code=code)) if code else None
        except TelegramAPIError as e:
            return [f"{label}: не удалось прочитать профиль для сверки: {e}"]
        out: list[str] = []
        want = [(c["command"], c["description"]) for c in p["commands"]]
        if [(c.command, c.description) for c in cmds] != want:
            out.append(f"{label}/commands: в Telegram не то, что в JSON")
        if desc.description != p["description"]:
            out.append(f"{label}/description: в Telegram {desc.description[:80]!r}, ожидалось значение из JSON")
        if short.short_description != p["short_description"]:
            out.append(
                f"{label}/short_description: в Telegram {short.short_description[:80]!r}, ожидалось значение из JSON"
            )
        if name is not None and name.name:
            out.append(f"{label}/name: локализованное имя {name.name[:80]!r} — проверьте, что оно ваше")
        return out

    async def check_orphan(code: str) -> list[str]:
        try:
            desc, short = await asyncio.gather(
                guarded(lambda: bot.get_my_description(language_code=code)),
                guarded(lambda: bot.get_my_short_description(language_code=code)),
            )
        except TelegramAPIError as e:
            return [f"{code}: не удалось прочитать слот: {e}"]
        out: list[str] = []
        if desc.description:
            text = desc.description[:80]
            try:
                await guarded(lambda: bot.set_my_description(None, language_code=code))
                out.append(f"{code}/description: чужой текст {text!r} — очищен")
            except TelegramAPIError as e:
                out.append(f"{code}/description: чужой текст {text!r}, очистить не удалось: {e}")
        if short.short_description:
            text = short.short_description[:80]
            try:
                await guarded(lambda: bot.set_my_short_description(None, language_code=code))
                out.append(f"{code}/short_description: чужой текст {text!r} — очищен")
            except TelegramAPIError as e:
                out.append(f"{code}/short_description: чужой текст {text!r}, очистить не удалось: {e}")
        return out

    managed = {lang for _, lang in _slots(data)}
    jobs = [check_slot(code, lang) for code, lang in _slots(data)]
    jobs += [check_orphan(c) for c in SWEEP_CODES if c not in managed]
    findings = [f for part in await asyncio.gather(*jobs) for f in part]
    for f in findings:
        logger.warning("bot profile audit: %s", f)
    return findings
