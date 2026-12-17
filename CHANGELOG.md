# Changelog

## 0.4.0 — 2026-12-17

- **`trace_route` MCP tool:** new curated tool (14 curated / 19 full) that maps
  FastAPI/OpenAPI routes to handler, file/frontend callers and downstream call
  chain, extracting boundary profiles on demand when `colmena profile` was not
  run; returns ranked endpoint suggestions when the route is not found.
- **Uniform output controls:** every JSON-returning MCP tool accepts
  `compact=true` (no whitespace) and `max_tokens` (ceil(chars/4) estimate,
  clamped 50-50000). Budgets drop low-ranked list items from the end of the
  largest lists first, then shorten long strings, and add a top-level
  `truncated` flag without cutting JSON mid-document.
- **Optional local semantic search (`[semantic]` extra):** `search_code`
  now supports `mode="lexical"|"semantic"|"hybrid"`; `semantic`/`hybrid` use
  `fastembed` ONNX embeddings with cosine ranking and RRF fusion, cached as
  gzip JSON under `<data-dir>/semantic/`. Base install still has only
  `pydantic` + `structlog` and returns an install hint when the extra is
  absent; CLI `colmena search --mode` matches. `mcp` stays in dev/bench only.
- **Portable graph snapshots:** `colmena snapshot create|inspect` and a
  gzip-JSON snapshot format with source provenance (`git_head`,
  `source_signature`, stats). Base-only `colmena index` writes
  `<data-dir>/graph.snapshot.json.gz`; the MCP server loads it automatically
  when fresh (or `COLMENA_GRAPH_SNAPSHOT`), ignoring stale snapshots and
  rebuilding instead; `get_system_health` reports `ontology_source`.
- **Honest head-to-head benchmark vs @sdsrs/code-graph v0.205.0:**
  `scripts/benchmark_code_graph_mcp.py` measures cold index/artifact size,
  MCP schema tokens, impact/call-graph queries and graph-based test selection
  on `click`/`zod`/`gin`/`axum`; raw JSON in `docs/validation/` and summary in
  `docs/VALIDATION.md` (including where the competitor is faster/better).
- **Docs/tests:** counts, tool inventory, security notes, smoke handshakes
  (14 curated / 19 full), semantic/snapshot tests and validation updated.

## 0.3.0 ? 2026-12-17## 0.3.0 — 2026-12-17

- **Dependency-light MCP runtime:** replaced the runtime `mcp` SDK dependency
  with a small stdio JSON-RPC 2.0 runtime (`app/mcp_runtime.py`) that uses
  pydantic for tool schemas/validation. The base dependency tree drops from 29
  packages (30 installed including the project) to **6** (`pydantic`,
  `structlog` + 4 small transitive deps), removing
  cryptography, pyjwt, starlette, uvicorn, sse-starlette, httpx2, jsonschema,
  opentelemetry-api and python-multipart from the default runtime. Wire
  behavior, 13 curated / 18 full tool schemas, descriptions, titles and
  annotations are unchanged (verified byte-for-byte against 0.2.3).
- **Extras cleanup (breaking for optional extras):** removed `[analytics]`
  (legacy DuckDB export script + SQL guard), `[polyglot]` (unused tree-sitter
  placeholder) and `[memory]` (pydantic is now a base dependency); `mcp` moved
  to `[dev]`/`[bench]` for official-client tests and benchmark harnesses.
- **Lean Docker image:** added `Dockerfile` + `.dockerignore` based on
  `python:3.12-alpine` (non-root user, git included, base runtime only,
  optional `EXTRAS=storage` build arg). Container handshake verified,
  image ~116 MB.
- **CLI/smoke hardening:** `doctor`/`health` check the built-in runtime; the
  clean-install smoke test now performs a raw stdlib JSON-RPC handshake so the
  base install no longer needs `mcp`; base-only import checks block `mcp`.
- **Dependabot:** added Docker ecosystem tracking.

