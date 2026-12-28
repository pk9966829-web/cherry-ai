# CHERRY AI Phase 1 — Codebase Stabilization

## Scope
Stabilize the integrated baseline without merging into main or renaming Android application IDs / Tauri identifiers during this phase.

## Baseline and branch reconciliation
- Active stabilization branch: phase1/codebase-stabilization-current.
- Base: fix/gmail-oauth-transactional-email, which contains the current call-management and secure QR device-pairing work.
- The default main branch is materially smaller and is not the stabilization base.
- The security-audit branch is divergent. Critical security fixes were selectively integrated (default CORS allowlist, private screen uploads, native power-action confirmation). Its research/browser inspection/interaction feature additions are deferred as feature work; do not merge the divergent branch wholesale.

## Current audit observations
- Separate web frontend, FastAPI backend, Android project, and Tauri desktop shell.
- 20 baseline Python test files; Phase 1 adds regression coverage.
- A pinned runtime lock and separate pinned test lock were added from a successful Python 3.12 CI dependency resolution. The original requirements file remains the compatibility input; maintain it when updating dependencies. Docker uses the runtime lock.
- Frontend has a package lock and strict TypeScript build script.
- Android Gradle wrapper files are absent; builds use pinned Gradle 8.11.1 in CI and require Gradle installed for local builds.
- Visible branding is CHERRY AI. Legacy application/package identifiers containing VOSI are retained to avoid breaking installed-app identity, deep links, and upgrade compatibility.

## Phase 1 controls
- Isolated stabilization branch and draft PR #66.
- Expanded ignore rules for environment files, credentials, keys, databases, uploads, generated builds, Android local files, and IDE artifacts.
- CI: backend tests, frontend build, Android debug build, Windows Tauri compile, and backend Docker build.
- Default CORS allowlist and removal of public static uploads mount.
- Regression tests for repository hygiene, privacy defaults, visible branding, and power-action confirmation.

## Acceptance criteria
1. All backend tests pass with the pinned test lock.
2. Frontend npm ci and production build pass from lockfile.
3. Android debug build succeeds.
4. Windows Tauri desktop compile succeeds.
5. Backend Docker image build succeeds using runtime lock.
6. No actual secret/token/credential/keystore/database/local env file is tracked (filename-based scan; secret-content scanning still needs a dedicated tool/verification).
7. Git ignore rules are regression-tested.
8. Branch source and divergent feature work are reviewed before merge.
9. All critical failures are fixed or documented with a concrete blocker.
10. Full-history Gitleaks secret scan passes.
11. Final stabilization PR is reviewed before merging into the agreed integration branch.

## Work log
- 2026-11-29: Created initial staging branch from integration/cherry-call-management, then established active branch from fix/gmail-oauth-transactional-email to include QR pairing.
- 2026-11-29: Repository tree inspection: baseline includes 20 Python test files; Android Gradle wrapper absent.
- 2026-11-29: Added CORS allowlist defaults, removed public static /uploads route, and added privacy tests.
- 2026-11-29: Added repository-hygiene and native power-action confirmation regression tests.
- 2026-11-29: Backend CI passed 148 tests; frontend build passed on the latest tested code before the dependency-lock split. Final lock-based CI is pending.
- 2026-11-29: Updated visible README/Tauri/Android project branding to CHERRY AI while retaining legacy identifiers.
- 2026-11-29: Added separate pinned runtime/test dependency locks; Dockerfile uses runtime lock.
- 2026-11-29: CI includes Android, Windows Tauri, and Docker builds; results pending.
- 2026-11-29: Fixed Tauri API/CLI/Rust crate version mismatch; refreshed frontend lock to Tauri API 2.12.5, CLI 2.12.6, Vite 8.4.0. Windows Tauri build and `npm audit --audit-level=high` both passed in the dependency-refresh workflow. Full Phase 1 CI rerun is pending on the refreshed branch.
