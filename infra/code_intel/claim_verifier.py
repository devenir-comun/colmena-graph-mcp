"""Deterministic claim verifier — audits LLM statements against the AST code graph.

"Nothing is guessed": checks claims like 'no_callers', 'no_importers', 'symbol_exists',
and 'no_core_violation' directly against the OntologyGraph.
"""

from __future__ import annotations

import re

from core.structural_invariants import validate_graph_invariants
from infra.code_intel.boundary_profiles import _normalize_path, _path_match, _subject_matches
from infra.code_intel.impact_analyzer import analyze_file_impact, analyze_impact, resolve_symbol
from infra.code_intel.ontology_builder import OntologyGraph


def _endpoint_target(target: str) -> tuple[str | None, str]:
    match = re.match(
        r"^\s*(?:(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\s+)?(/\S*)\s*$",
        target,
        re.IGNORECASE,
    )
    if not match:
        return None, target
    return (match.group(1).upper() if match.group(1) else None), _normalize_path(match.group(2))


def _profile_boundaries(profile_data: dict | None, kind: str) -> list[dict]:
    if not isinstance(profile_data, dict):
        return []
    boundaries = profile_data.get("boundaries", [])
    return [
        item for item in boundaries
        if isinstance(item, dict) and item.get("kind") == kind
    ]


def _profile_links(profile_data: dict | None) -> list[dict]:
    if not isinstance(profile_data, dict):
        return []
    links = profile_data.get("links", [])
    return [item for item in links if isinstance(item, dict)]


