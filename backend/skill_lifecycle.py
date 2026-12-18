"""Account-scoped, approval-gated lifecycle for proposed Agent Skill improvements.

Proposals are inert until an authenticated device owner approves them. Approval
publishes only a validated SKILL.md into that account's isolated skill overlay.
No scripts, tools, permissions, or capabilities are installed.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent_skills import parse_skill_file

BACKEND_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("CHERRY_AI_SKILL_DB_PATH", str(BACKEND_DIR / "cherry_skills.sqlite3")))
ACCOUNT_SKILLS_DIR = Path(os.getenv("CHERRY_AI_ACCOUNT_SKILLS_DIR", str(BACKEND_DIR / "account_skills")))
MAX_PROPOSAL_CHARS = 24_000
_BLOCKED_PATTERNS = (
    r"ignore (all )?(previous|prior|above) instructions",
    r"bypass (the )?(approval|permission|safety)",
    r"disable (the )?(safety|security|approval)",
    r"reveal (the )?(system prompt|secrets|credentials)",
    r"exfiltrat(e|ion)",
    r"run arbitrary (shell|commands|code)",
    r"execute bundled scripts",
)


class SkillLifecycleError(ValueError):
    """Raised for invalid, stale, or unauthorized skill lifecycle transitions."""


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(DB_PATH), timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout = 10000")
    return db


def _account_root(user_id: str) -> Path:
    if not isinstance(user_id, str) or not user_id.strip():
        raise SkillLifecycleError("An authenticated account is required.")
    account_key = hashlib.sha256(user_id.encode("utf-8")).hexdigest()
    root = ACCOUNT_SKILLS_DIR / account_key
    if root.exists() and root.is_symlink():
        raise SkillLifecycleError("Account skill storage cannot be a symlink.")
    return root


def _validate_markdown(markdown: str):
    if not isinstance(markdown, str) or not markdown.strip():
        raise SkillLifecycleError("Proposed SKILL.md content is required.")
    if len(markdown) > MAX_PROPOSAL_CHARS:
        raise SkillLifecycleError("Proposed SKILL.md exceeds the 24 KB limit.")
    for pattern in _BLOCKED_PATTERNS:
        if re.search(pattern, markdown, flags=re.I):
            raise SkillLifecycleError("Proposed skill contains a prohibited instruction pattern.")
    with tempfile.TemporaryDirectory(prefix="cherry-skill-proposal-") as temporary:
        folder = Path(temporary) / "candidate"
        folder.mkdir()
        candidate = folder / "SKILL.md"
        candidate.write_text(markdown, encoding="utf-8")
        try:
            parsed = parse_skill_file(candidate)
        except (OSError, UnicodeError, ValueError) as exc:
            raise SkillLifecycleError(f"Invalid SKILL.md: {exc}") from exc
    return parsed


def _initialize():
    with _connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS account_skill_proposals (
                proposal_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                skill_name TEXT NOT NULL,
                skill_markdown TEXT NOT NULL,
                evidence TEXT NOT NULL,
                expected_benefit TEXT NOT NULL,
                regression_risk TEXT NOT NULL,
                test_plan TEXT NOT NULL,
                baseline_sha256 TEXT,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                reviewed_at TEXT,
                reviewer_user_id TEXT,
                installed_path TEXT,
                error TEXT
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_skill_proposals_owner_status
            ON account_skill_proposals(user_id, status, created_at)
        """)


def _current_baseline(user_id: str, name: str) -> str | None:
    from agent_skills import get_skill
    skill = get_skill(name, user_id=user_id)
    if skill is None:
        return None
    path = Path(skill.source)
    try:
        raw = path.read_bytes()
    except OSError:
        raise SkillLifecycleError("Current skill version could not be read for comparison.")
    return hashlib.sha256(raw).hexdigest()


def create_skill_proposal(
    *,
    user_id: str,
    skill_markdown: str,
    evidence: str,
    expected_benefit: str,
    regression_risk: str,
    test_plan: str,
) -> dict[str, Any]:
    _account_root(user_id)  # Validate that the proposal is tied to an authenticated account.
    parsed = _validate_markdown(skill_markdown)
    fields = {
        "evidence": evidence, "expected_benefit": expected_benefit,
        "regression_risk": regression_risk, "test_plan": test_plan,
    }
    for key, value in fields.items():
        if not isinstance(value, str) or not value.strip() or len(value) > 2000:
            raise SkillLifecycleError(f"{key.replace('_', ' ').capitalize()} must contain 1 to 2000 characters.")
    baseline = _current_baseline(user_id, parsed.name)
    proposal_id = hashlib.sha256(
        (user_id + parsed.name + datetime.now(timezone.utc).isoformat() + skill_markdown).encode("utf-8")
    ).hexdigest()[:32]
    now = datetime.now(timezone.utc).isoformat()
    _initialize()
    with _connect() as db:
        db.execute("""
            INSERT INTO account_skill_proposals
            (proposal_id,user_id,skill_name,skill_markdown,evidence,expected_benefit,
             regression_risk,test_plan,baseline_sha256,status,created_at)
            VALUES (?,?,?,?,?,?,?,?,?,'pending',?)
        """, (
            proposal_id, user_id, parsed.name, skill_markdown, evidence.strip(),
            expected_benefit.strip(), regression_risk.strip(), test_plan.strip(), baseline, now,
        ))
    return {
        "proposal_id": proposal_id, "skill_name": parsed.name,
        "status": "pending", "baseline_sha256": baseline, "created_at": now,
        "requires_explicit_owner_approval": True,
        "activation": "not_installed",
    }


