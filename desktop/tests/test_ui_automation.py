from __future__ import annotations

from desktop.ui_automation import element_identity


def test_element_identity_is_stable_for_same_live_control():
    bounds = {"left": 10, "top": 20, "right": 110, "bottom": 60}
    first = element_identity(123, "Button", "Save", "saveButton", (1, 2, 3), bounds)
    second = element_identity(123, "Button", "Save", "saveButton", (1, 2, 3), dict(bounds))
    assert first == second
    assert len(first) == 20


def test_element_identity_changes_when_window_or_target_changes():
    bounds = {"left": 10, "top": 20, "right": 110, "bottom": 60}
    base = element_identity(123, "Button", "Save", "saveButton", (1, 2, 3), bounds)
    moved = element_identity(123, "Button", "Save", "saveButton", (1, 2, 3),
                             {"left": 11, "top": 20, "right": 111, "bottom": 60})
    other_window = element_identity(124, "Button", "Save", "saveButton", (1, 2, 3), bounds)
    other_control = element_identity(123, "Hyperlink", "Save", "saveButton", (1, 2, 3), bounds)
    assert len({base, moved, other_window, other_control}) == 4


def test_consequential_control_labels_are_excluded_from_generic_clicking():
    from desktop.ui_automation import is_safe_click_label

    assert is_safe_click_label("Settings")
    assert is_safe_click_label("Open menu")
    assert not is_safe_click_label("Delete account")
    assert not is_safe_click_label("Submit")
    assert not is_safe_click_label("Sign out")
    assert not is_safe_click_label("Publish video")

def test_payment_and_confirmation_labels_are_blocked():
    from desktop.ui_automation import is_safe_click_label

    assert not is_safe_click_label("Place order")
    assert not is_safe_click_label("Payment")
    assert not is_safe_click_label("Install extension")
    assert not is_safe_click_label("Confirm")

class _FakeInfo:
    control_type = "Button"
    automation_id = "safe-id"
    runtime_id = (1, 2, 3)

    def __init__(self, name):
        self.name = name

    @staticmethod
    def is_visible():
        return True

    @staticmethod
    def is_enabled():
        return True


class _FakeRectangle:
    left, top, right, bottom = 1, 2, 30, 20


class _FakeWrapper:
    def __init__(self, name):
        self.element_info = _FakeInfo(name)

    @staticmethod
    def rectangle():
        return _FakeRectangle()


def test_uia_filters_sensitive_accessible_labels_before_returning_them():
    from desktop.ui_automation import _control_snapshot

    assert _control_snapshot(_FakeWrapper("Settings"), 123)["name"] == "Settings"
    assert _control_snapshot(_FakeWrapper("Verification code 482913"), 123) is None
    assert _control_snapshot(_FakeWrapper("sk-abcdefghijklmnopqrstuvwxyz123456"), 123) is None
    assert _control_snapshot(_FakeWrapper("4111 1111 1111 1111"), 123) is None


def test_uia_filters_account_email_labels_before_returning_them():
    from desktop.ui_automation import _control_snapshot

    assert _control_snapshot(_FakeWrapper("Settings"), 123)["name"] == "Settings"
    assert _control_snapshot(_FakeWrapper("Signed in as cherry.user@example.com"), 123) is None
    assert _control_snapshot(_FakeWrapper("cherry.user+work@example.co.in"), 123) is None
