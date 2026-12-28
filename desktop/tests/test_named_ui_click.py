from __future__ import annotations

import pytest

from desktop.ui_automation import UIAutomationError, select_unique_named_control


def _control(name, control_type="Button"):
    return object(), {
        "name": name,
        "control_type": control_type,
        "element_id": "a" * 20,
        "bounds": {"left": 0, "top": 0, "right": 10, "bottom": 10},
    }


def test_named_control_requires_exact_unique_label_match():
    wrapper, snapshot = _control("Save   As")
    assert select_unique_named_control([(wrapper, snapshot)], " save as ") == (wrapper, snapshot)
    with pytest.raises(UIAutomationError, match="exactly one"):
        select_unique_named_control([(wrapper, snapshot)], "Sav")


def test_named_control_rejects_ambiguous_labels_and_type_mismatch():
    first = _control("Save", "Button")
    second = _control("Save", "MenuItem")
    with pytest.raises(UIAutomationError, match="exactly one"):
        select_unique_named_control([first, second], "Save")
    assert select_unique_named_control([first, second], "Save", "Button") == first
    with pytest.raises(UIAutomationError, match="exactly one"):
        select_unique_named_control([first], "Save", "Hyperlink")


def test_named_control_rejects_consequential_or_malformed_labels():
    safe = _control("Delete account")
    with pytest.raises(UIAutomationError, match="blocked"):
        select_unique_named_control([safe], "Delete account")
    with pytest.raises(UIAutomationError, match="blocked"):
        select_unique_named_control([_control("Save")], "Submit")
    with pytest.raises(UIAutomationError, match="control characters"):
        select_unique_named_control([_control("Save")], "Save\n")
    with pytest.raises(UIAutomationError, match="supported"):
        select_unique_named_control([_control("Save")], "Save", "Edit")


def test_control_snapshot_excludes_newline_injected_accessible_labels():
    from desktop.ui_automation import _control_snapshot

    class Info:
        control_type = "Button"
        name = "Save\nDelete"
        automation_id = "save"

        @staticmethod
        def is_visible():
            return True

        @staticmethod
        def is_enabled():
            return True

    class Rect:
        left, top, right, bottom = 0, 0, 10, 10

    class Wrapper:
        element_info = Info()

        @staticmethod
        def rectangle():
            return Rect()

    assert _control_snapshot(Wrapper(), 123) is None
