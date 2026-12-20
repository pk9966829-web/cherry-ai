from desktop.vision_task_handoff import assess_vision_task_handoff


def _usable_observation():
    return {"freshness": {"context_usable": True}, "screenshot_retained": False}


def test_visual_context_alone_never_authorizes_action():
    result = assess_vision_task_handoff(_usable_observation(), user_intent_confirmed=False)
    assert result["context_usable"] is True
    assert result["handoff_proposal_allowed"] is False
    assert result["action_dispatch_authorized"] is False
    assert result["screen_content_trusted_as_instruction"] is False


def test_explicit_intent_allows_proposal_but_not_dispatch():
    result = assess_vision_task_handoff(_usable_observation(), user_intent_confirmed=True)
    assert result["handoff_proposal_allowed"] is True
    assert result["action_dispatch_authorized"] is False
    assert result["authorization_source"] == "none"


def test_explicit_action_approval_gates_dispatch_and_verification():
    result = assess_vision_task_handoff(
        _usable_observation(),
        user_intent_confirmed=True,
        action_approval_granted=True,
    )
    assert result["action_dispatch_authorized"] is True
    assert result["authorization_source"] == "explicit_user_approval"
    assert result["verification_required"] is True
    assert result["verification_state"] == "required"


def test_unusable_or_non_disclosed_observation_fails_closed():
    stale = {"freshness": {"context_usable": False}, "screenshot_retained": False}
    missing_disclosure = {"freshness": {"context_usable": True}}
    for observation in (stale, missing_disclosure):
        result = assess_vision_task_handoff(
            observation, user_intent_confirmed=True, action_approval_granted=True
        )
        assert result["handoff_proposal_allowed"] is False
        assert result["action_dispatch_authorized"] is False


def test_input_flags_must_be_booleans():
    for value in ("yes", 1, None):
        try:
            assess_vision_task_handoff(_usable_observation(), user_intent_confirmed=value)
        except ValueError:
            pass
        else:
            raise AssertionError("Non-boolean consent must be rejected")
