# CHERRY AI Phase 2 — Windows Native Executor Acceptance

## Automated CI (2026-12-01)
Latest commit: `6fbb6b36410f6516a90d1f5fd7fa7c418e172ed0`

- [x] Backend test suite (Python 3.12)
- [x] Frontend TypeScript/Vite production build
- [x] Native Windows Tauri compile check
- [x] Phase 1 stabilization workflow: secret scan
- [x] Windows Tauri desktop build
- [x] Backend Docker image build
- [x] Android debug build
- [x] Frontend build (Node 22)

## Supported native desktop capabilities

- Launch allow-listed apps (Calculator, Notepad, File Explorer, Task Manager, Paint, Edge, Chrome, Office apps)
- Open fixed Windows settings shortcuts and approved websites
- Windows volume up/down/mute/unmute
- Lock PC; shutdown/restart only with explicit confirmation
- Set bounded alarms and timers
- Open only fixed known user folders
- Observe foreground app with bounded timeout for supported apps
- Locally approved plain-text typing, allow-listed keyboard shortcuts, left-click and bounded scroll
- Ordered multi-step task execution with task approval, per-action Windows confirmation, capability checks, retry limits, and receipts distinguishing adapter execution from independent outcome verification

## Manual acceptance required on the user's Windows PC

Automated CI cannot exercise real desktop input, Windows focus, or Task Scheduler. Run the following on the actual device before Phase 2 is marked fully user-device-verified:

1. Launch Notepad and verify it opens.
2. Ask CHERRY AI to type harmless text; verify the Windows confirmation shows the exact target and text. Accept and check text; repeat and decline.
3. Change focus to another window before approving input; confirm action is refused.
4. Open each supported known Explorer folder (Downloads/Documents/Desktop) and confirm correct folder.
5. Test one allowed shortcut, then decline a shortcut prompt.
6. Click a harmless visible target in an approved window; confirm click is refused if target window/focus changes.
7. Scroll only while pointer is inside approved foreground window; test refusal when pointer is outside.
8. Test volume up/down/mute and confirm Windows volume actually changes.
9. Test foreground observation and a two-step workflow; confirm step ordering and no skipped earlier-platform step.
10. Verify task receipts say “execution accepted” vs “outcome verified” accurately; confirm failed steps stop the sequence and retries are bounded.
11. If comfortable, test alarm/timer, PC lock, and shutdown/restart confirmation; cancel shutdown/restart using Windows if accidentally scheduled.

## Phase gate

- Automated CI is green.
- Phase 2 implementation is code-complete for the supported allow-list.
- **Do not claim real-device acceptance until the manual list above is run on the user's PC.**
- Phase 3 browser automation remains gated on these Windows checks.
