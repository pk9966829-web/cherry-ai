"""Fail-fast validation for the single-node multi-tenant production profile.

This module reads backend/.env plus process overrides without printing or returning
secret values. It can run before Docker is started.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from dotenv import dotenv_values
from urllib.parse import urlsplit


_NATIVE_ORIGINS = {"tauri://localhost", "http://localhost", "http://127.0.0.1"}
_PLACEHOLDER_MARKERS = (
    "replace_with", "your_", "example.com", "example.org", "changeme",
    "placeholder", "your-", "smtp.example",
)


def _present_real_value(value: str) -> bool:
    normalized = value.strip().lower()
    return bool(normalized) and not any(marker in normalized for marker in _PLACEHOLDER_MARKERS)


def _valid_hostname(value: str) -> bool:
    if not value or len(value) > 253 or value.endswith("."):
        return False
    try:
        parsed = urlsplit("//" + value)
        host = parsed.hostname
    except ValueError:
        return False
    if not host or parsed.port is not None or parsed.path or parsed.query or parsed.fragment:
        return False
    if host in {"localhost", "example.com", "example.org"} or "." not in host:
        return False
    return all(
        len(label) <= 63
        and re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?", label)
        for label in host.split(".")
    )


def _https_url(value: str, *, allow_path: bool) -> bool:
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
            and (allow_path or parsed.path in ("", "/"))
            and not parsed.query
            and not parsed.fragment
        )
    except ValueError:
        return False


def validate_environment(environ: dict[str, str] | None = None) -> list[str]:
    """Return safe, actionable configuration errors; never include secret values."""
    env = os.environ if environ is None else environ
    errors: list[str] = []

    if env.get("VOSI_MULTI_TENANT", "").strip().lower() not in {"1", "true", "yes"}:
        errors.append("VOSI_MULTI_TENANT must be true for the production profile.")

    image_ref = env.get("VOSI_API_IMAGE", "").strip()
    image_component = image_ref.rsplit("/", 1)[-1]
    if not _present_real_value(image_ref) or ":" not in image_component:
        errors.append("VOSI_API_IMAGE must use an explicit versioned image tag.")
    else:
        image_tag = image_component.rsplit(":", 1)[-1]
        image_repository = image_component.rsplit(":", 1)[0]
        if (
            not image_repository
            or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", image_tag)
            or image_tag.lower() in {"latest", "local", "dev"}
        ):
            errors.append("VOSI_API_IMAGE must use a valid release tag, not latest/local/dev.")

    domain = env.get("VOSI_DOMAIN", "").strip()
    if not _valid_hostname(domain) or not _present_real_value(domain):
        errors.append("VOSI_DOMAIN must be a real public DNS hostname, without a scheme or port.")

    public_api = env.get("VOSI_PUBLIC_API_URL", "").strip()
    if not _present_real_value(public_api) or not _https_url(public_api, allow_path=False):
        errors.append("VOSI_PUBLIC_API_URL must be a real HTTPS API origin with no path, query, or fragment.")
    elif domain and urlsplit(public_api).hostname != domain:
        errors.append("VOSI_PUBLIC_API_URL hostname must match VOSI_DOMAIN.")

    secrets = {}
    for key in ("VOSI_AGENT_TOKEN", "VOSI_IDENTITY_CHALLENGE_SECRET"):
        value = env.get(key, "").strip()
        secrets[key] = value
        if not _present_real_value(value) or len(value) < 32:
            errors.append(f"{key} must be a unique, non-placeholder secret of at least 32 characters.")
    if secrets["VOSI_AGENT_TOKEN"] and secrets["VOSI_AGENT_TOKEN"] == secrets["VOSI_IDENTITY_CHALLENGE_SECRET"]:
        errors.append("VOSI_AGENT_TOKEN and VOSI_IDENTITY_CHALLENGE_SECRET must be different secrets.")

    # The cloud worker is optional. If enabled, require a separate strong worker
    # credential and a dedicated account session; never activate it with a sample value.
    worker_token = env.get("VOSI_CLOUD_WORKER_TOKEN", "").strip()
    if worker_token:
        if not _present_real_value(worker_token) or len(worker_token) < 32:
            errors.append("VOSI_CLOUD_WORKER_TOKEN must be a unique, non-placeholder secret of at least 32 characters when configured.")
        if worker_token in secrets.values():
            errors.append("VOSI_CLOUD_WORKER_TOKEN must be different from the API and identity secrets.")
        worker_account_token = env.get("VOSI_CLOUD_WORKER_ACCOUNT_TOKEN", "").strip()
        if not _present_real_value(worker_account_token) or len(worker_account_token) < 32:
            errors.append("VOSI_CLOUD_WORKER_ACCOUNT_TOKEN must be a dedicated account session of at least 32 characters when the cloud worker is enabled.")
        if worker_account_token and worker_account_token in {*secrets.values(), worker_token}:
            errors.append("VOSI_CLOUD_WORKER_ACCOUNT_TOKEN must be different from every API, identity, and worker secret.")
        worker_id = env.get("VOSI_CLOUD_WORKER_ID", "browser-worker-1").strip()
        if not worker_id or len(worker_id) > 80:
            errors.append("VOSI_CLOUD_WORKER_ID must contain between 1 and 80 characters.")

    from local_model import providers_from_env
    local_providers = providers_from_env(env)
    local_only_requested = str(env.get("VOSI_LOCAL_ONLY", "")).strip().lower() in {"1", "true", "yes", "on"}
    if not (local_only_requested and local_providers):
        provider_key = env.get("OPENAI_API_KEY", "").strip()
        if not _present_real_value(provider_key):
            errors.append("OPENAI_API_KEY must contain a configured provider credential.")
        if not _https_url(env.get("OPENAI_BASE_URL", "").strip(), allow_path=True):
            errors.append("OPENAI_BASE_URL must use HTTPS and contain a valid host.")
        if not _present_real_value(env.get("VOSI_MODEL", "")):
            errors.append("VOSI_MODEL must be configured.")

    smtp_required = ("VOSI_SMTP_HOST", "VOSI_SMTP_USERNAME", "VOSI_SMTP_PASSWORD", "VOSI_SMTP_FROM")
    for key in smtp_required:
        if not _present_real_value(env.get(key, "")):
            errors.append(f"{key} must be configured for account verification email.")
    try:
        smtp_port = int(env.get("VOSI_SMTP_PORT", ""))
        if not 1 <= smtp_port <= 65535:
            raise ValueError
    except (TypeError, ValueError):
        errors.append("VOSI_SMTP_PORT must be an integer between 1 and 65535.")

    origins = [origin.strip() for origin in env.get("VOSI_CORS_ORIGINS", "").split(",") if origin.strip()]
    if not origins:
        errors.append("VOSI_CORS_ORIGINS must contain at least one explicit trusted origin.")
    for origin in origins:
        if origin == "*" or (origin not in _NATIVE_ORIGINS and not _https_url(origin, allow_path=False)):
            errors.append("VOSI_CORS_ORIGINS contains an invalid or non-HTTPS origin.")
            break

    return errors


def load_preflight_environment(environ: dict[str, str] | None = None, env_file: str | Path | None = None) -> dict[str, str]:
    """Read backend/.env, then let explicitly exported process values take precedence."""
    path = Path(env_file) if env_file is not None else Path(__file__).resolve().with_name(".env")
    file_values = {
        key: str(value)
        for key, value in dotenv_values(path).items()
        if value is not None
    }
    process_values = os.environ if environ is None else environ
    file_values.update({key: str(value) for key, value in process_values.items()})
    return file_values


def main() -> int:
    errors = validate_environment(load_preflight_environment())
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print("Production configuration preflight passed. Secret values were not displayed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
