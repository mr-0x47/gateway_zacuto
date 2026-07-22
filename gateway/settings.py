"""Validated gateway configuration and YAML loading."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class BackendSettings(BaseModel):
    """Configuration for one vLLM server."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_.-]+$")
    url: HttpUrl
    health_path: str = "/health"
    api_key: str | None = Field(default=None, repr=False)
    weight: float = Field(default=1.0, gt=0)


class SchedulerSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["least_outstanding"] = "least_outstanding"
    chars_per_token: float = Field(default=4.0, gt=0)
    default_max_tokens: int = Field(default=256, ge=0)


class AnalyticsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    database_path: str = "gateway-analytics.db"
    queue_size: int = Field(default=10_000, gt=0)
    batch_size: int = Field(default=100, gt=0)
    flush_interval_seconds: float = Field(default=1.0, gt=0)


class HealthSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interval_seconds: float = Field(default=5.0, gt=0)
    timeout_seconds: float = Field(default=2.0, gt=0)
    healthy_threshold: int = Field(default=1, gt=0)
    unhealthy_threshold: int = Field(default=2, gt=0)


class HttpSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connect_timeout_seconds: float = Field(default=10.0, gt=0)
    read_timeout_seconds: float | None = Field(default=None, gt=0)
    write_timeout_seconds: float = Field(default=60.0, gt=0)
    pool_timeout_seconds: float = Field(default=10.0, gt=0)
    max_connections: int = Field(default=1_000, gt=0)
    max_keepalive_connections: int = Field(default=200, gt=0)
    keepalive_expiry_seconds: float = Field(default=30.0, gt=0)


class LoggingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: str = "INFO"


class GatewaySettings(BaseModel):
    """Root application settings."""

    model_config = ConfigDict(extra="forbid")

    backends: list[BackendSettings]
    scheduler: SchedulerSettings = Field(default_factory=SchedulerSettings)
    analytics: AnalyticsSettings = Field(default_factory=AnalyticsSettings)
    health: HealthSettings = Field(default_factory=HealthSettings)
    http: HttpSettings = Field(default_factory=HttpSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)

    def validate_unique_backends(self) -> None:
        ids = [backend.id for backend in self.backends]
        if not ids:
            raise ValueError("at least one backend must be configured")
        if len(ids) != len(set(ids)):
            raise ValueError("backend ids must be unique")

    def public_dict(self) -> dict[str, object]:
        data = self.model_dump(mode="json")
        for backend in data["backends"]:
            if isinstance(backend, dict) and backend.get("api_key"):
                backend["api_key"] = "***"
        return data


DEFAULT_CONFIG_PATH = Path("config.yaml")


def load_settings(path: str | Path | None = None) -> GatewaySettings:
    """Load and validate configuration from YAML.

    ``GATEWAY_CONFIG`` takes precedence when no explicit path is supplied.
    """

    candidate: str | Path
    if path is not None:
        candidate = path
    else:
        candidate = os.getenv("GATEWAY_CONFIG") or DEFAULT_CONFIG_PATH
    config_path = Path(candidate)
    with config_path.open("r", encoding="utf-8") as stream:
        raw = yaml.safe_load(stream) or {}
    settings = GatewaySettings.model_validate(raw)
    settings.validate_unique_backends()
    return settings
