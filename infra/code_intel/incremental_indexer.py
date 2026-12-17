"""Incremental per-file re-indexer for LadybugDB (core.lbug).

Re-parses a single changed file, validates structural invariants as a gate,
and atomically replaces that file's subgraph while restoring incoming relations.
"""

from __future__ import annotations

from collections import defaultdict
import os
import time
from typing import Any, Callable

try:
    import real_ladybug as lb
except ModuleNotFoundError:  # optional [storage] extra; only needed when re-indexing a DB
    lb = None  # type: ignore[assignment]

from core.structural_invariants import validate_graph_invariants
from infra.code_intel.ast_parser import parse_file
from infra.code_intel.ontology_builder import (
    _class_node_id,
    _function_node_id,
    _module_file_index_from_paths,
    _module_from_path,
    _node_id,
    _resolve_call_target,
    _resolve_file_dependencies,
    _symbol_qualname,
    canonicalize_edges,
)
from infra.ladybug.schema_ddl import CORE_NODES, CORE_RELS


def _make_execute(conn: Any) -> Callable[..., Any]:
    """Return a connection-bound executor that reuses prepared statements."""
    statements: dict[str, Any] = {}

    def execute(query: str, params: dict[str, Any] | None = None) -> Any:
        if params:
            statement = statements.get(query)
            if statement is None:
                statement = conn._prepare(query, {})
                statements[query] = statement
            return conn.execute(statement, params)
        return conn.execute(query)

    return execute


def _build_file_subgraph(
    file_path: str, root_dir: str,
) -> tuple[str, str, dict[str, dict], list[dict], list[tuple[str, str]], Any]:
    """Build local nodes/edges plus unresolved (caller_fid, callee_name) pairs."""
    abs_target = file_path if os.path.isabs(file_path) else os.path.join(root_dir, file_path)
    norm_path = os.path.abspath(abs_target).replace("\\", "/")
    norm_root = os.path.abspath(root_dir).replace("\\", "/")
    rel_path = os.path.relpath(norm_path, norm_root).replace("\\", "/")
    mod_name = _module_from_path(norm_path, norm_root)

    parsed = parse_file(norm_path)
    file_id = _node_id("file", rel_path)
    mod_id = _node_id("module", mod_name)

    nodes: dict[str, dict] = {
        mod_id: {"type": "module", "name": mod_name},
        file_id: {
            "type": "file",
            "name": rel_path,
            "path": norm_path,
            "language": parsed.language,
            "loc": parsed.loc,
            "module": mod_name,
        },
    }
    edges: list[dict] = [{"from": file_id, "to": mod_id, "type": "belongs_to_module"}]
    local_fn_map: dict[str, list[str]] = defaultdict(list)
    pending_calls: list[tuple[str, str]] = []

    for func in parsed.functions:
        fid = _function_node_id(rel_path, func)
        local_fn_map[func.name].append(fid)
        nodes[fid] = {
            "type": "function",
            "name": func.name,
            "qualname": _symbol_qualname(func),
            "file": rel_path,
            "file_id": file_id,
            "line_start": func.line_start,
            "line_end": func.line_end,
            "complexity": func.complexity,
            "docstring": (func.docstring or "")[:200],
            "module": mod_name,
        }
        edges.append({"from": fid, "to": file_id, "type": "defined_in"})

    for func in parsed.functions:
        fid = next(
            candidate
            for candidate in local_fn_map[func.name]
            if nodes[candidate].get("qualname") == _symbol_qualname(func)
        )
        for call_name in func.calls:
            if not call_name or call_name.startswith("_"):
                continue
            local_target = _resolve_call_target(
                call_name,
                file_id,
                mod_name,
                fid,
                {file_id: dict(local_fn_map)},
                dict(local_fn_map),
                nodes,
            )
            if local_target:
                edges.append({"from": fid, "to": local_target, "type": "calls"})
            else:
                pending_calls.append((fid, call_name))

    for cls in parsed.classes:
        cid = _class_node_id(rel_path, cls)
        nodes[cid] = {
            "type": "class",
            "name": cls.name,
            "qualname": _symbol_qualname(cls),
            "file": rel_path,
            "file_id": file_id,
            "line_start": cls.line_start,
            "line_end": cls.line_end,
            "module": mod_name,
        }
        edges.append({"from": cid, "to": file_id, "type": "defined_in"})

    return file_id, mod_name, nodes, canonicalize_edges(edges), pending_calls, parsed


