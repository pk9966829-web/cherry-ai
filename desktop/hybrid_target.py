"""Hybrid UIA + OCR target ranking for advanced computer use.

Combines accessible control metadata with OCR text regions to propose the
best click targets. Proposals are ranked suggestions only — they never
authorize an action. A separate dual-approval click path must still run.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().casefold())


def _similarity(a: str, b: str) -> float:
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if na in nb or nb in na:
        return 0.92
    return SequenceMatcher(None, na, nb).ratio()


# Prefer controls that are typically safe primary actions.
_TYPE_WEIGHT = {
    "Button": 1.0,
    "Hyperlink": 0.95,
    "MenuItem": 0.9,
    "TabItem": 0.85,
    "CheckBox": 0.8,
    "RadioButton": 0.8,
}


def rank_targets(
    *,
    query: str,
    uia_elements: list[dict[str, Any]] | None = None,
    ocr_regions: list[dict[str, Any]] | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    """Rank hybrid targets for a natural-language query.

    Returns scored candidates. Does not click. Does not claim the top
    candidate is correct — confidence is a ranking score only.
    """
    if not isinstance(query, str) or not query.strip() or len(query) > 200:
        raise ValueError("query must be a non-empty string up to 200 characters")
    limit = max(1, min(int(limit), 20))
    uia_elements = uia_elements or []
    ocr_regions = ocr_regions or []

    candidates: list[dict[str, Any]] = []

    for el in uia_elements:
        if not isinstance(el, dict):
            continue
        name = str(el.get("name") or "")
        ctype = str(el.get("control_type") or "")
        sim = _similarity(query, name)
        if sim < 0.45:
            continue
        type_w = _TYPE_WEIGHT.get(ctype, 0.5)
        score = round(0.7 * sim + 0.3 * type_w, 4)
        bounds = el.get("bounds") if isinstance(el.get("bounds"), dict) else {}
        candidates.append({
            "source": "uia",
            "score": score,
            "name": name[:160],
            "control_type": ctype,
            "element_id": el.get("element_id"),
            "bounds": bounds,
            "coordinate_space": el.get("coordinate_space") or "absolute_screen_pixels",
            "rank_reason": f"UIA name similarity={sim:.2f}, type_weight={type_w:.2f}",
        })

    for region in ocr_regions:
        if not isinstance(region, dict):
            continue
        text = str(region.get("text") or "")
        sim = _similarity(query, text)
        if sim < 0.5:
            continue
        conf = float(region.get("confidence") or 0.0) / 100.0
        score = round(0.65 * sim + 0.35 * conf, 4)
        bounds = region.get("bounds") if isinstance(region.get("bounds"), dict) else {}
        candidates.append({
            "source": "ocr",
            "score": score,
            "name": text[:160],
            "control_type": "OCRText",
            "element_id": None,
            "bounds": bounds,
            "coordinate_space": region.get("coordinate_space") or "window_relative_pixels",
            "ocr_confidence": region.get("confidence"),
            "rank_reason": f"OCR text similarity={sim:.2f}, ocr_conf={conf:.2f}",
        })

    candidates.sort(key=lambda c: c["score"], reverse=True)
    top = candidates[:limit]

    return {
        "success": True,
        "query": query.strip()[:200],
        "candidate_count": len(top),
        "candidates": top,
        "application_outcome_verified": False,
        "detail": (
            "Ranked target proposals only. Scores are ranking hints, not proof. "
            "A separate dual-approved click is required before any input is sent."
        ),
        "method": "hybrid_uia_ocr_target_ranker",
    }


def best_uia_element_id(ranking: dict[str, Any]) -> str | None:
    """Return the top UIA element_id if present and score is strong."""
    for c in ranking.get("candidates") or []:
        if c.get("source") == "uia" and c.get("element_id") and float(c.get("score") or 0) >= 0.75:
            return str(c["element_id"])
    return None
