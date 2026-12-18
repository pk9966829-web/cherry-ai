"""Local maintainer CLI for installing one licensed, instruction-only Agent Skill.

Example:
  python import_agent_skill.py --skill-file upstream/SKILL.md \
    --source-repository https://github.com/owner/repo \
    --source-path skills/example/SKILL.md --license-spdx MIT \
    --license-file upstream/LICENSE --destination skills-local

Set CHERRY_AI_SKILLS_DIR to the same destination to load imported skills.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from skill_importer import SkillImportError, import_skill_bundle


def _read_text(path: str, label: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise SkillImportError(f"Cannot read {label} as UTF-8: {exc}") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Safely install one upstream SKILL.md with licence and provenance.")
    parser.add_argument("--skill-file", required=True, help="Path to the upstream SKILL.md file.")
    parser.add_argument("--source-repository", required=True, help="Canonical HTTPS GitHub repository URL.")
    parser.add_argument("--source-path", required=True, help="Repository-relative path to SKILL.md.")
    parser.add_argument("--license-spdx", required=True, help="Supported SPDX identifier (MIT, Apache-2.0, BSD-3-Clause, ISC, CC0-1.0).")
    parser.add_argument("--license-file", required=True, help="Path to the complete upstream licence text.")
    parser.add_argument("--notice-file", help="Optional upstream NOTICE file to preserve.")
    parser.add_argument("--destination", required=True, help="Custom skills directory; set CHERRY_AI_SKILLS_DIR to this path when launching CHERRY AI.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = import_skill_bundle(
            skill_markdown=_read_text(args.skill_file, "SKILL.md"),
            source_repository=args.source_repository,
            source_path=args.source_path,
            license_spdx=args.license_spdx,
            license_text=_read_text(args.license_file, "licence file"),
            notice_text=_read_text(args.notice_file, "NOTICE file") if args.notice_file else None,
            destination_root=args.destination,
        )
    except SkillImportError as exc:
        print(f"Skill import rejected: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
