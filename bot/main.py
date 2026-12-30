from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, BotCommandScopeAllGroupChats, BotCommandScopeAllPrivateChats

from bot.config import Config, load_config
from bot.database import Database
from bot.handlers import group, menu, reminders, wizard
from bot.health import HealthServer
from bot.permissions import PermissionService
from bot.redis_database import RedisDatabase
from bot.scheduler import ReminderScheduler

logger = logging.getLogger(__name__)


def create_database(config: Config) -> tuple[Database | RedisDatabase, str]:
    if config.use_redis:
        assert config.redis_url
        return (
            RedisDatabase(
                redis_url=config.redis_url,
                default_timezone=config.default_timezone,
                key_prefix=config.redis_key_prefix,
            ),
            "redis",
        )
    if config.use_upstash:
        assert config.upstash_redis_rest_url and config.upstash_redis_rest_token
        return (
            RedisDatabase(
                rest_url=config.upstash_redis_rest_url,
                rest_token=config.upstash_redis_rest_token,
                default_timezone=config.default_timezone,
                key_prefix=config.redis_key_prefix,
            ),
            "upstash_redis",
        )
    return (
        Database(db_path=config.db_path, default_timezone=config.default_timezone),
        "sqlite",
    )


async def setup_bot_commands(bot: Bot) -> None:
    await bot.set_my_commands(
        commands=[
            BotCommand(command="start", description="Открыть главное меню"),
            BotCommand(command="menu", description="Главное меню"),
        ],
        scope=BotCommandScopeAllPrivateChats(),
    )
    await bot.set_my_commands(
        commands=[
            BotCommand(command="topic", description="Сохранить текущую тему (для админов)"),
        ],
        scope=BotCommandScopeAllGroupChats(),
    )


async def run_bot() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    )
    config = load_config()

    db, storage_name = create_database(config)
    logger.info("Starting bot with storage backend: %s", storage_name)
    await db.connect()

    bot = Bot(
        token=config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    perms = PermissionService(ttl_seconds=60)
    scheduler = ReminderScheduler(bot=bot, db=db)  # type: ignore[arg-type]

    health_server: HealthServer | None = None
    if config.port is not None:
        health_server = HealthServer(
            port=config.port,
            storage_name=storage_name,
            jobs_count_provider=lambda: len(scheduler.scheduler.get_jobs()),
        )
        await health_server.start()

    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(menu.router)
    dp.include_router(wizard.router)
    dp.include_router(reminders.router)
    dp.include_router(group.router)

    await setup_bot_commands(bot)
    await scheduler.start()

    try:
        logger.info("Bot is running. Press Ctrl+C to stop.")
        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types(),
            db=db,
            perms=perms,
            scheduler=scheduler,
        )
    finally:
        scheduler.shutdown()
        if health_server is not None:
            await health_server.stop()
        await db.close()
        await bot.session.close()


def main() -> None:
    try:
        asyncio.run(run_bot())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
