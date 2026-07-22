"""Non-blocking analytics queue with replaceable storage."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Protocol

import aiosqlite

from gateway.logging import get_logger
from gateway.metrics import GatewayMetrics
from gateway.models import AnalyticsEvent
from gateway.settings import AnalyticsSettings


class AnalyticsStorage(Protocol):
    async def initialize(self) -> None: ...
    async def write_batch(self, events: Sequence[AnalyticsEvent]) -> None: ...
    async def stats(self) -> dict[str, object]: ...
    async def close(self) -> None: ...


class SQLiteAnalyticsStorage:
    def __init__(self, path: str) -> None:
        self._path = path
        self._connection: aiosqlite.Connection | None = None

    async def initialize(self) -> None:
        self._connection = await aiosqlite.connect(self._path)
        await self._connection.execute("PRAGMA journal_mode=WAL")
        await self._connection.execute("PRAGMA synchronous=NORMAL")
        await self._connection.execute(
            """CREATE TABLE IF NOT EXISTS request_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL, backend TEXT NOT NULL,
                request_id TEXT NOT NULL, latency REAL NOT NULL,
                time_to_first_token REAL, prompt_tokens INTEGER,
                completion_tokens INTEGER, estimated_cost INTEGER NOT NULL,
                status_code INTEGER NOT NULL, streaming INTEGER NOT NULL,
                user_id TEXT, error TEXT
            )"""
        )
        await self._connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_events_timestamp ON request_events(timestamp)"
        )
        await self._connection.commit()

    async def write_batch(self, events: Sequence[AnalyticsEvent]) -> None:
        connection = self._require_connection()
        await connection.executemany(
            """INSERT INTO request_events (
                timestamp, backend, request_id, latency, time_to_first_token,
                prompt_tokens, completion_tokens, estimated_cost, status_code,
                streaming, user_id, error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    event.timestamp.isoformat(),
                    event.backend,
                    event.request_id,
                    event.latency,
                    event.time_to_first_token,
                    event.prompt_tokens,
                    event.completion_tokens,
                    event.estimated_cost,
                    event.status_code,
                    int(event.streaming),
                    event.user_id,
                    event.error,
                )
                for event in events
            ],
        )
        await connection.commit()

    async def stats(self) -> dict[str, object]:
        connection = self._require_connection()
        cursor = await connection.execute(
            """SELECT COUNT(*), COALESCE(AVG(latency), 0),
               COALESCE(AVG(time_to_first_token), 0),
               COALESCE(SUM(prompt_tokens), 0), COALESCE(SUM(completion_tokens), 0)
               FROM request_events"""
        )
        row = await cursor.fetchone()
        await cursor.close()
        assert row is not None
        return {
            "request_count": row[0],
            "average_latency": row[1],
            "average_ttft": row[2],
            "prompt_tokens": row[3],
            "completion_tokens": row[4],
        }

    async def close(self) -> None:
        if self._connection is not None:
            await self._connection.close()
            self._connection = None

    def _require_connection(self) -> aiosqlite.Connection:
        if self._connection is None:
            raise RuntimeError("analytics storage is not initialized")
        return self._connection


class AnalyticsService:
    """A bounded, best-effort queue that never delays proxy responses."""

    def __init__(
        self,
        settings: AnalyticsSettings,
        storage: AnalyticsStorage,
        metrics: GatewayMetrics,
    ) -> None:
        self._settings = settings
        self._storage = storage
        self._metrics = metrics
        self._queue: asyncio.Queue[AnalyticsEvent] = asyncio.Queue(settings.queue_size)
        self._worker: asyncio.Task[None] | None = None
        self._logger = get_logger()

    async def start(self) -> None:
        await self._storage.initialize()
        self._worker = asyncio.create_task(self._run(), name="analytics-writer")

    def submit(self, event: AnalyticsEvent) -> None:
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self._metrics.analytics_dropped.inc()
            self._logger.warning("analytics_event_dropped", request_id=event.request_id)

    async def stats(self) -> dict[str, object]:
        result = await self._storage.stats()
        result["queue_depth"] = self._queue.qsize()
        return result

    async def close(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            try:
                await self._worker
            except asyncio.CancelledError:
                pass
            self._worker = None
        while not self._queue.empty():
            await self._flush()
        await self._storage.close()

    async def _run(self) -> None:
        while True:
            try:
                await asyncio.sleep(self._settings.flush_interval_seconds)
                await self._flush()
            except asyncio.CancelledError:
                raise
            except Exception:
                self._logger.exception("analytics_write_failed")

    async def _flush(self) -> None:
        events: list[AnalyticsEvent] = []
        while len(events) < self._settings.batch_size:
            try:
                events.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        if events:
            await self._storage.write_batch(events)
            for _ in events:
                self._queue.task_done()


class DisabledAnalyticsService:
    async def start(self) -> None:
        return None

    def submit(self, event: AnalyticsEvent) -> None:
        del event

    async def stats(self) -> dict[str, object]:
        return {"enabled": False}

    async def close(self) -> None:
        return None


Analytics = AnalyticsService | DisabledAnalyticsService
