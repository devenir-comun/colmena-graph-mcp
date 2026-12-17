"""P0 hardening regressions: parser masking/inline methods, junction
skips, read_file secret policy, stale-coverage confidence, server version."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import app.mcp_server_full as srv
from infra.code_intel.ast_parser import find_all_source_files, parse_file
from infra.code_intel.ontology_builder import build_ontology


def _fn_names(path: Path) -> list[str]:
    return [fn.name for fn in parse_file(str(path)).functions]


def test_typescript_masking_ignores_comment_and_string_ghosts(tmp_path: Path):
    src = tmp_path / "x.ts"
    src.write_text(
        "const s = 1;\n"
        "/*\nfunction ghostInComment() {}\n*/\n"
        "const t = \"function ghostInString() {}\";\n"
        "function realFn() { return 1; }\n",
        encoding="utf-8",
    )
    assert _fn_names(src) == ["realFn"]


def test_rust_masking_ignores_comment_ghosts(tmp_path: Path):
    src = tmp_path / "x.rs"
    src.write_text(
        "/*\nfn ghost() {}\n*/\nfn real_fn() {}\n",
        encoding="utf-8",
    )
    assert _fn_names(src) == ["real_fn"]


@pytest.mark.parametrize(
    "filename,source,expected",
    [
        ("H.cs", "class H { void Run() {} }\n", "Run"),
        ("I.java", "class I { void Run() {} }\n", "Run"),
        ("G.kt", "class G { fun run() = helper() }\n", "run"),
        ("J.ts", "class J { run() {} }\n", "run"),
    ],
)
def test_inline_methods_on_class_line_are_extracted(tmp_path: Path, filename, source, expected):
    src = tmp_path / filename
    src.write_text(source, encoding="utf-8")
    assert expected in _fn_names(src)


@pytest.mark.skipif(os.name != "nt", reason="Windows junctions only")
def test_find_all_source_files_skips_junction_to_outside(tmp_path: Path):
    repo = tmp_path / "repo"
    outside = tmp_path / "outside"
    repo.mkdir()
    outside.mkdir()
    (outside / "secret.py").write_text("def leaked():\n    return 1\n", encoding="utf-8")
    link = repo / "linkdir"
    proc = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        pytest.skip(f"junction creation unavailable: {proc.stderr.strip()}")
    found = find_all_source_files(str(repo))
    assert not any("secret.py" in p for p in found)


@pytest.fixture
def read_repo(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env").write_text("TOKEN=supersecret\n", encoding="utf-8")
    (repo / ".env.example").write_text("TOKEN=\n", encoding="utf-8")
    (repo / ".git").mkdir()
    (repo / ".git" / "config").write_text("[remote \"origin\"]\n", encoding="utf-8")
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(repo))
    monkeypatch.delenv("COLMENA_ALLOW_SECRET_FILES", raising=False)
    return repo


@pytest.mark.asyncio
async def test_read_file_denies_secrets_but_allows_env_template(read_repo):
    denied = json.loads(await srv.read_file(".env"))
    assert "error" in denied
    denied_git = json.loads(await srv.read_file(".git/config"))
    assert "error" in denied_git
    ok = json.loads(await srv.read_file(".env.example"))
    assert "TOKEN=" in ok["content"]
    normal = json.loads(await srv.read_file("app.py"))
    assert "x = 1" in normal["content"]
    assert normal["total_lines"] == 1


def test_stale_observed_coverage_confidence_is_capped(tmp_path: Path):
    from infra.code_intel.test_selector import select_tests_for_changes

    (tmp_path / "pkg").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "pkg" / "b.py").write_text("def b_fn():\n    return 1\n", encoding="utf-8")
    (tmp_path / "tests" / "test_observed_only.py").write_text(
        "def test_placeholder():\n    assert True\n", encoding="utf-8"
    )
    graph = build_ontology(str(tmp_path))
    observed = {"pkg/b.py": ["tests/test_observed_only.py"]}

    fresh = select_tests_for_changes(
        graph, ["pkg/b.py"], observed_coverage=observed, observed_coverage_is_fresh=True,
    )
    fresh_sel = {t["test_file"]: t for t in fresh["selected_tests"]}
    assert fresh_sel["tests/test_observed_only.py"]["confidence"] == 0.98

    stale = select_tests_for_changes(
        graph, ["pkg/b.py"], observed_coverage=observed, observed_coverage_is_fresh=False,
    )
    stale_sel = {t["test_file"]: t for t in stale["selected_tests"]}
    assert stale_sel["tests/test_observed_only.py"]["confidence"] == 0.60


def test_bench_quick_json_parsing_skips_progress_lines(monkeypatch):
    from scripts.bench_quick import _run_json

    class _Proc:
        returncode = 0
        stdout = "progress 1/3\n[info] ontology.built\n{\"ok\": true}\n"
        stderr = ""

    monkeypatch.setattr("scripts.bench_quick.subprocess.run", lambda *a, **k: _Proc())
    assert _run_json(["python", "x.py"]) == {"ok": True}


def test_server_main_version_and_help_do_not_start_stdio(capsys, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["colmena-graph-mcp", "--version"])
    srv.main()
    out = capsys.readouterr().out
    assert out.startswith("colmena-graph-mcp ")
    assert srv.__version__ in out

    monkeypatch.setattr(sys, "argv", ["colmena-graph-mcp", "--help"])
    srv.main()
    help_out = capsys.readouterr().out
    assert "Usage: colmena-graph-mcp" in help_out
