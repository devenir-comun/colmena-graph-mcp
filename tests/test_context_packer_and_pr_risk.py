"""TDD tests for Token-Budgeted Context Pack and PR Risk Report."""
from __future__ import annotations

from pathlib import Path

from infra.code_intel.ontology_builder import build_ontology


def test_pack_context_rejects_seed_outside_project_root(tmp_path: Path):
    import pytest

    from infra.code_intel.context_packer import pack_context

    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "secret.py"
    outside.write_text("SECRET = 'do not leak'\n", encoding="utf-8")
    graph = build_ontology(str(repo))

    with pytest.raises(ValueError, match="inside the project root"):
        pack_context(graph, "../secret.py", root_dir=str(repo), token_budget=500)


def test_pack_context_filters_low_relative_score_neighbors(tmp_path: Path):
    import pytest

    from infra.code_intel.context_packer import pack_context

    (tmp_path / "core").mkdir()
    (tmp_path / "app").mkdir()
    (tmp_path / "core" / "seed.py").write_text(
        "def seed():\n    return 1\n", encoding="utf-8"
    )
    (tmp_path / "core" / "low.py").write_text(
        "def low():\n    return 0\n", encoding="utf-8"
    )
    (tmp_path / "app" / "high.py").write_text(
        "from core.seed import seed\n\ndef high():\n    return seed()\n",
        encoding="utf-8",
    )
    graph = build_ontology(str(tmp_path))

    unfiltered = pack_context(
        graph, "core/seed.py", root_dir=str(tmp_path), token_budget=500,
        top_k=3, min_neighbor_relative_score=0.0,
    )
    unfiltered_files = {n["file"] for n in unfiltered["neighbors_included"]}
    assert {"app/high.py", "core/low.py"} <= unfiltered_files

    filtered = pack_context(
        graph, "core/seed.py", root_dir=str(tmp_path), token_budget=500,
        top_k=3, min_neighbor_relative_score=0.5,
    )
    files = {n["file"] for n in filtered["neighbors_included"]}
    assert "app/high.py" in files
    assert "core/low.py" not in files
    assert filtered["neighbors_filtered_by_score"] >= 1
    assert filtered["neighbor_tokens"] == sum(n["tokens"] for n in filtered["neighbors_included"])

    with pytest.raises(ValueError, match="min_neighbor_relative_score"):
        pack_context(graph, "core/seed.py", root_dir=str(tmp_path), min_neighbor_relative_score=1.5)


def test_pack_context_respects_token_budget_and_extracts_signatures(tmp_path: Path):
    from infra.code_intel.context_packer import pack_context

    (tmp_path / "core").mkdir()
    (tmp_path / "app").mkdir()
    (tmp_path / "core" / "tax.py").write_text(
        'def rate(x: float) -> float:\n    """Compute tax."""\n    return x * 0.21\n'
    )
    # Neighbor 1: imported, has long body that should be stripped to signature + docstring only
    long_body = "\n".join(f"    step_{i} = {i}" for i in range(80))
    (tmp_path / "app" / "invoice.py").write_text(
        "from core.tax import rate\n\n"
        "def build_invoice(amount: float) -> dict:\n"
        '    """Build customer invoice."""\n'
        f"{long_body}\n"
        "    return {'total': amount + rate(amount)}\n"
    )
    (tmp_path / "app" / "huge_extra.py").write_text(
        "from core.tax import rate\n\n"
        + "\n".join(f"def extra_fn_{i}(a: int, b: int) -> int:\n    return a + b + {i}\n" for i in range(40))
    )

    graph = build_ontology(str(tmp_path))
    packed = pack_context(graph, "core/tax.py", root_dir=str(tmp_path), token_budget=220, top_k=8)

    assert packed["seed_file"] == "core/tax.py"
    assert packed["tokens_used"] <= 220
    assert "def rate(x: float) -> float:" in packed["packed_markdown"]
    assert "def build_invoice(amount: float) -> dict:" in packed["packed_markdown"]
    # Body of neighbor must NOT be included
    assert "step_42 = 42" not in packed["packed_markdown"]
    assert packed["neighbors_skipped"] >= 1


def test_pack_context_reserves_neighbor_budget_for_large_seed(tmp_path: Path):
    from infra.code_intel.context_packer import pack_context

    (tmp_path / "core").mkdir()
    (tmp_path / "app").mkdir()
    seed_source = '"""Seed module."""\n' + "\n".join(f"# filler {i}" for i in range(240))
    (tmp_path / "core" / "huge.py").write_text(seed_source + "\n\ndef seed_fn():\n    return 1\n", encoding="utf-8")
    (tmp_path / "app" / "neighbor.py").write_text(
        "from core.huge import seed_fn\n\n"
        "def neighbor_fn(value: int) -> int:\n"
        '    """Neighbor signature."""\n'
        "    return value + seed_fn()\n",
        encoding="utf-8",
    )

    graph = build_ontology(str(tmp_path))
    packed = pack_context(graph, "core/huge.py", root_dir=str(tmp_path), token_budget=160, top_k=4)

    assert packed["seed_truncated"] is True
    assert packed["seed_token_budget"] == 80
    assert packed["neighbors_included"]
    assert packed["tokens_used"] <= 160
    assert "def neighbor_fn(value: int) -> int:" in packed["packed_markdown"]
    # Truncated seeds keep an AST skeleton, so late symbols are not silently lost.
    assert "def seed_fn" in packed["packed_markdown"]


