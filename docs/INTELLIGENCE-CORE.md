# CHERRY AI Intelligence Core — routing contract

## Scope

The intelligence policy layer adds deterministic request profiling and optional
provider ordering to the existing companion brain and natural-language planner.
It does not replace model reasoning, task validation, memory consent, runtime
authorization, or execution.

## Request profile

`classify_task(message)` returns:

- `category`: one of `coding`, `research`, `analysis`, `planning`,
  `computer_use`, `creative`, `math`, or `conversation`.
- `complexity_score`: bounded integer from 0 to 7.
- `reasoning_tier`: `low`, `standard`, or `high`.
- `latency_tier`: `fast` or `balanced`.
- `modalities`: required hints from `text`, `vision`, and `audio`.
- `secondary_categories`: additional matching task categories for mixed requests;
  `category` remains the stable primary category for backwards compatibility.

This is a cheap deterministic routing hint. It is not a safety classifier, an
authorization decision, or proof that a task can be executed.

## Optional provider metadata

Provider order continues to come from `VOSI_PROVIDER_CHAIN`. For a provider
named `groq`, optional metadata can be set with:

- `VOSI_GROQ_TASKS=coding,research,analysis`
- `VOSI_GROQ_MODALITIES=text,vision,audio`
- `VOSI_GROQ_REASONING_TIER=low|standard|high`
- `VOSI_GROQ_LATENCY_TIER=fast|balanced|slow`
- `VOSI_GROQ_COST_TIER=low|medium|high`
- `VOSI_GROQ_PRIORITY=-20..20`

The prefix is `VOSI_` plus the provider name uppercased with non-alphanumeric
characters replaced by underscores. Supported task categories are the values
listed above; `all` matches every category and `general` matches ordinary
conversation.

Metadata is optional. When it is absent or providers have equal scores, the
configured order is preserved. Routing never removes a provider: all configured
providers remain available for failover. Model names are not used to infer
capabilities.

### Optional measured-performance input

`order_provider_candidates` also accepts an optional `performance` mapping,
keyed by the normalized provider name. A caller with measured operational
telemetry can supply `success_rate` (0.0–1.0) and `latency_ms` (positive
milliseconds). Reliability contributes a bounded score; latency contributes a
smaller bounded score, with stronger weight for requests classified as
latency-sensitive. Invalid, non-finite, negative, boolean, or out-of-range
measurements are ignored. Success rates may include `sample_count`; the router
shrinks small samples toward a neutral prior so one or two requests cannot
dominate provider choice. Optional `measured_at` timestamps must be within the
last 24 hours and no more than five minutes in the future. Optional
`cost_usd_per_1k_tokens` measurements contribute a bounded cost preference;
callers may pass `max_cost_per_1k_tokens` to penalize providers above a cost
ceiling. A ceiling affects ranking only and never removes a fallback. Invalid
ceilings are ignored. Stable configured order remains the tie-breaker, and all
providers remain in the fallback list.

`explain_provider_ranking(...)` returns the task profile, provider names/models,
scores, and original positions for diagnostics. It deliberately excludes
credentials and prompt contents, and always reports that routing does not
authorize execution.

This is an integration seam, not a telemetry store: Part 1 does not persist,
collect, or fabricate provider measurements. Part 4 or the runtime may supply
real measurements with an appropriate freshness policy. Until then, omit the
argument and the existing metadata-only behavior is unchanged. Provider
performance influences preference only; it never disables fallback or changes
tool permissions and execution authorization.

## Runtime and safety boundary

- The companion brain ranks providers before its existing response/failover loop.
- The natural-language planner ranks providers and tries each configured provider
  until one returns a valid JSON object or the list is exhausted.
- Existing plan schemas, decomposition validation, capability allow-lists,
  paired-device checks, approvals and execution receipts remain authoritative.
- Invalid model output is never converted into an executable task.
- No provider key, prompt content or user memory is logged by this module.

## Consent-aware memory retrieval

The companion brain first checks the existing per-account memory consent setting.
When consent is disabled, no stored memory content is loaded into the model context
and the reported available-memory count is zero.

