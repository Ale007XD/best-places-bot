"""Справка по админ-командам и персональное меню `/` для ADMIN_ID.

Источник правды — bot/data/admin_commands.json (без хардкода текстов и списков в коде):
- команда `/admin [команда | cli]` рендерит сводку, карточки команд и CLI-шпаргалку;
- `bot_commands()` отдаёт список `BotCommand` для `BotCommandScopeChat(chat_id=ADMIN_ID)`,
  чтобы админ видел свои команды прямо в `/` меню Telegram, а обычные пользователи — нет;
- `scripts/test_admin_help.py` сверяет JSON с реальными админ-хендлерами в роутерах.
"""

from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from aiogram.types import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup

from bot.utils.textfmt import esc

logger = logging.getLogger(__name__)

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "admin_commands.json"
SCHEMA_VERSION = "1.0"
CB_PREFIX = "ah:"
_CMD_RE = re.compile(r"^[a-z0-9_]{1,32}$")


def validate(data: Any) -> list[str]:
    """Проверка структуры admin_commands.json и лимитов Telegram BotCommand."""
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        return [f"корень: нужен объект со schema_version={SCHEMA_VERSION!r}"]
    groups = data.get("groups")
    commands = data.get("commands")
    cli = data.get("cli", [])
    errs: list[str] = []

    group_ids: set[str] = set()
    if not isinstance(groups, list) or not groups:
        errs.append("groups: нужен непустой список разделов")
    else:
        for g in groups:
            if not isinstance(g, dict) or not g.get("id") or not g.get("title"):
                errs.append(f"groups: раздел без id/title: {g!r}")
                continue
            gid = str(g["id"])
            if gid in group_ids:
                errs.append(f"groups: дубль id {gid!r}")
            group_ids.add(gid)

    if not isinstance(commands, list) or not commands:
        errs.append("commands: нужен непустой список команд")
    else:
        seen: set[str] = set()
        for c in commands:
            if not isinstance(c, dict):
                errs.append("commands: элемент должен быть объектом")
                continue
            cmd = str(c.get("command", ""))
            tag = f"/{cmd}"
            if not _CMD_RE.match(cmd):
                errs.append(f"commands: неверное имя команды {cmd!r}")
            elif cmd in seen:
                errs.append(f"commands: дубль команды {tag}")
            seen.add(cmd)
            if group_ids and c.get("group") not in group_ids:
                errs.append(f"{tag}: неизвестный group {c.get('group')!r}")
            menu_desc = str(c.get("menu_desc", ""))
            if not 3 <= len(menu_desc) <= 256:
                errs.append(f"{tag}: menu_desc должен быть 3..256 символов")
            for req in ("summary", "usage"):
                if not isinstance(c.get(req), str) or not c[req].strip():
                    errs.append(f"{tag}: поле {req} обязательно")
            for sub in c.get("subcommands", []):
                if not isinstance(sub, dict) or not sub.get("cmd") or not sub.get("desc"):
                    errs.append(f"{tag}: subcommands требует cmd и desc")
            for ex in c.get("examples", []):
                if not isinstance(ex, str) or not ex.strip():
                    errs.append(f"{tag}: examples должны быть непустыми строками")
            for note in c.get("notes", []):
                if not isinstance(note, str) or not note.strip():
                    errs.append(f"{tag}: notes должны быть непустыми строками")

    if not isinstance(cli, list):
        errs.append("cli: ожидался список")
    else:
        for item in cli:
            if not isinstance(item, dict) or not all(item.get(k) for k in ("title", "cmd", "desc")):
                errs.append(f"cli: элемент требует title, cmd, desc: {item!r}")

    return errs


@lru_cache(maxsize=1)
def load() -> dict[str, Any]:
    """Читает и валидирует admin_commands.json (кэшируется в памяти процесса)."""
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    errs = validate(data)
    if errs:
        raise ValueError("admin_commands.json: " + "; ".join(errs))
    return data


