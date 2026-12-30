from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = (ROOT / "screen ai" / "index.html").read_text(encoding="utf-8")


def test_backend_status_polls_even_when_settings_tab_is_hidden():
    assert "function probeBackendStatus()" in INDEX
    assert "function refreshVisibleBackendStatus()" in INDEX
    assert "setInterval(() => { void refreshVisibleBackendStatus(); }, 3000);" in INDEX
    assert 'tab-page-settings"); if (page && page.style.display !== "none") void refreshSettingsBackendStatus()' not in INDEX
    assert 'tab-page-awareness"); if (page && page.style.display !== "none") void refreshAwarenessBackendStatus()' not in INDEX


def test_backend_status_requires_success_payload_from_root():
    assert 'fetch(API_BASE + "/"' in INDEX
    assert "data.success !== true" in INDEX
    assert 'badge.textContent = "ONLINE"' in INDEX
    assert 'badge.textContent = "OFFLINE"' in INDEX
    assert 'if (window.__TAURI__)' in INDEX
    assert 'localStorage.setItem("cherry_api_base", localBackend)' in INDEX
    assert "invalid JSON" in INDEX
    assert "VOSI_CORS_ORIGINS" in INDEX
