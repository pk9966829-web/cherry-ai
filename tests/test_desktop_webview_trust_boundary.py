"""Source contracts for the Windows WebView/native executor trust boundary."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = (ROOT / "screen ai" / "index.html").read_text(encoding="utf-8")
RUST = (ROOT / "screen ai" / "src-tauri" / "src" / "lib.rs").read_text(encoding="utf-8")
EXECUTOR = (ROOT / "desktop" / "executor.py").read_text(encoding="utf-8")



def desktop_webview_script() -> str:
    scripts = re.findall(r"<script\\b[^>]*>[\\s\\S]*?</script>", WEB, re.IGNORECASE)
    for script in reversed(scripts):
        if "load_agent_device_credential" in script:
            return script
    raise AssertionError("Could not find the desktop credential WebView script")


def test_webview_does_not_pair_devices_directly():
    script = desktop_webview_script()
    assert "/agent/devices/pair" not in script
    assert "save_agent_device_credential" not in script
    assert "desktop.executor --pair" in script


def test_webview_cannot_claim_or_execute_desktop_tasks():
    script = desktop_webview_script()
    for marker in (
        "/agent/tasks/available", "/agent/tasks/approvals", "/claim", "/result",
        "launch_device_app", "perform_mouse_action", "send_approved_shortcut",
        "type_text_into_foreground", "shutdown_pc", "restart_pc", "window.setInterval",
    ):
        assert marker not in script


def test_webview_only_reads_credential_metadata_and_disconnects():
    script = desktop_webview_script()
    assert 'invoke("load_agent_device_credential")' in script
    assert 'invoke("clear_agent_device_credential")' in script
    assert 'fetch(DEVICE_API + "/agent/devices/me"' in script
    assert "signing_key_ready !== true" in script


def test_tauri_and_python_executor_share_windows_credential_names():
    for value in ("CHERRY_AI_DESKTOP_EXECUTOR", "device_token", "device_id", "device_signing_private_key"):
        assert value in RUST
        assert value in EXECUTOR


def test_tauri_never_returns_private_signing_key_to_webview():
    load_start = RUST.index("fn load_agent_device_credential()")
    load_end = RUST.index("#[cfg(not(target_os = \"windows\"))]", load_start)
    body = RUST[load_start:load_end]
    assert "signing_key.is_some()" in body
    assert '"signing_key": signing_key' not in body
    assert "get_password()" in body
    assert "LEGACY_CREDENTIAL_ACCOUNT" in body
    assert "legacy_credential" in body


def test_tauri_disconnect_clears_all_executor_credential_entries():
    start = RUST.index("fn clear_agent_device_credential()")
    end = RUST.index("#[cfg(not(target_os = \"windows\"))]", start)
    body = RUST[start:end]
    for name in ("DESKTOP_TOKEN_ACCOUNT", "DESKTOP_DEVICE_ID_ACCOUNT", "DESKTOP_SIGNING_KEY_ACCOUNT"):
        assert name in body
    assert "delete_credential()" in body
    assert "LEGACY_CREDENTIAL_SERVICE" in body
    assert "LEGACY_CREDENTIAL_ACCOUNT" in body
