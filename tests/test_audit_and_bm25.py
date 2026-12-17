"""Tests for architecture audit (dead symbols) and conditioned BM25 backfill."""

from __future__ import annotations

import json
from pathlib import Path

from infra.code_intel.graph_diagnostics import (
    find_dead_symbols,
    run_architecture_audit,
)
from infra.code_intel.ontology_builder import OntologyGraph, build_ontology


def test_tokenize_splits_snake_and_camel_case():
    from infra.code_intel.bm25 import tokenize

    tokens = tokenize("parseHTTPResponse get_user_id billing_invoice")
    assert "parse" in tokens and "http" in tokens and "response" in tokens
    assert {"get", "user", "id", "billing", "invoice"} <= set(tokens)


def _large_graph(n_files: int, with_target_doc: bool = True) -> OntologyGraph:
    graph = OntologyGraph()
    for i in range(n_files):
        name = f"modules/mod_{i}.py"
        node = {"type": "file", "name": name, "module": "modules"}
        if i == 0:
            node["docstring"] = "parse payment invoice settlement ledger"
        if i == n_files - 1 and with_target_doc:
            node["docstring"] = "payment settlement invoice parser"
        graph.nodes[f"file:{name}"] = node
    return graph


def test_rank_file_impact_bm25_backfill_only_activates_on_large_sparse_graph():
    from infra.code_intel.impact_analyzer import rank_file_impact

    seed = "modules/mod_0.py"
    large = _large_graph(301)
    ranked = rank_file_impact(large, seed, top_k=3)
    assert ranked, "large sparse graph should use BM25 backfill"
    assert all(item["source"] == "bm25_backfill" for item in ranked)
    assert all(item["confidence"] <= 0.5 for item in ranked)
    assert all(item["score"] <= 0.35 for item in ranked)
    assert "modules/mod_300.py" in {item["file"] for item in ranked}

    from infra.code_intel.bm25 import get_bm25_index

    assert get_bm25_index(large) is get_bm25_index(large)

    small = _large_graph(50)
    assert rank_file_impact(small, seed, top_k=3) == []


def test_rank_file_impact_skips_bm25_when_primary_candidates_fill_top_k():
    from infra.code_intel.impact_analyzer import rank_file_impact

    graph = _large_graph(301)
    seed = "modules/mod_0.py"
    for i in (1, 2, 3):
        graph.edges.append({
            "from": f"file:{seed}",
            "to": f"file:modules/mod_{i}.py",
            "type": "imports_file",
        })
    ranked = rank_file_impact(graph, seed, top_k=3)
    assert len(ranked) == 3
    assert all("bm25_backfill" not in item["signals"] for item in ranked)


def test_find_dead_symbols_filters_callers_coverage_churn_and_entrypoints(tmp_path: Path):
    (tmp_path / "core").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "core" / "called.py").write_text(
        "def called():\n    return 1\n\ndef caller():\n    return called()\n",
        encoding="utf-8",
    )
    (tmp_path / "core" / "dead.py").write_text(
        "def unused():\n    return 0\n\n"
        "def _private_dead():\n    return 0\n\n"
        "class C:\n"
        "    def method(self):\n"
        "        return 0\n\n"
        "@app.get('/x')\n"
        "def endpoint():\n"
        "    return 0\n",
        encoding="utf-8",
    )
    (tmp_path / "core" / "covered.py").write_text(
        "def covered_fn():\n    return 1\n", encoding="utf-8"
    )
    (tmp_path / "tests" / "test_called.py").write_text(
        "from core.called import called\n\ndef test_called():\n    assert called() == 1\n",
        encoding="utf-8",
    )
    graph = build_ontology(str(tmp_path))
    observed = {"core/covered.py": ["tests/test_called.py"]}
    line_cov = {"core/covered.py": {1: ["tests/test_called.py"]}}
    churn = {"core/called.py": 2, "core/dead.py": 0}
    report = find_dead_symbols(
        graph,
        observed_coverage=observed,
        line_coverage=line_cov,
        file_churn=churn,
    )
    by_qual = {item["qualname"]: item for item in report["dead_code_symbols"]}
    assert "unused" in by_qual
    assert "_private_dead" in by_qual
    assert "C.method" in by_qual
    assert by_qual["unused"]["confidence"] == "high"
    assert by_qual["C.method"]["confidence"] == "medium"
    assert "called" not in by_qual
    assert "caller" not in by_qual  # file churned recently
    assert "covered_fn" not in by_qual
    assert "test_called" not in by_qual
    assert report["coverage_known"] is True
    assert report["churn_known"] is True


def test_find_dead_symbols_marks_called_private_helpers_alive(tmp_path: Path):
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "helpers.py").write_text(
        "def _format_value(x):\n    return f'{x}'\n\n"
        "def callback():\n    return 1\n\n"
        "def register(fn):\n    return fn\n\n"
        "def public_entry(x):\n    return _format_value(x)\n\n"
        "HANDLER = register(callback)\n",
        encoding="utf-8",
    )
    graph = build_ontology(str(tmp_path))
    report = find_dead_symbols(graph, file_churn={}, max_symbols=50)
    names = {item["qualname"] for item in report["dead_code_symbols"]}
    assert "_format_value" not in names
    assert "callback" not in names


def test_run_architecture_audit_combines_all_sections(tmp_path: Path):
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "unused.py").write_text(
        "def never_called():\n    return 0\n", encoding="utf-8"
    )
    (tmp_path / "core" / "props.py").write_text(
        "class Flag:\n    @property\n    def active(self):\n        return True\n",
        encoding="utf-8",
    )
    graph = build_ontology(str(tmp_path))
    report = run_architecture_audit(
        graph,
        cochange_matrix={},
        observed_coverage=None,
        line_coverage=None,
        file_churn=None,
    )
    assert report["summary"]["dead_symbol_count"] >= 1
    assert {"summary", "blindspots", "hidden_couplings", "dead_code_symbols"} <= set(report)
    assert any(item["symbol"] == "never_called" for item in report["dead_code_symbols"])
    assert not any(item["symbol"] == "active" for item in report["dead_code_symbols"])


def test_cli_audit_json_and_markdown(tmp_path: Path, capsys):
    from scripts import colmena_cli as cli

    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "unused.py").write_text(
        "def never_called():\n    return 0\n", encoding="utf-8"
    )
    code = cli.main(["audit", "--path", str(tmp_path), "--format", "json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["repo_root"] == str(tmp_path.resolve())
    assert payload["summary"]["dead_symbol_count"] >= 1
    assert any(item["symbol"] == "never_called" for item in payload["dead_code_symbols"])

    code = cli.main(["audit", "--path", str(tmp_path), "--format", "md"])
    assert code == 0
    markdown = capsys.readouterr().out
    assert "# Colmena Architecture Audit" in markdown
    assert "## Dead code symbols" in markdown
