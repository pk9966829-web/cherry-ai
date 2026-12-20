"""Tests for advanced Part 2 computer-use helpers."""
from __future__ import annotations

from desktop.action_sequence import plan_click_by_name, plan_observe_then_act, validate_plan
from desktop.action_verify import hamming_distance_hex, verify_control_present, verify_text_present
from desktop.hybrid_target import best_uia_element_id, rank_targets


def test_rank_targets_prefers_close_uia_name() -> None:
    ranking = rank_targets(
        query="Save",
        uia_elements=[
            {
                "name": "Save",
                "control_type": "Button",
                "element_id": "abc123abc123abc123ab",
                "bounds": {"left": 1, "top": 2, "right": 3, "bottom": 4},
            },
            {
                "name": "Cancel",
                "control_type": "Button",
                "element_id": "def456def456def456de",
                "bounds": {"left": 5, "top": 6, "right": 7, "bottom": 8},
            },
        ],
        ocr_regions=[{"text": "Save document", "confidence": 80, "bounds": {}}],
    )
    assert ranking["candidate_count"] >= 1
    assert ranking["candidates"][0]["name"] in {"Save", "Save document"}
    assert ranking["application_outcome_verified"] is False
    assert best_uia_element_id(ranking) == "abc123abc123abc123ab"


def test_verify_text_present_normalized() -> None:
    result = verify_text_present(haystack="Hello World", needle="hello  world")
    assert result["present"] is True
    assert result["confidence"] >= 0.85


def test_verify_control_present_and_ambiguous() -> None:
    elements = [
        {"name": "OK", "element_id": "a" * 20, "control_type": "Button"},
        {"name": "OK", "element_id": "b" * 20, "control_type": "Button"},
    ]
    one = verify_control_present(elements=elements, element_id="a" * 20)
    assert one["present"] is True
    assert one["ambiguous"] is False
    many = verify_control_present(elements=elements, name="OK")
    assert many["present"] is True
    assert many["ambiguous"] is True


def test_hamming_distance() -> None:
    assert hamming_distance_hex("0" * 16, "0" * 16) == 0
    assert hamming_distance_hex("0" * 16, "f" * 16) > 0


def test_sequence_plan_click_by_name() -> None:
    plan = plan_click_by_name("Open", type_after="hello")
    assert plan["step_count"] >= 3
    assert validate_plan(plan) == []
    assert any(s["requires_native_approval"] for s in plan["steps"])


def test_sequence_observe_then_act() -> None:
    plan = plan_observe_then_act("Submit")
    assert validate_plan(plan) == []
    assert plan["application_outcome_verified"] is False