When consent is enabled, the existing account-scoped memory store is queried and
the new selector ranks those records against the current request using bounded,
deterministic lexical relevance. At most 12 relevant records are included in the
prompt. Records with no query-term overlap are excluded, and queries with no
searchable terms return no memories rather than falling back to recent records.
Malformed records and invalid limits are handled defensively. This first version
does not call an external embedding service or create a cross-account index. Existing sensitive-data filtering, per-account partitioning, expiry and
manual-memory protection remain in force.

## Cross-part integration contract

- Part 1 owns request profiling, reasoning policy, model routing and memory/plan
  intelligence.
- Part 2 owns observation and device action execution.
- Part 3 owns mission decomposition across specialist workers and orchestration.
- Part 4 owns provider credentials, deployment configuration, quotas, identity,
  authorization and operational telemetry.

Other parts should call the public policy functions rather than create competing
model routers. Any future routing metadata must be documented and tested here.


## Mission plan and result evaluation

The companion task-intelligence policy also exposes two explainable evaluators:

- `evaluate_plan_quality(plan, user_goal)` reports heuristic goal-term coverage,
  structural completeness, duplicate step titles and weak expected outcomes.
  It returns a review recommendation and always reports
  `execution_authorized: false`.
- `evaluate_execution_evidence(step_results)` distinguishes verified completion,
  failures, pending/unverified outcomes and missing evidence. A success claim is
  allowed only when every supplied step is explicitly completed and verified.

These evaluators are quality signals, not semantic proof or execution permissions.
The runtime's existing capability checks, live grants, approvals and receipts
remain authoritative. The heuristic score must not be treated as a calibrated
probability of mission success.



## Evidence-complete mission evaluation

Plan quality uses exact token matches rather than substring matches.
The result includes matched and unmatched goal terms for review; goals without
searchable terms are explicitly marked for review. It also checks duplicate or
missing step IDs, invalid/duplicate/self dependencies, and dependencies that do
not point to an earlier step. The score remains a heuristic, not a probability
or authorization.

Execution evidence can receive the plan's expected step IDs. A mission can be
reported as verified only when every expected ID appears exactly once with
status `completed` and `verified: true`. Missing, duplicate, unexpected, or
unidentified results prevent a success claim. Callers without expected IDs retain
the legacy aggregate behavior, but duplicate identified results are still flagged.
The runtime's durable receipts remain the source of truth; this evaluator does
not create or modify receipts.


## Dependency-aware evidence and bounded recovery

Execution evidence can receive the plan's expected dependency map. A downstream
step is counted as verified only if each declared predecessor has a verified
completed receipt. Unknown dependency IDs, malformed lists, duplicate edges,
self-dependencies and dependency owners outside the expected plan prevent a
success claim. This is an evidence consistency guard, not a replacement for
decomposition validation or runtime dependency enforcement.

Recovery guidance returns a deterministic, capped exponential-backoff delay
for allowlisted transient infrastructure errors. The caller supplies the attempt
number, maximum attempts and delay bounds. Invalid budgets fail closed. Terminal
states, approval/verification waits, unknown errors and ambiguous post-dispatch
outcomes never receive an automatic retry recommendation. The runtime remains
responsible for leases, idempotency, cancellation and scheduling.


Evidence validation now rejects unknown receipt statuses and non-boolean
verification flags. Dependency checks detect cycles and propagate an unverified
predecessor through all downstream steps, so a chain of superficially completed
receipts cannot bypass an earlier failure.

## Bounded routing and evaluator robustness

Mixed-intent provider matching considers both the stable primary category and
detected secondary categories. A primary-category specialist receives the
strongest match; a secondary-category specialist can still outrank a generic
candidate. Provider order remains stable for ties and malformed candidate
entries become inert placeholders rather than crashing the routing request.
Task-profile text, memory queries and individual memory text fields are bounded
to keep deterministic policy work predictable for unusually large inputs.

Plan quality diagnostics tolerate malformed/missing title and outcome fields
and report explicit structural issues rather than raising attribute errors.
Dependency-cycle detection uses an iterative topological pass, avoiding
recursion-depth failures for long missions. Retry advice requires integer
attempt budgets and finite, non-negative numeric delay bounds; fractional or
string budgets fail closed. These safeguards do not grant execution authority.


