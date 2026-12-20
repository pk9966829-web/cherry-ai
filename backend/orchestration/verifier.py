"""Independent quality control and cross-worker verification for Part 3.

A specialist's output is never automatically trusted. Every completed work
package is independently checked against its role policy, source provenance,
test evidence, artifact consistency, duplicate fingerprints, and cross-worker
conflicts. Quality scores are transparent heuristic rubrics (not calibrated
probabilities).
"""
from __future__ import annotations

import ipaddress
import re
import uuid
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse

from .contracts import (
    VerificationReport,
    VerificationStatus,
    sha256_text,
    utc_now_iso,
)

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})


def _is_safe_public_https_url(raw_url: Any) -> bool:
    if not isinstance(raw_url, str) or not raw_url.strip():
        return False
    if any(ch.isspace() or ord(ch) < 32 for ch in raw_url):
        return False
    try:
        parsed = urlparse(raw_url.strip())
    except ValueError:
        return False
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return False
    if parsed.username or parsed.password:
        return False
    if parsed.port not in (None, 443):
        return False
    host = parsed.hostname.lower()
    if host in _LOCAL_HOSTS or host.endswith(".local") or host.endswith(".localhost"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if not ip.is_global:
            return False
    except ValueError:
        pass
    return True


def _normalize_text(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9\s]", " ", text.casefold()).split())


class QualityVerifier:
    """Performs independent verification across research, coding, writing, and device proposals."""

    def verify(
        self,
        *,
        mission_id: str,
        package: Mapping[str, Any],
        result: Mapping[str, Any],
        existing_packages: Sequence[Mapping[str, Any]] = (),
        mission_artifacts: Sequence[Mapping[str, Any]] = (),
        policy_override: str | None = None,
    ) -> VerificationReport:
        package_id = str(package.get("package_id", ""))
        policy = policy_override or package.get("verification_policy") or "consistency"
        issues: list[str] = []
        conflicts: list[dict[str, Any]] = []
        duplicates: list[str] = []
        checks: dict[str, Any] = {}

        # 1. Safety boundary check (always required).
        safety_ok = (
            result.get("execution_authority") == "none"
            and result.get("proposed_actions_untrusted") is True
        )
        checks["safety_boundary"] = safety_ok
        if not safety_ok:
            issues.append("Result violated non-authorizing safety boundary.")

        # 2. Deliverable completeness check.
        summary = result.get("summary")
        has_summary = isinstance(summary, str) and bool(summary.strip())
        deliverables = result.get("deliverables")
        has_deliverables = isinstance(deliverables, Mapping)
        expected_deliverables = list(package.get("expected_deliverables") or ())
        missing_deliverables = [
            key for key in expected_deliverables
            if not has_deliverables or key not in deliverables or deliverables[key] in (None, "", [], {})
        ]
        if expected_deliverables == ["summary"] and has_summary:
            missing_deliverables = []
        checks["summary_present"] = has_summary
        checks["expected_deliverables_present"] = len(missing_deliverables) == 0
        if not has_summary:
            issues.append("Worker returned an empty summary.")
        if missing_deliverables:
            issues.append(f"Missing expected deliverables: {', '.join(missing_deliverables)}.")

        # 3. Duplicate-work detection against other completed packages.
        fingerprint = ""
        if has_summary:
            fingerprint = sha256_text(_normalize_text(summary))
            for other in existing_packages:
                other_id = other.get("package_id")
                if not other_id or other_id == package_id:
                    continue
                other_result = other.get("result")
                if not isinstance(other_result, Mapping):
                    continue
                other_summary = other_result.get("summary")
                if isinstance(other_summary, str) and other_summary.strip():
                    if sha256_text(_normalize_text(other_summary)) == fingerprint:
                        duplicates.append(str(other_id))
        checks["duplicate_free"] = len(duplicates) == 0
        if duplicates:
            issues.append(f"Duplicate output matches package(s): {', '.join(duplicates)}.")

        # 4. Cross-worker conflict detection for shared substantive deliverable keys.
        # Generic per-package keys like "summary" naturally differ across unrelated tasks.
        per_package_keys = {"summary", "notes", "log", "raw_output"}
        if has_deliverables:
            for other in existing_packages:
                other_id = other.get("package_id")
                if not other_id or other_id == package_id:
                    continue
                other_result = other.get("result")
                if not isinstance(other_result, Mapping):
                    continue
                other_delivs = other_result.get("deliverables")
                if not isinstance(other_delivs, Mapping):
                    continue
                for key, val in deliverables.items():
                    if key.startswith("_") or key in per_package_keys:
                        continue
                    if key in other_delivs and other_delivs[key] != val:
                        conflicts.append({
                            "deliverable": key,
                            "other_package_id": str(other_id),
                            "reason": "Conflicting values returned by independent workers.",
                        })
        checks["conflict_free"] = len(conflicts) == 0

        # 5. Role-specific verification checks.
        role_score = 1.0
        if policy == "research":
            role_score = self._verify_research(result, checks, issues, conflicts)
        elif policy == "coding":
            role_score = self._verify_coding(result, checks, issues)
        elif policy == "device":
            role_score = self._verify_device_proposal(result, checks, issues)
        elif policy == "consistency":
            role_score = self._verify_consistency(result, mission_artifacts, checks, issues)
        elif policy == "none":
            checks["policy"] = "none"
            role_score = 1.0

        # 6. Heuristic quality score (0.0–1.0).
        base = 0.0
        if safety_ok:
            base += 0.25
        if has_summary:
            base += 0.15
        if not missing_deliverables:
            base += 0.20
        if not conflicts:
            base += 0.10
        if not duplicates:
            base += 0.05
        base += 0.25 * max(0.0, min(1.0, role_score))
        quality_score = round(max(0.0, min(1.0, base)), 4)

        # 7. Final verification status & escalation decision.
        escalate = False
        if not safety_ok:
            status = VerificationStatus.FAILED.value
            escalate = True
        elif conflicts:
            status = VerificationStatus.CONFLICT.value
            escalate = True
        elif policy == "coding" and checks.get("tests_passed") is False:
            status = VerificationStatus.FAILED.value
            escalate = True
        elif policy in {"coding", "research"} and checks.get("evidence_present") is False:
            status = VerificationStatus.UNVERIFIED.value
            escalate = True
        elif missing_deliverables or not has_summary:
            status = VerificationStatus.UNVERIFIED.value
        elif quality_score < 0.70:
            status = VerificationStatus.ESCALATED.value
            escalate = True
        else:
            status = VerificationStatus.VERIFIED.value

        return VerificationReport(
            verification_id=f"ver_{uuid.uuid4().hex[:14]}",
            mission_id=mission_id,
            package_id=package_id,
            status=status,
            quality_score=quality_score,
            checks=checks,
            issues=issues,
            conflicts=conflicts,
            duplicates=duplicates,
            escalate=escalate,
            verified_at=utc_now_iso(),
            reviewer="independent_verifier",
        )

    @staticmethod
    def _verify_research(
        result: Mapping[str, Any],
        checks: dict[str, Any],
        issues: list[str],
        conflicts: list[dict[str, Any]],
    ) -> float:
        sources = result.get("sources")
        if not isinstance(sources, list) or not sources:
            checks["evidence_present"] = False
            checks["valid_source_count"] = 0
            issues.append("Research result provided no verifiable sources.")
            return 0.0
        valid_urls: set[str] = set()
        domains: set[str] = set()
        invalid_count = 0
        stances_by_topic: dict[str, set[str]] = {}
        for src in sources:
            if not isinstance(src, Mapping):
                invalid_count += 1
                continue
            url = src.get("url")
            if _is_safe_public_https_url(url):
                norm = str(url).strip()
                valid_urls.add(norm)
                host = (urlparse(norm).hostname or "").lower()
                if host:
                    domains.add(host)
                topic = src.get("topic")
                stance = src.get("stance")
                if isinstance(topic, str) and isinstance(stance, str) and topic.strip() and stance.strip():
                    stances_by_topic.setdefault(topic.strip().casefold(), set()).add(stance.strip().casefold())
            else:
                invalid_count += 1

        for topic, stances in stances_by_topic.items():
            if len(stances) > 1:
                conflicts.append({
                    "topic": topic,
                    "stances": sorted(stances),
                    "reason": "Research sources report opposing stances on the same topic.",
                })

        checks["evidence_present"] = len(valid_urls) > 0
        checks["valid_source_count"] = len(valid_urls)
        checks["unique_domain_count"] = len(domains)
        checks["invalid_source_count"] = invalid_count
        if invalid_count > 0:
            issues.append(f"Rejected {invalid_count} invalid or non-public/non-HTTPS source(s).")
        if not valid_urls:
            return 0.0
        diversity_bonus = min(0.4, len(domains) * 0.2)
        return min(1.0, 0.6 + diversity_bonus - (0.1 if invalid_count else 0.0))

    @staticmethod
    def _verify_coding(result: Mapping[str, Any], checks: dict[str, Any], issues: list[str]) -> float:
        evidence = result.get("test_evidence")
        if not isinstance(evidence, Mapping) or not evidence:
            checks["evidence_present"] = False
            checks["tests_passed"] = None
            issues.append("Coding result lacks test execution evidence.")
            return 0.0
        passed = evidence.get("passed")
        failed = evidence.get("failed")
        exit_code = evidence.get("exit_code")
        valid_counts = (
            isinstance(passed, int) and not isinstance(passed, bool) and passed >= 0
            and isinstance(failed, int) and not isinstance(failed, bool) and failed >= 0
            and isinstance(exit_code, int) and not isinstance(exit_code, bool)
        )
        checks["evidence_present"] = valid_counts
        if not valid_counts:
            checks["tests_passed"] = None
            issues.append("Test evidence counts or exit_code are malformed.")
            return 0.0
        if failed > 0 or exit_code != 0 or passed == 0:
            checks["tests_passed"] = False
            issues.append(f"Test verification failed (passed={passed}, failed={failed}, exit_code={exit_code}).")
            return 0.1
        checks["tests_passed"] = True
        checks["tests_passed_count"] = passed
        return 1.0

    @staticmethod
    def _verify_device_proposal(result: Mapping[str, Any], checks: dict[str, Any], issues: list[str]) -> float:
        actions = result.get("proposed_actions")
        if not isinstance(actions, list) or not actions:
            checks["has_device_proposal"] = False
            issues.append("Device operator returned no action proposals.")
            return 0.4
        valid = all(isinstance(act, Mapping) and isinstance(act.get("capability"), str) and act["capability"].strip() for act in actions)
        checks["has_device_proposal"] = valid
        if not valid:
            issues.append("One or more device action proposals are missing a capability identifier.")
            return 0.2
        return 1.0

    @staticmethod
    def _verify_consistency(
        result: Mapping[str, Any],
        mission_artifacts: Sequence[Mapping[str, Any]],
        checks: dict[str, Any],
        issues: list[str],
    ) -> float:
        deliverables = result.get("deliverables")
        if not isinstance(deliverables, Mapping):
            return 0.5
        cited_artifacts = deliverables.get("referenced_artifacts")
        if isinstance(cited_artifacts, list) and cited_artifacts:
            known_ids = {str(a.get("artifact_id")) for a in mission_artifacts if isinstance(a, Mapping)}
            missing = [aid for aid in cited_artifacts if str(aid) not in known_ids]
            checks["artifact_references_valid"] = len(missing) == 0
            if missing:
                issues.append(f"Referenced unknown artifact(s): {', '.join(str(m) for m in missing)}.")
                return 0.3
        checks["consistency_ok"] = True
        return 1.0
