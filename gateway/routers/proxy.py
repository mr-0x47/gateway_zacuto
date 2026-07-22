"""Catch-all OpenAI-compatible proxy routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from starlette.responses import Response

from gateway.dependencies import Container, get_container

router = APIRouter()
ContainerDependency = Annotated[Container, Depends(get_container)]


@router.api_route(
    "/v1",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    include_in_schema=False,
)
@router.api_route(
    "/v1/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    include_in_schema=False,
)
async def proxy_openai(request: Request, container: ContainerDependency) -> Response:
    return await container.proxy.forward(request)
