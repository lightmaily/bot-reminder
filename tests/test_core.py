from __future__ import annotations

import unittest
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from bot.redis_database import UpstashRedisDatabase
from bot.schedule_utils import (
    build_message_link,
    format_schedule_ru,
    parse_datetime_str,
    parse_interval_str,
    parse_multiple_times_str,
    parse_time_str,
    parse_timezone_input,
    parse_topic_link,
)


class FakeUpstashExecutor:
    """In-memory subset of Redis commands matching Upstash REST API semantics."""

    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, str]] = {}
        self.counters: dict[str, int] = {}

    async def __call__(self, cmd: list[Any]) -> Any:
        op = str(cmd[0]).upper()
        if op == "PING":
            return "PONG"
        if op == "HSET":
            key, field, value = cmd[1], cmd[2], cmd[3]
            self.hashes.setdefault(key, {})[field] = value
            return 1
        if op == "HSETNX":
            key, field, value = cmd[1], cmd[2], cmd[3]
            bucket = self.hashes.setdefault(key, {})
            if field in bucket:
                return 0
            bucket[field] = value
            return 1
        if op == "HGET":
            key, field = cmd[1], cmd[2]
            return self.hashes.get(key, {}).get(field)
        if op == "HGETALL":
            key = cmd[1]
            flat: list[str] = []
            for k, v in self.hashes.get(key, {}).items():
                flat.extend([k, v])
            return flat
        if op == "HDEL":
            key, field = cmd[1], cmd[2]
            return 1 if self.hashes.get(key, {}).pop(field, None) is not None else 0
        if op == "INCR":
            key = cmd[1]
            self.counters[key] = self.counters.get(key, 0) + 1
            return self.counters[key]
        raise AssertionError(f"Unsupported Redis command in test: {cmd}")


class TestScheduleUtils(unittest.TestCase):
    def test_parse_time_str(self) -> None:
        self.assertEqual(parse_time_str("9:05"), (9, 5))
        self.assertEqual(parse_time_str("23:59"), (23, 59))
        self.assertEqual(parse_time_str("08.30"), (8, 30))
        self.assertIsNone(parse_time_str("24:00"))
        self.assertIsNone(parse_time_str("12:60"))
        self.assertIsNone(parse_time_str("abc"))

    def test_parse_datetime_str(self) -> None:
        dt = parse_datetime_str("31.12.2026 10:15", "Asia/Yekaterinburg")
        self.assertIsNotNone(dt)
        assert dt is not None
        self.assertEqual(dt.year, 2026)
        self.assertEqual(dt.month, 12)
        self.assertEqual(dt.day, 31)
        self.assertEqual(dt.hour, 10)
        self.assertEqual(dt.minute, 15)
        self.assertEqual(dt.tzinfo, ZoneInfo("Asia/Yekaterinburg"))

        dt_iso = parse_datetime_str("2027-01-05 09:00", "UTC")
        self.assertIsNotNone(dt_iso)
        assert dt_iso is not None
        self.assertEqual((dt_iso.year, dt_iso.month, dt_iso.day), (2027, 1, 5))

        self.assertIsNone(parse_datetime_str("32.13.2026 10:00", "UTC"))

    def test_parse_interval_str(self) -> None:
        self.assertEqual(parse_interval_str("30м"), ("minutes", 30))
        self.assertEqual(parse_interval_str("45 min"), ("minutes", 45))
        self.assertEqual(parse_interval_str("4ч"), ("hours", 4))
        self.assertEqual(parse_interval_str("2 часа"), ("hours", 2))
        self.assertEqual(parse_interval_str("3д"), ("days", 3))
        self.assertEqual(parse_interval_str("1 day"), ("days", 1))
        self.assertIsNone(parse_interval_str("2м"))
        self.assertIsNone(parse_interval_str("0ч"))

    def test_parse_topic_link(self) -> None:
        self.assertEqual(
            parse_topic_link("https://t.me/c/1234567890/42"),
            (-1001234567890, 42),
        )
        self.assertEqual(
            parse_topic_link("https://t.me/c/1234567890/42/999 Отчёты"),
            (-1001234567890, 42),
        )
        self.assertEqual(
            parse_topic_link("https://t.me/c/1234567890/1"),
            (-1001234567890, 0),
        )
        self.assertIsNone(parse_topic_link("https://t.me/username/123"))

    def test_parse_timezone_input(self) -> None:
        self.assertEqual(parse_timezone_input("Europe/Moscow"), "Europe/Moscow")
        self.assertEqual(parse_timezone_input("UTC+5"), "Etc/GMT-5")
        self.assertEqual(parse_timezone_input("+3"), "Etc/GMT-3")
        self.assertEqual(parse_timezone_input("UTC-4"), "Etc/GMT+4")
        self.assertEqual(parse_timezone_input("UTC+0"), "UTC")
        self.assertIsNone(parse_timezone_input("Mars/Olympus"))

    def test_format_schedule_ru(self) -> None:
        self.assertEqual(
            format_schedule_ru("daily", {"hour": 9, "minute": 5}),
            "Каждый день в 09:05",
        )
        self.assertEqual(
            format_schedule_ru("weekly", {"days": [0, 1, 2, 3, 4], "hour": 10, "minute": 0}),
            "По будням (Пн–Пт) в 10:00",
        )
        self.assertEqual(
            format_schedule_ru("weekly", {"days": [0, 2, 4], "hour": 18, "minute": 30}),
            "Пн, Ср, Пт в 18:30",
        )
        self.assertEqual(
            format_schedule_ru("monthly", {"day": "last", "hour": 12, "minute": 0}),
            "Раз в месяц: последний день в 12:00",
        )
        self.assertEqual(
            format_schedule_ru("interval", {"unit": "hours", "value": 6}),
            "Каждые 6 ч.",
        )
        dt = datetime(2026, 12, 31, 10, 0, tzinfo=ZoneInfo("UTC"))
        self.assertEqual(
            format_schedule_ru("once", {"run_at": dt.isoformat()}),
            "Один раз: 31.12.2026 в 10:00",
        )
        # Multi-time & every-N-weeks formatting
        self.assertEqual(
            format_schedule_ru("daily", {"times": ["09:00", "18:00"]}),
            "Каждый день 2 раз(а)/день (09:00, 18:00)",
        )
        self.assertEqual(
            format_schedule_ru("weekly", {"days": [1, 3], "times": ["10:00", "17:00"], "every_weeks": 2}),
            "Раз в 2 нед. (Вт, Чт) · 2 раз(а)/день (10:00, 17:00)",
        )

    def test_parse_multiple_times_and_message_link(self) -> None:
        self.assertEqual(parse_multiple_times_str("9:00, 18:30"), ["09:00", "18:30"])
        self.assertEqual(parse_multiple_times_str("14:00 09:00 14:00"), ["09:00", "14:00"])
        self.assertIsNone(parse_multiple_times_str("25:00"))
        self.assertEqual(
            build_message_link(-1001234567890, 42, 555),
            "https://t.me/c/1234567890/42/555",
        )
        self.assertEqual(
            build_message_link(-1001234567890, 0, 555),
            "https://t.me/c/1234567890/555",
        )


