import pytest

from device_sync_store import DeviceSyncError, DeviceSyncStore
from device_registry import DeviceRegistry
from identity_store import IdentityStore


def test_change_feed_is_account_scoped_and_ordered(tmp_path):
    store = DeviceSyncStore(tmp_path / "sync.db")
    first = store.publish("account-a", "profile.updated", "profile", "profile:1", {"revision": 1})
    store.publish("account-b", "profile.updated", "profile", "profile:1", {"revision": 1})
    second = store.publish("account-a", "profile.updated", "profile", "profile:2", {"revision": 2})

    page = store.changes("account-a", after=0, limit=1)
    assert [event["cursor"] for event in page["events"]] == [first["cursor"]]
    assert page["has_more"] is True
    next_page = store.changes("account-a", after=page["next_cursor"], limit=10)
    assert [event["cursor"] for event in next_page["events"]] == [second["cursor"]]
    assert store.changes("account-b", after=0)["events"][0]["entity_id"] == "profile"


def test_publish_is_idempotent_and_rejects_key_reuse(tmp_path):
    store = DeviceSyncStore(tmp_path / "sync.db")
    first = store.publish("a", "profile.updated", "profile", "profile:1", {"revision": 1})
    repeated = store.publish("a", "profile.updated", "profile", "profile:1", {"revision": 1})
    assert repeated["cursor"] == first["cursor"]
    with pytest.raises(DeviceSyncError):
        store.publish("a", "profile.updated", "profile", "profile:1", {"revision": 2})


def test_event_schema_rejects_secrets_and_unbounded_payloads(tmp_path):
    store = DeviceSyncStore(tmp_path / "sync.db")
    with pytest.raises(DeviceSyncError):
        store.publish("a", "profile.updated", "profile", "p1",
                      {"revision": 1, "access_token": "never-store"})
    with pytest.raises(DeviceSyncError):
        store.publish("a", "device.linked", "d1", "d1",
                      {"platform": "desktop", "label": "x" * 200})


def test_acknowledgements_are_monotonic_and_bounded_by_feed(tmp_path):
    store = DeviceSyncStore(tmp_path / "sync.db")
    event = store.publish("a", "profile.updated", "profile", "p1", {"revision": 1})
    assert store.acknowledge("a", "device-1", event["cursor"])["acknowledged_cursor"] == event["cursor"]
    with pytest.raises(DeviceSyncError):
        store.acknowledge("a", "device-1", 0)
    with pytest.raises(DeviceSyncError):
        store.acknowledge("a", "device-1", event["cursor"] + 1)


def test_cursor_rejects_bool_and_future_values(tmp_path):
    store = DeviceSyncStore(tmp_path / "sync.db")
    with pytest.raises(DeviceSyncError):
        store.changes("a", True)
    with pytest.raises(DeviceSyncError):
        store.changes("a", 1)


def test_profile_event_contains_revision_not_ciphertext(tmp_path):
    store = DeviceSyncStore(tmp_path / "sync.db")
    event = store.publish("a", "profile.updated", "profile", "p1", {"revision": 7})
    assert event["payload"] == {"revision": 7}
    assert "ciphertext" not in str(event)


def test_identity_mutations_publish_only_metadata_events(tmp_path):
    database = tmp_path / "identity-sync.db"
    identity = IdentityStore(database)
    registry = DeviceRegistry(database)
    sync = DeviceSyncStore(database)
    account, _ = identity.create_account("owner@example.com", "correct-horse-battery", "x" * 32)

    pairing = registry.create_pairing("desktop", "Windows PC")
    paired = registry.complete_pairing(pairing["pairing_code"], [])
    identity.link_device(account["user_id"], paired["device_id"])
    linked = sync.changes(account["user_id"], after=0)
    assert linked["events"][0]["event_type"] == "device.linked"
    assert linked["events"][0]["payload"] == {"label": "Windows PC", "platform": "desktop"}

    identity.put_profile(account["user_id"], 0, {
        "version": 1, "algorithm": "AES-256-GCM", "nonce": "opaque", "ciphertext": "never-in-feed"
    })
    profile = sync.changes(account["user_id"], after=linked["next_cursor"])
    assert profile["events"][0]["event_type"] == "profile.updated"
    assert profile["events"][0]["payload"] == {"revision": 1}
    assert "never-in-feed" not in str(profile)

    identity.revoke_linked_device(account["user_id"], paired["device_id"])
    tombstone = sync.changes(account["user_id"], after=profile["next_cursor"])
    assert tombstone["events"][0]["event_type"] == "device.unlinked"
    assert tombstone["events"][0]["entity_id"] == paired["device_id"]


