"""Trace an HTTP route from boundary profiles through handler call chains."""

from __future__ import annotations

import difflib
import re
from collections import deque
from typing import Any

from infra.code_intel.boundary_profiles import (
    _normalize_path,
    _path_match,
    extract_profile_data,
)
from infra.code_intel.ontology_builder import OntologyGraph

HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD")
_ROUTE_RE = re.compile(
    r"^\s*(?:(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\s+)?(\S+)\s*$",
    re.IGNORECASE,
)


def parse_route_target(route: str, method: str | None = None) -> tuple[str | None, str]:
    """Parse ``'GET /path/{id}'`` or a bare path into (method, normalized path)."""
    match = _ROUTE_RE.match(route or "")
    if not match:
        raise ValueError("route must be a path or 'METHOD /path'")
    route_method = match.group(1).upper() if match.group(1) else None
    path = _normalize_path(match.group(2))
    selected = (method or route_method)
    if selected:
        selected = selected.strip().upper()
        if selected not in HTTP_METHODS:
            raise ValueError(f"invalid HTTP method: {selected}")
    return selected, path


def _handler_nodes(graph: OntologyGraph, boundary: dict[str, Any]) -> list[str]:
    file_name = str(boundary.get("file", "")).replace("\\", "/")
    symbol = str(boundary.get("symbol", ""))
    found: list[str] = []
    for nid, node in graph.nodes.items():
        if node.get("type") != "function":
            continue
        if str(node.get("file", "")).replace("\\", "/") != file_name:
            continue
        if str(node.get("name", "")) == symbol or str(node.get("qualname", "")) == symbol:
            found.append(str(nid))
    return sorted(found)


def _call_adjacency(graph: OntologyGraph) -> dict[str, list[str]]:
    adjacency: dict[str, list[str]] = {}
    for edge in graph.edges:
        if edge.get("type") != "calls":
            continue
        source = str(edge.get("from", ""))
        target = str(edge.get("to", ""))
        if source and target:
            adjacency.setdefault(source, []).append(target)
    for source in adjacency:
        adjacency[source] = sorted(set(adjacency[source]))
    return adjacency


def _downstream_calls(
    graph: OntologyGraph,
    adjacency: dict[str, list[str]],
    start_id: str | None,
    max_depth: int,
    max_nodes: int,
) -> tuple[list[dict[str, Any]], bool]:
    if not start_id or max_depth <= 0 or max_nodes <= 0:
        return [], False
    visited: set[str] = {start_id}
    queue: deque[tuple[str, int]] = deque([(start_id, 0)])
    calls: list[dict[str, Any]] = []
    truncated = False
    while queue:
        current, depth = queue.popleft()
        if depth >= max_depth:
            continue
        for target in adjacency.get(current, []):
            if target in visited:
                continue
            visited.add(target)
            node = graph.nodes.get(target)
            if not isinstance(node, dict):
                continue
            if node.get("type") not in {"function", "class"}:
                continue
            if len(calls) >= max_nodes:
                return calls, True
            calls.append(
                {
                    "node_id": target,
                    "name": node.get("name"),
                    "type": node.get("type"),
                    "file": node.get("file"),
                    "module": node.get("module"),
                    "line": node.get("line_start"),
                    "depth": depth + 1,
                }
            )
            queue.append((target, depth + 1))
    return calls, truncated


def _suggest_endpoints(
    boundaries: list[dict[str, Any]], path: str, method: str | None, limit: int = 5,
) -> list[dict[str, Any]]:
    scored: list[tuple[float, str, dict[str, Any]]] = []
    for boundary in boundaries:
        b_path = str(boundary.get("path", ""))
        ratio = difflib.SequenceMatcher(None, path, _normalize_path(b_path)).ratio()
        if method and str(boundary.get("method", "")).upper() == method:
            ratio += 0.05
        if ratio >= 0.3:
            scored.append((ratio, str(boundary.get("boundary_key", "")), boundary))
    scored.sort(key=lambda item: (-item[0], item[1]))
    suggestions: list[dict[str, Any]] = []
    for ratio, _, boundary in scored[:limit]:
        suggestions.append(
            {
                "boundary_key": boundary.get("boundary_key"),
                "method": boundary.get("method"),
                "path": boundary.get("path"),
                "profile": boundary.get("profile"),
                "file": boundary.get("file"),
                "symbol": boundary.get("symbol"),
                "score": round(min(1.0, ratio), 2),
            }
        )
    return suggestions


