"""TDD tests for src/ layout import resolution and test-convention stem flooding fix."""

from __future__ import annotations

from pathlib import Path

from infra.code_intel.impact_analyzer import analyze_file_impact, rank_file_impact
from infra.code_intel.ontology_builder import OntologyGraph, build_ontology


def test_build_ontology_resolves_src_layout_imports(tmp_path: Path):
    # Mimic src-layout (like ColmenaConsolidada: colmena/src/colmena/... and standard src/pkg/...)
    pkg = tmp_path / "colmena" / "src" / "colmena"
    (pkg / "config").mkdir(parents=True)
    (pkg / "routers").mkdir(parents=True)
    (tmp_path / "tests").mkdir()

    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "config" / "__init__.py").write_text("from .di import get_svc\n", encoding="utf-8")
    (pkg / "config" / "di.py").write_text("def get_svc():\n    return 1\n", encoding="utf-8")
    (pkg / "routers" / "memory.py").write_text(
        "from colmena.config.di import get_svc\n\ndef endpoint():\n    return get_svc()\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "test_mem_ep.py").write_text(
        "from colmena.routers.memory import endpoint\n\ndef test_ep():\n    assert endpoint() == 1\n",
        encoding="utf-8",
    )

    graph = build_ontology(str(tmp_path))
    imp = analyze_file_impact(graph, "colmena/src/colmena/config/di.py", max_depth=1)
    assert "colmena/src/colmena/routers/memory.py" in imp["l1_direct_files"]

    imp_router = analyze_file_impact(graph, "colmena/src/colmena/routers/memory.py", max_depth=1)
    assert "tests/test_mem_ep.py" in imp_router["l1_direct_files"]


def test_rank_file_impact_caps_generic_stem_test_convention_flooding():
    g = OntologyGraph()
    g.nodes["file:app/memory.py"] = {"type": "file", "name": "app/memory.py", "module": "app"}
    g.nodes["file:app/di.py"] = {"type": "file", "name": "app/di.py", "module": "app"}
    g.edges.append({"from": "file:app/di.py", "to": "file:app/memory.py", "type": "imports_file"})

    # 8 test files + __init__.py matching "memory" in path/stem
    g.nodes["file:tests/memory/__init__.py"] = {"type": "file", "name": "tests/memory/__init__.py", "module": "tests"}
    for i in range(8):
        tf = f"tests/memory/test_memory_{i}.py"
        g.nodes[f"file:{tf}"] = {"type": "file", "name": tf, "module": "tests"}

    ranked = rank_file_impact(g, "app/memory.py", top_k=8)
    files = [r["file"] for r in ranked]
    # Code dependency app/di.py MUST NOT be pushed out by test_convention flooding
    assert "app/di.py" in files
    assert "tests/memory/__init__.py" not in files
    conv_only = [r for r in ranked if r["signals"] == ["test_convention"]]
    assert len(conv_only) <= 2