def _project_files_and_modules(execute: Callable[..., Any]) -> tuple[dict[str, str], set[str]]:
    file_paths = {
        str(row[0]): str(row[1])
        for row in execute("MATCH (f:CodeFile) RETURN f.id, f.name").get_all()
    }
    modules = {
        str(row[0])
        for row in execute("MATCH (m:CodeModule) RETURN m.name").get_all()
    }
    return file_paths, modules


def _capture_incoming_relations(
    execute: Callable[..., Any], file_id: str, rel_path: str,
) -> tuple[list[dict[str, str]], list[str]]:
    """Capture relations detached with the old file so they can be re-resolved."""
    calls: list[dict[str, str]] = []
    try:
        rows = execute(
            "MATCH (f:CodeFile)-[:CONTAINS_FUNCTION]->(callee:CodeFunction) "
            "WHERE f.id = $fid OR f.name = $rel "
            "MATCH (caller:CodeFunction)-[:FUNCTION_CALLS]->(callee) "
            "RETURN caller.id, caller.module, caller.file_id, callee.id, callee.name",
            {"fid": file_id, "rel": rel_path},
        ).get_all()
        for caller_id, caller_module, caller_file_id, callee_id, callee_name in rows:
            if str(caller_file_id or "") != file_id:
                calls.append({
                    "caller_id": str(caller_id),
                    "caller_module": str(caller_module or ""),
                    "caller_file_id": str(caller_file_id or ""),
                    # Keep the exact edge identity: name-only replay can re-point the
                    # edge when several files define the same bare function name.
                    "callee_id": str(callee_id or ""),
                    "callee_name": str(callee_name),
                })
    except Exception:
        calls = []

    try:
        imports = [
            str(row[0])
            for row in execute(
                "MATCH (importer:CodeFile)-[:IMPORTS_FILE]->(f:CodeFile) "
                "WHERE f.id = $fid OR f.name = $rel RETURN importer.id",
                {"fid": file_id, "rel": rel_path},
            ).get_all()
        ]
    except Exception:
        imports = []
    return calls, imports


