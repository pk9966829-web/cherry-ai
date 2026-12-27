"""Bind a confirmation to the exact task step. This does not approve it."""
from __future__ import annotations

import hashlib
import json
from typing import Any


def approval_digest(task_id: str, step: dict[str, Any]) -> str:
    approval_scope = {
        "task_id": task_id,
        "step_id": step.get("step_id"),
        "capability": step.get("capability"),
        "target_platform": step.get("target_platform"),
        "arguments": step.get("arguments") or {},
    }
    canonical = json.dumps(approval_scope, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
