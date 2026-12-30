from __future__ import annotations

import logging
from typing import Callable

from aiohttp import web

logger = logging.getLogger(__name__)


class HealthServer:
    """Tiny HTTP server for Render / Koyeb health checks and keep-alive pings."""

    def __init__(
        self,
        port: int,
        storage_name: str,
        jobs_count_provider: Callable[[], int],
    ) -> None:
        self.port = port
        self.storage_name = storage_name
        self.jobs_count_provider = jobs_count_provider
        self._runner: web.AppRunner | None = None

    async def _handle_health(self, request: web.Request) -> web.Response:
        return web.json_response(
            {
                "status": "ok",
                "storage": self.storage_name,
                "scheduled_jobs": self.jobs_count_provider(),
            }
        )

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/", self._handle_health)
        app.router.add_get("/health", self._handle_health)

        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, host="0.0.0.0", port=self.port)
        await site.start()
        logger.info("Health server listening on 0.0.0.0:%d (/health)", self.port)

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
