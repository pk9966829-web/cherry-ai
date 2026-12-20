"""Deterministic, privacy-conscious extraction for CHERRY AI call records.

Only caller utterances drive intent fields; receptionist prompts are excluded so a
polite question about urgency/callback does not falsely mark a request.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


MAX_TRANSCRIPT_CHARS = 16_000
MAX_SUMMARY_CHARS = 1_200
MAX_FIELD_CHARS = 500

_CALLER_LINE = re.compile(r"^\s*Caller\s*:\s*(.*?)\s*$", re.IGNORECASE)
_NAME_PATTERNS = (
    re.compile(r"\bmy name(?:\s+is|'s)\s+([A-Za-z][A-Za-z .'-]{0,79})", re.IGNORECASE),
    re.compile(r"\bthis is\s+([A-Za-z][A-Za-z .'-]{0,79})", re.IGNORECASE),
)
_PURPOSE_PATTERNS = (
    re.compile(r"\b(?:i am|i'm|im) calling (?:about|regarding|for|to ask about)\s+(.+?)(?:[.!?]|$)", re.IGNORECASE),
    re.compile(r"\b(?:the reason for my call is|i wanted to ask about|i need help with)\s+(.+?)(?:[.!?]|$)", re.IGNORECASE),
)
_CALLBACK_PATTERNS = (
    re.compile(r"\b(?:please |can you |could you )?(?:call|contact) me back\b", re.IGNORECASE),
    re.compile(r"\b(?:call me|return my call|callback|call back)\b", re.IGNORECASE),
)
_CALLBACK_TIME = re.compile(
    r"\b(?:call me back|call me|contact me)\s+(?:(?:at|on|after|before)\s+)?"
    r"(tomorrow|today|this afternoon|this evening|tonight|next\s+[a-z]+|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"\d{1,2}(?::\d{2})?\s*(?:am|pm))",
    re.IGNORECASE,
)
_URGENT_PATTERNS = (
    re.compile(r"\b(?:this is an emergency|urgent(?:ly)?|immediately|as soon as possible|right away|life[- ]threatening)\b", re.IGNORECASE),
)
_NEGATED_URGENT = re.compile(r"\b(?:not urgent|isn't urgent|is not an emergency|no emergency)\b", re.IGNORECASE)


@dataclass(frozen=True)
class CallAnalysis:
    caller_utterances: tuple[str, ...]
    caller_name: str
    purpose: str
    urgency: str
    callback_requested: bool
    callback_time: str
    summary: str
    transcript: str


def _clean_field(value: str, limit: int = MAX_FIELD_CHARS) -> str:
    value = " ".join(value.split()).strip(" ,;:-")
    return value[:limit]


def analyze_transcript(transcript: str | None) -> CallAnalysis:
    """Extract fields conservatively from labeled caller speech."""
    bounded = (transcript or "")[:MAX_TRANSCRIPT_CHARS]
    caller_lines = tuple(
        cleaned for line in bounded.splitlines()
        if (match := _CALLER_LINE.match(line))
        and (cleaned := _clean_field(match.group(1)))
    )
    caller_text = " ".join(caller_lines)
    caller_name = ""
    for pattern in _NAME_PATTERNS:
        match = pattern.search(caller_text)
        if match:
            caller_name = _clean_field(match.group(1), 80)
            # Avoid capturing a trailing clause as part of the person's name.
            caller_name = re.split(r"[.!?]|\b(?:and|but|i am|i'm|im)\b", caller_name, maxsplit=1, flags=re.IGNORECASE)[0].strip().strip(",;:-")
            break

    purpose = ""
    for pattern in _PURPOSE_PATTERNS:
        match = pattern.search(caller_text)
        if match:
            purpose = _clean_field(match.group(1))
            break

    callback_requested = any(pattern.search(caller_text) for pattern in _CALLBACK_PATTERNS)
    callback_time_match = _CALLBACK_TIME.search(caller_text) if callback_requested else None
    callback_time = _clean_field(callback_time_match.group(1), 100) if callback_time_match else ""

    urgency = "unknown" if not caller_text else "normal"
    if caller_text and not _NEGATED_URGENT.search(caller_text):
        if any(pattern.search(caller_text) for pattern in _URGENT_PATTERNS):
            urgency = "urgent"

    caller_summary = _clean_field(caller_text, MAX_SUMMARY_CHARS)
    if not caller_summary:
        summary = "No caller transcript captured; caller details need manual review."
    else:
        pieces = []
        if caller_name:
            pieces.append(f"Caller: {caller_name}.")
        if purpose:
            pieces.append(f"Purpose: {purpose}.")
        pieces.append(f"Urgency: {urgency}.")
        if callback_requested:
            pieces.append("Callback requested" + (f" for {callback_time}." if callback_time else "."))
        if not purpose and not caller_name:
            pieces.append(f"Caller message: {caller_summary}")
        summary = " ".join(pieces)[:MAX_SUMMARY_CHARS]

    return CallAnalysis(
        caller_utterances=caller_lines,
        caller_name=caller_name,
        purpose=purpose,
        urgency=urgency,
        callback_requested=callback_requested,
        callback_time=callback_time,
        summary=summary,
        transcript=bounded,
    )
