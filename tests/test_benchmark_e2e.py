"""Tests for lightweight benchmark script helpers and zero-leakage co-change."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from infra.code_intel.cochange import mine_git_cochanges
from infra.code_intel.ontology_builder import OntologyGraph, build_ontology
from scripts import benchmark_e2e as bench


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(repo), *args], text=True, encoding="utf-8"
    ).strip()


@pytest.mark.skipif(shutil.which("git") is None, reason="git not available")
def test_mine_git_cochanges_until_commit_has_no_future_leakage(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "smoke@example.invalid")
    _git(repo, "config", "user.name", "Smoke")
    _git(repo, "config", "commit.gpgsign", "false")
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "b.py").write_text("y = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "first")
    first = _git(repo, "rev-parse", "HEAD")

    (repo / "c.py").write_text("z = 1\n", encoding="utf-8")
    (repo / "d.py").write_text("w = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "second")
    second = _git(repo, "rev-parse", "HEAD")

    (repo / "e.py").write_text("q = 1\n", encoding="utf-8")
    (repo / "f.py").write_text("r = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "third")

    all_pairs = mine_git_cochanges(max_commits=10, min_count=1, repo_dir=str(repo))
    assert "b.py" in all_pairs.get("a.py", {})
    assert "d.py" in all_pairs.get("c.py", {})
    assert "f.py" in all_pairs.get("e.py", {})

    until_first = mine_git_cochanges(
        max_commits=10, min_count=1, repo_dir=str(repo), until_commit=first
    )
    assert "b.py" in until_first.get("a.py", {})
    assert "c.py" not in until_first

    until_second = mine_git_cochanges(
        max_commits=10, min_count=1, repo_dir=str(repo), until_commit=second
    )
    assert "d.py" in until_second.get("c.py", {})
    assert "e.py" not in until_second


def test_pagerank_rank_prefers_connected_files():
    graph = OntologyGraph()
    for name in ("a.py", "b.py", "c.py", "d.py"):
        graph.nodes[f"file:{name}"] = {"type": "file", "name": name}
    graph.edges.append({"from": "file:a.py", "to": "file:b.py", "type": "imports_file"})
    graph.edges.append({"from": "file:b.py", "to": "file:c.py", "type": "imports_file"})
    ranked = bench._pagerank_rank(graph, "a.py", top_k=3)
    assert ranked and ranked[0] == "b.py"
    assert "d.py" not in ranked


def test_grep_rank_finds_symbol_references(tmp_path: Path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "seed.py").write_text(
        "def unique_helper_name():\n    return 1\n", encoding="utf-8"
    )
    (tmp_path / "src" / "other.py").write_text(
        "def use():\n    return unique_helper_name()\n", encoding="utf-8"
    )
    (tmp_path / "src" / "unrelated.py").write_text("x = 1\n", encoding="utf-8")
    graph = build_ontology(str(tmp_path))
    monkeypatch.setattr(bench.shutil, "which", lambda _cmd: None)
    ranked = bench._grep_rank(tmp_path, graph, "src/seed.py", top_k=3)
    assert ranked[0] == "src/other.py"
