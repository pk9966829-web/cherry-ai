# CHERRY AI Phase 7.2 — Multi-Step Task Decomposition

## Purpose
Convert the validated Phase 7.1 actionable goal proposal into a bounded,
dependency-aware sequence of explicit atomic steps and validate it before the
existing runtime planner can queue anything.

## Contract
- Only actionable plans are accepted.
- A decomposition has 1–10 steps with exact field shapes.
- Each step includes a bounded title/capability/platform, object arguments,
  a concise expected outcome, and explicit predecessor IDs.
- Dependencies must be unique and refer to earlier steps. This establishes a
  stable topological sequence and rejects cycles, self-dependencies, and
  forward/unknown references.
- Independent steps may have an empty dependency list.
- Unsupported fields and excessive step/dependency counts are rejected.

## Planner integration
- The natural-language planner now requests both the Phase 7.1 action proposal
  and its Phase 7.2 decomposition.
- The decomposition must match the validated Phase 7.1 goal, step count, IDs,
  titles, capabilities, platforms, and arguments exactly. It cannot silently
  change an action after the initial plan has been validated.
- Missing, malformed, extra-field, or non-actionable decompositions are rejected
  before task creation.
- Validated actions are handed to the existing runtime in their declared order.
  The runtime still independently checks capability allowlists, argument
  contracts, paired-device status, account scope, and approvals.

## Deliberate boundary for Phase 7.3
The current runtime task schema receives the ordered action list; it does not
yet persist the dependency graph or gate each later step on a verified receipt
from its predecessors. Phase 7.2 validates and preserves the graph in the
planner result, while durable dependency-aware scheduling and receipt-gated
execution belong to Phase 7.3. Do not describe this phase as autonomous
multi-step execution being complete.

## Safety
This layer does not grant capabilities, bypass approval controls, or treat
model-generated expected outcomes as evidence that an action succeeded.

## Tests
Run from backend:
`py -3.12 -m pytest tests/test_phase7_2_task_decomposition.py tests/test_phase7_1_planner_integration.py -q`
