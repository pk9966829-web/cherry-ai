"""Post-action verification helpers for advanced computer use.

These checks improve honesty after an input was delivered:
- text_present: needle found in OCR/observed text
- control_present: UIA element still matches expected name/type
- screen_changed: perceptual hash delta of the foreground window

They never authorize further actions. A positive check is evidence, not proof
of the user's high-level goal.
"""
from __future__ import annotations

import hashlib
import os
import re
from typing import Any


class ActionVerifyError(RuntimeError):
    pass


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").casefold())


def verify_text_present(
    *,
    haystack: str,
    needle: str,
    min_ratio: float = 1.0,
) -> dict[str, Any]:
    """Check whether needle appears in observed text (exact or normalized)."""
    if not isinstance(needle, str) or not needle.strip() or len(needle) > 300:
        raise ActionVerifyError("needle must be 1–300 characters")
    if not isinstance(haystack, str):
        raise ActionVerifyError("haystack must be a string")

    raw_hit = needle in haystack
    norm_hit = _norm(needle) in _norm(haystack)
    present = raw_hit or norm_hit
    confidence = 1.0 if raw_hit else (0.85 if norm_hit else 0.0)

    return {
        "success": True,
        "check": "text_present",
        "present": present,
        "confidence": confidence,
        "needle": needle[:300],
        "application_outcome_verified": bool(present and confidence >= min_ratio),
        "detail": (
            "Text presence check against observed OCR/UI text only. "
            "A match is evidence the string appeared, not proof the goal completed."
        ),
        "method": "normalized_substring_match",
    }


def verify_control_present(
    *,
    elements: list[dict[str, Any]],
    name: str | None = None,
    element_id: str | None = None,
    control_type: str | None = None,
) -> dict[str, Any]:
    """Check whether a UIA element is still present in a fresh element list."""
    if not isinstance(elements, list):
        raise ActionVerifyError("elements must be a list")
    matches = []
    for el in elements:
        if not isinstance(el, dict):
            continue
        if element_id and el.get("element_id") != element_id:
            continue
        if name and _norm(str(el.get("name") or "")) != _norm(name):
            continue
        if control_type and str(el.get("control_type") or "") != control_type:
            continue
        if element_id or name or control_type:
            matches.append(el)

    present = len(matches) >= 1
    ambiguous = len(matches) > 1
    return {
        "success": True,
        "check": "control_present",
        "present": present,
        "ambiguous": ambiguous,
        "match_count": len(matches),
        "confidence": 0.0 if not present else (0.7 if ambiguous else 0.95),
        "application_outcome_verified": present and not ambiguous,
        "detail": (
            "UIA control presence check only. Presence is not proof the control "
            "is in the desired state (e.g. checked/enabled after click)."
        ),
        "method": "uia_element_list_match",
    }


def _average_hash(pixels: bytes, width: int, height: int) -> str:
    """Tiny average-hash over grayscale bytes (width*height bytes)."""
    if width < 8 or height < 8 or len(pixels) < width * height:
        raise ActionVerifyError("image too small for hash")
    # Downsample to 8x8
    vals: list[float] = []
    for y in range(8):
        for x in range(8):
            sx = int(x * width / 8)
            sy = int(y * height / 8)
            vals.append(pixels[sy * width + sx])
    avg = sum(vals) / len(vals)
    bits = "".join("1" if v >= avg else "0" for v in vals)
    # Pack to hex
    value = int(bits, 2)
    return f"{value:016x}"


def hamming_distance_hex(a: str, b: str) -> int:
    if len(a) != len(b):
        raise ActionVerifyError("hash length mismatch")
    x = int(a, 16) ^ int(b, 16)
    return x.bit_count()


def capture_foreground_hash() -> dict[str, Any]:
    """Capture a tiny perceptual hash of the foreground window (no OCR, no upload)."""
    if os.name != "nt":
        raise ActionVerifyError("Screen hash is available only on Windows.")
    try:
        from PIL import ImageGrab, ImageOps
        import ctypes
        from ctypes import wintypes
    except ImportError as exc:
        raise ActionVerifyError("Pillow is required for screen hash verification") from exc

    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        raise ActionVerifyError("No foreground window")
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise ActionVerifyError("Could not read window bounds")
    left, top, right, bottom = map(int, (rect.left, rect.top, rect.right, rect.bottom))
    if right - left < 16 or bottom - top < 16:
        raise ActionVerifyError("Window too small")

    image = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
    try:
        gray = ImageOps.grayscale(image)
        small = gray.resize((64, 64))
        pixels = small.tobytes()
        digest = _average_hash(pixels, 64, 64)
        sha = hashlib.sha256(pixels).hexdigest()[:16]
        return {
            "success": True,
            "aHash": digest,
            "sha16": sha,
            "bounds": {"left": left, "top": top, "right": right, "bottom": bottom},
            "method": "foreground_window_average_hash_64",
            "screenshot_retained": False,
            "application_outcome_verified": False,
            "detail": "Perceptual hash captured for later change comparison only.",
        }
    finally:
        image.close()


def verify_screen_changed(
    *,
    before_hash: str,
    after_hash: str,
    max_distance_for_same: int = 6,
) -> dict[str, Any]:
    """Compare two aHash values; report whether the screen likely changed."""
    if not isinstance(before_hash, str) or not isinstance(after_hash, str):
        raise ActionVerifyError("hashes must be strings")
    dist = hamming_distance_hex(before_hash, after_hash)
    changed = dist > max_distance_for_same
    return {
        "success": True,
        "check": "screen_changed",
        "changed": changed,
        "hamming_distance": dist,
        "threshold": max_distance_for_same,
        "confidence": min(1.0, dist / 16.0),
        "application_outcome_verified": False,
        "detail": (
            "Perceptual hash delta only. A change means pixels differed, not that "
            "the intended application outcome occurred."
        ),
        "method": "ahash_hamming_distance",
    }
