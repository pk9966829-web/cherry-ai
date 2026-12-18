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

## Runtime and safety boundary

- The companion brain ranks providers before its existing response/failover loop.
- The natural-language planner ranks providers and tries each configured provider
  until one returns a valid JSON object or the list is exhausted.
- Existing plan schemas, decomposition validation, capability allow-lists,
  paired-device checks, approvals and execution receipts remain authoritative.
- Invalid model output is never converted into an executable task.
- No provider key, prompt content or user memory is logged by this module.

## Cross-part integration contract

- Part 1 owns request profiling, reasoning policy, model routing and memory/plan
  intelligence.
- Part 2 owns observation and device action execution.
- Part 3 owns mission decomposition across specialist workers and orchestration.
- Part 4 owns provider credentials, deployment configuration, quotas, identity,
  authorization and operational telemetry.

Other parts should call the public policy functions rather than create competing
model routers. Any future routing metadata must be documented and tested here.
