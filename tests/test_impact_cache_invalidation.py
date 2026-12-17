"""Regression tests for graph index cache invalidation on same-size edits."""

from __future__ import annotations

from infra.code_intel.impact_analyzer import analyze_file_impact, analyze_impact
from infra.code_intel.ontology_builder import OntologyGraph


def test_graph_index_rebuilds_after_in_place_symbol_rename():
    graph = OntologyGraph()
    graph.nodes["fn:old"] = {
        "type": "function", "name": "old_fn", "file": "a.py",
    }
    graph.nodes["fn:caller"] = {
        "type": "function", "name": "caller", "file": "b.py",
    }
    graph.edges.append({
        "from": "fn:caller", "to": "fn:old", "type": "calls",
    })
    assert analyze_impact(graph, "old_fn", max_depth=1).direct_callers

    nodes_before, edges_before, version_before = (
        graph.node_count, graph.edge_count, graph.version,
    )
    graph.nodes["fn:old"]["name"] = "renamed_fn"

    assert graph.node_count == nodes_before
    assert graph.edge_count == edges_before
    assert graph.version > version_before
    assert analyze_impact(graph, "old_fn", max_depth=1).direct_callers == []
    assert analyze_impact(graph, "renamed_fn", max_depth=1).direct_callers


def test_graph_index_rebuilds_after_in_place_import_edge_edit():
    graph = OntologyGraph()
    graph.nodes["file:a"] = {"type": "file", "name": "a.py"}
    graph.nodes["file:b"] = {"type": "file", "name": "b.py"}
    graph.nodes["file:c"] = {"type": "file", "name": "c.py"}
    graph.edges.append({
        "from": "file:b", "to": "file:a", "type": "imports_file",
    })
    assert analyze_file_impact(graph, "a.py")["l1_direct_files"] == ["b.py"]

    edges_before, version_before = graph.edge_count, graph.version
    graph.edges[0]["from"] = "file:c"

    assert graph.edge_count == edges_before
    assert graph.version > version_before
    assert analyze_file_impact(graph, "a.py")["l1_direct_files"] == ["c.py"]

    # Replacing the list itself must also be tracked.
    graph.edges = [{
        "from": "file:b", "to": "file:a", "type": "imports_file",
    }]
    assert analyze_file_impact(graph, "a.py")["l1_direct_files"] == ["b.py"]


def test_graph_index_rebuilds_after_top_level_node_and_edge_edits():
    graph = OntologyGraph()
    graph.nodes["fn:a"] = {"type": "function", "name": "target", "file": "a.py"}
    assert analyze_impact(graph, "target", max_depth=1).direct_callers == []
    graph.nodes["fn:b"] = {"type": "function", "name": "caller", "file": "b.py"}
    graph.edges.extend([{
        "from": "fn:b", "to": "fn:a", "type": "calls",
    }])
    assert analyze_impact(graph, "target", max_depth=1).direct_callers
    graph.edges[0]["to"] = "fn:missing"
    assert analyze_impact(graph, "target", max_depth=1).direct_callers == []


def test_bm25_cache_invalidates_after_same_size_in_place_edit():
    from infra.code_intel.bm25 import get_bm25_index

    graph = OntologyGraph()
    graph.nodes["file:a.py"] = {
        "type": "file", "name": "a.py", "docstring": "alpha parser",
    }
    first = get_bm25_index(graph)
    assert get_bm25_index(graph) is first
    graph.nodes["file:a.py"]["docstring"] = "omega parser"
    second = get_bm25_index(graph)
    assert second is not first


def test_bm25_cache_invalidates_after_nested_list_mutation():
    from infra.code_intel.bm25 import get_bm25_index

    graph = OntologyGraph()
    graph.nodes["file:c.py"] = {"type": "file", "name": "c.py"}
    graph.nodes["class:c"] = {
        "type": "class", "name": "C", "file": "c.py", "methods": ["oldmethod"],
    }
    first = get_bm25_index(graph)
    assert first.search("oldmethod")
    assert not first.search("newmethod")
    version_before = graph.version
    graph.nodes["class:c"]["methods"].append("newmethod")
    assert graph.version > version_before
    second = get_bm25_index(graph)
    assert second is not first
    assert second.search("newmethod")
