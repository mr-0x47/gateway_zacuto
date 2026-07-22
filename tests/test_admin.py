from __future__ import annotations

import httpx
import pytest

from gateway.settings import GatewaySettings
from tests.conftest import running_client


@pytest.mark.asyncio
async def test_admin_and_metrics_endpoints(settings: GatewaySettings) -> None:
    def backend(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200)

    async with running_client(settings, backend) as (client, _):
        health = await client.get("/admin/health")
        backends = await client.get("/admin/backends")
        config = await client.get("/admin/config")
        stats = await client.get("/admin/stats")
        metrics = await client.get("/metrics")

    assert health.status_code == 200
    assert len(backends.json()) == 2
    assert config.json()["backends"][0]["id"] == "gpu0"
    assert stats.json()["request_count"] == 0
    assert "vllm_gateway_backend_healthy" in metrics.text
