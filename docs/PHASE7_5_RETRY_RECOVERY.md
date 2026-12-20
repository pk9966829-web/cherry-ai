# CHERRY AI Phase 7.5 — Retry, Error Handling & Recovery

## Runtime retry contract

- Retries are restricted to the existing idempotent capability allow-list: `device.volume.set`, `browser.search_products`, and bounded read-only `browser.research_public_web`.
- The server classifies retryability from a narrow error-code allow-list: `network_timeout`, `device_busy`, `executor_unavailable`, and `rate_limited`. The adapter's legacy `retryable` boolean is not trusted.
- Retryable capabilities receive at most three total attempts. Delays are bounded exponential backoff (2 seconds, then 10 seconds).
- A failed transient attempt remains pending with a persisted UTC `retry_at`; device polling cannot claim it before that time.
- The runtime records the error code, retry time, delay and attempt outcome in the task audit ledger. Step snapshots expose `retry_at` and `last_error_code`.
- Non-allow-listed failures remain terminal. Successful executor receipts clear the retry schedule and retain the existing distinction between execution success and outcome verification.

## Safety boundaries

- No automatic retry is permitted for high-risk, non-idempotent, screen, file, keyboard, call, messaging, or other side-effecting capabilities.
- Retry metadata is persisted in SQLite and survives process restarts.
- The legacy result API boolean remains accepted for compatibility but cannot grant retry eligibility.
- A retry is not a guarantee that a remote action did not occur; the allow-list is deliberately narrow and must remain limited to idempotent operations.

## Tests

From `backend`:
```powershell
py -3.12 -m pytest tests/test_phase7_5_retry_recovery.py tests/test_phase7_4_task_state_ledger.py tests/test_phase7_3_execution_engine.py -v
py -3.12 -m pytest -v
```

Physical paired-device acceptance remains part of final Phase 7 validation.
