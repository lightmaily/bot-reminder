from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

WEEKDAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
WEEKDAYS_CRON = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

POPULAR_TIMEZONES: list[tuple[str, str]] = [
    ("Europe/Kaliningrad", "Калининград (UTC+2)"),
    ("Europe/Moscow", "Москва / Минск (UTC+3)"),
    ("Europe/Samara", "Самара (UTC+4)"),
    ("Asia/Yekaterinburg", "Екатеринбург / Астана (UTC+5)"),
    ("Asia/Omsk", "Омск / Бишкек (UTC+6)"),
    ("Asia/Novosibirsk", "Новосибирск / Красноярск (UTC+7)"),
    ("Asia/Irkutsk", "Иркутск (UTC+8)"),
    ("Asia/Vladivostok", "Владивосток (UTC+10)"),
    ("UTC", "UTC (UTC+0)"),
]


def format_tz_short(tz_name: str) -> str:
    try:
        tz = ZoneInfo(tz_name)
        now = datetime.now(tz)
        offset = now.utcoffset()
        if offset is None:
            return tz_name
        total_minutes = int(offset.total_seconds() // 60)
        sign = "+" if total_minutes >= 0 else "-"
        hours, minutes = divmod(abs(total_minutes), 60)
        if minutes:
            return f"{tz_name} (UTC{sign}{hours}:{minutes:02d})"
        return f"{tz_name} (UTC{sign}{hours})"
    except Exception:
        return tz_name


def parse_timezone_input(raw: str) -> str | None:
    """Accepts an IANA timezone name like 'Europe/Moscow' or 'UTC+5' / '+5'."""
    text = raw.strip()
    if not text:
        return None

    # Direct IANA name
    try:
        ZoneInfo(text)
        return text
    except Exception:
        pass

    # UTC offset like UTC+5, UTC-3, +5
    m = re.fullmatch(r"(?:UTC|GMT)?\s*([+-]?\d{1,2})", text, flags=re.IGNORECASE)
    if m:
        offset = int(m.group(1))
        if -12 <= offset <= 14:
            # Etc/GMT uses inverted signs (Etc/GMT-5 == UTC+5)
            if offset == 0:
                return "UTC"
            sign = "-" if offset > 0 else "+"
            tz_name = f"Etc/GMT{sign}{abs(offset)}"
            try:
                ZoneInfo(tz_name)
                return tz_name
            except Exception:
                return None

    return None


def parse_time_str(raw: str) -> tuple[int, int] | None:
    """Parse 'HH:MM', 'H:MM', or 'HH.MM' into (hour, minute)."""
    m = re.fullmatch(r"\s*(\d{1,2})[:.\-\s](\d{2})\s*", raw)
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2))
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return hour, minute
    return None


def parse_datetime_str(raw: str, tz_name: str) -> datetime | None:
    """
    Parse one-time reminder datetime in user's timezone.
    Supported formats:
      - DD.MM.YYYY HH:MM
      - DD.MM HH:MM (uses current year, or next year if already passed)
      - YYYY-MM-DD HH:MM
    """
    text = raw.strip()
    tz = ZoneInfo(tz_name)
    now = datetime.now(tz)

    m_full = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})\s+(\d{1,2})[:.](\d{2})", text)
    if m_full:
        day, month, year, hour, minute = map(int, m_full.groups())
        try:
            return datetime(year, month, day, hour, minute, tzinfo=tz)
        except ValueError:
            return None

    m_iso = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})\s+(\d{1,2})[:.](\d{2})", text)
    if m_iso:
        year, month, day, hour, minute = map(int, m_iso.groups())
        try:
            return datetime(year, month, day, hour, minute, tzinfo=tz)
        except ValueError:
            return None

    m_short = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})\s+(\d{1,2})[:.](\d{2})", text)
    if m_short:
        day, month, hour, minute = map(int, m_short.groups())
        try:
            dt = datetime(now.year, month, day, hour, minute, tzinfo=tz)
            if dt <= now:
                dt = datetime(now.year + 1, month, day, hour, minute, tzinfo=tz)
            return dt
        except ValueError:
            return None

    return None


def parse_interval_str(raw: str) -> tuple[str, int] | None:
    """
    Parse strings like '30м', '30m', '4ч', '4h', '2д', '2d', '3 часа', '5 минут'.
    Returns (unit, value) where unit is 'minutes' | 'hours' | 'days'.
    """
    text = raw.strip().lower()
    m = re.fullmatch(
        r"(\d+)\s*(м|мин|минут[аы]?|m|min|minutes?|ч|час(?:а|ов)?|h|hr|hours?|д|дн|дн(?:я|ей)|день|d|days?)",
        text,
    )
    if not m:
        return None

    value = int(m.group(1))
    unit_raw = m.group(2)

    if unit_raw.startswith(("м", "m")):
        if not (5 <= value <= 10080):
            return None
        return "minutes", value
    if unit_raw.startswith(("ч", "h")):
        if not (1 <= value <= 720):
            return None
        return "hours", value
    if unit_raw.startswith(("д", "d")):
        if not (1 <= value <= 365):
            return None
        return "days", value
    return None


