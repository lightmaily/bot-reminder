from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.filters import Command, CommandObject
from aiogram.types import ChatMemberUpdated, Message

from bot.database import Database
from bot.handlers import esc
from bot.permissions import PermissionService

logger = logging.getLogger(__name__)

router = Router(name="group")
GROUP_TYPES = {ChatType.GROUP, ChatType.SUPERGROUP}
router.message.filter(F.chat.type.in_(GROUP_TYPES))
router.my_chat_member.filter(F.chat.type.in_(GROUP_TYPES))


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
