"""CLI lifecycle tests: init/index/mcp install/doctor with git HEAD and mtime staleness."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from scripts import colmena_cli as cli


def test_init_index_doctor_fresh_then_stale_after_mtime_change(tmp_path, capsys):
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    mod = repo / "pkg" / "a.py"
    mod.write_text("def hello():\n    return 1\n", encoding="utf-8")
    (repo / "pkg" / "b.py").write_text("def bye():\n    return 2\n", encoding="utf-8")

    assert cli.main(["init", "--path", str(repo)]) == 0
    config_path = repo / ".colmena" / "config.json"
    assert config_path.is_file()
    assert json.loads(config_path.read_text(encoding="utf-8"))["target_repo"] == str(repo.resolve())

    assert cli.main(["index", "--path", str(repo)]) == 0
    meta_path = repo / ".colmena" / "index_meta.json"
    assert meta_path.is_file()
    assert cli.index_status(repo)["state"] == "fresh"

    capsys.readouterr()
    assert cli.main(["doctor", "--path", str(repo)]) == 0
    doctor_out = capsys.readouterr().out
    assert "Index: FRESH" in doctor_out

    # Simulate an edit with a newer mtime (robust against coarse filesystem timestamps).
    future = time.time() + 5
    os.utime(mod, (future, future))
    status = cli.index_status(repo)
    assert status["state"] == "stale"
    assert any("modified after indexing" in reason for reason in status["reasons"])

    capsys.readouterr()
    assert cli.main(["doctor", "--path", str(repo)]) == 0
    stale_out = capsys.readouterr().out
    assert "Index: STALE" in stale_out

    assert cli.main(["index", "--path", str(repo)]) == 0
    assert cli.index_status(repo)["state"] == "fresh"


def test_index_status_detects_deleted_source_file(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    removable = repo / "b.py"
    removable.write_text("y = 2\n", encoding="utf-8")

    assert cli.main(["init", "--path", str(repo)]) == 0
    assert cli.main(["index", "--path", str(repo)]) == 0
    assert cli.index_status(repo)["state"] == "fresh"

    removable.unlink()
    status = cli.index_status(repo)
    assert status["state"] == "stale"
    assert any("source file set" in reason for reason in status["reasons"])


def test_initialize_and_index_not_shadowed_by_target_core_package(tmp_path):
    target = tmp_path / "repo"
    (target / "core").mkdir(parents=True)
    (target / "core" / "__init__.py").write_text(
        "raise RuntimeError('target core shadowed Colmena core')\n", encoding="utf-8"
    )
    (target / "app.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
    db_path = tmp_path / "core.lbug"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    code = (
        "from scripts.initialize_and_index import main; "
        f"main(db_path=r'{db_path}', root_dir=r'{target}')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(target),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert db_path.is_file()


def test_health_command_checks_core_imports_and_target(tmp_path, capsys):
    assert cli.main(["health", "--path", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "Cypher guard importable" in out
    assert "Target repo" in out

    assert cli.main(["health", "--path", str(tmp_path / "missing")]) == 1


def test_index_falls_back_to_in_memory_without_storage_extra(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("def hello():\n    return 1\n", encoding="utf-8")

    # Simulate a base install where the optional [storage] extra is absent.
    monkeypatch.setitem(sys.modules, "real_ladybug", None)
    assert cli.main(["init", "--path", str(repo)]) == 0
    assert cli.main(["index", "--path", str(repo)]) == 0
    captured = capsys.readouterr()
    assert "in-memory graph" in captured.out + captured.err
    assert cli.index_status(repo)["state"] == "fresh"
    assert (repo / ".colmena" / "index_meta.json").is_file()
    assert (repo / ".colmena" / "graph.snapshot.json.gz").is_file()


def test_run_tests_and_coverage_accept_path_option(tmp_path):
    parser = cli.build_parser()
    assert parser.parse_args(["run-tests", "--path", str(tmp_path)]).path == str(tmp_path)
    assert parser.parse_args(["coverage", "--path", str(tmp_path)]).path == str(tmp_path)
    ctx = parser.parse_args(
        ["coverage-contexts", "--path", str(tmp_path), "--source", "pkg", "--strict-pytest"]
    )
    assert ctx.path == str(tmp_path)
    assert ctx.source == ["pkg"]
    assert ctx.strict_pytest is True


def test_coverage_contexts_cli_uses_workspace_data_dir(tmp_path, monkeypatch, capsys):
    import scripts.generate_coverage_contexts as gen

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".colmena").mkdir()
    seen = {}

    def fake_generate(**kwargs):
        seen.update(kwargs)
        out = Path(kwargs["out_path"])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("{}", encoding="utf-8")
        return {
            "coverage_json": {"path": str(out)},
            "generation": {"source_dirs": ["pkg"]},
        }

    monkeypatch.setattr(gen, "generate_coverage_contexts", fake_generate)
    assert cli.main(["coverage-contexts", "--path", str(repo)]) == 0
    assert seen["repo_dir"] == str(repo.resolve())
    assert seen["out_path"] == str(repo.resolve() / ".colmena" / "coverage_contexts.json")
    assert seen["strict_pytest"] is False
    out = capsys.readouterr().out
    assert "Coverage contexts written" in out


def test_post_commit_default_db_follows_colmena_workspace(tmp_path, monkeypatch):
    from scripts.post_commit_reindex import _default_db_path

    assert _default_db_path(tmp_path) == "data/core.lbug"
    (tmp_path / ".colmena").mkdir()
    assert _default_db_path(tmp_path) == ".colmena/core.lbug"


def test_mcp_install_prints_target_repo_and_full_profile(tmp_path, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    assert cli.main(["mcp", "install", "--path", str(repo), "--full", "--write"]) == 0
    payload = json.loads(capsys.readouterr().out)
    server = payload["mcp"]["servers"]["colmena"]
    assert server["type"] == "local"
    assert server["cwd"] == str(repo.resolve())
    # Stable launch: never the ephemeral uv cache interpreter.
    assert "uv/cache" not in str(server["command"][0]).replace("\\", "/").lower()
    assert server["command"][1:] in (
        [],
        ["-P", "-m", "app.mcp_server_full"],
        ["--from", "colmena-graph-mcp", "colmena-graph-mcp"],
    )
    assert server["environment"]["COLMENA_TARGET_REPO"] == str(repo.resolve())
    assert server["environment"]["COLMENA_MCP_FULL"] == "1"
    written = json.loads((repo / "opencode.json").read_text(encoding="utf-8"))
    assert written["mcp"]["servers"]["colmena"] == server
    assert not (repo / ".colmena" / "mcp.opencode.json").exists()


def test_mcp_install_claude_client_prints_and_writes_config(tmp_path, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    assert cli.main(["mcp", "install", "--path", str(repo), "--client", "claude", "--write"]) == 0
    payload = json.loads(capsys.readouterr().out)
    server = payload["mcpServers"]["colmena"]
    assert server["command"]
    assert "uv/cache" not in str(server["command"]).replace("\\", "/").lower()
    assert server["args"] in (
        [],
        ["-P", "-m", "app.mcp_server_full"],
        ["--from", "colmena-graph-mcp", "colmena-graph-mcp"],
    )
    assert server["env"]["COLMENA_TARGET_REPO"] == str(repo.resolve())
    out = repo / ".mcp.json"
    assert out.is_file()
    assert json.loads(out.read_text(encoding="utf-8"))["mcpServers"]["colmena"] == server


def test_mcp_install_claude_merges_existing_mcp_json(tmp_path, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    existing = {"mcpServers": {"other": {"command": "echo"}}}
    (repo / ".mcp.json").write_text(json.dumps(existing), encoding="utf-8")
    assert cli.main(["mcp", "install", "--path", str(repo), "--client", "claude", "--write"]) == 0
    capsys.readouterr()
    servers = json.loads((repo / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert servers["other"] == {"command": "echo"}
    assert servers["colmena"]["command"]
    assert "uv/cache" not in str(servers["colmena"]["command"]).replace("\\", "/").lower()


def test_mcp_install_opencode_merges_existing_opencode_json(tmp_path, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    existing = {"mcp": {"servers": {"other": {"type": "local", "command": ["echo"]}}}}
    (repo / "opencode.json").write_text(json.dumps(existing), encoding="utf-8")
    assert cli.main(["mcp", "install", "--path", str(repo), "--write"]) == 0
    capsys.readouterr()
    servers = json.loads((repo / "opencode.json").read_text(encoding="utf-8"))["mcp"]["servers"]
    assert servers["other"] == {"type": "local", "command": ["echo"]}
    assert servers["colmena"]["type"] == "local"
    assert "uv/cache" not in str(servers["colmena"]["command"][0]).replace("\\", "/").lower()


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not available")
def test_index_status_detects_git_head_change(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-C", str(repo), *args],
            check=True,
            capture_output=True,
            text=True,
        )

    git("init")
    git("config", "user.email", "smoke@example.invalid")
    git("config", "user.name", "Smoke")
    git("config", "commit.gpgsign", "false")
    (repo / "app.py").write_text("def one():\n    return 1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "first")

    assert cli.main(["init", "--path", str(repo)]) == 0
    assert cli.main(["index", "--path", str(repo)]) == 0
    assert cli.index_status(repo)["state"] == "fresh"

    (repo / "app.py").write_text("def one():\n    return 2\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "second")

    status = cli.index_status(repo)
    assert status["state"] == "stale"
    assert any("git HEAD changed" in reason for reason in status["reasons"])
