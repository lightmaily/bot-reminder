from __future__ import annotations

import html

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message


def esc(text: str) -> str:
    return html.escape(text, quote=False)


async def edit_or_send(
    target: CallbackQuery | Message,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> Message:
    """Edit the message if target is a CallbackQuery; otherwise send a new clean message."""
    if isinstance(target, CallbackQuery):
        if target.message is not None:
            try:
                edited = await target.message.edit_text(
                    text=text,
                    reply_markup=reply_markup,
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
                return edited  # type: ignore[return-value]
            except TelegramBadRequest as exc:
                if "message is not modified" in str(exc).lower():
                    return target.message  # type: ignore[return-value]
        assert target.from_user is not None
        return await target.bot.send_message(  # type: ignore[union-attr]
            chat_id=target.from_user.id,
            text=text,
            reply_markup=reply_markup,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )

    return await target.answer(
        text=text,
        reply_markup=reply_markup,
        parse_mode="HTML",
        disable_web_page_preview=True,
    )
