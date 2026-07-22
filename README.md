# vLLM OpenAI Gateway

A production-oriented, OpenAI-compatible reverse proxy and scheduler for a pool of
vLLM servers. It forwards request bodies byte-for-byte, streams raw response chunks,
and treats unknown OpenAI fields and future `/v1/*` routes as opaque data. Multimodal
content, tools, structured outputs, reasoning fields, and base64 payloads therefore do
not require gateway updates.

The default configuration balances requests across:

- `http://localhost:8001` (`gpu0`)
- `http://localhost:8002` (`gpu1`)

## Features

- Transparent catch-all proxy for every method under `/v1` (chat completions,
  responses, completions, embeddings, models, and future endpoints)
- Raw SSE streaming with no response buffering or decompression
- Least-active-token scheduling with concurrency-safe reservations
- Automatic backend removal and restoration through periodic health checks
- Non-blocking, bounded analytics queue backed by WAL-mode SQLite
- Prometheus request, latency, TTFT, scheduling, load, and health metrics
- Structured JSON logs and request-ID propagation
- Application-scoped dependency container; no mutable service singletons
- Replaceable protocols for scheduling, analytics storage, and health checking

## Quick start

Python 3.12 is required. Start vLLM on ports 8001 and 8002, then:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
uvicorn gateway.app:app --host 0.0.0.0 --port 8000
```

Or install runtime dependencies only:

```bash
pip install -r requirements.txt
uvicorn gateway.app:app
```

The standard OpenAI SDK works unchanged:

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8000/v1", api_key="unused")
response = client.chat.completions.create(
    model="google/gemma-4-31b-it",
    messages=[{"role": "user", "content": "Hello"}],
    stream=True,
)
for chunk in response:
    print(chunk)
```

Set `GATEWAY_CONFIG=/path/to/config.yaml` to use another YAML file. Add any number
of entries to `backends`; no code change is needed. Backend API keys can optionally
be set with `api_key` and are only injected when the client did not send an
`Authorization` header. `/admin/config` always redacts them.

## Scheduling and payload transparency

The scheduler estimates `prompt tokens + max output tokens`. It uses explicit token
fields when available and otherwise applies a configurable character heuristic to
generic prompt/message/input content. This observation does not alter serialization:
the original body bytes, query string, content type, and non-hop-by-hop headers are
sent upstream. Backend load is reserved atomically and released when the response
stream completes, errors, or the client disconnects.

Health checks run concurrently every five seconds by default. A backend is excluded
after the configured consecutive failure threshold and returns after its consecutive
success threshold. If none are healthy, the proxy responds with an OpenAI-shaped 503.

## Endpoints

| Endpoint | Purpose |
|---|---|
| `/v1/{path}` | Transparent OpenAI-compatible proxy |
| `/metrics` | Prometheus exposition |
| `/admin/backends` | Live backend state and load |
| `/admin/stats` | Persisted analytics summary and queue depth |
| `/admin/health` | Gateway/backend readiness (503 when none healthy) |
| `/admin/config` | Effective configuration with secrets redacted |
| `/admin/docs` | Admin OpenAPI documentation |

Protect `/admin/*` and `/metrics` at the network or ingress layer in production.

## Analytics

Each completed request records timestamp, backend, request ID, latency, TTFT, usage
tokens when vLLM returns them, estimated cost, status, streaming mode, optional OpenAI
`user`, and an error string. Request handling only calls `put_nowait`; a full queue
drops analytics instead of adding inference latency and increments
`vllm_gateway_analytics_dropped_total`.

SQLite uses WAL mode and batched writes. Implement `AnalyticsStorage` to replace it
with PostgreSQL, Kafka, ClickHouse, or another sink. For multi-process Uvicorn, use a
separate database file per worker or replace SQLite with a shared analytics backend.

## Operations

`docker compose up --build` launches the gateway, Prometheus, and Grafana using host
networking so the default localhost vLLM URLs remain valid. Host networking is aimed
at Linux deployments; on Docker Desktop, change backend URLs to
`host.docker.internal` and use regular port mappings.

Examples are provided in:

- `examples/config.yaml`
- `examples/prometheus.yml`
- `examples/grafana-dashboard.json`
- `examples/nginx.conf` (SSE buffering disabled)

Set a long ingress read timeout for generation requests. Run one gateway process per
SQLite file. Horizontal gateway replicas should use a distributed scheduler/load
store in a future implementation because in-memory load counters are process-local.

## Development

```bash
ruff check .
ruff format --check .
mypy gateway
pytest
```

The tests cover configuration safety, scheduler reservations, unhealthy pools,
arbitrary future routes, byte-identical multimodal JSON forwarding, SSE pass-through,
load release, metrics, and admin endpoints.

## Extension points

`Scheduler`, `AnalyticsStorage`, and `HealthChecker` are protocols. Backend state and
proxy concerns are isolated, leaving clear seams for sticky sessions, model-aware
routing, KV/prefix-cache signals, priority queues, authentication, rate limits,
dynamic registration, and a Redis-backed distributed scheduler.

## License

Apache-2.0.
