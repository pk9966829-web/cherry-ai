"""Strict, replay-safe local projection for CHERRY AI device metadata sync.

The state file contains only public device labels/platforms, a profile revision,
and an opaque cursor. Device tokens and other credentials never enter this file.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any


class SyncProtocolError(ValueError):
    pass


def _integer(value: Any, *, minimum: int = 0) -> bool:
    return type(value) is int and value >= minimum


class DeviceSyncStateStore:
    def __init__(self, device_id: str, state_path: str | Path | None = None) -> None:
        if not isinstance(device_id, str) or not device_id.strip() or len(device_id) > 128:
            raise SyncProtocolError("Invalid device identifier.")
        digest = hashlib.sha256(device_id.encode("utf-8")).hexdigest()
        if state_path is None:
            root = Path(os.getenv("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
            state_path = root / "CHERRY AI" / "device-sync" / f"{digest}.json"
        self.path = Path(state_path)

    @staticmethod
    def empty_state() -> dict[str, Any]:
        return {"account_id": "", "cursor": 0, "profile_revision": 0, "linked_devices": {}}

    def load(self) -> dict[str, Any]:
        if not self.path.exists():
            return self.empty_state()
        try:
            if self.path.stat().st_size > 256 * 1024:
                raise SyncProtocolError("Local device synchronization state is too large.")
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except SyncProtocolError:
            raise
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise SyncProtocolError("Local device synchronization state is unreadable.") from exc
        if not isinstance(raw, dict) or set(raw) != {"account_id", "cursor", "profile_revision", "linked_devices"}:
            raise SyncProtocolError("Local device synchronization state has an invalid schema.")
        if not isinstance(raw["account_id"], str) or len(raw["account_id"]) > 128:
            raise SyncProtocolError("Local synchronization account scope is invalid.")
        if not _integer(raw["cursor"]) or not _integer(raw["profile_revision"]):
            raise SyncProtocolError("Local device synchronization checkpoint is invalid.")
        if not isinstance(raw["linked_devices"], dict) or len(raw["linked_devices"]) > 500:
            raise SyncProtocolError("Local linked-device projection is invalid.")
        for device_id, metadata in raw["linked_devices"].items():
            if not isinstance(device_id, str) or not device_id or len(device_id) > 128:
                raise SyncProtocolError("Local linked-device identifier is invalid.")
            self._validate_device_metadata(metadata)
        return raw

    @staticmethod
    def _validate_device_metadata(metadata: Any) -> None:
        if not isinstance(metadata, dict) or set(metadata) != {"platform", "label"}:
            raise SyncProtocolError("Device metadata schema is invalid.")
        if metadata["platform"] not in {"android", "desktop", "browser"}:
            raise SyncProtocolError("Device platform is invalid.")
        if not isinstance(metadata["label"], str) or not metadata["label"].strip() or len(metadata["label"]) > 80:
            raise SyncProtocolError("Device label is invalid.")

    def apply_page(self, state: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
        if not isinstance(events, list) or len(events) > 100:
            raise SyncProtocolError("Synchronization event page is invalid.")
        next_state = {
            "account_id": state["account_id"],
            "cursor": state["cursor"],
            "profile_revision": state["profile_revision"],
            "linked_devices": dict(state["linked_devices"]),
        }
        for event in events:
            if not isinstance(event, dict):
                raise SyncProtocolError("Synchronization event must be an object.")
            if set(event) != {"cursor", "event_id", "event_type", "entity_id", "payload", "created_at"}:
                raise SyncProtocolError("Synchronization event schema is invalid.")
            cursor = event["cursor"]
            if not _integer(cursor, minimum=1) or cursor <= next_state["cursor"]:
                raise SyncProtocolError("Synchronization event cursors must strictly increase.")
            event_id = event["event_id"]
            created_at = event["created_at"]
            if not isinstance(event_id, str) or not event_id or len(event_id) > 64:
                raise SyncProtocolError("Synchronization event ID is invalid.")
            if not isinstance(created_at, str) or not created_at or len(created_at) > 40:
                raise SyncProtocolError("Synchronization event timestamp is invalid.")
            if not isinstance(event["event_type"], str) or not isinstance(event["entity_id"], str):
                raise SyncProtocolError("Synchronization event identifiers are invalid.")
            entity_id = event["entity_id"]
            if not isinstance(entity_id, str) or not entity_id or len(entity_id) > 128:
                raise SyncProtocolError("Synchronization entity ID is invalid.")
            payload = event["payload"]
            event_type = event["event_type"]
            if event_type == "profile.updated":
                if not isinstance(payload, dict) or set(payload) != {"revision"}:
                    raise SyncProtocolError("Profile event schema is invalid.")
                revision = payload["revision"]
                if not _integer(revision, minimum=1) or revision < next_state["profile_revision"]:
                    raise SyncProtocolError("Profile revision moved backwards.")
                next_state["profile_revision"] = revision
            elif event_type in {"device.linked", "device.unlinked"}:
                self._validate_device_metadata(payload)
                if event_type == "device.linked":
                    next_state["linked_devices"][entity_id] = dict(payload)
                else:
                    next_state["linked_devices"].pop(entity_id, None)
            else:
                raise SyncProtocolError("Unsupported synchronization event type.")
            next_state["cursor"] = cursor
        if len(next_state["linked_devices"]) > 500:
            raise SyncProtocolError("Linked-device projection exceeds its limit.")
        return next_state

    def save(self, state: dict[str, Any]) -> None:
        # Validate persisted state through the same strict loader schema.
        if not isinstance(state, dict) or set(state) != {"account_id", "cursor", "profile_revision", "linked_devices"}:
            raise SyncProtocolError("Refusing to persist invalid synchronization state.")
        if not isinstance(state["account_id"], str) or len(state["account_id"]) > 128:
            raise SyncProtocolError("Refusing to persist invalid synchronization account scope.")
        if not _integer(state["cursor"]) or not _integer(state["profile_revision"]):
            raise SyncProtocolError("Refusing to persist invalid synchronization checkpoint.")
        if not isinstance(state["linked_devices"], dict) or len(state["linked_devices"]) > 500:
            raise SyncProtocolError("Refusing to persist invalid linked-device projection.")
        for metadata in state["linked_devices"].values():
            self._validate_device_metadata(metadata)
        encoded = json.dumps(state, sort_keys=True, separators=(",", ":"), allow_nan=False)
        if len(encoded.encode("utf-8")) > 256 * 1024:
            raise SyncProtocolError("Synchronization state exceeds its storage limit.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent,
                prefix=f".{self.path.name}.", suffix=".tmp", delete=False,
            ) as temporary:
                temporary_path = Path(temporary.name)
                temporary.write(encoded)
                temporary.flush()
                os.fsync(temporary.fileno())
            os.replace(temporary_path, self.path)
        except OSError as exc:
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass
            raise SyncProtocolError("Could not atomically persist device synchronization state.") from exc
