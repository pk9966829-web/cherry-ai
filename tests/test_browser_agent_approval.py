import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import browser_agent_approval as tickets
import browser_agent_policy as policy


def test_context_ticket_binds_action_session_and_payload(monkeypatch):
    ticket = tickets.approve("fill_field", "session-a", "Search", "blue shoes")
    assert tickets.consume(ticket, "fill_field", "session-a", "Search", "blue shoes")
    assert not tickets.consume(ticket, "fill_field", "session-a", "Search", "other")
    assert not tickets.consume(ticket, "fill_field", "session-b", "Search", "blue shoes")
    assert not tickets.consume(ticket, "fill_field", "session-a", "Search", "blue shoes")


def test_context_ticket_rejects_wrong_action_and_single_use():
    ticket = tickets.approve("click_text", "session-a", "Read article", None)
    assert not tickets.consume(ticket, "navigate", "session-a", "Read article", None)
    assert tickets.consume(ticket, "click_text", "session-a", "Read article", None)
    assert not tickets.consume(ticket, "click_text", "session-a", "Read article", None)


def test_ticket_expiry(monkeypatch):
    ticket = tickets.approve("navigate", "session-a", "https://example.org", None)
    entry = tickets._TICKETS[tickets._digest(ticket)]
    entry["expires"] = 0
    assert not tickets.consume(ticket, "navigate", "session-a", "https://example.org", None)


def test_navigation_preview_requires_contextual_approval():
    assert policy.preview("navigate", "https://example.org")["approval_required"]


def test_context_approval_api_rejects_shared_secrets_until_origin_ui_exists(monkeypatch):
    import browser_agent_api as api
    monkeypatch.setenv("CHERRY_BROWSER_AGENT_TOKEN", "browser-secret")
    monkeypatch.setenv("CHERRY_BROWSER_CONTEXT_APPROVAL_TOKEN", "human-approval-secret")
    request = api.BrowserContextApprovalRequest(action="click_text", session_id="s1", target="Article")
    for approval_secret in ("human-approval-secret", "wrong"):
        try:
            api.browser_context_approve(request, "browser-secret", approval_secret)
        except Exception as exc:
            assert getattr(exc, "status_code", None) == 410
        else:
            raise AssertionError("A shared secret must not issue a browser approval ticket")


def test_context_approval_api_rejects_low_risk_and_blocked_actions(monkeypatch):
    import browser_agent_api as api
    monkeypatch.setenv("CHERRY_BROWSER_AGENT_TOKEN", "browser-secret")
    monkeypatch.setenv("CHERRY_BROWSER_CONTEXT_APPROVAL_TOKEN", "human-approval-secret")
    for action in ("inspect", "purchase"):
        request = api.BrowserContextApprovalRequest(action=action, session_id="s1")
        try:
            api.browser_context_approve(request, "browser-secret", "human-approval-secret")
        except Exception as exc:
            assert getattr(exc, "status_code", None) == 410
        else:
            raise AssertionError(f"Unexpected approval ticket for {action}")


def test_ticket_store_evicts_oldest_when_capacity_is_reached(monkeypatch):
    monkeypatch.setattr(tickets, "MAX_PENDING_TICKETS", 2)
    tickets._TICKETS.clear()
    first = tickets.approve("navigate", "session-a", "https://one.example", None)
    second = tickets.approve("navigate", "session-a", "https://two.example", None)
    third = tickets.approve("navigate", "session-a", "https://three.example", None)
    assert len(tickets._TICKETS) == 2
    assert not tickets.consume(first, "navigate", "session-a", "https://one.example", None)
    assert tickets.consume(second, "navigate", "session-a", "https://two.example", None)
    assert tickets.consume(third, "navigate", "session-a", "https://three.example", None)
    tickets._TICKETS.clear()


def test_ticket_rejects_oversized_or_invalid_scope():
    for args in (
        ("", "session-a", None, None),
        ("navigate", "", None, None),
        ("navigate", "session-a", "x" * 2049, None),
        ("navigate", "session-a", None, "x" * 501),
    ):
        try:
            tickets.approve(*args)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid approval scope was accepted")
