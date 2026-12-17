"""Round-2 regressions: receiver-aware call resolution, C++ declarations,
config-cache invalidation, pytest command quoting, Cypher COPY/multi-statement."""

from __future__ import annotations

import os
import time
from pathlib import Path

from core.cypher_guard import validate_readonly_cypher
from infra.code_intel.ast_parser import parse_file
from infra.code_intel.ontology_builder import (
    _read_cargo_names,
    _resolve_call_target,
    build_ontology,
)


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
    assert "'tests/test_with space.py'" in result["pytest_command"]


def test_cypher_guard_blocks_copy_and_multi_statement():
    assert validate_readonly_cypher(
        "MATCH (n) RETURN n; COPY (MATCH (n) RETURN n) TO 'x.csv'"
    ) is not None
    assert validate_readonly_cypher(
        "COPY (MATCH (n) RETURN n) TO 'x.csv'"
    ) is not None
    assert validate_readonly_cypher("MATCH (n) RETURN n LIMIT 5") is None
