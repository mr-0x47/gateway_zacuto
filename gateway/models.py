"""Shared domain models."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(slots=True)
class BackendSnapshot:
    id: str
    url: str
    healthy: bool
    outstanding_requests: int
    estimated_active_tokens: int
    average_latency: float
    last_health_check: datetime | None

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True, frozen=True)
class Reservation:
    backend_id: str
    backend_url: str
    estimated_cost: int
    api_key: str | None = None


@dataclass(slots=True)
class AnalyticsEvent:
    timestamp: datetime
    backend: str
    request_id: str
    latency: float
    time_to_first_token: float | None
    prompt_tokens: int | None
    completion_tokens: int | None
    estimated_cost: int
    status_code: int
    streaming: bool
    user_id: str | None
    error: str | None = None
