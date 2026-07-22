"""Concurrency-safe backend state and reservation management."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime

from gateway.metrics import GatewayMetrics
from gateway.models import BackendSnapshot, Reservation, utc_now
from gateway.settings import BackendSettings


@dataclass(slots=True)
class _BackendRuntime:
    config: BackendSettings
    healthy: bool = True
    outstanding_requests: int = 0
    estimated_active_tokens: int = 0
    average_latency: float = 0.0
    last_health_check: datetime | None = None
    consecutive_successes: int = 0
    consecutive_failures: int = 0


class BackendManager:
    """Own all mutable backend state behind one asyncio lock."""

    def __init__(self, backends: list[BackendSettings], metrics: GatewayMetrics) -> None:
        self._backends = {item.id: _BackendRuntime(config=item) for item in backends}
        self._lock = asyncio.Lock()
        self._metrics = metrics
        for backend_id in self._backends:
            self._publish_load(backend_id, self._backends[backend_id])

    async def snapshots(self, *, healthy_only: bool = False) -> list[BackendSnapshot]:
        async with self._lock:
            return [
                self._snapshot(runtime)
                for runtime in self._backends.values()
                if runtime.healthy or not healthy_only
            ]

    async def reserve(self, backend_id: str, estimated_cost: int) -> Reservation:
        async with self._lock:
            runtime = self._backends[backend_id]
            if not runtime.healthy:
                raise RuntimeError(f"backend {backend_id} became unhealthy")
            runtime.outstanding_requests += 1
            runtime.estimated_active_tokens += estimated_cost
            self._publish_load(backend_id, runtime)
            return Reservation(
                backend_id=backend_id,
                backend_url=str(runtime.config.url).rstrip("/"),
                estimated_cost=estimated_cost,
                api_key=runtime.config.api_key,
            )

    async def release(self, reservation: Reservation, latency: float) -> None:
        async with self._lock:
            runtime = self._backends[reservation.backend_id]
            runtime.outstanding_requests = max(0, runtime.outstanding_requests - 1)
            runtime.estimated_active_tokens = max(
                0, runtime.estimated_active_tokens - reservation.estimated_cost
            )
            alpha = 0.2
            runtime.average_latency = (
                latency
                if runtime.average_latency == 0
                else alpha * latency + (1 - alpha) * runtime.average_latency
            )
            self._publish_load(reservation.backend_id, runtime)

    async def record_health(
        self,
        backend_id: str,
        success: bool,
        healthy_threshold: int,
        unhealthy_threshold: int,
    ) -> bool:
        async with self._lock:
            runtime = self._backends[backend_id]
            runtime.last_health_check = utc_now()
            if success:
                runtime.consecutive_successes += 1
                runtime.consecutive_failures = 0
                if runtime.consecutive_successes >= healthy_threshold:
                    runtime.healthy = True
            else:
                runtime.consecutive_failures += 1
                runtime.consecutive_successes = 0
                if runtime.consecutive_failures >= unhealthy_threshold:
                    runtime.healthy = False
            self._metrics.backend_health.labels(backend=backend_id).set(int(runtime.healthy))
            return runtime.healthy

    async def health_targets(self) -> list[tuple[str, str]]:
        async with self._lock:
            return [
                (
                    backend_id,
                    f"{str(runtime.config.url).rstrip('/')}{runtime.config.health_path}",
                )
                for backend_id, runtime in self._backends.items()
            ]

    @staticmethod
    def _snapshot(runtime: _BackendRuntime) -> BackendSnapshot:
        return BackendSnapshot(
            id=runtime.config.id,
            url=str(runtime.config.url).rstrip("/"),
            healthy=runtime.healthy,
            outstanding_requests=runtime.outstanding_requests,
            estimated_active_tokens=runtime.estimated_active_tokens,
            average_latency=runtime.average_latency,
            last_health_check=runtime.last_health_check,
        )

    def _publish_load(self, backend_id: str, runtime: _BackendRuntime) -> None:
        self._metrics.backend_health.labels(backend=backend_id).set(int(runtime.healthy))
        self._metrics.active_requests.labels(backend=backend_id).set(runtime.outstanding_requests)
        self._metrics.active_tokens.labels(backend=backend_id).set(runtime.estimated_active_tokens)
