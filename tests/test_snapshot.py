"""Portable graph snapshots: export, inspect, rebase and server loading."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from infra.code_intel.ontology_builder import build_ontology
from infra.code_intel.route_tracer import trace_http_route
from infra.code_intel.snapshot import (
    SNAPSHOT_SCHEMA,
    export_snapshot,
    graph_from_snapshot,
    read_snapshot,
    snapshot_metadata,
    source_fingerprint,
    write_snapshot,
)


def _make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text(
        "def helper(x):\n    return x + 1\n\ndef run(x):\n    return helper(x)\n",
        encoding="utf-8",
    )
    (repo / "tests").mkdir()
    (repo / "tests" / "test_app.py").write_text(
        "from app import run\n\ndef test_run():\n    assert run(1) == 2\n",
        encoding="utf-8",
    )
    return repo


def test_snapshot_roundtrip_and_rebase(tmp_path: Path):
    repo = _make_repo(tmp_path)
    graph = build_ontology(str(repo))
    snapshot = export_snapshot(graph, repo_dir=repo, git_head="abc123")
    assert snapshot["schema"] == SNAPSHOT_SCHEMA
    assert snapshot["stats"]["files"] == 2
    out = write_snapshot(snapshot, tmp_path / "graph.snapshot.json.gz")

    loaded = read_snapshot(out)
    meta = snapshot_metadata(loaded)
    assert meta["stats"]["nodes"] == graph.node_count
    assert meta["source"]["git_head"] == "abc123"
    assert meta["source"]["source_signature"] == source_fingerprint(repo)

    restored = graph_from_snapshot(loaded, target_root=repo)
    assert restored.node_count == graph.node_count
    assert restored.edge_count == graph.edge_count
    assert len(restored.modules) == len(graph.modules)
    repo_norm = str(repo.resolve()).replace("\\", "/")
    assert all(not mod.path or mod.path.replace("\\", "/").startswith(repo_norm) for mod in restored.modules)

    other_root = tmp_path / "other"
    other_root.mkdir()
    rebased = graph_from_snapshot(loaded, target_root=other_root)
    other_norm = str(other_root.resolve()).replace("\\", "/")
    assert all(not mod.path or mod.path.replace("\\", "/").startswith(other_norm) for mod in rebased.modules)
    assert not any(str(repo) in str(mod.path) for mod in rebased.modules)


def test_snapshot_rejects_bad_schema_and_size(tmp_path: Path):
    bad = tmp_path / "bad.json"
    bad.write_text('{"schema": "nope"}', encoding="utf-8")
    with pytest.raises(ValueError):
        read_snapshot(bad)
    with pytest.raises(ValueError):
        read_snapshot(tmp_path / "missing.json")
    gz = tmp_path / "corrupt.json.gz"
    gz.write_bytes(b"not gzip")
    with pytest.raises(ValueError):
        read_snapshot(gz)


def test_cli_snapshot_create_and_inspect(tmp_path: Path, capsys):
    from scripts import colmena_cli as cli

    repo = _make_repo(tmp_path)
    assert cli.main(["snapshot", "create", "--path", str(repo), "--json"]) == 0
    created = json.loads(capsys.readouterr().out)
    assert created["created"] is True
    out_path = Path(created["path"])
    assert out_path.is_file()
    assert out_path.parent == repo / "data"

    assert cli.main(["snapshot", "inspect", str(out_path)]) == 0
    inspected = json.loads(capsys.readouterr().out)
    assert inspected["schema"] == SNAPSHOT_SCHEMA
    assert inspected["stats"]["files"] == 2

    assert cli.main(["snapshot", "inspect", str(tmp_path / "missing.json")]) == 1


def test_server_loads_fresh_snapshot_and_rebuilds_when_stale(tmp_path: Path, monkeypatch):
    import app.mcp_server_full as srv

    repo = _make_repo(tmp_path)
    graph = build_ontology(str(repo))
    snapshot = export_snapshot(graph, repo_dir=repo)
    snap_dir = repo / ".colmena"
    snap_dir.mkdir()
    snap_path = snap_dir / "graph.snapshot.json.gz"
    write_snapshot(snapshot, snap_path)

    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(repo))
    monkeypatch.setattr(srv, "_ONTOLOGY_CACHE", None)
    monkeypatch.setattr(srv, "_ONTOLOGY_TS", 0.0)
    monkeypatch.setattr(srv, "_ONTOLOGY_FINGERPRINT", None)
    monkeypatch.setattr(srv, "_ONTOLOGY_FP_TS", 0.0)
    monkeypatch.setattr(srv, "_ONTOLOGY_SOURCE", None)
    monkeypatch.delenv("COLMENA_GRAPH_SNAPSHOT", raising=False)
    monkeypatch.delenv("COLMENA_SNAPSHOT_TRUST", raising=False)

    def fail_build(root: str):
        raise AssertionError("snapshot should avoid building the ontology")

    monkeypatch.setattr("infra.code_intel.build_ontology", fail_build)
    loaded = srv._get_ontology()
    assert loaded is not None
    assert loaded.node_count == graph.node_count
    assert srv._ONTOLOGY_SOURCE == "snapshot"

    # Change a source file so the snapshot signature no longer matches.
    # The rewritten content has the same size, so also bump mtime
    # explicitly: the stat fingerprint (size + mtime_ns) can otherwise
    # collide when the rewrite lands in the same filesystem timestamp
    # tick, which made this test flaky on fast local writes.
    app_py = repo / "app.py"
    app_py.write_text(
        "def helper(x):\n    return x + 2\n\ndef run(x):\n    return helper(x)\n",
        encoding="utf-8",
    )
    st = app_py.stat()
    os.utime(app_py, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
    rebuilt_graph = build_ontology(str(repo))
    calls: list[str] = []

    def fake_build(root: str):
        calls.append(root)
        return rebuilt_graph

    monkeypatch.setattr("infra.code_intel.build_ontology", fake_build)
    monkeypatch.setattr(srv, "_ONTOLOGY_CACHE", None)
    monkeypatch.setattr(srv, "_ONTOLOGY_TS", 0.0)
    monkeypatch.setattr(srv, "_ONTOLOGY_FINGERPRINT", None)
    monkeypatch.setattr(srv, "_ONTOLOGY_FP_TS", 0.0)
    stale_loaded = srv._get_ontology()
    assert calls == [str(repo)]
    assert stale_loaded is not None
    assert srv._ONTOLOGY_SOURCE == "built"


def test_snapshot_rebases_route_trace_paths(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "app").mkdir(parents=True)
    (repo / "app" / "main.py").write_text(
        "from fastapi import FastAPI\n\napp = FastAPI()\n\n"
        '@app.get("/ping")\n'
        "def ping():\n"
        "    return pong()\n\n"
        "def pong():\n"
        "    return {'ok': True}\n",
        encoding="utf-8",
    )
    graph = build_ontology(str(repo))
    snapshot = export_snapshot(graph, repo_dir=repo)
    clone = tmp_path / "clone"
    clone.mkdir()
    (clone / "app").mkdir()
    (clone / "app" / "main.py").write_text(
        (repo / "app" / "main.py").read_text(encoding="utf-8"), encoding="utf-8"
    )
    restored = graph_from_snapshot(snapshot, target_root=clone)
    traced = trace_http_route(restored, str(clone), "GET /ping")
    assert traced["found"] is True
    assert traced["matches"][0]["handler"]["symbol"] == "ping"
    assert any(call["name"] == "pong" for call in traced["matches"][0]["downstream_calls"])
