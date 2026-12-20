"""Blast radius impact analysis — what breaks if I change this symbol?

Uses the code ontology graph to trace upstream (callers) and downstream (callees).
"""

from __future__ import annotations
import structlog
from collections import deque
from typing import Any, cast

from infra.code_intel.ontology_builder import OntologyGraph

log = structlog.get_logger()


class ImpactResult:
    def __init__(
        self,
        symbol: str,
        direct_callers: list[dict],
        transitive_callers: list[dict],
        callees: list[dict],
        affected_modules: list[str],
        total_impact_count: int,
        risk_level: str,
        hot_fragile: list[dict] | None = None,
        recommended_tests: list[str] | None = None,
        max_depth: int = 3,
    ):
        self.symbol = symbol
        self.direct_callers = direct_callers
        self.transitive_callers = transitive_callers
        self.callees = callees
        self.affected_modules = affected_modules
        self.total_impact_count = total_impact_count
        self.risk_level = risk_level
        self.hot_fragile = hot_fragile or []
        self.recommended_tests = recommended_tests or []
        self.max_depth = max_depth
        # Consolidation A1/A2: how the query resolved (set by analyze_impact).
        self.resolution: dict[str, Any] = {
            "resolution": "unresolved", "ambiguous": False, "candidate_count": 0,
        }

    @property
    def summary(self) -> str:
        hot_str = (
            ", ".join(f"{h.get('name')} (cx={h.get('complexity', 0)})" for h in self.hot_fragile[:5])
            if self.hot_fragile
            else "none"
        )
        tests_str = ", ".join(self.recommended_tests[:5]) if self.recommended_tests else "run the relevant test suite"
        return (
            f"Blast radius de {self.symbol} [{self.risk_level.upper()}]:\n"
            f"- L1 Directo (1 hop): {len(self.direct_callers)} callers, {len(self.callees)} callees\n"
            f"- L2 Transitivo (2..{self.max_depth} hops): {len(self.transitive_callers)} nodos\n"
            f"- L3 Hot/Frágil: {len(self.hot_fragile)} ({hot_str})\n"
            f"- Recomendación: {tests_str}"
        )

    def to_compact_dict(self) -> dict:
        """Tiered L1/L2/L3 summary designed for LLM context without flooding."""
        return {
            "symbol": self.symbol,
            "resolution": self.resolution,
            "risk_level": self.risk_level,
            "summary": self.summary,
            "affected_modules": self.affected_modules,
            "l1_direct": {
                "callers_count": len(self.direct_callers),
                "callees_count": len(self.callees),
                "callers": [
                    {"name": c.get("name"), "file": c.get("file"), "line": c.get("line_start")}
                    for c in self.direct_callers[:15]
                ],
                "callees": [
                    {"name": c.get("name"), "file": c.get("file"), "line": c.get("line_start")}
                    for c in self.callees[:15]
                ],
            },
            "l2_transitive": {
                "count": len(self.transitive_callers),
                "max_depth": self.max_depth,
                "nodes": [
                    {"name": c.get("name"), "file": c.get("file"), "hop": c.get("_hop", 2)}
                    for c in self.transitive_callers[:15]
                ],
            },
            "l3_hot_fragile": [
                {
                    "name": h.get("name"),
                    "file": h.get("file"),
                    "module": h.get("module"),
                    "complexity": h.get("complexity", 0.0),
                }
                for h in self.hot_fragile[:10]
            ],
            "recommended_tests": self.recommended_tests[:10],
        }

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "resolution": self.resolution,
            "direct_callers": len(self.direct_callers),
            "transitive_callers": len(self.transitive_callers),
            "callees": len(self.callees),
            "affected_modules": self.affected_modules,
            "total_impact_count": self.total_impact_count,
            "risk_level": self.risk_level,
            "summary": self.summary,
            "l3_hot_fragile": [
                {"name": h.get("name"), "file": h.get("file"), "complexity": h.get("complexity", 0.0)}
                for h in self.hot_fragile[:10]
            ],
            "recommended_tests": self.recommended_tests[:10],
            "direct_caller_details": [
                {"name": c.get("name"), "file": c.get("file"), "line": c.get("line_start")}
                for c in self.direct_callers[:50]
            ],
            "transitive_caller_details": [
                {"name": c.get("name"), "file": c.get("file"), "line": c.get("line_start")}
                for c in self.transitive_callers[:20]
            ],
        }

    def __str__(self) -> str:
        return (
            f"Impact: {self.symbol}\n"
            f"  Risk: {self.risk_level.upper()}\n"
            f"  Direct callers: {len(self.direct_callers)}\n"
            f"  Transitive callers: {len(self.transitive_callers)}\n"
            f"  Callees: {len(self.callees)}\n"
            f"  Affected modules: {', '.join(self.affected_modules)}\n"
            f"  Total impact count: {self.total_impact_count}"
        )


