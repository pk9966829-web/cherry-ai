from __future__ import annotations

from agent_runtime import CAPABILITIES, SENSITIVE_RECEIPT_CAPABILITIES
from companion_brain import IMPLEMENTED_EXECUTORS, _validate_plan_arguments


def test_screen_context_is_registered_as_approval_gated_desktop_capability():
    capability = CAPABILITIES["screen.inspect_context"]
    assert capability["platforms"] == ["desktop"]
    assert capability["risk"] == "medium"
    assert capability["requires_permission"] is True
    assert capability["requires_approval"] is True
    assert capability["reversible"] is True
    assert "screen.inspect_context" in SENSITIVE_RECEIPT_CAPABILITIES


def test_screen_context_planner_contract_is_no_argument_and_desktop_only():
    assert _validate_plan_arguments("screen.inspect_context", {})
    assert not _validate_plan_arguments("screen.inspect_context", {"window": "another app"})
    assert "screen.inspect_context" in IMPLEMENTED_EXECUTORS["desktop"]
    assert "screen.inspect_context" not in IMPLEMENTED_EXECUTORS["android"]
