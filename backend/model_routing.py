"""Task-aware routing for configured OpenAI-compatible model providers."""
from __future__ import annotations
import os
import re
from typing import Any, Mapping

_ROUTE_ENV = {
    "coding": "VOSI_MODEL_ROUTE_CODING",
    "research": "VOSI_MODEL_ROUTE_RESEARCH",
    "vision": "VOSI_MODEL_ROUTE_VISION",
    "fast": "VOSI_MODEL_ROUTE_FAST",
    "general": "VOSI_MODEL_ROUTE_GENERAL",
}
_KEYWORDS = {
    "coding": ("code", "coding", "program", "debug", "bug", "repository", "github", "pull request", "pytest", "test suite", "refactor", "compile", "build app"),
    "research": ("research", "sources", "citations", "compare evidence", "latest news", "investigate", "market analysis", "literature review"),
    "vision": ("image", "photo", "picture", "screenshot", "screen", "visual", "video", "look at this", "what is in"),
    "fast": ("quick", "briefly", "one sentence", "simple question", "convert ", "calculate ", "what time"),
}

def classify_task(message: str) -> str:
    """Choose a model preference category; this never grants execution permissions."""
    text = re.sub(r"\s+", " ", str(message or "").lower()).strip()
    if not text:
        return "general"
    def matches(term: str) -> bool:
        if " " in term:
            return term in text
        return re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text) is not None

    scores = {category: sum(1 for term in terms if matches(term)) for category, terms in _KEYWORDS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] >= 1 else "general"

def order_providers_for_task(message: str, providers: list[Mapping[str, Any]], route_preferences: Mapping[str, str] | None = None) -> tuple[list[dict[str, Any]], str, str | None]:
    """Move an explicitly configured route target first while preserving failover."""
    category = classify_task(message)
    preferences = dict(route_preferences or {})
    if route_preferences is None:
        preferences = {key: os.getenv(env_name, "").strip() for key, env_name in _ROUTE_ENV.items()}
    requested = str(preferences.get(category) or "").strip()
    ordered = [dict(item) for item in providers if isinstance(item, Mapping)]
    if not requested:
        from local_model import promote_for_category
        synthetic = {env_name: str(preferences.get(key) or "") for key, env_name in _ROUTE_ENV.items()}
        synthetic["VOSI_LOCAL_ONLY"] = os.getenv("VOSI_LOCAL_ONLY", "")
        promoted = promote_for_category(ordered, category, synthetic)
        selected = str(promoted[0].get("name") or "") if promoted and promoted != ordered else None
        if selected and promoted != ordered:
            return promoted, category, selected
        return ordered, category, None
    index = next((i for i, item in enumerate(ordered) if str(item.get("name") or "").strip().lower() == requested.lower()), None)
    if index is None:
        return ordered, category, None
    selected = ordered.pop(index)
    return [selected, *ordered], category, str(selected.get("name") or requested)
