"""Conservative pre-capture guard for privacy-sensitive foreground windows.

This is a local heuristic, not a complete content classifier. It deliberately
fails closed on known credential/payment applications and sensitive title cues.
"""
from __future__ import annotations

import re
import unicodedata


_SENSITIVE_APP_NAMES = {
    "1password.exe",
    "bitwarden.exe",
    "keepass.exe",
    "keepassxc.exe",
    "lastpass.exe",
    "dashlane.exe",
    "authy.exe",
    "keeper password manager.exe",
    "nordpass.exe",
    "enpass.exe",
    "roboform.exe",
    "proton pass.exe",
    "protonpass.exe",
}

_SENSITIVE_TITLE_TERMS = (
    "password",
    "passphrase",
    "recovery code",
    "verification code",
    "one-time code",
    "one time code",
    "otp",
    "private key",
    "seed phrase",
    "secret key",
    "credit card",
    "debit card",
    "payment details",
    "banking",
    "wallet",
    "sign in",
    "log in",
    "login",
    "authentication",
    "windows security",
    "credential",
    "authenticator",
)


def _normalize(value: str) -> str:
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def is_sensitive_foreground_window(application_name: str, window_title: str) -> bool:
    """Return True when known sensitive app identity or title cues are present."""
    app = _normalize(application_name)
    title = _normalize(window_title)
    if not app or not title:
        return True
    if app in {_normalize(name) for name in _SENSITIVE_APP_NAMES}:
        return True
    return any(_normalize(term) in title for term in _SENSITIVE_TITLE_TERMS)
