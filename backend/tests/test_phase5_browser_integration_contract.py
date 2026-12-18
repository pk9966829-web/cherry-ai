from __future__ import annotations

import pytest

from agent_runtime import AgentRuntime, AgentRuntimeError, CAPABILITIES, SENSITIVE_RECEIPT_CAPABILITIES
from companion_brain import IMPLEMENTED_EXECUTORS


def test_only_read_only_public_research_is_registered_as_a_browser_executor():
    assert IMPLEMENTED_EXECUTORS["browser"] == {"browser.search_products", "browser.research_public_web"}
    assert "browser.search_products" in CAPABILITIES
    assert "browser.research_public_web" in CAPABILITIES
    assert "browser.search_products" in SENSITIVE_RECEIPT_CAPABILITIES
    assert "browser.research_public_web" in SENSITIVE_RECEIPT_CAPABILITIES


def test_browser_interaction_and_purchase_capabilities_are_not_dispatchable(tmp_path):
    disabled = {
        "browser.open_tab", "browser.read_visible_page", "browser.inspect",
        "browser.navigate", "browser.click_link", "browser.fill_search",
        "browser.verify_text", "browser.close_session", "commerce.order.place",
    }
    assert disabled.isdisjoint(CAPABILITIES)
    assert disabled.isdisjoint(IMPLEMENTED_EXECUTORS["browser"])

    runtime = AgentRuntime(tmp_path / "disabled-browser-actions.sqlite3")
    for index, capability in enumerate(sorted(disabled)):
        with pytest.raises(AgentRuntimeError, match="Unsupported capability"):
            runtime.create_task(
                goal="Attempt a disabled browser action",
                origin_device_id="paired-phone",
                owner_user_id="account-a",
                steps=[{
                    "step_id": f"blocked-{index}",
                    "capability": capability,
                    "target_platform": "browser",
                    "title": "Attempt disabled action",
                    "arguments": {},
                }],
            )


def test_cloud_browser_search_is_read_only_and_public():
    metadata = CAPABILITIES["browser.search_products"]
    assert metadata["platforms"] == ["browser"]
    assert metadata["risk"] == "low"
    assert metadata["requires_approval"] is False
    assert metadata["reversible"] is True

    research = CAPABILITIES["browser.research_public_web"]
    assert research["platforms"] == ["browser"]
    assert research["risk"] == "low"
    assert research["requires_approval"] is False
    assert research["reversible"] is True