def _graph_index(graph: OntologyGraph) -> dict[str, Any]:
    version = getattr(graph, "version", None)
    key = version if version is not None else (graph.node_count, graph.edge_count)
    cached = getattr(graph, "_impact_index", None)
    if isinstance(cached, dict) and cached.get("key") == key:
        return cached
    nodes_scan: list[tuple[str, dict, str, str]] = []
    file_functions: dict[str, list[str]] = {}
    for nid, node in graph.nodes.items():
        name = str(node.get("name", ""))
        nid_clean = nid.split("::")[-1] if "::" in nid else nid
        nodes_scan.append((nid, node, name.lower(), nid_clean.lower()))
        if node.get("type") == "function" and node.get("file") and name:
            file_functions.setdefault(str(node.get("file", "")).replace("\\", "/"), []).append(name)
    reverse_calls: dict[str, list[str]] = {}
    forward_calls: dict[str, list[str]] = {}
    defined_in: dict[str, list[str]] = {}
    depends_on: dict[str, list[str]] = {}
    import_rev: dict[str, list[str]] = {}
    import_fwd: dict[str, list[str]] = {}
    for edge in graph.edges:
        etype = edge.get("type")
        src, dst = edge.get("from"), edge.get("to")
        if etype == "calls":
            reverse_calls.setdefault(dst, []).append(src)
            forward_calls.setdefault(src, []).append(dst)
        elif etype == "defined_in":
            defined_in.setdefault(src, []).append(dst)
        elif etype == "depends_on":
            target_node = graph.nodes.get(dst)
            if target_node is not None:
                depends_on.setdefault(str(target_node.get("name", "")), []).append(src)
        elif etype == "imports_file":
            import_rev.setdefault(dst, []).append(src)
            import_fwd.setdefault(src, []).append(dst)
    data: dict[str, Any] = {
        "key": key,
        "nodes_scan": nodes_scan,
        "search_cache": {},
        "file_functions": file_functions,
        "reverse_calls": reverse_calls,
        "forward_calls": forward_calls,
        "defined_in": defined_in,
        "depends_on": depends_on,
        "import_rev": import_rev,
        "import_fwd": import_fwd,
    }
    try:
        setattr(graph, "_impact_index", data)
    except Exception:
        pass
    return data


def file_function_names(graph: OntologyGraph, file_name: str) -> list[str]:
    """Return function names defined in a repo-relative file using the cached index."""
    return cast(
        "list[str]",
        _graph_index(graph)["file_functions"].get(file_name.replace("\\", "/"), []),
    )


def _search_nodes(graph: OntologyGraph, query: str) -> list[tuple[str, dict]]:
    """Find nodes matching a symbol name. Exact match first, then fuzzy (cached)."""
    index = _graph_index(graph)
    q = query.lower()
    cache = index["search_cache"]
    cached = cache.get(q)
    if cached is not None:
        return cast("list[tuple[str, dict]]", cached)
    matches: list[tuple[str, dict]] = []
    exact: list[tuple[str, dict]] = []
    for nid, node, name_lower, nid_clean_lower in index["nodes_scan"]:
        if q == name_lower or nid.startswith(q):
            exact.append((nid, node))
        elif q in name_lower or q in nid_clean_lower:
            matches.append((nid, node))
    result = exact if exact else matches
    cache[q] = result
    return result


