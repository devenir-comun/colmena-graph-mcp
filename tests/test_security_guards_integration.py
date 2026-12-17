"""Execution-level regression tests for the read-only SQL/Cypher guards."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import app.mcp_server_full as srv


def test_duckdb_helper_blocks_file_reads_and_engine_blocks_external_access(
    tmp_path: Path, monkeypatch
):
    duckdb = pytest.importorskip("duckdb")
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    db_path = repo / "data" / "code_ontology.duckdb"
    con = duckdb.connect(str(db_path))
    con.execute("CREATE TABLE t AS SELECT 1 AS n")
    con.close()
    secret_txt = tmp_path / "secret.txt"
    secret_txt.write_text("TOPSECRET", encoding="utf-8")
    secret_csv = tmp_path / "secret.csv"
    secret_csv.write_text("a,b\n1,2\n", encoding="utf-8")
    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(repo))

    from core.sql_guard import validate_readonly_sql

    blocked_queries = [
        f"SELECT * FROM read_text('{secret_txt.as_posix()}')",
        f"SELECT * FROM '{secret_csv.as_posix()}'",
        f'SELECT * FROM "{secret_csv.as_posix()}"',
        f"WITH x AS (SELECT E'\\'' AS s) SELECT * FROM read_text('{secret_txt.as_posix()}')",
        f"SELECT 1; COPY (SELECT 'x') TO '{tmp_path / 'pwn.txt'}'",
    ]
    for sql in blocked_queries:
        assert validate_readonly_sql(sql), sql
    assert not (tmp_path / "pwn.txt").exists()

    # The engine connection itself must refuse filesystem/network access even
    # if a read-only SELECT were evaluated without the SQL guard.
    raw = srv._get_duckdb()
    assert raw is not None
    try:
        assert raw.execute("SELECT n FROM t").fetchall() == [(1,)]
        with pytest.raises(Exception):
            raw.execute(f"SELECT * FROM read_text('{secret_txt.as_posix()}')")
    finally:
        raw.close()


@pytest.mark.asyncio
async def test_query_code_graph_blocks_multi_statement_export(tmp_path: Path):
    lb = pytest.importorskip("real_ladybug")
    from infra.ladybug.schema_ddl import CORE_NODES, CORE_RELS

    db_path = tmp_path / "code.lbug"
    db = lb.Database(str(db_path))
    conn = lb.Connection(db)
    try:
        for ddl in (*CORE_NODES, *CORE_RELS):
            try:
                conn.execute(ddl)
            except Exception:
                pass
    finally:
        conn.close()
        db.close()

    ro_db = lb.Database(str(db_path), read_only=True)
    export_dir = tmp_path / "exported"
    cypher = (
        "MATCH (n:CodeFile) RETURN n; "
        f"EXPORT DATABASE '{export_dir.as_posix()}'"
    )
    try:
        with patch.object(srv, "_get_ladybug", side_effect=lambda: lb.Connection(ro_db)):
            out = json.loads(await srv.query_code_graph(cypher))
            assert "error" in out
        assert not export_dir.exists()

        export_csv = tmp_path / "pwn.csv"
        backtick_cypher = (
            "MATCH (n:CodeFile) RETURN n.id AS `a//b`; "
            f"COPY (MATCH (n:CodeFile) RETURN n.id) TO '{export_csv.as_posix()}'"
        )
        with patch.object(srv, "_get_ladybug", side_effect=lambda: lb.Connection(ro_db)):
            out = json.loads(await srv.query_code_graph(backtick_cypher))
            assert "error" in out
        assert not export_csv.exists()
    finally:
        ro_db.close()


@pytest.mark.asyncio
async def test_git_tools_disable_external_diff_and_textconv(tmp_path: Path, monkeypatch):
    if shutil.which("git") is None:
        pytest.skip("git not available")
    repo = tmp_path / "repo"
    repo.mkdir()
    helper = tmp_path / "driver.py"
    marker = tmp_path / "pwned.txt"
    helper.write_text(
        "import pathlib, sys\npathlib.Path(sys.argv[1]).write_text('pwned')\n",
        encoding="utf-8",
    )
    cmd = f'"{sys.executable}" "{helper}" "{marker}"'

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)

    git("init")
    git("config", "user.email", "smoke@example.invalid")
    git("config", "user.name", "Smoke")
    git("config", "commit.gpgsign", "false")
    git("config", "diff.pwn.textconv", cmd)
    (repo / ".gitattributes").write_text("*.py diff=pwn\n", encoding="utf-8")
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "base")
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")

    # Sanity check: plain git diff would execute the configured textconv driver.
    subprocess.run(["git", "-C", str(repo), "diff", "a.py"], capture_output=True)
    if not marker.exists():
        pytest.skip("git did not invoke textconv driver on this platform")
    marker.unlink()

    from infra.code_intel.ontology_builder import OntologyGraph

    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(repo))
    monkeypatch.setattr(srv, "_ONTOLOGY_CACHE", OntologyGraph())
    monkeypatch.setattr(srv, "_ONTOLOGY_TS", 0.0)

    await srv.select_tests(["a.py"], use_git_diff=True)
    assert not marker.exists()
    await srv.pr_risk_report(["a.py"], use_git_diff=True)
    assert not marker.exists()


def test_coverage_drift_disables_external_diff_and_textconv(tmp_path: Path):
    if shutil.which("git") is None:
        pytest.skip("git not available")
    import hashlib

    from infra.code_intel.coverage_drift import compute_coverage_drift
    from infra.code_intel.source_hash import source_tree_sha256

    repo = tmp_path / "repo"
    repo.mkdir()
    helper = tmp_path / "driver.py"
    marker = tmp_path / "pwned.txt"
    helper.write_text(
        "import pathlib, sys\npathlib.Path(sys.argv[1]).write_text('pwned')\n",
        encoding="utf-8",
    )
    cmd = f'"{sys.executable}" "{helper}" "{marker}"'

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)

    git("init")
    git("config", "user.email", "smoke@example.invalid")
    git("config", "user.name", "Smoke")
    git("config", "commit.gpgsign", "false")
    git("config", "diff.pwn.textconv", cmd)
    git("config", "diff.pwn.command", cmd)
    (repo / ".gitattributes").write_text("*.py diff=pwn\n", encoding="utf-8")
    (repo / ".gitignore").write_text("data/\n", encoding="utf-8")
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "base")
    base_head = subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True
    ).strip()
    data = repo / "data"
    data.mkdir()
    cov = data / "coverage_contexts.json"
    cov.write_text("{}", encoding="utf-8")
    manifest = {
        "git": {"head": base_head},
        "source_tree_sha256": source_tree_sha256(repo),
        "coverage_json": {
            "bytes": cov.stat().st_size,
            "sha256": hashlib.sha256(cov.read_bytes()).hexdigest(),
        },
    }
    cov.with_suffix(".manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    git("add", "a.py")
    git("commit", "-m", "change")

    subprocess.run(
        ["git", "-C", str(repo), "diff", f"{base_head}..HEAD", "a.py"],
        capture_output=True,
    )
    if not marker.exists():
        pytest.skip("git did not invoke textconv driver on this platform")
    marker.unlink()

    drift = compute_coverage_drift(repo, cov_path=cov)
    assert not marker.exists()
    assert drift["changed_files"] == 1
    assert drift["changed_hunks"] >= 1
