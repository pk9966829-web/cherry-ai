from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TAURI_SOURCE = ROOT / "screen ai" / "src-tauri" / "src" / "lib.rs"
FRONTEND_SOURCE = ROOT / "screen ai" / "index.html"
AGENT_RUNTIME = ROOT / "backend" / "agent_runtime.py"


def test_native_shutdown_and_restart_commands_require_confirmation():
    source = TAURI_SOURCE.read_text(encoding="utf-8")
    assert "fn shutdown_pc(confirmed: bool)" in source
    assert "if !confirmed{return Err(\"Shutdown requires explicit user confirmation.\".into());}" in source
    assert "fn restart_pc(confirmed: bool)" in source
    assert "if !confirmed{return Err(\"Restart requires explicit user confirmation.\".into());}" in source


def test_frontend_only_invokes_native_power_actions_after_confirmation():
    source = FRONTEND_SOURCE.read_text(encoding="utf-8")
    assert "device-action-confirm" in source
    assert "invoke(action.target==='shutdown-pc'?'shutdown_pc':'restart_pc',{confirmed:true})" in source
    assert 'invoke("shutdown_pc", { confirmed: true })' in source
    assert 'invoke("restart_pc", { confirmed: true })' in source


def test_agent_shutdown_and_restart_capabilities_are_approval_gated():
    source = AGENT_RUNTIME.read_text(encoding="utf-8")
    for capability in ("device.pc.shutdown", "device.pc.restart"):
        section_start = source.index(f'"{capability}"')
        section_end = source.find("},", section_start)
        capability_section = source[section_start:section_end]
        assert '"requires_approval": True' in capability_section