def resolve_symbol(
    graph: OntologyGraph, query: str
) -> tuple[list[tuple[str, dict]], dict[str, Any]]:
    """Resolve a symbol query to graph nodes with explicit resolution metadata.

    Resolution forms (consolidation A1): node id, exact ``qualname``
    (``Class.method``), leaf ``name``, or ``file:symbol`` ticket. Exact
    forms win over leaf matches; a leaf name shared by several nodes is
    returned with ``ambiguous: true`` and all candidates, never a silent
    first hit. Fuzzy substring matching is kept only as a last resort and
    labelled ``fuzzy``.

    Returns ``(matches, info)`` with info keys: ``resolution``, ``query``,
    ``ambiguous``, ``candidate_count``.
    """
    q = (query or "").strip()
    info: dict[str, Any] = {
        "resolution": "unresolved",
        "query": q,
        "ambiguous": False,
        "candidate_count": 0,
    }
    if not q:
        return [], info
    nodes = graph.nodes

    def finish(matches: list[tuple[str, dict]], resolution: str) -> tuple[list[tuple[str, dict]], dict[str, Any]]:
        info["resolution"] = resolution
        info["candidate_count"] = len(matches)
        info["ambiguous"] = len(matches) > 1
        return matches, info

    # node id (exact or prefix, as before)
    if q in nodes:
        return finish([(q, nodes[q])], "id")
    id_matches = [(nid, n) for nid, n in nodes.items() if nid.startswith(q)]
    if id_matches:
        return finish(id_matches, "id")

    # file:symbol ticket
    if ":" in q:
        file_part, _, sym_part = q.rpartition(":")
        if file_part and sym_part:
            t_matches = [
                (nid, n)
                for nid, n in nodes.items()
                if str(n.get("file", "")).replace("\\", "/").endswith(file_part.replace("\\", "/"))
                and (n.get("qualname") == sym_part or n.get("name") == sym_part)
            ]
            if t_matches:
                return finish(t_matches, "file_ticket")

    # Exact qualname first: explicit node qualname, class-derived qualname
    # ("Class.method" from the class node's methods list), then
    # case-insensitive. Class-derived qualnames cover parsers that store
    # only leaf names on function nodes (Python methods, TS class methods).
    class_methods: dict[str, list[str]] = {}
    for nid, n in nodes.items():
        if n.get("type") == "class" and n.get("methods"):
            cname = str(n.get("qualname") or n.get("name", ""))
            if cname:
                class_methods.setdefault(cname, []).extend(
                    str(m) for m in n["methods"] if m
                )

    def qualname_hits(want: str, ci: bool = False) -> list[tuple[str, dict]]:
        hits: list[tuple[str, dict]] = []
        for nid, n in nodes.items():
            qn = str(n.get("qualname") or "")
            if (qn.lower() == want.lower() if ci else qn == want):
                hits.append((nid, n))
                continue
            if n.get("type") != "function":
                continue
            leaf = str(n.get("name", ""))
            if "." not in want:
                continue
            want_cls, want_leaf = want.rsplit(".", 1)
            cands = [
                c for c in class_methods
                if (c.lower() == want_cls.lower() if ci else c == want_cls)
            ]
            for c in cands:
                methods = class_methods[c]
                leaf_ok = (
                    any(m.lower() == want_leaf.lower() for m in methods)
                    if ci else want_leaf in methods
                )
                if not leaf_ok:
                    continue
                # scope to functions in the class's own file
                class_files = {
                    str(nn.get("file", "")).replace("\\", "/")
                    for _cid, nn in nodes.items()
                    if nn.get("type") == "class"
                    and str(nn.get("qualname") or nn.get("name", "")) == c
                }
                if not class_files:
                    continue
                f = str(n.get("file", "")).replace("\\", "/")
                if f in class_files and (
                    leaf.lower() == want_leaf.lower() if ci else leaf == want_leaf
                ):
                    hits.append((nid, n))
                    break
        return hits

    if "." in q:
        hits = qualname_hits(q, ci=False)
        if hits:
            return finish(hits, "qualname")
        hits_ci = qualname_hits(q, ci=True)
        if hits_ci:
            return finish(hits_ci, "qualname")

    # leaf name exact (case-insensitive for parity with callers like CLI)
    ql = q.lower()
    leaf = [
        (nid, n) for nid, n in nodes.items()
        if str(n.get("name", "")).lower() == ql
    ]
    if leaf:
        return finish(leaf, "name")

    # Legacy fuzzy substring fallback, explicitly labelled. `_search_nodes`
    # returns exact substring matches first, so reuse it only here (no exact
    # leaf matched above), never as a substitute for ambiguity reporting.
    fuzzy = _search_nodes(graph, q)
    if fuzzy:
        return finish(fuzzy, "fuzzy")
    return [], info


