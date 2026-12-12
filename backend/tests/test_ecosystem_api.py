from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import ecosystem_api


def _client():
    app = FastAPI()
    app.include_router(ecosystem_api.router)
    return TestClient(app)


def test_manifest_requires_authenticated_account(monkeypatch):
    def reject(_authorization):
        raise HTTPException(status_code=401, detail="Authentication required.")

    monkeypatch.setattr(ecosystem_api, "_account", reject)
    response = _client().get("/ecosystem/manifest")
    assert response.status_code == 401


def test_manifest_exposes_all_phase14_surfaces_without_private_data(monkeypatch):
    monkeypatch.setattr(ecosystem_api, "_account", lambda authorization: {
        "user_id": "account-a"
    })
    response = _client().get(
        "/ecosystem/manifest",
        headers={"Authorization": "Bearer account-token"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    manifest = body["manifest"]
    assert manifest["product"] == "CHERRY AI"
    assert manifest["contract_version"] == "1.0"
    assert manifest["overall_maturity"] == "foundation"
    assert {
        "desktop", "android", "web", "voice",
        "memory", "connectors", "automation", "trust",
    } == {surface["id"] for surface in manifest["surfaces"]}

    serialized = response.text.lower()
    for forbidden in ("access_token", "refresh_token", "client_secret", "password"):
        assert forbidden not in serialized
    assert "account-a" not in serialized


def test_manifest_returns_defensive_surface_data(monkeypatch):
    monkeypatch.setattr(ecosystem_api, "_account", lambda authorization: {})
    first = ecosystem_api.ecosystem_manifest()
    first["surfaces"][0]["responsibilities"].append("untrusted mutation")
    second = ecosystem_api.ecosystem_manifest()
    assert "untrusted mutation" not in second["surfaces"][0]["responsibilities"]


def test_manifest_marks_existing_trust_boundaries_explicitly():
    manifest = ecosystem_api.ecosystem_manifest()
    for surface in manifest["surfaces"]:
        assert surface["maturity"] == "foundation"
        assert surface["trust_boundary"].strip()
        assert surface["platforms"]
