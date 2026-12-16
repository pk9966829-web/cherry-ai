# CHERRY AI portable Agent Skills

CHERRY AI supports the open `SKILL.md` folder convention used by Jarvis and PersonalJarvis.

## Install a skill

Create a folder containing a `SKILL.md` under either:

- `backend/skills/<skill-name>/SKILL.md` for repository-bundled skills.
- The directory named by `CHERRY_AI_SKILLS_DIR` for user-managed skills.

Example:

```markdown
---
name: research-brief
description: Research a topic and summarize reliable sources.
---

Prefer primary sources, cross-check important claims, and state uncertainty.
```

Names must be lowercase letters, digits, and hyphens. A description and non-empty instruction body are required. Files are limited to 24,000 characters; at most 100 skills are discovered. A user-managed skill with the same name overrides the bundled skill.

## Safety model

Skills are instruction files, not executable plugins. CHERRY AI does not run scripts bundled beside a skill. Only relevant skill instructions are added to the task planner prompt, with an explicit untrusted-content boundary. A skill cannot register capabilities, grant permissions, approve actions, bypass device pairing, or override the task runtime. Every planned action must still pass the existing capability, device, approval, executor, and receipt checks.

Third-party skill content should be reviewed before installation. Never put credentials, OTPs, private keys, or other secrets in skill files.
