"""Fail-closed security policy primitives for CHERRY AI service boundaries.

These helpers deliberately keep identity decisions server-side. A client-supplied
account identifier is never an identity credential in single-tenant deployments.
"""
from __future__ import annotations

import hmac
import re


_OPAQUE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,99}$")
_PLACEHOLDER_MARKERS = (
    "changeme", "change-me", "replace_me", "replace-with",
    "your-secret", "placeholder", "example-secret",
)


class SecurityPolicyError(ValueError):
    """A security configuration or authorization policy rejected the request."""

    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


def constant_time_secret_matches(supplied: str | None, expected: str) -> bool:
    """Compare bearer/admin secrets without content-dependent early exits."""
    return isinstance(supplied, str) and bool(supplied) and hmac.compare_digest(supplied, expected)


def validate_service_secret(service_secret: str) -> None:
    """Reject absent, short, placeholder, or low-diversity service credentials."""
    if not isinstance(service_secret, str) or len(service_secret) < 32:
        raise SecurityPolicyError(
            "Orchestration is disabled until VOSI_AGENT_TOKEN is configured with at least 32 characters.",
            503,
        )
    lowered = service_secret.strip().lower()
    if service_secret != service_secret.strip() or any(marker in lowered for marker in _PLACEHOLDER_MARKERS):
        raise SecurityPolicyError("The orchestration service token is not a valid production secret.", 503)
    if len(set(service_secret)) < 12:
        raise SecurityPolicyError("The orchestration service token has insufficient diversity.", 503)


def validate_admin_secret(service_secret: str, admin_secret: str) -> None:
    """Require a strong, separately configured secret for global admin operations."""
    if not isinstance(admin_secret, str) or len(admin_secret) < 32:
        raise SecurityPolicyError(
            "Global administrator operations are disabled until a distinct 32+ character admin secret is configured.",
            503,
        )
    lowered = admin_secret.strip().lower()
    if (
        admin_secret != admin_secret.strip()
        or any(marker in lowered for marker in _PLACEHOLDER_MARKERS)
        or len(set(admin_secret)) < 12
    ):
        raise SecurityPolicyError("The administrator secret is not sufficiently strong.", 503)
    if constant_time_secret_matches(admin_secret, service_secret):
        raise SecurityPolicyError("The administrator secret must be different from the service bearer token.", 503)


def resolve_single_tenant_account(requested_account: str | None, configured_account: str | None) -> str:
    """Bind all single-tenant requests to one server-configured account identity."""
    configured = (configured_account or "").strip()
    if not configured:
        raise SecurityPolicyError(
            "Single-tenant orchestration is disabled until VOSI_ORCHESTRATION_ACCOUNT_ID is configured.",
            503,
        )
    if not _OPAQUE_ID.fullmatch(configured):
        raise SecurityPolicyError("The configured orchestration account identifier is invalid.", 503)
    requested = (requested_account or "").strip()
    if requested and not _OPAQUE_ID.fullmatch(requested):
        raise SecurityPolicyError("The requested account identifier is invalid.", 400)
    if requested and not hmac.compare_digest(requested, configured):
        raise SecurityPolicyError("The requested orchestration account is not authorized.", 403)
    return configured
