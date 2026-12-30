from __future__ import annotations

import logging
from datetime import datetime

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from bot.database import Database, ReminderRecord
from bot.schedule_utils import build_trigger

logger = logging.getLogger(__name__)


class ReminderScheduler:
    def __init__(self, bot: Bot, db: Database) -> None:
        self.bot = bot
        self.db = db
        self.scheduler = AsyncIOScheduler()

    @staticmethod
    def _job_id(reminder_id: int) -> str:
        return f"reminder:{reminder_id}"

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
        job_id = self._job_id(reminder.id)
        if not reminder.is_active:
            self.remove_reminder(reminder.id)
            return False

        try:
            trigger = build_trigger(reminder.schedule_type, reminder.schedule_data, reminder.timezone)
        except Exception as exc:
            logger.error("Invalid schedule for reminder #%s: %s", reminder.id, exc)
            return False

        # For one-time reminders in the past, skip scheduling
        if reminder.schedule_type == "once":
            next_fire = trigger.get_next_fire_time(None, datetime.now(trigger.timezone))
            if next_fire is None:
                logger.info("One-time reminder #%s is already in the past; skipping.", reminder.id)
                return False

        self.scheduler.add_job(
            self._fire_reminder,
            trigger=trigger,
            id=job_id,
            args=[reminder.id],
            replace_existing=True,
            misfire_grace_time=300,
        )
        return True

    def remove_reminder(self, reminder_id: int) -> None:
        job_id = self._job_id(reminder_id)
        if self.scheduler.get_job(job_id) is not None:
            self.scheduler.remove_job(job_id)

    def get_job_next_run(self, reminder_id: int) -> datetime | None:
        job = self.scheduler.get_job(self._job_id(reminder_id))
        return job.next_run_time if job else None

    async def send_reminder_now(self, reminder: ReminderRecord) -> None:
        thread_id = reminder.thread_id if reminder.thread_id and reminder.thread_id > 0 else None
        await self.bot.send_message(
            chat_id=reminder.chat_id,
            message_thread_id=thread_id,
            text=reminder.text,
            disable_web_page_preview=True,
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
            # If the topic was deleted or message thread not found, pause to avoid repeated failures
            if "thread not found" in str(exc).lower() or "chat not found" in str(exc).lower():
                await self.db.set_reminder_active(reminder.id, False)
                self.remove_reminder(reminder.id)
        except Exception as exc:
            logger.exception("Unexpected error firing reminder #%s: %s", reminder.id, exc)
