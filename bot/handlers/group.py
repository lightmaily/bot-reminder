from __future__ import annotations

import logging

from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, ChatMemberUpdated, Message

from bot.database import Database
from bot.handlers import esc
from bot.permissions import PermissionService
from bot.scheduler import build_read_ack_keyboard

logger = logging.getLogger(__name__)

router = Router(name="group")
GROUP_TYPES = {ChatType.GROUP, ChatType.SUPERGROUP}
router.message.filter(F.chat.type.in_(GROUP_TYPES))
router.my_chat_member.filter(F.chat.type.in_(GROUP_TYPES))
router.callback_query.filter(F.message.chat.type.in_(GROUP_TYPES))


def _extract_thread_id(message: Message) -> int:
    if not message.chat.is_forum:
        return 0
    if message.is_topic_message and message.message_thread_id:
        return message.message_thread_id
    return 0


def _extract_topic_name_from_message(message: Message) -> str | None:
    if message.forum_topic_created and message.forum_topic_created.name:
        return message.forum_topic_created.name
    if message.forum_topic_edited and message.forum_topic_edited.name:
        return message.forum_topic_edited.name
    if (
        message.reply_to_message
        and message.reply_to_message.forum_topic_created
        and message.reply_to_message.forum_topic_created.name
    ):
        return message.reply_to_message.forum_topic_created.name
    return None


@router.my_chat_member()
async def on_my_chat_member(
    event: ChatMemberUpdated,
    db: Database,
    perms: PermissionService,
) -> None:
    chat = event.chat
    new_status = event.new_chat_member.status
    perms.invalidate(chat_id=chat.id)

    if new_status in {ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR}:
        await db.upsert_group(
            chat_id=chat.id,
            title=chat.title or str(chat.id),
            is_forum=bool(chat.is_forum),
            is_active=True,
        )
        logger.info("Registered/updated group %s (%s), is_forum=%s", chat.id, chat.title, chat.is_forum)
    elif new_status in {ChatMemberStatus.LEFT, ChatMemberStatus.KICKED}:
        await db.set_group_active(chat.id, False)
        logger.info("Bot left/kicked from group %s (%s)", chat.id, chat.title)


@router.message(Command("topic", "register"))
async def cmd_register_topic(
    message: Message,
    command: CommandObject,
    bot: Bot,
    db: Database,
    perms: PermissionService,
) -> None:
    if not message.from_user:
        return
    chat = message.chat
    await db.upsert_group(
        chat_id=chat.id,
        title=chat.title or str(chat.id),
        is_forum=bool(chat.is_forum),
        is_active=True,
    )
    if not await perms.is_group_admin(bot, db, chat.id, message.from_user.id):
        return

    thread_id = _extract_thread_id(message)
    custom_name = (command.args or "").strip()
    detected_name = _extract_topic_name_from_message(message)

    if custom_name:
        topic_name = custom_name[:80]
        overwrite = True
    elif detected_name:
        topic_name = detected_name[:80]
        overwrite = True
    else:
        existing = await db.get_topic(chat.id, thread_id)
        topic_name = existing.name if existing else ("General (Основная)" if thread_id == 0 else f"Тема #{thread_id}")
        overwrite = False

    await db.upsert_topic(chat.id, thread_id, topic_name, overwrite_name=overwrite)

    me = await bot.get_me()
    bot_mention = f"@{me.username}" if me.username else "ЛС бота"
    await message.reply(
        f"✅ Тема <b>{esc(topic_name)}</b> сохранена!\n"
        f"Теперь вы можете настраивать для неё напоминания в {esc(bot_mention)}.",
        parse_mode="HTML",
    )


@router.message()
async def on_any_group_message(message: Message, db: Database) -> None:
    """Silently keep group titles and forum topics discovered and up to date."""
    chat = message.chat
    await db.upsert_group(
        chat_id=chat.id,
        title=chat.title or str(chat.id),
        is_forum=bool(chat.is_forum),
        is_active=True,
    )

    if not chat.is_forum:
        return

    thread_id = _extract_thread_id(message)
    detected_name = _extract_topic_name_from_message(message)

    if detected_name:
        await db.upsert_topic(chat.id, thread_id, detected_name[:80], overwrite_name=True)
    elif thread_id > 0:
        await db.upsert_topic(chat.id, thread_id, f"Тема #{thread_id}", overwrite_name=False)


# ---------- Read-Receipt Callbacks in Group Topics ----------


@router.callback_query(F.data == "ack:read")
async def cb_group_ack_read(callback: CallbackQuery, db: Database) -> None:
    if not callback.message or not callback.from_user:
        await callback.answer()
        return

    chat_id = callback.message.chat.id
    message_id = callback.message.message_id
    user = callback.from_user
    full_name = user.full_name or user.username or str(user.id)

    already, delivery = await db.mark_delivery_read(
        chat_id=chat_id,
        message_id=message_id,
        user_id=user.id,
        full_name=full_name,
        username=user.username,
    )
    if delivery is None:
        await callback.answer("Отметка недоступна для этого сообщения.")
        return

    if already:
        await callback.answer("Вы уже отметили, что прочитали 👍")
        return

    count = len(delivery.readers)
    try:
        await callback.message.edit_reply_markup(reply_markup=build_read_ack_keyboard(count))
    except TelegramBadRequest:
        pass
    await callback.answer(f"✅ Отмечено! Прочитали: {count}")


@router.callback_query(F.data == "ack:who")
async def cb_group_ack_who(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
) -> None:
    if not callback.message or not callback.from_user:
        await callback.answer()
        return

    chat_id = callback.message.chat.id
    if not await perms.is_group_admin(bot, db, chat_id, callback.from_user.id):
        await callback.answer(
            "⛔️ Список прочитавших доступен только администраторам группы.",
            show_alert=True,
        )
        return

    message_id = callback.message.message_id
    delivery = await db.get_delivery(chat_id, message_id)
    if delivery is None or not delivery.readers:
        await callback.answer("Пока никто не нажал «Прочитал(а)».", show_alert=True)
        return

    reminder = await db.get_reminder(delivery.reminder_id)
    tz_name = reminder.timezone if reminder else db.default_timezone
    tz = ZoneInfo(tz_name)

    lines = [f"👁 Прочитали ({len(delivery.readers)}):"]
    for idx, r in enumerate(delivery.readers[:15], start=1):
        try:
            t_str = datetime.fromisoformat(r.read_at).astimezone(tz).strftime("%H:%M")
        except Exception:
            t_str = ""
        uname = f" (@{r.username})" if r.username else ""
        line = f"{idx}. {r.full_name}{uname}"
        if t_str:
            line += f" — {t_str}"
        lines.append(line)

    if len(delivery.readers) > 15:
        lines.append(f"...и ещё {len(delivery.readers) - 15} (полный список в ЛС бота)")

    # Telegram alert text max length is 200 chars
    alert_text = "\n".join(lines)
    if len(alert_text) > 195:
        alert_text = alert_text[:192] + "…"
    await callback.answer(alert_text, show_alert=True)
