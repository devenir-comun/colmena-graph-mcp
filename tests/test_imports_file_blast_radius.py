"""TDD tests for file-level IMPORTS_FILE edges and file-level Blast Radius."""

from __future__ import annotations

from pathlib import Path

from infra.code_intel.ontology_builder import build_ontology


def test_ontology_builder_emits_imports_file_edges_for_exact_modules_and_packages(tmp_path: Path):
    (tmp_path / "config").mkdir()
    (tmp_path / "core").mkdir()
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()

    (tmp_path / "config" / "settings.py").write_text("def load_settings():\n    return {}\n")
    (tmp_path / "core" / "__init__.py").write_text("from core.models import Item\n")
    (tmp_path / "core" / "models.py").write_text("class Item:\n    pass\n")
    (tmp_path / "app" / "api.py").write_text(
        "from config.settings import load_settings\n"
        "import core\n\n"
        "def handler():\n    return load_settings()\n"
    )
    (tmp_path / "tests" / "test_api.py").write_text(
        "from app.api import handler\n\ndef test_handler():\n    assert handler() == {}\n"
    )

    graph = build_ontology(str(tmp_path))

    file_by_id = {nid: n["name"] for nid, n in graph.nodes.items() if n.get("type") == "file"}
    imports_file = {
        (file_by_id[e["from"]], file_by_id[e["to"]])
        for e in graph.edges
        if e["type"] == "imports_file" and e["from"] in file_by_id and e["to"] in file_by_id
    }

    assert ("app/api.py", "config/settings.py") in imports_file
    assert ("app/api.py", "core/__init__.py") in imports_file
    assert ("core/__init__.py", "core/models.py") in imports_file
    assert ("tests/test_api.py", "app/api.py") in imports_file


def test_analyze_file_impact_traces_direct_and_transitive_importers(tmp_path: Path):
    from infra.code_intel.impact_analyzer import analyze_file_impact

    (tmp_path / "config").mkdir()
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()

    (tmp_path / "config" / "settings.py").write_text("VALUE = 1\n")
    (tmp_path / "app" / "api.py").write_text("from config.settings import VALUE\n\ndef get_val():\n    return VALUE\n")
    (tmp_path / "tests" / "test_api.py").write_text("from app.api import get_val\n")

    graph = build_ontology(str(tmp_path))
    impact = analyze_file_impact(graph, "config/settings.py", max_depth=2)

    assert "app/api.py" in impact["l1_direct_files"]
    assert "tests/test_api.py" in impact["l2_transitive_files"]
    assert "config/settings.py" not in impact["all_impacted_files"]
