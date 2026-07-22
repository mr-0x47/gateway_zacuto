from __future__ import annotations

import pytest

from gateway.backend import BackendManager
from gateway.metrics import GatewayMetrics
from gateway.scheduler import LeastOutstandingScheduler, NoHealthyBackendsError
from gateway.settings import BackendSettings


@pytest.mark.asyncio
async def test_scheduler_balances_estimated_active_tokens() -> None:
    metrics = GatewayMetrics()
    manager = BackendManager(
        [
            BackendSettings(id="a", url="http://a:8000"),
            BackendSettings(id="b", url="http://b:8000"),
        ],
        metrics,
    )
    scheduler = LeastOutstandingScheduler(manager, metrics)

    first = await scheduler.select_backend(1_000)
    second = await scheduler.select_backend(10)

    assert first.backend_id == "a"
    assert second.backend_id == "b"
    await manager.release(first, 1.0)
    await manager.release(second, 0.5)
    assert all(item.outstanding_requests == 0 for item in await manager.snapshots())


@pytest.mark.asyncio
async def test_scheduler_rejects_when_all_backends_unhealthy() -> None:
    metrics = GatewayMetrics()
    manager = BackendManager([BackendSettings(id="a", url="http://a:8000")], metrics)
    await manager.record_health("a", False, healthy_threshold=1, unhealthy_threshold=1)
    scheduler = LeastOutstandingScheduler(manager, metrics)

    with pytest.raises(NoHealthyBackendsError):
        await scheduler.select_backend(100)
