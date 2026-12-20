"""Authenticated, read-only CHERRY AI ecosystem surface manifest.

The manifest is an integration index, not a claim that every surface is production-ready.
Each surface reports its current maturity conservatively and links its responsibilities
to existing backend capabilities. It never returns credentials or account data.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from fastapi import APIRouter, Header

from identity_api import _account

router = APIRouter(prefix="/ecosystem", tags=["CHERRY AI Ecosystem"])

_SURFACES: tuple[dict[str, Any], ...] = (
    {
        "id": "desktop",
        "name": "Windows desktop",
        "platforms": ["windows"],
        "maturity": "foundation",
        "responsibilities": ["native device execution", "screen observation", "screen verification"],
        "trust_boundary": "Local executor permissions and native confirmation remain authoritative.",
    },
    {
        "id": "android",
        "name": "Android companion",
        "platforms": ["android"],
        "maturity": "foundation",
        "responsibilities": ["paired-device execution", "call management", "device notifications"],
        "trust_boundary": "Android runtime permissions and paired-device capability grants remain authoritative.",
    },
    {
        "id": "web",
        "name": "Web and browser",
        "platforms": ["web", "browser"],
        "maturity": "foundation",
        "responsibilities": ["web companion interface", "browser task execution", "browser approvals"],
        "trust_boundary": "Browser actions remain origin-, account-, and approval-scoped.",
    },
    {
        "id": "voice",
        "name": "Voice interaction",
        "platforms": ["desktop", "android", "web"],
        "maturity": "foundation",
        "responsibilities": ["speech interaction", "voice task dispatch", "spoken response"],
        "trust_boundary": "Voice input does not bypass task permissions or action approvals.",
    },
    {
        "id": "memory",
        "name": "Personal memory",
        "platforms": ["desktop", "android", "web"],
        "maturity": "foundation",
        "responsibilities": ["account-scoped memory", "user-controlled memory settings", "memory provenance"],
        "trust_boundary": "Memory remains account-scoped and subject to user controls and consent.",
    },
    {
        "id": "connectors",
        "name": "External connectors",
        "platforms": ["desktop", "android", "web"],
        "maturity": "foundation",
        "responsibilities": ["Gmail", "Google Calendar", "Google Drive", "OAuth connection lifecycle"],
        "trust_boundary": "Connector credentials remain account-scoped; consequential actions require confirmation.",
    },
    {
        "id": "automation",
        "name": "Task automation",
        "platforms": ["windows", "android", "browser"],
        "maturity": "foundation",
        "responsibilities": ["goal planning", "task decomposition", "durable execution", "retry and recovery"],
        "trust_boundary": "Execution is capability-bound, approval-aware, idempotent where supported, and receipt-backed.",
    },
    {
        "id": "trust",
        "name": "Identity and trust",
        "platforms": ["windows", "android", "web", "browser"],
        "maturity": "foundation",
        "responsibilities": ["account identity", "device pairing and revocation", "permissions", "audit and receipts"],
        "trust_boundary": "Account ownership, device grants, approvals, and verification are enforced server-side.",
    },
)


def ecosystem_manifest() -> dict[str, Any]:
    """Return a fresh, JSON-safe ecosystem map without private account information."""
    return {
        "product": "CHERRY AI",
        "contract_version": "1.0",
        "overall_maturity": "foundation",
        "surfaces": deepcopy(list(_SURFACES)),
    }


@router.get("/manifest")
def get_ecosystem_manifest(authorization: str | None = Header(default=None)):
    """Return the integration map only to an authenticated CHERRY AI account."""
    _account(authorization)
    return {"success": True, "manifest": ecosystem_manifest()}
