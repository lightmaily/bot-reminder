from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from bot.database import DeliveryRecord, GroupRecord, ReadReceiptRecord, ReminderRecord, TopicRecord

if TYPE_CHECKING:
    import aiohttp
    import redis.asyncio as aioredis

logger = logging.getLogger(__name__)


class RedisStorageError(RuntimeError):
    """Raised when Redis / Upstash backend returns an error."""


class RedisDatabase:
    """
    Async Redis storage backend supporting BOTH:
      1. Standard Redis URL (Redis Cloud / redis.io, redis:// or rediss://) via redis.asyncio
      2. Upstash Redis REST API (HTTPS) via aiohttp
    """

    def __init__(
        self,
        *,
        redis_url: str | None = None,
        rest_url: str | None = None,
        rest_token: str | None = None,
        default_timezone: str = "Europe/Moscow",
        key_prefix: str = "botrem",
        executor: Callable[[list[Any]], Awaitable[Any]] | None = None,
    ) -> None:
        self.redis_url = redis_url
        self.rest_url = rest_url.rstrip("/") if rest_url else None
        self.rest_token = rest_token
        self.default_timezone = default_timezone
        self.prefix = key_prefix.rstrip(":")
        self._redis_client: aioredis.Redis | None = None
        self._session: aiohttp.ClientSession | None = None
        self._custom_executor = executor

    # ---------- Keys ----------

    @property
    def _k_groups(self) -> str:
        return f"{self.prefix}:groups"

    def _k_topics(self, chat_id: int) -> str:
        return f"{self.prefix}:topics:{chat_id}"

    @property
    def _k_reminders(self) -> str:
        return f"{self.prefix}:reminders"

    @property
    def _k_reminder_seq(self) -> str:
        return f"{self.prefix}:reminder_seq"

    @property
    def _k_user_tz(self) -> str:
        return f"{self.prefix}:user_tz"

    @property
    def _k_deliveries(self) -> str:
        return f"{self.prefix}:deliveries"

    @property
    def _k_rem_deliveries(self) -> str:
        return f"{self.prefix}:rem_deliveries"

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    # ---------- Lifecycle & Transport ----------

    async def connect(self) -> None:
        if self._custom_executor is None:
            if self.redis_url:
                import redis.asyncio as aioredis

                self._redis_client = aioredis.from_url(
                    self.redis_url,
                    decode_responses=True,
                    socket_keepalive=True,
                    socket_timeout=15,
                    health_check_interval=30,
                    retry_on_timeout=True,
                )
            elif self.rest_url and self.rest_token:
                import aiohttp

                self._session = aiohttp.ClientSession(
                    headers={
                        "Authorization": f"Bearer {self.rest_token}",
                        "Content-Type": "application/json",
                    },
                    timeout=aiohttp.ClientTimeout(total=15),
                )
            else:
                raise RedisStorageError("Neither redis_url nor Upstash REST credentials provided")

        pong = await self._cmd("PING")
        mode = "Redis (TCP)" if self._redis_client is not None else "Upstash Redis (REST)"
        logger.info("Connected to %s (PING -> %s)", mode, pong)

    async def close(self) -> None:
        if self._redis_client is not None:
            await self._redis_client.aclose()
            self._redis_client = None
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def _cmd(self, *args: Any) -> Any:
        payload = [str(a) for a in args]
        if self._custom_executor is not None:
            return await self._custom_executor(payload)

        if self._redis_client is not None:
            return await self._redis_client.execute_command(*payload)

        if self._session is None or self.rest_url is None:
            raise RuntimeError("RedisDatabase is not connected")

        async with self._session.post(self.rest_url, json=payload) as resp:
            data = await resp.json(content_type=None)
            if resp.status >= 400 or (isinstance(data, dict) and data.get("error")):
                err = data.get("error") if isinstance(data, dict) else str(data)
                raise RedisStorageError(f"Upstash command {payload[0]} failed ({resp.status}): {err}")
            return data.get("result")

    @staticmethod
    def _parse_hgetall(raw: Any) -> dict[str, str]:
        """Handles both dict and flat list [k1, v1, k2, v2, ...] responses."""
        if not raw:
            return {}
        if isinstance(raw, dict):
            return {str(k): str(v) for k, v in raw.items()}
        if isinstance(raw, list):
            return {str(raw[i]): str(raw[i + 1]) for i in range(0, len(raw) - 1, 2)}
        return {}

    # ---------- Groups ----------

    async def upsert_group(self, chat_id: int, title: str, is_forum: bool, is_active: bool = True) -> None:
        now = self._now_iso()
        record = {
            "chat_id": chat_id,
            "title": title,
            "is_forum": bool(is_forum),
            "is_active": bool(is_active),
            "updated_at": now,
        }
        await self._cmd("HSET", self._k_groups, str(chat_id), json.dumps(record, ensure_ascii=False))

        default_name = "General (Основная)" if is_forum else "Основной чат"
        topic_payload = {
            "chat_id": chat_id,
            "thread_id": 0,
            "name": default_name,
            "updated_at": now,
        }
        await self._cmd("HSETNX", self._k_topics(chat_id), "0", json.dumps(topic_payload, ensure_ascii=False))

    async def set_group_active(self, chat_id: int, is_active: bool) -> None:
        raw = await self._cmd("HGET", self._k_groups, str(chat_id))
        if not raw:
            return
        record = json.loads(raw)
        record["is_active"] = bool(is_active)
        record["updated_at"] = self._now_iso()
        await self._cmd("HSET", self._k_groups, str(chat_id), json.dumps(record, ensure_ascii=False))

    async def get_group(self, chat_id: int) -> GroupRecord | None:
        raw = await self._cmd("HGET", self._k_groups, str(chat_id))
        if not raw:
            return None
        d = json.loads(raw)
        return GroupRecord(
            chat_id=int(d["chat_id"]),
            title=str(d["title"]),
            is_forum=bool(d["is_forum"]),
            is_active=bool(d["is_active"]),
        )

    async def list_active_groups(self) -> list[GroupRecord]:
        raw = self._parse_hgetall(await self._cmd("HGETALL", self._k_groups))
        groups: list[GroupRecord] = []
        for val in raw.values():
            d = json.loads(val)
            if d.get("is_active", True):
                groups.append(
                    GroupRecord(
                        chat_id=int(d["chat_id"]),
                        title=str(d["title"]),
                        is_forum=bool(d["is_forum"]),
                        is_active=True,
                    )
                )
        groups.sort(key=lambda g: g.title.lower())
        return groups

    # ---------- Topics ----------

    async def upsert_topic(self, chat_id: int, thread_id: int, name: str, overwrite_name: bool = True) -> None:
        payload = json.dumps(
            {
                "chat_id": chat_id,
                "thread_id": thread_id,
                "name": name,
                "updated_at": self._now_iso(),
            },
            ensure_ascii=False,
        )
        cmd = "HSET" if overwrite_name else "HSETNX"
        await self._cmd(cmd, self._k_topics(chat_id), str(thread_id), payload)

    async def get_topic(self, chat_id: int, thread_id: int) -> TopicRecord | None:
        raw = await self._cmd("HGET", self._k_topics(chat_id), str(thread_id))
        if not raw:
            return None
        d = json.loads(raw)
        return TopicRecord(chat_id=int(d["chat_id"]), thread_id=int(d["thread_id"]), name=str(d["name"]))

    async def list_topics(self, chat_id: int) -> list[TopicRecord]:
        raw = self._parse_hgetall(await self._cmd("HGETALL", self._k_topics(chat_id)))
        topics = [
            TopicRecord(chat_id=int(d["chat_id"]), thread_id=int(d["thread_id"]), name=str(d["name"]))
            for d in (json.loads(v) for v in raw.values())
        ]
        topics.sort(key=lambda t: (0 if t.thread_id == 0 else 1, t.name.lower()))
        return topics

    # ---------- User Settings ----------

    async def get_user_timezone(self, user_id: int) -> str:
        val = await self._cmd("HGET", self._k_user_tz, str(user_id))
        return str(val) if val else self.default_timezone

    async def set_user_timezone(self, user_id: int, tz_name: str) -> None:
        await self._cmd("HSET", self._k_user_tz, str(user_id), tz_name)

    # ---------- Reminders ----------

    async def _enrich_reminder(
        self,
        d: dict[str, Any],
        groups_cache: dict[int, GroupRecord] | None = None,
        topics_cache: dict[tuple[int, int], str] | None = None,
    ) -> ReminderRecord:
        chat_id = int(d["chat_id"])
        thread_id = int(d["thread_id"])

        if groups_cache is not None and chat_id in groups_cache:
            group_title = groups_cache[chat_id].title
        else:
            grp = await self.get_group(chat_id)
            group_title = grp.title if grp else str(chat_id)

        if topics_cache is not None and (chat_id, thread_id) in topics_cache:
            topic_name = topics_cache[(chat_id, thread_id)]
        else:
            topic = await self.get_topic(chat_id, thread_id)
            topic_name = topic.name if topic else (
                "General (Основная)" if thread_id == 0 else f"Тема #{thread_id}"
            )

        return ReminderRecord(
            id=int(d["id"]),
            chat_id=chat_id,
            thread_id=thread_id,
            created_by=int(d["created_by"]),
            text=str(d["text"]),
            schedule_type=str(d["schedule_type"]),
            schedule_data=dict(d["schedule_data"]),
            timezone=str(d["timezone"]),
            is_active=bool(d["is_active"]),
            created_at=str(d["created_at"]),
            last_sent_at=d.get("last_sent_at"),
            group_title=group_title,
            topic_name=topic_name,
            track_reads=bool(d.get("track_reads", True)),
        )

    async def _load_groups_and_topics(
        self, chat_ids: set[int]
    ) -> tuple[dict[int, GroupRecord], dict[tuple[int, int], str]]:
        raw_groups = self._parse_hgetall(await self._cmd("HGETALL", self._k_groups))
        groups_map: dict[int, GroupRecord] = {}
        for val in raw_groups.values():
            gd = json.loads(val)
            cid = int(gd["chat_id"])
            groups_map[cid] = GroupRecord(
                chat_id=cid,
                title=str(gd["title"]),
                is_forum=bool(gd["is_forum"]),
                is_active=bool(gd.get("is_active", True)),
            )

        topics_map: dict[tuple[int, int], str] = {}
        for cid in chat_ids:
            raw_topics = self._parse_hgetall(await self._cmd("HGETALL", self._k_topics(cid)))
            for val in raw_topics.values():
                td = json.loads(val)
                topics_map[(cid, int(td["thread_id"]))] = str(td["name"])

        return groups_map, topics_map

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
        reminder_id = int(await self._cmd("INCR", self._k_reminder_seq))
        record = {
            "id": reminder_id,
            "chat_id": chat_id,
            "thread_id": thread_id,
            "created_by": created_by,
            "text": text,
            "schedule_type": schedule_type,
            "schedule_data": schedule_data,
            "timezone": tz_name,
            "is_active": True,
            "track_reads": True,
            "created_at": self._now_iso(),
            "last_sent_at": None,
        }
        await self._cmd("HSET", self._k_reminders, str(reminder_id), json.dumps(record, ensure_ascii=False))
        return await self._enrich_reminder(record)

    async def get_reminder(self, reminder_id: int) -> ReminderRecord | None:
        raw = await self._cmd("HGET", self._k_reminders, str(reminder_id))
        if not raw:
            return None
        return await self._enrich_reminder(json.loads(raw))

    async def list_reminders_for_chats(self, chat_ids: list[int], active_only: bool = False) -> list[ReminderRecord]:
        if not chat_ids:
            return []
        target_chats = set(chat_ids)
        raw_rems = self._parse_hgetall(await self._cmd("HGETALL", self._k_reminders))
        matched_dicts: list[dict[str, Any]] = []
        used_chats: set[int] = set()
        for val in raw_rems.values():
            d = json.loads(val)
            cid = int(d["chat_id"])
            if cid not in target_chats:
                continue
            if active_only and not d.get("is_active", True):
                continue
            matched_dicts.append(d)
            used_chats.add(cid)

        if not matched_dicts:
            return []

        groups_map, topics_map = await self._load_groups_and_topics(used_chats)
        records = [await self._enrich_reminder(d, groups_map, topics_map) for d in matched_dicts]
        records.sort(key=lambda r: (r.group_title.lower(), r.thread_id, 0 if r.is_active else 1, -r.id))
        return records

    async def list_all_active_reminders(self) -> list[ReminderRecord]:
        raw_rems = self._parse_hgetall(await self._cmd("HGETALL", self._k_reminders))
        if not raw_rems:
            return []

        dicts = [json.loads(v) for v in raw_rems.values()]
        active_dicts = [d for d in dicts if d.get("is_active", True)]
        if not active_dicts:
            return []

        used_chats = {int(d["chat_id"]) for d in active_dicts}
        groups_map, topics_map = await self._load_groups_and_topics(used_chats)

        result: list[ReminderRecord] = []
        for d in active_dicts:
            grp = groups_map.get(int(d["chat_id"]))
            if grp and not grp.is_active:
                continue
            result.append(await self._enrich_reminder(d, groups_map, topics_map))
        return result

    async def _mutate_reminder(self, reminder_id: int, mutator: Callable[[dict[str, Any]], None]) -> None:
        raw = await self._cmd("HGET", self._k_reminders, str(reminder_id))
        if not raw:
            return
        d = json.loads(raw)
        mutator(d)
        await self._cmd("HSET", self._k_reminders, str(reminder_id), json.dumps(d, ensure_ascii=False))

    async def update_reminder_text(self, reminder_id: int, new_text: str) -> None:
        await self._mutate_reminder(reminder_id, lambda d: d.__setitem__("text", new_text))

    async def update_reminder_schedule(
        self,
        reminder_id: int,
        schedule_type: str,
        schedule_data: dict[str, Any],
        tz_name: str,
    ) -> None:
        def _apply(d: dict[str, Any]) -> None:
            d["schedule_type"] = schedule_type
            d["schedule_data"] = schedule_data
            d["timezone"] = tz_name

        await self._mutate_reminder(reminder_id, _apply)

    async def set_reminder_active(self, reminder_id: int, is_active: bool) -> None:
        await self._mutate_reminder(reminder_id, lambda d: d.__setitem__("is_active", bool(is_active)))

    async def mark_reminder_sent(self, reminder_id: int, disable: bool = False) -> None:
        now = self._now_iso()

        def _apply(d: dict[str, Any]) -> None:
            d["last_sent_at"] = now
            if disable:
                d["is_active"] = False

        await self._mutate_reminder(reminder_id, _apply)

    async def delete_reminder(self, reminder_id: int) -> None:
        raw_idx = await self._cmd("HGET", self._k_rem_deliveries, str(reminder_id))
        if raw_idx:
            for dkey in json.loads(raw_idx):
                await self._cmd("HDEL", self._k_deliveries, str(dkey))
            await self._cmd("HDEL", self._k_rem_deliveries, str(reminder_id))
        await self._cmd("HDEL", self._k_reminders, str(reminder_id))

    async def set_reminder_track_reads(self, reminder_id: int, track_reads: bool) -> None:
        await self._mutate_reminder(reminder_id, lambda d: d.__setitem__("track_reads", bool(track_reads)))

    # ---------- Deliveries & Read Receipts ----------

    @staticmethod
    def _delivery_key(chat_id: int, message_id: int) -> str:
        return f"{chat_id}:{message_id}"

    @staticmethod
    def _parse_delivery(d: dict[str, Any]) -> DeliveryRecord:
        readers_dict = d.get("readers", {})
        readers = [
            ReadReceiptRecord(
                user_id=int(r["user_id"]),
                full_name=str(r["full_name"]),
                username=r.get("username"),
                read_at=str(r["read_at"]),
            )
            for r in readers_dict.values()
        ]
        readers.sort(key=lambda r: r.read_at)
        return DeliveryRecord(
            reminder_id=int(d["reminder_id"]),
            chat_id=int(d["chat_id"]),
            thread_id=int(d["thread_id"]),
            message_id=int(d["message_id"]),
            sent_at=str(d["sent_at"]),
            readers=readers,
        )

    async def record_delivery(
        self,
        reminder_id: int,
        chat_id: int,
        thread_id: int,
        message_id: int,
    ) -> None:
        dkey = self._delivery_key(chat_id, message_id)
        payload = {
            "reminder_id": reminder_id,
            "chat_id": chat_id,
            "thread_id": thread_id,
            "message_id": message_id,
            "sent_at": self._now_iso(),
            "readers": {},
        }
        await self._cmd("HSET", self._k_deliveries, dkey, json.dumps(payload, ensure_ascii=False))

        raw_idx = await self._cmd("HGET", self._k_rem_deliveries, str(reminder_id))
        keys: list[str] = json.loads(raw_idx) if raw_idx else []
        if dkey in keys:
            keys.remove(dkey)
        keys.insert(0, dkey)
        # Keep only the 10 most recent deliveries per reminder to keep Redis compact
        if len(keys) > 10:
            for old_key in keys[10:]:
                await self._cmd("HDEL", self._k_deliveries, old_key)
            keys = keys[:10]
        await self._cmd("HSET", self._k_rem_deliveries, str(reminder_id), json.dumps(keys))

    async def get_delivery(self, chat_id: int, message_id: int) -> DeliveryRecord | None:
        raw = await self._cmd("HGET", self._k_deliveries, self._delivery_key(chat_id, message_id))
        if not raw:
            return None
        return self._parse_delivery(json.loads(raw))

    async def mark_delivery_read(
        self,
        chat_id: int,
        message_id: int,
        user_id: int,
        full_name: str,
        username: str | None,
    ) -> tuple[bool, DeliveryRecord | None]:
        dkey = self._delivery_key(chat_id, message_id)
        raw = await self._cmd("HGET", self._k_deliveries, dkey)
        if not raw:
            return False, None
        d = json.loads(raw)
        readers = d.setdefault("readers", {})
        uid_str = str(user_id)
        already = uid_str in readers
        if not already:
            readers[uid_str] = {
                "user_id": user_id,
                "full_name": full_name,
                "username": username,
                "read_at": self._now_iso(),
            }
            await self._cmd("HSET", self._k_deliveries, dkey, json.dumps(d, ensure_ascii=False))
        return already, self._parse_delivery(d)

    async def list_reminder_deliveries(self, reminder_id: int, limit: int = 5) -> list[DeliveryRecord]:
        raw_idx = await self._cmd("HGET", self._k_rem_deliveries, str(reminder_id))
        if not raw_idx:
            return []
        keys: list[str] = json.loads(raw_idx)[:limit]
        result: list[DeliveryRecord] = []
        for dkey in keys:
            raw = await self._cmd("HGET", self._k_deliveries, str(dkey))
            if raw:
                result.append(self._parse_delivery(json.loads(raw)))
        return result


# Backward-compatible alias
UpstashRedisDatabase = RedisDatabase
