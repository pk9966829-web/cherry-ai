# CHERRY AI Phase 7.1 — Task Planner & Goal Understanding

Phase 7.1 integrates a strict intent contract with the existing natural-language planner entry point (`backend/planner.py`).

## Intent handling
- `actionable`: a bounded list of 1–10 ordered proposal steps.
- `informational`: explicit no-task outcome.
- `clarification_required`: no task is created; returns a focused question.

The planner prompt instructs the model not to guess material missing details. Goal text is bounded to 1,200 characters, each step has exact required fields, step IDs are unique, and title/ID/capability/platform/clarification fields are length bounded. Optional scheduling accepts ISO-8601 only when timezone-aware.

## Runtime integration
Actionable intent is normalized and handed to the existing `_safe_task_plan` boundary. This continues to enforce the runtime capability allowlist, argument contracts, implemented executor availability, paired device capability and platform match, user/device scoping, and task creation path. The planner does not itself dispatch steps or bypass approvals. Informational and clarification outcomes do not create runtime tasks.

## Validation
- `backend/tests/test_phase7_1_goal_planner_contract.py` — contract shape, bounds, duplicate IDs, intent checks.
- `backend/tests/test_phase7_1_planner_integration.py` — actionable, informational, clarification, unsupported intent, user/device scope, and timezone schedule paths.

Run focused tests from the backend directory:
`py -3.12 -m pytest tests/test_phase7_1_goal_planner_contract.py tests/test_phase7_1_planner_integration.py -q`
