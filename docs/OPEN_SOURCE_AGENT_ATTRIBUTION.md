# Open-source inspiration and attribution

CHERRY AI studies established open-source agent projects and implements compatible ideas in its own architecture. This document records sources reviewed for agent workflow design; it does not claim that their complete codebases or proprietary assets have been copied.

## Reviewed projects

- **Personal Jarvis** — https://github.com/tbckdev/PersonalJarvis  
  License: Apache-2.0 (current repository). Its documented patterns informed the design goals for bounded specialist teams, persistent agents, reusable skills, scheduled routines, multi-agent work, and action risk checks. Any future source-code reuse must preserve the upstream LICENSE, NOTICE, copyright and modification notices, and comply with trademark restrictions.

- **NOVA** — https://github.com/GoatSecurity/nova-ai  
  License: MIT (repository LICENSE). Its documented patterns informed design goals for local/cloud model choice, MCP extension, visual computer use, skill-based workflows, and approval policies. Any future source-code reuse must retain the MIT copyright and permission notice.

## CHERRY AI integration policy

- Prefer architecture-level learning and independently implemented adapters that fit CHERRY AI's existing Windows, Android, backend, account-isolation, approval, and receipt contracts.
- Reuse source code only after checking the exact file's license and provenance. Keep required license/NOTICE files and add prominent modification notices to modified upstream files.
- Do not copy assets, models, datasets, or dependencies merely because a repository is public; review their individual terms.
- Imported skills are untrusted instructions. They cannot add capabilities, grant permissions, approve actions, or override CHERRY AI's execution policy.
- Preserve CHERRY AI branding, frontend design, package identity, and existing APIs unless explicitly approved otherwise.
