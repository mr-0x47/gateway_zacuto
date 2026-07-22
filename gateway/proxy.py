"""Byte-transparent, streaming reverse proxy service."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.responses import Response

from gateway.analytics import Analytics
from gateway.backend import BackendManager
from gateway.cost import estimate_request_cost, request_metadata
from gateway.logging import get_logger
from gateway.metrics import GatewayMetrics
from gateway.models import AnalyticsEvent, Reservation, utc_now
from gateway.scheduler import NoHealthyBackendsError, Scheduler
from gateway.settings import SchedulerSettings

HOP_BY_HOP_HEADERS = {
    b"connection",
    b"keep-alive",
    b"proxy-authenticate",
    b"proxy-authorization",
    b"te",
    b"trailers",
    b"transfer-encoding",
    b"upgrade",
    b"host",
}


@dataclass(slots=True)
class Usage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class UsageObserver:
    """Observe a bounded response copy without changing or delaying bytes."""

    def __init__(self, streaming: bool, limit: int = 2 * 1024 * 1024) -> None:
        self._streaming = streaming
        self._limit = limit
        self._data = bytearray()

    def feed(self, chunk: bytes) -> None:
        if len(self._data) < self._limit:
            remaining = self._limit - len(self._data)
            self._data.extend(chunk[:remaining])

    def usage(self) -> Usage:
        if not self._data:
            return Usage()
        if not self._streaming:
            return self._extract_json(bytes(self._data))
        result = Usage()
        for line in bytes(self._data).splitlines():
            if not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if not data or data == b"[DONE]":
                continue
            candidate = self._extract_json(data)
            result.prompt_tokens = candidate.prompt_tokens or result.prompt_tokens
            result.completion_tokens = candidate.completion_tokens or result.completion_tokens
        return result

    @staticmethod
    def _extract_json(data: bytes) -> Usage:
        try:
            value: Any = json.loads(data)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return Usage()
        if not isinstance(value, dict) or not isinstance(value.get("usage"), dict):
            return Usage()
        usage = value["usage"]
        prompt = usage.get("prompt_tokens", usage.get("input_tokens"))
        completion = usage.get("completion_tokens", usage.get("output_tokens"))
        return Usage(
            prompt_tokens=prompt if isinstance(prompt, int) else None,
            completion_tokens=completion if isinstance(completion, int) else None,
        )


class ProxyService:
    def __init__(
        self,
        client: httpx.AsyncClient,
        scheduler: Scheduler,
        manager: BackendManager,
        analytics: Analytics,
        metrics: GatewayMetrics,
        scheduler_settings: SchedulerSettings,
    ) -> None:
        self._client = client
        self._scheduler = scheduler
        self._manager = manager
        self._analytics = analytics
        self._metrics = metrics
        self._scheduler_settings = scheduler_settings
        self._logger = get_logger()

    async def forward(self, request: Request) -> Response:
        started = time.perf_counter()
        request_id = request.headers.get("x-request-id") or str(uuid4())
        body = await request.body()
        estimated_cost = estimate_request_cost(body, self._scheduler_settings)
        streaming, user_id = request_metadata(body)

        try:
            reservation = await self._scheduler.select_backend(estimated_cost)
        except NoHealthyBackendsError as exc:
            return JSONResponse(
                status_code=503,
                content={"error": {"message": str(exc), "type": "service_unavailable"}},
                headers={"x-request-id": request_id, "retry-after": "1"},
            )

        target = self._target_url(request, reservation)
        headers = self._request_headers(request, reservation, request_id)
        upstream_request = self._client.build_request(
            request.method, target, headers=headers, content=body
        )
        try:
            upstream = await self._client.send(upstream_request, stream=True)
        except httpx.HTTPError as exc:
            latency = time.perf_counter() - started
            await self._manager.release(reservation, latency)
            self._record_failure(request, reservation, request_id, started, streaming, user_id, exc)
            return JSONResponse(
                status_code=502,
                content={
                    "error": {"message": "backend connection failed", "type": "gateway_error"}
                },
                headers={"x-request-id": request_id},
            )

        observer = UsageObserver(streaming)
        first_byte_at: float | None = None

        async def stream_body() -> AsyncIterator[bytes]:
            nonlocal first_byte_at
            error: str | None = None
            try:
                async for chunk in self._response_chunks(upstream):
                    if chunk and first_byte_at is None:
                        first_byte_at = time.perf_counter()
                        self._metrics.ttft.labels(backend=reservation.backend_id).observe(
                            first_byte_at - started
                        )
                    observer.feed(chunk)
                    yield chunk
            except Exception as exc:
                error = str(exc)
                self._logger.exception(
                    "upstream_stream_error",
                    request_id=request_id,
                    backend=reservation.backend_id,
                )
                raise
            finally:
                await upstream.aclose()
                await self._finalize(
                    request=request,
                    reservation=reservation,
                    request_id=request_id,
                    started=started,
                    first_byte_at=first_byte_at,
                    status_code=upstream.status_code,
                    streaming=streaming,
                    user_id=user_id,
                    usage=observer.usage(),
                    error=error,
                )

        response = StreamingResponse(stream_body(), status_code=upstream.status_code)
        response.raw_headers = self._response_headers(upstream, request_id)
        return response

    @staticmethod
    async def _response_chunks(upstream: httpx.Response) -> AsyncIterator[bytes]:
        # Real HTTP transports remain unconsumed after send(stream=True). Some
        # custom/test transports return an already materialized response.
        if upstream.is_stream_consumed:
            if upstream.content:
                yield upstream.content
            return
        async for chunk in upstream.aiter_raw():
            yield chunk

    @staticmethod
    def _target_url(request: Request, reservation: Reservation) -> str:
        path = request.scope.get("raw_path", request.url.path.encode("utf-8")).decode("latin-1")
        query = request.scope.get("query_string", b"")
        suffix = f"?{query.decode('latin-1')}" if query else ""
        return f"{reservation.backend_url}{path}{suffix}"

    @staticmethod
    def _request_headers(
        request: Request, reservation: Reservation, request_id: str
    ) -> list[tuple[bytes, bytes]]:
        headers = [
            (name, value)
            for name, value in request.headers.raw
            if name.lower() not in HOP_BY_HOP_HEADERS and name.lower() != b"content-length"
        ]
        lower_names = {name.lower() for name, _ in headers}
        if b"x-request-id" not in lower_names:
            headers.append((b"x-request-id", request_id.encode("ascii")))
        if reservation.api_key and b"authorization" not in lower_names:
            headers.append((b"authorization", f"Bearer {reservation.api_key}".encode()))
        return headers

    @staticmethod
    def _response_headers(upstream: httpx.Response, request_id: str) -> list[tuple[bytes, bytes]]:
        headers = [
            (name, value)
            for name, value in upstream.headers.raw
            if name.lower() not in HOP_BY_HOP_HEADERS
        ]
        if not any(name.lower() == b"x-request-id" for name, _ in headers):
            headers.append((b"x-request-id", request_id.encode("ascii")))
        return headers

    async def _finalize(
        self,
        *,
        request: Request,
        reservation: Reservation,
        request_id: str,
        started: float,
        first_byte_at: float | None,
        status_code: int,
        streaming: bool,
        user_id: str | None,
        usage: Usage,
        error: str | None,
    ) -> None:
        latency = time.perf_counter() - started
        await self._manager.release(reservation, latency)
        self._metrics.requests.labels(
            method=request.method,
            path=request.url.path,
            backend=reservation.backend_id,
            status=str(status_code),
        ).inc()
        self._metrics.request_duration.labels(
            backend=reservation.backend_id, streaming=str(streaming).lower()
        ).observe(latency)
        self._metrics.backend_latency.labels(backend=reservation.backend_id).observe(latency)
        self._analytics.submit(
            AnalyticsEvent(
                timestamp=utc_now(),
                backend=reservation.backend_id,
                request_id=request_id,
                latency=latency,
                time_to_first_token=(first_byte_at - started) if first_byte_at else None,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
                estimated_cost=reservation.estimated_cost,
                status_code=status_code,
                streaming=streaming,
                user_id=user_id,
                error=error,
            )
        )
        self._logger.info(
            "request_complete",
            request_id=request_id,
            backend=reservation.backend_id,
            latency=latency,
            status_code=status_code,
            streaming=streaming,
            scheduler_decision=reservation.backend_id,
            error=error,
        )

    def _record_failure(
        self,
        request: Request,
        reservation: Reservation,
        request_id: str,
        started: float,
        streaming: bool,
        user_id: str | None,
        exc: Exception,
    ) -> None:
        latency = time.perf_counter() - started
        self._metrics.requests.labels(
            method=request.method,
            path=request.url.path,
            backend=reservation.backend_id,
            status="502",
        ).inc()
        self._analytics.submit(
            AnalyticsEvent(
                timestamp=utc_now(),
                backend=reservation.backend_id,
                request_id=request_id,
                latency=latency,
                time_to_first_token=None,
                prompt_tokens=None,
                completion_tokens=None,
                estimated_cost=reservation.estimated_cost,
                status_code=502,
                streaming=streaming,
                user_id=user_id,
                error=str(exc),
            )
        )
        self._logger.error(
            "backend_connection_failed",
            request_id=request_id,
            backend=reservation.backend_id,
            latency=latency,
            error=str(exc),
        )
