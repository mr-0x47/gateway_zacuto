"""Application-scoped Prometheus metrics."""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest


class GatewayMetrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry(auto_describe=True)
        self.requests = Counter(
            "vllm_gateway_requests_total",
            "Requests handled by the gateway",
            ("method", "path", "backend", "status"),
            registry=self.registry,
        )
        self.request_duration = Histogram(
            "vllm_gateway_request_duration_seconds",
            "End-to-end request duration",
            ("backend", "streaming"),
            registry=self.registry,
        )
        self.ttft = Histogram(
            "vllm_gateway_ttft_seconds",
            "Time to first response byte/token",
            ("backend",),
            registry=self.registry,
        )
        self.backend_latency = Histogram(
            "vllm_gateway_backend_latency_seconds",
            "Backend request latency",
            ("backend",),
            registry=self.registry,
        )
        self.scheduler_decisions = Counter(
            "vllm_gateway_scheduler_decisions_total",
            "Scheduler backend selections",
            ("scheduler", "backend"),
            registry=self.registry,
        )
        self.backend_health = Gauge(
            "vllm_gateway_backend_healthy",
            "Backend health (1 healthy, 0 unhealthy)",
            ("backend",),
            registry=self.registry,
        )
        self.active_requests = Gauge(
            "vllm_gateway_active_requests",
            "Outstanding requests",
            ("backend",),
            registry=self.registry,
        )
        self.active_tokens = Gauge(
            "vllm_gateway_estimated_active_tokens",
            "Estimated tokens active on a backend",
            ("backend",),
            registry=self.registry,
        )
        self.analytics_dropped = Counter(
            "vllm_gateway_analytics_dropped_total",
            "Analytics events dropped because the queue was full",
            registry=self.registry,
        )

    def render(self) -> bytes:
        return generate_latest(self.registry)
