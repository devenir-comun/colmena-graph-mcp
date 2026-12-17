"""TDD tests for TEST_COVERS confidence scoring and minimum regression test selector."""

from __future__ import annotations

from pathlib import Path

from infra.code_intel.ontology_builder import build_ontology


def test_select_tests_ranks_direct_import_above_transitive_and_convention(tmp_path: Path):
    from infra.code_intel.test_selector import select_tests_for_changes

    (tmp_path / "core").mkdir()
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()

    (tmp_path / "core" / "pricing.py").write_text("def calc_fee(x):\n    return x * 0.01\n")
    (tmp_path / "app" / "checkout.py").write_text(
        "from core.pricing import calc_fee\n\ndef pay(x):\n    return x + calc_fee(x)\n"
    )
    (tmp_path / "tests" / "test_pricing_direct.py").write_text(
        "from core.pricing import calc_fee\n\ndef test_fee():\n    assert calc_fee(100) == 1\n"
    )
    (tmp_path / "tests" / "test_checkout_e2e.py").write_text(
        "from app.checkout import pay\n\ndef test_pay():\n    assert pay(100) == 101\n"
    )
    (tmp_path / "tests" / "test_unrelated.py").write_text("def test_noop():\n    assert True\n")

    graph = build_ontology(str(tmp_path))
    result = select_tests_for_changes(graph, ["core/pricing.py"], max_depth=2)

    selected = {t["test_file"]: t for t in result["selected_tests"]}
    assert "tests/test_pricing_direct.py" in selected
    assert "tests/test_checkout_e2e.py" in selected
    assert "tests/test_unrelated.py" not in selected

    assert selected["tests/test_pricing_direct.py"]["confidence"] > selected["tests/test_checkout_e2e.py"]["confidence"]
    assert "direct_import" in selected["tests/test_pricing_direct.py"]["reasons"]
    assert "transitive_import" in selected["tests/test_checkout_e2e.py"]["reasons"]
    assert result["total_test_files"] == 3
    assert result["selected_count"] == 2
    assert result["reduction_pct"] > 30.0
    assert "tests/test_pricing_direct.py" in result["pytest_command"]


def test_select_tests_keeps_transitive_in_static_mode_and_prefers_fresh_observed(tmp_path: Path):
    from infra.code_intel.test_selector import select_tests_for_changes

    (tmp_path / "pkg").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text(
        "from pkg.a import helper_fn\n", encoding="utf-8"
    )
    (tmp_path / "pkg" / "a.py").write_text("def helper_fn():\n    return 1\n", encoding="utf-8")
    (tmp_path / "tests" / "test_direct.py").write_text(
        "from pkg.a import helper_fn\n\ndef test_direct():\n    assert helper_fn() == 1\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "test_via_public_api.py").write_text(
        "from pkg import helper_fn\n\ndef test_public():\n    assert callable(helper_fn)\n",
        encoding="utf-8",
    )
    graph = build_ontology(str(tmp_path))

    # Static mode: public-API test is reachable transitively, keep it (safe fallback).
    static_res = select_tests_for_changes(graph, ["pkg/a.py"], max_depth=2)
    static_selected = {t["test_file"]: t for t in static_res["selected_tests"]}
    assert "tests/test_direct.py" in static_selected
    assert "tests/test_via_public_api.py" in static_selected
    assert "transitive_import" in static_selected["tests/test_via_public_api.py"]["reasons"]

    observed = {"pkg/a.py": ["tests/test_direct.py"]}
    fresh_res = select_tests_for_changes(
        graph, ["pkg/a.py"], max_depth=2, observed_coverage=observed,
        observed_coverage_is_fresh=True,
    )
    fresh_selected = {t["test_file"]: t for t in fresh_res["selected_tests"]}
    assert "tests/test_direct.py" in fresh_selected
    assert "tests/test_via_public_api.py" not in fresh_selected

    stale_res = select_tests_for_changes(
        graph, ["pkg/a.py"], max_depth=2, observed_coverage=observed,
        observed_coverage_is_fresh=False,
    )
    stale_selected = {t["test_file"]: t for t in stale_res["selected_tests"]}
    assert "tests/test_via_public_api.py" in stale_selected


