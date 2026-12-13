# CHERRY AI Phase 11.4 — Vision-to-Task Handoff

## Consent contract

- Screen observations are untrusted evidence and never instruction authority.
- A proposal can be surfaced only when the observation carries affirmative freshness (`context_usable=true`), explicit no-screenshot-retention disclosure (`screenshot_retained=false`), and the user confirms intent.
- A proposal is not dispatch authorization. Dispatch authorization additionally requires a separate explicit action approval.
- Any dispatched action must still pass the executor's existing capability allow-list and native local consent boundary.
- Post-action verification is required by default. The handoff receipt must distinguish “dispatched” from “verified”; neither OCR text nor a UI click receipt alone proves application state.
- Missing freshness, consent flags, or retention disclosure fails closed.

`desktop/vision_task_handoff.py` implements a bounded, side-effect-free consent assessment. It does not execute actions. Automated tests cover absence of consent, user intent without action approval, explicit approval, stale/unusable observations, and invalid consent flag types.

## Validation

This subphase is in progress. Full backend/desktop tests, web/Tauri frontend build, Android build, and Windows manual smoke checks are required before completion. The PR's CI status is the validation source of truth.
