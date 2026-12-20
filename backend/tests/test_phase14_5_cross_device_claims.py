"""Phase 14.5 cross-device task claim safety regressions."""
from concurrent.futures import ThreadPoolExecutor

from agent_runtime import AgentRuntime


def test_active_step_claim_is_exclusive_across_paired_devices(tmp_path):
    runtime = AgentRuntime(tmp_path / "phase14_5.db")
    task = runtime.create_task(
        "Run one device action once",
        [{
            "step_id": "volume",
            "capability": "device.volume.set",
            "target_platform": "android",
            "title": "Set volume",
            "arguments": {"volume": 40},
            "depends_on": [],
            "expected_outcome": "Volume is set to 40",
        }],
        owner_user_id="account-a",
    )

    def claim(device_id):
        return runtime.claim_next_step(
            task["task_id"], device_id, "android", {"device.volume.set"}
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(claim, ["phone-a", "phone-b"]))

    successful = [claim for claim in claims if claim is not None]
    assert len(successful) == 1
    assert successful[0]["step_id"] == "volume"
    assert successful[0]["claimed_by"] in {"phone-a", "phone-b"}
    assert runtime.get_task(task["task_id"])["steps"][0]["state"] == "running"
