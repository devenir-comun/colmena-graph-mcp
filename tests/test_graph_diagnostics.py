"""TDD tests for coverage blindspots, dead-code candidates, and hidden temporal coupling."""
from __future__ import annotations

from pathlib import Path

from infra.code_intel.ontology_builder import build_ontology


def test_find_coverage_blindspots_and_dead_code_candidates(tmp_path: Path):
    from infra.code_intel.graph_diagnostics import find_coverage_blindspots

    (tmp_path / "core").mkdir()
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()

    # Critical hub: imported by 2 files, has churn, 0 observed tests -> BLINDSPOT
    (tmp_path / "core" / "hub.py").write_text("def critical():\n    return 42\n")
    (tmp_path / "app" / "a.py").write_text("from core.hub import critical\n\ndef run_a():\n    return critical()\n")
    (tmp_path / "app" / "b.py").write_text("from core.hub import critical\n\ndef run_b():\n    return critical()\n")
    # Covered file: has observed test -> NOT a blindspot
    (tmp_path / "core" / "safe.py").write_text("def ok():\n    return 1\n")
    (tmp_path / "tests" / "test_safe.py").write_text("from core.safe import ok\n\ndef test_ok():\n    assert ok() == 1\n")
    # Dead file: 0 importers, 0 coverage, 0 recent churn -> DEAD CANDIDATE
    (tmp_path / "core" / "legacy.py").write_text("def unused():\n    return 0\n")

    graph = build_ontology(str(tmp_path))
    observed = {"core/safe.py": ["tests/test_safe.py"]}
    churn = {"core/hub.py": 5, "core/safe.py": 3, "app/a.py": 1, "app/b.py": 1}

    report = find_coverage_blindspots(
        graph,
        observed_coverage=observed,
        file_churn=churn,
        min_importers=2,
        min_churn=2,
    )

    blind_files = [b["file"] for b in report["blindspots"]]
    assert "core/hub.py" in blind_files
    assert "core/safe.py" not in blind_files

    dead_files = [d["file"] for d in report["dead_code_candidates"]]
    assert "core/legacy.py" in dead_files
    assert "core/hub.py" not in dead_files


def test_find_hidden_coupling_detects_cochange_without_ast_edges(tmp_path: Path):
    from infra.code_intel.graph_diagnostics import find_hidden_coupling

    (tmp_path / "core").mkdir()
    (tmp_path / "infra").mkdir()

    # No AST edge between core/schema.py and infra/serializer.py
    (tmp_path / "core" / "schema.py").write_text("FIELDS = ['a', 'b']\n")
    (tmp_path / "infra" / "serializer.py").write_text("def dump(x):\n    return str(x)\n")
    # Direct AST edge between core/schema.py and core/validator.py
    (tmp_path / "core" / "validator.py").write_text("from core.schema import FIELDS\n")

    graph = build_ontology(str(tmp_path))
    cochange = {
        "core/schema.py": {
            "infra/serializer.py": {"count": 4, "weight": 0.67},
            "core/validator.py": {"count": 4, "weight": 0.67},
        },
        "infra/serializer.py": {
            "core/schema.py": {"count": 4, "weight": 0.80},
        },
        "core/validator.py": {
            "core/schema.py": {"count": 4, "weight": 0.80},
        },
    }

    report = find_hidden_coupling(graph, cochange, min_count=2, min_weight=0.25)
    pairs = {(item["file_a"], item["file_b"]) for item in report["hidden_couplings"]}
    # core/schema.py <-> infra/serializer.py has 0 AST edges -> detected!
    assert ("core/schema.py", "infra/serializer.py") in pairs
    # core/schema.py <-> core/validator.py has an IMPORTS_FILE edge -> NOT hidden!
    assert ("core/schema.py", "core/validator.py") not in pairs
    assert ("core/validator.py", "core/schema.py") not in pairs


