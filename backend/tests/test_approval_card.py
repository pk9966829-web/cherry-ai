from agent_runtime import AgentRuntime
from approval_card import approval_card
from approval_digest import approval_digest


def test_card_lists_titles_and_does_not_authorize():
    card = approval_card({
        "goal": "Open notepad",
        "steps": [{"title": "Open notepad", "arguments": {"secret": "nope"}}],
    })
    assert card["execution_authorized"] is False
    assert card["steps"] == ["Open notepad"]
    assert card["decision"] is None
    assert "secret" not in str(card)


def test_missing_task_has_no_card():
    assert approval_card(None) is None


def test_card_offers_only_the_next_waiting_step(tmp_path):
    runtime = AgentRuntime(tmp_path / "approval-card.sqlite3")
    task = runtime.create_task(
        "Open notepad",
        [{
            "step_id": "launch",
            "capability": "device.app.launch",
            "target_platform": "desktop",
            "title": "Open notepad",
            "arguments": {"app": "notepad"},
            "approval_required": True,
        }],
    )
    card = approval_card(task)
    decision = card["decision"]
    assert card["task_id"] == task["task_id"]
    assert decision["step_id"] == "launch"
    assert decision["capability"] == "device.app.launch"
    assert decision["confirmation_digest"] == approval_digest(task["task_id"], task["steps"][0])
    assert "notepad" not in decision["confirmation_digest"]
