"""Controlled importer for instruction-only upstream Agent Skills.

Only SKILL.md text and licence/provenance documents are accepted. This importer
never downloads repositories, imports scripts, executes content, or grants tools.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from agent_skills import parse_skill_file

_ALLOWED_LICENSES = {"MIT", "Apache-2.0", "BSD-3-Clause", "ISC", "CC0-1.0"}
_REPOSITORY = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/?$")
_MAX_LICENSE_CHARS = 100_000
_MAX_NOTICE_CHARS = 50_000


class SkillImportError(ValueError):
    """Raised when an upstream skill cannot be safely imported."""


def import_skill_bundle(
    *,
    skill_markdown: str,
    source_repository: str,
    source_path: str,
    license_spdx: str,
    license_text: str,
    destination_root: str | Path,
    notice_text: str | None = None,
) -> dict[str, Any]:
    """Install one explicitly supplied SKILL.md with mandatory provenance/licence.

    No network access or arbitrary bundle files are accepted. The resulting skill
    remains untrusted instruction-only guidance under the normal skill loader.
    """
    if not isinstance(source_repository, str) or not _REPOSITORY.fullmatch(source_repository):
        raise SkillImportError("Source must be an HTTPS GitHub repository URL.")
    if not isinstance(source_path, str) or not source_path or len(source_path) > 500:
        raise SkillImportError("A source repository-relative SKILL.md path is required.")
    relative = PurePosixPath(source_path)
    if relative.is_absolute() or ".." in relative.parts or relative.name != "SKILL.md":
        raise SkillImportError("Only a repository-relative SKILL.md file may be imported.")
    if license_spdx not in _ALLOWED_LICENSES:
        raise SkillImportError("Licence must be one of the explicitly supported permissive SPDX identifiers.")
    if not isinstance(license_text, str) or not license_text.strip() or len(license_text) > _MAX_LICENSE_CHARS:
        raise SkillImportError("The complete upstream licence text is required (maximum 100 KB).")
    if notice_text is not None and (not isinstance(notice_text, str) or len(notice_text) > _MAX_NOTICE_CHARS):
        raise SkillImportError("NOTICE text exceeds the 50 KB limit.")
    if not isinstance(skill_markdown, str) or not skill_markdown.strip():
        raise SkillImportError("SKILL.md content is required.")
    if len(skill_markdown) > 24_000:
        raise SkillImportError("SKILL.md exceeds the 24 KB limit.")

    root = Path(destination_root).expanduser()
    if root.exists() and root.is_symlink():
        raise SkillImportError("The skill destination root cannot be a symlink.")
    root.mkdir(parents=True, exist_ok=True)
    resolved_root = root.resolve(strict=True)

    # Reuse the production parser without trusting the supplied folder name.
    with tempfile.TemporaryDirectory(prefix="cherry-skill-check-") as temporary:
        candidate_dir = Path(temporary) / "candidate"
        candidate_dir.mkdir()
        candidate = candidate_dir / "SKILL.md"
        candidate.write_text(skill_markdown, encoding="utf-8")
        try:
            parsed = parse_skill_file(candidate)
        except (OSError, UnicodeError, ValueError) as exc:
            raise SkillImportError(f"Invalid SKILL.md: {exc}") from exc

    target = resolved_root / parsed.name
    if target.exists() or target.is_symlink():
        raise SkillImportError("A skill with this name already exists; refusing to overwrite it.")

    provenance = {
        "source_repository": source_repository.rstrip("/"),
        "source_path": relative.as_posix(),
        "license_spdx": license_spdx,
        "imported_at": datetime.now(timezone.utc).isoformat(),
        "content_type": "instruction-only-skill",
        "execution_policy": "untrusted-guidance-only",
    }
    staging = Path(tempfile.mkdtemp(prefix=".cherry-skill-import-", dir=str(resolved_root)))
    try:
        (staging / "SKILL.md").write_text(skill_markdown, encoding="utf-8")
        (staging / "LICENSE").write_text(license_text, encoding="utf-8")
        (staging / "PROVENANCE.json").write_text(
            json.dumps(provenance, ensure_ascii=False, indent=2) + "\\n",
            json.dumps(provenance, ensure_ascii=False, indent=2) + chr(10),
        )
        if notice_text:
            (staging / "NOTICE").write_text(notice_text, encoding="utf-8")
        # Atomic directory publication; no pre-existing destination is replaced.
        os.replace(staging, target)
    except Exception:
        if staging.exists():
            import shutil
            shutil.rmtree(staging, ignore_errors=True)
        raise

    return {
        "name": parsed.name,
        "destination": str(target),
        "source_repository": provenance["source_repository"],
        "source_path": provenance["source_path"],
        "license_spdx": license_spdx,
        "files": ["SKILL.md", "LICENSE", "PROVENANCE.json"] + (["NOTICE"] if notice_text else []),
        "execution_policy": provenance["execution_policy"],
    }
