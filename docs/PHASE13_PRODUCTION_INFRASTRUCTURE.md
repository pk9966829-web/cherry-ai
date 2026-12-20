# CHERRY AI Phase 13 — Production Infrastructure and Reliability

Phase 13 makes the existing deployment foundation safer to operate and more predictable under failure. The repository already has a single-node Docker/Caddy deployment, health endpoints, SQLite persistence, and a backup utility. This phase hardens and validates those components rather than replacing them with a different hosting architecture.

## 13.1 — Production deployment readiness
- Validate production configuration before containers start.
- Require strict multi-tenant mode, distinct non-placeholder secrets, HTTPS public API/provider endpoints, explicit CORS origins, matching API/domain configuration, and configured SMTP/provider values.
- Validate Docker Compose configuration in CI and document the operator preflight.
- Keep the supported deployment model explicit: one API instance with SQLite; no unsupported horizontal scaling claims.

## 13.2 — Monitoring and health checks
- Separate process liveness from dependency readiness; readiness probes perform read-only database checks and never run schema initialization on each poll.
- Emit bounded JSON request telemetry using route templates, status, duration, and validated request IDs; omit query strings, bodies, credentials, screen contents, and personal data.
- Test degraded storage, safe error responses, probe independence, and log privacy.

## 13.3 — Backup and disaster recovery
- Use SQLite's online backup API, reject symlinks/special upload entries, verify each archive before publishing it atomically, enforce per-database/total backup size limits before copying, and apply restrictive file permissions. Run the backup job isolated with no network, a read-only data mount/root filesystem, and bounded CPU/memory/PIDs.
- Verify archive paths, manifest declarations, secret-exclusion metadata, bounded sizes, and every SQLite integrity check before any restore. The verifier never extracts files or modifies live data. Provide a separate restore utility that requires a new, nonexistent destination, stages the verified content, and publishes it only after copy completion; CI performs a seeded backup → verify → isolated restore drill and checks SQLite integrity plus upload recovery.
- Treat backups as confidential because they contain account databases and user uploads even though deployment secret files are excluded. Document a starting 24-hour RPO / four-hour RTO planning target, encrypted off-host storage, 30-day retention, and require timed restore drills to measure actual recovery.

## 13.4 — Safe update and migration lifecycle
- Require unique, explicit API image release tags; reject floating `latest`, `local`, and `dev` tags in production configuration.
- Build the new API image while the old service remains live, then briefly stop API writes to create and verify a cross-database-consistent backup before switching containers. Restart the old API if backup creation or verification fails, run an HTTPS readiness gate after switching, and attempt rollback to the previous image if container recreation or readiness fails. The backup window causes temporary API downtime.
- Keep database migrations additive and backward-compatible within a release; require a verified backup and a rehearsed restore before any destructive migration. The update script does not automatically overwrite live data during rollback.
- Never auto-update desktop/mobile binaries without platform signing, user consent, and release-channel controls.

## 13.5 — Performance and resource bounds
- Add a global 16 MB streaming request-body ceiling while preserving the stricter 8 MB screen-image limit.
- Add a repeatable health-endpoint benchmark reporting p50/p95/p99 latency, throughput, and errors; document Docker CPU/memory observation during representative workloads.
- Keep benchmark traffic free of prompts, screenshots, credentials, and personal data; avoid brittle CI latency thresholds tied to shared runners.
- Preserve existing bounded task/agent payloads and avoid performance changes that weaken account isolation or approval checks.

## 13.6 — Fault tolerance and recovery
- Keep provider requests, SMTP, and SQLite waits bounded; disable hidden SDK retries and fail over once per unique provider endpoint/model.
- Test sanitized provider/SMTP failures, SQLite busy-timeout configuration, and ambiguous expired worker claims.
- Requeue only low-risk reversible worker actions; keep approval-gated or ambiguous claims for reconciliation. Preserve server-controlled idempotency and two-attempt retry ceilings.
- Document graceful degradation: local/device features remain available when AI providers fail, and email/worker failures do not falsely report successful actions.

## 13.7 — Final production validation
- Run full backend, desktop, frontend, Android unit-test and instrumentation-APK compilation, container, and security checks on the exact final commit.
- Provide opt-in live DNS/TLS/readiness and SMTP delivery diagnostics, and a documented physical Android/Windows validation runbook. Review deployment, monitoring, backup/restore, update, performance, and recovery evidence.
- Clearly separate automated CI evidence from required real-device and real-domain operator checks.

## Completion rule

A subphase is complete only when its implementation, regression tests, documentation, and exact-head CI checks pass. CI does not prove production DNS/TLS, SMTP delivery, physical-device behavior, restore drills, or live-provider reliability. Do not claim those checks passed unless they were actually performed.

Phase 13 remains unmerged until the user requests the merge process.
