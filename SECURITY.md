# Security Policy

## Scope & Guarantees

Colmena MCP is designed to operate **local-first and read-only by default**:

- **Read-only file access:** `read_file` resolves paths against
  `COLMENA_TARGET_REPO` with `realpath` containment and rejects traversal and
  symlink escapes; it also denies secret-shaped files (`.env*` except
  templates, `.git/**`, key/credential files) and caps file size. Indexing
  skips symlinked files/directories and Windows junctions; `pack_context`
  re-checks neighbor paths against the repository root.
- **Read-only graph queries:** the optional `query_code_graph` tool (`--full`
  mode, LadybugDB `[storage]`) is validated by `core/cypher_guard.py` and blocks
  write/DDL/export clauses (including `COPY`) and multi-statement queries,
  on top of a read-only database handle. The curated 13-tool default profile
  does not require a database or optional extras.
- **Optional analytics (not an MCP tool):** the optional DuckDB export script
  (`scripts/build_code_ontology.py`) runs only fixed internal statements with
  parameterized inserts and opens DuckDB with external access disabled
  (`enable_external_access=false`). `core/sql_guard.py` exists for validating
  any future read-only SQL surface; no SQL tool is exposed over MCP today.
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