def _get_risk_level(total: int) -> str:
    if total == 0:
        return "none"
    if total <= 3:
        return "low"
    if total <= 10:
        return "medium"
    if total <= 25:
        return "high"
    return "critical"


def _collect_affected_modules(matches: list, graph: OntologyGraph) -> tuple[set[str], set[str], set[str]]:
    """Collect affected module/file/node sets from matches."""
    affected: set[str] = set()
    our_files: set[str] = set()
    our_modules: set[str] = set()
    for nid, node in matches:
        affected.add(node.get("module", ""))
        if node.get("type") == "module":
            our_modules.add(node.get("name", ""))
    for nid, node in matches:
        m = node.get("module")
        if m:
            our_modules.add(m)
    match_ids = {nid for nid, _ in matches}
    defined_in = _graph_index(graph)["defined_in"]
    for nid in match_ids:
        for target in defined_in.get(nid, []):
            our_files.add(target)
            fn = graph.nodes.get(target)
            if fn:
                affected.add(fn.get("module", ""))
    return affected, our_files, our_modules


def _find_direct_callers(graph: OntologyGraph, symbol_ids: set[str], affected: set[str]) -> list[dict]:
    callers = []
    reverse_calls = _graph_index(graph)["reverse_calls"]
    for symbol_id in symbol_ids:
        for caller_id in reverse_calls.get(symbol_id, []):
            cn = graph.nodes.get(caller_id)
            if cn:
                callers.append(cn)
                affected.add(cn.get("module", ""))
    return callers


def _find_callees(graph: OntologyGraph, symbol_ids: set[str]) -> list[dict]:
    forward_calls = _graph_index(graph)["forward_calls"]
    callees: list[dict] = []
    for symbol_id in symbol_ids:
        for callee_id in forward_calls.get(symbol_id, []):
            node = graph.nodes.get(callee_id)
            if node:
                callees.append(node)
    return callees


def _find_file_deps(graph: OntologyGraph, our_modules: set[str], affected: set[str]) -> set[str]:
    file_deps: set[str] = set()
    depends_on = _graph_index(graph)["depends_on"]
    for module_name in our_modules:
        for source_id in depends_on.get(module_name, []):
            fn = graph.nodes.get(source_id)
            if fn:
                file_deps.add(source_id)
                affected.add(fn.get("module", ""))
    return file_deps


def _build_reverse_call_adj(graph: OntologyGraph) -> dict[str, list[str]]:
    return cast("dict[str, list[str]]", _graph_index(graph)["reverse_calls"])


def _bfs_transitive_callers(
    graph: OntologyGraph,
    start_ids: set[str],
    affected: set[str],
    max_depth: int = 3,
) -> list[dict]:
    """Return callers at hops 2..max_depth (strictly excluding direct hop-1 callers)."""
    adj = _build_reverse_call_adj(graph)
    visited: set[str] = set(start_ids)
    queue: deque[tuple[str, int]] = deque((sid, 0) for sid in start_ids)
    transitive: list[dict] = []
    while queue:
        current, depth = queue.popleft()
        if depth >= max_depth:
            continue
        for cid in adj.get(current, []):
            if cid not in visited:
                visited.add(cid)
                next_depth = depth + 1
                cn = graph.nodes.get(cid)
                if cn:
                    affected.add(cn.get("module", ""))
                    if next_depth >= 2:
                        entry = dict(cn)
                        entry["_hop"] = next_depth
                        transitive.append(entry)
                    queue.append((cid, next_depth))
    return transitive


def _find_hot_fragile(
    direct_callers: list[dict],
    transitive_callers: list[dict],
    callees: list[dict],
    hot_threshold: float = 10.0,
) -> list[dict]:
    seen: set[tuple[str, str]] = set()
    hot: list[dict] = []
    for node in (*direct_callers, *callees, *transitive_callers):
        cx = float(node.get("complexity", 0.0) or 0.0)
        if cx >= hot_threshold:
            key = (str(node.get("file", "")), str(node.get("name", "")))
            if key not in seen:
                seen.add(key)
                hot.append(node)
    hot.sort(key=lambda n: float(n.get("complexity", 0.0) or 0.0), reverse=True)
    return hot


