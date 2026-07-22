"""Pluggable periodic health checking."""

from __future__ import annotations

import asyncio
from typing import Protocol

import httpx

from gateway.backend import BackendManager
from gateway.logging import get_logger
from gateway.settings import HealthSettings


class HealthChecker(Protocol):
    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def check_once(self) -> None: ...


class HTTPHealthChecker:
    def __init__(
        self,
        manager: BackendManager,
        client: httpx.AsyncClient,
        settings: HealthSettings,
    ) -> None:
        self._manager = manager
        self._client = client
        self._settings = settings
        self._task: asyncio.Task[None] | None = None
        self._logger = get_logger()

    async def start(self) -> None:
        await self.check_once()
        self._task = asyncio.create_task(self._run(), name="backend-health-checker")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def check_once(self) -> None:
        targets = await self._manager.health_targets()
        await asyncio.gather(*(self._check(backend_id, url) for backend_id, url in targets))

    async def _check(self, backend_id: str, url: str) -> None:
        success = False
        try:
            response = await self._client.get(url, timeout=self._settings.timeout_seconds)
            success = 200 <= response.status_code < 400
        except httpx.HTTPError as exc:
            self._logger.warning("backend_health_check_error", backend=backend_id, error=str(exc))
        healthy = await self._manager.record_health(
            backend_id,
            success,
            self._settings.healthy_threshold,
            self._settings.unhealthy_threshold,
        )
        self._logger.info(
            "backend_health_checked", backend=backend_id, success=success, healthy=healthy
        )

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self._settings.interval_seconds)
            await self.check_once()
