from __future__ import annotations

import httpx
import pytest

from gateway.settings import GatewaySettings
from tests.conftest import running_client


@pytest.mark.asyncio
async def test_forwards_payload_query_and_unknown_fields_unchanged(
    settings: GatewaySettings,
) -> None:
    observed: list[tuple[str, bytes]] = []

    def backend(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200)
        observed.append((str(request.url), request.content))
        return httpx.Response(
            200,
            headers={"content-type": "application/json", "x-vllm": "yes"},
            content=b'{"id":"ok","usage":{"prompt_tokens":7,"completion_tokens":3}}',
        )

    body = (
        b'{"model":"gemma-4-31b","messages":[{"role":"user","content":'
        b'[{"type":"image_url","image_url":{"url":"data:image/png;base64,AA=="}}]}],'
        b'"future_field":{"untouched":true}}'
    )
    async with running_client(settings, backend) as (client, _):
        response = await client.post(
            "/v1/chat/completions?trace=a%2Fb",
            content=body,
            headers={"content-type": "application/json", "x-custom": "preserved"},
        )

    assert response.status_code == 200
    assert response.headers["x-vllm"] == "yes"
    assert observed[0][0].endswith("/v1/chat/completions?trace=a%2Fb")
    assert observed[0][1] == body


@pytest.mark.asyncio
async def test_streaming_sse_is_forwarded_byte_for_byte(settings: GatewaySettings) -> None:
    sse = (
        b'data: {"choices":[{"delta":{"content":"hello"}}]}\n\n'
        b'data: {"usage":{"prompt_tokens":5,"completion_tokens":1}}\n\n'
        b"data: [DONE]\n\n"
    )

    def backend(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse)

    async with running_client(settings, backend) as (client, app):
        async with client.stream(
            "POST", "/v1/chat/completions", json={"model": "gemma", "stream": True}
        ) as response:
            received = b"".join([chunk async for chunk in response.aiter_raw()])
        snapshots = await app.state.container.backends.snapshots()

    assert response.status_code == 200
    assert received == sse
    assert all(item.outstanding_requests == 0 for item in snapshots)


@pytest.mark.asyncio
async def test_all_v1_methods_and_future_paths_are_supported(settings: GatewaySettings) -> None:
    def backend(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200)
        return httpx.Response(201, json={"method": request.method, "path": request.url.path})

    async with running_client(settings, backend) as (client, _):
        response = await client.patch("/v1/future/resources/123", content=b"opaque")

    assert response.status_code == 201
    assert response.json() == {"method": "PATCH", "path": "/v1/future/resources/123"}


@pytest.mark.asyncio
async def test_returns_openai_shaped_503_without_healthy_backend(
    settings: GatewaySettings,
) -> None:
    settings.health.unhealthy_threshold = 1

    def backend(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    async with running_client(settings, backend) as (client, _):
        response = await client.post("/v1/responses", json={"input": "hello"})

    assert response.status_code == 503
    assert response.json()["error"]["type"] == "service_unavailable"
