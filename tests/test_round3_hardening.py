"""Round-3/4 hardening regressions: masking edge cases, inheritance-aware
receivers, C++ declarations, query LIMIT clamping, read_file secrets,
coverage hash junctions, installer JSONC/uvx detection and Windows quoting."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

import app.mcp_server_full as srv
from infra.code_intel.ast_parser import parse_file
from infra.code_intel.ontology_builder import build_ontology
from infra.code_intel.source_hash import source_tree_sha256
from infra.code_intel.test_selector import format_pytest_command
from scripts import colmena_cli


def _write(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _build(tmp_path: Path, files: dict[str, str]):
    for rel, text in files.items():
        _write(tmp_path, rel, text)
    return build_ontology(str(tmp_path))


def test_masking_raw_and_verbatim_strings_do_not_break_ranges(tmp_path: Path) -> None:
    _write(tmp_path, "nested.rs", "/* outer /* inner */ fn ghost() {} */\nfn real() {}\n")
    _write(tmp_path, "raw.rs", 'const S: &str = r#"\nuse ghost_crate::Thing;\nfn ghost() {}\n"#;\nfn real_fn() {}\n')
    _write(tmp_path, "verb.cs", 'using C;\nclass D { void M() { var p = @"C:\\"; } void N() {} }\nclass P { void Q() {} }\n')
    _write(tmp_path, "triple.kt", 'class K { fun first() { val s = """hi " there""" } fun second() {} }\nfun after() {}\n')
    _write(tmp_path, "digits.cpp", "int big = 1'000;\nvoid after() {}\n")
    _write(tmp_path, "raw.cpp", 'const char* s = R"(\n#include "ghost.h"\n)";\n#include <real>\nvoid after() {}\n')
    _write(tmp_path, "jsx.tsx", "function First() { return <p>it's fine</p>; }\nfunction Second() {}\n")

    rust_nested = parse_file(str(tmp_path / "nested.rs"))
    assert [f.name for f in rust_nested.functions] == ["real"]
    rust_raw = parse_file(str(tmp_path / "raw.rs"))
    assert [f.name for f in rust_raw.functions] == ["real_fn"]
    assert rust_raw.imports == []
    cs = parse_file(str(tmp_path / "verb.cs"))
    assert [f.name for f in cs.functions] == ["M", "N", "Q"]
    assert [c.name for c in cs.classes] == ["D", "P"]
    kt = parse_file(str(tmp_path / "triple.kt"))
    assert {f.name for f in kt.functions} == {"first", "second", "after"}
    cpp_digits = parse_file(str(tmp_path / "digits.cpp"))
    assert [f.name for f in cpp_digits.functions] == ["after"]
    cpp_raw = parse_file(str(tmp_path / "raw.cpp"))
    assert [f.name for f in cpp_raw.functions] == ["after"]
    assert [i.module for i in cpp_raw.imports] == ["real"]
    tsx = parse_file(str(tmp_path / "jsx.tsx"))
    assert {f.name for f in tsx.functions} == {"First", "Second"}


def test_ts_imports_from_strings_and_templates_are_not_ghosts(tmp_path: Path) -> None:
    _write(tmp_path, "a.ts", "const msg = \"use require('ghost-pkg')\";\nconst re = /require(\"ghost2\")/;\n")
    _write(
        tmp_path,
        "b.ts",
        "const tpl = `\nimport { ghost } from './ghost';\n`;\nimport { real } from './real';\n",
    )
    _write(tmp_path, "t.java", 'class T {\n String s = """\n import java.util.ghost;\n """;\n void real() {}\n}\n')
    _write(tmp_path, "g.go", 'package main\nvar s = `\nimport "ghost/pkg"\n`\nimport "fmt"\nfunc Real() {}\n')
    assert parse_file(str(tmp_path / "a.ts")).imports == []
    assert [i.module for i in parse_file(str(tmp_path / "b.ts")).imports] == ["./real"]
    assert parse_file(str(tmp_path / "t.java")).imports == []
    assert [i.module for i in parse_file(str(tmp_path / "g.go")).imports] == ["fmt"]


def test_receiver_inheritance_resolves_base_not_unrelated_homonym(tmp_path: Path) -> None:
    graph = _build(
        tmp_path,
        {
            "a.py": (
                "class Base:\n    def target(self): pass\n"
                "class Beta:\n    def target(self): pass\n"
                "class Alpha(Base):\n    def run(self): self.target()\n"
            ),
            "A.java": (
                "class JBase { void target(){} }\nclass JBeta { void target(){} }\n"
                "class JAlpha extends JBase { void run(){ this.target(); super.target(); } }\n"
            ),
            "a.cs": (
                "class CBase { public void Target(){} }\nclass CBeta { public void Target(){} }\n"
                "class CAlpha : CBase { public void Run(){ base.Target(); this.Target(); } }\n"
            ),
        },
    )
    edges = set()
    for e in graph.edges:
        if e.get("type") == "calls":
            a = graph.nodes[e["from"]]
            b = graph.nodes[e["to"]]
            edges.add((a.get("name"), a.get("file"), b.get("qualname")))
    assert ("run", "a.py", "Base.target") in edges
    assert ("run", "a.py", "Beta.target") not in edges
    assert ("run", "A.java", "JBase.target") in edges
    assert ("run", "A.java", "JBeta.target") not in edges
    assert ("Run", "a.cs", "CBase.Target") in edges
    assert ("Run", "a.cs", "CBeta.Target") not in edges


