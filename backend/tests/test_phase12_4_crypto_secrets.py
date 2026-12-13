"""Phase 12.4 regressions for cryptographic envelope validation and secret boundaries."""

import base64

import pytest
from fastapi import HTTPException

import identity_api


def _valid_envelope():
    return {
        "version": 1,
        "algorithm": "AES-256-GCM",
        "nonce": base64.b64encode(b"n" * 12).decode("ascii"),
        "ciphertext": base64.b64encode(b"c" * 32).decode("ascii"),
        "key_id": "profile-key-v1",
    }


def test_valid_encrypted_profile_envelope_is_preserved_opaquely():
    envelope = _valid_envelope()
    assert identity_api._validate_encrypted_profile_envelope(envelope) == envelope


@pytest.mark.parametrize(
    "mutation",
    [
        lambda value: value.update(version=True),
        lambda value: value.update(version=2),
        lambda value: value.update(algorithm="AES-128-CBC"),
        lambda value: value.update(nonce="not-base64!"),
        lambda value: value.update(ciphertext="***"),
        lambda value: value.update(nonce=base64.b64encode(b"short").decode("ascii")),
        lambda value: value.update(ciphertext=base64.b64encode(b"tiny").decode("ascii")),
        lambda value: value.update(key_id=""),
        lambda value: value.update(key_id="k" * 81),
        lambda value: value.update(untrusted_secret="must-not-be-stored"),
    ],
)
def test_malformed_or_unsupported_profile_envelopes_are_rejected(mutation):
    envelope = _valid_envelope()
    mutation(envelope)
    with pytest.raises(HTTPException) as error:
        identity_api._validate_encrypted_profile_envelope(envelope)
    assert error.value.status_code == 422


def test_non_string_nonce_and_ciphertext_are_rejected():
    for field in ("nonce", "ciphertext"):
        envelope = _valid_envelope()
        envelope[field] = {"secret": "not-an-encoded-value"}
        with pytest.raises(HTTPException) as error:
            identity_api._validate_encrypted_profile_envelope(envelope)
        assert error.value.status_code == 422


def test_oversized_profile_ciphertext_is_rejected_before_decode():
    envelope = _valid_envelope()
    envelope["ciphertext"] = "A" * 43693
    with pytest.raises(HTTPException) as error:
        identity_api._validate_encrypted_profile_envelope(envelope)
    assert error.value.status_code == 422


def test_unrecognized_nested_metadata_is_rejected_before_persistence():
    envelope = _valid_envelope()
    envelope["metadata"] = float("nan")
    with pytest.raises(HTTPException) as error:
        identity_api._validate_encrypted_profile_envelope(envelope)
    assert error.value.status_code == 422