def _infer_recommended_tests(
    affected_modules: list[str],
    matches: list[tuple[str, dict]],
    graph: OntologyGraph | None = None,
    affected_file_ids: set[str] | None = None,
    caller_nodes: list[dict] | None = None,
) -> list[str]:
    """Recommend real test files from the graph; never invent paths.

    Order: test files importing an affected file, test files containing
    direct callers, brace-convention matches (`test_<stem>.*`,
    `<stem>_test.*`, `<stem>.test.*`) anywhere in the graph, then test
    files in affected modules. Without a graph, falls back to the legacy
    Python-only synthesis for Python files.
    """
    tests: list[str] = []
    seen: set[str] = set()

    def _add(path: str) -> None:
        norm = path.replace("\\", "/")
        if norm and norm not in seen:
            seen.add(norm)
            tests.append(norm)

    if graph is None:
        for _, node in matches:
            fpath = str(node.get("file", "") or "")
            if fpath.endswith(".py"):
                stem = fpath.replace("\\", "/").split("/")[-1][: -len(".py")]
                _add(f"tests/test_{stem}.py")
        for mod in affected_modules:
            if mod and mod not in {"unknown", "__root__", "tests"}:
                _add(f"tests/test_{mod}.py")
        return tests

    from infra.code_intel.test_selector import _is_test_file

    file_nodes = {
        nid: node for nid, node in graph.nodes.items() if node.get("type") == "file"
    }
    test_files = {
        nid: str(node.get("name", "")).replace("\\", "/")
        for nid, node in file_nodes.items()
        if _is_test_file(str(node.get("name", "")))
    }
    test_file_set = set(test_files.values())
    affected_ids = set(affected_file_ids or set())

    # 1. Test files that import an affected file.
    for edge in graph.edges:
        if edge.get("type") == "imports_file" and edge.get("to") in affected_ids:
            src = test_files.get(str(edge.get("from", "")))
            if src:
                _add(src)
    # 2. Test files containing a direct caller.
    for node in caller_nodes or []:
        fpath = str(node.get("file", "") or "").replace("\\", "/")
        if fpath in test_file_set:
            _add(fpath)
    # 3. Naming-convention matches anywhere in the graph.
    graph_file_names = {
        str(node.get("name", "")).replace("\\", "/") for node in file_nodes.values()
    }
    for _, node in matches:
        fpath = str(node.get("file", "") or "").replace("\\", "/")
        if not fpath:
            continue
        fname = fpath.split("/")[-1]
        stem = fname.rsplit(".", 1)[0] if "." in fname else fname
        for candidate in (
            f"test_{stem}.py", f"{stem}_test.go", f"{stem}_test.rs",
            f"{stem}.test.ts", f"{stem}.test.tsx", f"{stem}.test.js",
            f"{stem}.spec.ts", f"{stem}.spec.tsx", f"{stem}.spec.js",
        ):
            for known in sorted(graph_file_names):
                if known.split("/")[-1] == candidate and known in test_file_set:
                    _add(known)
    # 4. Test files in affected modules.
    affected_set = {m for m in affected_modules if m and m not in {"unknown", "__root__"}}
    for nid in sorted(test_files):
        node = file_nodes.get(nid, {})
        if str(node.get("module", "")) in affected_set:
            _add(test_files[nid])
    return tests[:10]


