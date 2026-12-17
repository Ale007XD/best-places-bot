"""Тесты админской справки (/admin, admin_commands.json) и автопроверка рассинхрона с роутерами.

Запуск: BOT_TOKEN=1:x ADMIN_ID=1 python -m scripts.test_admin_help
"""

from __future__ import annotations

import ast
import asyncio
import copy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.types import Message

from bot.config import settings
from bot.handlers import admin_handlers as ah
from bot.services import admin_help

HANDLERS_DIR = Path(__file__).resolve().parent.parent / "bot" / "handlers"
# Пользовательские команды, которые обращаются к ADMIN_ID (например, пересылают туда сообщение), но не являются админскими.
USER_COMMANDS_USING_ADMIN_ID = {"feedback"}


def _discover_admin_commands_from_code() -> set[str]:
    """AST-обход bot/handlers/*.py: находит все Command(...), защищённые проверкой ADMIN_ID."""
    found: set[str] = set()
    for path in sorted(HANDLERS_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)):
                continue
            cmd_names: list[str] = []
            for dec in node.decorator_list:
                if not isinstance(dec, ast.Call):
                    continue
                for arg in dec.args:
                    if (
                        isinstance(arg, ast.Call)
                        and isinstance(arg.func, ast.Name)
                        and arg.func.id == "Command"
                    ):
                        for carg in arg.args:
                            if isinstance(carg, ast.Constant) and isinstance(carg.value, str):
                                cmd_names.append(carg.value)
            if not cmd_names:
                continue
            src = ast.unparse(node)
            is_admin_gated = any(
                marker in src for marker in ("_is_admin(", "_is_admin_id(", "ADMIN_ID")
            )
            if is_admin_gated:
                for name in cmd_names:
                    if name not in USER_COMMANDS_USING_ADMIN_ID:
                        found.add(name)
    return found


class FakeMessage(Message):
    """Минимальный наследник Message для isinstance(..., Message) в callback-хендлере."""

    def __init__(self):
        object.__setattr__(self, "edit_text", AsyncMock())
        object.__setattr__(self, "answer", AsyncMock())


async def main() -> None:
    # 1. Боевой JSON валиден и синхронизирован с кодом хендлеров (защита от рассинхрона)
    data = admin_help.load()
    assert admin_help.validate(data) == [], admin_help.validate(data)
    code_cmds = _discover_admin_commands_from_code()
    json_cmds = {c["command"] for c in data["commands"]}
    assert code_cmds == json_cmds, f"Рассинхрон команд: в коде {sorted(code_cmds)}, в JSON {sorted(json_cmds)}"

    # 2. Валидатор ловит нарушения схемы и лимитов Telegram BotCommand
    def errs(mutate) -> list[str]:
        bad = copy.deepcopy(data)
        mutate(bad)
        return admin_help.validate(bad)

    assert any("schema_version" in e for e in errs(lambda d: d.update(schema_version="2.0")))
    assert any("неверное имя" in e for e in errs(lambda d: d["commands"][0].update(command="BadCmd")))
    assert any("дубль" in e for e in errs(lambda d: d["commands"].append(dict(d["commands"][0]))))
    assert any("group" in e for e in errs(lambda d: d["commands"][0].update(group="nope")))
    assert any("menu_desc" in e for e in errs(lambda d: d["commands"][0].update(menu_desc="x")))
    assert any("usage" in e for e in errs(lambda d: d["commands"][0].update(usage="")))

    # 3. Рендеринг сводки, карточек команд и CLI-шпаргалки укладывается в лимит Telegram
    overview = admin_help.render_overview(data)
    assert len(overview) <= 4096 and "/offers" in overview and "/diag" in overview
    for c in data["commands"]:
        detail = admin_help.render_command(c["command"], data)
        assert detail is not None and len(detail) <= 4096 and f"/{c['command']}" in detail
    cli_text = admin_help.render_cli(data)
    assert len(cli_text) <= 4096 and "flush-cache" in cli_text and "reinit.sh" in cli_text
    assert len(admin_help.bot_commands(data)) == len(data["commands"])

    # 4. Права доступа: не-админ не получает ответа
    old_admin = settings.ADMIN_ID
    settings.ADMIN_ID = 42
    try:
        stranger_msg = SimpleNamespace(from_user=SimpleNamespace(id=99), answer=AsyncMock())
        await ah.cmd_admin(stranger_msg, SimpleNamespace(args=""))
        assert stranger_msg.answer.await_count == 0

        stranger_cb = SimpleNamespace(
            from_user=SimpleNamespace(id=99),
            data="ah:c:offers",
            message=FakeMessage(),
            answer=AsyncMock(),
        )
        await ah.cb_admin_help(stranger_cb)
        assert stranger_cb.message.edit_text.await_count == 0
        assert stranger_cb.answer.await_count == 1

        # 5. Админ: /admin, /admin offers, /admin cli, /admin unknown
        admin_msg = SimpleNamespace(from_user=SimpleNamespace(id=42), answer=AsyncMock())
        await ah.cmd_admin(admin_msg, SimpleNamespace(args=""))
        assert "Админ-панель команд" in admin_msg.answer.await_args.args[0]
        assert admin_msg.answer.await_args.kwargs["reply_markup"].inline_keyboard

        await ah.cmd_admin(admin_msg, SimpleNamespace(args="/offers"))
        assert "/offers add" in admin_msg.answer.await_args.args[0]

        await ah.cmd_admin(admin_msg, SimpleNamespace(args="cli"))
        assert "Серверные CLI-команды" in admin_msg.answer.await_args.args[0]

        await ah.cmd_admin(admin_msg, SimpleNamespace(args="nonexistent"))
        assert "не найдена" in admin_msg.answer.await_args.args[0]

        # 6. Интерактивная навигация по кнопкам
        fmsg = FakeMessage()
        for cb_data, expected in (
            ("ah:c:money", "/money free"),
            ("ah:cli", "reinit.sh"),
            ("ah:all", "Админ-панель команд"),
        ):
            cb = SimpleNamespace(
                from_user=SimpleNamespace(id=42),
                data=cb_data,
                message=fmsg,
                answer=AsyncMock(),
            )
            await ah.cb_admin_help(cb)
            assert expected in fmsg.edit_text.await_args.args[0], (cb_data, expected)
            assert cb.answer.await_count == 1
    finally:
        settings.ADMIN_ID = old_admin

    print("admin_help ok")


if __name__ == "__main__":
    asyncio.run(main())
