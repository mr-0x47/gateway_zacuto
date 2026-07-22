"""Pluggable request scheduling."""

from __future__ import annotations

from typing import Protocol

from gateway.backend import BackendManager
from gateway.metrics import GatewayMetrics
from gateway.models import Reservation


class NoHealthyBackendsError(RuntimeError):
    pass


class Scheduler(Protocol):
    async def select_backend(self, estimated_cost: int) -> Reservation: ...


class LeastOutstandingScheduler:
    """Select by active token estimate, then outstanding work and latency."""

    name = "least_outstanding"

    def __init__(self, manager: BackendManager, metrics: GatewayMetrics) -> None:
        self._manager = manager
        self._metrics = metrics

    async def select_backend(self, estimated_cost: int) -> Reservation:
        # A backend can change health between snapshot and reserve. Retry candidates
        # to keep that race harmless without serializing selection globally.
        candidates = sorted(
            await self._manager.snapshots(healthy_only=True),
            key=lambda item: (
                item.estimated_active_tokens,
                item.outstanding_requests,
                item.average_latency,
                item.id,
            ),
        )
        for candidate in candidates:
            try:
                reservation = await self._manager.reserve(candidate.id, estimated_cost)
            except RuntimeError:
                continue
            self._metrics.scheduler_decisions.labels(
                scheduler=self.name, backend=candidate.id
            ).inc()
            return reservation
        raise NoHealthyBackendsError("no healthy vLLM backends are available")
