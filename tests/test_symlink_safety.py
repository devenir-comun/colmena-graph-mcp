"""Symlink containment tests for indexing and context packing."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from infra.code_intel.ast_parser import find_all_py_files
from infra.code_intel.context_packer import pack_context
from infra.code_intel.ontology_builder import OntologyGraph, build_ontology


def _symlink_or_skip(target: Path, link: Path) -> None:
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation is not available on this platform")


def test_python_indexer_skips_symlinked_files(tmp_path: Path):
    outside = tmp_path / "outside.py"
    outside.write_text("SECRET = 'do not index'\n", encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "ok.py").write_text("x = 1\n", encoding="utf-8")
    _symlink_or_skip(outside, repo / "leak.py")

    files = find_all_py_files(str(repo))
    assert [Path(p).name for p in files] == ["ok.py"]
    graph = build_ontology(str(repo))
    names = {str(node.get("name", "")) for node in graph.nodes.values() if node.get("type") == "file"}
    assert "leak.py" not in names


def test_pack_context_skips_symlinked_neighbor_outside_root(tmp_path: Path):
    outside = tmp_path / "outside.py"
    outside.write_text("SECRET = 'do not pack'\n", encoding="utf-8")
    repo = tmp_path / "repo"
    (repo / "app").mkdir(parents=True)
    (repo / "app" / "seed.py").write_text("def seed():\n    return 1\n", encoding="utf-8")
    _symlink_or_skip(outside, repo / "app" / "leak.py")

    graph = OntologyGraph()
    graph.nodes["file:app/seed.py"] = {"type": "file", "name": "app/seed.py", "module": "app"}
    graph.nodes["file:app/leak.py"] = {"type": "file", "name": "app/leak.py", "module": "app"}
    graph.edges.append(
        {"from": "file:app/leak.py", "to": "file:app/seed.py", "type": "imports_file"}
    )
    packed = pack_context(graph, "app/seed.py", root_dir=str(repo), token_budget=1000)
    assert "SECRET" not in packed["packed_markdown"]
    assert packed["neighbors_skipped"] >= 1
