import pytest

from device_sync_store import DeviceSyncError, DeviceSyncStore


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
