import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND_DIR))

import main  # noqa: E402


def test_screen_uploads_are_not_publicly_mounted():
    assert not any(getattr(route, "path", "") == "/uploads" for route in main.app.routes)


def test_default_cors_is_not_wildcard():
    cors = next(
        middleware
        for middleware in main.app.user_middleware
        if middleware.cls.__name__ == "CORSMiddleware"
    )
    origins = cors.kwargs.get("allow_origins", [])
    assert "*" not in origins
    assert "http://localhost:1420" in origins
    assert "http://127.0.0.1:1420" in origins

def test_paired_desktop_screen_upload_uses_account_scoped_identity(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    import agent_api

    monkeypatch.setenv("VOSI_MULTI_TENANT", "true")
    monkeypatch.setattr(
        agent_api,
        "_authorize_device",
        lambda authorization: {"platform": "desktop", "user_id": "account-123"},
    )
    monkeypatch.setattr(main, "_screen_upload_dir", lambda user_id: tmp_path)

    class FakePipeline:
        def process_image(self, file_path):
            assert Path(file_path).exists()
            return {"success": True, "account_scope": "account-123"}

    monkeypatch.setattr(
        main, "_pipeline_for_user",
        lambda user_id: (assert_account_scope(user_id) or FakePipeline()),
    )

    response = TestClient(main.app).post(
        "/screen",
        headers={"Authorization": "Bearer paired-desktop-token"},
        files={"file": ("observation.jpg", b"\xff\xd8\xff\xd9", "image/jpeg")},
    )
    assert response.status_code == 200, response.text
    assert response.json()["account_scope"] == "account-123"


def assert_account_scope(user_id):
    assert user_id == "account-123"
    return None


def test_screen_upload_rejects_non_desktop_device_credentials(monkeypatch):
    from fastapi.testclient import TestClient
    import agent_api

    monkeypatch.setenv("VOSI_MULTI_TENANT", "true")
    monkeypatch.setattr(
        agent_api,
        "_authorize_device",
        lambda authorization: {"platform": "android", "user_id": "account-123"},
    )
    response = TestClient(main.app).post(
        "/screen",
        headers={"Authorization": "Bearer paired-phone-token"},
        files={"file": ("observation.jpg", b"\xff\xd8\xff\xd9", "image/jpeg")},
    )
    assert response.status_code == 403


def test_multi_tenant_screen_upload_requires_account_or_paired_desktop(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("VOSI_MULTI_TENANT", "true")
    response = TestClient(main.app).post(
        "/screen",
        files={"file": ("observation.jpg", b"\xff\xd8\xff\xd9", "image/jpeg")},
    )
    assert response.status_code == 401
