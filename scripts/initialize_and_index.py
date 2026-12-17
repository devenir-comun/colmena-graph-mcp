"""Initialize LadybugDB schema + index full code ontology via bulk CSV COPY.

Enforces core/structural_invariants.py as a pre-write gate before mutating LadybugDB.
The full index is staged into a fresh temporary DB and atomically published, so
COPY replaces the slow per-row MERGE path without corrupting an existing index.
"""
from __future__ import annotations

import csv
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import time
from typing import Any

_PACKAGE_ROOT = str(Path(__file__).resolve().parents[1])
sys.path.insert(0, _PACKAGE_ROOT)


def _nid(prefix: str, name: str) -> str:
    return hashlib.md5(f"{prefix}:{name}".encode()).hexdigest()[:12]


def _run_batched(conn, ops: list[tuple[str, dict]], batch_size: int = 250) -> int:
    """Execute write queries in explicit transactions (legacy MERGE path)."""
    executed = 0
    for start in range(0, len(ops), batch_size):
        chunk = ops[start : start + batch_size]
        conn.execute("BEGIN TRANSACTION")
        try:
            for query, params in chunk:
                conn.execute(query, params)
                executed += 1
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            # Fallback per-item within failed batch so one bad row doesn't drop the batch
            for query, params in chunk:
                try:
                    conn.execute(query, params)
                    executed += 1
                except Exception:
                    pass
    return executed


_NODE_TABLES: list[tuple[str, list[str]]] = [
    ("CodeModule", ["id", "name", "path", "language", "file_count", "created_at"]),
    (
        "CodeFile",
        [
            "id", "path", "name", "extension", "language", "loc", "module",
            "coverage_pct", "complexity", "created_at",
        ],
    ),
    (
        "CodeFunction",
        [
            "id", "name", "file_id", "line_start", "line_end", "complexity",
            "docstring", "module", "created_at",
        ],
    ),
    (
        "CodeClass",
        [
            "id", "name", "file_id", "line_start", "line_end", "bases", "methods",
            "module", "created_at",
        ],
    ),
]

_REL_TABLES: list[tuple[str, list[str]]] = [
    ("BELONGS_TO_MODULE", ["from", "to"]),
    ("CONTAINS_FUNCTION", ["from", "to"]),
    ("CONTAINS_CLASS", ["from", "to"]),
    ("FUNCTION_CALLS", ["from", "to", "call_count"]),
    ("IMPORTS_FILE", ["from", "to"]),
    ("DEPENDS_ON", ["from", "to", "weight"]),
]


def _extract_bulk_rows(
    graph: Any, now: float,
) -> tuple[dict[str, list[list[Any]]], dict[str, list[list[Any]]]]:
    """Flatten the ontology graph into rows matching LadybugDB table order."""
    modules: list[list[Any]] = []
    module_ids: set[str] = set()
    for om in graph.modules:
        mid = _nid("module", om.name)
        module_ids.add(mid)
        modules.append([
            mid, om.name, "", "python", int(om.file_count or 0), now,
        ])

    files: list[list[Any]] = []
    functions: list[list[Any]] = []
    classes: list[list[Any]] = []
    for nid, node in graph.nodes.items():
        ntype = node.get("type")
        if ntype == "file":
            files.append([
                nid,
                node.get("path", "") or "",
                node.get("name", "") or "",
                "",
                node.get("language", "python") or "python",
                int(node.get("loc", 0) or 0),
                node.get("module", "") or "",
                0.0,
                0.0,
                now,
            ])
        elif ntype == "function":
            functions.append([
                nid,
                node.get("name", "") or "",
                node.get("file_id", "") or "",
                int(node.get("line_start", 0) or 0),
                int(node.get("line_end", 0) or 0),
                float(node.get("complexity", 0.0) or 0.0),
                (node.get("docstring") or "")[:200],
                node.get("module", "") or "",
                now,
            ])
        elif ntype == "class":
            classes.append([
                nid,
                node.get("name", "") or "",
                node.get("file_id", "") or "",
                int(node.get("line_start", 0) or 0),
                int(node.get("line_end", 0) or 0),
                "",
                "",
                node.get("module", "") or "",
                now,
            ])

    node_rows = {
        "CodeModule": modules,
        "CodeFile": files,
        "CodeFunction": functions,
        "CodeClass": classes,
    }

    rel_rows: dict[str, list[list[Any]]] = {name: [] for name, _ in _REL_TABLES}
    seen: dict[str, set[tuple[str, str]]] = {name: set() for name, _ in _REL_TABLES}

    def add_rel(table: str, src: str, dst: str, extra: tuple[Any, ...] = ()) -> None:
        key = (src, dst)
        if key in seen[table]:
            return
        seen[table].add(key)
        rel_rows[table].append([src, dst, *extra])

    node_type = lambda nid: graph.nodes.get(nid, {}).get("type")  # noqa: E731
    for edge in graph.edges:
        etype = edge.get("type")
        src, dst = edge.get("from"), edge.get("to")
        if etype == "calls" and node_type(src) == "function" and node_type(dst) == "function":
            add_rel("FUNCTION_CALLS", src, dst, (1,))
        elif etype == "depends_on" and node_type(src) == "file" and dst in module_ids:
            add_rel("DEPENDS_ON", src, dst, (1.0,))
        elif etype == "imports_file" and node_type(src) == "file" and node_type(dst) == "file":
            add_rel("IMPORTS_FILE", src, dst)
        elif etype == "belongs_to_module" and node_type(src) == "file" and dst in module_ids:
            add_rel("BELONGS_TO_MODULE", src, dst)
        elif etype == "defined_in" and node_type(src) == "function" and node_type(dst) == "file":
            add_rel("CONTAINS_FUNCTION", dst, src)
        elif etype == "defined_in" and node_type(src) == "class" and node_type(dst) == "file":
            add_rel("CONTAINS_CLASS", dst, src)
    return node_rows, rel_rows


