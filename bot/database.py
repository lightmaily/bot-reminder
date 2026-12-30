from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import aiosqlite


@dataclass
class GroupRecord:
    chat_id: int
    title: str
    is_forum: bool
    is_active: bool


@dataclass
class TopicRecord:
    chat_id: int
    thread_id: int  # 0 means General / main chat
    name: str


@dataclass
class ReadReceiptRecord:
    user_id: int
    full_name: str
    username: str | None
    read_at: str


@dataclass
class DeliveryRecord:
    reminder_id: int
    chat_id: int
    thread_id: int
    message_id: int
    sent_at: str
    readers: list[ReadReceiptRecord]


@dataclass
class ReminderRecord:
    id: int
    chat_id: int
    thread_id: int
    created_by: int
    text: str
    schedule_type: str
    schedule_data: dict[str, Any]
    timezone: str
    is_active: bool
    created_at: str
    last_sent_at: str | None
    group_title: str = ""
    topic_name: str = ""
    track_reads: bool = True


class Database:
    def __init__(self, db_path: Path | str, default_timezone: str = "Europe/Moscow") -> None:
        self.db_path = Path(db_path)
        self.default_timezone = default_timezone
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        import aiosqlite

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA foreign_keys = ON;")
        await self._init_schema()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected")
        return self._conn

    async def _init_schema(self) -> None:
        await self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS groups (
                chat_id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                is_forum INTEGER NOT NULL DEFAULT 1,
                is_active INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS topics (
                chat_id INTEGER NOT NULL,
                thread_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (chat_id, thread_id),
                FOREIGN KEY (chat_id) REFERENCES groups(chat_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                thread_id INTEGER NOT NULL DEFAULT 0,
                created_by INTEGER NOT NULL,
                text TEXT NOT NULL,
                schedule_type TEXT NOT NULL,
                schedule_data TEXT NOT NULL,
                timezone TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                last_sent_at TEXT,
                FOREIGN KEY (chat_id) REFERENCES groups(chat_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS user_settings (
                user_id INTEGER PRIMARY KEY,
                timezone TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS deliveries (
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                reminder_id INTEGER NOT NULL,
                thread_id INTEGER NOT NULL DEFAULT 0,
                sent_at TEXT NOT NULL,
                PRIMARY KEY (chat_id, message_id)
            );

            CREATE TABLE IF NOT EXISTS delivery_reads (
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                full_name TEXT NOT NULL,
                username TEXT,
                read_at TEXT NOT NULL,
                PRIMARY KEY (chat_id, message_id, user_id),
                FOREIGN KEY (chat_id, message_id) REFERENCES deliveries(chat_id, message_id) ON DELETE CASCADE
            );
            """
        )
        # Safe migration for track_reads column on existing SQLite DBs
        try:
            await self.conn.execute("ALTER TABLE reminders ADD COLUMN track_reads INTEGER NOT NULL DEFAULT 1")
        except Exception:
            pass
        await self.conn.commit()

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    # ---------- Groups ----------

    async def upsert_group(self, chat_id: int, title: str, is_forum: bool, is_active: bool = True) -> None:
        now = self._now_iso()
        await self.conn.execute(
            """
            INSERT INTO groups (chat_id, title, is_forum, is_active, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                title = excluded.title,
                is_forum = excluded.is_forum,
                is_active = excluded.is_active,
                updated_at = excluded.updated_at
            """,
            (chat_id, title, int(is_forum), int(is_active), now),
        )
        # Ensure General / main chat topic (thread_id=0) always exists
        default_name = "General (Основная)" if is_forum else "Основной чат"
        await self.conn.execute(
            """
            INSERT OR IGNORE INTO topics (chat_id, thread_id, name, updated_at)
            VALUES (?, 0, ?, ?)
            """,
            (chat_id, default_name, now),
        )
        await self.conn.commit()

    async def set_group_active(self, chat_id: int, is_active: bool) -> None:
        await self.conn.execute(
            "UPDATE groups SET is_active = ?, updated_at = ? WHERE chat_id = ?",
            (int(is_active), self._now_iso(), chat_id),
        )
        await self.conn.commit()

    async def get_group(self, chat_id: int) -> GroupRecord | None:
        async with self.conn.execute(
            "SELECT chat_id, title, is_forum, is_active FROM groups WHERE chat_id = ?",
            (chat_id,),
        ) as cursor:
            row = await cursor.fetchone()
            if not row:
                return None
            return GroupRecord(
                chat_id=row["chat_id"],
                title=row["title"],
                is_forum=bool(row["is_forum"]),
                is_active=bool(row["is_active"]),
            )

    async def list_active_groups(self) -> list[GroupRecord]:
        async with self.conn.execute(
            "SELECT chat_id, title, is_forum, is_active FROM groups WHERE is_active = 1 ORDER BY title COLLATE NOCASE"
        ) as cursor:
            rows = await cursor.fetchall()
            return [
                GroupRecord(
                    chat_id=r["chat_id"],
                    title=r["title"],
                    is_forum=bool(r["is_forum"]),
                    is_active=bool(r["is_active"]),
                )
                for r in rows
            ]

    # ---------- Topics ----------

    async def upsert_topic(self, chat_id: int, thread_id: int, name: str, overwrite_name: bool = True) -> None:
        now = self._now_iso()
        if overwrite_name:
            await self.conn.execute(
                """
                INSERT INTO topics (chat_id, thread_id, name, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(chat_id, thread_id) DO UPDATE SET
                    name = excluded.name,
                    updated_at = excluded.updated_at
                """,
                (chat_id, thread_id, name, now),
            )
        else:
            await self.conn.execute(
                """
                INSERT OR IGNORE INTO topics (chat_id, thread_id, name, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (chat_id, thread_id, name, now),
            )
        await self.conn.commit()

    async def get_topic(self, chat_id: int, thread_id: int) -> TopicRecord | None:
        async with self.conn.execute(
            "SELECT chat_id, thread_id, name FROM topics WHERE chat_id = ? AND thread_id = ?",
            (chat_id, thread_id),
        ) as cursor:
            row = await cursor.fetchone()
            if not row:
                return None
            return TopicRecord(chat_id=row["chat_id"], thread_id=row["thread_id"], name=row["name"])

    async def list_topics(self, chat_id: int) -> list[TopicRecord]:
        async with self.conn.execute(
            """
            SELECT chat_id, thread_id, name
            FROM topics
            WHERE chat_id = ?
            ORDER BY CASE WHEN thread_id = 0 THEN 0 ELSE 1 END, name COLLATE NOCASE
            """,
            (chat_id,),
        ) as cursor:
            rows = await cursor.fetchall()
            return [TopicRecord(chat_id=r["chat_id"], thread_id=r["thread_id"], name=r["name"]) for r in rows]

    # ---------- User Settings ----------

    async def get_user_timezone(self, user_id: int) -> str:
        async with self.conn.execute(
            "SELECT timezone FROM user_settings WHERE user_id = ?",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
            return row["timezone"] if row else self.default_timezone

    async def set_user_timezone(self, user_id: int, tz_name: str) -> None:
        await self.conn.execute(
            """
            INSERT INTO user_settings (user_id, timezone)
            VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET timezone = excluded.timezone
            """,
            (user_id, tz_name),
        )
        await self.conn.commit()

    # ---------- Reminders ----------

    def _row_to_reminder(self, row: aiosqlite.Row) -> ReminderRecord:
        return ReminderRecord(
            id=row["id"],
            chat_id=row["chat_id"],
            thread_id=row["thread_id"],
            created_by=row["created_by"],
            text=row["text"],
            schedule_type=row["schedule_type"],
            schedule_data=json.loads(row["schedule_data"]),
            timezone=row["timezone"],
            is_active=bool(row["is_active"]),
            created_at=row["created_at"],
            last_sent_at=row["last_sent_at"],
            group_title=row["group_title"] if "group_title" in row.keys() and row["group_title"] else str(row["chat_id"]),
            topic_name=row["topic_name"] if "topic_name" in row.keys() and row["topic_name"] else (
                "General (Основная)" if row["thread_id"] == 0 else f"Тема #{row['thread_id']}"
            ),
            track_reads=bool(row["track_reads"]) if "track_reads" in row.keys() else True,
        )

    async def create_reminder(
        self,
        chat_id: int,
        thread_id: int,
        created_by: int,
        text: str,
        schedule_type: str,
        schedule_data: dict[str, Any],
        tz_name: str,
    ) -> ReminderRecord:
        now = self._now_iso()
        cursor = await self.conn.execute(
            """
            INSERT INTO reminders (
                chat_id, thread_id, created_by, text,
                schedule_type, schedule_data, timezone, is_active, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (
                chat_id,
                thread_id,
                created_by,
                text,
                schedule_type,
                json.dumps(schedule_data, ensure_ascii=False),
                tz_name,
                now,
            ),
        )
        await self.conn.commit()
        reminder_id = cursor.lastrowid
        assert reminder_id is not None
        rec = await self.get_reminder(reminder_id)
        assert rec is not None
        return rec

    async def get_reminder(self, reminder_id: int) -> ReminderRecord | None:
        async with self.conn.execute(
            """
            SELECT r.*, g.title AS group_title, t.name AS topic_name
            FROM reminders r
            LEFT JOIN groups g ON g.chat_id = r.chat_id
            LEFT JOIN topics t ON t.chat_id = r.chat_id AND t.thread_id = r.thread_id
            WHERE r.id = ?
            """,
            (reminder_id,),
        ) as cursor:
            row = await cursor.fetchone()
            return self._row_to_reminder(row) if row else None

    async def list_reminders_for_chats(self, chat_ids: list[int], active_only: bool = False) -> list[ReminderRecord]:
        if not chat_ids:
            return []
        placeholders = ",".join("?" for _ in chat_ids)
        active_clause = "AND r.is_active = 1" if active_only else ""
        query = f"""
            SELECT r.*, g.title AS group_title, t.name AS topic_name
            FROM reminders r
            LEFT JOIN groups g ON g.chat_id = r.chat_id
            LEFT JOIN topics t ON t.chat_id = r.chat_id AND t.thread_id = r.thread_id
            WHERE r.chat_id IN ({placeholders}) {active_clause}
            ORDER BY g.title COLLATE NOCASE, t.thread_id, r.is_active DESC, r.id DESC
        """
        async with self.conn.execute(query, chat_ids) as cursor:
            rows = await cursor.fetchall()
            return [self._row_to_reminder(r) for r in rows]

    async def list_all_active_reminders(self) -> list[ReminderRecord]:
        async with self.conn.execute(
            """
            SELECT r.*, g.title AS group_title, t.name AS topic_name
            FROM reminders r
            JOIN groups g ON g.chat_id = r.chat_id AND g.is_active = 1
            LEFT JOIN topics t ON t.chat_id = r.chat_id AND t.thread_id = r.thread_id
            WHERE r.is_active = 1
            """
        ) as cursor:
            rows = await cursor.fetchall()
            return [self._row_to_reminder(r) for r in rows]

    async def update_reminder_text(self, reminder_id: int, new_text: str) -> None:
        await self.conn.execute(
            "UPDATE reminders SET text = ? WHERE id = ?",
            (new_text, reminder_id),
        )
        await self.conn.commit()

    async def update_reminder_schedule(
        self,
        reminder_id: int,
        schedule_type: str,
        schedule_data: dict[str, Any],
        tz_name: str,
    ) -> None:
        await self.conn.execute(
            """
            UPDATE reminders
            SET schedule_type = ?, schedule_data = ?, timezone = ?
            WHERE id = ?
            """,
            (schedule_type, json.dumps(schedule_data, ensure_ascii=False), tz_name, reminder_id),
        )
        await self.conn.commit()

    async def set_reminder_active(self, reminder_id: int, is_active: bool) -> None:
        await self.conn.execute(
            "UPDATE reminders SET is_active = ? WHERE id = ?",
            (int(is_active), reminder_id),
        )
        await self.conn.commit()

    async def mark_reminder_sent(self, reminder_id: int, disable: bool = False) -> None:
        now = self._now_iso()
        if disable:
            await self.conn.execute(
                "UPDATE reminders SET last_sent_at = ?, is_active = 0 WHERE id = ?",
                (now, reminder_id),
            )
        else:
            await self.conn.execute(
                "UPDATE reminders SET last_sent_at = ? WHERE id = ?",
                (now, reminder_id),
            )
        await self.conn.commit()

    async def delete_reminder(self, reminder_id: int) -> None:
        await self.conn.execute("DELETE FROM deliveries WHERE reminder_id = ?", (reminder_id,))
        await self.conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
        await self.conn.commit()

    async def set_reminder_track_reads(self, reminder_id: int, track_reads: bool) -> None:
        await self.conn.execute(
            "UPDATE reminders SET track_reads = ? WHERE id = ?",
            (int(track_reads), reminder_id),
        )
        await self.conn.commit()

    # ---------- Deliveries & Read Receipts ----------

    async def record_delivery(
        self,
        reminder_id: int,
        chat_id: int,
        thread_id: int,
        message_id: int,
    ) -> None:
        await self.conn.execute(
            """
            INSERT OR REPLACE INTO deliveries (chat_id, message_id, reminder_id, thread_id, sent_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (chat_id, message_id, reminder_id, thread_id, self._now_iso()),
        )
        await self.conn.commit()

    async def _fetch_readers(self, chat_id: int, message_id: int) -> list[ReadReceiptRecord]:
        async with self.conn.execute(
            """
            SELECT user_id, full_name, username, read_at
            FROM delivery_reads
            WHERE chat_id = ? AND message_id = ?
            ORDER BY read_at ASC
            """,
            (chat_id, message_id),
        ) as cursor:
            rows = await cursor.fetchall()
            return [
                ReadReceiptRecord(
                    user_id=r["user_id"],
                    full_name=r["full_name"],
                    username=r["username"],
                    read_at=r["read_at"],
                )
                for r in rows
            ]

    async def get_delivery(self, chat_id: int, message_id: int) -> DeliveryRecord | None:
        async with self.conn.execute(
            """
            SELECT reminder_id, chat_id, thread_id, message_id, sent_at
            FROM deliveries
            WHERE chat_id = ? AND message_id = ?
            """,
            (chat_id, message_id),
        ) as cursor:
            row = await cursor.fetchone()
            if not row:
                return None
            readers = await self._fetch_readers(chat_id, message_id)
            return DeliveryRecord(
                reminder_id=row["reminder_id"],
                chat_id=row["chat_id"],
                thread_id=row["thread_id"],
                message_id=row["message_id"],
                sent_at=row["sent_at"],
                readers=readers,
            )

    async def mark_delivery_read(
        self,
        chat_id: int,
        message_id: int,
        user_id: int,
        full_name: str,
        username: str | None,
    ) -> tuple[bool, DeliveryRecord | None]:
        delivery = await self.get_delivery(chat_id, message_id)
        if delivery is None:
            return False, None
        already = any(r.user_id == user_id for r in delivery.readers)
        if not already:
            await self.conn.execute(
                """
                INSERT OR IGNORE INTO delivery_reads (chat_id, message_id, user_id, full_name, username, read_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (chat_id, message_id, user_id, full_name, username, self._now_iso()),
            )
            await self.conn.commit()
            delivery = await self.get_delivery(chat_id, message_id)
        return already, delivery

    async def list_reminder_deliveries(self, reminder_id: int, limit: int = 5) -> list[DeliveryRecord]:
        async with self.conn.execute(
            """
            SELECT reminder_id, chat_id, thread_id, message_id, sent_at
            FROM deliveries
            WHERE reminder_id = ?
            ORDER BY sent_at DESC
            LIMIT ?
            """,
            (reminder_id, limit),
        ) as cursor:
            rows = await cursor.fetchall()
            result: list[DeliveryRecord] = []
            for row in rows:
                readers = await self._fetch_readers(row["chat_id"], row["message_id"])
                result.append(
                    DeliveryRecord(
                        reminder_id=row["reminder_id"],
                        chat_id=row["chat_id"],
                        thread_id=row["thread_id"],
                        message_id=row["message_id"],
                        sent_at=row["sent_at"],
                        readers=readers,
                    )
                )
            return result
