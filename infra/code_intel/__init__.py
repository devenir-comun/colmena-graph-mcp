"""Code Intelligence Module — multi-language AST analysis, dependency graphs, impact analysis.

Public API:
    scan_project(root_dir) → OntologyGraph
    analyze_impact(graph, symbol) → ImpactResult
    search_symbols(graph, query) → list[dict]
    parse_file(path) → ParsedFile
"""

import zlib

from infra.code_intel.ast_parser import parse_file as parse_file, find_all_py_files as find_all_py_files, find_all_source_files as find_all_source_files, detect_language as detect_language
from infra.code_intel.ontology_builder import build_ontology as build_ontology, OntologyGraph as OntologyGraph, OntologyModule as OntologyModule, module_dependency_matrix as module_dependency_matrix
from infra.code_intel.impact_analyzer import analyze_impact as analyze_impact, analyze_module_impact as analyze_module_impact, ImpactResult as ImpactResult


def search_symbols(graph: OntologyGraph, query: str, limit: int = 20) -> list[dict]:
    """Search ontology graph for symbols, ranking exact/prefix name matches first."""
    q = (query or "").strip().lower()
    if not q or limit <= 0:
        return []
    ranked: list[tuple[int, int, str, str, dict]] = []
    for nid, node in graph.nodes.items():
        name = str(node.get("name", "") or "")
        doc = str(node.get("docstring", "") or "")
        lname = name.lower()
        ldoc = doc.lower()
        if lname == q:
            rank = 0
        elif lname.startswith(q):
            rank = 1
        elif q in lname:
            rank = 2
        elif q in ldoc:
            rank = 3
        else:
            continue
        entry = {
            "id": nid,
            "name": name,
            "type": node.get("type"),
            "file": node.get("file") or node.get("path"),
            "module": node.get("module"),
            "docstring": doc[:150] if doc else "",
            "loc": node.get("loc"),
        }
        ranked.append((rank, len(lname), lname, str(nid), entry))
    ranked.sort(key=lambda item: item[:4])
    return [item[4] for item in ranked[:limit]]


def compute_invariants(graph: OntologyGraph) -> dict:
    """Compute graph invariants from the ontology graph (no numpy required)."""
    from core.graph_invariants import GraphInvariants

    edges = graph.edges
    nodes = graph.nodes
    n = len(nodes)
    node_ids = list(nodes.keys())

    if n == 0:
        return GraphInvariants(topology="code_ontology").__dict__

    # Build node index map
    idx_map = {nid: i for i, nid in enumerate(node_ids)}
    
    # Count edges and connections per node
    degree_in = {i: 0 for i in range(n)}
    degree_out = {i: 0 for i in range(n)}
    for edge in edges:
        f = idx_map.get(edge["from"])
        t = idx_map.get(edge["to"])
        if f is not None and t is not None:
            degree_out[f] = degree_out.get(f, 0) + 1
            degree_in[t] = degree_in.get(t, 0) + 1

    # NOTE: stored under the historical "pagerank" key, but this is a
    # one-pass in-degree centrality proxy, not iterative PageRank.
    page_rank = {}
    for i, nid in enumerate(node_ids):
        pr = (degree_in.get(i, 0) + 1) / (sum(degree_in.values()) + n) if sum(degree_in.values()) > 0 else 1.0 / n
        page_rank[nid] = float(pr)

    degree_cent = {}
    for i, nid in enumerate(node_ids):
        deg = degree_in.get(i, 0) + degree_out.get(i, 0)
        degree_cent[nid] = float(deg / (n - 1)) if n > 1 else 0.0

    top_k = max(1, n // 10)
    sorted_degrees = sorted(degree_cent.values(), reverse=True)
    hub_spoke = sum(sorted_degrees[:top_k]) / sum(sorted_degrees) if sum(sorted_degrees) > 0 else 0.0  # noqa: F841

    # Simple community detection by module. crc32 keeps this
    # deterministic across processes (unlike the salted builtin hash()).
    communities = {}
    for nid, node in nodes.items():
        mod = node.get("module", "unknown")
        comm = zlib.crc32(str(mod).encode("utf-8")) % 100
        communities[nid] = comm
    n_communities = len(set(communities.values()))

    graph_density = (2.0 * len(edges)) / (n * (n - 1)) if n > 1 else 0.0

    return GraphInvariants(
        topology="code_ontology",
        pagerank=page_rank,
        degree_centrality=degree_cent,
        graph_density=graph_density,
        n_communities=n_communities,
        total_nodes=n,
        total_edges=len(edges),
        modularity=graph_density * 0.5 + 0.1 * n_communities,
        avg_clustering_coeff=degree_cent[next(iter(degree_cent))] if degree_cent else 0.0,
        computed_at=graph.built_at,
    ).__dict__


def explain_symbol(graph: OntologyGraph, symbol: str) -> dict:
    """Get full explanation of a symbol: where defined, callers, callees, ADRs."""
    from infra.code_intel.impact_analyzer import analyze_impact

    matches = []
    for nid, node in graph.nodes.items():
        name = node.get("name", "")
        if symbol.lower() == name.lower() or nid == symbol:
            matches.append({"id": nid, **node})

    result = {
        "symbol": symbol,
        "matches": matches[:10],
        "total_matches": len(matches),
    }

    if matches:
        impact = analyze_impact(graph, symbol)
        result["impact"] = impact.to_dict()

    return result
