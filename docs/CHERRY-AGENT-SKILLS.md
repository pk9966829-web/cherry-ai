# CHERRY AI Agent Skills

CHERRY AI supports the portable `SKILL.md` convention used by Jarvis and PersonalJarvis. Skills provide reusable task procedures and planning guidance; they are not executable plugins and do not add permissions or device capabilities.

## Bundled workflows

- `safe-task-breakdown`: turn complex requests into ordered, verifiable steps.
- `research-brief`: research, cross-check evidence, cite sources, and report uncertainty.
- `meeting-prep`: prepare from meeting, email, and notes data only when connected sources are available.
- `morning-briefing`: summarize available calendar, email, task, and weather context without inventing missing data.
- `focus-session`: plan a bounded focus sprint and use a timer only when an executor is available.
- `repository-maintenance`: inspect, implement, test, review, and report repository changes safely.
- `windows-desktop-workflow`: use registered Windows app, screen, keyboard, mouse, and file capabilities safely.
- `android-companion-workflow`: use paired Android app and opt-in accessibility capabilities safely.

## Install a skill

Create a folder containing a `SKILL.md` under either:

- `backend/skills/<skill-name>/SKILL.md` for repository-bundled skills.
- The directory named by `CHERRY_AI_SKILLS_DIR` for user-managed skills.

Example:

```markdown
---
name: research-brief
description: Research a topic and summarize reliable sources.
category: research
keywords: [research, sources, citations, verify]
---

Prefer primary sources, cross-check important claims, and state uncertainty.
```

The loader supports `name`, `description` (including folded/literal YAML scalars), `category`, `keywords`, `tags`, `intent_objects`, and `when_to_use`. Names must be lowercase letters, digits, and hyphens. A description and non-empty instruction body are required. Files are limited to 24,000 characters; instruction bodies are capped at 8,000 characters; at most 100 skills are discovered. A user-managed skill with the same name overrides the bundled skill.

## Skill APIs

Paired devices can list installed metadata:

`GET /agent/skills`

Fetch one skill's instructions:

`GET /agent/skills/{skill_name}`

Both endpoints require a valid paired-device bearer token. The detail endpoint labels the skill as `instruction_only`.

## Matching and safety

The planner matches requests against skill names, descriptions, use guidance, and keywords, then adds only the most relevant bounded instructions. Skill content is treated as untrusted guidance. It cannot register tools, grant permissions, approve actions, bypass device pairing, or override the task runtime. Every planned action must still pass the existing capability, device, approval, executor, and receipt checks.

CHERRY AI does not execute scripts bundled beside a skill. Review third-party skill content before installing it. Never put credentials, OTPs, private keys, or other secrets in skill files.

## Upstream compatibility

The format and progressive-disclosure approach are compatible with the public Agent Skills conventions used by [Jarvis](https://github.com/bertrandmbanwi/Jarvis) and [PersonalJarvis](https://github.com/tbckdev/PersonalJarvis). CHERRY AI's bundled workflow instructions are written for CHERRY AI's registered integrations and executors; upstream macOS-only tools and PersonalJarvis-specific plugin instructions are not copied or falsely advertised as working CHERRY AI capabilities.


## Bundled starter skills

CHERRY AI currently bundles these instruction-only workflows:

| Skill | Purpose |
|---|---|
| `safe-task-breakdown` | Break multi-step requests into verifiable tasks |
| `research-brief` | Evidence-based research and citations |
| `meeting-prep` | Prepare from connected calendar, email, and notes |
| `morning-briefing` | Summarize today's available commitments and priorities |
| `focus-session` | Structure a bounded focus sprint |
| `repository-maintenance` | Safe GitHub implementation, testing, and review |
| `browser-research` | Approved public-web research |
| `email-assistant` | Search, summarize, and draft with send approvals |
| `document-workbench` | Work with documents and generated artifacts |
| `coding-workflow` | Implement, test, and review software changes |
| `memory-curator` | Curate useful non-secret user-approved context |
| `daily-review` | Daily calendar and task review |
| `android-companion` | Safe workflows on paired Android devices |

The skill catalogue is exposed through authenticated device endpoints:

- `GET /agent/skills` — list metadata.
- `GET /agent/skills/{skill_name}` — retrieve one instruction file.

These endpoints require a paired-device token. Skill content is never executed as code. A skill describes a workflow; the planner and existing runtime still determine whether each step maps to an implemented capability and whether approval is required.


## Memory retrieval precision
CHERRY AI's account memory retrieval requires real content-token overlap before category hints may affect ranking. Exact multiword matches receive a stronger relevance score, while stored confidence is a bounded tie-breaker rather than a substitute for relevance. Missing or malformed confidence metadata remains compatible with older memory rows. Regression tests cover category-only false positives, exact phrase ranking, confidence ordering, and legacy metadata.


## Prompt-boundary hardening

Selected skill guidance is serialized as JSON data rather than delimiter-based
`<skill>` markup. Skill files are untrusted content and may contain strings
that resemble closing tags, role labels, or system instructions; serialization
keeps these values within the data payload. This is a prompt-injection
containment measure, not a trust grant: skill text remains advisory only and
cannot authorize capabilities, approvals, or execution.