def _function_lookups(
    execute: Callable[..., Any], local_nodes: dict[str, dict],
) -> tuple[dict[str, dict], dict[str, dict[str, list[str]]], dict[str, list[str]]]:
    """Build deterministic call-resolution indexes from current DB state."""
    nodes: dict[str, dict] = {}
    file_fn_lookup: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    fn_lookup: dict[str, list[str]] = defaultdict(list)
    rows = execute(
        "MATCH (f:CodeFile)-[:CONTAINS_FUNCTION]->(fn:CodeFunction) "
        "RETURN fn.id, fn.name, fn.module, fn.file_id, f.name, fn.line_start"
    ).get_all()
    # Order by repo-relative path (not absolute f.path) so the candidate tie-break
    # winner is independent of where the workspace happens to live on disk.
    rows.sort(key=lambda row: (str(row[4] or ""), int(row[5] or 0), str(row[0])))
    node_order: dict[str, tuple[str, int, str]] = {}
    for fid, name, module, file_id, rel_path, line_start in rows:
        key = str(fid)
        nodes[key] = {
            "type": "function",
            "name": str(name),
            "module": str(module or ""),
            "file_id": str(file_id or ""),
        }
        file_fn_lookup[str(file_id or "")][str(name)].append(key)
        fn_lookup[str(name)].append(key)
        node_order[key] = (str(rel_path or ""), int(line_start or 0), key)

    # Merge the just-written local functions explicitly: a read inside the same
    # transaction may not observe recreated rows yet (LadybugDB MVCC), which used
    # to make local call resolution silently fall back to another same-name file.
    for nid, node in local_nodes.items():
        if node.get("type") != "function":
            continue
        key = str(nid)
        if key not in nodes:
            name = str(node.get("name", ""))
            file_id = str(node.get("file_id", ""))
            rel_path = str(node.get("file", ""))
            nodes[key] = {
                "type": "function",
                "name": name,
                "module": str(node.get("module", "")),
                "file_id": file_id,
            }
            file_fn_lookup[file_id][name].append(key)
            fn_lookup[name].append(key)
            node_order[key] = (rel_path, int(node.get("line_start", 0) or 0), key)
        nodes[key]["qualname"] = node.get("qualname", "")

    for ids in fn_lookup.values():
        ids.sort(key=lambda fid: node_order.get(fid, ("", 0, fid)))
    for by_name in file_fn_lookup.values():
        for ids in by_name.values():
            ids.sort(key=lambda fid: node_order.get(fid, ("", 0, fid)))
    return nodes, {key: dict(value) for key, value in file_fn_lookup.items()}, dict(fn_lookup)


def _upsert_nodes(execute: Callable[..., Any], nodes: dict[str, dict], now: float) -> tuple[int, int]:
    fn_count = 0
    cls_count = 0
    for nid, node in nodes.items():
        ntype = node["type"]
        if ntype == "module":
            execute(
                "MERGE (m:CodeModule {id: $id}) "
                "ON CREATE SET m.name=$name, m.file_count=1, m.created_at=$ts",
                {"id": nid, "name": node["name"], "ts": now},
            )
        elif ntype == "file":
            execute(
                "MERGE (f:CodeFile {id: $id}) "
                "ON CREATE SET f.name=$name, f.path=$path, f.language=$lang, "
                "f.loc=$loc, f.module=$mod, f.created_at=$ts "
                "ON MATCH SET f.name=$name, f.path=$path, f.loc=$loc, f.module=$mod",
                {
                    "id": nid,
                    "name": node["name"],
                    "path": node["path"],
                    "lang": node["language"],
                    "loc": int(node["loc"]),
                    "mod": node["module"],
                    "ts": now,
                },
            )
        elif ntype == "function":
            fn_count += 1
            execute(
                "MERGE (fn:CodeFunction {id: $id}) "
                "ON CREATE SET fn.name=$name, fn.file_id=$file_id, fn.line_start=$ls, "
                "fn.line_end=$le, fn.complexity=$cx, fn.docstring=$doc, "
                "fn.module=$mod, fn.created_at=$ts "
                "ON MATCH SET fn.name=$name, fn.file_id=$file_id, fn.line_start=$ls, "
                "fn.line_end=$le, fn.complexity=$cx, fn.docstring=$doc, fn.module=$mod",
                {
                    "id": nid,
                    "name": node["name"],
                    "file_id": node["file_id"],
                    "ls": int(node["line_start"]),
                    "le": int(node["line_end"]),
                    "cx": float(node["complexity"]),
                    "doc": node["docstring"],
                    "mod": node["module"],
                    "ts": now,
                },
            )
        elif ntype == "class":
            cls_count += 1
            execute(
                "MERGE (c:CodeClass {id: $id}) "
                "ON CREATE SET c.name=$name, c.file_id=$file_id, c.line_start=$ls, "
                "c.line_end=$le, c.module=$mod, c.created_at=$ts "
                "ON MATCH SET c.name=$name, c.file_id=$file_id, c.line_start=$ls, c.line_end=$le",
                {
                    "id": nid,
                    "name": node["name"],
                    "file_id": node["file_id"],
                    "ls": int(node["line_start"]),
                    "le": int(node["line_end"]),
                    "mod": node["module"],
                    "ts": now,
                },
            )
    return fn_count, cls_count