## 0.2.3 ? 2026-12-17

- **Tool-definition quality (Glama TDQS):** all 18 MCP tools (13 curated) now
  have clearer purpose/behavior/returns/usage-limit descriptions, per-parameter
  `Field` descriptions, human titles and read-only annotations, improving
  tool discovery/selection in MCP clients and directory scoring.
- **Context cost tradeoff:** the richer schemas increase `tools/list` from
  1,692?1,708 to **3,378 `cl100k` tokens** curated (15.4 KB; full 4,476 / 20.4 KB)
  measured on Python 3.14.
- **Docs/listing:** README adds the compact Glama quality badge; token-cost
  tables and PUBLISHING checklist updated for 0.2.3.

## 0.2.2 ? 2026-12-17

- **Manifest-driven modules:** Rust files use the nearest `Cargo.toml`
  `package.name`, Go files use the `go.mod` module path, and TS/JS files use
  the nearest `package.json` `name`; Python and path fallback are unchanged.
  Manifests are read as `utf-8-sig` (BOM-tolerant) and cached by mtime+size;
  module function/class counts now tally by node `module` instead of path
  prefix (fixes zero-count modules under manifest names).
- **Runner-aware test commands:** `select_tests` and `impact_analysis`
  recommendations emit `cargo test -p <crate> --test <stem>` grouped by
  crate, `go test ./<dir>/...`, `npx vitest run`, or pytest by dominant test
  language; `_infer_recommended_tests` returns only real graph test files
  instead of inventing `tests/test_<stem>.py` paths (legacy synthesis only
  without a graph).
- **Search suggestions when empty:** `search_code` falls back to token-overlap
  and fuzzy name suggestions annotated `suggested: true` only when the normal
  exact/prefix/substring/docstring ranking has no hits; exact results remain
  unchanged.
- **Tests:** 317 passed, 3 skipped locally (Linux CI 320 passed); ruff, mypy
  and import-linter clean.

## 0.2.1 — 2026-12-17

- **First release as `colmena-graph-mcp`:** version bumped to 0.2.1 because
  0.2.0 was already published as the legacy `colmena-mcp` distribution
  (tag `v0.2.0` intentionally not moved).
- **Installer fix (P0):** `colmena mcp install --client opencode --write` now
  merges into `opencode.json` under `mcp.servers.colmena` (the shape OpenCode
  loads) instead of `.colmena/mcp.opencode.json` (never read); the emitted
  launch command is the stable `colmena-graph-mcp` entry point or `uvx`, never an
  ephemeral uv-cache interpreter. `colmena-graph-mcp --help`/`--version` work and
  the handshake reports the package version.
- **Parser honesty + masking:** TS/JS and Rust structural scans now run over
  comment/string-masked source (no ghost functions from comments/strings);
  inline one-line methods (`class H { void Run() {} }`) are extracted for
  Java/Kotlin/C#/TS. Docs now state the non-Python scanners are regex-based,
  not AST/tree-sitter dispatch.
