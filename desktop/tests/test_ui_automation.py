from __future__ import annotations

from desktop.ui_automation import element_identity, is_safe_click_label


def test_element_identity_is_stable_for_same_live_control():
    bounds = {"left": 10, "top": 20, "right": 110, "bottom": 60}
    first = element_identity(123, "Button", "Save", "saveButton", (1, 2, 3), bounds)
    second = element_identity(123, "Button", "Save", "saveButton", (1, 2, 3), dict(bounds))
    assert first == second
    assert len(first) == 20
    assert all(c in "0123456789abcdef" for c in first)


def test_element_identity_changes_when_window_or_target_changes():
    bounds = {"left": 10, "top": 20, "right": 110, "bottom": 60}
    base = element_identity(123, "Button", "Save", "saveButton", (1, 2, 3), bounds)
    moved = element_identity(123, "Button", "Save", "saveButton", (1, 2, 3),
                             {"left": 11, "top": 20, "right": 111, "bottom": 60})
    other_window = element_identity(124, "Button", "Save", "saveButton", (1, 2, 3), bounds)
    other_control = element_identity(123, "Hyperlink", "Save", "saveButton", (1, 2, 3), bounds)
    assert len({base, moved, other_window, other_control}) == 4


def test_consequential_control_labels_are_excluded_from_generic_clicking():
    assert is_safe_click_label("Settings")
    assert is_safe_click_label("Open menu")
    assert is_safe_click_label("Next")
    assert not is_safe_click_label("Delete account")
    assert not is_safe_click_label("Submit")
    assert not is_safe_click_label("Sign out")
    assert not is_safe_click_label("Publish video")


def test_payment_and_confirmation_labels_are_blocked():
    assert not is_safe_click_label("Place order")
    assert not is_safe_click_label("Payment")
    assert not is_safe_click_label("Install extension")
    assert not is_safe_click_label("Confirm")
    assert not is_safe_click_label("Transfer funds")
    assert not is_safe_click_label("Buy now")
    assert not is_safe_click_label("Log out")


def test_empty_or_blank_labels_are_not_safe_click_targets():
    assert not is_safe_click_label("")
    assert not is_safe_click_label("   ")