def _write_csv(path: Path, header: list[str], rows: list[list[Any]]) -> Path:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(header)
        for row in rows:
            writer.writerow(["" if value is None else str(value) for value in row])
    return path


def _copy_csv(conn: Any, table: str, csv_path: Path) -> None:
    quoted = csv_path.as_posix().replace("'", "''")
    conn.execute(f"COPY {table} FROM '{quoted}' (PARALLEL=FALSE, HEADER=TRUE)")


_BULK_BUFFER_POOL_BYTES = 64 * 1024 * 1024
_BULK_MAX_THREADS = 1


def _bulk_index_db(
    lb: Any,
    tmp_db_path: Path,
    node_rows: dict[str, list[list[Any]]],
    rel_rows: dict[str, list[list[Any]]],
) -> None:
    from infra.ladybug.schema_ddl import CORE_NODES, CORE_RELS

    headers = {name: columns for name, columns in (*_NODE_TABLES, *_REL_TABLES)}
    with tempfile.TemporaryDirectory(prefix="colmena_bulk_") as td:
        csv_dir = Path(td)
        # The default LadybugDB buffer pool is sized to ~80% of system RAM and
        # the default thread count can transiently allocate hundreds of MB
        # during COPY. A bounded pool with one writer thread cuts the measured
        # cold bulk-index peak from ~560 MB to ~140 MB on click and is faster.
        db = lb.Database(
            str(tmp_db_path),
            buffer_pool_size=_BULK_BUFFER_POOL_BYTES,
            max_num_threads=_BULK_MAX_THREADS,
        )
        conn = lb.Connection(db)
        try:
            for ddl in (*CORE_NODES, *CORE_RELS):
                try:
                    conn.execute(ddl)
                except Exception:
                    pass
            for table, _columns in (*_NODE_TABLES, *_REL_TABLES):
                rows = node_rows.get(table, rel_rows.get(table, []))
                if not rows:
                    continue
                csv_path = _write_csv(
                    csv_dir / f"{table.lower()}.csv", headers[table], rows
                )
                _copy_csv(conn, table, csv_path)
            conn.execute("CHECKPOINT")
        finally:
            conn.close()
            db.close()


def _cleanup_staged(tmp_path: Path) -> None:
    for candidate in tmp_path.parent.glob(tmp_path.name + "*"):
        try:
            candidate.unlink()
        except OSError:
            pass


def _publish_bulk_index(
    lb: Any,
    db_path: str,
    node_rows: dict[str, list[list[Any]]],
    rel_rows: dict[str, list[list[Any]]],
) -> None:
    target = Path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(
        f".{target.name}.{os.getpid()}.{time.time_ns()}.bulk.lbug"
    )
    try:
        _bulk_index_db(lb, tmp_path, node_rows, rel_rows)
        os.replace(tmp_path, target)
    except Exception:
        _cleanup_staged(tmp_path)
        raise
    _cleanup_staged(tmp_path)


def main(db_path: str = "data/core.lbug", root_dir: str = ".") -> None:
    import real_ladybug as lb
    from core.structural_invariants import validate_graph_invariants
    from infra.code_intel import build_ontology

    t0 = time.time()
    graph = build_ontology(root_dir)
    print(f"Ontology: {graph.node_count} nodes, {graph.edge_count} edges, {len(graph.modules)} modules")

    # Structural invariants gate before touching LadybugDB
    gate = validate_graph_invariants(graph.nodes, graph.edges)
    if not gate.passed:
        print(f"INVARIANT GATE FAILED ({len(gate.violations)} violations) — aborting DB write:")
        for v in gate.violations[:10]:
            print(f"  [{v.code}] {v.message}")
        sys.exit(1)
    print(f"Invariant gate PASSED ({gate.checked_nodes} nodes, {gate.checked_edges} edges)")

    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
    now = time.time()
    node_rows, rel_rows = _extract_bulk_rows(graph, now)
    n_done = sum(len(rows) for rows in node_rows.values())
    e_done = sum(len(rows) for rows in rel_rows.values())
    _publish_bulk_index(lb, db_path, node_rows, rel_rows)
    print(f"Indexed {n_done} nodes and {e_done} edges into {db_path} in {time.time() - t0:.2f}s")


if __name__ == "__main__":
    main()
