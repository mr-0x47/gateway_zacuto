from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from gateway.app import create_app
from gateway.settings import GatewaySettings


@pytest.fixture
def settings(tmp_path: Path) -> GatewaySettings:
    return GatewaySettings.model_validate(
        {
            "backends": [
                {"id": "gpu0", "url": "http://gpu0:8000"},
                {"id": "gpu1", "url": "http://gpu1:8000"},
            ],
            "analytics": {
                "enabled": True,
                "database_path": str(tmp_path / "analytics.db"),
                "flush_interval_seconds": 0.01,
            },
            "health": {"interval_seconds": 60, "unhealthy_threshold": 2},
        }
    )


@asynccontextmanager
async def running_client(
    settings: GatewaySettings,
    handler: Callable[[httpx.Request], httpx.Response],
) -> AsyncIterator[tuple[httpx.AsyncClient, FastAPI]]:
    app = create_app(settings, transport=httpx.MockTransport(handler))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
            yield client, app
