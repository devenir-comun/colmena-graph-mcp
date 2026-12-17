"""TDD tests for Colmena MCP MVP 1: bug fixes, graph indexing, invariants gate, and Blast Radius v2."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import real_ladybug as lb

from infra.code_intel.ontology_builder import build_ontology
from infra.ladybug.schema_ddl import CORE_NODES, CORE_RELS


def _init_temp_lbug(db_path: str) -> lb.Database:
    db = lb.Database(db_path)
    conn = lb.Connection(db)
    for ddl in CORE_NODES:
        try:
            conn.execute(ddl)
        except Exception:
            pass
    for ddl in CORE_RELS:
        try:
            conn.execute(ddl)
        except Exception:
            pass
    conn.close()
    return db


@pytest.mark.asyncio
async def test_get_dependency_chain_passes_params_and_returns_results(tmp_path: Path):
    """get_dependency_chain must pass $symbol and $limit params to LadybugDB."""
    db_path = str(tmp_path / "test_dep.lbug")
    db = _init_temp_lbug(db_path)
    conn = lb.Connection(db)
    conn.execute("CREATE (:CodeFunction {id: 'f1', name: 'caller_fn', module: 'app'})")
    conn.execute("CREATE (:CodeFunction {id: 'f2', name: 'target_fn', module: 'core'})")
    conn.execute(
        "MATCH (a:CodeFunction {id: 'f1'}), (b:CodeFunction {id: 'f2'}) "
        "CREATE (a)-[:FUNCTION_CALLS]->(b)"
    )
    conn.close()
    db.close()

    import app.mcp_server_full as srv

    ro_db = lb.Database(db_path, read_only=True)
    try:
        with patch.object(srv, "_get_ladybug", side_effect=lambda: lb.Connection(ro_db)):
            up_raw = await srv.get_dependency_chain("target_fn", direction="upstream", limit=10)
            up = json.loads(up_raw)
            assert isinstance(up, list), f"Expected list, got: {up}"
            assert len(up) == 1
            assert up[0]["from"] == "caller_fn"

            down_raw = await srv.get_dependency_chain("caller_fn", direction="downstream", limit=10)
            down = json.loads(down_raw)
            assert isinstance(down, list), f"Expected list, got: {down}"
            assert len(down) == 1
            assert down[0]["to"] == "target_fn"
    finally:
        ro_db.close()


@pytest.mark.asyncio
async def test_find_circular_dependencies_detects_3_node_cycles(tmp_path: Path):
    """find_circular_dependencies must detect 3-node cycles (a -> b -> c -> a), not only 2-node."""
    db_path = str(tmp_path / "test_cycle.lbug")
    db = _init_temp_lbug(db_path)
    conn = lb.Connection(db)
    conn.execute("CREATE (:CodeFunction {id: 'a', name: 'fn_a', module: 'm1'})")
    conn.execute("CREATE (:CodeFunction {id: 'b', name: 'fn_b', module: 'm2'})")
    conn.execute("CREATE (:CodeFunction {id: 'c', name: 'fn_c', module: 'm3'})")
    conn.execute("MATCH (x:CodeFunction {id: 'a'}), (y:CodeFunction {id: 'b'}) CREATE (x)-[:FUNCTION_CALLS]->(y)")
    conn.execute("MATCH (x:CodeFunction {id: 'b'}), (y:CodeFunction {id: 'c'}) CREATE (x)-[:FUNCTION_CALLS]->(y)")
    conn.execute("MATCH (x:CodeFunction {id: 'c'}), (y:CodeFunction {id: 'a'}) CREATE (x)-[:FUNCTION_CALLS]->(y)")
    conn.close()
    db.close()

    import app.mcp_server_full as srv

    ro_db = lb.Database(db_path, read_only=True)
    try:
        with patch.object(srv, "_get_ladybug", side_effect=lambda: lb.Connection(ro_db)):
            raw = await srv.find_circular_dependencies()
            data = json.loads(raw)
            assert data.get("circular_count", 0) >= 1, f"3-node cycle not detected: {data}"
    finally:
        ro_db.close()


def test_mcp_ladybug_opens_read_only_by_default(tmp_path: Path, monkeypatch):
    """_get_ladybug in mcp_server_full must open Database in read_only=True mode."""
    db_path = str(tmp_path / "ro_check.lbug")
    db = _init_temp_lbug(db_path)
    db.close()

    import app.mcp_server_full as srv

    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(tmp_path))
    old_db = srv._LADYBUG
    srv._LADYBUG = None
    try:
        conn1 = srv._get_ladybug(db_path)
        assert conn1 is not None
        # A second read_only Database handle on the same file succeeds ONLY if the first is also read_only
        db2 = lb.Database(db_path, read_only=True)
        db2.close()
        conn1.close()
    finally:
        if srv._LADYBUG is not None:
            try:
                srv._LADYBUG.close()
            except Exception:
                pass
        srv._LADYBUG = old_db


def test_ontology_builder_disambiguates_same_name_functions(tmp_path: Path):
    """Functions with the same name in different files must resolve local calls without overwriting each other."""
    mod_a = tmp_path / "mod_a"
    mod_b = tmp_path / "mod_b"
    mod_a.mkdir()
    mod_b.mkdir()
    (mod_a / "a.py").write_text("def helper():\n    return 1\n\ndef entry_a():\n    return helper()\n")
    (mod_b / "b.py").write_text("def helper():\n    return 2\n\ndef entry_b():\n    return helper()\n")

    graph = build_ontology(str(tmp_path))

    entry_a_id = next(nid for nid, n in graph.nodes.items() if n.get("name") == "entry_a")
    entry_b_id = next(nid for nid, n in graph.nodes.items() if n.get("name") == "entry_b")
    helper_a_id = next(
        nid for nid, n in graph.nodes.items()
        if n.get("name") == "helper" and "a.py" in n.get("file", "")
    )
    helper_b_id = next(
        nid for nid, n in graph.nodes.items()
        if n.get("name") == "helper" and "b.py" in n.get("file", "")
    )

    calls = {(e["from"], e["to"]) for e in graph.edges if e["type"] == "calls"}
    assert (entry_a_id, helper_a_id) in calls, "entry_a should call mod_a/a.py::helper"
    assert (entry_b_id, helper_b_id) in calls, "entry_b should call mod_b/b.py::helper"


# ── Structural Invariants Gate (core/structural_invariants.py) ─────────


def test_structural_invariants_gate_passes_on_valid_graph():
    from core.structural_invariants import validate_graph_invariants

    nodes = {
        "m1": {"type": "module", "name": "core"},
        "f1": {"type": "file", "name": "core/a.py", "module": "core"},
        "fn1": {"type": "function", "name": "foo", "module": "core", "file": "core/a.py"},
        "fn2": {"type": "function", "name": "bar", "module": "core", "file": "core/a.py"},
    }
    edges = [
        {"from": "f1", "to": "m1", "type": "belongs_to_module"},
        {"from": "fn1", "to": "f1", "type": "defined_in"},
        {"from": "fn2", "to": "f1", "type": "defined_in"},
        {"from": "fn1", "to": "fn2", "type": "calls"},
    ]
    report = validate_graph_invariants(nodes, edges)
    assert report.passed is True
    assert report.violations == []


def test_structural_invariants_gate_catches_dangling_orphan_and_core_boundary():
    from core.structural_invariants import validate_graph_invariants

    nodes = {
        "m_core": {"type": "module", "name": "core"},
        "m_infra": {"type": "module", "name": "infra"},
        "f_core": {"type": "file", "name": "core/bad.py", "module": "core"},
        "fn_orphan": {"type": "function", "name": "lonely", "module": "core"},
    }
    edges = [
        # Dangling call target
        {"from": "fn_orphan", "to": "ghost_fn", "type": "calls"},
        # Core depends on infra (hexagonal violation)
        {"from": "f_core", "to": "m_infra", "type": "depends_on"},
    ]
    report = validate_graph_invariants(nodes, edges)
    assert report.passed is False
    codes = {v.code for v in report.violations}
    assert "DANGLING_EDGE" in codes
    assert "ORPHAN_SYMBOL" in codes
    assert "CORE_LAYER_VIOLATION" in codes


# ── Blast Radius v2 (L1 / L2 / L3 + summary + batch) ───────────────────


def test_blast_radius_v2_tiers_l1_l2_l3_and_summary():
    from infra.code_intel.impact_analyzer import analyze_impact, analyze_impact_batch
    from infra.code_intel.ontology_builder import OntologyGraph

    g = OntologyGraph()
    g.nodes = {
        "f_auth": {"type": "file", "name": "app/auth.py", "module": "app"},
        "fn_target": {"type": "function", "name": "login", "file": "app/auth.py", "module": "app", "complexity": 4.0},
        "fn_l1_caller": {"type": "function", "name": "handle_request", "file": "app/api.py", "module": "app", "complexity": 3.0},
        "fn_l2_caller": {"type": "function", "name": "router_dispatch", "file": "app/router.py", "module": "app", "complexity": 12.0},
        "fn_l4_caller": {"type": "function", "name": "far_away", "file": "app/far.py", "module": "app", "complexity": 1.0},
        "fn_l3_mid": {"type": "function", "name": "mid_hop", "file": "app/mid.py", "module": "app", "complexity": 2.0},
        "fn_callee": {"type": "function", "name": "validate_token", "file": "core/tokens.py", "module": "core", "complexity": 15.0},
    }
    g.edges = [
        {"from": "fn_l1_caller", "to": "fn_target", "type": "calls"},
        {"from": "fn_l2_caller", "to": "fn_l1_caller", "type": "calls"},
        {"from": "fn_l3_mid", "to": "fn_l2_caller", "type": "calls"},
        {"from": "fn_l4_caller", "to": "fn_l3_mid", "type": "calls"},
        {"from": "fn_target", "to": "fn_callee", "type": "calls"},
    ]

    res = analyze_impact(g, "login", max_depth=3, hot_threshold=10.0)
    compact = res.to_compact_dict()

    assert compact["l1_direct"]["callers_count"] == 1
    assert compact["l1_direct"]["callees_count"] == 1
    # L2 is 2..3 hops: fn_l2_caller (hop 2) and fn_l3_mid (hop 3), NOT fn_l4_caller (hop 4)
    l2_names = {n["name"] for n in compact["l2_transitive"]["nodes"]}
    assert "router_dispatch" in l2_names
    assert "mid_hop" in l2_names
    assert "far_away" not in l2_names
    # L3 hot/fragile: intersection with complexity >= 10.0
    hot_names = {n["name"] for n in compact["l3_hot_fragile"]}
    assert "validate_token" in hot_names
    assert "router_dispatch" in hot_names
    assert "Blast radius" in compact["summary"]

    batch = analyze_impact_batch(g, ["login", "validate_token"])
    assert len(batch["results"]) == 2
    assert batch["combined_risk_level"] in {"low", "medium", "high", "critical"}
