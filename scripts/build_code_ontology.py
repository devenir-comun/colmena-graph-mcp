"""Build code_ontology.duckdb para Colmena MCP usando el AST parser existente."""
import os
import sys
import time
from pathlib import Path



_PACKAGE_ROOT = str(Path(__file__).resolve().parents[1])
sys.path.insert(0, _PACKAGE_ROOT)

ROOT = "."
DB_PATH = "data/code_ontology.duckdb"


def main():
    try:
        import duckdb
    except ModuleNotFoundError as exc:  # optional [analytics] extra
        raise SystemExit(
            "duckdb is required for build_code_ontology; install colmena-graph-mcp[analytics]"
        ) from exc
    from infra.code_intel import build_ontology
    from infra.code_intel.ast_parser import parse_file

    print(f"Building ontology for {ROOT}...")
    t0 = time.time()
    graph = build_ontology(ROOT)
    dt = time.time() - t0
    print(f"Ontology: {graph.node_count} nodes, {graph.edge_count} edges, {len(graph.modules)} modules in {dt:.2f}s")

    # Create DuckDB database
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    con = duckdb.connect(DB_PATH, config={"enable_external_access": "false"})

    # Symbols table
    con.execute("CREATE TABLE symbols (kind VARCHAR, name VARCHAR, path VARCHAR, parent_class VARCHAR DEFAULT '')")
    for nid, node in graph.nodes.items():
        kind = node.get("type", "unknown")
        name = str(node.get("name", ""))[:200]
        path = str(node.get("file", node.get("path", "")))[:500]
        con.execute("INSERT INTO symbols VALUES (?, ?, ?, ?)",
                    (kind, name, path, ""))

    # Functions table
    con.execute("CREATE TABLE functions (id VARCHAR, name VARCHAR, module VARCHAR, file_path VARCHAR, line_start INTEGER, signature VARCHAR DEFAULT '')")
    for nid, node in graph.nodes.items():
        if node.get("type") == "function":
            con.execute("INSERT INTO functions VALUES (?, ?, ?, ?, ?, ?)",
                       (nid, str(node.get("name", ""))[:200],
                        str(node.get("module", ""))[:100],
                        str(node.get("file", ""))[:500],
                        node.get("line_start", 0),
                        str(node.get("docstring", ""))[:200]))

    # Files table
    con.execute("CREATE TABLE files (path VARCHAR, name VARCHAR, extension VARCHAR, line_count INTEGER)")
    for nid, node in graph.nodes.items():
        if node.get("type") == "file":
            con.execute("INSERT INTO files VALUES (?, ?, ?, ?)",
                       (str(node.get("path", ""))[:500],
                        str(node.get("name", ""))[:200],
                        ".py", node.get("loc", 0)))

    # Modules table
    con.execute("CREATE TABLE modules (name VARCHAR, file_count INTEGER, function_count INTEGER)")
    for m in graph.modules:
        con.execute("INSERT INTO modules VALUES (?, ?, ?)",
                   (m.name, m.file_count, m.function_count))

    # Function calls table (edges of type 'calls')
    con.execute("CREATE TABLE function_calls (caller_id VARCHAR, callee_id VARCHAR, call_count INTEGER DEFAULT 1)")
    for edge in graph.edges:
        if edge["type"] == "calls":
            con.execute("INSERT INTO function_calls VALUES (?, ?, ?)",
                       (edge["from"], edge["to"], 1))

    # Imports table
    con.execute("CREATE TABLE imports (caller_file VARCHAR, imported_name VARCHAR, alias VARCHAR DEFAULT '', import_type VARCHAR DEFAULT 'module')")
    for nid, node in graph.nodes.items():
        if node.get("type") == "file":
            file_path = str(node.get("path", ""))
            try:
                result = parse_file(file_path)
                for imp in result.imports[:50]:
                    con.execute("INSERT INTO imports VALUES (?, ?, ?, ?)",
                               (file_path[:500], imp.module[:200], "", "module"))
            except Exception:
                pass

    # Stats
    stats = [
        ("nodes", graph.node_count),
        ("edges", graph.edge_count),
        ("modules", len(graph.modules)),
        ("build_time_s", round(dt, 2)),
    ]
    con.execute("CREATE TABLE stats (metric VARCHAR, value DOUBLE)")
    for k, v in stats:
        con.execute("INSERT INTO stats VALUES (?, ?)", (k, float(v)))

    con.close()
    print(f"\nCreated {DB_PATH}")

    # Summary
    con = duckdb.connect(DB_PATH, read_only=True, config={"enable_external_access": "false"})
    for t in ["symbols", "functions", "files", "modules", "function_calls", "imports"]:
        c = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        print(f"  {t}: {c} rows")
    con.close()
    print(f"\nDone in {dt:.2f}s")


if __name__ == "__main__":
    main()
