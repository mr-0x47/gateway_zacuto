"""Operational and administrative endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, Response

from gateway.dependencies import Container, get_container

router = APIRouter()
ContainerDependency = Annotated[Container, Depends(get_container)]


@router.get("/metrics", include_in_schema=False)
async def metrics(container: ContainerDependency) -> Response:
    return Response(
        content=container.metrics.render(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@router.get("/admin/backends")
async def backends(container: ContainerDependency) -> list[dict[str, object]]:
    return [snapshot.as_dict() for snapshot in await container.backends.snapshots()]


@router.get("/admin/stats")
async def stats(container: ContainerDependency) -> dict[str, object]:
    return await container.analytics.stats()


@router.get("/admin/health")
async def health(container: ContainerDependency) -> JSONResponse:
    snapshots = await container.backends.snapshots()
    healthy_count = sum(item.healthy for item in snapshots)
    status = 200 if healthy_count else 503
    return JSONResponse(
        status_code=status,
        content={
            "status": "healthy" if healthy_count else "unavailable",
            "healthy_backends": healthy_count,
            "total_backends": len(snapshots),
        },
    )


@router.get("/admin/config")
async def config(container: ContainerDependency) -> dict[str, object]:
    return container.settings.public_dict()
