"""Tests for coverage fast/safe modes, drift computation and refresh scheduling."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import scripts.generate_coverage_contexts as generator
from infra.code_intel.coverage_drift import (
    compute_coverage_drift,
    maybe_schedule_coverage_refresh,
)
from infra.code_intel.source_hash import source_tree_sha256


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _init_git(repo: Path) -> None:
    if shutil.which("git") is None:
        pytest.skip("git not available")
    _git(repo, "init")
    _git(repo, "config", "user.email", "smoke@example.invalid")
    _git(repo, "config", "user.name", "Smoke")
    _git(repo, "config", "commit.gpgsign", "false")


def test_fast_mode_targets_changed_tests_and_marks_partial(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "app").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "app" / "__init__.py").write_text("", encoding="utf-8")
    calc = repo / "app" / "calc.py"
    calc.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "tests" / "test_calc.py").write_text(
        "from app.calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_other.py").write_text(
        "def test_other():\n    assert True\n", encoding="utf-8"
    )
    _init_git(repo)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    calc.write_text("def add(a, b):\n    return a + b + 0\n", encoding="utf-8")

    out = repo / "data" / "coverage_contexts.json"
    manifest = generator.generate_coverage_contexts(
        repo_dir=str(repo),
        out_path=str(out),
        initialize=False,
        mode="fast",
    )
    assert manifest["generation"]["mode"] == "fast"
    assert manifest["generation"]["partial"] is True
    assert manifest["generation"]["strict_pytest"] is False
    assert manifest["generation"]["selected_tests"] == ["tests/test_calc.py"]
    assert "tests/test_other.py" not in manifest["generation"]["command"]
    assert manifest["generation"]["pytest_exit_code"] == 0
    assert out.is_file()


def test_safe_mode_failure_preserves_existing_output(tmp_path: Path, monkeypatch):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "a.py").write_text("x = 1\n", encoding="utf-8")
    out = tmp_path / "data" / "coverage_contexts.json"
    manifest_path = out.with_suffix(".manifest.json")
    out.parent.mkdir()
    out.write_text("OLD_COVERAGE", encoding="utf-8")
    manifest_path.write_text("OLD_MANIFEST", encoding="utf-8")

    def failing_run(command: list[str], *, cwd: Path, env: dict[str, str]) -> None:
        if "pytest" in command:
            raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(generator, "_run", failing_run)
    with pytest.raises(subprocess.CalledProcessError):
        generator.generate_coverage_contexts(
            repo_dir=str(tmp_path),
            out_path=str(out),
            initialize=False,
            mode="safe",
        )
    assert out.read_text(encoding="utf-8") == "OLD_COVERAGE"
    assert manifest_path.read_text(encoding="utf-8") == "OLD_MANIFEST"


def _write_manifest(repo: Path, head: str) -> Path:
    import hashlib

    data = repo / "data"
    data.mkdir(exist_ok=True)
    cov = data / "coverage_contexts.json"
    cov.write_text("{}", encoding="utf-8")
    manifest = {
        "git": {"head": head},
        "source_tree_sha256": source_tree_sha256(repo),
        "coverage_json": {
            "bytes": cov.stat().st_size,
            "sha256": hashlib.sha256(cov.read_bytes()).hexdigest(),
        },
    }
    cov.with_suffix(".manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    return cov


def test_coverage_drift_flags_corrupt_manifest_and_artifact(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git(repo)
    (repo / ".gitignore").write_text("data/\n", encoding="utf-8")
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    head = subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True
    ).strip()
    cov = _write_manifest(repo, head)
    manifest_path = cov.with_suffix(".manifest.json")

    # Same-size tampering (checksum mismatch) must require refresh.
    cov.write_text("[]", encoding="utf-8")
    tampered = compute_coverage_drift(repo, cov_path=cov)
    assert tampered["status"] == "stale"
    assert tampered["needs_refresh"] is True
    assert any("checksum" in reason for reason in tampered["reasons"])

    # Size mismatch too.
    cov.write_text("{\"tampered\": true}", encoding="utf-8")
    resized = compute_coverage_drift(repo, cov_path=cov)
    assert resized["status"] == "stale"
    assert resized["needs_refresh"] is True
    assert any("size" in reason for reason in resized["reasons"])

    # Invalid/unreadable manifest and option-like stored HEAD fail closed.
    manifest_path.write_text("{not json", encoding="utf-8")
    broken = compute_coverage_drift(repo, cov_path=cov)
    assert broken["status"] == "unknown"
    assert broken["needs_refresh"] is True

    manifest_path.write_text(
        json.dumps({"git": {"head": "--output=x"}, "coverage_json": {}}),
        encoding="utf-8",
    )
    bad_head = compute_coverage_drift(repo, cov_path=cov)
    assert bad_head["status"] == "unknown"
    assert bad_head["needs_refresh"] is True
    assert any("invalid git HEAD" in reason for reason in bad_head["reasons"])

    manifest_path.write_text(json.dumps({"git": {}}), encoding="utf-8")
    missing_head = compute_coverage_drift(repo, cov_path=cov)
    assert missing_head["status"] == "unknown"
    assert missing_head["needs_refresh"] is True
    assert any("no git HEAD" in reason for reason in missing_head["reasons"])


def test_coverage_drift_combined_thresholds_and_modified_state(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git(repo)
    (repo / ".gitignore").write_text("data/\n", encoding="utf-8")
    (repo / "app.py").write_text("def one():\n    return 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    head = subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True
    ).strip()
    cov = _write_manifest(repo, head)

    fresh = compute_coverage_drift(repo, cov_path=cov)
    assert fresh["status"] == "fresh"
    assert fresh["exceeded"] is False
    assert fresh["needs_refresh"] is False

    (repo / "app.py").write_text("def one():\n    return 2\n", encoding="utf-8")
    modified = compute_coverage_drift(repo, cov_path=cov)
    assert modified["status"] == "modified"
    assert modified["source_tree_changed"] is True
    assert modified["exceeded"] is False
    assert modified["needs_refresh"] is True

    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "change 1")
    (repo / "app.py").write_text("def one():\n    return 3\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "change 2")

    by_commits = compute_coverage_drift(
        repo, cov_path=cov, min_commits=2, min_changed_files=99, min_changed_hunks=999
    )
    assert by_commits["commits_since"] == 2
    assert by_commits["exceeded"] is True
    assert by_commits["status"] == "drift"

    by_files = compute_coverage_drift(
        repo, cov_path=cov, min_commits=99, min_changed_files=1, min_changed_hunks=999
    )
    assert by_files["changed_files"] == 1
    assert by_files["exceeded"] is True

    by_hunks = compute_coverage_drift(
        repo, cov_path=cov, min_commits=99, min_changed_files=99, min_changed_hunks=1
    )
    assert by_hunks["changed_hunks"] >= 1
    assert by_hunks["exceeded"] is True

    missing = compute_coverage_drift(tmp_path, cov_path=tmp_path / "nope.json")
    assert missing["status"] == "missing"
    assert missing["needs_refresh"] is True


def test_schedule_refresh_respects_drift_and_lock(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    lock = repo / "data" / "coverage.refresh.lock"
    calls: list[list[str]] = []

    def fake_popen(command: list[str], **kwargs):
        calls.append(command)
        return SimpleNamespace(pid=4242)

    monkeypatch.setattr("infra.code_intel.coverage_drift.subprocess.Popen", fake_popen)
    # Missing coverage sets needs_refresh=True and schedules without force.
    missing = maybe_schedule_coverage_refresh(repo, mode="fast")
    assert missing["triggered"] is True
    assert missing["pid"] == 4242
    assert lock.is_file()
    lock.unlink()

    # Pre-existing fresh lock blocks a new scheduled refresh.
    lock.write_text(
        json.dumps({"pid": 999999, "started_epoch": time.time()}), encoding="utf-8"
    )
    calls.clear()
    blocked = maybe_schedule_coverage_refresh(repo, mode="fast", force=True)
    assert blocked["triggered"] is False
    assert blocked["reason"] == "refresh_already_running"
    assert calls == []

    lock.unlink()
    scheduled = maybe_schedule_coverage_refresh(repo, mode="fast", force=True)
    assert scheduled["triggered"] is True
    assert scheduled["pid"] == 4242
    assert "--mode" in calls[0] and "fast" in calls[0]
    assert lock.is_file()


def test_mcp_coverage_status_marks_fast_mode_partial(tmp_path: Path, monkeypatch):
    import app.mcp_server_full as srv

    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(srv, "_git_head", lambda _root: "aaaaaaaa")
    cov_dir = tmp_path / ".colmena"
    cov_dir.mkdir()
    cov = cov_dir / "coverage_contexts.json"
    cov.write_text('{"files": {}}', encoding="utf-8")
    cov.with_suffix(".manifest.json").write_text(
        json.dumps({
            "coverage_json": {"bytes": cov.stat().st_size},
            "git": {"head": "aaaaaaaa"},
            "source_tree_sha256": source_tree_sha256(tmp_path),
            "generation": {
                "mode": "fast",
                "partial": True,
                "pytest_exit_code": 0,
                "selected_tests": ["tests/test_x.py"],
            },
        }),
        encoding="utf-8",
    )
    info = srv._coverage_status(str(cov))
    assert info["state"] == "partial"
    assert info["partial"] is True
    assert info["mode"] == "fast"
    assert "fast-mode" in info["reason"]


def test_cli_coverage_mode_and_drift_parser():
    from scripts import colmena_cli as cli

    parser = cli.build_parser()
    assert parser.parse_args(["coverage-contexts", "--mode", "fast"]).mode == "fast"
    assert parser.parse_args(["coverage-contexts"]).mode == "safe"
    refresh = parser.parse_args(["coverage-refresh", "--background", "--mode", "safe"])
    assert refresh.background is True and refresh.mode == "safe"
    assert parser.parse_args(["coverage-drift", "--json"]).json is True