- **Round-3/4 parser & security follow-ups:** verbatim/triple/raw strings
  (Rust raw/nested comments, C# `@"..."`, Kotlin/Java `"""`), C++ digit
  separators/raw strings, JSX apostrophes, import-ghost filtering on code
  positions, inheritance-aware `self/this/cls/super/base` resolution, C++
  call-vs-declaration guard; `query_code_graph` LIMIT clamping/rejection,
  expanded case-insensitive `read_file` secret policy, JSONC/custom-uv-cache
  installer handling with contained atomic writes, junction-safe coverage
  hashing, and Windows `pytest_command` metachar quoting.
- **Template-literal brace masking fix:** `${...}` openings are blanked with the
  expression delimiter so masked TS function ranges no longer extend to EOF;
  found by SCIP call-edge validation (`zod` 2,428 call edges, 67.0%
  corroborated) and covered by a regression test.
- **Windows junction containment:** the source scanner skips junctions, not
  just symlinks (`os.path.islink` misses junctions).
- **`read_file` secret policy:** `.env*` (except templates), `.git/**`,
  key/pem/credential-shaped files are denied by default
  (`COLMENA_ALLOW_SECRET_FILES=1` opts out); reads are size-capped (10 MiB)
  and streamed instead of loading the whole file.
- **Stale coverage:** observed-coverage confidences are capped at 0.60 and
  static analysis still runs when the coverage map is stale.
- **Reproducibility:** `tiktoken` added to the `[bench]` extra;
  `scripts/bench_quick.py` reproduces the MCP `tools/list` token counts and
  the grep/PageRank localization comparison in one command. Added
  `server.json` for the official MCP Registry.
- **Round-2 hardening:** receiver-aware call resolution (`self.`/`cls.`/
  `this.` tokens prefer the caller's own class), C++ header declarations,
  tsconfig/go.mod/Cargo cache invalidation by mtime+size, clamped
  `query_code_graph`/`pack_context` limits, `shlex`-quoted `pytest_command`,
  deterministic graph invariants, DuckDB script external access disabled.
- **Distribution rename:** PyPI distribution and console entry point renamed
  `colmena-mcp` → `colmena-graph-mcp` to avoid colliding with unrelated
  `colmena-mcp` projects (crates.io, Glama/Node). Internal packages
  (`app`/`core`/`infra`/`scripts`), the `colmena` CLI name and brand assets
  are unchanged. The GitHub repository was also renamed
  `devenir-comun/colmena-mcp` ? `devenir-comun/colmena-graph-mcp` (GitHub
  redirects old URLs). The 0.2.0 release below remains published as legacy
  `colmena-mcp` on PyPI.
- **Bounded bulk-index memory:** `scripts/initialize_and_index.py` opens the
  LadybugDB staging DB with `buffer_pool_size=64 MiB` and
  `max_num_threads=1`. End-to-end cold bulk-index peak RSS on `click` drops
  from ~545–561 MB to ~133.5 MB; six repos measure 133–166 MB. Added
  `tests/test_bulk_index_memory_config.py`.
- **pytest-testmon harness fixes:** `scripts/benchmark_testmon.py` now imports
  the snapshot (`src/` or root) via `PYTHONPATH`, actually passes the prepared
  env, parses pytest verbose lines with `re.MULTILINE`, and uses
  `--testmon-forceselect`/`--color=no` so repository `-m` selectors do not
  silently deactivate selection. Measured on 10 recent `click` commits.
- **Validation follow-ups documented:** codebase-memory-mcp 0.13.0 on
  WSL2/Linux (click), SCIP type-aware call-edge pilot on zod, Zod RTS depth
  curve (depth 2/3/4/5), bounded-memory profile, and a 10-task NVIDIA Step-5
  lookup smoke; raw JSON under `docs/validation/`. README/VALIDATION/TOOLS now
  state the SCIP call-graph precision caveat and replace the old pending
  baselines.

## 0.2.0 — 2026-12-17

- **Initial public clean-history release** under the `devenir-comun` GitHub
  organization; licensed **Apache-2.0** (relicensed before the first public
  release; no external contributors). Fresh history with no legacy archives,
  branches or credentials.
- **MCP profile:** 13 curated base-safe tools by default; `--full` exposes 18
  tools (5 LadybugDB-backed extras). Basic grep/glob/tree/parser/analytics
  helpers were removed from the MCP surface in favor of native client tools
  and the optional analytics script.
- **Client setup:** `colmena mcp install --client opencode|claude`, with safe
  config write/merge (`.colmena/mcp.opencode.json` / `.mcp.json`).
- **Branding:** hero/architecture/brand assets, Apache-2.0 license badge,
  social preview, and `docs/BRANDING.md`.
- **Community & release:** issue templates, PR template, Dependabot, CI on
  Python 3.12/3.13/3.14 (Linux/Windows), and tag-driven PyPI Trusted Publishing
  + GitHub Release workflow.
- **Validation & benchmarks:** multi-language validation with PageRank N>=35,
  Aider RepoMap, GitNexus, Serena LSP and NVIDIA Step-5 LLM smoke pilots, plus
  `tools/list` token cost and memory profile; known limits/negative results
  documented in `docs/VALIDATION.md` and `BENCHMARKS.md`.
- **MCP profile trim:** default profile is 13 curated / 18 full tools; redundant
  MCP grep/glob/tree/parser/duckdb tools were removed. Added reproducible
  benchmark harnesses (PageRank ablation, Aider RepoMap, GitNexus,
  pytest-testmon, Serena, LLM E2E).

## 0.1.0 validation snapshot — 2026-12-17

- **Multi-language ontology:** built-in parsers for Python, TypeScript/JavaScript,
  Go, Rust, C/C++, Java, Kotlin and C#; import resolution for TS
  `tsconfig`/`package.json` workspaces/self-exports, Go `go.mod`, Rust
  `Cargo.toml`/`mod`, Python package roots/`src/` and C/C++ includes.
- **Deterministic MCP server (13 curated / 18 full tools):** blast radius,
  context packing, PR risk report, test selection, claim verification,
  symbol explanation/search, file reads, stats and health. Full profile adds
  graph/architecture/filesystem/optional analytics tools.
- **Test selection & coverage contexts:** dynamic per-test coverage contexts
  (`colmena coverage-contexts`), drift/refresh commands, hunk vs
  enclosing-symbol granularity, explicit coverage freshness in responses.
- **Quality calibration:**
  - `verify_claim`: 48/48 claims across Python/TS/Go/Rust (0% direct-caller FN).
  - RTS: Gin 12/12 (100%); Zod 5/12 (41.7%, 89.5% suite reduction) at default
    `max_depth=2`; `max_depth=4` reaches 12/12 with 35.3% reduction.
  - `audit`: 0 dead-symbol alerts on click/zod/gin/fastapi after filtering
    non-production trees and modeling exports/callbacks/references.
  - `pr_risk_report`: `probable_cochanges` requires weight >= 0.6;
    `suggested_cochanges` preserves all candidates; calibrated `risk_score`.
  - `pack_context`: relative-score guard (0.12) reduces neighbor token share
    and raises token precision with ~0.8 pt recall tradeoff.
- **Windows/stress:** 8 concurrent MCP readers + 20 Blue-Green swaps with 0
  errors and no handle leaks; hostile tree tests pass.
- **Docs/public readiness:** usage guide, tool inventory, validation record and
  public-release checklist; sanitized `.env.example`.
- **Storage/cache:** monotonic `OntologyGraph.version` cache invalidation for
  same-size in-place edits; exact cold/incremental/Blue-Green parity tests.
- **MCP profile trim:** default profile is now 13 curated / 18 full tools; redundant MCP grep/glob/tree/parser/duckdb tools were removed in favor of native client tools and the optional analytics script. Added reproducible benchmark harnesses (PageRank ablation, Aider RepoMap, GitNexus, pytest-testmon).
- **Benchmark follow-up:** PageRank walk-forward extended to N>=35 evaluated commits on all six repos (6/6 MRR wins/ties, no hybrid merged); RepoMap and GitNexus pilots documented with raw JSON in `docs/validation/`.
- **Security/robustness hardening:** read-only Cypher guard strips backtick
  identifiers/comments; glob tools reject absolute/parent/drive patterns before
  scanning and use repo-relative ignore filters; DB artifact paths are
  realpath-contained against symlink escapes; auto coverage refresh triggers on
  missing/changed source trees and validates manifest/coverage size+checksum;
  `git diff` includes staged changes with `--no-ext-diff --no-textconv HEAD`
  (including coverage-drift diffs with validated commit hex); graph mutation
  tracking covers nested dicts/lists and BM25 cache invalidates by graph
  version; empty `pr_risk_report` returns `UNKNOWN`.