def trace_http_route(
    graph: OntologyGraph,
    repo_dir: str,
    route: str,
    *,
    method: str | None = None,
    max_depth: int = 2,
    profile_data: dict[str, Any] | None = None,
    profile_source: str | None = None,
    max_results: int = 5,
    max_nodes: int = 50,
) -> dict[str, Any]:
    """Match an HTTP route to profile endpoints and trace callers + downstream calls."""
    selected_method, path = parse_route_target(route, method)
    depth = max(0, min(int(max_depth), 6))
    result_limit = max(1, min(int(max_results), 20))
    node_limit = max(1, min(int(max_nodes), 200))

    source = profile_source
    if not isinstance(profile_data, dict):
        profile_data = extract_profile_data(graph, repo_dir, ["fastapi", "openapi"])
        source = source or "computed"
    elif source is None:
        source = "provided"

    raw_boundaries = profile_data.get("boundaries", [])
    boundaries = [
        item for item in raw_boundaries
        if isinstance(item, dict) and item.get("kind") == "endpoint"
    ]
    matched: list[tuple[int, str, str, str, dict[str, Any], bool]] = []
    for boundary in boundaries:
        b_method = str(boundary.get("method", "")).upper()
        if selected_method and b_method != selected_method:
            continue
        ok, parameterized = _path_match(path, str(boundary.get("path", "")))
        if not ok:
            continue
        exact = _normalize_path(str(boundary.get("path", ""))) == path
        matched.append(
            (
                0 if exact else 1,
                str(boundary.get("boundary_key", "")),
                str(boundary.get("file", "")),
                str(boundary.get("symbol", "")),
                boundary,
                exact,
            )
        )
    matched.sort(key=lambda item: item[:4])

    if not matched:
        return {
            "found": False,
            "route": route,
            "method": selected_method,
            "path": path,
            "matches": [],
            "suggestions": _suggest_endpoints(boundaries, path, selected_method),
            "endpoint_count": len(boundaries),
            "profile_source": source,
        }

    adjacency = _call_adjacency(graph)
    links = [
        item for item in profile_data.get("links", [])
        if isinstance(item, dict)
    ]
    matches: list[dict[str, Any]] = []
    for _, _, _, _, boundary, exact in matched[:result_limit]:
        boundary_id = boundary.get("id")
        boundary_file = str(boundary.get("file", ""))
        handler_ids = _handler_nodes(graph, boundary)
        handler_id = handler_ids[0] if handler_ids else None
        handler_node = graph.nodes.get(handler_id) if handler_id else None
        define_evidence = next(
            (
                str(link.get("evidence", ""))
                for link in links
                if link.get("boundary_id") == boundary_id
                and link.get("role") == "defines"
            ),
            "",
        )
        callers: list[dict[str, Any]] = []
        seen_callers: set[tuple[str, str]] = set()
        for link in links:
            if link.get("boundary_id") != boundary_id or link.get("role") != "calls":
                continue
            caller_file = str(link.get("source_file", ""))
            evidence = str(link.get("evidence", ""))
            key = (caller_file, evidence)
            if key in seen_callers:
                continue
            seen_callers.add(key)
            callers.append(
                {
                    "file": caller_file,
                    "profile": link.get("profile"),
                    "confidence": link.get("confidence"),
                    "evidence": evidence,
                }
            )
        callers.sort(
            key=lambda item: (
                -float(item.get("confidence") or 0.0),
                str(item.get("file", "")),
                str(item.get("evidence", "")),
            )
        )
        downstream, truncated = _downstream_calls(
            graph, adjacency, handler_id, depth, node_limit
        )
        handler: dict[str, Any] = {
            "file": boundary_file,
            "symbol": boundary.get("symbol"),
            "node_id": handler_id,
            "line": handler_node.get("line_start") if isinstance(handler_node, dict) else None,
            "module": handler_node.get("module") if isinstance(handler_node, dict) else None,
            "evidence": define_evidence,
        }
        matches.append(
            {
                "boundary_key": boundary.get("boundary_key"),
                "method": boundary.get("method"),
                "path": boundary.get("path"),
                "profile": boundary.get("profile"),
                "confidence": boundary.get("confidence"),
                "detail": boundary.get("detail"),
                "match_type": "exact" if exact else "parameterized",
                "handler": handler,
                "callers": callers,
                "downstream_calls": downstream,
                "downstream_truncated": truncated,
            }
        )
    return {
        "found": True,
        "route": route,
        "method": selected_method,
        "path": path,
        "matches": matches,
        "total_matches": len(matched),
        "max_depth": depth,
        "endpoint_count": len(boundaries),
        "profile_source": source,
    }
