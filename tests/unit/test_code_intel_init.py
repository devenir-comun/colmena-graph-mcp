"""Tests for infra/code_intel/__init__.py — search_symbols, compute_invariants, explain_symbol."""

import sys



sys.path.insert(0, '.')
import pytest
from infra.code_intel.ontology_builder import OntologyGraph


@pytest.fixture
def empty_graph():
    return OntologyGraph()


@pytest.fixture
def sample_graph():
    g = OntologyGraph()
    g.nodes["f1"] = {"name": "build_ontology", "type": "function", "module": "core",
                      "file": "core/builder.py", "docstring": "Builds the code ontology"}
    g.nodes["f2"] = {"name": "search_symbols", "type": "function", "module": "core",
                      "file": "core/searcher.py", "docstring": "Searches symbols"}
    g.nodes["m1"] = {"name": "core", "type": "module"}
    g.edges = [
        {"from": "f1", "to": "m1", "type": "defined_in"},
        {"from": "f2", "to": "m1", "type": "defined_in"},
    ]
    g.built_at = 1000.0
    return g


class TestSearchSymbols:
    def test_empty_graph(self, empty_graph):
        from infra.code_intel import search_symbols
        results = search_symbols(empty_graph, "test")
        assert results == []

    def test_finds_by_name(self, sample_graph):
        from infra.code_intel import search_symbols
        results = search_symbols(sample_graph, "build_ontology")
        assert len(results) == 1
        assert results[0]["name"] == "build_ontology"

    def test_finds_by_docstring(self, sample_graph):
        from infra.code_intel import search_symbols
        results = search_symbols(sample_graph, "Searches symbols")
        assert len(results) >= 1

    def test_case_insensitive(self, sample_graph):
        from infra.code_intel import search_symbols
        results = search_symbols(sample_graph, "BUILD")
        assert len(results) >= 1

    def test_limit(self, sample_graph):
        from infra.code_intel import search_symbols
        results = search_symbols(sample_graph, "symbol", limit=1)
        assert len(results) <= 1

    def test_exact_name_match_ranks_first(self):
        from infra.code_intel import search_symbols
        from infra.code_intel.ontology_builder import OntologyGraph

        g = OntologyGraph()
        # Substring/docstring matches are inserted before the exact symbol.
        g.nodes["n1"] = {"name": "echo_via_pager", "type": "function", "file": "a.py"}
        g.nodes["n2"] = {"name": "unstyle", "type": "function", "file": "b.py", "docstring": "echo without style"}
        g.nodes["n3"] = {"name": "echo", "type": "function", "file": "c.py"}
        results = search_symbols(g, "echo", limit=1)
        assert results[0]["name"] == "echo"
        assert results[0]["file"] == "c.py"


class TestComputeInvariants:
    def test_empty_graph(self, empty_graph):
        from infra.code_intel import compute_invariants
        result = compute_invariants(empty_graph)
        assert result["total_nodes"] == 0

    def test_with_nodes(self, sample_graph):
        from infra.code_intel import compute_invariants
        result = compute_invariants(sample_graph)
        assert result["total_nodes"] == 3
        assert result["total_edges"] == 2
        assert "pagerank" in result
        assert "degree_centrality" in result

    def test_modularity_computed(self, sample_graph):
        from infra.code_intel import compute_invariants
        result = compute_invariants(sample_graph)
        assert "modularity" in result


class TestExplainSymbol:
    def test_no_match(self, sample_graph):
        from infra.code_intel import explain_symbol
        result = explain_symbol(sample_graph, "nonexistent")
        assert result["total_matches"] == 0

    def test_match_by_name(self, sample_graph):
        from infra.code_intel import explain_symbol
        result = explain_symbol(sample_graph, "build_ontology")
        assert result["total_matches"] >= 1

    def test_match_by_id(self, sample_graph):
        from infra.code_intel import explain_symbol
        result = explain_symbol(sample_graph, "f1")
        assert result["total_matches"] >= 1
