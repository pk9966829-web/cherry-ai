# CHERRY AI Part 4 — Infrastructure, Security & Experience

**Branch:** `feature/part4-infrastructure-security-experience`  
**Base:** `main` after Part 3 was merged  
**Contract:** Part 3 orchestration contract `1.0.0`

Part 4 supplies production guardrails around Parts 1–3. It does not replace the existing interface, rename CHERRY AI, or claim unsupported horizontal scaling.

## Implemented in this batch

1. **Tenant-scoped admission quotas.** Mission creation reserves requested token and cost budgets against a rolling account window and enforces active-mission and mission-count ceilings. Checks run inside the same SQLite `BEGIN IMMEDIATE` transaction as mission creation, preventing concurrent requests from racing past account ceilings. Completing, failing, or cancelling a mission releases its active-mission slot; its original token/cost reservation remains in the rolling window so repeatedly creating and terminating missions cannot bypass resource ceilings.
2. **Configurable resource policy.** Operators can tune active missions, rolling mission count, reserved token budget, reserved cost budget, and window duration through validated environment variables. Invalid values fail closed with a sanitized 503.
3. **Safe usage visibility.** `GET /orchestration/usage` returns only account-scoped aggregate counts, reserved/used budgets, and quota ceilings. It does not return goals, prompts, artifacts, credentials, or other tenants' data.
4. **Administrator-only global registry mutation.** The specialist registry is process-global, so a normal service bearer token is no longer sufficient to mutate it. `POST /orchestration/specialists` also requires a separate 32+ character `VOSI_ORCHESTRATION_ADMIN_TOKEN` supplied as `X-VOSI-Admin-Token`. The admin secret is rejected if it matches `VOSI_AGENT_TOKEN`.
5. **Deterministic quota responses.** Exhausted admission budgets return HTTP 429; identity/admin failures retain 401/403 semantics; invalid operator quota configuration returns sanitized 503.
6. **Regression coverage.** Tests cover account isolation, active-mission and rolling mission/token/cost limits, invalid configuration, admin-secret separation, aggregate-only usage output, invalid reservation values, and concurrent admission across independent store instances.

## Configuration

| Variable | Default | Meaning |
| --- | ---: | --- |
| `VOSI_ORCHESTRATION_MAX_ACTIVE_MISSIONS` | `3` | Concurrent non-terminal missions per account |
| `VOSI_ORCHESTRATION_MAX_DAILY_MISSIONS` | `30` | Mission creations in the rolling window |
| `VOSI_ORCHESTRATION_DAILY_TOKEN_BUDGET` | `2000000` | Sum of requested mission token reservations |
| `VOSI_ORCHESTRATION_DAILY_COST_USD` | `50.0` | Sum of requested mission cost reservations |
| `VOSI_ORCHESTRATION_QUOTA_WINDOW_HOURS` | `24` | Rolling quota window |
| `VOSI_ORCHESTRATION_ADMIN_TOKEN` | unset | Separate 32+ character secret for global specialist registration |

Set the admin token in the deployment secret manager, never in source control or client-side configuration. Rotate it through the normal secret-rotation process. Existing Part 3 service bearer authentication and account-session binding remain required.

## Scalability boundary

The supported production topology remains a single API instance using SQLite/WAL, as documented in Phase 13. Quota admission is transactionally safe within that supported topology; it is not distributed coordination across multiple API replicas. A future PostgreSQL/queue migration must preserve the same atomic, account-scoped admission contract. Expensive inference remains provider-side; desktop/mobile clients should remain lightweight.

## Validation status

This branch adds automated regression tests. Exact-head CI must pass before the batch is considered merge-ready. Hosted CI does not replace real-domain DNS/TLS checks, restore drills, SMTP delivery, or physical Windows/Android checks. Part 4 is not merged until explicitly approved.
