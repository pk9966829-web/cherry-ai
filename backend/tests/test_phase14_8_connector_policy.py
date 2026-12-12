from fastapi import FastAPI
from fastapi.testclient import TestClient

import connectors_api


def test_connector_capabilities_expose_operation_risk_and_account_safe_status(monkeypatch):
    monkeypatch.setattr(connectors_api, "_account", lambda _auth: {"user_id": "account-a"})
    monkeypatch.setattr(connectors_api, "connection_metadata", lambda user_id: (
        {"google_gmail": {"status": "connected", "scopes": ["gmail.readonly"]}}
        if user_id == "account-a" else {}
    ))
    app = FastAPI()
    app.include_router(connectors_api.router)
    response = TestClient(app).get("/connectors/capabilities", headers={"Authorization": "Bearer x"})
    assert response.status_code == 200
    items = {item["connector_id"]: item for item in response.json()["connectors"]}
    assert items["google_gmail"]["status"] == "connected"
    operations = {item["name"]: item for item in items["google_gmail"]["operations"]}
    assert operations["search"] == {"name": "search", "access": "read", "confirmation_required": False}
    assert operations["send"] == {"name": "send", "access": "write", "confirmation_required": True}
    assert "access_token" not in response.text and "refresh_token" not in response.text
