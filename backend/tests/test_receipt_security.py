from __future__ import annotations

import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from receipt_security import (
    ReceiptVerificationError,
    arguments_sha256,
    sign_receipt,
    validate_public_key_pem,
    verify_receipt,
)


def key_pair():
    private = ec.generate_private_key(ec.SECP256R1())
    private_pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    public_pem = private.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return private_pem, public_pem


def valid_receipt(private_pem, now=None):
    now = int(time.time()) if now is None else now
    arguments = {"app": "notepad"}
    payload = {
        "version": 1,
        "receipt_id": "receipt-unique-0001",
        "account_id": "account-a",
        "device_id": "device-a",
        "task_id": "task-a",
        "step_id": "step-a",
        "claim_attempt": 1,
        "capability": "device.app.launch",
        "args_sha256": arguments_sha256(arguments),
        "success": True,
        "verified": True,
        "issued_at": now,
        "expires_at": now + 120,
        "evidence": {"process_name": "notepad.exe"},
    }
    return sign_receipt(payload, private_pem)


def test_valid_device_receipt_is_accepted():
    private, public = key_pair()
    receipt = valid_receipt(private, 1000)
    verify_receipt(receipt, public, {
        "account_id": "account-a", "device_id": "device-a",
        "task_id": "task-a", "step_id": "step-a",
        "claim_attempt": 1,
        "capability": "device.app.launch",
        "args_sha256": arguments_sha256({"app": "notepad"}),
    }, now=1050)


def test_tampered_receipt_is_rejected():
    private, public = key_pair()
    receipt = valid_receipt(private, 1000)
    receipt["evidence"] = {"process_name": "evil.exe"}
    with pytest.raises(ReceiptVerificationError):
        verify_receipt(receipt, public, {
            "account_id": "account-a", "device_id": "device-a",
            "task_id": "task-a", "step_id": "step-a", "claim_attempt": 1,
            "capability": "device.app.launch",
            "args_sha256": arguments_sha256({"app": "notepad"}),
        }, now=1050)


def test_wrong_device_or_account_is_rejected():
    private, public = key_pair()
    receipt = valid_receipt(private, 1000)
    expected = {
        "account_id": "account-b", "device_id": "device-a",
        "task_id": "task-a", "step_id": "step-a",
        "claim_attempt": 1,
        "capability": "device.app.launch",
        "args_sha256": arguments_sha256({"app": "notepad"}),
    }
    with pytest.raises(ReceiptVerificationError):
        verify_receipt(receipt, public, expected, now=1050)


def test_expired_receipt_is_rejected():
    private, public = key_pair()
    receipt = valid_receipt(private, 1000)
    with pytest.raises(ReceiptVerificationError):
        verify_receipt(receipt, public, {
            "account_id": "account-a", "device_id": "device-a",
            "task_id": "task-a", "step_id": "step-a", "claim_attempt": 1,
            "capability": "device.app.launch",
            "args_sha256": arguments_sha256({"app": "notepad"}),
        }, now=1200)


def test_non_p256_key_is_rejected():
    private = ec.generate_private_key(ec.SECP384R1())
    pem = private.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    with pytest.raises(ReceiptVerificationError):
        validate_public_key_pem(pem)


def test_invalid_signature_is_rejected():
    private, public = key_pair()
    receipt = valid_receipt(private, 1000)
    receipt["signature"] = "bm90LWEtdmFsaWQtc2lnbmF0dXJl"
    with pytest.raises(ReceiptVerificationError):
        verify_receipt(receipt, public, {
            "account_id": "account-a", "device_id": "device-a",
            "task_id": "task-a", "step_id": "step-a", "claim_attempt": 1,
            "capability": "device.app.launch",
            "args_sha256": arguments_sha256({"app": "notepad"}),
        }, now=1050)



def test_receipt_rejects_wrong_device_task_step_capability_and_arguments():
    private, public = key_pair()
    receipt = valid_receipt(private)
    expected = {
        "account_id": "account-a",
        "device_id": "device-a",
        "task_id": "task-a",
        "step_id": "step-a",
        "claim_attempt": 1,
        "capability": "device.app.launch",
        "args_sha256": arguments_sha256({"app": "notepad"}),
    }
    for field, wrong_value in (
        ("device_id", "device-b"),
        ("task_id", "task-b"),
        ("step_id", "step-b"),
        ("claim_attempt", 2),
        ("capability", "device.browser.open_url"),
        ("args_sha256", arguments_sha256({"app": "calculator"})),
    ):
        mismatch = dict(expected)
        mismatch[field] = wrong_value
        with pytest.raises(ReceiptVerificationError):
            verify_receipt(receipt, public, mismatch)