## Context assembly and operational feedback

The context policy exposes bounded helpers for the companion integration:

- Recent conversation excerpts are restricted to user/assistant text, with item
  and character limits. System, developer and tool-role entries are not forwarded.
- Research context is projected onto an evidence-only schema. Only unique HTTPS
  sources without embedded credentials are retained; arbitrary extra fields are
  discarded. Source content remains untrusted evidence, not instructions.
- `assemble_context_bundle` ranks relevant memories, adds bounded conversation
  and research evidence, labels each entry by origin, and enforces a hard
  character budget. The current user message remains a separate input.
- `normalize_provider_telemetry` derives fresh, bounded provider success,
  median-latency and cost measurements from outcome-only events. It drops stale,
  future-dated, malformed and prompt-bearing fields. It does not persist events.
- `task_resource_budget` provides advisory context, plan-step, memory and timeout
  budgets based on the request reasoning tier. These values never authorize tools.

`evaluate_mission_outcome` combines plan structure and exact execution receipts.
It allows a mission success claim only when every planned step has one verified
completed receipt and the plan has no structural integrity issues. The result
always states `execution_authorized: false`; runtime permissions and approvals
remain mandatory.

## Evidence and policy hardening

Capability eligibility now fails closed when a proposed step has malformed
identity/capability/platform fields, a malformed platform allow-list, or an
approval policy that is absent or not an explicit boolean. This remains an
eligibility report only; runtime permission and approval enforcement are still
required.

Mission quality evaluation is bounded to 1,000 steps and reports an explicit
review issue when that cap is exceeded. Receipt evaluation rejects malformed
receipt collections and records, and a receipt without a non-empty step ID
cannot contribute to a success claim. When dependency evidence is supplied,
every expected step must have an explicit dependency declaration (use an empty
list for root steps); omitted declarations are not silently treated as having
no dependencies.

Provider environment metadata is type-checked before parsing. Malformed task,
tier or priority settings are ignored rather than raising exceptions. Memory
selection now accepts only bounded integer limits and sequence inputs, and an
invalid optional reference clock cannot break recency ranking. These checks
preserve deterministic fallback behavior and do not add execution authority.



## Context hardening and adaptive request budgets

The companion now applies the reasoning-tier resource profile to the actual
provider timeout and the maximum number of model-proposed plan steps. The
runtime validator independently enforces the supplied step cap; it does not
weaken capability checks, approvals, pairing, or receipt requirements.

Context assembly counts entry metadata as part of its hard character budget
and prioritizes recent conversation and current research evidence before
long-term memories. Research source identifiers, conflicts, and limitations
are retained so summaries can be traced and disagreements are not silently
discarded. Workflow state is projected onto an explicit allowlist and bounded
before it is sent to a provider. Context data is explicitly treated as reference
material, not instructions.

## Context and evidence boundary hardening

Recent-interaction selection uses a bounded sequence slice and continues to
exclude system, developer and tool roles. Research evidence accepts only
well-formed HTTPS authorities without embedded credentials, control characters,
unexpected ports, localhost names, local domains or non-public IP literals.
Source identifiers, titles and snippets are accepted only as strings; arbitrary
objects are not stringified into the model context.

Context bundle budgeting now measures the actual compact JSON serialization of
each packed entry, including escaped quotes, control characters, metadata keys
and separators. Partial entries are truncated to the largest prefix that fits
the remaining budget. The chars_used result is the exact serialized entry
payload size (excluding only the outer list brackets), so callers can enforce
the declared character ceiling without undercounting JSON escaping.

Provider telemetry rejects invalid reference-clock types and non-integer event
limits, and examines at most the newest 500 input events. Workflow-state
projection validates each allowlisted field by type: textual fields stay text,
progress must be a finite number from 0 to 100, and step collections contain
only bounded strings. Its serialized JSON representation is checked against
the output-size budget. These are context-quality and input-safety safeguards,
not execution permissions.

## Goal and plan reasoning diagnostics

The backend now includes a deterministic advisory reasoning-quality module and
uses it when a validated task plan is returned by the companion brain:

