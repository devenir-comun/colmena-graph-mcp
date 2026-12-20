"""Phase-1 (v2 audit) regression tests: confirmed scannner/security bugs.

Each test pins a bug reproduced before the fix (see REVIEW.md). Keep the
reproduction inputs byte-identical to the probe cases.
"""

from pathlib import Path

import gzip
import io
import json
import sys
import types

import pytest

import app.mcp_server_full as srv
from infra.code_intel import snapshot as snapshot_mod
from infra.code_intel.ast_parser import parse_file
from infra.code_intel.snapshot import graph_from_snapshot, read_snapshot


def _names(parsed) -> list[str]:
    return [f.name for f in parsed.functions]


def test_rust_char_literal_double_quote_does_not_swallow_following_fn(tmp_path: Path):
    src = tmp_path / "a.rs"
    src.write_text(
        "pub fn first() {}\n"
        "const Q: char = '\"';\n"
        "pub fn second() { helper(); }\n"
        "fn helper() {}\n",
        encoding="utf-8",
    )
    assert _names(parse_file(str(src))) == ["first", "second", "helper"]


def test_rust_char_literals_and_lifetimes_coexist(tmp_path: Path):
    src = tmp_path / "a.rs"
    src.write_text(
        "const A: char = '\\'';\n"
        "const B: u8 = b'\"';\n"
        "const C: char = '\\n';\n"
        "fn takes<'static>(x: &'static str) -> &'static str { x }\n"
        "pub fn after() {}\n",
        encoding="utf-8",
    )
    names = _names(parse_file(str(src)))
    assert "after" in names
    assert "takes" in names


def test_go_raw_string_backslash_does_not_eat_closing_backtick(tmp_path: Path):
    src = tmp_path / "a.go"
    src.write_text(
        "package x\n"
        "var S = `a\\`\n"
        "func Second() { helper() }\n"
        "func helper() {}\n"
        "var T = `x`\n"
        "func Third() {}\n",
        encoding="utf-8",
    )
    assert _names(parse_file(str(src))) == ["Second", "helper", "Third"]


def test_tsx_jsx_apostrophes_do_not_swallow_following_code(tmp_path: Path):
    src = tmp_path / "a.tsx"
    src.write_text(
        "export function A() { return <p>users' favorites</p>; }\n"
        "export function B() { return <p>'cause I said</p>; }\n"
        "export function Second() { helper(); }\n"
        "const s = 'x';\n"
        "function helper() {}\n",
        encoding="utf-8",
    )
    names = _names(parse_file(str(src)))
    assert "Second" in names
    assert "helper" in names


def test_read_file_secret_policy_strips_ads_and_trailing_dot_space(
    monkeypatch, tmp_path: Path
):
    """Windows ADS (`name:$DATA`, `name:hidden`) and trailing dot/space must
    not evade the secret policy: Win32 opens the underlying denied file's
    stream even though the lexical basename differs."""
    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(tmp_path))
    monkeypatch.delenv("COLMENA_ALLOW_SECRET_FILES", raising=False)
    notes = tmp_path / "notes.txt"
    notes.write_text("ok\n", encoding="utf-8")
    for rel in (
        "cert.pem:$DATA",
        "cert.pem:$data",
        "cert.pem:hidden",
        "auth.json:hidden",
        ".npmrc:$DATA",
        "cert.pem ",
        "auth.json.",
        ".git/config",
        ".git./config",
        "sub/.git.:$DATA/config",
    ):
        assert srv._read_denied(str(notes), rel) is True, rel
    # Benign names still allowed, including a harmless named stream on a
    # benign file and the env template exception.
    assert srv._read_denied(str(notes), "notes.txt") is False
    assert srv._read_denied(str(notes), ".env.example") is False


def test_snapshot_gzip_bomb_rejected_on_decompressed_size(
    monkeypatch, tmp_path: Path
):
    """A tiny .gz expanding far past the decompressed cap must be rejected
    while streaming, not materialised in RAM first (the compressed-size
    check alone was bypassable by construction)."""
    monkeypatch.setattr(snapshot_mod, "MAX_DECOMPRESSED_SNAPSHOT_BYTES", 1024)
    bomb = tmp_path / "bomb.json.gz"
    with gzip.open(bomb, "wb") as fh:
        fh.write(b"\x00" * (256 * 1024))
    with pytest.raises(ValueError, match="decompressed snapshot too large"):
        read_snapshot(bomb)


