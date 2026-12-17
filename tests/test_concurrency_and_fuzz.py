"""Short concurrency stress and fuzzing degradation tests."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import time

from infra.code_intel import build_ontology
from infra.code_intel.ast_parser import parse_file
from infra.ladybug.blue_green import publish_blue_green
from scripts.initialize_and_index import main as full_index


def test_blue_green_short_concurrent_readers_do_not_fail(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    core = repo / "core.py"
    core.write_text("def version():\n    return 0\n", encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    full_index(db_path=str(data / "core.lbug"), root_dir=str(repo))

    stop = tmp_path / "stop.flag"
    reader_code = r"""
import pathlib, sys, time
from infra.ladybug.blue_green import resolve_active_db
import real_ladybug as lb
data, stop = sys.argv[1], sys.argv[2]
errors = []
reads = 0
deadline = time.time() + 15
while not pathlib.Path(stop).exists() and time.time() < deadline:
    try:
        path = resolve_active_db(data)
        db = lb.Database(path, read_only=True)
        conn = lb.Connection(db)
        rows = conn.execute("MATCH (n) RETURN count(n)").get_all()
        if not rows or int(rows[0][0]) <= 0:
            errors.append("empty")
        reads += 1
        conn.close()
        db.close()
    except Exception as exc:
        errors.append(f"{type(exc).__name__}:{str(exc)[:100]}")
    time.sleep(0.005)
print(f"READS {reads} ERRORS {len(errors)} {errors[:3]}")
sys.exit(1 if errors else 0)
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", reader_code, str(data), str(stop)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
        )
        for _ in range(2)
    ]
    try:
        time.sleep(0.2)
        for i in range(1, 6):
            core.write_text(f"def version():\n    return {i}\n", encoding="utf-8")
            result = publish_blue_green(
                changed_files=[str(core)], root_dir=str(repo), data_dir=str(data)
            )
            assert result["published"] is True
    finally:
        stop.write_text("stop", encoding="utf-8")
    for proc in procs:
        try:
            out, err = proc.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate(timeout=5)
            raise AssertionError(f"reader hung: {out} {err}")
        assert proc.returncode == 0, f"reader failed: {out}\n{err}"
        assert "ERRORS 0" in out


def test_parser_degrades_on_binary_and_broken_syntax(tmp_path: Path):
    files = {
        "broken.py": b"\xff\xfe\x00def ???:\n    (",
        "broken.ts": b"export function ( {\x00 // broken",
        "broken.rs": b"pub fn ( { let x = \"unterminated",
        "broken.go": b"package main\nfunc ( {",
        "broken.cpp": b"class { void fn( { \"unterminated",
        "broken.java": b"class { void run( {",
        "broken.kt": b"class X { fun run( {",
        "broken.cs": b"class X { void Run( {",
    }
    for name, payload in files.items():
        path = tmp_path / name
        path.write_bytes(payload)
        result = parse_file(str(path))
        assert result.language != "unknown"
        assert result.path.endswith(name)

    (tmp_path / "ok.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
    graph = build_ontology(str(tmp_path))
    assert graph.node_count > 0
    names = {node.get("name") for node in graph.nodes.values() if node.get("type") == "file"}
    assert "ok.py" in names


def test_path_confinement_and_non_git_degradation(tmp_path: Path, monkeypatch):
    import app.mcp_server_full as srv
    from infra.code_intel.cochange import mine_git_cochanges

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    outside = tmp_path / "secret.py"
    outside.write_text("SECRET = 1\n", encoding="utf-8")
    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(repo))
    assert srv._safe_path("../secret.py") is None
    assert srv._safe_path(str(outside)) is None
    assert srv._safe_path("../../etc/passwd") is None
    assert srv._safe_path("a.py") is not None
    assert mine_git_cochanges(repo_dir=str(repo)) == {}

    # Corrupt/broken indexed file must not break indexing in a non-git repo.
    (repo / "broken.py").write_bytes(b"\xff\xfe\x00 (")
    graph = build_ontology(str(repo))
    assert graph.node_count > 0
