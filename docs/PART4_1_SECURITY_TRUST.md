# CHERRY AI Part 4.1 — Security & Trust Foundation

**Branch:** `feature/part4-1-security-trust`  
**Base:** `main`  
**Status:** Implementation batch; exact-head CI required before merge.

## Implemented

1. **Server-bound single-tenant identity.** When `VOSI_MULTI_TENANT=false`, every orchestration request is now bound to `VOSI_ORCHESTRATION_ACCOUNT_ID`. The caller may omit `X-Cherry-Account-Id`; if supplied, it must match the configured identity. Missing server binding fails closed with HTTP 503 and a mismatched identity is rejected with HTTP 403. This removes the unsafe fallback in which any caller holding the shared service token could choose an arbitrary tenant identifier.
2. **Session-bound multi-tenant identity.** The existing multi-tenant path continues resolving the account from the server-side identity session. A caller-supplied account header is only a consistency check and cannot establish identity.
3. **Separate global administrator credential.** Global specialist-registry mutation now requires both the service bearer token and a dedicated `X-VOSI-Admin-Token`. The admin secret must be at least 32 characters, distinct from the service token, and not an obvious placeholder or low-diversity repeated value. Comparisons use constant-time equality.
4. **Fail-closed policy helpers.** New reusable security policy primitives validate opaque account identifiers, enforce server-bound single-tenant identity, and validate distinct administrator secrets.
5. **Privileged-action audit trail.** Global specialist registration and rejected administrator authorization attempts are written to the existing bounded SQLite security audit ledger. Only fixed allow-listed event names, the specialist role identifier and outcome are stored; credentials, headers and request bodies are excluded. The ledger retains its existing 90-day/10,000-event bounds.\n6. **Regression tests.** Tests cover absent/invalid account binding, client account spoofing, constant-time secret matching, short/reused/placeholder administrator secrets, denied admin registration, successful registration with both credentials, and audit-event privacy/allow-list behavior.

## Required configuration

For a single-tenant deployment, set `VOSI_ORCHESTRATION_ACCOUNT_ID` to the one account identity allowed to use orchestration. For multi-tenant deployments, set `VOSI_MULTI_TENANT=true` and continue using authenticated account sessions.

Set `VOSI_AGENT_TOKEN` to an independently generated high-diversity random secret of at least 32 characters. Set `VOSI_ORCHESTRATION_ADMIN_TOKEN` to an independently generated random secret of at least 32 characters. Keep it in the server-side secret manager. Never place it in frontend files, desktop/mobile app configuration, logs, or source control. Rotate it independently from `VOSI_AGENT_TOKEN`.

## Security boundaries and limitations

- The shared service bearer remains a service-to-service credential; it is not a substitute for end-user account sessions in multi-tenant mode.
- The administrator token protects process-global specialist registration. It does not grant mission execution authority or bypass mission approvals.
- Existing Part 3 approval digests, account-scoped storage, device permissions, and signed execution receipts remain in force.
- This batch does not claim a complete external penetration test, formal threat-model sign-off, distributed rate limiting, or production key-management certification.
- No CHERRY AI product branding or existing UI has been changed.

## Verification gate

The new and existing orchestration tests, full backend test suite, and repository CI must pass on the exact branch head. Production rollout additionally requires secret provisioning, multi-tenant configuration review, and a deployment smoke test.
