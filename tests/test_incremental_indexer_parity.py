"""Regression tests for incremental reindex edge identity and deterministic resolution."""

from __future__ import annotations

from pathlib import Path

import real_ladybug as lb

from infra.code_intel.incremental_indexer import _function_lookups, reindex_file
from infra.ladybug.schema_ddl import CORE_NODES, CORE_RELS
from scripts.initialize_and_index import main as full_index


def test_function_lookups_orders_name_collisions_by_repo_relative_name(tmp_path: Path):
    """Candidate ordering must use repo-relative f.name, not absolute f.path.

    The two synthetic absolute paths sort opposite to the repo-relative names.
    Sorting by workspace path makes the tie-break winner depend on where the
    checkout lives; sorting by f.name reproduces the ontology walk order.
    """
    db_path = tmp_path / "lookup.lbug"
    db = lb.Database(str(db_path))
    conn = lb.Connection(db)
    try:
        for ddl in (*CORE_NODES, *CORE_RELS):
            conn.execute(ddl)
        conn.execute(
            "CREATE (:CodeFile {id: 'f_b', name: 'b/pkg.py', path: 'C:/workspace/b/pkg.py'})"
        )
        conn.execute(
            "CREATE (:CodeFile {id: 'f_a', name: 'a/pkg.py', path: 'D:/workspace/a/pkg.py'})"
        )
        conn.execute(
            "CREATE (:CodeFunction {id: 'fn_b', name: 'run', module: 'b', "
            "file_id: 'f_b', line_start: 1})"
        )
        conn.execute(
            "CREATE (:CodeFunction {id: 'fn_a', name: 'run', module: 'a', "
            "file_id: 'f_a', line_start: 1})"
        )
        conn.execute(
            "MATCH (f:CodeFile {id: 'f_b'}), (fn:CodeFunction {id: 'fn_b'}) "
            "CREATE (f)-[:CONTAINS_FUNCTION]->(fn)"
        )
        conn.execute(
            "MATCH (f:CodeFile {id: 'f_a'}), (fn:CodeFunction {id: 'fn_a'}) "
            "CREATE (f)-[:CONTAINS_FUNCTION]->(fn)"
        )
        _nodes, _file_lookup, fn_lookup = _function_lookups(conn.execute, {})
    finally:
        conn.close()
        db.close()

    assert fn_lookup["run"] == ["fn_a", "fn_b"]


def test_function_lookups_merges_local_nodes_not_yet_visible_in_transaction(tmp_path: Path):
    """Recreated local functions must be resolvable even if a same-txn read misses them."""

    class _FakeResult:
        def get_all(self):
            return [("fake_run", "run", "aaa", "fake_file", "aaa/early.py", 1)]

    def _fake_execute(query, params=None):
        return _FakeResult()

    local_nodes = {
        "local_run": {
            "type": "function",
            "name": "run",
            "module": "app",
            "file_id": "local_file",
            "file": "app/a.py",
            "line_start": 1,
        }
    }
    nodes, file_lookup, fn_lookup = _function_lookups(_fake_execute, local_nodes)

    assert "local_run" in nodes
    assert file_lookup["local_file"]["run"] == ["local_run"]
    # Repo-relative order: aaa/early.py (fake_run) sorts before app/a.py (local_run).
    assert fn_lookup["run"] == ["fake_run", "local_run"]