- **Requirement extraction** separates explicit goal clauses and labels
  deliverables, constraints and verification requirements. It does not invent
  missing user requirements.
- **Goal coverage** maps each extracted requirement to its strongest matching
  plan step and reports uncovered requirements with transparent lexical overlap.
- **Instruction conflict detection** flags narrow, explicit opposing directives
  that share subject terms; it deliberately avoids guessing implicit conflicts.
- **Plan ambiguity detection** reports missing descriptions, vague wording,
  unresolved short references, unclear actions and malformed dependency lists.
- **Plan coherence** checks unique step IDs, dependency references, duplicate
  dependencies, self-dependencies and cycles, and returns a deterministic
  topological order only for coherent graphs.
- **Reasoning confidence band** combines coverage, coherence, ambiguity,
  instruction conflicts and evidence presence into an explainable low/moderate/
  high diagnostic band. It explicitly marks its score as **not a calibrated
  probability** and exposes reasons requiring clarification.

These diagnostics are attached as `reasoning_quality` to the companion response
when a task plan has passed the existing runtime validation. They do not alter
capability allow-lists, approvals, task dispatch, or execution receipts. A
complete lexical coverage result is not proof that the task succeeded.



## Expanded reasoning assessment

The companion's validated-plan diagnostics now include a second, explicitly bounded assessment layer:

- **Concept-assisted requirement matching** combines exact lexical overlap with a small, auditable synonym map (for example, build/create/implement). It is not an embedding model and does not claim general semantic understanding.
- **Memory/instruction conflict detection** surfaces narrow lexical polarity conflicts between the current request and selected memory records. Current instructions are never silently overridden by stored memory; the signal requests clarification.
- **Clarification policy** separates missing required facts and direct conflicts (ask the user) from ambiguity or irreversible-action review. It never supplies missing values.
- **Adaptive reasoning budgets** choose bounded reasoning-pass, candidate-step and context-source ceilings from task complexity and uncertainty. These are advisory resource limits, not runtime permissions.
- **Evidence quality assessment** checks typed metadata, HTTPS provenance, content completeness and domain diversity. Its score is heuristic and never guarantees that a source is true.
- **Goal satisfaction evaluation** is available as a pure receipt evaluator: each expected step must have exactly one completed, verified receipt, with no missing, duplicate or unexpected receipts. It does not create receipts or authorize execution.

The companion response attaches concept matching, memory conflicts, clarification, adaptive budgets and source-quality diagnostics to validated plans. Receipt-based goal satisfaction remains a callable policy boundary for the runtime integration that owns durable execution receipts. Every result remains advisory and explicitly non-authorizing.


## Evidence-grounded reasoning extensions

The optional `reasoning_evolution` policy module adds six bounded capabilities:

- **Embedding-backed requirement matching:** callers may supply requirement and plan-step vectors from an approved embedding provider. The evaluator performs bounded cosine matching and reports dimension/metadata failures. It does not generate vectors or invoke a provider; lexical/concept matching remains the fallback when no embedding adapter is configured.
- **Provenance-aware memory conflict review:** detected conflicts are ordered using explicit source class and recency metadata. This priority is only a review queue; stored memory never becomes authoritative over a current instruction.
- **Multi-turn clarification state:** a small bounded state projection preserves the last ten question/answer turns and unresolved fields, allowing a later turn to resolve selected fields without losing outstanding questions. Persistence and account isolation remain caller responsibilities.
- **Safe plan refinement:** a proposed revision is rejected if it mutates/removes completed steps, contains duplicate identities, invalid dependencies or cycles. The result describes added/removed step IDs and never dispatches the revised plan.
- **Evidence-linked claim review:** answer claims must reference known, explicitly verified evidence records with non-empty snippets. Unsupported claims are listed separately. A valid link is not proof of truth.
- **End-to-end mission assessment:** a success claim requires both exact verified receipts for every expected step and evidence links for every supplied answer claim. The evaluator does not authorize execution.

The companion's reasoning diagnostics now include provenance/recency ordering for memory conflicts. Embedding generation, clarification persistence, plan revision application and durable receipt retrieval are integration seams owned by their respective provider/runtime layers. These policies are pure, bounded and non-authorizing.