def test_cpp_calls_in_methods_are_not_fake_declarations(tmp_path: Path) -> None:
    p = _write(
        tmp_path,
        "g.cpp",
        "class G {\n  void alpha() {\n    helper();\n  }\n  void beta() {\n    foo();\n  }\n};\n"
        "void helper(){}\nclass U { void A() {} void B() {} };\n",
    )
    pf = parse_file(str(p))
    names = [(f.qualname, f.line_start) for f in pf.functions]
    assert ("G::helper", 3) not in names
    assert ("G::foo", 6) not in names
    assert any(name == "helper" for name, _ in names)
    assert any(name.endswith("A") for name, _ in names)


class _FakeResult:
    def get_all(self):
        return []


class _FakeConn:
    def __init__(self) -> None:
        self.queries: list[str] = []
        self.closed = False

    def execute(self, query: str, *args, **kwargs):
        self.queries.append(query)
        return _FakeResult()

    def close(self) -> None:
        self.closed = True


def test_query_code_graph_clamps_and_injects_limit_safely(monkeypatch) -> None:
    conn = _FakeConn()
    monkeypatch.setattr(srv, "_get_ladybug", lambda: conn)
    # existing numeric LIMIT must be clamped (not materialize 999999 rows)
    asyncio.run(srv.query_code_graph("MATCH (n) RETURN n LIMIT 999999", limit=10))
    assert conn.queries[-1].strip().endswith("LIMIT 10")
    # LIMIT inside a comment/string must not suppress injection
    asyncio.run(srv.query_code_graph("MATCH (n) /* LIMIT 2 */ RETURN n // tail", limit=10))
    assert conn.queries[-1].rstrip().endswith("LIMIT 10")
    assert conn.queries[-1].splitlines()[0].endswith("// tail")
    asyncio.run(srv.query_code_graph("MATCH (n) WHERE n.name = 'LIMIT 2' RETURN n", limit=10))
    assert conn.queries[-1].rstrip().endswith("LIMIT 10")
    # non-literal LIMIT is rejected instead of producing invalid/duplicate LIMIT
    out = asyncio.run(srv.query_code_graph("MATCH (n) RETURN n LIMIT toInteger(5)", limit=10))
    assert "LIMIT must be an integer literal" in out


def test_read_file_secret_policy_expanded_and_requested_path_checked(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(tmp_path))
    allowed = _write(tmp_path, ".env.example", "EXAMPLE=1\n")
    notes = _write(tmp_path, "notes.txt", "ok\n")
    assert srv._read_denied(str(allowed), ".env.example") is False
    assert srv._read_denied(str(notes), "notes.txt") is False
    # requested symlink-style name .env pointing at notes must still be denied
    assert srv._read_denied(str(notes), ".env") is True
    for rel in (
        "prod.env.local", "app.env.production", "service-account-prod.json",
        "private.ppk", "app.p8", "keystore.jks", "terraform.tfstate",
        "config/ssl.pem.bak", ".kube/config", ".yarnrc.yml", "auth.json",
        ".GIT/config", ".DOCKER/config.json",
    ):
        p = _write(tmp_path, rel, "x")
        assert srv._read_denied(str(p), rel) is True, rel


def test_coverage_hash_ignores_junction_or_symlink_escape(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    outside = tmp_path / "outside"
    repo.mkdir()
    outside.mkdir()
    _write(repo, "a.py", "x = 1\n")
    _write(outside, "secret.py", "y = 2\n")
    link = repo / "linked"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        return  # symlink privilege unavailable; skip silently on this host
    before = source_tree_sha256(repo)
    (outside / "secret.py").write_text("y = 3\n", encoding="utf-8")
    assert source_tree_sha256(repo) == before


def test_mcp_install_jsonc_merge_uv_detection_and_containment(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.setattr("sys.executable", "/tmp/customcache/archive-v0/abc/bin/python")
    assert colmena_cli._mcp_launch()[0] == "uvx"
    cache = tmp_path / "mycache"
    monkeypatch.setenv("UV_CACHE_DIR", str(cache))
    monkeypatch.setattr("sys.executable", str(cache / "venv" / "bin" / "python"))
    assert colmena_cli._mcp_launch()[0] == "uvx"

    repo = tmp_path / "repo"
    repo.mkdir()
    jsonc = repo / "opencode.jsonc"
    jsonc.write_text(
        '{\n  // user comment\n  "mcp": {"servers": {"other": {"type": "remote", "url": "http://x"}}}\n}\n',
        encoding="utf-8",
    )
    args = SimpleNamespace(path=str(repo), full=False, write=True, client="opencode")
    assert colmena_cli.cmd_mcp_install(args) == 0
    merged = json.loads(jsonc.read_text(encoding="utf-8"))
    assert "other" in merged["mcp"]["servers"]
    assert "colmena" in merged["mcp"]["servers"]

    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    try:
        escaped = repo / "escaped.json"
        escaped.symlink_to(outside)
    except (OSError, NotImplementedError):
        escaped = None
    if escaped is not None:
        try:
            colmena_cli._safe_write_text(escaped, repo, "{}")
        except ValueError:
            pass
        else:
            raise AssertionError("symlink escape write was not rejected")
    try:
        colmena_cli._safe_write_text(repo / ".." / "escape.json", repo, "{}")
    except ValueError:
        pass
    else:
        raise AssertionError("parent traversal write was not rejected")


def test_windows_pytest_command_quotes_metacharacters() -> None:
    cmd = format_pytest_command(["tests/test_&calc.py", "tests/test | pipe.py"])
    if os.name == "nt":
        assert '"tests/test_&calc.py"' in cmd
        assert '"tests/test | pipe.py"' in cmd
    else:
        assert "'tests/test_&calc.py'" in cmd or "tests/test_&calc.py" in cmd
