# CHERRY AI Phase 14.14 — Release and Acceptance Checklist

This checklist separates automated repository evidence from operations and physical-device acceptance. Checkboxes are intentionally unmarked until a release candidate is tested and evidence is recorded.

## Release candidate identity

- Candidate branch / tag:
- Exact commit SHA:
- Phase 13 prerequisite PR merged and base branch current:
- Phase 14 PR review status:
- Build artifact links:
- Validation run URLs:

## Automated gates

- [ ] Full backend + desktop Python tests pass on exact candidate SHA.
- [ ] Python application compile check passes.
- [ ] Web frontend type-check/build passes.
- [ ] Tauri desktop build passes, where runner and dependencies support it.
- [ ] Android debug APK build passes.
- [ ] Android unit tests pass (run the Gradle unit-test task, not only APK assembly).
- [ ] Phase 14 ecosystem contract tests pass, including 14.2–14.13 integration regressions.
- [ ] Security/receipt/account-isolation tests pass.
- [ ] No failed, skipped, or cancelled required validation jobs remain unexplained.
- [ ] PR review, diff review, and dependency/license review are complete.

## End-to-end account and device acceptance

- [ ] Create/login account; establish independent desktop and Android sessions.
- [ ] Pair Android and Windows devices; verify approval link expiry and denial behavior.
- [ ] Revoke a paired device; verify revoked device cannot claim work.
- [ ] Submit a multi-step goal; inspect decomposed plan, dependencies, and runtime approval state.
- [ ] Approve a consequential step on the owning account; verify another account cannot approve or claim it.
- [ ] Execute a low-risk action on the target physical device; confirm task/step claim exclusivity.
- [ ] Submit a signed receipt; verify exact task/device/account/arguments scope and replay rejection.
- [ ] For verification-required actions, capture fresh independent evidence; ensure execution acceptance alone is not shown as verified completion.
- [ ] Inspect task trust summary, approval history, and audit-chain integrity.
- [ ] Exercise cancel, stale-claim recovery, uncertain outcome, and safe retry boundaries.
- [ ] Verify memory retention/correction/clear controls and account isolation.
- [ ] Verify connector OAuth grant scopes, disconnect/revoke, and approval for consequential writes.
- [ ] Verify voice interaction shares authenticated account context and cannot bypass approval.

## Production / manual operations

- [ ] Production DNS and HTTPS certificates are live and checked from an external network.
- [ ] Production secrets are configured through the approved secret manager; no secrets in repository, artifacts, logs, or manifest.
- [ ] SMTP approval email delivery tested with a real mailbox, expiry and denial links exercised.
- [ ] Backup completed and restoration drill passed against a clean environment.
- [ ] Physical Windows testing completed on supported OS/device with native executor approvals and UIA/OCR verification.
- [ ] Physical Android testing completed on supported handset/OS with runtime permissions, voice, task handoff, receipts, and revocation.
- [ ] Network-loss and provider outage behavior verified on devices; no false-success reporting.
- [ ] Accessibility, privacy notice, telemetry minimization, and user-facing error/recovery wording reviewed.

## Sign-off

- Engineering reviewer:
- Security reviewer:
- Operations reviewer:
- Physical Windows test owner:
- Physical Android test owner:
- Date:
- Residual risks accepted / release decision:

**Rule:** automated CI green is necessary but not sufficient for production release. Mark environment-dependent rows only after attaching direct evidence (run URL, restoration log, delivery evidence, or device test record).
