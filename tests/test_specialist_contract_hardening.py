from datetime import datetime, timedelta, timezone

import pytest

from agent_runtime import CAPABILITIES
from specialist_work_orders import (
    WorkOrderValidationError,
    create_work_order,
    validate_work_order,
)


def test_work_order_rejects_boolean_schema_version():
    now = datetime.now(timezone.utc)
    platform = CAPABILITIES["device.volume.set"]["platforms"][0]
    task = {
        "task_id": "task-schema-check",
        "owner_user_id": "account-schema-check",
        "steps": [{
            "step_id": "step-volume",
            "capability": "device.volume.set",
            "target_platform": platform,
        }],
    }
    order = create_work_order(
        task,
        specialist="device_operator",
        requested_capabilities=["device.volume.set"],
        deliverables=["execution summary"],
        expires_at=(now + timedelta(minutes=5)).isoformat(),
        now=now,
    )
    order["schema_version"] = True

    with pytest.raises(WorkOrderValidationError, match="schema or execution policy"):
        validate_work_order(order, task=task, now=now)
