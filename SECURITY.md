# Security Policy

## Scope & Guarantees

Colmena MCP is designed to operate **local-first and read-only by default**:

- **Read-only file access:** `read_file` resolves paths against
  `COLMENA_TARGET_REPO` with `realpath` containment and rejects traversal and
  symlink escapes. Indexing skips symlinked files/directories; `pack_context`
  re-checks neighbor paths against the repository root.
- **Read-only graph queries:** the optional `query_code_graph` tool (`--full`
  mode, LadybugDB `[storage]`) is validated by `core/cypher_guard.py` and blocks
  write/DDL/export clauses and multi-statement queries. The curated 13-tool
  default profile does not require a database or optional extras.
- **Optional analytics (not an MCP tool):** the optional DuckDB export script
  uses `core/sql_guard.py` for read-only SQL validation and opens DuckDB
  connections with external access disabled (`enable_external_access=false`).
  No SQL tool is exposed over MCP.
- **Git safety:** `select_tests`, `pr_risk_report`, and coverage-drift helpers
  run `git diff` with `--no-ext-diff --no-textconv` and validated commit
  references so a target repository cannot execute configured diff drivers.
- **No required external services:** the base install opens no network sockets,
  sends no telemetry, and needs no LLM APIs. Optional storage is local-file
  only (`<data-dir>/*.lbug` inside the target repository: `.colmena/` after
  `colmena init`, otherwise `data/`).

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities
(path traversal, Cypher guard bypass, command/diff-driver injection, credential
exposure).

Use GitHub's **Private Vulnerability Reporting** (Security tab → Report a
vulnerability) on this repository. Include a minimal reproduction and affected
version; we aim to acknowledge reports within 72 hours. Do not include live
secrets or credentials in reports.
