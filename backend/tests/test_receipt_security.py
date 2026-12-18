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
        "claim_id": "claim-unique-0001",
        "account_id": "account-a",
        "device_id": "device-a",
        "task_id": "task-a",
        "step_id": "step-a",
        "capability": "device.app.launch",
        "args_sha256": arguments_sha256(arguments),
        "success": True,
        "verified": True,
        "issued_at": now,
        "expires_at": now + 120,
        "evidence": {"process_name": "notepad.exe"},
    }
    return sign_receipt(payload, private_pem)



def expected_context(**overrides):
    context = {
        "account_id": "account-a",
        "device_id": "device-a",
        "task_id": "task-a",
        "step_id": "step-a",
        "claim_id": "claim-unique-0001",
        "capability": "device.app.launch",
        "args_sha256": arguments_sha256({"app": "notepad"}),
    }
    context.update(overrides)
    return context
def test_valid_device_receipt_is_accepted():
    private, public = key_pair()
    receipt = valid_receipt(private, 1000)
    verify_receipt(receipt, public, {
        "account_id": "account-a", "device_id": "device-a",
        "task_id": "task-a", "step_id": "step-a", "claim_id": "claim-unique-0001",
        "capability": "device.app.launch",
        "args_sha256": arguments_sha256({"app": "notepad"}),
    }, now=1050)


def test_tampered_receipt_is_rejected():
    private, public = key_pair()
    receipt = valid_receipt(private, 1000)
    receipt["evidence"] = {"process_name": "evil.exe"}
    with pytest.raises(ReceiptVerificationError):
        verify_receipt(receipt, public, expected_context(), now=1050)


def test_wrong_device_or_account_is_rejected():
    private, public = key_pair()
    receipt = valid_receipt(private, 1000)
    expected = {
        "account_id": "account-b", "device_id": "device-a",
        "task_id": "task-a", "step_id": "step-a", "claim_id": "claim-unique-0001",
        "capability": "device.app.launch",
        "args_sha256": arguments_sha256({"app": "notepad"}),
    }
    with pytest.raises(ReceiptVerificationError):
        verify_receipt(receipt, public, expected, now=1050)


def test_expired_receipt_is_rejected():
    private, public = key_pair()
    receipt = valid_receipt(private, 1000)
    with pytest.raises(ReceiptVerificationError):
        verify_receipt(receipt, public, expected_context(), now=1200)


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
        verify_receipt(receipt, public, expected_context(), now=1050)



def test_receipt_rejects_wrong_device_task_step_capability_and_arguments():
    private, public = key_pair()
    receipt = valid_receipt(private)
    expected = {
        "account_id": "account-a",
        "device_id": "device-a",
        "task_id": "task-a",
        "step_id": "step-a",
        "capability": "device.app.launch",
        "args_sha256": arguments_sha256({"app": "notepad"}),
    }
    for field, wrong_value in (
        ("device_id", "device-b"),
        ("claim_id", "claim-other-attempt"),
        ("task_id", "task-b"),
        ("step_id", "step-b"),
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
        "claim_id": "claim-unique-0001",
        "capability": "device.app.launch",
        "args_sha256": arguments_sha256({"app": "notepad"}),
        "verified": False,
    })



def test_receipt_rejects_empty_execution_evidence():
    private, public = key_pair()
    receipt = valid_receipt(private)
    payload = {key: value for key, value in receipt.items() if key != "signature"}
    payload["evidence"] = {}
    empty_evidence_receipt = sign_receipt(payload, private)
    with pytest.raises(ReceiptVerificationError, match="non-empty object"):
        verify_receipt(empty_evidence_receipt, public, expected_context())


def test_receipt_rejects_boolean_version_even_though_true_equals_one():
    private, public = key_pair()
    receipt = valid_receipt(private)
    payload = {key: value for key, value in receipt.items() if key != "signature"}
    payload["version"] = True
    malformed_receipt = sign_receipt(payload, private)
    with pytest.raises(ReceiptVerificationError, match="version"):
        verify_receipt(malformed_receipt, public, expected_context())
def test_receipt_rejects_unsupported_version_one_fields():
    private, public = key_pair()
    receipt = valid_receipt(private)
    payload = {key: value for key, value in receipt.items() if key != "signature"}
    payload["unreviewed_extension"] = {"execution_success": True}
    extended = sign_receipt(payload, private)

    with pytest.raises(ReceiptVerificationError, match="unsupported fields"):
        verify_receipt(extended, public, expected_context())

def test_receipt_verification_requires_server_claim_bindings():
    private, public = key_pair()
    receipt = valid_receipt(private)
    with pytest.raises(ReceiptVerificationError, match="missing required claim bindings"):
        verify_receipt(receipt, public, {
            "account_id": "account-a",
            "device_id": "device-a",
            "task_id": "task-a",
            "step_id": "step-a",
            "capability": "device.app.launch",
            "args_sha256": arguments_sha256({"app": "notepad"}),
        })


def test_receipt_verification_rejects_empty_active_claim_id():
    private, public = key_pair()
    receipt = valid_receipt(private)
    expected = {
        "account_id": "account-a",
        "device_id": "device-a",
        "task_id": "task-a",
        "step_id": "step-a",
        "claim_id": "",
        "capability": "device.app.launch",
        "args_sha256": arguments_sha256({"app": "notepad"}),
    }
    with pytest.raises(ReceiptVerificationError, match="no active claim ID"):
        verify_receipt(receipt, public, expected)




def test_receipt_signing_rejects_oversized_payload_and_invalid_key_input():
    private, _ = key_pair()
    with pytest.raises(ReceiptVerificationError, match="9 KB"):
        sign_receipt({"evidence": {"payload": "x" * 9500}}, private)
    for invalid_key in (None, "", "x" * 5000):
        with pytest.raises(ReceiptVerificationError, match="signing key"):
            sign_receipt({"evidence": {"ok": True}}, invalid_key)


def test_receipt_verification_rejects_oversized_signature_text():
    private, public = key_pair()
    receipt = valid_receipt(private)
    receipt["signature"] = "A" * 513
    with pytest.raises(ReceiptVerificationError, match="signature"):
        verify_receipt(receipt, public, expected_context())
