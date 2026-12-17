"""Runner-aware test commands and graph-real recommended tests."""

from pathlib import Path

from infra.code_intel.impact_analyzer import analyze_impact
from infra.code_intel.ontology_builder import build_ontology
from infra.code_intel.test_selector import build_test_command, select_tests_for_changes


def _rust_repo(tmp_path: Path) -> Path:
    (tmp_path / "Cargo.toml").write_text(
        '[workspace]\nmembers = ["crates/alpha"]\n', encoding="utf-8"
    )
    crate = tmp_path / "crates" / "alpha"
    (crate / "src").mkdir(parents=True)
    (crate / "tests").mkdir()
    (crate / "Cargo.toml").write_text(
        '[package]\nname = "alpha-pkg"\nversion = "0.1.0"\n', encoding="utf-8"
    )
    (crate / "src" / "lib.rs").write_text(
        "pub mod engine;\npub use engine::submit;\n", encoding="utf-8"
    )
    (crate / "src" / "engine.rs").write_text(
        "pub fn submit() -> i32 { 1 }\n", encoding="utf-8"
    )
    (crate / "tests" / "engine_test.rs").write_text(
        "use alpha_pkg::submit;\n#[test]\nfn t() { assert_eq!(submit(), 1); }\n",
        encoding="utf-8",
    )
    return tmp_path


def test_rust_select_tests_emits_cargo_command(tmp_path: Path):
    root = _rust_repo(tmp_path)
    graph = build_ontology(str(root))
    result = select_tests_for_changes(graph, ["crates/alpha/src/engine.rs"])
    cmd = result["pytest_command"]
    assert "cargo test" in cmd
    assert "-p alpha-pkg" in cmd
    assert "--test engine_test" in cmd
    assert "pytest" not in cmd


def test_go_select_tests_emits_go_command(tmp_path: Path):
    (tmp_path / "go.mod").write_text("module example.com/proj\n\ngo 1.22\n", encoding="utf-8")
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "a.go").write_text("package pkg\n\nfunc A() int { return 1 }\n", encoding="utf-8")
    (pkg / "a_test.go").write_text(
        "package pkg\n\nimport \"testing\"\n\nfunc TestA(t *testing.T) {\n if A() != 1 { t.Fatal(\"x\") }\n}\n",
        encoding="utf-8",
    )
    graph = build_ontology(str(tmp_path))
    result = select_tests_for_changes(graph, ["pkg/a.go"])
    assert "go test ./pkg/..." in result["pytest_command"]
    assert "pytest" not in result["pytest_command"]


def test_impact_recommended_tests_are_real_graph_files(tmp_path: Path):
    root = _rust_repo(tmp_path)
    graph = build_ontology(str(root))
    result = analyze_impact(graph, "submit")
    graph_files = {
        str(n.get("name", "")).replace("\\", "/")
        for n in graph.nodes.values()
        if n.get("type") == "file"
    }
    assert result.recommended_tests, "expected at least the convention-matched test file"
    for rec in result.recommended_tests:
        assert rec in graph_files, rec
        assert not rec.endswith(".rs.py"), rec
    assert "crates/alpha/tests/engine_test.rs" in result.recommended_tests


def test_search_suggestions_on_empty_result(tmp_path: Path):
    from infra.code_intel import search_symbols

    (tmp_path / "book.py").write_text(
        "class PerpBookSnapshot:\n    pass\n\n"
        "class BookProxySignal:\n    pass\n\n"
        "def submit_order():\n    return 1\n",
        encoding="utf-8",
    )
    graph = build_ontology(str(tmp_path))
    hits = search_symbols(graph, "OrderBook")
    assert hits and all(h.get("suggested") for h in hits)
    names = {h["name"] for h in hits}
    assert "PerpBookSnapshot" in names
    # Exact hits are not annotated as suggestions.
    exact = search_symbols(graph, "submit_order")
    assert exact and not any(h.get("suggested") for h in exact)
    # Gibberish stays empty.
    assert search_symbols(graph, "Zzqqxx") == []


def test_build_test_command_fallback_by_changed_ext():
    assert build_test_command([], fallback_files=["src/lib.rs"]) == "cargo test"
    assert build_test_command([], fallback_files=["main.go"]) == "go test ./..."
    assert build_test_command([], fallback_files=["app.py"]) == "pytest tests/"
    assert "cargo test" in build_test_command(["crates/x/tests/it.rs"])
    assert "pytest" in build_test_command(["tests/test_a.py"])