def test_audit_diagnostics_exclude_docs_examples_and_bench(tmp_path: Path):
    from infra.code_intel.graph_diagnostics import (
        find_coverage_blindspots,
        find_dead_symbols,
        find_hidden_coupling,
    )

    for directory in ("core", "docs", "examples", "archive", "packages/bench"):
        (tmp_path / directory).mkdir(parents=True, exist_ok=True)
    (tmp_path / "core" / "prod.py").write_text(
        "def prod_unused():\n    return 0\n", encoding="utf-8"
    )
    (tmp_path / "archive" / "old.py").write_text(
        "def archived_unused():\n    return 0\n", encoding="utf-8"
    )
    (tmp_path / "docs" / "demo.py").write_text(
        "def docs_unused():\n    return 0\n", encoding="utf-8"
    )
    (tmp_path / "examples" / "cli.py").write_text(
        "def example_unused():\n    return 0\n", encoding="utf-8"
    )
    (tmp_path / "packages" / "bench" / "bench.ts").write_text(
        "export function benchUnused() { return 0; }\n", encoding="utf-8"
    )
    graph = build_ontology(str(tmp_path))

    dead = find_dead_symbols(graph, file_churn={}, max_symbols=100)
    dead_files = {item["file"] for item in dead["dead_code_symbols"]}
    assert "core/prod.py" in dead_files
    assert not (dead_files & {"docs/demo.py", "examples/cli.py", "archive/old.py", "packages/bench/bench.ts"})

    blind = find_coverage_blindspots(graph, file_churn={})
    assert blind["total_source_files"] == 1
    assert [item["file"] for item in blind["dead_code_candidates"]] == ["core/prod.py"]

    cochange = {
        "docs/a.py": {"docs/b.py": {"count": 3, "weight": 1.0}},
        "core/a.py": {"core/b.py": {"count": 3, "weight": 1.0}},
    }
    hidden = find_hidden_coupling(graph, cochange)
    pairs = {(item["file_a"], item["file_b"]) for item in hidden["hidden_couplings"]}
    assert ("docs/a.py", "docs/b.py") not in pairs
    assert ("core/a.py", "core/b.py") in pairs


def test_audit_skips_exported_go_ts_symbols_init_and_testdata(tmp_path: Path):
    from infra.code_intel.graph_diagnostics import find_dead_symbols

    (tmp_path / "pkg").mkdir()
    (tmp_path / "testdata").mkdir()
    (tmp_path / "pkg" / "api.ts").write_text(
        "export function publicTs() { return 1; }\n"
        "function privateTsDead() { return 0; }\n",
        encoding="utf-8",
    )
    (tmp_path / "pkg" / "api.go").write_text(
        "package pkg\n\n"
        "func PublicGo() int { return 1 }\n\n"
        "func privateGoDead() int { return 0 }\n\n"
        "func init() {}\n",
        encoding="utf-8",
    )
    (tmp_path / "testdata" / "fixture.go").write_text(
        "package testdata\n\nfunc Fixture() int { return 0 }\n",
        encoding="utf-8",
    )
    graph = build_ontology(str(tmp_path))
    report = find_dead_symbols(graph, file_churn={}, max_symbols=100)
    names = {item["qualname"] for item in report["dead_code_symbols"]}
    assert "publicTs" not in names
    assert "PublicGo" not in names
    assert "init" not in names
    assert "Fixture" not in names
    assert "privateTsDead" in names
    assert "privateGoDead" in names


def test_audit_marks_ts_default_export_and_assignment_refs_alive(tmp_path: Path):
    from infra.code_intel.graph_diagnostics import find_dead_symbols

    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "mod.ts").write_text(
        "const helper = (x: number): number => x + 1;\n"
        "const shim = (x: number): number => helper(x);\n"
        "export default helper;\n"
        "target.run = shim;\n",
        encoding="utf-8",
    )
    graph = build_ontology(str(tmp_path))
    report = find_dead_symbols(graph, file_churn={}, max_symbols=50)
    names = {item["qualname"] for item in report["dead_code_symbols"]}
    assert "helper" not in names
    assert "shim" not in names
