from __future__ import annotations

import logging
import time

from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

from bot.database import Database, GroupRecord

logger = logging.getLogger(__name__)

ADMIN_STATUSES = {ChatMemberStatus.CREATOR, ChatMemberStatus.ADMINISTRATOR}


class PermissionService:
    """Checks whether a Telegram user is an admin of a registered group, with short TTL caching."""

    def __init__(self, ttl_seconds: int = 60) -> None:
        self._ttl = ttl_seconds
        self._cache: dict[tuple[int, int], tuple[bool, float]] = {}

    def invalidate(self, chat_id: int | None = None, user_id: int | None = None) -> None:
        if chat_id is None and user_id is None:
            self._cache.clear()
            return
        keys_to_delete = [
            key
            for key in self._cache
            if (chat_id is None or key[0] == chat_id) and (user_id is None or key[1] == user_id)
        ]
        for key in keys_to_delete:
            self._cache.pop(key, None)

    async def is_group_admin(self, bot: Bot, db: Database, chat_id: int, user_id: int) -> bool:
        now = time.monotonic()
        cache_key = (chat_id, user_id)
        cached = self._cache.get(cache_key)
        if cached is not None and (now - cached[1]) < self._ttl:
            return cached[0]

        try:
            member = await bot.get_chat_member(chat_id=chat_id, user_id=user_id)
            is_admin = member.status in ADMIN_STATUSES
            self._cache[cache_key] = (is_admin, now)
            return is_admin
        except TelegramForbiddenError:
            logger.warning("Bot was removed or blocked from chat %s; marking inactive", chat_id)
            await db.set_group_active(chat_id, False)
            self._cache[cache_key] = (False, now)
            return False
        except TelegramBadRequest as exc:
            logger.warning("Failed to check admin status in chat %s for user %s: %s", chat_id, user_id, exc)
            self._cache[cache_key] = (False, now)
            return False
        except Exception as exc:
            logger.exception("Unexpected error checking admin status in chat %s: %s", chat_id, exc)
            return False

    async def get_admin_groups(self, bot: Bot, db: Database, user_id: int) -> list[GroupRecord]:
        groups = await db.list_active_groups()
        result: list[GroupRecord] = []
        for group in groups:
            if await self.is_group_admin(bot, db, group.chat_id, user_id):
                result.append(group)
        return result
