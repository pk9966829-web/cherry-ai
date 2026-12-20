---
name: long-running-missions
description: Manage multi-stage goals across sessions with checkpoints, durable progress, resumable steps, and explicit completion evidence.
category: agent-orchestration
keywords: [long-running, mission, persistent, resume, checkpoint, progress, schedule, background, task]
---
# Long-running mission workflow

1. Translate the request into a goal, bounded milestones, dependencies, deadlines if supplied, and observable acceptance criteria.
2. Separate planning, read-only research, reversible local work, and consequential external actions.
3. Persist only the minimum useful progress in the user's account-scoped project or task storage; respect memory consent and retention.
4. After each milestone, record completed work, evidence, blockers, next step, and a stable checkpoint identifier.
5. On resume, reload the latest checkpoint and verify the current external state before continuing; never assume the environment is unchanged.
6. Retry transient failures with a bounded retry count and backoff. Do not repeat non-idempotent actions without checking their prior receipt.
7. Ask for approval immediately before an action that sends, publishes, purchases, deletes, uploads, changes settings, or affects another person.
8. Mark a mission complete only when every required acceptance criterion has current verification evidence. Otherwise report partial completion and blockers.