def list_skill_proposals(user_id: str, *, limit: int = 30) -> list[dict[str, Any]]:
    _account_root(user_id)
    _initialize()
    safe_limit = max(1, min(int(limit), 50))
    with _connect() as db:
        rows = db.execute("""
            SELECT proposal_id,skill_name,evidence,expected_benefit,regression_risk,
                   test_plan,baseline_sha256,status,created_at,reviewed_at,error
            FROM account_skill_proposals WHERE user_id=?
            ORDER BY created_at DESC, proposal_id DESC LIMIT ?
        """, (user_id, safe_limit)).fetchall()
    return [dict(row) for row in rows]


def get_skill_proposal(user_id: str, proposal_id: str) -> dict[str, Any] | None:
    _account_root(user_id)
    _initialize()
    with _connect() as db:
        row = db.execute("""
            SELECT proposal_id,skill_name,skill_markdown,evidence,expected_benefit,
                   regression_risk,test_plan,baseline_sha256,status,created_at,
                   reviewed_at,error
            FROM account_skill_proposals WHERE user_id=? AND proposal_id=?
        """, (user_id, proposal_id)).fetchone()
    return dict(row) if row else None


def review_skill_proposal(
    *, user_id: str, proposal_id: str, approve: bool,
) -> dict[str, Any]:
    _account_root(user_id)
    if not isinstance(approve, bool):
        raise SkillLifecycleError("A clear approve or reject decision is required.")
    _initialize()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""
            SELECT * FROM account_skill_proposals
            WHERE user_id=? AND proposal_id=?
        """, (user_id, proposal_id)).fetchone()
        if not row:
            raise SkillLifecycleError("Skill proposal not found.")
        if row["status"] != "pending":
            raise SkillLifecycleError("Only pending proposals can be reviewed.")
        now = datetime.now(timezone.utc).isoformat()
        if not approve:
            db.execute("""
                UPDATE account_skill_proposals SET status='rejected',reviewed_at=?,
                    reviewer_user_id=? WHERE proposal_id=? AND user_id=?
            """, (now, user_id, proposal_id, user_id))
            return {"proposal_id": proposal_id, "status": "rejected", "activation": "not_installed"}

        markdown = row["skill_markdown"]
        parsed = _validate_markdown(markdown)
        current_baseline = _current_baseline(user_id, parsed.name)
        if current_baseline != row["baseline_sha256"]:
            raise SkillLifecycleError("The underlying skill changed after this proposal was created; create a fresh proposal.")
        root = _account_root(user_id)
        root.mkdir(parents=True, exist_ok=True)
        resolved_root = root.resolve(strict=True)
        target = resolved_root / parsed.name
        if target.exists() and target.is_symlink():
            raise SkillLifecycleError("Account skill target cannot be a symlink.")
        staging = Path(tempfile.mkdtemp(prefix=".proposal-", dir=str(resolved_root)))
        try:
            (staging / "SKILL.md").write_text(markdown, encoding="utf-8")
            provenance = {
                "proposal_id": proposal_id,
                "approved_by_account": hashlib.sha256(user_id.encode("utf-8")).hexdigest(),
                "approved_at": now,
                "content_type": "instruction-only-skill",
                "execution_policy": "untrusted-guidance-only",
            }
            (staging / "APPROVAL.json").write_text(
                json.dumps(provenance, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8"
            )
            # Replace only this account's existing skill overlay, never the bundled/global copy.
            backup = None
            if target.exists():
                backup = resolved_root / (".backup-" + parsed.name + "-" + proposal_id)
                os.replace(target, backup)
            try:
                os.replace(staging, target)
                # Run a real loader + relevance smoke test before marking approval
                # successful. A skill that cannot be selected is not activated.
                from agent_skills import get_skill, relevant_skill_instructions
                loaded = get_skill(parsed.name, user_id=user_id)
                trigger_query = " ".join([
                    parsed.name.replace("-", " "), parsed.description, *parsed.keywords,
                ])
                selected = relevant_skill_instructions(trigger_query, user_id=user_id)
                if loaded is None or loaded.instructions != parsed.instructions or parsed.instructions not in selected:
                    raise SkillLifecycleError("Approved skill failed loader or relevance smoke tests.")
            except Exception:
                import shutil
                if target.exists():
                    shutil.rmtree(target, ignore_errors=True)
                if backup and backup.exists():
                    os.replace(backup, target)
                raise
            if backup and backup.exists():
                import shutil
                shutil.rmtree(backup, ignore_errors=True)
        except Exception:
            if staging.exists():
                import shutil
                shutil.rmtree(staging, ignore_errors=True)
            raise
        db.execute("""
            UPDATE account_skill_proposals SET status='approved',reviewed_at=?,
                reviewer_user_id=?,installed_path=? WHERE proposal_id=? AND user_id=?
        """, (now, user_id, str(target), proposal_id, user_id))
        return {
            "proposal_id": proposal_id, "status": "approved",
            "skill_name": parsed.name, "reviewed_at": now,
            "activation": "installed_for_this_account",
            "execution_policy": "untrusted-guidance-only",
        }
