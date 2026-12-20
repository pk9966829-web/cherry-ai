import json

import pytest

from desktop.device_sync import DeviceSyncStateStore, SyncProtocolError


def event(cursor, kind, entity, payload):
    return {
        "cursor": cursor,
        "event_id": f"event-{cursor}",
        "event_type": kind,
        "entity_id": entity,
        "payload": payload,
        "created_at": "2026-12-20T00:00:00+00:00",
    }


def test_projection_applies_link_profile_and_unlink_tombstone(tmp_path):
    store = DeviceSyncStateStore("device-a", tmp_path / "sync.json")
    state = store.empty_state()
    state = store.apply_page(state, [
        event(3, "device.linked", "phone", {"platform": "android", "label": "Phone"}),
        event(7, "profile.updated", "profile", {"revision": 2}),
    ])
    assert state["cursor"] == 7
    assert state["profile_revision"] == 2
    assert state["linked_devices"]["phone"]["label"] == "Phone"
    state = store.apply_page(state, [
        event(9, "device.unlinked", "phone", {"platform": "android", "label": "Phone"}),
    ])
    assert "phone" not in state["linked_devices"]


def test_state_is_persisted_atomically_and_reloaded(tmp_path):
    path = tmp_path / "sync.json"
    store = DeviceSyncStateStore("device-a", path)
    state = store.apply_page(store.empty_state(), [
        event(1, "profile.updated", "profile", {"revision": 1}),
    ])
    store.save(state)
    assert store.load() == state
    assert json.loads(path.read_text(encoding="utf-8"))["cursor"] == 1


def test_rejects_out_of_order_events_and_unknown_actions(tmp_path):
    store = DeviceSyncStateStore("device-a", tmp_path / "sync.json")
    with pytest.raises(SyncProtocolError):
        store.apply_page(store.empty_state(), [
            event(2, "profile.updated", "profile", {"revision": 1}),
            event(2, "profile.updated", "profile", {"revision": 2}),
        ])
    with pytest.raises(SyncProtocolError):
        store.apply_page(store.empty_state(), [
            event(1, "task.execute", "task", {}),
        ])


def test_rejects_extra_secret_fields_and_invalid_local_state(tmp_path):
    store = DeviceSyncStateStore("device-a", tmp_path / "sync.json")
    with pytest.raises(SyncProtocolError):
        store.apply_page(store.empty_state(), [
            event(1, "profile.updated", "profile", {"revision": 1, "ciphertext": "secret"}),
        ])
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text('{"cursor":true,"profile_revision":0,"linked_devices":{}}', encoding="utf-8")
    with pytest.raises(SyncProtocolError):
        store.load()


def test_state_is_scoped_by_device_id(tmp_path):
    first = DeviceSyncStateStore("device-a", tmp_path / "a.json")
    second = DeviceSyncStateStore("device-b", tmp_path / "b.json")
    state = first.apply_page(first.empty_state(), [
        event(1, "profile.updated", "profile", {"revision": 1}),
    ])
    first.save(state)
    assert second.load()["cursor"] == 0
