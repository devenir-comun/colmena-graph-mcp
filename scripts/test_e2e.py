"""E2E test for Phase 2 — Code Intelligence."""
import sys
import time
from pathlib import Path



_PACKAGE_ROOT = str(Path(__file__).resolve().parents[1])
sys.path.insert(0, _PACKAGE_ROOT)

print("=== Phase 2 E2E Test ===")

print("1. Building ontology...")
from infra.code_intel import build_ontology, search_symbols, analyze_impact, compute_invariants  # noqa: E402
from core.graph_invariants import GraphInvariants  # noqa: E402

t0 = time.time()
graph = build_ontology('.')
dt = time.time() - t0
print(f"   {graph.node_count} nodes, {graph.edge_count} edges, {len(graph.modules)} modules in {dt:.2f}s")

print("2. Searching symbols...")
results = search_symbols(graph, 'impact_analyzer')
print(f"   Found {len(results)} matches for 'impact_analyzer'")
for r in results[:3]:
    print(f"     - {r['name']} ({r['type']}) in {r.get('file', '?')}")

print("3. Impact analysis...")
impact = analyze_impact(graph, 'build_ontology')
print(f"   Risk: {impact.risk_level.upper()}")
print(f"   Direct callers: {len(impact.direct_callers)}")
print(f"   Total impact count: {impact.total_impact_count}")

print("4. Graph invariants...")
inv_data = compute_invariants(graph)
inv = GraphInvariants(**inv_data)
print(f"   PageRank concentration: {inv.pagerank_concentration:.3f}")
print(f"   Hub-spoke score: {inv.hub_spoke_score:.3f}")
print(f"   Graph density: {inv.graph_density:.4f}")
print(f"   Communities: {inv.n_communities}")
print(f"   Oligopolistic: {inv.is_oligopolistic}")

print("=== ALL PASSED ===")