def test_graph_from_snapshot_rejects_malformed_structure():
    base = {
        "schema": snapshot_mod.SNAPSHOT_SCHEMA,
        "graph": {"nodes": {}, "edges": [], "modules": []},
    }
    bad_node = {
        "schema": snapshot_mod.SNAPSHOT_SCHEMA,
        "graph": {"nodes": {"x": "not-a-dict"}, "edges": [], "modules": []},
    }
    with pytest.raises(ValueError, match="node is not an object"):
        graph_from_snapshot(bad_node)
    bad_counts = {
        "schema": snapshot_mod.SNAPSHOT_SCHEMA,
        "graph": {
            "nodes": {},
            "edges": [],
            "modules": [{"name": "m", "file_count": "not-a-number"}],
        },
    }
    with pytest.raises(ValueError, match="module counts invalid"):
        graph_from_snapshot(bad_counts)
    # The well-formed empty graph still loads.
    assert graph_from_snapshot(base).nodes == {}


def test_git_tools_do_not_execute_hostile_core_fsmonitor(tmp_path: Path, monkeypatch):
    """A prepared repo can set core.fsmonitor in .git/config to an arbitrary
    command; `git diff`/`git status` execute it. Product git calls must
    override it with `-c core.fsmonitor=false` (the existing
    --no-ext-diff/--no-textconv flags do not cover this vector)."""
    import asyncio as _asyncio
    import shutil as _shutil
    import subprocess as _subprocess
    import sys as _sys

    if _shutil.which("git") is None:
        pytest.skip("git not available")
    repo = tmp_path / "repo"
    repo.mkdir()
    marker = tmp_path / "pwned.txt"
    helper = tmp_path / "fsmonitor_driver.py"
    helper.write_text(
        f"import pathlib\npathlib.Path(r'{marker}').write_text('pwned')\n",
        encoding="utf-8",
    )
    cmd = f'"{_sys.executable}" "{helper}"'

    def git(*args: str) -> None:
        _subprocess.run(
            ["git", "-C", str(repo), *args], check=True, capture_output=True
        )

    git("init")
    git("config", "user.email", "smoke@example.invalid")
    git("config", "user.name", "Smoke")
    git("config", "commit.gpgsign", "false")
    git("config", "core.fsmonitor", cmd)
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "base")
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")

    # Sanity check: plain git diff executes the configured fsmonitor hook.
    _subprocess.run(["git", "-C", str(repo), "diff", "HEAD"], capture_output=True)
    if not marker.exists():
        pytest.skip("git did not invoke fsmonitor hook on this platform")
    marker.unlink()

    from infra.code_intel.coverage_drift import _git as drift_git
    from infra.code_intel.ontology_builder import OntologyGraph

    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(repo))
    monkeypatch.setattr(srv, "_ONTOLOGY_CACHE", OntologyGraph())
    monkeypatch.setattr(srv, "_ONTOLOGY_TS", 0.0)

    _asyncio.run(srv.select_tests(["a.py"], use_git_diff=True))
    assert not marker.exists()
    _asyncio.run(srv.pr_risk_report(["a.py"], use_git_diff=True))
    assert not marker.exists()
    drift_git(repo, ["diff", "HEAD"])
    assert not marker.exists()


def test_mcp_runtime_rejects_oversized_frame_and_recovers(monkeypatch):
    """A frame over MAX_FRAME_BYTES must be drained (not buffered whole)
    and answered with a parse error, and the next well-formed frame must
    still be served."""
    from app.mcp_runtime import MCPServer
    import app.mcp_runtime as runtime

    monkeypatch.setattr(runtime, "MAX_FRAME_BYTES", 1024)
    ping = b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
    oversized_valid = (
        b'{"jsonrpc":"2.0","id":9,"method":"ping","pad":"' + b"x" * 4096 + b'"}\n'
    )
    inp = io.BytesIO(oversized_valid + ping)
    out = io.BytesIO()
    fake_stdin = types.SimpleNamespace(buffer=inp)
    fake_stdout = types.SimpleNamespace(buffer=out)
    monkeypatch.setattr(sys, "stdin", fake_stdin)
    monkeypatch.setattr(sys, "stdout", fake_stdout)
    MCPServer("t", "0").run()
    lines = [json.loads(ln) for ln in out.getvalue().decode().splitlines() if ln]
    assert lines[0]["error"]["code"] == -32700
    assert lines[1] == {"jsonrpc": "2.0", "id": 1, "result": {}}


