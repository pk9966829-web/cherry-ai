import pytest
from fastapi import HTTPException

import agent_api


def test_skill_proposal_api_requires_linked_account_and_owner_review(monkeypatch, tmp_path):
    import skill_lifecycle as lifecycle

    monkeypatch.setattr(lifecycle, "DB_PATH", tmp_path / "skills.sqlite3")
    monkeypatch.setattr(lifecycle, "ACCOUNT_SKILLS_DIR", tmp_path / "account-skills")
    monkeypatch.setenv("CHERRY_AI_ACCOUNT_SKILLS_DIR", str(tmp_path / "account-skills"))
    device = {"device_id": "paired-1", "user_id": "account-1"}
    monkeypatch.setattr(agent_api, "_authorize_device", lambda _authorization: device)

    request = agent_api.SkillProposalCreateRequest(
        skill_markdown=(
            "---\nname: api-workflow\ndescription: Safe API workflow improvement.\n"
            "category: workflow\n---\nUse a bounded checklist and verify each outcome.\n"
        ),
        evidence="Repeated task traces show the same missing workflow step.",
        expected_benefit="More consistent task execution.",
        regression_risk="May add unnecessary detail to simple tasks.",
        test_plan="Run focused skill parser and safety regression tests.",
    )
    created = agent_api.create_agent_skill_proposal(request, authorization="Bearer device-token")
    proposal_id = created["proposal"]["proposal_id"]
    assert created["proposal"]["status"] == "pending"

    listed = agent_api.list_agent_skill_proposals(authorization="Bearer device-token")
    assert listed["proposals"][0]["proposal_id"] == proposal_id

    reviewed = agent_api.review_agent_skill_proposal(
        proposal_id,
        agent_api.SkillProposalReviewRequest(approve=True),
        authorization="Bearer device-token",
    )
    assert reviewed["review"]["status"] == "approved"

    # A different paired account cannot view or approve the proposal.
    monkeypatch.setattr(
        agent_api, "_authorize_device",
        lambda _authorization: {"device_id": "paired-2", "user_id": "account-2"},
    )
    with pytest.raises(HTTPException) as exc:
        agent_api.get_agent_skill_proposal(
            proposal_id, authorization="Bearer other-device",
        )
    assert exc.value.status_code == 404