def test_pack_context_uses_real_skeleton_for_non_python_files(tmp_path: Path):
    from infra.code_intel.context_packer import pack_context

    (tmp_path / "app").mkdir()
    filler = "// filler line\n" * 80
    (tmp_path / "app" / "seed.ts").write_text(
        "import { helper } from './helper';\n" + filler +
        "export class Engine {\n"
        "  run(): number {\n"
        "    return helper(1);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "neighbor.rs").write_text(
        "// filler\n" * 80 +
        "pub struct Service { value: i32 }\n"
        "impl Service {\n"
        "    pub fn serve(&self) -> i32 {\n"
        "        self.value\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    graph = build_ontology(str(tmp_path))
    packed = pack_context(
        graph, "app/seed.ts", root_dir=str(tmp_path),
        token_budget=400, top_k=4, seed_token_budget=200,
    )
    markdown = packed["packed_markdown"]
    assert packed["seed_truncated"] is True
    assert "export class Engine {" in markdown
    assert "run(): number" in markdown
    # Neighbor skeleton must include Rust signatures, not just its first filler lines.
    assert "pub struct Service" in markdown
    assert "pub fn serve(&self) -> i32" in markdown


def test_pr_risk_report_combines_hub_risk_tests_and_cochanges(tmp_path: Path):
    from infra.code_intel.pr_risk import build_pr_risk_report

    (tmp_path / "core").mkdir()
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()

    (tmp_path / "core" / "auth.py").write_text("def verify(tok: str) -> bool:\n    return tok == 'ok'\n")
    for i in range(5):
        (tmp_path / "app" / f"svc_{i}.py").write_text("from core.auth import verify\n")
    (tmp_path / "tests" / "test_auth.py").write_text(
        "from core.auth import verify\n\ndef test_v():\n    assert verify('ok')\n"
    )

    graph = build_ontology(str(tmp_path))
    cochange = {"core/auth.py": {"app/svc_0.py": {"count": 3, "weight": 0.75}}}

    report = build_pr_risk_report(
        graph,
        changed_files=["core/auth.py"],
        cochange_matrix=cochange,
    )

    assert report["risk_level"] == "HIGH"
    assert report["risk_score"] >= 0.65
    assert report["max_direct_importers"] >= 5
    assert "tests/test_auth.py" in [t["test_file"] for t in report["required_tests"]]
    assert [c["file"] for c in report["probable_cochanges"]] == ["app/svc_0.py"]
    assert "app/svc_0.py" in [c["file"] for c in report["suggested_cochanges"]]
    assert "pytest " in report["pytest_command"]


def test_pr_risk_separates_probable_from_suggested_changes(tmp_path: Path):
    from infra.code_intel.pr_risk import build_pr_risk_report

    (tmp_path / "core").mkdir()
    (tmp_path / "app").mkdir()
    (tmp_path / "core" / "auth.py").write_text(
        "def verify(tok: str) -> bool:\n    return tok == 'ok'\n", encoding="utf-8"
    )
    (tmp_path / "core" / "models.py").write_text(
        "def model():\n    return 1\n", encoding="utf-8"
    )
    for i in range(5):
        (tmp_path / "app" / f"svc_{i}.py").write_text(
            "from core.auth import verify\n", encoding="utf-8"
        )
    graph = build_ontology(str(tmp_path))
    cochange = {
        "core/auth.py": {
            "app/svc_0.py": {"count": 3, "weight": 0.75},
            "app/svc_1.py": {"count": 3, "weight": 0.5},
        },
        "core/models.py": {"app/svc_2.py": {"count": 3, "weight": 0.5}},
    }

    single = build_pr_risk_report(
        graph, changed_files=["core/auth.py"], cochange_matrix=cochange
    )
    assert [c["file"] for c in single["probable_cochanges"]] == ["app/svc_0.py"]
    assert [c["file"] for c in single["suggested_cochanges"]] == [
        "app/svc_0.py", "app/svc_1.py"
    ]
    assert single["suggested_cochanges"][0]["confidence"] == "high"
    assert single["suggested_cochanges"][1]["confidence"] == "medium"

    multi = build_pr_risk_report(
        graph, changed_files=["core/auth.py", "core/models.py"],
        cochange_matrix=cochange,
    )
    assert [c["file"] for c in multi["probable_cochanges"]] == ["app/svc_0.py"]
    assert len(multi["suggested_cochanges"]) == 3


def test_pr_risk_risk_level_not_only_static_fan_in(tmp_path: Path):
    from infra.code_intel.pr_risk import build_pr_risk_report

    (tmp_path / "core").mkdir()
    (tmp_path / "app").mkdir()
    (tmp_path / "core" / "auth.py").write_text(
        "def verify(tok: str) -> bool:\n    return tok == 'ok'\n", encoding="utf-8"
    )
    for i in range(5):
        (tmp_path / "app" / f"svc_{i}.py").write_text(
            "from core.auth import verify\n", encoding="utf-8"
        )
    graph = build_ontology(str(tmp_path))
    report = build_pr_risk_report(graph, changed_files=["core/auth.py"])
    assert report["max_direct_importers"] >= 5
    assert report["risk_level"] == "MEDIUM"
    assert "direct_importers=" in " ".join(report["risk_factors"])
