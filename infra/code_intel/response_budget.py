"""Render JSON tool output with optional compact encoding and a token budget.

The budget uses the same deterministic `ceil(chars / 4)` estimate as the
verifiable memory store, so it is independent of tokenizer packages and works
in the base install. When a budget is set, low-ranked list items are dropped
from the end of the largest lists first, then the longest string fields are
shortened; JSON is never cut mid-document.
"""

from __future__ import annotations

import copy
import json
from typing import Any

MIN_MAX_TOKENS = 50
MAX_MAX_TOKENS = 50_000


def estimate_tokens(text: str) -> int:
    """Cheap deterministic token estimate (`ceil(len / 4)`)."""
    return max(1, (len(text) + 3) // 4)


def clamp_max_tokens(value: Any) -> int:
    """Return 0 (disabled) or a budget clamped to [50, 50000]."""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return 0
    if parsed <= 0:
        return 0
    return max(MIN_MAX_TOKENS, min(parsed, MAX_MAX_TOKENS))


def _dumps(payload: Any, compact: bool) -> str:
    if compact:
        return json.dumps(
            payload, ensure_ascii=True, separators=(",", ":"), default=str
        )
    return json.dumps(payload, ensure_ascii=True, indent=2, default=str)


def _mutable_lists(node: Any) -> list[list[Any]]:
    found: list[list[Any]] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            found.append(value)
            for child in value:
                walk(child)

    walk(node)
    return found


def _longest_string(node: Any) -> tuple[int, dict[str, Any] | list[Any], Any] | None:
    best: tuple[int, dict[str, Any] | list[Any], Any] | None = None

    def consider(parent: dict[str, Any] | list[Any], key: Any, text: str) -> None:
        nonlocal best
        if best is None or len(text) > best[0]:
            best = (len(text), parent, key)

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                if isinstance(child, str):
                    consider(value, key, child)
                else:
                    walk(child)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                if isinstance(child, str):
                    consider(value, index, child)
                else:
                    walk(child)

    walk(node)
    return best


def render_json(payload: Any, *, compact: bool = False, max_tokens: int = 0) -> str:
    """Serialize ``payload``; enforce ``max_tokens`` when positive.

    With a budget, list payloads are wrapped as ``{"results": [...],
    "truncated": bool}`` and dict payloads get a boolean ``truncated`` flag.
    """
    budget = clamp_max_tokens(max_tokens)
    if budget == 0:
        return _dumps(payload, bool(compact))

    data: Any = copy.deepcopy(payload)
    if isinstance(data, list):
        data = {"results": data, "truncated": False}
    elif isinstance(data, dict):
        data = dict(data)
        data["truncated"] = False
    else:
        data = {"result": data, "truncated": False}

    text = _dumps(data, bool(compact))
    if estimate_tokens(text) <= budget:
        return text

    while estimate_tokens(text) > budget:
        lists = [item for item in _mutable_lists(data) if item]
        if lists:
            largest = max(lists, key=len)
            largest.pop()
            data["truncated"] = True
        else:
            longest = _longest_string(data)
            if longest is None:
                return _dumps(
                    {
                        "error": "max_tokens budget is too small for this response",
                        "max_tokens": budget,
                        "truncated": True,
                    },
                    bool(compact),
                )
            length, parent, key = longest
            text_now = parent[key]  # type: ignore[index]
            over = max(1, estimate_tokens(text) - budget)
            keep = max(0, length - over * 4)
            shortened = (text_now[:keep] + "...") if keep >= 4 else text_now[:keep]
            if shortened == text_now:
                shortened = text_now[:-1]
            parent[key] = shortened  # type: ignore[index]
            data["truncated"] = True
        text = _dumps(data, bool(compact))
    return text
