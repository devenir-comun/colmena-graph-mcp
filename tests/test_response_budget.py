"""Tests for compact/max_tokens JSON rendering."""

from __future__ import annotations

import json

from infra.code_intel.response_budget import (
    clamp_max_tokens,
    estimate_tokens,
    render_json,
)


def test_compact_removes_whitespace_and_roundtrips():
    payload = {"items": [{"name": "a"}, {"name": "b"}], "ok": True}
    pretty = render_json(payload)
    compact = render_json(payload, compact=True)
    assert "\n" in pretty
    assert "\n" not in compact
    assert len(compact) < len(pretty)
    assert json.loads(compact) == payload


def test_max_tokens_trims_largest_list_first_and_keeps_metadata():
    payload = {
        "items": [{"name": f"item-{i}", "detail": "x" * 30} for i in range(40)],
        "summary": "short",
    }
    out = render_json(payload, compact=True, max_tokens=100)
    data = json.loads(out)
    assert estimate_tokens(out) <= 100
    assert data["truncated"] is True
    assert data["summary"] == "short"
    assert len(data["items"]) < 40


def test_max_tokens_list_payload_wraps_results():
    payload = [{"name": f"s{i}", "doc": "y" * 40} for i in range(30)]
    out = render_json(payload, compact=True, max_tokens=80)
    data = json.loads(out)
    assert isinstance(data, dict)
    assert data["truncated"] is True
    assert estimate_tokens(out) <= 80
    assert all(isinstance(item, dict) for item in data["results"])


def test_max_tokens_shortens_long_strings_once_lists_are_empty():
    payload = {"text": "z" * 4000, "nested": {"blob": "q" * 4000}}
    out = render_json(payload, compact=True, max_tokens=100)
    data = json.loads(out)
    assert estimate_tokens(out) <= 100
    assert data["truncated"] is True
    assert len(data["text"]) < 4000
    assert len(data["nested"]["blob"]) < 4000


def test_budget_disabled_and_clamping():
    payload = {"a": [1, 2, 3]}
    assert json.loads(render_json(payload, max_tokens=0)) == payload
    assert clamp_max_tokens(0) == 0
    assert clamp_max_tokens(-5) == 0
    assert clamp_max_tokens("nope") == 0
    assert clamp_max_tokens(1) == 50
    assert clamp_max_tokens(999999) == 50_000
