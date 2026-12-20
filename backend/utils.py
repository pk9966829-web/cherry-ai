# Utility helpers for CHERRY AI production hardening

import os
import hmac
import hashlib
import json
import logging
from typing import Any, Mapping

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
# Audit log – writes human‑readable entries without exposing secrets.
# The log file lives next to the SQLite DB and is rotated by the host.

AUDIT_LOG_PATH = os.getenv(
    "VOSI_AUDIT_LOG_PATH",
    os.path.join(os.path.dirname(__file__), "..", "vosi_audit.log"),
)

logger = logging.getLogger("vosi_audit")
if not logger.handlers:
    handler = logging.FileHandler(AUDIT_LOG_PATH)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s", datefmt="%Y-%m-%dT%H:%M:%S%z"
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

def audit(event: str, **kwargs: Any) -> None:
    """Write an audit entry.

    The *event* string is a short identifier (e.g. ``device_pair``). ``kwargs``
    contain non‑secret contextual data – identifiers, IPs, timestamps. Secrets
    such as tokens are never logged.
    """
    safe_data = {k: v for k, v in kwargs.items() if "token" not in k.lower()}
    logger.info(f"{event} {json.dumps(safe_data, sort_keys=True)}")

# ---------------------------------------------------------------------------
# Receipt signing
# ---------------------------------------------------------------------------
# A receipt is a JSON‑serialisable mapping that the executor returns.
# ``sign_receipt`` adds an HMAC‑SHA256 signature bound to the server secret.
# The signature is verified by the backend when the receipt is stored.
# ---------------------------------------------------------------------------

def _hmac_key() -> bytes:
    secret = os.getenv("VOSI_HMAC_SECRET")
    if not secret:
        raise RuntimeError("VOSI_HMAC_SECRET environment variable is required for receipt signing")
    return secret.encode("utf-8")

def sign_receipt(receipt: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return a copy of *receipt* with an added ``signature`` field.

    The signature is ``HMAC(secret, JSON_canonical(receipt))`` where the JSON
    string uses ``sort_keys=True`` and ``separators=(',', ':')`` to guarantee a
    deterministic representation.
    """
    # Ensure deterministic representation
    payload = json.dumps(receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    signature = hmac.new(_hmac_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    signed = dict(receipt)
    signed["signature"] = signature
    return signed

def verify_receipt(receipt: Mapping[str, Any]) -> bool:
    """Verify the ``signature`` field of a receipt.

    Returns ``True`` if the signature matches, ``False`` otherwise.
    """
    signature = receipt.get("signature")
    if not signature:
        return False
    # Remove signature before recomputing
    receipt_copy = {k: v for k, v in receipt.items() if k != "signature"}
    expected = sign_receipt(receipt_copy)["signature"]
    return hmac.compare_digest(signature, expected)
