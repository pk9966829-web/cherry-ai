"""Strict OCR-based state checks for explicitly requested post-action verification."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from typing import Any


# Change baselines stay in executor memory and contain only keyed fingerprints.
# A process-local key prevents a retained receipt or memory dump from trivially
# revealing common OCR words and accessible labels.
_CHANGE_FINGERPRINT_KEY = secrets.token_bytes(32)


def _contains_sensitive_text(value: Any) -> bool:
    """Use the same local high-confidence detector at verification boundaries."""
    from desktop.screen_vision import contains_sensitive_ocr_content
    if isinstance(value, str):
        return contains_sensitive_ocr_content(value)
    if isinstance(value, dict):
        return any(_contains_sensitive_text(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_sensitive_text(item) for item in value)
    return False


def _tokens(value: str) -> list[str]:
    return re.findall(r"\w+", value.casefold(), flags=re.UNICODE)


def _fingerprint(value: str) -> str:
    return hmac.new(
        _CHANGE_FINGERPRINT_KEY, value.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def _context_fingerprints(observation: Any) -> dict[str, Any] | None:
    """Return bounded fingerprints only for a stable, identified observation."""
    if not isinstance(observation, dict):
        return None
    # Fingerprints must not be created from a partially redacted or caller-built
    # observation. Scan every metadata field before extracting any evidence.
    if _contains_sensitive_text(observation):
        return None
    regions = observation.get("text_regions")
    elements = observation.get("interactive_elements")
    if isinstance(regions, list) and any(
        _contains_sensitive_text(region.get("text"))
        for region in regions[:30] if isinstance(region, dict)
    ):
        return None
    if isinstance(elements, list) and any(
        _contains_sensitive_text(element.get("name"))
        for element in elements[:60] if isinstance(element, dict)
    ):
        return None
    foreground = observation.get("foreground_window")
    identity = foreground.get("window_identity") if isinstance(foreground, dict) else None
    app_name = observation.get("application_name")
    if (not isinstance(identity, str) or not identity
            or not isinstance(app_name, str) or not app_name.strip()
            or observation.get("window_identity_consistent") is not True
            or observation.get("window_consistent") is False):
        return None

    source_status = observation.get("source_status")
    captured_at = observation.get("source_captured_at")
    source_observations = observation.get("source_observations")
    if not isinstance(source_status, dict) or not isinstance(captured_at, dict):
        return None
    uia_source = source_observations.get("ui_automation") if isinstance(source_observations, dict) else None
    if isinstance(uia_source, dict) and uia_source.get("truncated") is True:
        return None

    signals: dict[str, list[str]] = {}
    if (source_status.get("ocr") == "available"
            and isinstance(captured_at.get("ocr"), str)
            and isinstance(observation.get("text_regions"), list)):
        ocr_items: set[str] = set()
        for region in observation["text_regions"][:30]:
            if not isinstance(region, dict) or not isinstance(region.get("text"), str):
                continue
            try:
                confidence = float(region.get("confidence"))
            except (TypeError, ValueError):
                continue
            if confidence < 70 or confidence > 100:
                continue
            tokens = _tokens(region["text"][:500])
            if not tokens:
                continue
            bounds = region.get("bounds")
            if isinstance(bounds, dict) and all(
                isinstance(bounds.get(key), int) and not isinstance(bounds.get(key), bool)
                for key in ("left", "top", "right", "bottom")
            ):
                geometry = ":".join(str(bounds[key]) for key in ("left", "top", "right", "bottom"))
            else:
                geometry = ""
            ocr_items.add(_fingerprint(" ".join(tokens) + "|" + geometry))
        if ocr_items:
            signals["ocr"] = sorted(ocr_items)[:200]

    if (source_status.get("ui_automation") == "available"
            and isinstance(captured_at.get("ui_automation"), str)
            and isinstance(observation.get("interactive_elements"), list)):
        ui_items: set[str] = set()
        for element in observation["interactive_elements"][:60]:
            if (not isinstance(element, dict) or element.get("visible") is not True
                    or element.get("enabled") is not True
                    or not isinstance(element.get("name"), str)
                    or not isinstance(element.get("control_type"), str)):
                continue
            bounds = element.get("bounds")
            if isinstance(bounds, dict) and all(
                isinstance(bounds.get(key), int) and not isinstance(bounds.get(key), bool)
                for key in ("left", "top", "right", "bottom")
            ):
                geometry = ":".join(str(bounds[key]) for key in ("left", "top", "right", "bottom"))
            else:
                geometry = ""
            material = "|".join((
                element["control_type"][:40], element["name"][:160], geometry,
            ))
            ui_items.add(_fingerprint(material))
        if ui_items:
            signals["ui_automation"] = sorted(ui_items)[:60]

    if not signals:
        return None
    return {
        "application_name": app_name.strip(),
        "window_identity": identity,
        "signals": signals,
    }


def build_screen_change_baseline(observation: dict[str, Any]) -> dict[str, Any] | None:
    """Create an ephemeral same-window baseline without retaining screen text."""
    return _context_fingerprints(observation)


def verify_screen_context_change(
    baseline: dict[str, Any] | None,
    observation: dict[str, Any],
    *,
    minimum_change_score: int = 10,
    expected_application_name: str | None = None,
) -> dict[str, Any]:
    """Conservatively compare fresh OCR/UIA fingerprints for the same window."""
    if (isinstance(minimum_change_score, bool) or not isinstance(minimum_change_score, int)
            or not 5 <= minimum_change_score <= 100):
        raise ValueError("Minimum screen change score must be an integer from 5 to 100.")
    if expected_application_name is not None and (
        not isinstance(expected_application_name, str)
        or not 1 <= len(expected_application_name.strip()) <= 128
        or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in expected_application_name)
        or _contains_sensitive_text(expected_application_name)
    ):
        raise ValueError("Expected application name must contain 1 to 128 characters without control characters.")

    current = _context_fingerprints(observation)
    common = {
        "verified": False,
        "method": "same_foreground_ocr_uia_fingerprint_change",
        "minimum_change_score": minimum_change_score,
    }
    if not isinstance(baseline, dict) or current is None:
        return {**common, "change_score": None, "detail": "A stable, identified screen baseline and fresh observation are required."}
    expected_app = expected_application_name.strip() if isinstance(expected_application_name, str) else None
    if expected_app and current["application_name"].casefold() != expected_app.casefold():
        return {**common, "change_score": None, "detail": "The foreground executable did not match the expected application."}
    if (baseline.get("application_name", "").casefold() != current["application_name"].casefold()
            or baseline.get("window_identity") != current["window_identity"]):
        return {**common, "change_score": None, "detail": "Foreground application identity changed; screen change was not verified."}

    prior_signals = baseline.get("signals")
    if not isinstance(prior_signals, dict):
        return {**common, "change_score": None, "detail": "The screen baseline is invalid."}
    source_scores: dict[str, float] = {}
    for source in sorted(set(prior_signals) & set(current["signals"])):
        before = prior_signals.get(source)
        after = current["signals"].get(source)
        if not isinstance(before, list) or not isinstance(after, list):
            continue
        before_set, after_set = set(before), set(after)
        if not before_set or not after_set:
            continue
        union = before_set | after_set
        source_scores[source] = round(100 * len(before_set ^ after_set) / len(union), 1)
    if not source_scores:
        return {**common, "change_score": None, "detail": "No comparable OCR or UI Automation evidence was available."}

    score = round(sum(source_scores.values()) / len(source_scores), 1)
    verified = score >= minimum_change_score
    return {
        **common,
        "verified": verified,
        "change_score": score,
        "source_change_scores": source_scores,
        "detail": (
            "Fresh OCR/UI Automation fingerprints changed in the same foreground window. This is a visual-change signal only, not proof that the requested application action succeeded."
            if verified else
            "The observed OCR/UI Automation change did not meet the required threshold; application success remains unverified."
        ),
    }


def verify_expected_screen_text(
    observation: dict[str, Any],
    expected_text: str,
    *,
    minimum_confidence: int = 70,
    expected_application_name: str | None = None,
) -> dict[str, Any]:
    """Verify a contiguous exact token phrase in OCR regions above a confidence floor."""
    if not isinstance(observation, dict):
        raise ValueError("Screen observation must be an object.")
    if (not isinstance(expected_text, str) or not 1 <= len(expected_text.strip()) <= 200
            or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in expected_text)
            or _contains_sensitive_text(expected_text)):
        raise ValueError("Expected text must contain 1 to 200 non-sensitive characters without control characters.")
    if isinstance(minimum_confidence, bool) or not isinstance(minimum_confidence, int) or not 35 <= minimum_confidence <= 95:
        raise ValueError("Minimum OCR confidence must be an integer from 35 to 95.")

    expected_tokens = _tokens(expected_text.strip())
    if not expected_tokens:
        raise ValueError("Expected text must contain searchable letters or numbers.")

    app_name = observation.get("application_name")
    if expected_application_name is not None:
        if (not isinstance(expected_application_name, str) or not 1 <= len(expected_application_name.strip()) <= 128
                or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in expected_application_name)
                or _contains_sensitive_text(expected_application_name)):
            raise ValueError("Expected application name must contain 1 to 128 non-sensitive characters without control characters.")
        app_matches = isinstance(app_name, str) and app_name.casefold() == expected_application_name.strip().casefold()
        if not app_matches:
            return {
                "verified": False,
                "method": "foreground_app_and_ocr_exact_token_phrase",
                "detail": "The foreground executable did not match the expected application.",
                "expected_application_name": expected_application_name.strip(),
                "observed_application_name": app_name if isinstance(app_name, str) else None,
            }

    regions = observation.get("text_regions")
    if not isinstance(regions, list):
        regions = []
    words: list[tuple[str, float]] = []
    for region in regions[:30]:
        if not isinstance(region, dict) or not isinstance(region.get("text"), str):
            continue
        try:
            confidence = float(region.get("confidence"))
        except (TypeError, ValueError):
            continue
        if confidence < 0 or confidence > 100:
            continue
        for token in _tokens(region["text"]):
            words.append((token, confidence))

    width = len(expected_tokens)
    matches = []
    for index in range(0, len(words) - width + 1):
        window = words[index:index + width]
        if [word for word, _ in window] == expected_tokens:
            confidence_values = [confidence for _, confidence in window]
            matches.append(confidence_values)

    if not matches:
        return {
            "verified": False,
            "method": "foreground_app_and_ocr_exact_token_phrase",
            "detail": "The expected text phrase was not found as a contiguous OCR token sequence.",
            "expected_text": expected_text.strip(),
            "minimum_confidence": minimum_confidence,
        }

    best = max(matches, key=lambda values: min(values))
    phrase_confidence = min(best)
    verified = phrase_confidence >= minimum_confidence
    return {
        "verified": verified,
        "method": "foreground_app_and_ocr_exact_token_phrase",
        "detail": (
            "The expected phrase was found in fresh foreground OCR with every phrase token meeting the confidence threshold."
            if verified else
            "The phrase was found, but at least one OCR token was below the required confidence threshold."
        ),
        "expected_text": expected_text.strip(),
        "minimum_confidence": minimum_confidence,
        "minimum_observed_confidence": phrase_confidence,
        "matched_occurrences": len(matches),
    }


def verify_expected_control(
    observation: dict[str, Any],
    expected_name: str,
    *,
    control_type: str | None = None,
    expected_application_name: str | None = None,
) -> dict[str, Any]:
    """Verify one unique visible, enabled UIA control using exact label normalization."""
    if not isinstance(observation, dict):
        raise ValueError("UI Automation observation must be an object.")
    if (not isinstance(expected_name, str) or not 1 <= len(expected_name.strip()) <= 160
            or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in expected_name)
            or _contains_sensitive_text(expected_name)):
        raise ValueError("Expected control label must contain 1 to 160 non-sensitive characters without control characters.")
    allowed_types = {"Button", "Hyperlink", "MenuItem", "TabItem", "CheckBox", "RadioButton"}
    if control_type is not None and control_type not in allowed_types:
        raise ValueError("Expected control type is not supported.")
    if expected_application_name is not None:
        if (not isinstance(expected_application_name, str) or not 1 <= len(expected_application_name.strip()) <= 128
                or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in expected_application_name)
                or _contains_sensitive_text(expected_application_name)):
            raise ValueError("Expected application name must contain 1 to 128 non-sensitive characters without control characters.")
        app_name = observation.get("application_name")
        if not isinstance(app_name, str) or app_name.casefold() != expected_application_name.strip().casefold():
            return {
                "verified": False,
                "method": "windows_uia_exact_unique_visible_enabled_control",
                "detail": "The foreground executable did not match the expected application; UI controls were not verified.",
                "expected_application_name": expected_application_name.strip(),
            }

    elements = observation.get("elements")
    if not isinstance(elements, list):
        elements = []
    # The Windows inspector caps normal observations at 60 controls and marks
    # truncation explicitly. A positive uniqueness claim is unsafe when the
    # full actionable-control set was not observed.
    if observation.get("truncated") is True:
        return {
            "verified": False,
            "method": "windows_uia_exact_unique_visible_enabled_control",
            "detail": "The UI Automation control list was truncated; uniqueness cannot be established and verification fails closed.",
            "expected_name": expected_name.strip(),
            "control_type": control_type,
            "matching_control_count": None,
            "observation_truncated": True,
        }
    normalized_expected = re.sub(r"\s+", " ", expected_name.strip()).casefold()
    matches = []
    for element in elements[:60]:
        if not isinstance(element, dict) or not isinstance(element.get("name"), str):
            continue
        normalized_name = re.sub(r"\s+", " ", element["name"].strip()).casefold()
        if normalized_name != normalized_expected:
            continue
        if control_type is not None and element.get("control_type") != control_type:
            continue
        if element.get("visible") is not True or element.get("enabled") is not True:
            continue
        matches.append(element)

    verified = len(matches) == 1
    detail = (
        "Exactly one visible and enabled accessible control matched the requested label and control type."
        if verified else
        "The expected label did not resolve to exactly one visible, enabled accessible control; missing or ambiguous matches fail closed."
    )
    result = {
        "verified": verified,
        "method": "windows_uia_exact_unique_visible_enabled_control",
        "detail": detail,
        "expected_name": expected_name.strip(),
        "control_type": control_type,
        "matching_control_count": len(matches),
    }
    if verified:
        result["matched_control"] = {
            "name": matches[0]["name"],
            "control_type": matches[0]["control_type"],
            "bounds": matches[0].get("bounds"),
            "coordinate_space": matches[0].get("coordinate_space"),
        }
    return result

def add_verification_guidance(result: dict[str, Any]) -> dict[str, Any]:
    """Attach deterministic next-step guidance without changing verification truth."""
    if not isinstance(result, dict):
        raise ValueError("Verification result must be an object.")
    enriched = dict(result)
    if enriched.get("verified") is True:
        enriched["diagnostic_code"] = None
        enriched["recommended_action"] = None
        return enriched

    detail = str(enriched.get("detail") or "").casefold()
    if "foreground" in detail or "window identity" in detail or "focus" in detail:
        code = "foreground_changed"
        action = "Return to the intended application and window, then run a new screen inspection. Do not repeat the previous action."
    elif "baseline" in detail and ("missing" in detail or "older" in detail or "invalid" in detail):
        code = "screen_baseline_unavailable"
        action = "Inspect the intended window again to create a fresh baseline, then retry only the verification."
    elif "truncated" in detail or "ambiguous" in detail or "exactly one" in detail:
        code = "control_not_unique"
        action = "Keep the intended window visible, close unrelated menus or panels, and inspect controls again. Do not click an ambiguous match."
    elif "not found" in detail or "did not meet" in detail or "not verified" in detail:
        code = "expected_result_not_visible"
        action = "Check whether the application finished loading and whether the expected result is visible. Re-inspect; use manual confirmation only after personally checking the screen."
    elif "ocr" in detail or "automation" in detail or "observation" in detail or "capture" in detail:
        code = "screen_observation_unavailable"
        action = "Restore the target window and check Windows accessibility permissions and Tesseract OCR installation/language data, then retry observation only."
    else:
        code = "verification_inconclusive"
        action = "Keep the task paused. Inspect the target application manually and either correct the visible issue or explicitly confirm the result after checking it."

    enriched["diagnostic_code"] = code
    enriched["recommended_action"] = action
    enriched["retry_safety"] = "observation_only_native_action_not_replayed"
    return enriched
