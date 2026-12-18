"""Cryptographic execution receipt primitives for CHERRY AI devices.

Receipts use ECDSA P-256 / SHA-256. Private keys remain on the executing device;
the backend stores only the registered public key.
"""
from __future__ import annotations

import base64
import hashlib
import json
import time
from typing import Any, Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


class ReceiptVerificationError(ValueError):
    """Raised when an execution receipt is invalid or outside its trust scope."""


def canonical_json(value: Mapping[str, Any]) -> bytes:
    """Serialize a JSON mapping deterministically for hashing and signatures."""
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ReceiptVerificationError("Receipt contains non-canonical JSON values.") from exc


def arguments_sha256(arguments: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(arguments)).hexdigest()


def load_p256_public_key(public_key_pem: str):
    if not isinstance(public_key_pem, str) or not 100 <= len(public_key_pem) <= 4096:
        raise ReceiptVerificationError("A registered P-256 public key is required.")
    try:
        key = serialization.load_pem_public_key(public_key_pem.encode("ascii"))
    except (ValueError, TypeError, UnicodeError) as exc:
        raise ReceiptVerificationError("The registered device public key is invalid.") from exc
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ReceiptVerificationError("Only ECDSA P-256 device keys are accepted.")
    return key


def validate_public_key_pem(public_key_pem: str) -> str:
    """Validate and normalize a PEM public key before device registration."""
    key = load_p256_public_key(public_key_pem)
    return key.public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")


def sign_receipt(payload: Mapping[str, Any], private_key_pem: str) -> dict[str, Any]:
    """Sign a receipt payload with a device-held P-256 private key."""
    if not isinstance(payload, Mapping):
        raise ReceiptVerificationError("Receipt payload must be an object.")
    if "signature" in payload:
        raise ReceiptVerificationError("Receipt payload must not contain a signature yet.")
    if not isinstance(private_key_pem, str) or not 100 <= len(private_key_pem) <= 4096:
        raise ReceiptVerificationError("The device signing key is invalid.")
    payload_bytes = canonical_json(payload)
    if len(payload_bytes) > 9000:
        raise ReceiptVerificationError("Receipt signing payload exceeds the 9 KB limit.")
    try:
        key = serialization.load_pem_private_key(private_key_pem.encode("ascii"), password=None)
    except (ValueError, TypeError, UnicodeError) as exc:
        raise ReceiptVerificationError("The device signing key is invalid.") from exc
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ReceiptVerificationError("Only ECDSA P-256 device keys are accepted.")
    signature = key.sign(payload_bytes, ec.ECDSA(hashes.SHA256()))
    return {**dict(payload), "signature": base64.b64encode(signature).decode("ascii")}


def verify_receipt(
    receipt: Mapping[str, Any],
    public_key_pem: str,
    expected: Mapping[str, Any],
    *,
    now: int | None = None,
    max_age_seconds: int = 300,
    clock_skew_seconds: int = 30,
) -> None:
    """Verify signature, freshness, and exact server-known execution context.

    expected should include account_id, device_id, task_id, step_id, capability,
    and args_sha256. Raises ReceiptVerificationError on any failure.
    """
    if not isinstance(expected, Mapping):
        raise ReceiptVerificationError("Expected execution context must be an object.")
    expected_required = {
        "account_id", "device_id", "task_id", "step_id", "claim_id",
        "capability", "args_sha256",
    }
    if not expected_required.issubset(expected):
        raise ReceiptVerificationError("Expected execution context is missing required claim bindings.")
    if not isinstance(expected.get("claim_id"), str) or not expected["claim_id"]:
        raise ReceiptVerificationError("Expected execution context has no active claim ID.")
    if not isinstance(receipt, Mapping) or len(canonical_json(receipt)) > 10_000:
        raise ReceiptVerificationError("Execution receipt must be an object under 10 KB.")
    required = {
        "version", "receipt_id", "account_id", "device_id", "task_id", "step_id", "claim_id",
        "capability", "args_sha256", "success", "verified", "issued_at",
        "expires_at", "evidence", "signature",
    }
    if set(receipt) != required:
        missing = required.difference(receipt)
        if missing:
            raise ReceiptVerificationError("Execution receipt is missing required fields.")
        raise ReceiptVerificationError("Execution receipt contains unsupported fields for version 1.")
    version = receipt.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version != 1:
        raise ReceiptVerificationError("Unsupported execution receipt version.")
    receipt_id = receipt.get("receipt_id")
    if not isinstance(receipt_id, str) or not 16 <= len(receipt_id) <= 128:
        raise ReceiptVerificationError("Execution receipt ID is invalid.")
    for field, value in expected.items():
        if receipt.get(field) != value:
            raise ReceiptVerificationError(f"Execution receipt {field} does not match the active claim.")
    if receipt.get("success") is not True:
        raise ReceiptVerificationError("Only successful execution receipts can complete a step.")
    if not isinstance(receipt.get("verified"), bool):
        raise ReceiptVerificationError("Execution receipt verification flag is invalid.")
    evidence = receipt.get("evidence")
    if not isinstance(evidence, dict) or not evidence:
        raise ReceiptVerificationError("Execution receipt evidence must be a non-empty object.")
    issued_at, expires_at = receipt.get("issued_at"), receipt.get("expires_at")
    if isinstance(issued_at, bool) or not isinstance(issued_at, int):
        raise ReceiptVerificationError("Execution receipt issue time is invalid.")
    if isinstance(expires_at, bool) or not isinstance(expires_at, int):
        raise ReceiptVerificationError("Execution receipt expiry is invalid.")
    current = int(time.time()) if now is None else int(now)
    if issued_at > current + clock_skew_seconds:
        raise ReceiptVerificationError("Execution receipt issue time is in the future.")
    if expires_at <= current or expires_at <= issued_at or expires_at - issued_at > max_age_seconds:
        raise ReceiptVerificationError("Execution receipt has expired or has an invalid lifetime.")
    if current - issued_at > max_age_seconds:
        raise ReceiptVerificationError("Execution receipt is too old.")
    signature_text = receipt.get("signature")
    if not isinstance(signature_text, str) or not signature_text or len(signature_text) > 512:
        raise ReceiptVerificationError("Execution receipt signature is missing.")
    try:
        signature = base64.b64decode(signature_text, validate=True)
        key = load_p256_public_key(public_key_pem)
        payload = {key: value for key, value in receipt.items() if key != "signature"}
        key.verify(signature, canonical_json(payload), ec.ECDSA(hashes.SHA256()))
    except (ValueError, TypeError, InvalidSignature) as exc:
        raise ReceiptVerificationError("Execution receipt signature is invalid.") from exc
