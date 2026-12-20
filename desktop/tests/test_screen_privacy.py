from desktop.screen_privacy import is_sensitive_foreground_window


def test_known_password_manager_apps_are_blocked():
    for app in ("1Password.exe", "Bitwarden.exe", "KeePass.exe", "Authy.exe"):
        assert is_sensitive_foreground_window(app, "Vault")


def test_sensitive_window_title_cues_are_blocked():
    titles = (
        "Enter password",
        "Recovery Code",
        "One-time code",
        "Private key export",
        "Credit Card Details",
        "Windows Security",
        "Sign in to account",
    )
    for title in titles:
        assert is_sensitive_foreground_window("browser.exe", title)


def test_normal_productivity_windows_are_not_blocked():
    assert not is_sensitive_foreground_window("notepad.exe", "Untitled - Notepad")
    assert not is_sensitive_foreground_window("chrome.exe", "Documentation - Browser")
    assert not is_sensitive_foreground_window("code.exe", "project.py - Visual Studio Code")


def test_missing_window_identity_fails_closed():
    assert is_sensitive_foreground_window("", "Editor")
    assert is_sensitive_foreground_window("editor.exe", "")
