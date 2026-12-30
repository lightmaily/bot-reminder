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

    try:
        ZoneInfo(text)
        return text
    except Exception:
        pass

    m = re.fullmatch(r"(?:UTC|GMT)?\s*([+-]?\d{1,2})", text, flags=re.IGNORECASE)
    if m:
        offset = int(m.group(1))
        if -12 <= offset <= 14:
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


def parse_multiple_times_str(raw: str) -> list[str] | None:
    """
    Parse one or multiple times like '09:00', '9:30, 18:00', '09:00 14:00 20:00'.
    Returns sorted unique ['HH:MM', ...] or None if invalid.
    """
    tokens = [t.strip() for t in re.split(r"[,;\n]+|\s+(?=\d{1,2}[:.\-]\d{2})", raw.strip()) if t.strip()]
    if not tokens:
        return None
    parsed: set[str] = set()
    for tok in tokens:
        hm = parse_time_str(tok)
        if hm is None:
            return None
        parsed.add(f"{hm[0]:02d}:{hm[1]:02d}")
    if len(parsed) > 12:
        return None
    return sorted(parsed)


def extract_times(data: dict[str, Any]) -> list[tuple[int, int]]:
    """
    Extract normalized sorted (hour, minute) pairs from schedule_data.
    Backward-compatible with both `times: ["09:00", "18:00"]` and legacy `hour`/`minute`.
    """
    times_raw = data.get("times")
    result: set[tuple[int, int]] = set()
    if isinstance(times_raw, list) and times_raw:
        for item in times_raw:
            hm = parse_time_str(str(item))
            if hm is not None:
                result.add(hm)
    elif "hour" in data and "minute" in data:
        result.add((int(data["hour"]), int(data["minute"])))
    return sorted(result)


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


def build_message_link(chat_id: int, thread_id: int, message_id: int) -> str | None:
    """Build a clickable Telegram private supergroup message link if chat_id starts with -100."""
    chat_str = str(chat_id)
    if not chat_str.startswith("-100"):
        return None
    internal_id = chat_str[4:]
    if thread_id and thread_id > 0:
        return f"https://t.me/c/{internal_id}/{thread_id}/{message_id}"
    return f"https://t.me/c/{internal_id}/{message_id}"


def _format_times_ru(times: list[tuple[int, int]]) -> str:
    if not times:
        return ""
    formatted = [f"{h:02d}:{m:02d}" for h, m in times]
    if len(formatted) == 1:
        return f"в {formatted[0]}"
    return f"{len(formatted)} раз(а)/день ({', '.join(formatted)})"


def format_schedule_ru(schedule_type: str, data: dict[str, Any]) -> str:
    if schedule_type == "once":
        dt = datetime.fromisoformat(data["run_at"])
        return f"Один раз: {dt.strftime('%d.%m.%Y в %H:%M')}"

    if schedule_type == "daily":
        times = extract_times(data)
        return f"Каждый день {_format_times_ru(times)}"

    if schedule_type == "weekly":
        days = sorted(set(int(d) for d in data.get("days", [])))
        every_weeks = int(data.get("every_weeks", 1) or 1)
        if days == [0, 1, 2, 3, 4]:
            days_str = "По будням (Пн–Пт)"
        elif days == [5, 6]:
            days_str = "По выходным (Сб–Вс)"
        elif days == [0, 1, 2, 3, 4, 5, 6]:
            days_str = "Каждый день"
        else:
            days_str = ", ".join(WEEKDAYS_RU[d] for d in days if 0 <= d <= 6)

        times_str = _format_times_ru(extract_times(data))
        if every_weeks > 1:
            return f"Раз в {every_weeks} нед. ({days_str}) · {times_str}"
        return f"{days_str} {times_str}"

    if schedule_type == "monthly":
        day = data["day"]
        times_str = _format_times_ru(extract_times(data))
        if day == "last":
            return f"Раз в месяц: последний день {times_str}"
        return f"Раз в месяц: {day}-го числа {times_str}"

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


def _next_occurrence_for_weekday(
    anchor: datetime,
    target_weekday: int,
    hour: int,
    minute: int,
) -> datetime:
    days_ahead = (target_weekday - anchor.weekday()) % 7
    candidate = (anchor + timedelta(days=days_ahead)).replace(
        hour=hour, minute=minute, second=0, microsecond=0
    )
    if candidate < anchor:
        candidate += timedelta(days=7)
    return candidate


def build_triggers(schedule_type: str, data: dict[str, Any], tz_name: str) -> list[Any]:
    """Build one or more APScheduler triggers for the given schedule configuration."""
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.date import DateTrigger
    from apscheduler.triggers.interval import IntervalTrigger

    tz = ZoneInfo(tz_name)

    if schedule_type == "once":
        run_at = datetime.fromisoformat(data["run_at"])
        if run_at.tzinfo is None:
            run_at = run_at.replace(tzinfo=tz)
        return [DateTrigger(run_date=run_at, timezone=tz)]

    if schedule_type == "daily":
        times = extract_times(data)
        return [CronTrigger(hour=h, minute=m, timezone=tz) for h, m in times]

    if schedule_type == "weekly":
        days = sorted(set(int(d) for d in data["days"]))
        times = extract_times(data)
        every_weeks = int(data.get("every_weeks", 1) or 1)
        if every_weeks <= 1:
            day_of_week = ",".join(WEEKDAYS_CRON[d] for d in days)
            return [
                CronTrigger(day_of_week=day_of_week, hour=h, minute=m, timezone=tz)
                for h, m in times
            ]

        anchor_raw = data.get("anchor_date")
        if anchor_raw:
            anchor = datetime.fromisoformat(anchor_raw)
            if anchor.tzinfo is None:
                anchor = anchor.replace(tzinfo=tz)
        else:
            anchor = datetime.now(tz)

        triggers: list[Any] = []
        for day_idx in days:
            for h, m in times:
                first_dt = _next_occurrence_for_weekday(anchor, day_idx, h, m)
                triggers.append(
                    IntervalTrigger(weeks=every_weeks, start_date=first_dt, timezone=tz)
                )
        return triggers

    if schedule_type == "monthly":
        times = extract_times(data)
        return [
            CronTrigger(day=data["day"], hour=h, minute=m, timezone=tz)
            for h, m in times
        ]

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
        return [IntervalTrigger(**kwargs)]

    raise ValueError(f"Unsupported schedule_type: {schedule_type}")


def get_next_run_time(schedule_type: str, data: dict[str, Any], tz_name: str) -> datetime | None:
    """Calculate the earliest next fire datetime in the given timezone."""
    tz = ZoneInfo(tz_name)
    now = datetime.now(tz)
    try:
        triggers = build_triggers(schedule_type, data, tz_name)
        candidates = [
            dt for tr in triggers if (dt := tr.get_next_fire_time(None, now)) is not None
        ]
        return min(candidates) if candidates else None
    except ImportError:
        if schedule_type == "once":
            dt = datetime.fromisoformat(data["run_at"])
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=tz)
            return dt if dt > now else None
        if schedule_type == "daily":
            times = extract_times(data)
            candidates = []
            for h, m in times:
                c = now.replace(hour=h, minute=m, second=0, microsecond=0)
                if c <= now:
                    c += timedelta(days=1)
                candidates.append(c)
            return min(candidates) if candidates else None
        if schedule_type == "weekly":
            days = sorted(set(int(d) for d in data.get("days", [])))
            times = extract_times(data)
            candidates = [
                _next_occurrence_for_weekday(now, d, h, m)
                for d in days
                for h, m in times
            ]
            return min(candidates) if candidates else None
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
