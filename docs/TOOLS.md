# Colmena MCP Tools

The server (`app/mcp_server_full.py`) exposes two profiles:

- **Curated (default): 14 high-signal tools** — optimized for reliable agent
  selection; every tool works in the base install without optional storage.
- **Full (`--full` / `COLMENA_MCP_FULL=1`): 19 tools** — adds 5 LadybugDB-backed
  graph/architecture tools for power users who install the `[storage]` extra and
  have an indexed graph.

The profile is enforced by `_CURATED_TOOLS` in `app/mcp_server_full.py`, by
`tests/test_mcp_profile.py`, and by `scripts/install_smoke.py` (which assert
exactly 14 curated and 19 full tools). Basic file-system tools such as regex
grep, glob listing, directory trees, and single-file parsing were intentionally
removed from the MCP surface: agent clients already provide native grep/glob
tools, and Colmena MCP focuses on graph/impact/context/test-selection tools
that those clients lack.

## Curated 14 tools (default)

| # | Tool | Inputs | Returns / behavior |
|---|---|---|---|
| 1 | `impact_analysis` | `symbol`, `max_depth=3` | Tiered blast radius v2: L1 direct callers/callees, L2 transitive, L3 hot/fragile, affected modules, risk level. |
| 2 | `impact_analysis_batch` | `symbols`, `max_depth=3` | Batch blast radius across multiple symbols in one call (useful for multi-symbol PRs/refactors). |
| 3 | `pack_context` | `seed_file`, `token_budget=3000`, `top_k=8`, `seed_token_budget=0` | Seed file + skeleton/signatures of impacted neighbors within budget; skips low-signal neighbors below `0.12 * top_score` by default. Includes `tokens_used`, `neighbor_tokens`, `neighbor_token_share`, `neighbors_included/skipped/filtered_by_score`. |
| 4 | `pr_risk_report` | `changed_files`, `use_git_diff=False`, `top_k=8`, `granularity="hunk"` | Risk gate report: `risk_level`, `risk_score`, `risk_factors`, `max_direct_importers`, `impacted_files`, `probable_cochanges` (strong weight >= 0.6), `suggested_cochanges` (weight >= 0.25 + confidence), `required_tests`, `test_reduction_pct`, coverage/status details. Fails closed with `UNKNOWN` when changed files are not indexed. |
| 5 | `select_tests` | `changed_files`, `max_depth=2`, `changed_lines=None`, `use_git_diff=False`, `granularity="hunk"` | Ranked minimal regression tests with reasons/confidence, `reduction_pct`, `fallback_full_suite`, runner-aware `pytest_command` (cargo/go/vitest/pytest), coverage freshness, and missing/unindexed file diagnostics. Optional dynamic coverage contexts. |
| 6 | `explain_symbol` | `symbol` | Definition, file/line, callers, callees, affected modules, ADR references when available. |
| 7 | `verify_claim` | `claim_type`, `target` | Deterministic evidence-backed audit of a claim. Supported: `no_callers`, `unused_symbol`, `has_callers`, `has_transitive_callers`, `no_transitive_callers`, `no_importers`, `symbol_exists`, `no_core_violation`; plus profile claims when profile data exists: `endpoint_exists`, `endpoint_callers`, `channel_exists`, `channel_publishers`, `channel_subscribers`, `schema_exists`, `schema_users`. Returns `CONFIRMED`/`REFUTED` + evidence. Targets are resolved by **leaf symbol name** (the documented form); qualified names (`Class.method`) may fail to resolve — see E10 in [`validation/v2/e10_verify_claim_external.json`](validation/v2/e10_verify_claim_external.json). |
| 8 | `search_code` | `query`, `limit=10` | Search functions, classes and files by name/docstring; JSON results with file/line/module; empty results return token/fuzzy `suggested: true` matches. |
| 9 | `read_file` | `path`, `offset=0`, `limit=100` | Read file lines; path is resolved relative to `COLMENA_TARGET_REPO` and must remain inside it (symlink/traversal safe). |
| 10 | `get_code_stats` | none | Node/edge/module/file totals and per-module counts (module identity from nearest Cargo.toml/go.mod/package.json for Rust/Go/TS). |
| 11 | `get_system_health` | none | Python version, server pid/start/commit, repo/data dir, ontology build status/counts, LadybugDB active path/node match/error. |
| 12 | `find_coverage_blindspots` | `min_importers=2`, `min_churn=2` | High-fan-in/high-churn files lacking in-process coverage, plus dead-code candidates; works in-memory from the graph + git history. |
| 13 | `find_hidden_coupling` | `min_count=2`, `min_weight=0.25` | Git co-change pairs with no AST edges (implicit coupling/architectural debt). |
| 14 | `trace_route` | `route`, `method=None`, `max_depth=2` | Trace an HTTP route from FastAPI/OpenAPI boundary profiles to handler, file callers and downstream call graph (profiles computed on demand); returns suggestions when not found. |

