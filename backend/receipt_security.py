"""Cryptographic execution receipt primitives for CHERRY AI devices.

Receipts use ECDSA P-256 / SHA-256. Private keys remain on the executing device;
the backend stores only the registered public key.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import time
from typing import Any, Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


class ReceiptVerificationError(ValueError):
    """Raised when an execution receipt is invalid or outside its trust scope."""


_MAX_CANONICAL_BYTES = 64 * 1024
_MAX_JSON_DEPTH = 32
_MAX_JSON_NODES = 20_000
_MAX_INTEGER_BITS = 256
_HEX_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_SIGNATURE_TEXT = re.compile(r"^[A-Za-z0-9+/]+={0,2}$")


def canonical_json(value: Mapping[str, Any]) -> bytes:
    """Serialize a bounded JSON mapping deterministically for hashing/signatures."""
    if not isinstance(value, Mapping):
        raise ReceiptVerificationError("Receipt must be a JSON object.")
    try:
        # Explicit enter/exit markers detect cycles while allowing shared,
        # acyclic sub-objects. Bound work before invoking the recursive encoder.
        stack: list[tuple[Any, int, bool]] = [(value, 1, False)]
        active: set[int] = set()
        nodes = 0
        while stack:
            item, depth, leaving = stack.pop()
            if leaving:
                active.remove(id(item))
                continue
            nodes += 1
            if nodes > _MAX_JSON_NODES or depth > _MAX_JSON_DEPTH:
                raise ValueError("JSON structure exceeds canonicalization limits.")
            if isinstance(item, str):
                item.encode("utf-8", errors="strict")
            elif item is None or isinstance(item, bool):
                continue
            elif isinstance(item, int):
                if item.bit_length() > _MAX_INTEGER_BITS:
                    raise ValueError("JSON integer exceeds canonicalization limits.")
            elif isinstance(item, float):
                if not __import__("math").isfinite(item):
                    raise ValueError("Non-finite JSON number.")
            elif isinstance(item, Mapping):
                identity = id(item)
                if identity in active:
                    raise ValueError("Cyclic JSON object.")
                active.add(identity)
                stack.append((item, depth, True))
                for key, child in item.items():
                    if not isinstance(key, str):
                        raise TypeError("JSON object keys must be strings.")
                    key.encode("utf-8", errors="strict")
                    stack.append((child, depth + 1, False))
            elif isinstance(item, list):
                identity = id(item)
                if identity in active:
                    raise ValueError("Cyclic JSON array.")
                active.add(identity)
                stack.append((item, depth, True))
                stack.extend((child, depth + 1, False) for child in item)
            else:
                raise TypeError("Unsupported JSON value.")
        encoded = json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8", errors="strict")
        if len(encoded) > _MAX_CANONICAL_BYTES:
            raise ValueError("Canonical JSON exceeds the size limit.")
        return encoded
    except (TypeError, ValueError, UnicodeError, RecursionError, OverflowError) as exc:
        raise ReceiptVerificationError("Receipt contains invalid or excessive JSON data.") from exc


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
    if not isinstance(payload, Mapping) or "signature" in payload:
        raise ReceiptVerificationError("Receipt payload must be an unsigned JSON object.")
    if not isinstance(private_key_pem, str) or not 100 <= len(private_key_pem) <= 8192:
        raise ReceiptVerificationError("The device signing key is invalid.")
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
    allow_expired: bool = False,
) -> None:
    """Verify signature and context; expiry bypass is reserved for exact committed replays."""
    required = {
        "version", "receipt_id", "account_id", "device_id", "task_id", "step_id",
        "claim_attempt", "capability", "args_sha256", "success", "verified", "issued_at",
        "expires_at", "evidence", "signature",
    }
    expected_fields = {
        "account_id", "device_id", "task_id", "step_id", "claim_attempt",
        "capability", "args_sha256",
    }
    if not isinstance(receipt, Mapping) or set(receipt) != required:
        raise ReceiptVerificationError("Execution receipt fields are incomplete or unexpected.")
    encoded = canonical_json(receipt)
    if len(encoded) > 10_000:
        raise ReceiptVerificationError("Execution receipt must be an object under 10 KB.")
    if not isinstance(expected, Mapping) or (
        set(expected) != expected_fields and set(expected) != expected_fields | {"verified"}
    ):
        raise ReceiptVerificationError("Expected execution context is incomplete or malformed.")

    if type(receipt.get("version")) is not int or receipt["version"] != 1:
        raise ReceiptVerificationError("Unsupported execution receipt version.")
    claim_attempt = receipt.get("claim_attempt")
    if type(claim_attempt) is not int or not 1 <= claim_attempt <= 2_147_483_647:
        raise ReceiptVerificationError("Execution receipt claim attempt is invalid.")

    string_bounds = {
        "receipt_id": (16, 128), "account_id": (0, 128), "device_id": (1, 128),
        "task_id": (1, 128), "step_id": (1, 128), "capability": (1, 100),
        "args_sha256": (64, 64),
    }
    for field, (minimum, maximum) in string_bounds.items():
        value = receipt.get(field)
        if not isinstance(value, str) or not minimum <= len(value) <= maximum:
            raise ReceiptVerificationError(f"Execution receipt {field} is invalid.")
        if any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value):
            raise ReceiptVerificationError(f"Execution receipt {field} contains control characters.")
    if not _HEX_DIGEST.fullmatch(receipt["args_sha256"]):
        raise ReceiptVerificationError("Execution receipt argument digest is malformed.")

    for field, value in expected.items():
        if field == "claim_attempt":
            if type(value) is not int:
                raise ReceiptVerificationError("Expected claim attempt must be an integer.")
        elif field == "verified":
            if not isinstance(value, bool):
                raise ReceiptVerificationError("Expected verification flag must be boolean.")
        elif not isinstance(value, str):
            raise ReceiptVerificationError(f"Expected execution context {field} must be text.")
        if receipt.get(field) != value:
            raise ReceiptVerificationError(f"Execution receipt {field} does not match the active claim.")

    if receipt.get("success") is not True:
        raise ReceiptVerificationError("Only successful execution receipts can complete a step.")
    if not isinstance(receipt.get("verified"), bool):
        raise ReceiptVerificationError("Execution receipt verification flag is invalid.")
    if not isinstance(receipt.get("evidence"), dict):
        raise ReceiptVerificationError("Execution receipt evidence must be an object.")

    issued_at, expires_at = receipt.get("issued_at"), receipt.get("expires_at")
    if type(issued_at) is not int or not 0 < issued_at <= 2**63 - 1:
        raise ReceiptVerificationError("Execution receipt issue time is invalid.")
    if type(expires_at) is not int or not 0 < expires_at <= 2**63 - 1:
        raise ReceiptVerificationError("Execution receipt expiry is invalid.")
    if type(max_age_seconds) is not int or not 1 <= max_age_seconds <= 3600:
        raise ReceiptVerificationError("Receipt maximum age configuration is invalid.")
    if type(clock_skew_seconds) is not int or not 0 <= clock_skew_seconds <= 300:
        raise ReceiptVerificationError("Receipt clock-skew configuration is invalid.")
    if type(allow_expired) is not bool:
        raise ReceiptVerificationError("Receipt expiry override must be boolean.")
    if now is not None and type(now) is not int:
        raise ReceiptVerificationError("Receipt verification time must be an integer.")
    current = int(time.time()) if now is None else now
    if issued_at > current + clock_skew_seconds:
        raise ReceiptVerificationError("Execution receipt issue time is in the future.")
    if expires_at <= issued_at or expires_at - issued_at > max_age_seconds:
        raise ReceiptVerificationError("Execution receipt has an invalid lifetime.")
    if not allow_expired and expires_at <= current:
        raise ReceiptVerificationError("Execution receipt has expired or has an invalid lifetime.")
    if not allow_expired and current - issued_at > max_age_seconds:
        raise ReceiptVerificationError("Execution receipt is too old.")

    signature_text = receipt.get("signature")
    if (not isinstance(signature_text, str) or len(signature_text) > 128
            or not _SIGNATURE_TEXT.fullmatch(signature_text)):
        raise ReceiptVerificationError("Execution receipt signature is malformed.")
    try:
        signature = base64.b64decode(signature_text, validate=True)
        if not 64 <= len(signature) <= 80 or base64.b64encode(signature).decode("ascii") != signature_text:
            raise ValueError("Non-canonical ECDSA signature encoding.")
        key = load_p256_public_key(public_key_pem)
        payload = {name: value for name, value in receipt.items() if name != "signature"}
        key.verify(signature, canonical_json(payload), ec.ECDSA(hashes.SHA256()))
    except (ValueError, TypeError, InvalidSignature, UnicodeError) as exc:
        raise ReceiptVerificationError("Execution receipt signature is invalid.") from exc
