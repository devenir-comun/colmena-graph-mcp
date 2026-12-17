# Security Policy

## Threat Model & Built-In Safeguards

Colmena exposes local code-intelligence tools to AI agents over MCP. Because LLM tool calls can be influenced by untrusted repository contents (prompt injection), the server enforces defense-in-depth boundaries in `core/` and `app/`:

1. **Read-Only MCP Code Graph (`app/mcp_server_full.py`):**
   - Opens LadybugDB snapshots strictly in `read_only=True` mode via `core.active`; the in-memory core requires no database at all.
   - Every Cypher query passed to `query_code_graph` is validated by [`core/cypher_guard.py`](core/cypher_guard.py), which blocks mutating clauses (`CREATE`, `MERGE`, `SET`, `DELETE`, `DETACH`, `DROP`, `ALTER`, `COPY`, `CALL`).
2. **Read-Only DuckDB Analytics (`core/sql_guard.py`):**
   - Every SQL query passed to `duckdb_query` (optional analytics extra) is validated by [`core/sql_guard.py`](core/sql_guard.py) (allow-list on first keyword + deny-list on file readers such as `read_text`, `read_csv`, `glob`, DDL/DML, `COPY`, `ATTACH`, `INSTALL`, `LOAD`, and multi-statement execution).
3. **Filesystem Containment:**
   - All filesystem tools (`read_file`, `grep_code`, `dir_tree`, `get_project_tree`, `find_files`, `get_file_info`) resolve paths against `_PROJECT_ROOT` and reject path traversal outside the target repository.
   - `infra/ladybug/blue_green.py` rejects `core.active` pointers that escape the data directory.
   - The Python indexer skips file/directory symlinks, and `pack_context` re-checks neighbor paths against the project root.
   - DuckDB connections used by `duckdb_query` are opened read-only with `enable_external_access=false` as defense-in-depth on top of `core/sql_guard.py`.
   - Git diffs used by `select_tests`/`pr_risk_report` pass `--no-ext-diff --no-textconv` so a target repository's config cannot execute external diff drivers.
4. **No Required External Services:**
   - The base install opens no network sockets and starts no daemons. Optional storage is local-file only (`<data-dir>/*.lbug` under the target repository: `.colmena/` after `colmena init`, otherwise `data/`).
   - The MCP server only reads the target repository selected by `COLMENA_TARGET_REPO` or `--path`; do not point it at untrusted directories if you also expose write-capable tools outside Colmena.

## Reporting a Vulnerability

If you discover a security issue (e.g., a Cypher/SQL guard bypass, path traversal, or credential leak):

- **Do not** open a public GitHub issue with exploit details.
- Report it privately via GitHub Security Advisories on this repository.
- Include a minimal reproduction test case; we aim to acknowledge reports within 72 hours.