def analyze_impact(
    graph: OntologyGraph,
    symbol: str,
    max_depth: int = 3,
    hot_threshold: float = 10.0,
) -> ImpactResult:
    """Analyze the tiered blast radius (L1/L2/L3) of changing a symbol."""
    matches, resolution_info = resolve_symbol(graph, symbol)
    if not matches:
        empty = ImpactResult(symbol=symbol, direct_callers=[], transitive_callers=[],
                             callees=[], affected_modules=[], total_impact_count=0,
                             risk_level="none", max_depth=max_depth)
        empty.resolution = resolution_info  # type: ignore[attr-defined]
        return empty

    symbol_ids = {nid for nid, _ in matches}
    affected, our_files, our_modules = _collect_affected_modules(matches, graph)
    all_direct = _find_direct_callers(graph, symbol_ids, affected)
    all_callees = _find_callees(graph, symbol_ids)
    file_deps = _find_file_deps(graph, our_modules, affected)
    all_transitive = _bfs_transitive_callers(graph, symbol_ids, affected, max_depth=max_depth)
    hot_fragile = _find_hot_fragile(all_direct, all_transitive, all_callees, hot_threshold=hot_threshold)
    sorted_affected = sorted(m for m in affected if m) or ["unknown"]
    rec_tests = _infer_recommended_tests(
        sorted_affected, matches, graph=graph,
        affected_file_ids=set(our_files), caller_nodes=all_direct,
    )

    total = len(all_direct) + len(all_transitive) + len(all_callees) + len(file_deps)
    result = ImpactResult(
        symbol=symbol, direct_callers=all_direct, transitive_callers=all_transitive,
        callees=all_callees, affected_modules=sorted_affected,
        total_impact_count=total, risk_level=_get_risk_level(total),
        hot_fragile=hot_fragile, recommended_tests=rec_tests, max_depth=max_depth,
    )
    result.resolution = resolution_info
    return result


def analyze_impact_batch(
    graph: OntologyGraph,
    symbols: list[str],
    max_depth: int = 3,
    hot_threshold: float = 10.0,
) -> dict:
    """Analyze blast radius for multiple symbols in one pass."""
    results = [
        analyze_impact(graph, sym, max_depth=max_depth, hot_threshold=hot_threshold)
        for sym in symbols
    ]
    total = sum(r.total_impact_count for r in results)
    all_modules = sorted({m for r in results for m in r.affected_modules if m and m != "unknown"})
    all_hot = []
    seen_hot: set[tuple[str, str]] = set()
    for r in results:
        for h in r.hot_fragile:
            k = (str(h.get("file", "")), str(h.get("name", "")))
            if k not in seen_hot:
                seen_hot.add(k)
                all_hot.append(
                    {"name": h.get("name"), "file": h.get("file"), "complexity": h.get("complexity", 0.0)}
                )
    return {
        "symbols_count": len(symbols),
        "combined_risk_level": _get_risk_level(total),
        "total_impact_count": total,
        "affected_modules": all_modules,
        "l3_hot_fragile": all_hot[:15],
        "results": [r.to_compact_dict() for r in results],
    }


def analyze_file_impact(
    graph: OntologyGraph,
    file_path: str,
    max_depth: int = 2,
) -> dict:
    """Trace direct (L1) and transitive (L2..max_depth) file importers via imports_file edges."""
    norm = file_path.replace("\\", "/")
    target_ids = {
        nid
        for nid, node in graph.nodes.items()
        if node.get("type") == "file" and (node.get("name") == norm or str(node.get("name", "")).endswith(norm))
    }
    if not target_ids:
        return {
            "file": norm,
            "l1_direct_files": [],
            "l2_transitive_files": [],
            "direct_imports": [],
            "all_impacted_files": [],
        }

    # Build adjacency maps for imports_file edges (cached per graph)
    index_data = _graph_index(graph)
    rev_adj = index_data["import_rev"]
    fwd_adj = index_data["import_fwd"]

    visited: set[str] = set(target_ids)
    queue: deque[tuple[str, int]] = deque((tid, 0) for tid in target_ids)
    l1_files: list[str] = []
    l2_files: list[str] = []

    while queue:
        curr, depth = queue.popleft()
        if depth >= max_depth:
            continue
        for importer_id in rev_adj.get(curr, []):
            if importer_id not in visited:
                visited.add(importer_id)
                nxt = depth + 1
                fname = str(graph.nodes.get(importer_id, {}).get("name", ""))
                if fname:
                    if nxt == 1:
                        l1_files.append(fname)
                    else:
                        l2_files.append(fname)
                queue.append((importer_id, nxt))

    direct_imports = sorted({
        str(graph.nodes.get(dep_id, {}).get("name", ""))
        for tid in target_ids
        for dep_id in fwd_adj.get(tid, [])
        if graph.nodes.get(dep_id, {}).get("name")
    })

    all_impacted = sorted((set(l1_files) | set(l2_files) | set(direct_imports)) - {norm})
    return {
        "file": norm,
        "l1_direct_files": sorted(set(l1_files)),
        "l2_transitive_files": sorted(set(l2_files)),
        "direct_imports": direct_imports,
        "all_impacted_files": all_impacted,
    }


