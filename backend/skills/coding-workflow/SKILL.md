---
name: coding-workflow
description: Implement software changes in small reviewable steps, run relevant tests, and report exact validation results.
category: developer
keywords: [coding, code, debug, python, javascript, rust, android, tauri, tests, build]
---
# Coding workflow

1. Inspect repository instructions, current branch, working tree, and the relevant implementation before editing.
2. Identify the smallest change that solves the request and map its callers, contracts, and tests.
3. Implement actual behavior, validation, error handling, and cleanup. Do not add unsupported capability labels.
4. Add regression tests for normal operation, invalid input, permission boundaries, and failure modes.
5. Run focused tests first, then related suites and builds. Distinguish local test results from CI results.
6. Review the diff for secrets, arbitrary shell execution, account isolation, platform assumptions, and unrelated edits.
7. Do not merge, deploy, publish, or perform destructive changes without explicit approval.
