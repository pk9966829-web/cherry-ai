from agent_skills import select_specialist_profile, select_specialist_profiles
from planner import _system_prompt


def test_research_requests_receive_research_specialist_guidance():
    prompt = _system_prompt("Research the latest sources and compare the evidence.")

    assert "Research specialist" in prompt
    assert "Prefer primary and authoritative sources." in prompt
    assert "advisory only" in prompt


def test_device_requests_receive_device_operator_guidance():
    prompt = _system_prompt("On Windows, open the desktop app and inspect the screen.")

    assert "Device operation specialist" in prompt
    assert "Use fresh observations and exact target matching." in prompt
    assert "grants no capabilities, permissions, or execution authority" in prompt


def test_general_requests_keep_generalist_guidance():
    profile = select_specialist_profile("Tell me a simple joke.")
    prompt = _system_prompt("Tell me a simple joke.")

    assert profile["name"] == "generalist"
    assert "General assistant" in prompt


def test_planner_prompt_uses_real_line_breaks_for_skill_context():
    prompt = _system_prompt("Research sources and compare evidence.")

    assert "\n\nPlanning specialist" in prompt
    assert "\\n\\nPlanning specialist" not in prompt



def test_compound_request_selects_multiple_bounded_specialists():
    profiles = select_specialist_profiles(
        "Research sources, compare evidence, then implement and test the code in GitHub."
    )

    names = {profile["name"] for profile in profiles}
    assert "researcher" in names
    assert "software_engineer" in names
    assert 1 <= len(profiles) <= 3


def test_planner_includes_research_and_engineering_roles_for_compound_work():
    prompt = _system_prompt(
        "Research sources, compare evidence, then implement and test the code in GitHub."
    )

    assert "Research specialist" in prompt
    assert "Software engineering specialist" in prompt
    assert "roles grant no capabilities, permissions, or execution authority" in prompt