def parse_topic_link(raw: str) -> tuple[int, int] | None:
    """
    Parse a Telegram topic or message link from a private supergroup:
      - https://t.me/c/1234567890/42          -> (-1001234567890, 42)
      - https://t.me/c/1234567890/42/105      -> (-1001234567890, 42)
      - https://t.me/c/1234567890/1           -> (-1001234567890, 0)  # General
    """
    m = re.search(r"t\.me/c/(\d+)/(\d+)(?:/(\d+))?", raw.strip())
    if not m:
        return None
    internal_chat_id = int(m.group(1))
    topic_id = int(m.group(2))
    chat_id = int(f"-100{internal_chat_id}")
    if topic_id == 1:
        topic_id = 0
    return chat_id, topic_id


def format_schedule_ru(schedule_type: str, data: dict[str, Any]) -> str:
    if schedule_type == "once":
        dt = datetime.fromisoformat(data["run_at"])
        return f"Один раз: {dt.strftime('%d.%m.%Y в %H:%M')}"

    if schedule_type == "daily":
        return f"Каждый день в {data['hour']:02d}:{data['minute']:02d}"

    if schedule_type == "weekly":
        days = sorted(set(int(d) for d in data.get("days", [])))
        if days == [0, 1, 2, 3, 4]:
            days_str = "По будням (Пн–Пт)"
        elif days == [5, 6]:
            days_str = "По выходным (Сб–Вс)"
        elif days == [0, 1, 2, 3, 4, 5, 6]:
            days_str = "Каждый день"
        else:
            days_str = ", ".join(WEEKDAYS_RU[d] for d in days if 0 <= d <= 6)
        return f"{days_str} в {data['hour']:02d}:{data['minute']:02d}"

    if schedule_type == "monthly":
        day = data["day"]
        time_str = f"{data['hour']:02d}:{data['minute']:02d}"
        if day == "last":
            return f"Раз в месяц: последний день в {time_str}"
        return f"Раз в месяц: {day}-го числа в {time_str}"

    if schedule_type == "interval":
        unit = data["unit"]
        value = int(data["value"])
        unit_label = {
            "minutes": "мин.",
            "hours": "ч.",
            "days": "дн.",
        }.get(unit, unit)
        return f"Каждые {value} {unit_label}"

    return "Неизвестное расписание"


def build_trigger(schedule_type: str, data: dict[str, Any], tz_name: str):
    """Build an APScheduler trigger for the given schedule configuration."""
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.date import DateTrigger
    from apscheduler.triggers.interval import IntervalTrigger

    tz = ZoneInfo(tz_name)

    if schedule_type == "once":
        run_at = datetime.fromisoformat(data["run_at"])
        if run_at.tzinfo is None:
            run_at = run_at.replace(tzinfo=tz)
        return DateTrigger(run_date=run_at, timezone=tz)

    if schedule_type == "daily":
        return CronTrigger(
            hour=int(data["hour"]),
            minute=int(data["minute"]),
            timezone=tz,
        )

    if schedule_type == "weekly":
        days = sorted(set(int(d) for d in data["days"]))
        day_of_week = ",".join(WEEKDAYS_CRON[d] for d in days)
        return CronTrigger(
            day_of_week=day_of_week,
            hour=int(data["hour"]),
            minute=int(data["minute"]),
            timezone=tz,
        )

    if schedule_type == "monthly":
        return CronTrigger(
            day=data["day"],
            hour=int(data["hour"]),
            minute=int(data["minute"]),
            timezone=tz,
        )

    if schedule_type == "interval":
        unit = data["unit"]
        value = int(data["value"])
        kwargs: dict[str, Any] = {unit: value, "timezone": tz}
        start_at = data.get("start_at")
        if start_at:
            dt = datetime.fromisoformat(start_at)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=tz)
            kwargs["start_date"] = dt
        return IntervalTrigger(**kwargs)

    raise ValueError(f"Unsupported schedule_type: {schedule_type}")


def get_next_run_time(schedule_type: str, data: dict[str, Any], tz_name: str) -> datetime | None:
    """Calculate the next fire datetime in the given timezone."""
    tz = ZoneInfo(tz_name)
    now = datetime.now(tz)
    try:
        trigger = build_trigger(schedule_type, data, tz_name)
        return trigger.get_next_fire_time(None, now)
    except ImportError:
        # Fallback preview if APScheduler is not installed (e.g., during unit tests)
        if schedule_type == "once":
            dt = datetime.fromisoformat(data["run_at"])
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=tz)
            return dt if dt > now else None
        if schedule_type == "daily":
            candidate = now.replace(hour=int(data["hour"]), minute=int(data["minute"]), second=0, microsecond=0)
            if candidate <= now:
                candidate += timedelta(days=1)
            return candidate
        if schedule_type == "interval":
            unit = data["unit"]
            value = int(data["value"])
            return now + timedelta(**{unit: value})
        return None


def format_next_run_ru(dt: datetime | None, tz_name: str) -> str:
    if dt is None:
        return "не запланировано"
    tz = ZoneInfo(tz_name)
    local_dt = dt.astimezone(tz)
    now = datetime.now(tz)
    if local_dt.date() == now.date():
        day_part = "Сегодня"
    elif local_dt.date() == (now + timedelta(days=1)).date():
        day_part = "Завтра"
    else:
        day_part = local_dt.strftime("%d.%m.%Y")
    return f"{day_part} в {local_dt.strftime('%H:%M')}"
