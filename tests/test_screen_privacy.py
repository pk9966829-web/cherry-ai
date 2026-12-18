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

def test_recent_screen_cache_cleanup_deletes_files_and_resets_pipeline_state(tmp_path):
    from pipeline import ScreenPipeline

    first = tmp_path / "screen_first.jpg"
    latest = tmp_path / "screen_latest.jpg"
    first.write_bytes(b"frame-one")
    latest.write_bytes(b"frame-two")
    pipeline = ScreenPipeline.__new__(ScreenPipeline)
    pipeline.latest_screen_path = str(latest)
    pipeline.recent_screen_frames = [{"path": str(first)}, {"path": str(latest)}]
    pipeline.screen_change_history = [{"filename": latest.name, "status": "changed"}]

    result = pipeline.clear_recent_screen_frames()

    assert result == {"deleted_files": 2, "failed_files": 0, "metadata_retained": True}
    assert not first.exists()
    assert not latest.exists()
    assert pipeline.latest_screen_path is None
    assert pipeline.recent_screen_frames == []
    assert pipeline.screen_change_history == []


def test_paired_desktop_can_clear_only_its_account_screen_cache(monkeypatch):
    from fastapi.testclient import TestClient
    import agent_api

    monkeypatch.setenv("VOSI_MULTI_TENANT", "true")
    monkeypatch.setattr(
        agent_api,
        "_authorize_device",
        lambda authorization: {"platform": "desktop", "user_id": "account-123"},
    )

    class FakePipeline:
        def clear_recent_screen_frames(self):
            return {"deleted_files": 3, "failed_files": 0, "metadata_retained": True}

    monkeypatch.setattr(
        main, "_pipeline_for_user",
        lambda user_id: (assert_account_scope(user_id) or FakePipeline()),
    )
    response = TestClient(main.app).delete(
        "/screen/recent",
        headers={"Authorization": "Bearer paired-desktop-token"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["deleted_files"] == 3


def test_phone_cannot_clear_desktop_screen_cache(monkeypatch):
    from fastapi.testclient import TestClient
    import agent_api

    monkeypatch.setenv("VOSI_MULTI_TENANT", "true")
    monkeypatch.setattr(
        agent_api,
        "_authorize_device",
        lambda authorization: {"platform": "android", "user_id": "account-123"},
    )
    response = TestClient(main.app).delete(
        "/screen/recent",
        headers={"Authorization": "Bearer paired-phone-token"},
    )
    assert response.status_code == 403

def test_screen_upload_image_signature_validation_rejects_mime_spoofing():
    assert main._screen_image_payload_matches("image/jpeg", b"\\xff\\xd8\\xff\\x01\\xff\\xd9")
    assert not main._screen_image_payload_matches("image/jpeg", b"<html>not an image</html>")
    assert not main._screen_image_payload_matches("image/jpeg", b"")
    assert not main._screen_image_payload_matches("image/png", b"\\xff\\xd8\\xff\\xd9")


def test_screen_upload_image_signature_validation_accepts_supported_formats():
    png = b"\\x89PNG\\r\\n\\x1a\\n" + (1).to_bytes(4, "big") + b"IHDR" + b"\\x00\\x00\\x00\\x00" + b"IEND" + b"\\x00\\x00\\x00\\x00"
    webp = b"RIFF" + (12).to_bytes(4, "little") + b"WEBP" + b"VP8 " + b"\\x00\\x00\\x00\\x00"
    assert main._screen_image_payload_matches("image/png", png)
    assert main._screen_image_payload_matches("image/webp", webp)


def test_screen_upload_rejects_mismatched_content_type_before_pipeline(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("VOSI_MULTI_TENANT", "false")

    class PipelineMustNotRun:
        def process_image(self, file_path):
            raise AssertionError("Invalid image bytes must be rejected before pipeline processing.")

    monkeypatch.setattr(main, "_pipeline_for_user", lambda user_id: PipelineMustNotRun())
    response = TestClient(main.app).post(
        "/screen",
        files={"file": ("spoofed.jpg", b"<html>not an image</html>", "image/jpeg")},
    )
    assert response.status_code == 415
