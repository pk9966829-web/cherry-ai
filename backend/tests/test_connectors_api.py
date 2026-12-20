"""Regression tests for Phase 9 connector metadata boundaries."""
from connectors_api import connector_catalog


def test_catalog_has_unique_connector_ids():
    items = connector_catalog()
    ids = [item["id"] for item in items]
    assert len(ids) == len(set(ids))
    assert {"google_gmail", "google_calendar", "google_drive"} <= set(ids)


def test_catalog_scopes_are_explicit_and_nonempty():
    for item in connector_catalog():
        assert item["consent_scopes"]
        assert item["capabilities"]
        assert item["requires_explicit_action_confirmation"] is True


def test_catalog_returns_defensive_copies():
    first = connector_catalog()
    first[0]["capabilities"].append("dangerous.extra")
    second = connector_catalog()
    assert "dangerous.extra" not in second[0]["capabilities"]


def test_catalog_contains_no_token_or_secret_fields():
    forbidden = {"access_token", "refresh_token", "client_secret", "token"}
    for item in connector_catalog():
        assert forbidden.isdisjoint(item)
