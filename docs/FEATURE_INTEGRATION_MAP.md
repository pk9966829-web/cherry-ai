# CHERRY AI feature-to-source integration map

**Review date:** 2026-12-18  
This map distinguishes existing code from the capability added in this branch. An upstream project listed as a design reference was not necessarily source-audited; see [open-source research](OPEN_SOURCE_RESEARCH.md) and the [license audit](OPEN_SOURCE_LICENSE_AUDIT.md).

| Capability | Cherry AI implementation | Source/reference | Validation and boundary |
| --- | --- | --- | --- |
| Durable task state, step dependencies, approval state, retry, checkpoint, cancellation, and task receipts | `backend/agent_runtime.py`, `backend/agent_api.py` | Cherry AI implementation; LangGraph Pregel is a stateful graph reference, not copied | SQLite task runtime and API tests. Only registered capabilities can be queued. |
| Goal decomposition and executor selection | `backend/companion_brain.py`, `backend/task_decomposition.py`, `backend/planner.py` | Cherry AI implementation; CrewAI/MetaGPT are future design references | Plans are checked against executor registry, paired device capabilities, supported platforms, and argument validators before queueing. |
| Public web search and source evidence | `backend/browser_agent_core.py` | Existing Cherry AI code; Browser Use was source-sampled as a broader browser-agent reference | Public HTTPS validation, bounded independent sources, bounded evidence, and untrusted-source handling. No web actions. |
| Durable public research task | `backend/agent_runtime.py` (`browser.research_public_web`), `backend/companion_brain.py`, `backend/agent_api.py`, `backend/cloud_worker.py`, `backend/cloud_browser_worker.py`, `backend/Dockerfile.cloud-worker` | Newly connected in this branch; source collector is Cherry AI's existing `browser_agent_core.research_public_web` | Account-bound paired-origin task; cloud worker capability must be enabled; max four sources and 5,000 evidence characters per source; read-only receipt. Tests added for planning, worker validation, task ownership, and rejecting malformed API arguments. |
| Product lookup | `backend/cloud_browser_worker.py` | Existing Cherry AI Playwright adapter | Read-only public Flipkart listings; unsupported sites, sign-in, CAPTCHA bypass, checkout, and purchase actions remain unavailable. |
| Screen observation and Windows actions | `backend/agent_runtime.py`, desktop executor sources under `desktop/` | Existing Cherry AI code; OpenHands/Open Interpreter were not source-integrated | Requires paired-device grants and local confirmation for sensitive actions; observed screen content is untrusted. |
| Persistent user memory | `backend/companion_brain.py`, `backend/personal_memory_api.py`, `backend/account_companion_store.py` | Existing opt-in account-scoped SQLite implementation; Mem0 source sampled as a retrieval design reference | Account ownership, consent, retention, and deletion are enforced by Cherry AI. No vector database added. |
| Coding agent and sandboxed repository editing | Not delivered by this branch | Aider (`aider/coders/base_coder.py`) and SWE-agent (`sweagent/agent/agents.py`) source samples | Follow-up needed: isolated worktree/container, command policy, resource controls, diff review, test evidence, rollback, and account authorization. |
| MCP/skill registry | Not delivered by this branch | MCP Python SDK, Composio, Continue, CrewAI, and AutoGPT repositories need source-path/license review | Do not expose dynamically installed tools until provenance, schema validation, permissions, compatibility, isolation, and removal are implemented. |
| Provider routing and multimodal flows | Existing provider and voice/screen pipelines; no change here | Cherry AI implementation | No new provider or multimodal capability is claimed by this branch. |
| Android/Windows pairing and identity | Existing identity, pairing, device registry, and desktop/Android sources | Cherry AI implementation | Account isolation and pairing permissions remain the authority; no package ID or UI was changed. |

## Research worker configuration

For a deployed cloud worker, include `browser.research_public_web` in `VOSI_CLOUD_WORKER_CAPABILITIES` on the API configuration, for example:

```dotenv
VOSI_CLOUD_WORKER_CAPABILITIES=browser.search_products,browser.research_public_web
```

Use a separate authenticated account session per account in hosted multi-tenant mode. The worker returns source evidence only; Cherry AI's response pipeline is responsible for synthesis and citation handling. A missing provider, blocked page, unsupported browser dependency, or empty evidence set must remain a visible failure instead of a claim that research succeeded.

## Not complete in this branch

This is a bounded integration increment, not completion of the master prompt. General interactive browsing, 10–30-source research missions, coding-agent execution, dynamic skill installation/MCP, specialist delegation, and full end-to-end Windows/Android acceptance still require implementation and verification. Do not mark the master acceptance criteria complete based on this map.