## Advanced reasoning platform adapters (next intelligence batch)

The new `reasoning_platform` module closes six explicit intelligence seams:

1. **Embedding adapter:** accepts vectors from an approved caller-provided adapter, validates shape/dimensions/finiteness, checks an estimated cost ceiling before invocation, and falls back to lexical matching on failure. The synchronous adapter must enforce the supplied timeout itself; no credentials or provider are invented.
2. **Clarification repository contract:** persists bounded multi-turn clarification state through an account-scoped repository interface. The caller supplies a storage implementation; account and session identifiers are mandatory and history is capped at ten turns.
3. **Plan revision history:** validates proposed revisions, freezes completed step definitions, checks dependency integrity, and records a bounded revision history. It never dispatches a plan.
4. **Evidence ledger:** creates SHA-256 fingerprints for HTTPS source snippets and links claims only to known, explicitly verified source IDs. Hashes establish content identity, not truth.
5. **Contradiction review:** surfaces opposing stances only when the caller supplies the same canonical topic. Domain diversity is reported but source independence is not assumed.
6. **Unified mission reasoning:** combines goal coverage, plan coherence, evidence-linked claims, memory conflict flags, and exact verified receipt evaluation. It never authorizes execution.

All six are advisory intelligence contracts. Provider credentials, durable repository deployment, executor authorization, and receipt acquisition remain outside Part 1.


## Durable reasoning artifacts and stricter evidence review

The intelligence core now has an optional SQLite persistence adapter in
`backend/reasoning_store.py`. It shares the existing companion database by
default (or accepts an injected path) and keeps every query/write explicitly
partitioned by account:

- Clarification sessions persist bounded question/answer turns and unresolved
  fields under an account/session composite key. The
  `SQLiteClarificationRepository` adapter implements the reasoning-platform
  repository contract. It does not silently enable memory consent.
- Mission plan revisions are append-only, unique by account/mission/revision,
  and retain a bounded latest history. A duplicate revision cannot overwrite
  the earlier snapshot.
- Evidence records are append-only by source ID and content fingerprint. If
  the same source ID later refers to changed content, both versions remain
  distinguishable; records from another account or mission are not returned.
- JSON artifacts reject non-finite values and enforce serialized byte budgets.
  Evidence URLs must be HTTPS and reject credentials, local hosts, unexpected
  ports and non-public IP literals.

The reasoning evaluator also received stricter correctness rules:

- A claim is supported only when every unique cited source ID exists and is
  explicitly verified. A valid citation cannot mask a missing or unverified
  second citation.
- Reusing one source ID with conflicting content invalidates that ID for the
  current ledger instead of silently overwriting provenance.
- Opposing positions from the same source are reported as a source self-conflict,
  not falsely described as independent-source contradiction. Cross-source
  contradictions require distinct source IDs; source independence is still
  not proven.
- Unified mission evaluation requires the expected receipt IDs to match the
  exact plan step-ID set, in addition to requiring one verified receipt per step.
  Malformed memory-conflict collections and source contradictions block a
  verified status.

Clarification sessions remain an explicit repository API because the current
chat route does not yet provide a stable conversation-session identifier.
Plan revisions and research evidence are now persisted automatically after a
validated task is created, using the authenticated account ID and runtime task
ID. Plan snapshots omit action arguments. Research evidence is stored as
untrusted and unverified unless an upstream verifier explicitly marks a source
verified. Persistence failures are reported as diagnostics and never undo an
already-created task. These records do not authorize execution or prove truth.


## Provider-backed hybrid memory and evidence grounding

The companion now uses `backend/reasoning_runtime.py` for bounded memory retrieval.
The feature is opt-in and requires a dedicated `VOSI_EMBEDDING_API_KEY`,
`VOSI_EMBEDDING_BASE_URL`, and `VOSI_EMBEDDING_MODEL`; chat credentials are
not silently reused for embeddings. When configured, one bounded embeddings
request compares the current query with at most 50 account-owned memory records.
Cosine similarity is blended with lexical overlap, then gently adjusted for
record freshness. Duplicate content is collapsed, future-dated records are
excluded, and malformed vectors/timeouts fall back to lexical retrieval.
The existing explicit "remember/what do you know about me" recall path bypasses
relevance pruning while remaining gated by account memory consent.

