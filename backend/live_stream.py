"""Incremental parse of streamed planner JSON.

Partial or invalid JSON yields whatever complete step objects are already
visible. Nothing here authorizes an action.
"""
from __future__ import annotations

import json
import re
from typing import Any


def parse_partial_plan(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
    parsed: dict[str, Any] = {}
    try:
        loaded = json.loads(raw)
        if isinstance(loaded, dict):
            parsed = loaded
    except json.JSONDecodeError:
        parsed = {}
    steps = parsed.get("steps") if isinstance(parsed.get("steps"), list) else _complete_steps(raw)
    watching = parsed.get("watching") if isinstance(parsed.get("watching"), list) else []
    speak = str(parsed.get("speak") or "")
    if not speak:
        match = re.search(r'"speak"\s*:\s*"([^"]*)"', raw)
        if match:
            speak = match.group(1)
    return {
        "speak": speak[:400],
        "watching": [item for item in watching if isinstance(item, dict)],
        "steps": [item for item in steps if isinstance(item, dict) and item.get("capability")],
        "complete": bool(parsed),
    }


def _complete_steps(text: str) -> list[dict[str, Any]]:
    marker = text.find('"steps"')
    if marker < 0:
        return []
    start = text.find("[", marker)
    if start < 0:
        return []
    found: list[dict[str, Any]] = []
    depth = 0
    obj_start = -1
    in_string = False
    escape = False
    for index, char in enumerate(text[start + 1 :], start + 1):
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
            continue
        if char == "{":
            if depth == 0:
                obj_start = index
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0 and obj_start >= 0:
                chunk = text[obj_start : index + 1]
                try:
                    item = json.loads(chunk)
                except json.JSONDecodeError:
                    item = None
                if isinstance(item, dict):
                    found.append(item)
                obj_start = -1
        elif char == "]" and depth == 0:
            break
    return found


def iter_sse_deltas(lines: Any) -> Any:
    for raw in lines:
        if isinstance(raw, bytes):
            line = raw.decode("utf-8", errors="replace")
        else:
            line = str(raw)
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            continue
        choices = payload.get("choices") if isinstance(payload, dict) else None
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            continue
        delta = choices[0].get("delta") if isinstance(choices[0].get("delta"), dict) else {}
        content = delta.get("content")
        if isinstance(content, str) and content:
            yield content
        message = choices[0].get("message") if isinstance(choices[0].get("message"), dict) else {}
        full = message.get("content")
        if isinstance(full, str) and full:
            yield full
