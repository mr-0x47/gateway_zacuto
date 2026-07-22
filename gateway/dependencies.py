"""Application container and FastAPI dependency accessors."""

from __future__ import annotations

from dataclasses import dataclass

import httpx
from fastapi import Request

from gateway.analytics import Analytics
from gateway.backend import BackendManager
from gateway.health import HealthChecker
from gateway.metrics import GatewayMetrics
from gateway.proxy import ProxyService
from gateway.scheduler import Scheduler
from gateway.settings import GatewaySettings


@dataclass(slots=True)
class Container:
    settings: GatewaySettings
    client: httpx.AsyncClient
    metrics: GatewayMetrics
    backends: BackendManager
    scheduler: Scheduler
    analytics: Analytics
    health_checker: HealthChecker
    proxy: ProxyService


def get_container(request: Request) -> Container:
    container: Container = request.app.state.container
    return container
