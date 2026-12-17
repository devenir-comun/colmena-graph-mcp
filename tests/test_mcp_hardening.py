"""MCP filesystem tool hardening: containment, relative target paths, and full profile tools."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import app.mcp_server_full as srv


@pytest.fixture
def target_repo(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "app").mkdir(parents=True)
    (repo / "app" / "hello.py").write_text(
        "def hello(name):\n    return f'hi {name}'\n", encoding="utf-8"
    )
    (repo / "README.md").write_text("demo\n", encoding="utf-8")
    outside = tmp_path / "secret.py"
    outside.write_text("def secret():\n    return 'leak'\n", encoding="utf-8")
    # Deliberately run with cwd outside the target repo, like COLMENA_TARGET_REPO usage.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(repo))
    monkeypatch.setattr(srv, "_ONTOLOGY_CACHE", None)
    monkeypatch.setattr(srv, "_ONTOLOGY_TS", 0.0)
    monkeypatch.setattr(srv, "_ONTOLOGY_FINGERPRINT", None)
    monkeypatch.setattr(srv, "_ONTOLOGY_FP_TS", 0.0)
    return repo


@pytest.mark.asyncio
async def test_read_file_resolves_relative_to_target_and_blocks_escape(target_repo):
    ok = json.loads(await srv.read_file("app/hello.py"))
    assert "def hello" in ok["content"]

    blocked = json.loads(await srv.read_file("../secret.py"))
    assert "error" in blocked
    absolute_blocked = json.loads(await srv.read_file(str(target_repo.parent / "secret.py")))
    assert "error" in absolute_blocked


@pytest.mark.asyncio
async def test_pr_risk_report_empty_changed_files_is_unknown(target_repo):
    risk = json.loads(await srv.pr_risk_report([]))
    assert risk["risk_level"] == "UNKNOWN"
    assert risk["risk_status"] == "incomplete"
    assert any("no changed files" in reason for reason in risk["risk_reasons"])


def test_symlinked_db_artifact_outside_root_is_rejected(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    outside = tmp_path / "outside.lbug"
    outside.write_bytes(b"placeholder")
    link = repo / "data" / "core.lbug"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation unavailable")
    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(repo))
    monkeypatch.setattr(srv, "_LADYBUG", None)
    monkeypatch.setattr(srv, "_LADYBUG_PATH", None)
    assert srv._get_ladybug(str(link)) is None
    assert srv._get_ladybug() is None


def test_db_artifact_paths_must_stay_inside_root(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    outside_db = tmp_path / "outside.duckdb"
    outside_db.write_bytes(b"not a db")
    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(repo))
    assert srv._get_duckdb(str(outside_db)) is None
    assert srv._get_duckdb("../outside.duckdb") is None
    monkeypatch.setattr(srv, "_LADYBUG", None)
    monkeypatch.setattr(srv, "_LADYBUG_PATH", None)
    monkeypatch.setattr(srv, "_LADYBUG_ERROR", None)
    assert srv._get_ladybug(str(tmp_path / "outside.lbug")) is None


@pytest.mark.asyncio
async def test_use_git_diff_sees_staged_changes(tmp_path: Path, monkeypatch):
    import shutil
    import subprocess

    if shutil.which("git") is None:
        pytest.skip("git not available")
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-C", str(repo), *args], check=True, capture_output=True
        )

    git("init")
    git("config", "user.email", "smoke@example.invalid")
    git("config", "user.name", "Smoke")
    git("config", "commit.gpgsign", "false")
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    git("add", "a.py")
    git("commit", "-m", "base")
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    git("add", "a.py")  # staged-only change
    captured = {}

    def fake_select(graph, changed_files, **kwargs):
        captured["changed_lines"] = kwargs.get("changed_lines")
        return {
            "selected_tests": [], "selected_count": 0, "total_test_files": 0,
            "reduction_pct": 0.0, "fallback_full_suite": True,
            "pytest_command": "pytest tests/",
        }

    from infra.code_intel.ontology_builder import OntologyGraph

    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(repo))
    monkeypatch.setattr(srv, "_get_ontology", lambda force=False: OntologyGraph())
    monkeypatch.setattr(
        "infra.code_intel.test_selector.select_tests_for_changes", fake_select
    )
    await srv.select_tests(["a.py"], use_git_diff=True)
    assert captured["changed_lines"] == {"a.py": {1}}


@pytest.mark.asyncio
async def test_pack_context_tool_returns_error_for_outside_seed(target_repo):
    raw = await srv.pack_context("../secret.py", token_budget=500)
    data = json.loads(raw)
    assert "inside the project root" in data.get("error", "")


@pytest.mark.asyncio
async def test_pack_context_rejects_unindexed_or_missing_seed_with_repo_root(target_repo):
    data = json.loads(await srv.pack_context("app/missing.py", token_budget=500))
    assert data["code"] == "seed_not_indexed"
    assert data["repo_root"] == str(target_repo)
    assert "app/missing.py" in data["error"]


@pytest.mark.asyncio
async def test_select_tests_reports_root_coverage_index_and_missing_files(target_repo):
    (target_repo / "tests").mkdir()
    (target_repo / "tests" / "test_hello.py").write_text(
        "from app.hello import hello\n\ndef test_hello():\n    assert hello('x') == 'hi x'\n",
        encoding="utf-8",
    )
    selected = json.loads(await srv.select_tests(["app/hello.py"]))
    assert selected["repo_root"] == str(target_repo)
    assert selected["index_complete"] is True
    assert selected["coverage"]["state"] == "missing"
    assert selected["selected_tests"][0]["test_file"] == "tests/test_hello.py"

    # Simulate a stale cached graph that still lists a deleted test file.
    graph = srv._get_ontology()
    (target_repo / "tests" / "test_hello.py").unlink()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(srv, "_get_ontology", lambda force=False: graph)
        selected_stale = json.loads(await srv.select_tests(["app/hello.py"]))
    assert selected_stale["selected_tests"] == []
    assert selected_stale["missing_test_files"] == ["tests/test_hello.py"]

    unindexed = json.loads(await srv.select_tests(["app/missing.py"]))
    assert unindexed["unindexed_changed_files"] == ["app/missing.py"]
    assert unindexed["index_complete"] is False


@pytest.mark.asyncio
async def test_pr_risk_report_fails_closed_for_unindexed_files(target_repo):
    risk = json.loads(await srv.pr_risk_report(["app/missing.py"]))
    assert risk["risk_level"] == "UNKNOWN"
    assert risk["risk_status"] == "incomplete"
    assert risk["missing_files"] == ["app/missing.py"]
    assert risk["repo_root"] == str(target_repo)
    assert risk["coverage"]["state"] == "missing"
    assert risk["risk_reasons"]


@pytest.mark.asyncio
async def test_stats_and_health_expose_repo_root_and_ladybug_error(target_repo, monkeypatch):
    stats = json.loads(await srv.get_code_stats())
    assert stats["repo_root"] == str(target_repo)
    assert stats["total_files"] >= 1

    monkeypatch.setattr(srv, "_get_ladybug", lambda: None)
    monkeypatch.setattr(srv, "_LADYBUG_ERROR", "boom")
    health = json.loads(await srv.get_system_health())
    assert health["repo_root"] == str(target_repo)
    assert health["ladybug_nodes"] == "unavailable"
    assert health["ladybug_error"] == "boom"
    assert health["server_pid"] > 0
    assert health["server_started_at"]


@pytest.mark.asyncio
async def test_health_reports_ontology_build_exception(target_repo, monkeypatch):
    import infra.code_intel as code_intel
    import time as _time

    def boom(_root):
        raise RuntimeError("ontology boom")

    monkeypatch.setattr(code_intel, "build_ontology", boom)
    monkeypatch.setattr(srv, "_ONTOLOGY_CACHE", None)
    monkeypatch.setattr(srv, "_ONTOLOGY_TS", 0.0)
    monkeypatch.setattr(srv, "_ONTOLOGY_FP_TS", _time.time())
    monkeypatch.setattr(srv, "_get_ladybug", lambda: None)
    health = json.loads(await srv.get_system_health())
    assert health["ontology"] == "not built"
    assert "RuntimeError: ontology boom" in health["ontology_error"]


def test_find_all_py_files_skips_venv_variants_and_caches(tmp_path):
    from infra.code_intel.ast_parser import find_all_py_files

    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("x = 1\n", encoding="utf-8")
    for dirname in (".venv-py312", "venv-3.13", "site-packages", "node_modules"):
        pkg = tmp_path / dirname / "pkg"
        pkg.mkdir(parents=True)
        (pkg / "hidden.py").write_text("y = 2\n", encoding="utf-8")
    found = find_all_py_files(str(tmp_path))
    rels = [Path(f).relative_to(tmp_path).as_posix() for f in found]
    assert rels == ["app/main.py"]


@pytest.mark.asyncio
async def test_full_profile_git_tools_degrade_on_non_git_repo(target_repo):
    hidden = json.loads(await srv.find_hidden_coupling())
    assert hidden["hidden_coupling_count"] == 0

    blind = json.loads(await srv.find_coverage_blindspots())
    assert "blindspot_count" in blind

    selected = json.loads(await srv.select_tests(["app/hello.py"], use_git_diff=True))
    assert "selected_tests" in selected

    risk = json.loads(await srv.pr_risk_report(["app/hello.py"], use_git_diff=True))
    assert "risk_level" in risk

    packed = json.loads(await srv.pack_context("app/hello.py", token_budget=500))
    assert packed["seed_file"] == "app/hello.py"


def test_ontology_cache_invalidates_after_source_change(target_repo, monkeypatch):
    mod = target_repo / "app" / "hello.py"
    mod.write_text("def first_name():\n    return 1\n", encoding="utf-8")
    monkeypatch.setattr(srv, "_ONTOLOGY_FP_TS", 0.0)
    graph1 = srv._get_ontology()
    assert graph1 is not None
    assert "first_name" in {n.get("name") for n in graph1.nodes.values()}

    mod.write_text("def second_name():\n    return 2\n", encoding="utf-8")
    monkeypatch.setattr(srv, "_ONTOLOGY_FP_TS", 0.0)
    graph2 = srv._get_ontology()
    assert graph2 is not None
    names = {n.get("name") for n in graph2.nodes.values()}
    assert "second_name" in names
    assert "first_name" not in names


def test_coverage_status_tracks_missing_fresh_stale_and_size_mismatch(
    target_repo, monkeypatch
):
    missing = srv._coverage_status(str(target_repo / ".colmena" / "coverage_contexts.json"))
    assert missing["state"] == "missing"
    assert missing["used"] is False

    cov_dir = target_repo / ".colmena"
    cov_dir.mkdir()
    cov_path = cov_dir / "coverage_contexts.json"
    cov_path.write_text('{"files": {}}', encoding="utf-8")
    manifest_path = cov_dir / "coverage_contexts.manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "coverage_json": {"bytes": cov_path.stat().st_size},
                "git": {"head": "aaaaaaaa"},
                "source_tree_sha256": srv._source_tree_sha256(str(target_repo)),
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(srv, "_git_head", lambda _root: "aaaaaaaa")
    fresh = srv._coverage_status(str(cov_path))
    assert fresh["used"] is True
    assert fresh["state"] == "fresh"
    assert fresh["partial"] is False

    # Partial pytest run is surfaced as "partial" while preserving exit code.
    manifest_path.write_text(
        json.dumps(
            {
                "coverage_json": {"bytes": cov_path.stat().st_size},
                "git": {"head": "aaaaaaaa"},
                "source_tree_sha256": srv._source_tree_sha256(str(target_repo)),
                "generation": {"pytest_exit_code": 1},
            }
        ),
        encoding="utf-8",
    )
    partial = srv._coverage_status(str(cov_path))
    assert partial["state"] == "partial"
    assert partial["partial"] is True
    assert partial["pytest_exit_code"] == 1
    assert "exited with 1" in partial["reason"]
    manifest_path.write_text(
        json.dumps(
            {
                "coverage_json": {"bytes": cov_path.stat().st_size},
                "git": {"head": "aaaaaaaa"},
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(srv, "_git_head", lambda _root: "bbbbbbbb")
    stale_head = srv._coverage_status(str(cov_path))
    assert stale_head["state"] == "stale"
    assert "git HEAD changed" in stale_head["reason"]

    monkeypatch.setattr(srv, "_git_head", lambda _root: "aaaaaaaa")
    cov_path.write_text('{"files": {"x": {}}}', encoding="utf-8")
    stale_size = srv._coverage_status(str(cov_path))
    assert stale_size["state"] == "stale"
    assert "size changed" in stale_size["reason"]

    # Source edit without a commit must also mark coverage stale.
    manifest_path.write_text(
        json.dumps(
            {
                "coverage_json": {"bytes": cov_path.stat().st_size},
                "git": {"head": "aaaaaaaa"},
                "source_tree_sha256": srv._source_tree_sha256(str(target_repo)),
            }
        ),
        encoding="utf-8",
    )
    assert srv._coverage_status(str(cov_path))["state"] == "fresh"
    (target_repo / "app" / "hello.py").write_text("def new_name():\n    return 2\n", encoding="utf-8")
    stale_tree = srv._coverage_status(str(cov_path))
    assert stale_tree["state"] == "stale"
    assert "source tree changed" in stale_tree["reason"]


def test_cochange_miner_degrades_on_non_git_directory(tmp_path):
    from infra.code_intel.cochange import mine_git_cochanges

    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    assert mine_git_cochanges(repo_dir=str(tmp_path)) == {}


def test_mcp_cochange_cache_keyed_by_head_and_fingerprint(target_repo, monkeypatch):
    calls: list[dict] = []

    def fake_mine(**kwargs):
        calls.append(kwargs)
        return {"x.py": {"y.py": {"count": 2, "weight": 0.5}}}

    monkeypatch.setattr("infra.code_intel.cochange.mine_git_cochanges", fake_mine)
    monkeypatch.setattr(srv, "_git_head", lambda _root: "a" * 40)
    monkeypatch.setattr(srv, "_source_fingerprint", lambda: "fp1")
    monkeypatch.setattr(srv, "_COCHANGE_CACHE", {})
    first = srv._get_cochange_matrix(max_commits=120, min_count=2)
    second = srv._get_cochange_matrix(max_commits=120, min_count=2)
    assert first == second
    assert len(calls) == 1

    monkeypatch.setattr(srv, "_git_head", lambda _root: "b" * 40)
    srv._get_cochange_matrix(max_commits=120, min_count=2)
    assert len(calls) == 2

    monkeypatch.setattr(srv, "_source_fingerprint", lambda: "fp2")
    srv._get_cochange_matrix(max_commits=120, min_count=2)
    assert len(calls) == 3