def test_device_token_authenticates_sync_pull_and_ack_without_account_session(tmp_path, monkeypatch):
    import device_sync_api

    database = tmp_path / "sync-api.db"
    identity = IdentityStore(database)
    registry = DeviceRegistry(database)
    store = DeviceSyncStore(database)
    account, _ = identity.create_account("sync@example.com", "correct-horse-battery", "x" * 32)
    pairing = registry.create_pairing("android", "Android phone")
    paired = registry.complete_pairing(pairing["pairing_code"], [])
    identity.link_device(account["user_id"], paired["device_id"])
    store.publish(account["user_id"], "profile.updated", "profile", "profile:1", {"revision": 1})
    monkeypatch.setattr(device_sync_api, "devices", registry)
    monkeypatch.setattr(device_sync_api, "sync_store", store)

    page = device_sync_api.get_sync_changes(after=0, limit=10, x_vosi_device_token=paired["device_token"])
    assert page["success"] is True
    assert page["account_id"] == account["user_id"]
    assert page["acknowledged_cursor"] == 0
    assert [event["event_type"] for event in page["events"]] == [
        "device.linked", "profile.updated",
    ]
    profile_event = next(event for event in page["events"] if event["event_type"] == "profile.updated")
    assert profile_event["payload"] == {"revision": 1}
    ack = device_sync_api.acknowledge_sync(
        device_sync_api.SyncAcknowledgeRequest(cursor=page["next_cursor"]),
        x_vosi_device_token=paired["device_token"],
    )
    assert ack["acknowledged_cursor"] == page["next_cursor"]


def test_unlinked_or_invalid_device_cannot_read_sync_feed(tmp_path, monkeypatch):
    import device_sync_api
    from fastapi import HTTPException

    database = tmp_path / "sync-api-deny.db"
    identity = IdentityStore(database)
    registry = DeviceRegistry(database)
    store = DeviceSyncStore(database)
    account, _ = identity.create_account("unlinked@example.com", "correct-horse-battery", "x" * 32)
    pairing = registry.create_pairing("desktop", "Unlinked desktop")
    paired = registry.complete_pairing(pairing["pairing_code"], [])
    monkeypatch.setattr(device_sync_api, "devices", registry)
    monkeypatch.setattr(device_sync_api, "sync_store", store)

    with pytest.raises(HTTPException) as unlinked:
        device_sync_api.get_sync_changes(after=0, limit=10, x_vosi_device_token=paired["device_token"])
    assert unlinked.value.status_code == 403
    with pytest.raises(HTTPException) as invalid:
        device_sync_api.get_sync_changes(after=0, limit=10, x_vosi_device_token="invalid")
    assert invalid.value.status_code == 401


def test_regular_unlink_also_publishes_atomic_tombstone(tmp_path):
    database = tmp_path / "identity-unlink-sync.db"
    identity = IdentityStore(database)
    registry = DeviceRegistry(database)
    sync = DeviceSyncStore(database)
    account, _ = identity.create_account("unlink@example.com", "correct-horse-battery", "x" * 32)
    pairing = registry.create_pairing("browser", "Browser")
    paired = registry.complete_pairing(pairing["pairing_code"], [])
    identity.link_device(account["user_id"], paired["device_id"])
    before = sync.changes(account["user_id"], after=0)
    identity.unlink_device(account["user_id"], paired["device_id"])
    after = sync.changes(account["user_id"], after=before["next_cursor"])
    assert len(after["events"]) == 1
    assert after["events"][0]["event_type"] == "device.unlinked"
    assert after["events"][0]["entity_id"] == paired["device_id"]