def test_successful_but_not_independently_verified_receipt_is_still_signed():
    private, public = key_pair()
    signed = valid_receipt(private)
    payload = {key: value for key, value in signed.items() if key != "signature"}
    payload["verified"] = False
    unverified_receipt = sign_receipt(payload, private)
    verify_receipt(unverified_receipt, public, {
        "account_id": "account-a",
        "device_id": "device-a",
        "task_id": "task-a",
        "step_id": "step-a",
        "claim_attempt": 1,
        "capability": "device.app.launch",
        "args_sha256": arguments_sha256({"app": "notepad"}),
        "verified": False,
    })



def test_receipt_rejects_extra_fields_and_boolean_version():
    private, public = key_pair()
    receipt = valid_receipt(private)
    context = {
        "account_id": "account-a", "device_id": "device-a",
        "task_id": "task-a", "step_id": "step-a", "claim_attempt": 1,
        "capability": "device.app.launch",
        "args_sha256": arguments_sha256({"app": "notepad"}),
    }
    with pytest.raises(ReceiptVerificationError):
        verify_receipt(dict(receipt, debug="unexpected"), public, context)
    with pytest.raises(ReceiptVerificationError):
        verify_receipt(dict(receipt, version=True), public, context)


def test_expected_context_must_be_complete():
    private, public = key_pair()
    with pytest.raises(ReceiptVerificationError):
        verify_receipt(valid_receipt(private), public, {"device_id": "device-a"})


def test_canonical_json_rejects_non_string_keys_and_invalid_unicode():
    from receipt_security import canonical_json

    with pytest.raises(ReceiptVerificationError):
        canonical_json({"evidence": {1: "invalid key"}})
    with pytest.raises(ReceiptVerificationError):
        canonical_json({"evidence": "\ud800"})



def test_canonical_json_rejects_excessive_nesting_without_leaking_recursion_error():
    from receipt_security import canonical_json

    value = {}
    cursor = value
    for _ in range(1500):
        child = {}
        cursor["child"] = child
        cursor = child
    with pytest.raises(ReceiptVerificationError):
        canonical_json(value)


def test_canonical_json_rejects_cycles_and_excessive_width():
    from receipt_security import canonical_json
    cyclic = {}
    cyclic["self"] = cyclic
    with pytest.raises(ReceiptVerificationError):
        canonical_json(cyclic)
    with pytest.raises(ReceiptVerificationError):
        canonical_json({"items": list(range(20_001))})


def test_canonical_json_rejects_oversized_data_and_unsupported_values():
    from receipt_security import canonical_json
    with pytest.raises(ReceiptVerificationError):
        canonical_json({"text": "x" * (64 * 1024)})
    with pytest.raises(ReceiptVerificationError):
        canonical_json({"value": object()})
    with pytest.raises(ReceiptVerificationError):
        canonical_json({"value": 1 << 300})


def test_receipt_rejects_boolean_expected_claim_attempt():
    private, public = key_pair()
    receipt = valid_receipt(private)
    expected = {
        "account_id": "account-a", "device_id": "device-a",
        "task_id": "task-a", "step_id": "step-a", "claim_attempt": True,
        "capability": "device.app.launch",
        "args_sha256": arguments_sha256({"app": "notepad"}),
    }
    with pytest.raises(ReceiptVerificationError):
        verify_receipt(receipt, public, expected)


@pytest.mark.parametrize("kwargs", [
    {"now": True}, {"max_age_seconds": True}, {"max_age_seconds": 0},
    {"max_age_seconds": 3601}, {"clock_skew_seconds": -1},
    {"clock_skew_seconds": 301}, {"clock_skew_seconds": True},
])
def test_receipt_rejects_invalid_time_policy_parameters(kwargs):
    private, public = key_pair()
    with pytest.raises(ReceiptVerificationError):
        verify_receipt(valid_receipt(private), public, {
            "account_id": "account-a", "device_id": "device-a",
            "task_id": "task-a", "step_id": "step-a", "claim_attempt": 1,
            "capability": "device.app.launch",
            "args_sha256": arguments_sha256({"app": "notepad"}),
        }, **kwargs)


def test_receipt_rejects_noncanonical_or_oversized_signature_text():
    private, public = key_pair()
    receipt = valid_receipt(private)
    receipt["signature"] += " "
    with pytest.raises(ReceiptVerificationError):
        verify_receipt(receipt, public, {
            "account_id": "account-a", "device_id": "device-a",
            "task_id": "task-a", "step_id": "step-a", "claim_attempt": 1,
            "capability": "device.app.launch",
            "args_sha256": arguments_sha256({"app": "notepad"}),
        })