def test_reindex_replays_captured_callee_id_under_name_collision(tmp_path: Path):
    """An unrelated call edge must keep its exact callee id across a reindex.

    A competing `run` definition sorted before the real callee is inserted into
    the DB; without replaying the captured callee id, name-only re-resolution
    re-points the caller's edge to the competing function.
    """
    repo = tmp_path / "repo"
    (repo / "app").mkdir(parents=True)
    (repo / "infra").mkdir()
    target_file = repo / "app" / "a.py"
    target_file.write_text("def run():\n    return 1\n", encoding="utf-8")
    (repo / "infra" / "caller.py").write_text(
        "def go():\n    return run()\n", encoding="utf-8"
    )
    db_path = tmp_path / "core.lbug"
    full_index(db_path=str(db_path), root_dir=str(repo))

    db = lb.Database(str(db_path))
    conn = lb.Connection(db)
    try:
        before = conn.execute(
            "MATCH (caller:CodeFunction {name: 'go'})-[:FUNCTION_CALLS]->(callee:CodeFunction) "
            "RETURN caller.id, callee.id"
        ).get_all()
        assert len(before) == 1
        caller_id, callee_id = str(before[0][0]), str(before[0][1])

        # Competing bare-name definition under aaa/ (sorts before app/ in both
        # repo-relative and absolute path order); it has no real source file.
        conn.execute(
            "CREATE (:CodeFile {id: 'fake_file', name: 'aaa/early.py', path: $path})",
            {"path": str(repo / "aaa" / "early.py").replace("\\", "/")},
        )
        conn.execute(
            "CREATE (:CodeFunction {id: 'fake_run', name: 'run', module: 'aaa', "
            "file_id: 'fake_file', line_start: 1})"
        )
        conn.execute(
            "MATCH (f:CodeFile {id: 'fake_file'}), (fn:CodeFunction {id: 'fake_run'}) "
            "CREATE (f)-[:CONTAINS_FUNCTION]->(fn)"
        )
    finally:
        conn.close()
        db.close()

    target_file.write_text(
        "def run():\n    return 2\n\ndef extra():\n    return 3\n", encoding="utf-8"
    )
    result = reindex_file(str(target_file), root_dir=str(repo), db_path=str(db_path))
    assert result["gate_passed"] is True
    assert result["incoming_calls_restored"] == 1

    db = lb.Database(str(db_path), read_only=True)
    conn = lb.Connection(db)
    try:
        after = conn.execute(
            "MATCH (caller:CodeFunction {name: 'go'})-[:FUNCTION_CALLS]->(callee:CodeFunction) "
            "RETURN caller.id, callee.id"
        ).get_all()
    finally:
        conn.close()
        db.close()

    assert [tuple(row) for row in after] == [(caller_id, callee_id)]


def test_full_index_bulk_copy_matches_graph_and_replaces_existing_db(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "core").mkdir(parents=True)
    (repo / "core" / "math.py").write_text(
        '"""Math helpers."""\n\n'
        'class Calculator:\n'
        '    """Doc with "quotes" and, commas."""\n'
        '    def add(self, a: int, b: int) -> int:\n'
        '        return a + b\n',
        encoding="utf-8",
    )
    (repo / "app.py").write_text(
        "from core.math import Calculator\n\n"
        "def run():\n"
        "    return Calculator().add(1, 2)\n",
        encoding="utf-8",
    )
    db_path = tmp_path / "out" / "core.lbug"
    full_index(db_path=str(db_path), root_dir=str(repo))

    assert db_path.is_file()
    assert not list(db_path.parent.glob("*.bulk.lbug*"))
    assert not list(db_path.parent.glob(".*.bulk.lbug*"))

    db = lb.Database(str(db_path), read_only=True)
    conn = lb.Connection(db)
    try:
        assert conn.execute("MATCH (n) RETURN count(n)").get_all()[0][0] == 7
        assert conn.execute("MATCH ()-[r]->() RETURN count(r)").get_all()[0][0] == 8
        assert conn.execute("MATCH (f:CodeFile) RETURN count(f)").get_all()[0][0] == 2
        assert conn.execute("MATCH (m:CodeModule) RETURN count(m)").get_all()[0][0] == 2
        assert conn.execute("MATCH (f:CodeFunction) RETURN count(f)").get_all()[0][0] == 2
        assert conn.execute("MATCH (c:CodeClass) RETURN count(c)").get_all()[0][0] == 1
        assert conn.execute(
            "MATCH (a:CodeFunction {name: 'run'})-[:FUNCTION_CALLS]->(b:CodeFunction {name: 'add'}) "
            "RETURN count(*)"
        ).get_all()[0][0] == 1
        assert conn.execute(
            "MATCH (a:CodeFile {name: 'app.py'})-[:IMPORTS_FILE]->(b:CodeFile {name: 'core/math.py'}) "
            "RETURN count(*)"
        ).get_all()[0][0] == 1
        rows = conn.execute(
            "MATCH (c:CodeClass {name: 'Calculator'}) RETURN c.module, c.line_start, c.line_end"
        ).get_all()
        assert rows == [["core", 3, 6]]
    finally:
        conn.close()
        db.close()

    # Re-indexing into an existing path atomically replaces stale content.
    (repo / "core" / "math.py").unlink()
    full_index(db_path=str(db_path), root_dir=str(repo))
    db = lb.Database(str(db_path), read_only=True)
    conn = lb.Connection(db)
    try:
        assert conn.execute("MATCH (f:CodeFile) RETURN f.name").get_all() == [["app.py"]]
    finally:
        conn.close()
        db.close()
