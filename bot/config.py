from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    bot_token: str
    default_timezone: str
    db_path: Path
    redis_url: str | None
    upstash_redis_rest_url: str | None
    upstash_redis_rest_token: str | None
    redis_key_prefix: str
    port: int | None

    @property
    def use_redis(self) -> bool:
        return bool(self.redis_url)

    @property
    def use_upstash(self) -> bool:
        return bool(self.upstash_redis_rest_url and self.upstash_redis_rest_token)


def _resolve_redis_url() -> str | None:
    direct = os.getenv("REDIS_URL", "").strip()
    if direct:
        if direct.startswith("redis-cli"):
            parts = direct.split()
            for part in parts:
                if part.startswith(("redis://", "rediss://")):
                    return part
        return direct

    host = os.getenv("REDIS_HOST", "").strip()
    port = os.getenv("REDIS_PORT", "").strip()
    if not host or not port:
        return None

    username = os.getenv("REDIS_USERNAME", "default").strip() or "default"
    password = os.getenv("REDIS_PASSWORD", "").strip()
    scheme = "rediss" if os.getenv("REDIS_TLS", "").strip().lower() in {"1", "true", "yes"} else "redis"

    if password:
        return f"{scheme}://{quote(username, safe='')}:{quote(password, safe='')}@{host}:{port}"
    return f"{scheme}://{host}:{port}"


def load_config() -> Config:
    load_dotenv()

    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError(
            "BOT_TOKEN не задан. Скопируйте .env.example в .env и укажите токен от @BotFather."
        )

    tz_name = os.getenv("DEFAULT_TIMEZONE", "Europe/Moscow").strip() or "Europe/Moscow"
    ZoneInfo(tz_name)

    db_path = Path(os.getenv("DB_PATH", "data/reminders.db").strip() or "data/reminders.db")

    redis_url = _resolve_redis_url()
    upstash_url = os.getenv("UPSTASH_REDIS_REST_URL", "").strip() or None
    upstash_token = os.getenv("UPSTASH_REDIS_REST_TOKEN", "").strip() or None
    redis_prefix = os.getenv("REDIS_KEY_PREFIX", "botrem").strip() or "botrem"

    port_raw = os.getenv("PORT", "").strip()
    port = int(port_raw) if port_raw.isdigit() else None

    if not redis_url and not (upstash_url and upstash_token):
        db_path.parent.mkdir(parents=True, exist_ok=True)

    return Config(
        bot_token=token,
        default_timezone=tz_name,
        db_path=db_path,
        redis_url=redis_url,
        upstash_redis_rest_url=upstash_url,
        upstash_redis_rest_token=upstash_token,
        redis_key_prefix=redis_prefix,
        port=port,
    )