def all_commands(data: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return list((data or load())["commands"])


def get_command(name: str, data: dict[str, Any] | None = None) -> dict[str, Any] | None:
    clean_name = name.strip().lstrip("/").lower()
    for c in (data or load())["commands"]:
        if c["command"] == clean_name:
            return c
    return None


def bot_commands(data: dict[str, Any] | None = None) -> list[BotCommand]:
    """Список BotCommand для персонального `/` меню администратора."""
    return [
        BotCommand(command=c["command"], description=c["menu_desc"])
        for c in (data or load())["commands"]
    ]


def render_overview(data: dict[str, Any] | None = None) -> str:
    """Компактная сводка всех админ-команд, сгруппированная по разделам (HTML)."""
    doc = data or load()
    by_group: dict[str, list[dict[str, Any]]] = {g["id"]: [] for g in doc["groups"]}
    for c in doc["commands"]:
        by_group.setdefault(c["group"], []).append(c)

    blocks = ["<b>🛠 Админ-панель команд</b>"]
    for g in doc["groups"]:
        items = by_group.get(g["id"]) or []
        if not items:
            continue
        lines = [f"<b>{esc(g['title'])}</b>"]
        for c in items:
            lines.append(f"• <code>/{esc(c['command'])}</code> — {esc(c['summary'])}")
        blocks.append("\n".join(lines))
    blocks.append("<i>Нажмите кнопку ниже или введите</i> <code>/admin &lt;команда&gt;</code>")
    return "\n\n".join(blocks)


def render_command(name: str, data: dict[str, Any] | None = None) -> str | None:
    """Подробная карточка одной админ-команды с синтаксисом, примерами и оговорками (HTML)."""
    c = get_command(name, data)
    if c is None:
        return None
    parts = [
        f"<b>/{esc(c['command'])}</b> — {esc(c['summary'])}",
        f"<b>Синтаксис:</b>\n<code>{esc(c['usage'])}</code>",
    ]
    subs = c.get("subcommands") or []
    if subs:
        lines = ["<b>Подкоманды:</b>"]
        for s in subs:
            lines.append(f"• <code>{esc(s['cmd'])}</code> — {esc(s['desc'])}")
        parts.append("\n".join(lines))
    examples = c.get("examples") or []
    if examples:
        lines = ["<b>Примеры (тап для копирования):</b>"]
        for ex in examples:
            lines.append(f"<code>{esc(ex)}</code>")
        parts.append("\n".join(lines))
    notes = c.get("notes") or []
    if notes:
        lines = ["<b>Важно:</b>"]
        for n in notes:
            lines.append(f"• <i>{esc(n)}</i>")
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def render_cli(data: dict[str, Any] | None = None) -> str:
    """Шпаргалка по серверным CLI-командам (Docker, кэш, Overpass)."""
    doc = data or load()
    cli_items = doc.get("cli") or []
    parts = ["<b>🖥 Серверные CLI-команды</b>"]
    for item in cli_items:
        parts.append(
            f"<b>{esc(item['title'])}</b>\n"
            f"<code>{esc(item['cmd'])}</code>\n"
            f"<i>{esc(item['desc'])}</i>"
        )
    return "\n\n".join(parts)


def overview_keyboard(data: dict[str, Any] | None = None) -> InlineKeyboardMarkup:
    """Кнопки команд (по 3 в ряд) + кнопка CLI-шпаргалки."""
    doc = data or load()
    cmds = [c["command"] for c in doc["commands"] if c["command"] != "admin"]
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for name in cmds:
        row.append(InlineKeyboardButton(text=f"/{name}", callback_data=f"{CB_PREFIX}c:{name}"))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    if doc.get("cli"):
        rows.append([InlineKeyboardButton(text="🖥 Сервер / CLI", callback_data=f"{CB_PREFIX}cli")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def detail_keyboard(current: str, data: dict[str, Any] | None = None) -> InlineKeyboardMarkup:
    """Навигация из карточки команды или CLI-шпаргалки обратно к общему списку."""
    doc = data or load()
    row = [InlineKeyboardButton(text="⬅️ Все команды", callback_data=f"{CB_PREFIX}all")]
    if current != "cli" and doc.get("cli"):
        row.append(InlineKeyboardButton(text="🖥 Сервер / CLI", callback_data=f"{CB_PREFIX}cli"))
    return InlineKeyboardMarkup(inline_keyboard=[row])
