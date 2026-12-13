"""Phase 12.2 lifecycle race and revocation regressions."""
from concurrent.futures import ThreadPoolExecutor

from agent_runtime import AgentRuntimeError
from device_registry import DeviceRegistry


def test_pairing_code_consumption_has_one_winner_under_concurrency(tmp_path):
    registry = DeviceRegistry(tmp_path / "pairing-race.sqlite3")
    pairing = registry.create_pairing("desktop", "CHERRY AI desktop")

    def complete(_):
        try:
            paired = registry.complete_pairing(pairing["pairing_code"], ["screen.observe"])
            return ("success", paired["device_id"])
        except AgentRuntimeError:
            return ("rejected", None)

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(complete, range(2)))

    successes = [result for result in outcomes if result[0] == "success"]
    rejections = [result for result in outcomes if result[0] == "rejected"]
    assert len(successes) == 1, outcomes
    assert len(rejections) == 1, outcomes
    devices = registry.list_devices()
    assert len(devices) == 1
    assert devices[0]["device_id"] == successes[0][1]


def test_revoked_device_cannot_heartbeat_or_refresh_capabilities(tmp_path):
    registry = DeviceRegistry(tmp_path / "revoked-lifecycle.sqlite3")
    pairing = registry.create_pairing("desktop", "CHERRY AI desktop")
    paired = registry.complete_pairing(pairing["pairing_code"], ["screen.observe"])

    registry.revoke_device(paired["device_id"])

    try:
        registry.heartbeat(paired["device_id"], paired["device_token"])
    except AgentRuntimeError as exc:
        assert "Invalid or revoked" in str(exc)
    else:
        raise AssertionError("Revoked device heartbeat was accepted")

    try:
        registry.update_capabilities(
            paired["device_id"], paired["device_token"], ["screen.observe"]
        )
    except AgentRuntimeError as exc:
        assert "Invalid or revoked" in str(exc)
    else:
        raise AssertionError("Revoked device capability refresh was accepted")

    assert registry.list_devices()[0]["status"] == "revoked"