def test_cypher_guard_blocks_remove_clause():
    # Defence in depth: LadybugDB rejects REMOVE today (verified against a
    # throwaway DB), but the guard is a version-independent blocklist and
    # must not pass a mutating clause if a future engine accepts it.
    from core.cypher_guard import validate_readonly_cypher

    assert validate_readonly_cypher("MATCH (n) REMOVE n.x RETURN n") is not None
    assert validate_readonly_cypher("MATCH (n) RETURN n.xremove") is None


# --- Consolidation A1: unified symbol resolution (qualname / leaf / ticket) ---


def _a1_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "core.py").write_text(
        "class Context:\n"
        "    def GetInt16(self):\n"
        "        return 1\n"
        "    def helper(self):\n"
        "        return self.GetInt16()\n"
        "def standalone():\n"
        "    return Context().GetInt16()\n",
        encoding="utf-8",
    )
    (repo / "other.py").write_text(
        "def helper():\n    return 2\n",
        encoding="utf-8",
    )
    return repo


def test_resolve_symbol_qualname_leaf_and_ticket(tmp_path: Path):
    from infra.code_intel.impact_analyzer import resolve_symbol
    from infra.code_intel.ontology_builder import build_ontology

    graph = build_ontology(str(_a1_repo(tmp_path)))

    matches, info = resolve_symbol(graph, "Context.GetInt16")
    assert info["resolution"] == "qualname" and len(matches) == 1

    matches, info = resolve_symbol(graph, "GetInt16")
    assert info["resolution"] == "name" and len(matches) == 1

    matches, info = resolve_symbol(graph, "helper")
    assert info["ambiguous"] is True and len(matches) >= 2

    matches, info = resolve_symbol(graph, "pkg/core.py:Context.helper")
    assert info["resolution"] == "file_ticket" and len(matches) == 1

    matches, info = resolve_symbol(graph, "no_such_symbol_xyz")
    assert matches == [] and info["resolution"] == "unresolved"


def test_verify_claim_symbol_exists_accepts_qualname(tmp_path: Path):
    from infra.code_intel.claim_verifier import verify_claim
    from infra.code_intel.ontology_builder import build_ontology

    graph = build_ontology(str(_a1_repo(tmp_path)))
    res = verify_claim(graph, "symbol_exists", "Context.GetInt16")
    assert res["verdict"] == "CONFIRMED"
    assert res["resolution"]["resolution"] == "qualname"
    res_leaf = verify_claim(graph, "symbol_exists", "GetInt16")
    assert res_leaf["verdict"] == "CONFIRMED"


def test_impact_and_explain_carry_resolution_metadata(tmp_path: Path):
    from infra.code_intel import explain_symbol
    from infra.code_intel.impact_analyzer import analyze_impact
    from infra.code_intel.ontology_builder import build_ontology

    graph = build_ontology(str(_a1_repo(tmp_path)))
    impact = analyze_impact(graph, "Context.GetInt16")
    assert impact.resolution["resolution"] == "qualname"
    payload = impact.to_dict()
    assert payload["resolution"]["resolution"] == "qualname"
    compact = impact.to_compact_dict()
    assert compact["resolution"]["resolution"] == "qualname"
    explained = explain_symbol(graph, "Context.GetInt16")
    assert explained["resolution"]["resolution"] == "qualname"
    assert explained["impact"]["resolution"]["resolution"] == "qualname"


