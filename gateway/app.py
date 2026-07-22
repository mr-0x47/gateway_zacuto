"""FastAPI application factory and default ASGI entry point."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from gateway import __version__
from gateway.analytics import (
    Analytics,
    AnalyticsService,
    DisabledAnalyticsService,
    SQLiteAnalyticsStorage,
)
from gateway.backend import BackendManager
from gateway.dependencies import Container
from gateway.health import HTTPHealthChecker
from gateway.logging import configure_logging, get_logger
from gateway.metrics import GatewayMetrics
from gateway.proxy import ProxyService
from gateway.routers import admin, proxy
from gateway.scheduler import LeastOutstandingScheduler
from gateway.settings import GatewaySettings, load_settings


def create_app(
    settings: GatewaySettings | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    resolved = settings or load_settings()
    configure_logging(resolved.logging.level)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        timeout = httpx.Timeout(
            connect=resolved.http.connect_timeout_seconds,
            read=resolved.http.read_timeout_seconds,
            write=resolved.http.write_timeout_seconds,
            pool=resolved.http.pool_timeout_seconds,
        )
        limits = httpx.Limits(
            max_connections=resolved.http.max_connections,
            max_keepalive_connections=resolved.http.max_keepalive_connections,
            keepalive_expiry=resolved.http.keepalive_expiry_seconds,
        )
        client = httpx.AsyncClient(
            timeout=timeout,
            limits=limits,
            transport=transport,
            follow_redirects=False,
            trust_env=False,
        )
        metrics = GatewayMetrics()
        manager = BackendManager(resolved.backends, metrics)
        scheduler = LeastOutstandingScheduler(manager, metrics)
        analytics: Analytics
        if resolved.analytics.enabled:
            analytics = AnalyticsService(
                resolved.analytics,
                SQLiteAnalyticsStorage(resolved.analytics.database_path),
                metrics,
            )
        else:
            analytics = DisabledAnalyticsService()
        health_checker = HTTPHealthChecker(manager, client, resolved.health)
        proxy_service = ProxyService(
            client, scheduler, manager, analytics, metrics, resolved.scheduler
        )
        application.state.container = Container(
            settings=resolved,
            client=client,
            metrics=metrics,
            backends=manager,
            scheduler=scheduler,
            analytics=analytics,
            health_checker=health_checker,
            proxy=proxy_service,
        )
        await analytics.start()
        await health_checker.start()
        get_logger().info("gateway_started", version=__version__, backends=len(resolved.backends))
        try:
            yield
        finally:
            await health_checker.stop()
            await analytics.close()
            await client.aclose()
            get_logger().info("gateway_stopped")

    application = FastAPI(
        title="vLLM OpenAI Gateway",
        version=__version__,
        lifespan=lifespan,
        docs_url="/admin/docs",
        openapi_url="/admin/openapi.json",
    )
    application.include_router(admin.router)
    application.include_router(proxy.router)
    return application


app = create_app()
