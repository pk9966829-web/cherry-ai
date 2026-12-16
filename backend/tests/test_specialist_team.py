import threading
import time

import companion_brain as brain


def _profiles(count=3):
    return [
        {
            "name": f"specialist_{index}",
            "role": "Scoped reviewer",
            "objective": "Review one bounded part of the request.",
            "principles": ["Do not authorize actions."],
        }
        for index in range(count)
    ]


def test_specialist_team_runs_in_parallel_and_preserves_profile_order(monkeypatch):
    lock = threading.Lock()
    active = 0
    maximum_active = 0

    def fake_review(client, model, message, profile, **kwargs):
        nonlocal active, maximum_active
        with lock:
            active += 1
            maximum_active = max(maximum_active, active)
        time.sleep(0.04)
        with lock:
            active -= 1
        return {
            "status": "accepted",
            "specialist": profile["name"],
            "analysis": f"reviewed {profile['name']}",
        }

    monkeypatch.setattr(brain, "_run_specialist_review", fake_review)
    result = brain._run_specialist_team(
        object(), "test-model", "Research and implement a feature.", _profiles()
    )

    assert maximum_active >= 2
    assert result["status"] == "accepted"
    assert result["team_size"] == 3
    assert result["accepted_count"] == 3
    assert [item["specialist"] for item in result["results"]] == [
        "specialist_0", "specialist_1", "specialist_2"
    ]


def test_specialist_team_never_exceeds_three_workers(monkeypatch):
    seen = []

    def fake_review(client, model, message, profile, **kwargs):
        seen.append(profile["name"])
        return {"status": "accepted", "specialist": profile["name"], "analysis": "ok"}

    monkeypatch.setattr(brain, "_run_specialist_review", fake_review)
    result = brain._run_specialist_team(
        object(), "test-model", "A compound task.", _profiles(5)
    )

    assert result["team_size"] == 3
    assert seen == ["specialist_0", "specialist_1", "specialist_2"]


def test_unavailable_specialists_are_not_counted_as_accepted(monkeypatch):
    def fake_review(client, model, message, profile, **kwargs):
        return {"status": "unavailable", "specialist": profile["name"],
                "reason": "Timeout"}

    monkeypatch.setattr(brain, "_run_specialist_review", fake_review)
    result = brain._run_specialist_team(
        object(), "test-model", "A compound task.", _profiles(2)
    )

    assert result["status"] == "unavailable"
    assert result["accepted_count"] == 0
    assert result["unavailable_count"] == 2
    assert all(item["status"] == "unavailable" for item in result["results"])


def test_generalist_does_not_spawn_specialist_workers():
    result = brain._run_specialist_team(
        object(), "test-model", "Tell me a joke.", [
            {"name": "generalist", "role": "General assistant"}
        ]
    )

    assert result == {"status": "not_required", "team_size": 0, "results": []}
