# CHERRY AI — Part 3: Multi-Agent Orchestration & Productivity Engine

**Contract Version:** `1.0.0`  
**Branch:** `feature/part3-multi-agent-orchestration`

## Overview

Part 3 transforms CHERRY AI from a single-task assistant into a coordinated,
durable multi-agent workforce capable of executing 6–7+ independent specialist
work packages in parallel while preserving every existing `AgentRuntime`
permission, approval, and verification boundary.

No module in Part 3 grants execution authority over operating-system or
external actions. All worker proposals carry `execution_authority="none"` and
`proposed_actions_untrusted=True`.

## Cross-Part Integration Contract

| Part | Ownership | Part 3 Seam |
| --- | --- | --- |
| **Part 1** | Reasoning, model routing, memory, mission intelligence | `Part1RoutingAdapter` delegates profiling/ranking to `intelligence_policy` when present. |
| **Part 2** | Screen observation, device actions, signed execution receipts | `device_operator` emits bounded, approval-gated action proposals for `AgentRuntime`. |
| **Part 3** | Mission coordination, specialist workforce, parallel scheduling, verification | `backend/orchestration/*` and `/orchestration/*` HTTP API. |
| **Part 4** | Infrastructure, identity, deployment, quotas, telemetry | Service bearer auth (`VOSI_AGENT_TOKEN`) plus authenticated account-session binding (`X-VOSI-Account-Token`) in multi-tenant mode. |

## Core Components (`backend/orchestration/`)

1. **`contracts.py`** — Versioned frozen schemas (`MissionState`, `TaskState`,
   `VerificationStatus`, `ApprovalStatus`, `SpecialistProfile`, `TaskPackage`,
   `TaskResult`, `VerificationReport`, `CheckpointRecord`,
   `ApprovalRequestRecord`, `ArtifactRecord`, `MissionMetrics`,
   `MissionSnapshot`), strict numeric/text/JSON validation, SHA-256 approval
   digests, and iterative DAG cycle validation.
2. **`registry.py`** — Thread-safe, extensible specialist registry shipping
   with **7 core roles**:
   - `researcher` — multi-source HTTPS research and contradiction flagging
   - `software_engineer` — repo analysis, architecture, multi-module fix planning
   - `coder_tester` — isolated patching and test-evidence generation
   - `data_analyst` — structured metrics, comparisons, trade-off analysis
   - `writer` — consolidated deliverables and citation-preserving reports
   - `productivity` — multi-stage project planning, milestones, connector drafts
   - `device_operator` — approval-gated Part 2 Windows/Android/browser proposals
   
   New roles register via `SpecialistRegistry.register()` or
   `POST /orchestration/specialists` without modifying the orchestrator.
3. **`allocator.py` + `provider_workers.py`** — Coordinates task profiling and provider scoring via
   `Part1RoutingAdapter`, loads configured OpenAI-compatible provider credentials from environment variables,
   dispatches role-aware specialist prompts, tracks provider health, and applies bounded
   concurrency, token/cost accounting, timeout handling, and rate-limit retry signals.
   Workers produce analytical/drafting artifacts only; they have no tools or side-effect authority.
4. **`store.py`** — Account-isolated SQLite persistence (WAL mode) storing
   missions, DAG work packages, atomic leases, checkpoints, versioned shared
   artifacts (with role ACLs and SHA-256 hashes), digest-bound approvals,
   independent verification reports, conflict-safe resource locks, and an
   append-only hash-chained audit ledger (`verify_audit_chain`).
5. **`scheduler.py`** — Sliding-window `ProviderRateLimiter`,
   `ConcurrencyMeter` (measures true peak concurrency, total worker time, and
   speedup factor), bounded exponential backoff, and allow-listed transient
   error classification.
6. **`verifier.py`** — Independent `QualityVerifier` performing safety-boundary
   checks, deliverable completeness checks, duplicate-output detection,
   cross-worker conflict detection, HTTPS/public-IP source validation with
   contradiction detection, coding test-evidence verification, artifact reference
   checks, heuristic quality scoring, and escalation.
7. **`orchestrator.py`** — Central `MissionOrchestrator` coordinating bounded
   parallel execution (`ThreadPoolExecutor`, 7+ workers), DAG readiness and
   failure propagation, budget/deadline guards, isolated ACL-filtered task
   contexts, failover/reassignment, restart recovery, cancellation, and
   consolidated final deliverable assembly.
8. **`workflows.py`** — Four reusable end-to-end DAG templates:
   - `deep_research_report`
   - `repo_multi_fix`
   - `parallel_feature_dev`
   - `cross_surface_mission` (7 parallel specialist packages with approval-gated
     device handoff)

## HTTP API (`backend/orchestration_api.py`)

Mounted under `/orchestration` in `backend/main.py`:

- `GET /orchestration/health`
- `GET /orchestration/workflows`
- `GET /orchestration/specialists`
- `POST /orchestration/specialists`
- `POST /orchestration/missions`
- `GET /orchestration/missions`
- `GET /orchestration/missions/{mission_id}`
- `POST /orchestration/missions/{mission_id}/run` — synchronous execution; accepts optional `max_concurrency_override`, rejects duplicate concurrent runs, and returns 503 until a configured provider worker is available.
- `POST /orchestration/missions/{mission_id}/cancel`
- `POST /orchestration/missions/{mission_id}/recover`
- `GET /orchestration/missions/{mission_id}/checkpoints`
- `GET /orchestration/missions/{mission_id}/artifacts`
- `GET /orchestration/missions/{mission_id}/verifications`
- `GET /orchestration/missions/{mission_id}/audit`
- `POST /orchestration/missions/{mission_id}/approvals/{approval_id}`

## Audit of Existing Repository Foundations

During repository audit, unmerged PR #102
(`integration/open-source-agent-upgrades`, CI green but conflicted against
`main`) already introduced standalone specialist queue, review, dispatcher,
supervisor, skill lifecycle, and MCP foundations (`specialist_*.py`,
`mission_orchestrator.py`). To avoid duplicating or overwriting that branch,
Part 3 lives cleanly in the modular `backend/orchestration/` package and
exposes minimal 2-line mounting in `backend/main.py`.

## Known Limitations

- The HTTP API now attaches role-aware OpenAI-compatible specialist workers when
  provider credentials are configured. They can research from supplied context,
  analyze, plan, and draft outputs, but do not have live browser/repository/device
  tools. Those capabilities require explicit adapters and must preserve Part 2
  approvals and execution receipts. Without provider credentials, mission execution
  returns 503 rather than silently failing every package.
- The Part 3 bearer token remains a shared service credential. In multi-tenant
  mode, every mission route also requires `X-VOSI-Account-Token`, validated
  against the existing identity session store; a supplied `X-Cherry-Account-Id`
  must match that authenticated session. In single-tenant deployments,
  `VOSI_ORCHESTRATION_ACCOUNT_ID` can optionally pin the permitted account.
- Heuristic quality scores are deterministic review rubrics, not calibrated
  probabilities of truth.
- `Part1RoutingAdapter` activates live `intelligence_policy` profiling once
  Part 1 (PR #111) is merged into the same branch.
- Physical Windows/Android device execution remains owned by Part 2 and
  `AgentRuntime`; Part 3 produces validated, approval-gated proposals only.
