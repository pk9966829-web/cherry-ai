# Part 4.4 — Monitoring, Reliability & Performance Engine

## Operational telemetry

The API records a bounded rolling window of request metrics: request totals, status families, server/client errors, average latency, p50/p95/p99 latency, maximum latency, and per-route aggregates. Route labels are route templates only; query strings, request/response bodies, authorization headers, account identifiers, and arbitrary caller-supplied labels are never recorded.

The in-memory ring buffer is capped at 4,096 samples, route cardinality is capped, and updates are thread-safe. Metrics are process-local and reset on restart; they are not a substitute for durable multi-instance telemetry. Export to a shared metrics backend is a deployment integration, not silently implied.

## Authenticated diagnostics

GET /ops/metrics requires both Authorization: Bearer VOSI_AGENT_TOKEN and X-VOSI-Admin-Token. The service and operator secrets must each be at least 32 characters and must be different. The endpoint fails closed if either is missing, weak, or reused, and returns only aggregate operational measurements. Keep VOSI_ORCHESTRATION_ADMIN_TOKEN only in the operator/deployment secret store; never ship it to desktop or mobile clients.

Threshold alerts are included in the metrics snapshot when the rolling sample count reaches the configured minimum and latency/error thresholds are exceeded. Configure VOSI_OPS_P95_LATENCY_WARN_MS (default 1500), VOSI_OPS_ERROR_RATE_WARN_PERCENT (default 5), and VOSI_OPS_ALERT_MIN_REQUESTS (default 20). Resource pressure is reported through optional cross-platform psutil measurements and configurable VOSI_OPS_SYSTEM_MEMORY_WARN_PERCENT (default 90) and VOSI_OPS_PROCESS_MEMORY_WARN_MB (default 1024) thresholds. If process inspection is unavailable or restricted, resource fields are explicitly marked unavailable and request handling continues. Invalid settings safely fall back to defaults. These are diagnostic signals, not a paging service.

## Health probes

GET /health/live remains a process liveness probe. GET /health/ready remains a read-only dependency/configuration probe. Neither probe returns internal exception details or performs schema migrations.

## Reliability boundaries

- Metrics collection is best-effort and bounded; telemetry must not block request handling or retain user content.
- Resource measurements are coarse memory-pressure indicators, not host inventory or per-user accounting. The psutil dependency supports Windows, Linux, and macOS; restricted environments return an unavailable marker rather than failing requests.
- A process restart clears in-memory measurements.
- For multi-replica dashboards and alerting, configure a shared metrics collector/exporter at deployment time.
- Production SLO thresholds, paging integrations, load tests, and real failover drills must be defined and run against the actual deployment environment.
