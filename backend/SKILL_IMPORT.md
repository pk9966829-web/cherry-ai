# Importing upstream Agent Skills safely

CHERRY AI supports local, maintainer-controlled import of a single upstream `SKILL.md`.
Imported instructions remain untrusted guidance: they cannot add capabilities, grant
permissions, approve actions, execute scripts, or bypass the task runtime.

## Requirements

- Use only a source repository whose licence permits the intended reuse.
- Preserve the complete upstream licence and any applicable NOTICE text.
- The importer currently accepts only `MIT`, `Apache-2.0`, `BSD-3-Clause`,
  `ISC`, and `CC0-1.0`. Unsupported or unclear licences must not be imported.
- Review the skill contents before installation. Do not include scripts or arbitrary files.

## Install one skill

From the `backend` directory:

```powershell
py -3.12 import_agent_skill.py --skill-file .\upstream\SKILL.md --source-repository https://github.com\owner\repo --source-path skills\example\SKILL.md --license-spdx MIT --license-file .\upstream\LICENSE --destination .\custom_skills
```

If the upstream repository includes a NOTICE file, add `--notice-file .\upstream\NOTICE`.
The destination must be a directory writable by the local maintainer. The importer refuses
to overwrite an existing skill of the same name.

Set `CHERRY_AI_SKILLS_DIR` to the same destination before starting the backend so the
existing skill discovery mechanism can load it. For example:

```powershell
$env:CHERRY_AI_SKILLS_DIR = (Resolve-Path .\custom_skills).Path
py -3.12 -m uvicorn main:app --reload --host 127.0.0.1 --port 8001
```

The importer does not download repositories. Supply the reviewed files yourself; this
keeps network retrieval, source review, licence verification, and installation as
separate, explicit maintainer steps.
