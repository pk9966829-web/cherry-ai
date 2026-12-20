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
    if not isinstance(value, Mapping):
        raise ReceiptVerificationError("Receipt must be a JSON object.")
    try:
        stack: list[Any] = [value]
        visited: set[int] = set()
        while stack:
            item = stack.pop()
            if isinstance(item, Mapping):
                identity = id(item)
                if identity in visited:
                    continue
                visited.add(identity)
                if any(not isinstance(key, str) for key in item):
                    raise TypeError("JSON object keys must be strings.")
                stack.extend(item.values())
            elif isinstance(item, (list, tuple)):
                identity = id(item)
                if identity in visited:
                    continue
                visited.add(identity)
                stack.extend(item)
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError, OverflowError) as exc:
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
    if "signature" in payload:
        raise ReceiptVerificationError("Receipt payload must not contain a signature yet.")
    try:
        key = serialization.load_pem_private_key(private_key_pem.encode("ascii"), password=None)
    except (ValueError, TypeError, UnicodeError) as exc:
        raise ReceiptVerificationError("The device signing key is invalid.") from exc
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ReceiptVerificationError("Only ECDSA P-256 device keys are accepted.")
    signature = key.sign(canonical_json(payload), ec.ECDSA(hashes.SHA256()))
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

    expected should include account_id, device_id, task_id, step_id, claim_attempt,
    capability, and args_sha256. Raises ReceiptVerificationError on any failure.
    """
    required = {
        "version", "receipt_id", "account_id", "device_id", "task_id", "step_id",
        "claim_attempt", "capability", "args_sha256", "success", "verified", "issued_at",
        "expires_at", "evidence", "signature",
    }
    expected_fields = {
        "account_id", "device_id", "task_id", "step_id", "claim_attempt",
        "capability", "args_sha256",
    }
    if not isinstance(receipt, Mapping):
        raise ReceiptVerificationError("Execution receipt must be a JSON object.")
    if set(receipt) != required:
        raise ReceiptVerificationError("Execution receipt fields are incomplete or unexpected.")
    encoded = canonical_json(receipt)
    if len(encoded) > 10_000:
        raise ReceiptVerificationError("Execution receipt must be an object under 10 KB.")
    if not isinstance(expected, Mapping) or (
        set(expected) != expected_fields and set(expected) != expected_fields | {"verified"}
    ):
        raise ReceiptVerificationError("Expected execution context is incomplete or malformed.")
    if type(receipt.get("version")) is not int or receipt.get("version") != 1:
        raise ReceiptVerificationError("Unsupported execution receipt version.")
    claim_attempt = receipt.get("claim_attempt")
    if isinstance(claim_attempt, bool) or not isinstance(claim_attempt, int) or claim_attempt < 1:
        raise ReceiptVerificationError("Execution receipt claim attempt is invalid.")
    receipt_id = receipt.get("receipt_id")
    if (not isinstance(receipt_id, str) or not 16 <= len(receipt_id) <= 128
            or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in receipt_id)):
        raise ReceiptVerificationError("Execution receipt ID is invalid.")
    for field, value in expected.items():
        if receipt.get(field) != value:
            raise ReceiptVerificationError(f"Execution receipt {field} does not match the active claim.")
    if receipt.get("success") is not True:
        raise ReceiptVerificationError("Only successful execution receipts can complete a step.")
    if not isinstance(receipt.get("verified"), bool):
        raise ReceiptVerificationError("Execution receipt verification flag is invalid.")
    if not isinstance(receipt.get("evidence"), dict):
        raise ReceiptVerificationError("Execution receipt evidence must be an object.")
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
    if not isinstance(signature_text, str) or not signature_text:
        raise ReceiptVerificationError("Execution receipt signature is missing.")
    try:
        signature = base64.b64decode(signature_text, validate=True)
        key = load_p256_public_key(public_key_pem)
        payload = {key: value for key, value in receipt.items() if key != "signature"}
        key.verify(signature, canonical_json(payload), ec.ECDSA(hashes.SHA256()))
    except (ValueError, TypeError, InvalidSignature) as exc:
        raise ReceiptVerificationError("Execution receipt signature is invalid.") from exc
