from approval_card import approval_card


def test_card_lists_titles_and_does_not_authorize():
    card = approval_card({
        "goal": "Open notepad",
        "steps": [{"title": "Open notepad", "arguments": {"secret": "nope"}}],
    })
    assert card["execution_authorized"] is False
    assert card["steps"] == ["Open notepad"]
    assert "secret" not in str(card)


def test_missing_task_has_no_card():
    assert approval_card(None) is None
