"""Round-2 regressions: receiver-aware call resolution, C++ declarations,
config-cache invalidation, pytest command quoting, Cypher COPY/multi-statement."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

import app.mcp_server_full as srv
from core.cypher_guard import validate_readonly_cypher
from infra.code_intel.ast_parser import parse_file
from infra.code_intel.ontology_builder import (
    _read_cargo_names,
    _resolve_call_target,
    build_ontology,
)


def _fn_names(path: Path) -> list[str]:
    return [fn.name for fn in parse_file(str(path)).functions]


def test_self_receiver_resolves_to_own_class_method():
    nodes = {
        "caller": {"qualname": "Alpha.caller", "module": "m"},
        "beta_target": {"qualname": "Beta.target", "module": "m"},
        "alpha_target": {"qualname": "Alpha.target", "module": "m"},
    }
    fn_lookup = {"target": ["beta_target", "alpha_target"]}  # bare-name order favors Beta
    got = _resolve_call_target(
        "self.target", "a.py", "m", "caller", {}, fn_lookup, nodes,
    )
    assert got == "alpha_target"


def test_this_receiver_recorded_in_ts_calls(tmp_path: Path):
    src = tmp_path / "x.ts"
    src.write_text(
        "class Svc {\n  run() { this.helper(); }\n  helper() {}\n}\n",
        encoding="utf-8",
    )
    parsed = parse_file(str(src))
    run = next(fn for fn in parsed.functions if fn.name == "run")
    assert "this.helper" in run.calls


def test_cpp_header_declarations_extracted_without_call_false_positives(tmp_path: Path):
    src = tmp_path / "g.h"
    src.write_text(
        "class G {\npublic:\n  int declared();\n  virtual void pure() = 0;\n};\n"
        "int free_declared();\n"
        "inline int main_like() { return declared(); }\n",
        encoding="utf-8",
    )
    parsed = parse_file(str(src))
    names = [fn.name for fn in parsed.functions]
    assert "declared" in names
    assert "pure" in names
    assert "free_declared" in names
    assert "main_like" in names
    # the call inside main_like must not become a declaration node
    assert names.count("declared") == 1


def test_cargo_names_cache_invalidates_on_file_change(tmp_path: Path):
    cargo = tmp_path / "Cargo.toml"
    cargo.write_text('[package]\nname = "alpha"\n', encoding="utf-8")
    assert _read_cargo_names(cargo) == ("alpha",)
    cargo.write_text('[package]\nname = "beta-longer"\n', encoding="utf-8")
    st = cargo.stat()
    os.utime(cargo, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    time.sleep(0.01)
    assert _read_cargo_names(cargo) == ("beta-longer",)


def test_pytest_command_quotes_paths_with_spaces(tmp_path: Path):
    from infra.code_intel.test_selector import select_tests_for_changes

    (tmp_path / "pkg").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("def a_fn():\n    return 1\n", encoding="utf-8")
    (tmp_path / "tests" / "test_with space.py").write_text(
        "from pkg.a import a_fn\n\ndef test_a():\n    assert a_fn() == 1\n",
        encoding="utf-8",
    )
    graph = build_ontology(str(tmp_path))
    result = select_tests_for_changes(graph, ["pkg/a.py"])
    if os.name == "nt":
        assert '"tests/test_with space.py"' in result["pytest_command"]
    else:
        assert "'tests/test_with space.py'" in result["pytest_command"]


def test_uv_cache_detection_posix_paths(monkeypatch):
    from scripts.colmena_cli import _mcp_launch

    for fake_exe in (
        "/home/u/.cache/uv/archive-v0/abc/bin/python",
        "/home/u/Library/Caches/uv/archive-v0/abc/bin/python",
        r"C:\work\u\AppData\Local\uv\cache\archive-v0\abc\Scripts\python.exe",
    ):
        monkeypatch.setattr("sys.executable", fake_exe)
        command, args = _mcp_launch()
        assert command == "uvx", fake_exe
        assert args == ["--from", "colmena-graph-mcp", "colmena-graph-mcp"]


def test_ts_regex_literal_does_not_desync_masking(tmp_path: Path):
    src = tmp_path / "x.ts"
    src.write_text('const re = /"/;\nfunction realAfterRegex() {}\n', encoding="utf-8")
    assert "realAfterRegex" in _fn_names(src)


def test_ts_phantom_import_in_block_comment_ignored(tmp_path: Path):
    src = tmp_path / "x.ts"
    src.write_text(
        "/*\nimport { ghost } from './ghost';\n*/\nimport { real } from './real';\n",
        encoding="utf-8",
    )
    modules = [imp.module for imp in parse_file(str(src)).imports]
    assert modules == ["./real"]


def test_java_multiple_inline_methods_one_line(tmp_path: Path):
    src = tmp_path / "H.java"
    src.write_text("class H { void A() {} void B() {} }\n", encoding="utf-8")
    names = _fn_names(src)
    assert "A" in names and "B" in names


def test_cpp_inline_methods_and_receiver_and_var_init_filter(tmp_path: Path):
    src = tmp_path / "g.cpp"
    src.write_text(
        "class G { void alpha() {} void beta() { this->alpha(); } };\n"
        "int x(5);\n"
        "template <typename T> void tf(T);\n",
        encoding="utf-8",
    )
    parsed = parse_file(str(src))
    names = [fn.name for fn in parsed.functions]
    assert "alpha" in names and "beta" in names
    assert "x" not in names
    assert "tf" in names
    beta_fn = next(fn for fn in parsed.functions if fn.name == "beta")
    assert "this.alpha" in beta_fn.calls


def test_resolver_nested_explicit_and_super_receivers():
    nodes = {
        "caller": {"qualname": "Alpha.caller.inner", "module": "m"},
        "alpha_cls": {"type": "class", "qualname": "Alpha", "module": "m", "bases": ["Beta"]},
        "beta_cls": {"type": "class", "qualname": "Beta", "module": "m", "bases": []},
        "beta_target": {"qualname": "Beta.target", "module": "m"},
        "alpha_target": {"qualname": "Alpha.target", "module": "m"},
    }
    fn_lookup = {"target": ["beta_target", "alpha_target"]}
    assert _resolve_call_target("self.target", "a.py", "m", "caller", {}, fn_lookup, nodes) == "alpha_target"
    assert _resolve_call_target("Beta.target", "a.py", "m", "caller", {}, fn_lookup, nodes) == "beta_target"
    assert _resolve_call_target("super.target", "a.py", "m", "caller", {}, fn_lookup, nodes) == "beta_target"


def test_tsconfig_extends_cache_invalidates_on_base_change(tmp_path: Path):
    from infra.code_intel.ontology_builder import _load_ts_config

    (tmp_path / "base.json").write_text(
        '{"compilerOptions": {"baseUrl": "src-old"}}', encoding="utf-8"
    )
    (tmp_path / "tsconfig.json").write_text('{"extends": "./base.json"}', encoding="utf-8")
    first = _load_ts_config(str(tmp_path), "tsconfig.json")
    assert first["base_url"] == "src-old"
    base = tmp_path / "base.json"
    base.write_text('{"compilerOptions": {"baseUrl": "src-new-longer"}}', encoding="utf-8")
    st = base.stat()
    os.utime(base, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    second = _load_ts_config(str(tmp_path), "tsconfig.json")
    assert second["base_url"] == "src-new-longer"


@pytest.mark.asyncio
async def test_read_file_denies_expanded_secret_shapes(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / ".docker").mkdir(parents=True)
    (repo / "prod.env").write_text("TOKEN=x\n", encoding="utf-8")
    (repo / ".docker" / "config.json").write_text("{}\n", encoding="utf-8")
    (repo / "credentials.ini").write_text("[default]\n", encoding="utf-8")
    monkeypatch.setattr(srv, "_PROJECT_ROOT", str(repo))
    monkeypatch.delenv("COLMENA_ALLOW_SECRET_FILES", raising=False)
    for rel in ("prod.env", ".docker/config.json", "credentials.ini"):
        payload = json.loads(await srv.read_file(rel))
        assert "error" in payload, rel


def test_kotlin_nested_block_comment_imports(tmp_path: Path):
    src = tmp_path / "x.kt"
    src.write_text(
        "/* outer /* inner */ import ghost.X\nstill comment */\nimport real.Y\n",
        encoding="utf-8",
    )
    modules = [imp.module for imp in parse_file(str(src)).imports]
    assert modules == ["real.Y"]


def test_ts_nested_template_does_not_desync(tmp_path: Path):
    src = tmp_path / "x.ts"
    src.write_text(
        "const t = `a ${`/*`} b`;\nfunction realAfterNested() {}\n",
        encoding="utf-8",
    )
    assert "realAfterNested" in _fn_names(src)


def test_ts_import_inside_template_string_ignored(tmp_path: Path):
    src = tmp_path / "x.ts"
    src.write_text(
        "const s = `\nimport { g } from './ghost';\n`;\nimport { r } from './real';\n",
        encoding="utf-8",
    )
    modules = [imp.module for imp in parse_file(str(src)).imports]
    assert modules == ["./real"]


def test_java_annotated_method_extracted(tmp_path: Path):
    src = tmp_path / "H.java"
    src.write_text("class H { @Override void B() {} }\n", encoding="utf-8")
    assert "B" in _fn_names(src)


def test_ts_nested_function_one_line(tmp_path: Path):
    src = tmp_path / "x.ts"
    src.write_text("function outer() { function nestedFn() {} }\n", encoding="utf-8")
    names = _fn_names(src)
    assert "outer" in names and "nestedFn" in names


def test_cpp_multiple_decls_after_semicolons_and_string_var_init(tmp_path: Path):
    src = tmp_path / "g.cpp"
    src.write_text(
        "int alpha(); int beta(); int gamma();\nstd::string s(\"hi\");\n",
        encoding="utf-8",
    )
    names = _fn_names(src)
    assert "alpha" in names and "beta" in names and "gamma" in names
    assert "s" not in names


def test_resolver_base_and_suffix_explicit_receiver():
    nodes = {
        "caller": {"qualname": "Alpha.caller", "module": "m"},
        "alpha_cls": {"type": "class", "qualname": "Alpha", "module": "m", "bases": ["Beta"]},
        "outer_beta_target": {"qualname": "Outer.Beta.target", "module": "m"},
        "alpha_target": {"qualname": "Alpha.target", "module": "m"},
    }
    fn_lookup = {"target": ["alpha_target", "outer_beta_target"]}
    assert _resolve_call_target("base.target", "a.cs", "m", "caller", {}, fn_lookup, nodes) == "outer_beta_target"
    assert _resolve_call_target("Beta.target", "a.cs", "m", "caller", {}, fn_lookup, nodes) == "outer_beta_target"


def test_tsconfig_missing_base_created_later_invalidates(tmp_path: Path):
    from infra.code_intel.ontology_builder import _load_ts_config

    (tmp_path / "tsconfig.json").write_text('{"extends": "./base.json"}', encoding="utf-8")
    first = _load_ts_config(str(tmp_path), "tsconfig.json")
    assert first["base_url"] is None
    (tmp_path / "base.json").write_text(
        '{"compilerOptions": {"baseUrl": "src-later"}}', encoding="utf-8"
    )
    second = _load_ts_config(str(tmp_path), "tsconfig.json")
    assert second["base_url"] == "src-later"


def test_uv_detection_no_false_positive_on_uv_tools_path(monkeypatch):
    from scripts.colmena_cli import _mcp_launch

    monkeypatch.setattr("sys.executable", "/home/u/projects/uv-tools/project/bin/python")
    command, _args = _mcp_launch()
    assert command != "uvx"


def test_colmena_cli_version_flag(capsys):
    import scripts.colmena_cli as cli

    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--version"])
    assert excinfo.value.code == 0
    assert "colmena-graph-mcp" in capsys.readouterr().out


def test_ts_template_expression_braces_do_not_extend_function_range(tmp_path: Path):
    src = tmp_path / "template_braces.ts"
    src.write_text(
        "function a() { return `http://[${value}]`; }\n"
        "export function b(): number { return 1; }\n",
        encoding="utf-8",
    )
    pf = parse_file(str(src))
    funcs = {fn.name: fn for fn in pf.functions}
    assert funcs["a"].line_end == 1
    assert funcs["b"].line_end == 2
    assert "b" not in funcs["a"].calls


def test_cypher_guard_blocks_copy_and_multi_statement():
    assert validate_readonly_cypher(
        "MATCH (n) RETURN n; COPY (MATCH (n) RETURN n) TO 'x.csv'"
    ) is not None
    assert validate_readonly_cypher(
        "COPY (MATCH (n) RETURN n) TO 'x.csv'"
    ) is not None
    assert validate_readonly_cypher("MATCH (n) RETURN n LIMIT 5") is None
