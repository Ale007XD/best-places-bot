"""Хендлеры админской справки: `/admin [команда | cli]` и inline-навигация `ah:*`."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, Message

from bot.config import settings
from bot.services import admin_help
from bot.utils.textfmt import esc

router = Router()


def _is_admin_id(uid: int | None) -> bool:
    return bool(settings.ADMIN_ID and uid is not None and uid == settings.ADMIN_ID)


@router.message(Command("admin"))
async def cmd_admin(message: Message, command: CommandObject):
    """Админ: интерактивная справка по всем админ-командам и серверному CLI."""
    if not _is_admin_id(message.from_user.id if message.from_user else None):
        return
    arg = (command.args or "").strip().lstrip("/").lower()
    if not arg:
        await message.answer(
            admin_help.render_overview(),
            parse_mode="HTML",
            reply_markup=admin_help.overview_keyboard(),
        )
        return
    if arg == "cli":
        await message.answer(
            admin_help.render_cli(),
            parse_mode="HTML",
            reply_markup=admin_help.detail_keyboard("cli"),
        )
        return
    detail = admin_help.render_command(arg)
    if detail is not None:
        await message.answer(
            detail,
            parse_mode="HTML",
            reply_markup=admin_help.detail_keyboard(arg),
        )
        return
    await message.answer(
        f"Команда <code>/{esc(arg)}</code> не найдена.\n\n" + admin_help.render_overview(),
        parse_mode="HTML",
        reply_markup=admin_help.overview_keyboard(),
    )


@router.callback_query(F.data.startswith(admin_help.CB_PREFIX))
async def cb_admin_help(callback: CallbackQuery):
    """Навигация внутри справки `/admin` (редактирование одного сообщения)."""
    if not _is_admin_id(callback.from_user.id if callback.from_user else None):
        await callback.answer()
        return
    msg = callback.message if isinstance(callback.message, Message) else None
    if msg is None:
        await callback.answer()
        return

    payload = (callback.data or "")[len(admin_help.CB_PREFIX) :]
    if payload == "all":
        text, markup = admin_help.render_overview(), admin_help.overview_keyboard()
    elif payload == "cli":
        text, markup = admin_help.render_cli(), admin_help.detail_keyboard("cli")
    elif payload.startswith("c:"):
        cmd_name = payload[2:]
        detail = admin_help.render_command(cmd_name)
        if detail is None:
            await callback.answer("Команда не найдена", show_alert=False)
            return
        text, markup = detail, admin_help.detail_keyboard(cmd_name)
    else:
        await callback.answer()
        return

    try:
        await msg.edit_text(text, parse_mode="HTML", reply_markup=markup)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e).lower():
            raise
    await callback.answer()