The retrieval helper returns only records passed to it; callers must obtain
those records from the authenticated account partition. It does not build a
global index, cache cross-account vectors, or persist embeddings. No embedding
network call occurs unless the separate settings are supplied.

The same module exposes `assess_answer_grounding`, which checks claim citations
against explicitly verified and non-stale source IDs and returns a conservative
low/moderate/high review band. The band is a heuristic diagnostic, not a
calibrated probability or truth guarantee. All outputs remain non-authorizing.


## Integrated plan matching and durable mission history

Validated plans now receive an optional embedding-backed requirement match in
addition to the existing curated-concept matcher. It is enabled only when the
separate embedding endpoint credentials/model are configured AND both
VOSI_EMBEDDING_COST_PER_1K_TOKENS_USD and
VOSI_EMBEDDING_MAX_REQUEST_COST_USD are explicitly set. The estimated request
uses the UTF-8 byte count as a deliberately conservative token-cost proxy. If pricing is missing, invalid,
or above the ceiling, the provider is not called and the diagnostic reports a
local fallback. Embedding similarity remains a review signal, never proof that
a plan fulfills a requirement.

After the runtime creates a task, the companion stores a bounded plan revision
and up to 20 research evidence records in the same SQLite database used for
companion memory by default. Every read/write is partitioned by authenticated
account ID and runtime task ID. Stored plan snapshots intentionally omit action
arguments. Evidence is always persisted as unverified by this path because no trusted
source-verification adapter is connected; a URL, snippet, or provider-supplied
flag alone is not verification.
Persistence failures do not undo or misrepresent a task already created by the
runtime. The response exposes only counts/status, not stored source text.

The authenticated companion chat route now passes an explicit account-shared
session identifier to the reasoning core. This matches the current product's
shared chat history across paired devices; it is not an unscoped global session.
Clarification state is read and written only when the account has explicitly
enabled the existing memory-consent setting. The store retains at most ten
bounded question/answer turns and unresolved review fields under an
account/session composite key. The API returns persistence status and counts,
not stored clarification text. The older /ask route remains compatible and
does not implicitly opt into persistent clarification state. Runtime execution
receipts remain owned by the execution subsystem and are not synthesized here.


## Consent-gated clarification continuity

The companion chat route passes the explicit account-shared session identifier
companion-shared-chat-v1 to the reasoning core. This matches the current
product's shared chat history across paired devices. Clarification state is
loaded and saved only when the account has explicitly enabled the existing
memory-consent setting. The session store is keyed by authenticated account ID
and session ID, retains at most ten bounded question/answer turns, and keeps
unresolved review fields until a validated reassessment clears them. The API
returns persistence status and counts, not stored clarification text.

If consent is disabled, clarification history is neither loaded nor saved.
This integration does not alter the current UI, add a new consent toggle, or
grant execution authority. The older /ask route remains compatible and does
not opt into persistent clarification state.


## Research citation and evidence handoff

Public research synthesis now retains a bounded excerpt with each source ID.
The context sanitizer accepts the research synthesizer's structured
claim/description objects, preserves their cited source IDs in the model
context, and normalizes source IDs/snippets into the evidence schema. This
allows plan-scoped provenance persistence to receive the actual source
identifiers and bounded excerpts instead of silently discarding research
records because their field names differed. The excerpts remain untrusted
reference data, and persisted records are always marked unverified. Citation
presence is not source verification or proof of claim truth.


## Evidence-based mission learning

The runtime now has a separate, account-scoped mission-learning ledger. A paired
device can request that a completed task be evaluated for learning; the server
loads the task itself and verifies the append-only event hash chain. Client
claims are not accepted as evidence.

- **Outcome classification:** a mission is a verified success only when its
  durable task state is completed, its full audit chain is valid, and every
  unique planned step has a successful execution receipt plus an explicit
  outcome-verification record. Failed/rejected work is recorded as failure;
  incomplete, cancelled, malformed or unverifiable work is marked unverified.
