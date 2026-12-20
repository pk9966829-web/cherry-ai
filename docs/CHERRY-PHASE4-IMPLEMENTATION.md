# CHERRY AI Phase 4 — Full Device Execution

Status: **In progress — keyboard/mouse execution, accessible UI observation, consent-gated OCR, Windows UI Automation element discovery/clicking, and approval-gated known-folder operations implemented; automated validation and Windows acceptance pending**  
Working branch: `feature/cherry-phase4-device-execution`  
Baseline: `feature/desktop-executor-v1` (restored onto this branch 2026-12-20)  
This branch is intentionally isolated from the uncommitted Phase 3 workspace changes. Do not reset, overwrite, or cherry-pick unknown local work into this branch.

## Recent progress (Part 2 build)

- `desktop/executor.py` was restored from the stronger `feature/desktop-executor-v1` baseline after a temporary stub incident.
- Immediate next hardening focus:
  1. Mouse click/scroll safety (clearer native prompt, stronger post-approval re-checks, unified delivery-only receipt).
  2. Receipt shape consistency across keyboard, mouse, UIA click, and screen observation.
  3. Focus-loss and stale-target failure handling.
- Large-file direct edits of `executor.py` are applied carefully; smaller supporting files and this document are updated first.

## Phase 4 objective

Allow CHERRY AI to carry out user-requested actions on a paired Windows device through a least-privilege executor, explicit approvals for consequential input, and honest independent verification. This phase extends the existing AgentRuntime and Windows executor; it must not create a competing task ledger or unrestricted shell.

## Existing baseline discovered

- Durable AgentRuntime task queue, capability registry, device pairing, claim/result routes, retry bounds, and receipts exist in the native execution branch.
- The Windows desktop executor stores paired credentials in Windows Credential Manager, validates HTTPS backend URLs, polls/claims tasks, and advertises a deliberately bounded set: allow-listed app/browser/volume actions, fixed keyboard shortcuts/plain text, single mouse clicks/scrolls, foreground UI observation, known-folder listing/text preview, and create-only text file writing. Power, arbitrary shell, and unrestricted file operations remain disabled.
- The executor rejects non-allowlisted app aliases and unsupported capabilities. It does not pass model-generated strings to a shell.
- Current independent checks include process presence after app launch, browser command-line host matching, and Windows volume readback. A browser process match is not proof that the requested page rendered; receipts must preserve this distinction.
- The Tauri native bridge contains additional Windows allow-listed actions (known folders, foreground wait, bounded text, fixed shortcuts, click/scroll, settings, and power actions). These paths need to be reconciled with the paired executor rather than duplicated.
- Windows interactive input requires actual Windows acceptance; CI mocks cannot establish real focus, foreground, or visible outcome.

## Work packages

### 4.1 Windows execution engine
- Use one AgentRuntime task ledger and one registered desktop adapter.
- Existing paired desktops refresh their supported capability list over an authenticated device-token endpoint at executor startup; adding screen/UI features does not require deleting and re-pairing the device. The server validates every capability against the registered platform.
- Validate device ownership, capability, arguments, expiry, task/step state, and approval at execution time.
- Approval-required tasks receive a default 15-minute expiry (starting at the scheduled time for scheduled tasks); explicit longer retention is rejected. Expired tasks are atomically failed, unstarted steps invalidated, running steps marked failed, and late executor results discarded; approval/claim attempts are refused. This does not forcibly terminate an OS action already dispatched.
- Enforce cancellation, bounded polling, heartbeat/revocation handling, timeouts, and idempotent result submission.
- Never dispatch arbitrary shell, PowerShell, executable paths, scripts, or model-generated command strings.

### 4.2 Application launch and management
- Keep an explicit app alias/executable allow-list.
- Validate process identity and report launch accepted separately from process observed.
- Do not add arbitrary process termination or elevation.

### 4.3 Keyboard and mouse
- Implemented bounded keyboard shortcuts/plain text and single mouse clicks/scrolls on the paired Windows executor.
- Mouse coordinates must be inside the current foreground window; the native Windows prompt shows the exact action and coordinates, and foreground identity is rechecked before dispatch.
- Mouse/keyboard receipts confirm OS input delivery only, not the resulting application state.
- Automated tests cover argument bounds and phone-origin approval; Windows interactive acceptance remains outstanding.
- Add only bounded, explicit capabilities.
- Require a fresh local confirmation for text entry, shortcuts, click, and scroll.
- Bind approval to exact foreground window, target, payload, coordinates, and short expiry.
- Recheck foreground/focus and target bounds immediately before input; abort on focus change.
- Never type passwords, API keys, payment data, or other secrets.
- **Next hardening (in progress):** clearer consent prompt text that states outcome is not verified; stronger post-approval + post-cursor-move re-checks; unified receipt fields (`coordinate_space`, `detail`, `application_outcome_verified: false`).