def _write_local_edges(execute: Callable[..., Any], nodes: dict[str, dict], edges: list[dict]) -> int:
    edge_count = 0
    for edge in edges:
        etype = edge["type"]
        src, dst = edge["from"], edge["to"]
        if etype == "belongs_to_module":
            execute(
                "MATCH (a:CodeFile {id: $src}), (b:CodeModule {id: $dst}) "
                "MERGE (a)-[:BELONGS_TO_MODULE]->(b)",
                {"src": src, "dst": dst},
            )
        elif etype == "depends_on":
            execute(
                "MATCH (a:CodeFile {id: $src}), (b:CodeModule {id: $dst}) "
                "MERGE (a)-[:DEPENDS_ON]->(b)",
                {"src": src, "dst": dst},
            )
        elif etype == "imports_file":
            execute(
                "MATCH (a:CodeFile {id: $src}), (b:CodeFile {id: $dst}) "
                "MERGE (a)-[:IMPORTS_FILE]->(b)",
                {"src": src, "dst": dst},
            )
        elif etype == "defined_in":
            src_type = nodes[src]["type"]
            if src_type == "function":
                execute(
                    "MATCH (a:CodeFile {id: $dst}), (b:CodeFunction {id: $src}) "
                    "MERGE (a)-[:CONTAINS_FUNCTION]->(b)",
                    {"src": src, "dst": dst},
                )
            elif src_type == "class":
                execute(
                    "MATCH (a:CodeFile {id: $dst}), (b:CodeClass {id: $src}) "
                    "MERGE (a)-[:CONTAINS_CLASS]->(b)",
                    {"src": src, "dst": dst},
                )
            else:
                continue
        elif etype == "calls":
            execute(
                "MATCH (a:CodeFunction {id: $src}), (b:CodeFunction {id: $dst}) "
                "MERGE (a)-[:FUNCTION_CALLS]->(b)",
                {"src": src, "dst": dst},
            )
        else:
            continue
        edge_count += 1
    return edge_count