def _compute_file_idf(graph: OntologyGraph) -> dict[str, float]:
    """Compute normalized IDF weights (0..1) per file to down-weight high fan-out hubs."""
    import math
    from collections import Counter

    index_data = _graph_index(graph)
    cached = index_data.get("idf")
    if isinstance(cached, dict):
        return cached
    id_to_file: dict[str, str] = {
        nid: str(node.get("name", ""))
        for nid, node in graph.nodes.items()
        if node.get("type") == "file" and node.get("name")
    }
    deg: Counter[str] = Counter()
    for edge in graph.edges:
        if edge["type"] == "imports_file":
            u = id_to_file.get(edge["from"])
            v = id_to_file.get(edge["to"])
            if u and v and u != v:
                deg[u] += 1
                deg[v] += 1
    n_files = max(2, len(id_to_file))
    raw = {f: math.log((n_files + 1) / (1 + deg.get(f, 0))) for f in id_to_file.values()}
    max_idf = max(raw.values()) if raw else 1.0
    if max_idf <= 0.0:
        result = {f: 1.0 for f in raw}
    else:
        result = {f: val / max_idf for f, val in raw.items()}
    index_data["idf"] = result
    return result


def rank_file_impact(
    graph: OntologyGraph,
    file_path: str,
    cochange_matrix: dict[str, dict[str, dict]] | None = None,
    top_k: int = 8,
    live_files: set[str] | None = None,
    min_cochange_weight: float = 0.2,
    semantic_backfill: bool = True,
    semantic_backfill_min_files: int = 300,
) -> list[dict]:
    """Rank impacted files by fusing IDF-weighted 1-hop AST signals with historical co-change.

    Returns up to `top_k` entries sorted by descending combined score, down-weighting high
    fan-out hubs (like `__init__.py` or `settings.py`) via graph IDF while recovering
    non-AST dependencies from walk-forward historical co-change.
    """
    from pathlib import Path

    norm = file_path.replace("\\", "/")
    idf = _compute_file_idf(graph)
    scores: dict[str, float] = {}
    signals: dict[str, list[str]] = {}

    def _add(target: str, pts: float, sig: str) -> None:
        if not target or target == norm:
            return
        if live_files is not None and target not in live_files:
            return
        scores[target] = scores.get(target, 0.0) + pts
        sigs = signals.setdefault(target, [])
        if sig not in sigs:
            sigs.append(sig)

    # 1. File-level 1-hop IMPORTS_FILE weighted by fan-out IDF
    file_imp = analyze_file_impact(graph, norm, max_depth=1)
    for f in file_imp["l1_direct_files"]:
        _add(f, 1.0 * idf.get(f, 1.0), "ast_1hop")
    for f in file_imp["direct_imports"]:
        _add(f, 0.85 * idf.get(f, 1.0), "ast_1hop")

    # 2. Function-level 1-hop CALLS weighted by fan-out IDF
    seed_fn_names = file_function_names(graph, norm)
    for fn_name in seed_fn_names[:25]:
        if not fn_name or fn_name.startswith("_"):
            continue
        res = analyze_impact(graph, fn_name, max_depth=1)
        for group, pts in ((res.direct_callers, 0.9), (res.callees, 0.7)):
            for n in group:
                f = n.get("file")
                if f:
                    fs = str(f)
                    _add(fs, pts * idf.get(fs, 1.0), "ast_call")

    # 3. Naming-convention test match (only real test_*.py files, capped to avoid flooding Top-K)
    stem = Path(norm).stem
    if stem and stem != "__init__":
        import math

        conv_matches = sorted(
            str(node.get("name", ""))
            for node in graph.nodes.values()
            if node.get("type") == "file"
            and str(node.get("name", "")).startswith("tests/")
            and Path(str(node.get("name", ""))).name.startswith("test_")
            and stem in Path(str(node.get("name", ""))).stem
        )
        if conv_matches:
            conv_score = 0.55 / math.sqrt(len(conv_matches))
            for fname in conv_matches[:2]:
                _add(fname, conv_score, "test_convention")

    # 4. Directory-size-decayed sibling prior for cohesive non-test packages (2..12 files)
    if not norm.startswith("tests/"):
        import math

        parent = str(Path(norm).parent)
        sibs = [
            str(node.get("name", ""))
            for node in graph.nodes.values()
            if node.get("type") == "file"
            and node.get("name")
            and str(Path(str(node["name"])).parent) == parent
        ]
        if 2 <= len(sibs) <= 12:
            prior = 0.28 / math.log2(len(sibs) + 1)
            for sib in sibs:
                if sib != norm and not sib.endswith("__init__.py"):
                    _add(sib, prior, "same_directory_sibling")

    # 5. Historical co-change coupling (CO_CHANGED_WITH)
    if cochange_matrix:
        neighbors = cochange_matrix.get(norm, {})
        for other, meta in neighbors.items():
            w = float(meta.get("weight", 0.0))
            cnt = int(meta.get("count", 0))
            if w >= min_cochange_weight and cnt >= 2:
                boost = min(1.8, w * 1.6 + min(cnt, 5) * 0.1)
                _add(other, boost, "cochange")

    # 6. Conditioned BM25 backfill for non-AST coupling on large repositories.
    backfill_confidence: dict[str, float] = {}
    file_names = {
        str(node.get("name", "")).replace("\\", "/")
        for node in graph.nodes.values()
        if node.get("type") == "file" and node.get("name")
    }
    if (
        semantic_backfill
        and len(file_names) > semantic_backfill_min_files
        and len(scores) < max(1, top_k)
    ):
        from infra.code_intel.bm25 import get_bm25_index, tokenize

        index = get_bm25_index(graph)
        query_tokens = index.tokens_for(norm) or tokenize(norm)
        candidates = index.search(
            query_tokens,
            limit=max(top_k, 1) * 3,
            exclude=set(scores) | {norm},
        )
        if candidates:
            top_bm25 = max(raw_score for _, raw_score in candidates) or 1.0
            cap = (min(scores.values()) * 0.85) if scores else 0.35
            for rank, (target, raw_score) in enumerate(candidates):
                if len(scores) >= max(1, top_k):
                    break
                if live_files is not None and target not in live_files:
                    continue
                normalized = raw_score / top_bm25
                score = cap * (0.9 ** rank) * normalized
                if score <= 0.0:
                    continue
                scores[target] = score
                signals[target] = ["bm25_backfill"]
                backfill_confidence[target] = round(min(0.5, normalized), 3)

    ordered = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[: max(1, top_k)]
    results: list[dict] = []
    for file_name, score in ordered:
        entry: dict = {
            "file": file_name,
            "score": round(score, 4),
            "signals": signals[file_name],
        }
        if "bm25_backfill" in signals[file_name]:
            entry["source"] = "bm25_backfill"
            entry["confidence"] = backfill_confidence.get(file_name, 0.0)
        results.append(entry)
    return results


def analyze_module_impact(graph: OntologyGraph, module_name: str) -> ImpactResult:
    """Analyze what depends on a specific module."""
    module_nodes = [
        (nid, node) for nid, node in graph.nodes.items()
        if node.get("module") == module_name or node.get("name") == module_name
    ]
    if not module_nodes:
        return ImpactResult(
            symbol=f"module:{module_name}", direct_callers=[], transitive_callers=[],
            callees=[], affected_modules=[], total_impact_count=0, risk_level="none",
        )

    all_direct: list[dict] = []
    module_ids = set(nid for nid, _ in module_nodes)

    for edge in graph.edges:
        if edge["type"] == "depends_on" and edge["to"] in module_ids:
            src = graph.nodes.get(edge["from"])
            if src:
                all_direct.append(src)

    modules_list = list(set(
        node.get("module", "") for _, node in module_nodes
    ))

    return ImpactResult(
        symbol=f"module:{module_name}",
        direct_callers=all_direct,
        transitive_callers=[],
        callees=[],
        affected_modules=modules_list,
        total_impact_count=len(all_direct),
        risk_level=_get_risk_level(len(all_direct)),
    )
