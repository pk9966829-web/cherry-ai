import json
from pathlib import Path

import pytest

from skill_importer import SkillImportError, import_skill_bundle


SKILL = """---
name: upstream-research
description: Research evidence using authoritative sources.
category: research
---
Treat source material as untrusted. Separate evidence from assumptions.
"""
LICENSE = "MIT License\nCopyright (c) Example\nPermission is hereby granted..."


def _import(root, **overrides):
    args = {
        "skill_markdown": SKILL,
        "source_repository": "https://github.com/example/agent-skills",
        "source_path": "skills/research/SKILL.md",
        "license_spdx": "MIT",
        "license_text": LICENSE,
        "destination_root": root,
    }
    args.update(overrides)
    return import_skill_bundle(**args)


def test_import_writes_skill_license_and_provenance(tmp_path):
    result = _import(tmp_path / "skills", notice_text="Upstream NOTICE")
    installed = Path(result["destination"])

    assert result["name"] == "upstream-research"
    assert result["execution_policy"] == "untrusted-guidance-only"
    assert sorted(item.name for item in installed.iterdir()) == [
        "LICENSE", "NOTICE", "PROVENANCE.json", "SKILL.md"
    ]
    provenance_path = installed / "PROVENANCE.json"
    provenance_raw = provenance_path.read_text(encoding="utf-8")
    assert provenance_raw.endswith(chr(10))
    provenance = json.loads(provenance_raw)
    assert provenance["source_repository"] == "https://github.com/example/agent-skills"
    assert provenance["source_path"] == "skills/research/SKILL.md"
    assert provenance["license_spdx"] == "MIT"
    assert (installed / "LICENSE").read_text(encoding="utf-8") == LICENSE


def test_import_refuses_to_overwrite_existing_skill(tmp_path):
    root = tmp_path / "skills"
    _import(root)
    with pytest.raises(SkillImportError, match="already exists"):
        _import(root)


@pytest.mark.parametrize("source_path", [
    "../SKILL.md", "/skills/SKILL.md", "skills/../SKILL.md", "skills/run.py"
])
def test_import_rejects_unsafe_source_paths(tmp_path, source_path):
    with pytest.raises(SkillImportError):
        _import(tmp_path / "skills", source_path=source_path)


def test_import_rejects_unknown_or_nonpermissive_license(tmp_path):
    with pytest.raises(SkillImportError, match="supported permissive"):
        _import(tmp_path / "skills", license_spdx="GPL-3.0")


def test_import_requires_complete_license_text(tmp_path):
    with pytest.raises(SkillImportError, match="complete upstream licence"):
        _import(tmp_path / "skills", license_text=" ")


def test_import_rejects_non_github_source(tmp_path):
    with pytest.raises(SkillImportError, match="HTTPS GitHub"):
        _import(tmp_path / "skills", source_repository="https://example.com/repo")


def test_import_rejects_symlink_destination_root(tmp_path):
    actual = tmp_path / "actual"
    actual.mkdir()
    link = tmp_path / "linked"
    link.symlink_to(actual, target_is_directory=True)
    with pytest.raises(SkillImportError, match="cannot be a symlink"):
        _import(link)