class TestUpstashRedisDatabase(unittest.IsolatedAsyncioTestCase):
    async def test_full_crud_flow(self) -> None:
        executor = FakeUpstashExecutor()
        db = UpstashRedisDatabase(
            rest_url="https://fake.upstash.io",
            rest_token="fake-token",
            default_timezone="Asia/Yekaterinburg",
            executor=executor,
        )
        await db.connect()

        # Groups & auto-created General topic
        await db.upsert_group(-100111, "Команда А", is_forum=True)
        grp = await db.get_group(-100111)
        self.assertIsNotNone(grp)
        assert grp is not None
        self.assertEqual(grp.title, "Команда А")

        topics = await db.list_topics(-100111)
        self.assertEqual(len(topics), 1)
        self.assertEqual(topics[0].thread_id, 0)

        # Add named topic & verify overwrite_name=False preserves it
        await db.upsert_topic(-100111, 42, "Отчёты", overwrite_name=True)
        await db.upsert_topic(-100111, 42, "Тема #42", overwrite_name=False)
        t42 = await db.get_topic(-100111, 42)
        assert t42 is not None
        self.assertEqual(t42.name, "Отчёты")

        # User timezone
        self.assertEqual(await db.get_user_timezone(777), "Asia/Yekaterinburg")
        await db.set_user_timezone(777, "Europe/Moscow")
        self.assertEqual(await db.get_user_timezone(777), "Europe/Moscow")

        # Create, read, update, pause, mark sent, delete reminder
        rem = await db.create_reminder(
            chat_id=-100111,
            thread_id=42,
            created_by=777,
            text="Сдать отчёт!",
            schedule_type="daily",
            schedule_data={"hour": 18, "minute": 0},
            tz_name="Europe/Moscow",
        )
        self.assertEqual(rem.id, 1)
        self.assertEqual(rem.group_title, "Команда А")
        self.assertEqual(rem.topic_name, "Отчёты")

        await db.update_reminder_text(rem.id, "Сдать недельный отчёт!")
        await db.update_reminder_schedule(rem.id, "interval", {"unit": "hours", "value": 4}, "UTC")
        fetched = await db.get_reminder(rem.id)
        assert fetched is not None
        self.assertEqual(fetched.text, "Сдать недельный отчёт!")
        self.assertEqual(fetched.schedule_type, "interval")

        all_active = await db.list_all_active_reminders()
        self.assertEqual(len(all_active), 1)

        await db.mark_reminder_sent(rem.id, disable=True)
        fetched2 = await db.get_reminder(rem.id)
        assert fetched2 is not None
        self.assertFalse(fetched2.is_active)
        self.assertIsNotNone(fetched2.last_sent_at)
        self.assertEqual(len(await db.list_all_active_reminders()), 0)

        # Deliveries & read receipts
        await db.record_delivery(rem.id, -100111, 42, 9001)
        already1, deliv1 = await db.mark_delivery_read(-100111, 9001, 501, "Иван Иванов", "ivan")
        self.assertFalse(already1)
        assert deliv1 is not None
        self.assertEqual(len(deliv1.readers), 1)
        already2, deliv2 = await db.mark_delivery_read(-100111, 9001, 501, "Иван Иванов", "ivan")
        self.assertTrue(already2)
        assert deliv2 is not None
        self.assertEqual(len(deliv2.readers), 1)
        _, deliv3 = await db.mark_delivery_read(-100111, 9001, 502, "Анна", None)
        assert deliv3 is not None
        self.assertEqual(len(deliv3.readers), 2)

        deliveries = await db.list_reminder_deliveries(rem.id, limit=5)
        self.assertEqual(len(deliveries), 1)
        self.assertEqual(len(deliveries[0].readers), 2)

        await db.set_reminder_track_reads(rem.id, False)
        fetched3 = await db.get_reminder(rem.id)
        assert fetched3 is not None
        self.assertFalse(fetched3.track_reads)

        await db.delete_reminder(rem.id)
        self.assertIsNone(await db.get_reminder(rem.id))
        await db.close()


if __name__ == "__main__":
    unittest.main()