def test_select_tests_enclosing_symbol_granularity_selects_whole_function(tmp_path: Path):
    from infra.code_intel.test_selector import select_tests_for_changes

    (tmp_path / "core").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "core" / "branches.py").write_text(
        "def compute(x):\n"
        "    if x > 0:\n"
        "        return x + 1\n"
        "    return x - 1\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "test_pos.py").write_text(
        "from core.branches import compute\n\ndef test_pos():\n    assert compute(1) == 2\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "test_neg.py").write_text(
        "from core.branches import compute\n\ndef test_neg():\n    assert compute(-1) == -2\n",
        encoding="utf-8",
    )
    graph = build_ontology(str(tmp_path))
    line_cov = {
        "core/branches.py": {
            2: ["tests/test_pos.py"],
            3: ["tests/test_pos.py"],
            4: ["tests/test_neg.py"],
        }
    }
    changed_lines = {"core/branches.py": {3}}

    hunk_res = select_tests_for_changes(
        graph, ["core/branches.py"], changed_lines=changed_lines,
        line_coverage=line_cov, granularity="hunk",
    )
    assert [t["test_file"] for t in hunk_res["selected_tests"]] == ["tests/test_pos.py"]
    assert "observed_line" in hunk_res["selected_tests"][0]["reasons"]

    symbol_res = select_tests_for_changes(
        graph, ["core/branches.py"], changed_lines=changed_lines,
        line_coverage=line_cov, granularity="enclosing_symbol",
    )
    assert sorted(t["test_file"] for t in symbol_res["selected_tests"]) == [
        "tests/test_neg.py",
        "tests/test_pos.py",
    ]
    assert all("observed_symbol" in t["reasons"] for t in symbol_res["selected_tests"])


def test_select_tests_handles_changed_test_file_directly(tmp_path: Path):
    from infra.code_intel.test_selector import select_tests_for_changes

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_alpha.py").write_text("def test_a():\n    assert True\n")
    (tmp_path / "tests" / "test_beta.py").write_text("def test_b():\n    assert True\n")

    graph = build_ontology(str(tmp_path))
    result = select_tests_for_changes(graph, ["tests/test_alpha.py"])

    assert result["selected_count"] == 1
    assert result["selected_tests"][0]["test_file"] == "tests/test_alpha.py"
    assert result["selected_tests"][0]["confidence"] == 1.0


