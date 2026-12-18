from __future__ import annotations

import pytest

from device_registry import DeviceRegistry
from agent_runtime import AgentRuntimeError


def test_paired_device_can_refresh_its_own_platform_capabilities(tmp_path):
    registry = DeviceRegistry(tmp_path / "devices.db")
    pairing = registry.create_pairing("desktop", "CHERRY AI desktop")
    paired = registry.complete_pairing(pairing["pairing_code"], ["screen.observe"])

    updated = registry.update_capabilities(
        paired["device_id"], paired["device_token"],
        ["screen.observe", "screen.capture_ocr", "screen.inspect_elements", "device.ui.click_element"],
    )

    assert updated["updated"] is True
    assert updated["capabilities"] == [
        "device.ui.click_element", "screen.capture_ocr",
        "screen.inspect_elements", "screen.observe",
    ]
    authenticated = registry.authenticate(paired["device_token"])
    assert set(authenticated["capabilities"]) == set(updated["capabilities"])


def test_capability_refresh_rejects_other_device_tokens_and_wrong_platform(tmp_path):
    registry = DeviceRegistry(tmp_path / "devices.db")
    first = registry.create_pairing("desktop", "Desktop")
    paired_first = registry.complete_pairing(first["pairing_code"], ["screen.observe"])
    second = registry.create_pairing("android", "Phone")
    paired_second = registry.complete_pairing(second["pairing_code"], ["device.volume.set"])

    with pytest.raises(AgentRuntimeError, match="does not belong"):
        registry.update_capabilities(paired_first["device_id"], paired_second["device_token"], ["screen.observe"])
    with pytest.raises(AgentRuntimeError, match="not supported"):
        registry.update_capabilities(paired_second["device_id"], paired_second["device_token"], ["screen.capture_ocr"])


def test_capability_refresh_rejects_unknown_or_duplicate_capabilities(tmp_path):
    registry = DeviceRegistry(tmp_path / "devices.db")
    pairing = registry.create_pairing("desktop", "Desktop")
    paired = registry.complete_pairing(pairing["pairing_code"], ["screen.observe"])

    with pytest.raises(AgentRuntimeError, match="not supported"):
        registry.update_capabilities(paired["device_id"], paired["device_token"], ["not.a.real.capability"])
    with pytest.raises(AgentRuntimeError, match="unique"):
        registry.update_capabilities(paired["device_id"], paired["device_token"], ["screen.observe", "screen.observe"])



def test_legacy_registry_migrates_and_registers_device_signing_key(tmp_path):
    import sqlite3
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    database_path = tmp_path / "legacy-devices.db"
    with sqlite3.connect(database_path) as db:
        db.execute("""
            CREATE TABLE device_pairings (
                pairing_id TEXT PRIMARY KEY,
                code_hash TEXT NOT NULL UNIQUE,
                platform TEXT NOT NULL,
                label TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                consumed_at TEXT
            )
        """)
        db.execute("""
            CREATE TABLE paired_devices (
                device_id TEXT PRIMARY KEY,
                platform TEXT NOT NULL,
                label TEXT NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                capabilities_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_seen_at TEXT,
                revoked_at TEXT
            )
        """)

    private_key = ec.generate_private_key(ec.SECP256R1())
    public_key_pem = private_key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")

    registry = DeviceRegistry(database_path)
    pairing = registry.create_pairing("desktop", "CHERRY AI migrated desktop")
    paired = registry.complete_pairing(
        pairing["pairing_code"], ["screen.observe"], public_key_pem
    )
    authenticated = registry.authenticate(paired["device_token"])

    assert authenticated["device_id"] == paired["device_id"]
    assert authenticated["public_key_pem"] == public_key_pem


def test_pairing_rejects_invalid_signing_key_without_consuming_pairing_code(tmp_path):
    registry = DeviceRegistry(tmp_path / "devices.db")
    pairing = registry.create_pairing("desktop", "CHERRY AI desktop")

    with pytest.raises(AgentRuntimeError, match="public key|P-256|invalid"):
        registry.complete_pairing(
            pairing["pairing_code"], ["screen.observe"], "not-a-valid-pem-public-key"
        )

    # A malformed key must not consume the one-time code; the client can retry
    # with a freshly generated valid key without requesting another code.
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    private_key = ec.generate_private_key(ec.SECP256R1())
    public_key = private_key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    paired = registry.complete_pairing(pairing["pairing_code"], ["screen.observe"], public_key)
    assert registry.authenticate(paired["device_token"])["public_key_pem"] == public_key



def test_device_auth_rejects_missing_and_oversized_tokens_before_lookup(tmp_path):
    registry = DeviceRegistry(tmp_path / "devices.db")
    for token in (None, "", "x" * 10000, "short"):
        with pytest.raises(AgentRuntimeError, match="bearer token"):
            registry.authenticate(token)


def test_pairing_code_expiry_is_rechecked_when_consuming(tmp_path):
    import sqlite3
    from datetime import datetime, timedelta, timezone

    database_path = tmp_path / "devices.db"
    registry = DeviceRegistry(database_path)
    pairing = registry.create_pairing("desktop", "CHERRY AI desktop")
    expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    with sqlite3.connect(database_path) as db:
        db.execute(
            "UPDATE device_pairings SET expires_at = ? WHERE pairing_id = ?",
            (expired, pairing["pairing_id"]),
        )
    with pytest.raises(AgentRuntimeError, match="Invalid or expired pairing code"):
        registry.complete_pairing(pairing["pairing_code"], ["screen.observe"])
    with sqlite3.connect(database_path) as db:
        row = db.execute(
            "SELECT consumed_at FROM device_pairings WHERE pairing_id = ?",
            (pairing["pairing_id"],),
        ).fetchone()
    assert row[0] is None


def test_pairing_registry_evicts_oldest_pending_code_at_capacity(tmp_path, monkeypatch):
    import device_registry as registry_module

    monkeypatch.setattr(registry_module, "MAX_PENDING_PAIRINGS", 2)
    registry = DeviceRegistry(tmp_path / "pairing-cap.db")
    first = registry.create_pairing("desktop", "First")
    second = registry.create_pairing("desktop", "Second")
    third = registry.create_pairing("desktop", "Third")

    with pytest.raises(AgentRuntimeError, match="Invalid or expired"):
        registry.complete_pairing(first["pairing_code"], ["screen.observe"])
    assert registry.complete_pairing(second["pairing_code"], ["screen.observe"])["label"] == "Second"
    assert registry.complete_pairing(third["pairing_code"], ["screen.observe"])["label"] == "Third"


def test_pairing_and_capability_inputs_reject_wrong_types_and_oversized_values(tmp_path):
    registry = DeviceRegistry(tmp_path / "strict-inputs.db")
    with pytest.raises(AgentRuntimeError, match="Platform"):
        registry.create_pairing([], "Desktop")
    with pytest.raises(AgentRuntimeError, match="label"):
        registry.create_pairing("desktop", {"label": "not text"})
    pairing = registry.create_pairing("desktop", "Desktop")
    for capabilities in ([""], ["x" * 101], [None]):
        with pytest.raises(AgentRuntimeError, match="Capabilities"):
            registry.complete_pairing(pairing["pairing_code"], capabilities)
    paired = registry.complete_pairing(pairing["pairing_code"], ["screen.observe"])
    for capabilities in ([""], ["x" * 101], [None]):
        with pytest.raises(AgentRuntimeError, match="Capabilities"):
            registry.update_capabilities(paired["device_id"], paired["device_token"], capabilities)
