from __future__ import annotations

import logging
from datetime import datetime

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from bot.database import Database, ReminderRecord
from bot.schedule_utils import build_triggers

logger = logging.getLogger(__name__)


def build_read_ack_keyboard(read_count: int = 0) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=f"✅ Прочитал(а) ({read_count})", callback_data="ack:read"),
                InlineKeyboardButton(text="👥 Кто прочитал", callback_data="ack:who"),
            ]
        ]
    )


class ReminderScheduler:
    def __init__(self, bot: Bot, db: Database) -> None:
        self.bot = bot
        self.db = db
        self.scheduler = AsyncIOScheduler()

    @staticmethod
    def _job_prefix(reminder_id: int) -> str:
        return f"reminder:{reminder_id}:"

    @staticmethod
    def _job_id(reminder_id: int, idx: int) -> str:
        return f"reminder:{reminder_id}:{idx}"

    async def start(self) -> None:
        self.scheduler.start()
        reminders = await self.db.list_all_active_reminders()
        loaded = 0
        for reminder in reminders:
            if self.schedule_reminder(reminder):
                loaded += 1
        logger.info("Scheduler started; loaded %d active reminders.", loaded)

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    def schedule_reminder(self, reminder: ReminderRecord) -> bool:
        self.remove_reminder(reminder.id)
        if not reminder.is_active:
            return False

        try:
            triggers = build_triggers(reminder.schedule_type, reminder.schedule_data, reminder.timezone)
        except Exception as exc:
            logger.error("Invalid schedule for reminder #%s: %s", reminder.id, exc)
            return False

        if not triggers:
            return False

        added = 0
        for idx, trigger in enumerate(triggers):
            if reminder.schedule_type == "once":
                next_fire = trigger.get_next_fire_time(None, datetime.now(trigger.timezone))
                if next_fire is None:
                    logger.info("One-time reminder #%s is already in the past; skipping.", reminder.id)
                    continue
            self.scheduler.add_job(
                self._fire_reminder,
                trigger=trigger,
                id=self._job_id(reminder.id, idx),
                args=[reminder.id],
                replace_existing=True,
                misfire_grace_time=300,
            )
            added += 1

        return added > 0

    def remove_reminder(self, reminder_id: int) -> None:
        prefix = self._job_prefix(reminder_id)
        legacy_id = f"reminder:{reminder_id}"
        for job in list(self.scheduler.get_jobs()):
            if job.id == legacy_id or job.id.startswith(prefix):
                self.scheduler.remove_job(job.id)

    def get_job_next_run(self, reminder_id: int) -> datetime | None:
        prefix = self._job_prefix(reminder_id)
        legacy_id = f"reminder:{reminder_id}"
        times = [
            job.next_run_time
            for job in self.scheduler.get_jobs()
            if (job.id == legacy_id or job.id.startswith(prefix)) and job.next_run_time is not None
        ]
        return min(times) if times else None

    async def send_reminder_now(self, reminder: ReminderRecord) -> None:
        thread_id = reminder.thread_id if reminder.thread_id and reminder.thread_id > 0 else None
        reply_markup = build_read_ack_keyboard(0) if reminder.track_reads else None
        sent = await self.bot.send_message(
            chat_id=reminder.chat_id,
            message_thread_id=thread_id,
            text=reminder.text,
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
        if reminder.track_reads:
            await self.db.record_delivery(
                reminder_id=reminder.id,
                chat_id=reminder.chat_id,
                thread_id=reminder.thread_id,
                message_id=sent.message_id,
            )

    async def _fire_reminder(self, reminder_id: int) -> None:
        reminder = await self.db.get_reminder(reminder_id)
        if reminder is None or not reminder.is_active:
            self.remove_reminder(reminder_id)
            return

        try:
            await self.send_reminder_now(reminder)
            is_once = reminder.schedule_type == "once"
            await self.db.mark_reminder_sent(reminder.id, disable=is_once)
            if is_once:
                self.remove_reminder(reminder.id)
            logger.info(
                "Sent reminder #%s to chat=%s thread=%s",
                reminder.id,
                reminder.chat_id,
                reminder.thread_id,
            )
        except TelegramForbiddenError:
            logger.warning("Bot cannot send to chat %s (forbidden). Pausing reminder #%s.", reminder.chat_id, reminder.id)
            await self.db.set_reminder_active(reminder.id, False)
            self.remove_reminder(reminder.id)
        except TelegramBadRequest as exc:
            logger.error("Failed to send reminder #%s to chat=%s thread=%s: %s", reminder.id, reminder.chat_id, reminder.thread_id, exc)
            if "thread not found" in str(exc).lower() or "chat not found" in str(exc).lower():
                await self.db.set_reminder_active(reminder.id, False)
                self.remove_reminder(reminder.id)
        except Exception as exc:
            logger.exception("Unexpected error firing reminder #%s: %s", reminder.id, exc)