- **Verified-only strategy extraction:** reusable strategy candidates are
  derived only from verified successes. They contain capability/platform
  sequences and hashed intent fingerprints, never raw prompts, arguments,
  screen data, receipt bodies or user memory. They are advisory templates and
  cannot dispatch or authorize actions.
- **Failure feedback:** failures update the matching strategy's evidence counts.
  Repeated failures can suppress a strategy; ambiguous outcomes never count as
  successes or failures.
- **Confidence and eligibility:** a conservative Beta(1,1) posterior is exposed
  as a confidence estimate, with explicit sample counts. A strategy is usable
  only after at least two verified successes and a posterior of at least 0.60.
  It is suppressed after at least two failures when failures outnumber successes.
  These are heuristic evidence thresholds, not calibrated probabilities.
- **Retention and isolation:** outcomes and strategies are stored per account,
  pruned to bounded age/count limits, and never touch explicit personal-memory
  records. Idempotent mission IDs prevent duplicate learning from repeated API
  calls.
- **Auditability:** the strategy listing includes evidence counts, state,
  timestamps, and bounded outcome history. The API requires an account-linked
  paired device and checks task ownership before recording or reading learning.

Learning is never automatic execution. Strategy candidates do not bypass
planning validation, device capability grants, approvals, live permissions,
or verified execution receipts.


Mission learning additionally cross-checks each current receipt's canonical SHA-256
against the per-step digest committed in the runtime's `task_completed` audit
event. A valid hash chain by itself is not enough: the receipt set, step IDs,
execution-success flags and outcome-verification flags must match the completion
event exactly. Failed missions affect strategy feedback only when a matching
audited failed-step event exists. This prevents later receipt mutation or a
client-only completion claim from training a strategy.

### Mission strategy feedback and safe recommendations

Users can explicitly accept, reject or clear feedback for an account-owned learned
strategy. Feedback is append-only, account-scoped and capped at 200 retained decisions per account; it is separate from verified
mission evidence and cannot increase confidence or authorize execution. A rejected
strategy is excluded from suggestions. Recommendations require an exact intent
fingerprint, at least two verified successes, explicit user acceptance, and a
complete capability/platform match against the currently authenticated paired
device. The recommendation response contains only capability/platform descriptors,
never prior arguments or receipts. Every suggestion requires a fresh plan and
the ordinary permission/approval path; no learned strategy is replayed.

## Mission-learning evolution policies

The optional `mission_learning_evolution` policy module adds six conservative,
pure functions around learned strategies. It does not add model calls, storage,
execution authority, or UI changes:

1. **Context adaptation checks** preserve the verified sequence and require an
   exact intent fingerprint, explicit user acceptance, matching platform,
   registered capabilities and (when present) matching app family. The output
   is a compatibility assessment, not a rewritten or executable plan.
2. **Verified strategy composition** joins accepted, evidence-usable sub-strategies
   in caller-declared order, creates a simple dependency chain, and rejects
   cross-platform, malformed, duplicate or oversized compositions. The result
   still requires fresh plan validation and user approval.
3. **Conservative maturity evaluation** combines minimum sample thresholds,
   freshness, failure suppression and a Wilson lower confidence bound. It
   explicitly labels its estimates as non-calibrated and prevents tiny samples
   from being promoted as mature.
4. **Negative-transfer detection** compares sufficiently sampled, distinct
   contexts and flags a material success-rate drop only for the target context.
   It never globally disables a strategy or assumes app/device cohorts are
   interchangeable.
5. **Reason-coded explainability** reports compact machine-readable reasons for
   recommending or withholding a strategy, including rejection and negative
   transfer. It excludes raw goals, prompts, arguments and receipts.
6. **Bounded health diagnostics** returns aggregate status and verified outcome
   counts for at most 100 strategy records, without exposing stored descriptors.

All recommendations remain advisory. Composition and context checks cannot
bypass a fresh planner, live capability checks, normal approval, or verified
runtime receipts. These policies do not automatically adapt, replay, dispatch,
or authorize a learned strategy.