def reindex_file(
    file_path: str,
    root_dir: str = ".",
    db_path: str = "data/core.lbug",
) -> dict:
    """Incrementally re-index one file with invariant gating and relation restoration."""
    t0 = time.time()
    file_id, mod_name, nodes, edges, pending_calls, parsed = _build_file_subgraph(file_path, root_dir)
    rel_path = nodes[file_id]["name"]

    if lb is None:
        raise ModuleNotFoundError(
            "real_ladybug is required for incremental indexing; install colmena-graph-mcp[storage]",
            name="real_ladybug",
        )
    db = lb.Database(db_path)
    conn = lb.Connection(db)
    execute = _make_execute(conn)
    try:
        for ddl in (*CORE_NODES, *CORE_RELS):
            try:
                execute(ddl)
            except Exception:
                pass

        file_paths, project_modules = _project_files_and_modules(execute)
        file_paths[file_id] = rel_path
        project_modules.add(mod_name)
        deps = [(imp.module, list(imp.names), bool(imp.is_relative)) for imp in parsed.imports]
        import_targets, module_targets = _resolve_file_dependencies(
            file_id,
            rel_path,
            deps,
            _module_file_index_from_paths(file_paths),
            project_modules,
            file_paths=file_paths,
            root_dir=root_dir,
        )
        for dep_name in module_targets:
            dep_id = _node_id("module", dep_name)
            nodes.setdefault(dep_id, {"type": "module", "name": dep_name})
            edges.append({"from": file_id, "to": dep_id, "type": "depends_on"})
        edges.extend(
            {"from": file_id, "to": target, "type": "imports_file"}
            for target in import_targets
        )
        edges = canonicalize_edges(edges)

        gate_edges = [edge for edge in edges if edge["type"] != "imports_file"]
        gate = validate_graph_invariants(nodes, gate_edges)
        if not gate.passed:
            return {
                "file": file_path,
                "gate_passed": False,
                "violations": [
                    {"code": v.code, "severity": v.severity, "message": v.message}
                    for v in gate.violations
                ],
                "elapsed_ms": round((time.time() - t0) * 1000, 2),
            }

        incoming_calls, incoming_imports = _capture_incoming_relations(execute, file_id, rel_path)
        now = time.time()
        execute("BEGIN TRANSACTION")
        try:
            execute(
                "MATCH (f:CodeFile)-[:CONTAINS_FUNCTION]->(fn:CodeFunction) "
                "WHERE f.id = $fid OR f.name = $rel DETACH DELETE fn",
                {"fid": file_id, "rel": rel_path},
            )
            execute(
                "MATCH (f:CodeFile)-[:CONTAINS_CLASS]->(c:CodeClass) "
                "WHERE f.id = $fid OR f.name = $rel DETACH DELETE c",
                {"fid": file_id, "rel": rel_path},
            )
            execute(
                "MATCH (f:CodeFile) WHERE f.id = $fid OR f.name = $rel DETACH DELETE f",
                {"fid": file_id, "rel": rel_path},
            )

            fn_count, cls_count = _upsert_nodes(execute, nodes, now)
            edge_count = _write_local_edges(execute, nodes, edges)

            for importer_id in incoming_imports:
                execute(
                    "MATCH (a:CodeFile {id: $src}), (b:CodeFile {id: $dst}) "
                    "MERGE (a)-[:IMPORTS_FILE]->(b)",
                    {"src": importer_id, "dst": file_id},
                )
                edge_count += 1

            fn_nodes, file_fn_lookup, fn_lookup = _function_lookups(execute, nodes)
            resolved_calls: set[tuple[str, str]] = set()
            for caller_fid, callee_name in pending_calls:
                target_id = _resolve_call_target(
                    callee_name, file_id, mod_name, caller_fid,
                    file_fn_lookup, fn_lookup, fn_nodes,
                )
                if target_id:
                    resolved_calls.add((caller_fid, target_id))

            restored_calls = 0
            for incoming in incoming_calls:
                caller_id = incoming["caller_id"]
                if caller_id not in fn_nodes:
                    continue
                # Prefer the exact callee id captured before the swap; fall back to
                # name resolution only when that function disappeared in this edit.
                callee_id = str(incoming.get("callee_id") or "")
                if callee_id and callee_id in fn_nodes:
                    target_id = callee_id
                else:
                    target_id = _resolve_call_target(
                        incoming["callee_name"],
                        incoming["caller_file_id"],
                        incoming["caller_module"],
                        caller_id,
                        file_fn_lookup,
                        fn_lookup,
                        fn_nodes,
                    )
                if target_id:
                    resolved_calls.add((caller_id, target_id))
                    restored_calls += 1

            for caller_id, target_id in sorted(resolved_calls):
                execute(
                    "MATCH (a:CodeFunction {id: $src}), (b:CodeFunction {id: $dst}) "
                    "MERGE (a)-[:FUNCTION_CALLS]->(b)",
                    {"src": caller_id, "dst": target_id},
                )
                edge_count += 1

            execute("COMMIT")
        except Exception:
            try:
                execute("ROLLBACK")
            except Exception:
                pass
            raise

        return {
            "file": rel_path,
            "gate_passed": True,
            "functions_indexed": fn_count,
            "classes_indexed": cls_count,
            "edges_indexed": edge_count,
            "imports_indexed": len(import_targets),
            "incoming_calls_restored": restored_calls,
            "incoming_imports_restored": len(incoming_imports),
            "elapsed_ms": round((time.time() - t0) * 1000, 2),
        }
    finally:
        conn.close()
        db.close()