def verify_claim(
    graph: OntologyGraph, claim_type: str, target: str, profile_data: dict | None = None,
) -> dict:
    """Verify an architectural or usage claim against the deterministic code graph."""
    ctype = (claim_type or "").strip().lower()

    if ctype in ("no_callers", "unused_symbol"):
        imp = analyze_impact(graph, target, max_depth=1)
        callers = [
            f"{c.get('file', '')}:{c.get('name', '')}"
            for c in imp.direct_callers
        ]
        confirmed = len(callers) == 0
        return {
            "claim_type": ctype,
            "target": target,
            "verified": confirmed,
            "verdict": "CONFIRMED" if confirmed else "REFUTED",
            "evidence": callers[:20],
            "summary": (
                f"CONFIRMED: '{target}' has 0 direct callers."
                if confirmed
                else f"REFUTED: '{target}' has {len(callers)} direct caller(s): {', '.join(callers[:5])}"
            ),
        }

    if ctype in {"has_callers", "has_transitive_callers", "no_transitive_callers"}:
        imp = analyze_impact(graph, target, max_depth=3 if ctype != "has_callers" else 1)
        if ctype == "has_callers":
            items = imp.direct_callers
            confirmed = len(items) > 0
            evidence = [
                f"{n.get('file', '')}:{n.get('name', '')}" for n in items[:20]
            ]
            summary = (
                f"CONFIRMED: '{target}' has {len(items)} direct caller(s)."
                if confirmed
                else f"REFUTED: '{target}' has 0 direct callers."
            )
        elif ctype == "has_transitive_callers":
            items = imp.transitive_callers
            confirmed = len(items) > 0
            evidence = [
                f"{n.get('file', '')}:{n.get('name', '')} (hop={n.get('_hop', '?')})"
                for n in items[:20]
            ]
            summary = (
                f"CONFIRMED: '{target}' has {len(items)} transitive caller(s)."
                if confirmed
                else f"REFUTED: '{target}' has 0 transitive callers."
            )
        else:
            items = imp.transitive_callers
            confirmed = len(items) == 0
            evidence = [
                f"{n.get('file', '')}:{n.get('name', '')} (hop={n.get('_hop', '?')})"
                for n in items[:20]
            ]
            summary = (
                f"CONFIRMED: '{target}' has 0 transitive callers."
                if confirmed
                else f"REFUTED: '{target}' has {len(items)} transitive caller(s)."
            )
        return {
            "claim_type": ctype,
            "target": target,
            "verified": confirmed,
            "verdict": "CONFIRMED" if confirmed else "REFUTED",
            "evidence": evidence,
            "summary": summary,
        }

    if ctype == "no_importers":
        fimp = analyze_file_impact(graph, target, max_depth=1)
        importers = fimp["l1_direct_files"]
        confirmed = len(importers) == 0
        return {
            "claim_type": ctype,
            "target": target,
            "verified": confirmed,
            "verdict": "CONFIRMED" if confirmed else "REFUTED",
            "evidence": importers[:20],
            "summary": (
                f"CONFIRMED: '{target}' has 0 direct importers."
                if confirmed
                else f"REFUTED: '{target}' is imported by {len(importers)} file(s): {', '.join(importers[:5])}"
            ),
        }

    if ctype == "symbol_exists":
        # Consolidation A1: leaf name, qualname, file:symbol ticket and id
        # all resolve through the shared resolver. Class nodes are included
        # (`.get("type")` is not filtered), so `Class.method` and bare class
        # names both verify. Ambiguity is reported, not hidden.
        resolved, resolution_info = resolve_symbol(graph, target)
        matches = [
            f"{n.get('type')}:{n.get('file', n.get('name'))}:{n.get('name')}"
            for _nid, n in resolved
            if n.get("type") in {"function", "class", "file"} or n.get("name")
        ]
        confirmed = len(matches) > 0
        return {
            "claim_type": ctype,
            "target": target,
            "resolution": resolution_info,
            "verified": confirmed,
            "verdict": "CONFIRMED" if confirmed else "REFUTED",
            "evidence": matches[:20],
            "summary": (
                f"CONFIRMED: found {len(matches)} node(s) named '{target}'."
                if confirmed
                else f"REFUTED: no symbol named '{target}' exists in the code graph."
            ),
        }

    if ctype == "no_core_violation":
        gate = validate_graph_invariants(graph.nodes, graph.edges)
        core_viols = [v.message for v in gate.violations if v.code == "CORE_LAYER_VIOLATION"]
        confirmed = len(core_viols) == 0
        return {
            "claim_type": ctype,
            "target": target or "core",
            "verified": confirmed,
            "verdict": "CONFIRMED" if confirmed else "REFUTED",
            "evidence": core_viols[:20],
            "summary": (
                "CONFIRMED: 0 hexagonal core-layer violations."
                if confirmed
                else f"REFUTED: {len(core_viols)} core-layer violation(s) found."
            ),
        }

    if ctype in {"endpoint_exists", "endpoint_callers"}:
        method, path = _endpoint_target(target)
        boundaries = _profile_boundaries(profile_data, "endpoint")
        matched: list[dict] = []
        for boundary in boundaries:
            if method and str(boundary.get("method", "")).upper() != method:
                continue
            matched_path, _ = _path_match(path, str(boundary.get("path", "")))
            if matched_path:
                matched.append(boundary)
        if ctype == "endpoint_exists":
            confirmed = bool(matched)
            evidence = [
                f"{b.get('profile')}: {b.get('method')} {b.get('path')} -> "
                f"{b.get('file', '')}:{b.get('symbol', '')} (confidence={b.get('confidence')})"
                for b in matched[:20]
            ]
            return {
                "claim_type": ctype,
                "target": target,
                "verified": confirmed,
                "verdict": "CONFIRMED" if confirmed else "REFUTED",
                "evidence": evidence,
                "summary": (
                    f"CONFIRMED: found {len(matched)} endpoint boundary(ies) for '{target}'."
                    if confirmed
                    else f"REFUTED: endpoint '{target}' not found in profile boundaries."
                ),
            }
        boundary_ids = {str(b.get("id")) for b in matched}
        caller_links = [
            link for link in _profile_links(profile_data)
            if link.get("role") == "calls" and str(link.get("boundary_id")) in boundary_ids
        ]
        evidence = [
            f"{link.get('source_file')} -> boundary {link.get('boundary_id')} "
            f"(confidence={link.get('confidence')}): {link.get('evidence', '')}"
            for link in caller_links[:20]
        ]
        confirmed = bool(caller_links)
        return {
            "claim_type": ctype,
            "target": target,
            "verified": confirmed,
            "verdict": "CONFIRMED" if confirmed else "REFUTED",
            "evidence": evidence,
            "summary": (
                f"CONFIRMED: endpoint '{target}' has {len(caller_links)} caller link(s)."
                if confirmed
                else f"REFUTED: no caller links found for endpoint '{target}'."
            ),
        }

    if ctype in {"channel_exists", "channel_publishers", "channel_subscribers"}:
        subject = target.strip()
        boundaries = _profile_boundaries(profile_data, "channel")
        matched_channels = [
            b for b in boundaries
            if str(b.get("boundary_key", "")) == subject
            or _subject_matches(subject, str(b.get("boundary_key", "")))
            or _subject_matches(str(b.get("boundary_key", "")), subject)
        ]
        if ctype == "channel_exists":
            confirmed = bool(matched_channels)
            evidence = [
                f"{b.get('profile')}: channel {b.get('boundary_key')} "
                f"(file={b.get('file', '')}, confidence={b.get('confidence')})"
                for b in matched_channels[:20]
            ]
            return {
                "claim_type": ctype,
                "target": subject,
                "verified": confirmed,
                "verdict": "CONFIRMED" if confirmed else "REFUTED",
                "evidence": evidence,
                "summary": (
                    f"CONFIRMED: channel '{subject}' has {len(matched_channels)} boundary(ies)."
                    if confirmed
                    else f"REFUTED: channel '{subject}' not found in profile boundaries."
                ),
            }
        role = "publishes" if ctype == "channel_publishers" else "subscribes"
        channel_ids = {str(b.get("id")) for b in matched_channels}
        links = [
            link for link in _profile_links(profile_data)
            if link.get("role") == role and str(link.get("boundary_id")) in channel_ids
        ]
        evidence = [
            f"{link.get('source_file')} -> {link.get('boundary_id')} "
            f"(confidence={link.get('confidence')}): {link.get('evidence', '')}"
            for link in links[:20]
        ]
        confirmed = bool(links)
        noun = "publisher" if role == "publishes" else "subscriber"
        return {
            "claim_type": ctype,
            "target": subject,
            "verified": confirmed,
            "verdict": "CONFIRMED" if confirmed else "REFUTED",
            "evidence": evidence,
            "summary": (
                f"CONFIRMED: channel '{subject}' has {len(links)} {noun} link(s)."
                if confirmed
                else f"REFUTED: no {noun} links found for channel '{subject}'."
            ),
        }

    if ctype in {"schema_exists", "schema_users"}:
        schema_name = target.strip()
        boundaries = _profile_boundaries(profile_data, "schema")
        matched_schemas = [
            b for b in boundaries if str(b.get("boundary_key", "")) == schema_name
        ]
        if ctype == "schema_exists":
            confirmed = bool(matched_schemas)
            evidence = [
                f"{b.get('profile')}: schema {b.get('boundary_key')} -> "
                f"{b.get('file', '')} ({b.get('detail', '')})"
                for b in matched_schemas[:20]
            ]
            return {
                "claim_type": ctype,
                "target": schema_name,
                "verified": confirmed,
                "verdict": "CONFIRMED" if confirmed else "REFUTED",
                "evidence": evidence,
                "summary": (
                    f"CONFIRMED: schema '{schema_name}' has {len(matched_schemas)} boundary(ies)."
                    if confirmed
                    else f"REFUTED: schema '{schema_name}' not found in profile boundaries."
                ),
            }
        schema_ids = {str(b.get("id")) for b in matched_schemas}
        links = [
            link for link in _profile_links(profile_data)
            if link.get("role") == "uses" and str(link.get("boundary_id")) in schema_ids
        ]
        evidence = [
            f"{link.get('source_file')} -> {link.get('boundary_id')} "
            f"(confidence={link.get('confidence')}): {link.get('evidence', '')}"
            for link in links[:20]
        ]
        confirmed = bool(links)
        return {
            "claim_type": ctype,
            "target": schema_name,
            "verified": confirmed,
            "verdict": "CONFIRMED" if confirmed else "REFUTED",
            "evidence": evidence,
            "summary": (
                f"CONFIRMED: schema '{schema_name}' has {len(links)} user link(s)."
                if confirmed
                else f"REFUTED: no schema-user links found for schema '{schema_name}'."
            ),
        }

    return {
        "claim_type": ctype,
        "target": target,
        "verified": False,
        "verdict": "UNKNOWN_CLAIM_TYPE",
        "evidence": [],
        "summary": (
            "Supported claim_type values: no_callers, unused_symbol, has_callers, "
            "has_transitive_callers, no_transitive_callers, no_importers, symbol_exists, "
            "no_core_violation, endpoint_exists, endpoint_callers, channel_exists, "
            "channel_publishers, channel_subscribers, schema_exists, schema_users"
        ),
    }