## Full profile extras (5)

Enable with `--full` or `COLMENA_MCP_FULL=1`. The full profile is the curated
14 plus these 5 LadybugDB-backed tools (they require `[storage]` plus an active
indexed database; in a base install they return a clean error):

- `find_circular_dependencies(max_depth=4)` — circular call chains.
- `query_code_graph(cypher, limit=50)` — read-only Cypher against active
  LadybugDB (guard-validated).
- `find_hot_functions(threshold=10, limit=20)` — high-complexity functions.
- `find_high_coupling_modules(min_files=5)` — modules with many dependent files.
- `get_dependency_chain(symbol, direction="upstream", limit=20)` — caller/callee
  trace.

## Why these 14 are curated

- The curated set covers the complete daily agent loop without duplicating
  tools the client already has:
  - **Discover:** `search_code`, `read_file`, `explain_symbol`, `trace_route`,
    `get_code_stats`, `get_system_health`.
  - **Understand impact:** `impact_analysis`, `impact_analysis_batch`,
    `pack_context`.
  - **Change safely:** `select_tests`, `pr_risk_report`, `verify_claim`.
  - **Architecture/test audit:** `find_coverage_blindspots`,
    `find_hidden_coupling`.
- All 14 work in the base install without `[storage]` or optional extras.
- Removed from the MCP surface in the profile trim: `grep_code` and
  `find_files` (use native client grep/glob), `get_file_info`, `dir_tree`,
  `get_project_tree` (native filesystem tools), `parse_file`,
  `get_graph_invariants`, `search_code_fulltext` (overlap/diagnostics), and
  `duckdb_query` (legacy analytics tool removed from the MCP surface).
- If you need `get_dependency_chain` or `query_code_graph` in a daily flow,
  start the server with `--full`.

## Output controls & optional features

- Every JSON-returning tool accepts `compact=true` (no indentation) and `max_tokens`
  (estimated as `ceil(chars/4)`; 0 disables, clamped 50-50000). Budgets drop
  low-ranked list items from the end of the largest lists first, then shorten long
  strings, and add a top-level `truncated` flag; JSON is never cut mid-document.
- `search_code(mode="semantic"|"hybrid")` requires the optional `[semantic]` extra
  (`fastembed`); default `lexical` mode works in the base install.
- Portable graph snapshots (`colmena snapshot create|inspect`) are loaded automatically
  by the server when fresh; stale or missing snapshots fall back to building.

## Tool safety and scoping

- All filesystem paths are resolved against `COLMENA_TARGET_REPO` and rejected
  if they escape the repo root.
- `query_code_graph` validates Cypher read-only clauses via
  `core/cypher_guard.py`.
- Static call resolution is approximate in cross-file TypeScript cases: the
  SCIP `zod` pilot found 67.0% of mapped call edges corroborated by type-aware
  references (96.1% same-file, 54.2% cross-file). Treat `impact_analysis`
  callers and `verify_claim` results as evidence tied to the indexed graph,
  not an independent type-resolved oracle.
- Git diffs use `--no-ext-diff --no-textconv`; symlinked files/directories are
  skipped by the indexer and `pack_context` re-checks paths.
- No network calls or LLM keys are required by any core tool.

See [`USAGE.md`](USAGE.md) for commands/MCP setup and [`VALIDATION.md`](VALIDATION.md)
for measured behavior and limitations.