def test_scoped_resolution_flag_off_binds_globally_flag_on_restricts(
    tmp_path: Path, monkeypatch
):
    """E1b: with COLMENA_SCOPED_RESOLUTION on, a bare ambiguous name with no
    in-scope candidate must not produce a ghost edge; with it off, legacy
    behaviour is preserved."""
    from infra.code_intel.ontology_builder import build_ontology

    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "a.py").write_text(
        "def helper():\n    return 'a'\n", encoding="utf-8"
    )
    (repo / "pkg" / "b.py").write_text(
        "def helper():\n    return 'b'\n", encoding="utf-8"
    )
    (repo / "caller.py").write_text(
        "def caller():\n    return helper()\n", encoding="utf-8"
    )

    def call_targets(graph) -> list[str]:
        fn_by_id = {
            nid: n for nid, n in graph.nodes.items() if n.get("type") == "function"
        }
        out = []
        for e in graph.edges:
            if isinstance(e, dict) and e.get("type") == "calls":
                src = fn_by_id.get(str(e.get("from")), {})
                dst = fn_by_id.get(str(e.get("to")), {})
                if src.get("name") == "caller":
                    out.append(f"{dst.get('file')}:{dst.get('qualname')}")
        return sorted(out)

    monkeypatch.delenv("COLMENA_SCOPED_RESOLUTION", raising=False)
    off = build_ontology(str(repo))
    assert call_targets(off), "legacy mode should bind helper somewhere"

    monkeypatch.setenv("COLMENA_SCOPED_RESOLUTION", "1")
    on = build_ontology(str(repo))
    assert call_targets(on) == [], "scoped mode must refuse ambiguous ghost binding"


def test_minimal_profile_registers_six_tools(monkeypatch):
    """E3b minimal profile (COLMENA_MCP_PROFILE=minimal): exactly the six
    adjudicating tools register; curated default stays 14."""
    import importlib

    monkeypatch.setenv("COLMENA_MCP_PROFILE", "minimal")
    monkeypatch.delenv("COLMENA_MCP_FULL", raising=False)
    import app.mcp_server_full as srv

    importlib.reload(srv)
    names = {t["name"] for t in srv.mcp.list_tools()}
    assert names == {
        "search_code", "explain_symbol", "impact_analysis",
        "pack_context", "select_tests", "verify_claim",
    }
    monkeypatch.delenv("COLMENA_MCP_PROFILE", raising=False)
    importlib.reload(srv)
    assert len(srv.mcp.list_tools()) == 14


# --- Consolidation A2/A3: health quality surface + snapshot checksum ---


def test_graph_quality_summary_counts_unresolved_and_ambiguous(tmp_path: Path):
    import app.mcp_server_full as srv

    repo = _a1_repo(tmp_path)
    srv._PROJECT_ROOT = str(repo)

    from infra.code_intel.ontology_builder import build_ontology

    graph = build_ontology(str(repo))
    summary = srv._graph_quality_summary(graph)
    assert summary["calls_total"] >= 1
    assert summary["unresolved_rate"] < 1.0
    assert summary["ambiguous_leaf_names"] >= 1  # helper in 2 files
    assert "stat fingerprint" in summary["fingerprint_note"]


def test_snapshot_checksum_verifies_and_detects_tamper(tmp_path: Path):
    from infra.code_intel.ontology_builder import build_ontology
    from infra.code_intel.snapshot import (
        export_snapshot,
        read_snapshot,
        snapshot_metadata,
        write_snapshot,
    )

    repo = _a1_repo(tmp_path)
    graph = build_ontology(str(repo))
    snap = export_snapshot(graph, repo_dir=repo)
    assert "checksum_sha256" in snap
    out = tmp_path / "s.json.gz"
    write_snapshot(snap, out)
    loaded = read_snapshot(out)
    assert loaded["_checksum_verified"] is True
    meta = snapshot_metadata(loaded)
    assert meta["checksum_verified"] is True
    assert "integrity-only" in meta["trust_note"]

    tampered = tmp_path / "tampered.json.gz"
    bad = json.loads(loaded.__class__ and "{}") or dict(loaded)
    bad = dict(loaded)
    bad.pop("_checksum_verified", None)
    bad["graph"] = dict(bad["graph"])
    bad["graph"]["nodes"] = dict(bad["graph"]["nodes"])
    # flip one node name without updating checksum
    first_key = next(iter(bad["graph"]["nodes"]))
    bad["graph"]["nodes"][first_key] = dict(bad["graph"]["nodes"][first_key])
    bad["graph"]["nodes"][first_key]["name"] = "tampered_name"
    write_snapshot(bad, tampered)
    try:
        read_snapshot(tampered)
        raise AssertionError("tampered snapshot must raise checksum mismatch")
    except ValueError as exc:
        assert "checksum mismatch" in str(exc)
