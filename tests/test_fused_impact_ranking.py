"""TDD tests for fused 1-hop AST + historical co-change Top-K impact ranking."""

from __future__ import annotations

from infra.code_intel.ontology_builder import OntologyGraph


def _sample_graph() -> OntologyGraph:
    g = OntologyGraph()
    for fname in ("app/auth.py", "app/routes.py", "app/utils.py", "tests/test_auth.py", "tests/test_smoke.py"):
        g.nodes[f"file:{fname}"] = {"type": "file", "name": fname, "module": fname.split("/")[0]}
    # app/routes.py imports app/auth.py; app/auth.py imports app/utils.py
    g.edges.append({"from": "file:app/routes.py", "to": "file:app/auth.py", "type": "imports_file"})
    g.edges.append({"from": "file:app/auth.py", "to": "file:app/utils.py", "type": "imports_file"})
    return g


def test_rank_file_impact_fuses_ast_and_cochange_and_respects_top_k():
    from infra.code_intel.impact_analyzer import rank_file_impact

    g = _sample_graph()
    cochange = {
        "app/auth.py": {
            "app/routes.py": {"count": 4, "weight": 0.8},
            "tests/test_smoke.py": {"count": 3, "weight": 0.6},
            "config/extra1.py": {"count": 2, "weight": 0.2},
            "config/extra2.py": {"count": 2, "weight": 0.1},
        }
    }

    ranked = rank_file_impact(g, "app/auth.py", cochange_matrix=cochange, top_k=3)
    files = [r["file"] for r in ranked]

    assert len(ranked) == 3
    assert "app/auth.py" not in files
    # app/routes.py has BOTH AST 1-hop and strong co-change -> must rank #1
    assert files[0] == "app/routes.py"
    assert "ast_1hop" in ranked[0]["signals"] and "cochange" in ranked[0]["signals"]
    # tests/test_smoke.py has no static import edge, but strong co-change -> must be captured
    assert "tests/test_smoke.py" in files


def test_rank_file_impact_filters_to_live_files_when_provided():
    from infra.code_intel.impact_analyzer import rank_file_impact

    g = _sample_graph()
    cochange = {
        "app/auth.py": {
            "deleted/ghost.py": {"count": 10, "weight": 0.99},
            "tests/test_smoke.py": {"count": 2, "weight": 0.5},
        }
    }
    live = {"app/auth.py", "app/routes.py", "app/utils.py", "tests/test_auth.py", "tests/test_smoke.py"}
    ranked = rank_file_impact(g, "app/auth.py", cochange_matrix=cochange, top_k=5, live_files=live)
    files = [r["file"] for r in ranked]
    assert "deleted/ghost.py" not in files
    assert "tests/test_smoke.py" in files


def test_rank_file_impact_downweights_high_fanout_hubs_via_idf():
    from infra.code_intel.impact_analyzer import rank_file_impact

    g = OntologyGraph()
    # Create a hub imported by 15 files and a specific leaf imported only by app/auth.py
    g.nodes["file:app/auth.py"] = {"type": "file", "name": "app/auth.py", "module": "app"}
    g.nodes["file:config/settings.py"] = {"type": "file", "name": "config/settings.py", "module": "config"}
    g.nodes["file:app/token_signer.py"] = {"type": "file", "name": "app/token_signer.py", "module": "app"}
    g.edges.append({"from": "file:app/auth.py", "to": "file:config/settings.py", "type": "imports_file"})
    g.edges.append({"from": "file:app/auth.py", "to": "file:app/token_signer.py", "type": "imports_file"})

    for i in range(15):
        fname = f"pkg/mod_{i}.py"
        g.nodes[f"file:{fname}"] = {"type": "file", "name": fname, "module": "pkg"}
        g.edges.append({"from": f"file:{fname}", "to": "file:config/settings.py", "type": "imports_file"})

    ranked = rank_file_impact(g, "app/auth.py", top_k=5)
    by_file = {r["file"]: r["score"] for r in ranked}
    # Specific leaf module must outrank high fan-out hub
    assert by_file["app/token_signer.py"] > by_file["config/settings.py"]


def test_rank_file_impact_adds_decayed_sibling_prior_for_cohesive_packages():
    from infra.code_intel.impact_analyzer import rank_file_impact

    g = OntologyGraph()
    for fname in (
        "infra/ladybug/__init__.py",
        "infra/ladybug/blue_green.py",
        "infra/ladybug/writer_bus.py",
        "infra/ladybug/schema_ddl.py",
    ):
        g.nodes[f"file:{fname}"] = {"type": "file", "name": fname, "module": "infra"}

    ranked = rank_file_impact(g, "infra/ladybug/blue_green.py", top_k=5)
    by_file = {r["file"]: r for r in ranked}
    # Siblings in cohesive package (4 files <= 12) should be surfaced, excluding __init__.py
    assert "infra/ladybug/writer_bus.py" in by_file
    assert "same_directory_sibling" in by_file["infra/ladybug/writer_bus.py"]["signals"]
    assert "infra/ladybug/__init__.py" not in by_file