def test_load_observed_coverage_from_json_parses_pytest_cov_contexts(tmp_path: Path):
    import json
    from infra.code_intel.test_selector import load_observed_coverage_from_json

    cov_file = tmp_path / "cov.json"
    cov_file.write_text(
        json.dumps(
            {
                "files": {
                    "core\\sql_guard.py": {
                        "contexts": {
                            "10": ["tests/unit/test_sql_guard.py::test_allowed|run", ""],
                            "20": ["tests/test_smoke.py::test_boot|run"],
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    mapping = load_observed_coverage_from_json(str(cov_file))
    assert mapping == {
        "core/sql_guard.py": ["tests/test_smoke.py", "tests/unit/test_sql_guard.py"]
    }
    assert load_observed_coverage_from_json(str(tmp_path / "missing.json")) == {}


def test_load_line_coverage_from_json_maps_exact_lines(tmp_path: Path):
    import json
    from infra.code_intel.test_selector import load_line_coverage_from_json

    cov_file = tmp_path / "cov.json"
    cov_file.write_text(
        json.dumps(
            {
                "files": {
                    "core\\math_ops.py": {
                        "contexts": {
                            "2": ["tests/test_add.py::test_add_ok|run", ""],
                            "5": ["tests/test_mul.py::test_mul_ok|run"],
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    line_cov = load_line_coverage_from_json(str(cov_file))
    assert line_cov == {
        "core/math_ops.py": {
            2: ["tests/test_add.py"],
            5: ["tests/test_mul.py"],
        }
    }
    assert load_line_coverage_from_json(str(tmp_path / "missing.json")) == {}

    compact_file = tmp_path / "compact.json"
    compact_file.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "kind": "colmena.test_line_coverage",
                "tests": ["tests/test_add.py", "tests/test_mul.py"],
                "files": {
                    "core/math_ops.py": {
                        "lines": [[2, [0]], [5, [1]]]
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    assert load_line_coverage_from_json(str(compact_file)) == line_cov


def test_parse_git_diff_changed_lines_extracts_hunk_lines():
    from infra.code_intel.test_selector import parse_git_diff_changed_lines

    diff_text = (
        "diff --git a/core/math_ops.py b/core/math_ops.py\n"
        "index 1111111..2222222 100644\n"
        "--- a/core/math_ops.py\n"
        "+++ b/core/math_ops.py\n"
        "@@ -2 +2,2 @@ def add(a, b):\n"
        "-    return a + b\n"
        "+    val = a + b\n"
        "+    return val\n"
        "@@ -10,2 +11,0 @@ def dead():\n"
        "-    x = 1\n"
        "-    return x\n"
    )
    parsed = parse_git_diff_changed_lines(diff_text)
    assert parsed == {"core/math_ops.py": {2, 3, 11}}


def test_select_tests_hunk_mode_narrows_to_line_covering_tests_and_falls_back(tmp_path: Path):
    from infra.code_intel.test_selector import select_tests_for_changes

    (tmp_path / "core").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "core" / "math_ops.py").write_text(
        "def add(a, b):\n    return a + b\n\ndef mul(a, b):\n    return a * b\n"
    )
    (tmp_path / "tests" / "test_add.py").write_text(
        "from core.math_ops import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"
    )
    (tmp_path / "tests" / "test_mul.py").write_text(
        "from core.math_ops import mul\n\ndef test_mul():\n    assert mul(2, 3) == 6\n"
    )
    graph = build_ontology(str(tmp_path))
    line_cov = {
        "core/math_ops.py": {
            2: ["tests/test_add.py"],
            5: ["tests/test_mul.py"],
        }
    }

    # Hunk hit on line 2 -> ONLY test_add.py, NOT test_mul.py (even though test_mul imports math_ops.py)
    hunk_res = select_tests_for_changes(
        graph,
        ["core/math_ops.py"],
        changed_lines={"core/math_ops.py": {2}},
        line_coverage=line_cov,
    )
    assert [t["test_file"] for t in hunk_res["selected_tests"]] == ["tests/test_add.py"]
    assert "observed_line" in hunk_res["selected_tests"][0]["reasons"]

    # Uncovered line 99 -> clean fallback to file-level graph selection (both direct importers)
    fallback_res = select_tests_for_changes(
        graph,
        ["core/math_ops.py"],
        changed_lines={"core/math_ops.py": {99}},
        line_coverage=line_cov,
    )
    assert sorted(t["test_file"] for t in fallback_res["selected_tests"]) == [
        "tests/test_add.py",
        "tests/test_mul.py",
    ]


def test_is_test_file_multilanguage_conventions():
    from infra.code_intel.test_selector import _is_test_file

    test_paths = [
        "tests/test_alpha.py",
        "pkg/test_beta.py",
        "pkg/beta_test.py",
        "binding/context_test.go",
        "handler.spec.ts",
        "packages/zod/src/v4/classic/tests/validate.test.ts",
        "packages/zod/src/v4/tests/helpers.ts",
        "src/__tests__/button.js",
        "tests/integration/flow.rs",
        "pkg/api_test.rs",
    ]
    non_test_paths = [
        "src/click/testing.py",
        "packages/docs/components/bronze.tsx",
        "packages/bench/compile-endsWith.ts",
        "binding/json.go",
        "axum/src/extract/mod.rs",
        ".github/workflows/tests.yml",
    ]
    assert all(_is_test_file(path) for path in test_paths)
    assert not any(_is_test_file(path) for path in non_test_paths)
