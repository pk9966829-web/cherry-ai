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