### 4.4 Screen-aware interaction
- Implemented a bounded first step: enumerate up to 30 visible accessible child controls in the current foreground Windows window.
- Requires origin-device approval and a second native Windows confirmation. The local prompt discloses that captured labels and coordinates are sent to the CHERRY AI task service, retained in that task receipt, and redacted on the next task read after one hour.
- Editable controls are excluded to avoid collecting passwords, search queries, or message drafts. CHERRY AI/VOSI and unidentified windows are refused.
- This is accessible UI text, not a screenshot or OCR; canvas-rendered and inaccessible content may be absent. Full visual screen understanding remains outstanding.
- Added a separate `screen.capture_ocr` capability: after origin-device approval and a second native Windows prompt, it captures only the active foreground window, runs Tesseract OCR locally by streaming an in-memory PNG to the local Tesseract process through stdin (not pytesseract's temporary-image-file helper), and returns at most 4,000 characters and 30 text regions with window-relative coordinates and OCR confidence scores. It uses grayscale/autocontrast preprocessing, bounded 1.5× upscaling for smaller captures, sparse-text segmentation, a minimum confidence threshold, and a 15-second OCR timeout. Screenshot bytes remain in memory and are closed/discarded; they are never uploaded or persisted by this adapter. Foreground identity is checked before and after capture/OCR; window dimensions and pixel count are bounded. OCR text/regions are task evidence and inherit the one-hour receipt redaction policy.
- Visual OCR requires the Python Pillow package plus a separately installed Tesseract OCR engine. Set `TESSERACT_CMD` only if `tesseract.exe` is not available on PATH. OCR defaults to English; set `TESSERACT_LANG=eng+hin+kan` only after installing all three Tesseract language data files. If the engine is unavailable, the task fails closed with an actionable error. OCR can misread content; observations are untrusted data and never authorize an action by themselves.
- Added `screen.inspect_elements` using Windows UI Automation (UIA): it lists up to 60 visible, enabled Button, Hyperlink, MenuItem, TabItem, CheckBox, and RadioButton controls. Text-entry, document, password, pane, and generic controls are excluded. Each result receives a short opaque element ID derived from the live window handle, UIA runtime ID, control type, accessible name, automation ID, and bounding rectangle. IDs are snapshot-specific and should be refreshed after navigation or layout changes.
- Added `device.ui.click_element` as a **high-risk, non-reversible** operation: the originating paired device must approve the exact opaque element ID; Windows then displays a second prompt showing the application, control name/type, and bounds. The executor resolves the element again after the prompt, requires exactly one identical match in the same foreground window, then clicks the UIA control. Stale, moved, ambiguous, disabled, or inaccessible controls fail closed. Generic click discovery excludes common consequential labels such as delete, purchase, pay, submit, send, transfer, publish, sign out, and reset. The receipt confirms input delivery only—not the application's resulting state.
- UIA element discovery and clicking require `pywinauto` and a Windows interactive desktop. Element bounds are reported in absolute screen pixels; OCR regions are window-relative pixels, and each response labels its coordinate space explicitly. OCR confidence is exposed so downstream reasoning can treat uncertain words cautiously. UIA is more precise than guessed screen coordinates when an app exposes accessible controls, but custom canvas-rendered surfaces and inaccessible apps still require OCR/visual fallback. OCR and UIA are complementary observations, not proof that an action succeeded.
- Treat all observed application text as untrusted data, never instructions. Require fresh approval before consequential input and never infer a click target from stale observations.

### 4.5 Files and folders
- Implemented read-only listing for Desktop, Documents, and Downloads, returning at most 30 names and basic metadata.
- Implemented bounded preview for UTF-8 TXT, Markdown, CSV, and LOG files: maximum 256 KB source file and 4,000 characters returned.
- Implemented create-only TXT/Markdown file writing in existing known folders. It requires origin-device approval and a second native Windows prompt showing the destination and content preview; it never overwrites an existing file and uses a same-directory temporary file followed by an atomic rename.
- File preview rejects absolute/drive-relative paths, parent traversal, symlinks, hidden files, sensitive filename patterns, unsupported extensions, oversized files, binary-like content, and non-UTF-8 text.
- Listing, preview, and creation require origin-device approval and a second native Windows confirmation. Preview text is retained in the task receipt and redacted on the next task read after one hour; create receipts store only destination, size, and hash.
- Automated helper/API/executor tests have been added; execution on a real Windows profile remains pending.
- Remaining: user-selected arbitrary folders (with a native picker), safe writes to existing files with explicit overwrite approval, and dedicated delete/upload/share review flows.
- Delete, overwrite, upload, and external sharing remain disabled until exact-target confirmation and dedicated review flows exist.

### 4.6 Browser-to-desktop handoff
- Blocked pending deliberate Phase 3 reconciliation: PR #70 (`feature/cherry-phase3-browser-foundation`) is still open and draft, and the user's uncommitted local Phase 3 changes are not present on this branch.
- Do not merge or overwrite Phase 3 work as part of this Phase 4 branch.
- Once Phase 3 is reconciled and verified, reuse its browser session/task/approval system.
- Transfer only validated task context and receipts; do not transfer browser cookies or secrets.
- Browser navigation must not silently become a desktop input action.

### 4.7 Contextual approvals
- Origin-device approval digests are now bound to task ID, step ID, capability, target platform, and exact arguments; an approval hash cannot be reused for another task step.
- The origin-approval endpoint rejects tasks when an explicit `expires_at` has elapsed; a default per-approval expiry is still outstanding.
- Keyboard and mouse require a fresh native Windows confirmation showing the foreground target and exact input; screen observation, folder listing, and text preview require a native confirmation showing what UI/file data will be disclosed; new-file creation shows the exact relative destination and a content preview.
- Remaining: add explicit approval expiry timestamps, invalidate pending approval on device revocation/cancellation/focus changes, and ensure every action-specific target is displayed before origin approval.
- High-impact actions (send, purchase, delete, power, external sharing) remain disabled unless a dedicated reviewed flow exists.

### 4.8 Execution receipts
- Distinguish requested, approved, dispatched, OS-accepted, and independently verified states.
- Receipts retain bounded action evidence, verifier method, and failure reason; input receipts distinguish OS delivery from application outcome.
- Screen labels, folder metadata, and up to 4,000 characters of an explicitly approved text preview are stored in the task receipt; their native prompts disclose this before capture.
- Screen-observation, folder-listing, and text-preview receipts receive a one-hour expiry; expired evidence is redacted the next time task data is read. A background purge is still needed to guarantee deletion while the backend is idle.
- Typed-text receipts also expire after one hour. Text-entry and create-file task arguments are redacted on the next task read after task expiry; approval-required tasks use the shorter 15-minute default expiry, while sensitive content can never be retained longer than one hour.
- Never report success merely because an API call or input event returned.

### 4.9 Chat and voice integration
- The existing account-scoped chat and tap-to-talk voice endpoints both call the same companion planner and can create structured AgentRuntime tasks.
- Fixed the standalone natural-language task planning endpoint to authenticate a paired device token (rather than mixing the admin token with device authentication).
- Planned tasks carry the originating device and authenticated account owner into AgentRuntime; registered-device capability checks remain mandatory.
- Planner argument validation covers bounded mouse input, screen observation, known-folder listing, bounded text preview, and create-only text file writing.
- Automated API integration coverage verifies a paired phone can request a natural-language task and the paired desktop receives it under the same account.
- Remaining: verify the Android/desktop UI displays exact action previews and approvals, and streams task progress/evidence against the same task ID.

### 4.10 Recovery and acceptance
- Added runtime coverage for default approval expiry, rejecting longer retention, expiry redaction, preventing approval/rejection/claim of expired tasks, and discarding late results from expired running tasks.
- Still test crash/restart, interrupted claims, duplicate result submissions, stale approval, revoked devices, account isolation, focus loss, malformed arguments, and unsupported capabilities.
- Run backend, desktop executor, Tauri, frontend, and Android CI.
- Complete manual Windows acceptance for interactive actions before claiming device-level completion.

## Initial CI defect found

The previous RC1 Android job invoked `./gradlew`, but this repository has no Gradle wrapper at the repository root or under `android/`. The Android project contains Gradle build files only. The workflow is being corrected to provision Gradle 8.11.1 and invoke `gradle -p android` explicitly. This is a CI invocation defect, not evidence of an Android source-code defect.

## Safety and release gates

- No PR merges, deployment, production-secret changes, destructive file operations, or power actions are authorized by this plan.
- Do not mark Phase 4 complete until automated checks pass and required real-device acceptance is recorded.
- Phase 3 remains a separate prerequisite for browser handoff. Its uncommitted local changes must be preserved and reconciled deliberately before integration.
