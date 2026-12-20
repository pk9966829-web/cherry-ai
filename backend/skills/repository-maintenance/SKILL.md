---
name: repository-maintenance
description: Safely inspect, implement, test, review, and report changes in a software repository using available repository tools.
category: developer
keywords: [github, repository, repo, branch, commit, pull request, pr, code, implement, bug, tests, ci, review, merge]
---
# Repository maintenance

1. Inspect the current branch, working tree, relevant files, and project instructions before editing.
2. Understand existing architecture and tests. Prefer small, focused changes over wholesale replacement.
3. Check upstream licences and attribution before adapting third-party code. Never copy secrets, credentials, or private data.
4. Implement the real behavior, not just a capability declaration. Add regression tests for success, failure, permission boundaries, and platform-specific behavior.
5. Run the narrow relevant tests first, then the broad suite and build checks.
6. Review the complete diff for unrelated changes, unsafe execution, missing cleanup, and documentation drift.
7. Report exact commits, test counts, CI state, and limitations. Do not claim local tests ran if only CI ran.
8. Never merge, publish, deploy, delete, or perform a destructive operation without the user's explicit authorization.
