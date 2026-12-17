# Colmena Workflow

Local, deterministic **code-intelligence MCP server** for AI coding agents. It builds an AST + call + import + co-change graph of a repository, answers blast-radius / test-selection / context-packing questions in milliseconds, and runs with **$0 LLM calls and zero external services** in the base install.

- **Core product, in memory by default:** `pip install .` needs only `mcp` and `structlog`.
- **Optional extras:** `[storage]` (LadybugDB persistence + Blue-Green snapshots), `[analytics]` (DuckDB export), `[polyglot]` (tree-sitter parsers), `[memory]` (optional verifiable rule store), `[bench]` (benchmark process sampling), `[dev]`.
- **Curated MCP profile:** the server exposes **13 high-signal tools by default**; pass `--full` (or set `COLMENA_MCP_FULL=1`) to expose the complete 18-tool surface. Basic grep/glob/directory-tree helpers stay in your client; Colmena focuses on graph, impact, context and test-selection tools.

## Quick Start

```bash
python -m pip install -e .            # base install: no external services
colmena init --path /path/to/repo      # creates .colmena/config.json
colmena index --path /path/to/repo     # indexes the repo (in-memory fallback if no storage extra)
colmena doctor --path /path/to/repo    # checks install + index freshness (FRESH / STALE / NOT INDEXED)

colmena stats --path /path/to/repo
colmena search build_ontology --path /path/to/repo
colmena impact build_ontology --path /path/to/repo
colmena mcp install --path /path/to/repo --write
colmena serve --path /path/to/repo    # MCP stdio server
```

Requirements: Python `>=3.12` (CI runs 3.12 and 3.14 on Linux and Windows).

### Index freshness

`colmena init` creates `.colmena/`, and subsequent `index`/MCP/storage paths use `.colmena/`; without `init` the CLI falls back to `data/`. `colmena index` records provenance in `<data-dir>/index_meta.json` (target repo, `git HEAD`, newest source-file mtime, source-tree signature, timestamp). `colmena doctor` reports:

- `FRESH`: stored git `HEAD` and source mtimes still match;
- `STALE`: git `HEAD` changed or source files were modified after indexing (with the reason);
- `NOT INDEXED`: no metadata yet.

### Dynamic test selection (coverage contexts)

`select_tests` uses per-test line/file coverage contexts when available. Static selection does not expand `transitive_import` through package `__init__.py` re-export hubs (which would otherwise make every test that imports the package look like a transitive importer of every module). Generate contexts for any Python repo (requires pytest + pytest-cov in the environment running the target tests):

```bash
colmena coverage-contexts --path /path/to/repo
# writes <data-dir>/coverage_contexts.json + coverage_contexts.manifest.json
```

Source roots are auto-discovered (`src/` layout or top-level packages, excluding `tests/`); override with `--source DIR` or pass extra pytest args with `--pytest-arg`. Coverage generation defaults to `--mode safe` (full suite and strict: a failing target suite aborts, the same behavior as `--strict-pytest`). Use `--mode fast` for a targeted test subset; in fast mode a partially failing run is recorded with `pytest_exit_code` + `partial: true`. Contexts are written in a compact interned format (`colmena.test_line_coverage.v2`). Without contexts `select_tests` falls back to static imports/call graph/convention and is intentionally broader; hunk-level selection (`changed_lines` or `use_git_diff=True`) plus fresh contexts is the precise mode, and `granularity="enclosing_symbol"` selects tests exercising any line of the enclosing function/method. Responses include `"coverage": {"state": "fresh|partial|stale|missing", ...}` so stale/missing/partial context files are explicit; `transitive_import` is skipped only when fresh observed coverage mapped the changed file.

Indexing walks **Python, TypeScript/JavaScript, Go, Rust, C/C++, Java, Kotlin and C#** source trees out of the box (built-in parsers; no optional dependency required). Import resolution understands Python package roots/`src/`, TS `tsconfig`/package self-imports/workspaces (`package.json` exports/wildcards), Go `go.mod`, Rust `Cargo.toml`/`mod`, and C/C++ includes. See [`docs/USAGE.md`](docs/USAGE.md) for the complete command guide.

### CLI Reference

| Command | Description |
|---|---|
| `colmena init [--path P]` | Initialize the `.colmena` workspace in the target repo |
| `colmena index [--path P]` | Build and persist the code graph (optional LadybugDB; in-memory fallback) |
| `colmena build-ontology [--path P]` | Build the AST + co-change ontology in memory |
| `colmena search <query> [--path P]` | Search symbols by name/docstring |
| `colmena impact <symbol> [--path P]` | Blast-radius analysis (direct, transitive, hot/fragile) |
| `colmena stats [--path P]` | Codebase node/edge/module statistics |
| `colmena doctor [--path P]` | Installation, optional dependency, and index-freshness diagnostics |
| `colmena health [--path P]` | Lightweight core import/guard/target health check |
| `colmena run-tests [path] [--path P]` | Run pytest with structured output (requires `[dev]`; exits nonzero on failure) |
| `colmena coverage [--threshold N] [--path P]` | Coverage analysis (requires `[dev]`; exits nonzero below threshold) |
| `colmena coverage-contexts [--path P] [--source DIR]... [--out FILE] [--mode fast\|safe] [--strict-pytest]` | Generate compact per-test coverage contexts + manifest for `select_tests` |
| `colmena coverage-drift [--path P] [--json]` | Inspect coverage drift vs manifest/git history |
| `colmena coverage-refresh [--path P] [--mode fast\|safe] [--background] [--force]` | Refresh stale coverage contexts when drift thresholds are crossed |
| `colmena profile [--path P] [--profile fastapi\|openapi\|event-bus]... [--persist] [--json]` | Extract optional cross-language boundary profiles |
| `colmena memory ingest\|lookup\|apply\|prune\|list ...` | Optional verifiable rule store (requires `[memory]`) |
| `colmena audit [--path P] [--format md\|json]` | Dead symbols, hidden coupling, blindspots and dead files |
| `colmena mcp install [--path P] [--full] [--write]` | Print or write an MCP config snippet (`.colmena/mcp.opencode.json`) |
| `colmena serve [--path P] [--full]` | Start the MCP stdio server |

## MCP Integration

`colmena mcp install --path /path/to/repo` prints a generic local MCP server config; `--write` saves it to `.colmena/mcp.opencode.json`:

```json
{
  "mcp": {
    "colmena": {
      "type": "local",
      "command": ["python", "-P", "-m", "app.mcp_server_full"],
      "cwd": "/path/to/target-repo",
      "environment": {
        "COLMENA_TARGET_REPO": "/path/to/target-repo"
      }
    }
  }
}
```

Set `"COLMENA_MCP_FULL": "1"` (or pass `--full` / `colmena serve --full`) to enable the extended toolset. The server also respects `COLMENA_TARGET_REPO` directly and can be launched with `colmena-mcp`. Some clients wrap local servers under `{"mcp": {"servers": {"colmena": { ... }}}}` — paste the inner `colmena` object under the wrapper expected by your client. Full setup/troubleshooting guide: [`docs/USAGE.md`](docs/USAGE.md); tool-by-tool reference: [`docs/TOOLS.md`](docs/TOOLS.md).

### Default curated toolset (13)

`impact_analysis`, `impact_analysis_batch`, `pack_context`, `pr_risk_report`, `select_tests`, `explain_symbol`, `verify_claim`, `search_code`, `read_file`, `get_code_stats`, `get_system_health`, `find_coverage_blindspots`, `find_hidden_coupling`.

All 13 work in the base install (no `[storage]`/`[analytics]` required). Use your client's native grep/glob/directory tools for raw file search; Colmena MCP intentionally avoids duplicating them.

### Extended profile (18 total)

`--full` adds 5 LadybugDB-backed graph/architecture tools beyond the curated 13 (requires `[storage]` and an indexed DB):

- `find_circular_dependencies`, `query_code_graph`, `find_hot_functions`, `find_high_coupling_modules`, `get_dependency_chain`.

Removed from the MCP surface: `grep_code`, `find_files`, `get_file_info`, `dir_tree`, `get_project_tree`, `parse_file`, `get_graph_invariants`, `search_code_fulltext`, `duckdb_query`.

## Deterministic Code Intelligence (4 Pillars)

Colmena is governed by **Benchmark-Driven Graph Engineering (`ADR-003`)**: it replaces fuzzy text search and blind full-suite runs with structural AST signals, dynamic test coverage, and zero-leakage statistical validation (`$0` LLM, `$0` vector embeddings required in the core index).

1. **Base Representation:** *Reconstructible Code Snapshot* (`ontology_builder` builds an ephemeral, regenerable AST/import/call graph; `cochange.py` separately mines git history for ranking/context tools), *Qualified Symbol Identity* (methods, nested and async functions), *Canonical Relation Sets* with exact cold/incremental/Blue-Green parity, *Standard `src/`-Layout & Package-Root Resolution*, and *Candidate Ranker vs. Oracle* (Top-8 bounded blast radius rather than an exhaustive oracle).
2. **Hybrid Impact Ranking (`impact_analyzer`):** *File-Degree IDF* (downweights high-degree hubs like `__init__.py` and widely imported modules using total graph degree inverse frequency), *Cohesive Package Sibling Prior* (`same_directory_sibling`, `0.28 / log2(dir_size + 1)`), *Historical Temporal Coupling* (`CO_CHANGED_WITH` from `git log` with *zero co-change leakage*), and *Slot Starvation Prevention* (scoped to `impact_analyzer.rank_file_impact`, capping noisy `test_convention` lexical matches at 2 slots; `test_selector` instead orders test candidates by confidence tiers, with filename convention at `0.40`).
3. **Predictive Test Selection (`test_selector`):** *Hybrid RTS* fusing 2-hop AST + call graph + `--cov-context=test` dynamic line/file contexts (canonical 40-commit drift results: `94.4%` reduction in hunk mode and `88.9%` in file mode, with lower hunk recall). Reduction adapts to repository coupling; the `91.7%` vs. `34.8%` (modular vs. tightly coupled) difference is reported as **observed adaptive behavior**, not a separately tuned mechanism.
4. **Experimental Governance (`ADR-002` / `ADR-003`):** *Zero Co-Change Leakage with Static AST at HEAD*, *Paired Commit-Level Bootstrap (95% CI)*, *False-Negative Error Bucketing*, and *Pre-Registered Kill Criteria* (every heuristic must beat simple baselines like `grep` or `flat_rag_memory` to earn promotion; `RSPM` remains *optional / experimental, not promoted to core* per `ADR-002`).

| Layer | Key Nomenclature | Operational Role |
|---|---|---|
| Indexing (`ontology_builder` + `cochange`) | Reconstructible Snapshot, Standard `src/`-Layout Resolution | Builds AST/import/call graph and separately mines git co-change. |
| Localization (`impact_analyzer`) | Blast Radius, File-Degree IDF, Sibling Prior, Convention Cap | Ranks Top-8 relevant files without hub saturation or lexical noise. |
| Verification (`test_selector`) | Hybrid RTS, Dynamic Test Contexts, Hunk Granularity | Selects the minimal `pytest` subset able to catch regressions. |
| Evaluation (`BENCHMARKS.md` / ADRs) | Zero Co-Change Leakage Walk-Forward, Paired Bootstrap, Kill Criteria | Audits heuristics and blocks unjustified complexity. |

See [`BENCHMARKS.md`](BENCHMARKS.md) for the full audited walk-forward ablations, external OSS validation (`encode/httpx`, `fastapi/typer`), mutation/coverage evidence, and negative results. The historical benchmark harnesses/manifests are not shipped in this product checkout (archived separately in the historical `lab/experiments` reference); the product package stays slim.

## Repository Layout

```
app/
  mcp_server_full.py     MCP server (curated profile default, --full opt-in)
  mcp_server.py          entry-point alias
core/
  graph_invariants.py    graph topology invariants
  structural_invariants.py  pre-write graph validation gate
  cypher_guard.py        read-only Cypher validation for query_code_graph
  sql_guard.py           read-only SQL validation for optional DuckDB analytics
infra/
  code_intel/            AST parser, ontology builder, impact/context/test selection
  engineering/           test runner + coverage analyzer
  ladybug/               optional persistent code graph schema + Blue-Green snapshots
scripts/
  colmena_cli.py         init / index / mcp install / doctor / serve CLI
  initialize_and_index.py  build ontology + persist LadybugDB when available
  refresh_code_graph.py  atomic Blue-Green publish (optional storage extra)
  generate_coverage_contexts.py  test-context provenance generation
  install_smoke.py       clean-install smoke test used by CI
.colmena/                initialized workspace (config, index metadata, runtime DB; gitignored)
data/                    fallback data dir; tracked .gitkeep and .schema_version only
tests/                   MVP unit + integration tests
```

The historical orchestration/memory/policy/gateway/RSPM platform and heavy benchmark/experiment harnesses are intentionally outside this product tree; they are not part of the public product checkout (historical `lab/experiments` archive). The product tree keeps only the lightweight [`scripts/benchmark_e2e.py`](scripts/benchmark_e2e.py) and [`scripts/benchmark_stress.py`](scripts/benchmark_stress.py) harnesses and [`scripts/benchmark_support.py`](scripts/benchmark_support.py).

## Verified Benchmarks (Zero Marketing)

### Current multi-language validation (2026-12-17)

Raw numbers, methodology, caveats and reproduce commands live in [`docs/VALIDATION.md`](docs/VALIDATION.md): six repos (`click`, `zod`, `gin`, `trpc`, `fastapi`, `axum`), current test/CI status, calibrated `pr_risk_report`, precision-guarded `pack_context`, and scale/ranking/stress results.

- **`verify_claim`:** **48/48 internal-consistency checks** against the indexed graph (precision 1.0; 0% direct-caller false negatives on same-graph labels). This verifies verifier logic, not graph blind spots: missing parser/resolver edges would be confirmed consistently by the same graph. Tests/CI: **258 passed, 3 skipped** on Windows; **261 passed** on Linux CI.
- **Test selection (multi-language snapshot):** RTS Gin 12/12 (100%) and Zod 5/12 (41.7% at default `max_depth=2`); audit dead symbols 0 across `click`/`zod`/`gin`/`fastapi`.
- **PageRank re-test (N>=35 per repo):** Colmena wins or ties PageRank MRR in 6/6 repos (significant gains in Zod/Gin/FastAPI); one `trpc` Recall@8 nuance documented in [`docs/VALIDATION.md`](docs/VALIDATION.md); no hybrid merged.
- **External baselines:** Aider `RepoMap` pilot (5 commits/repo) favors Colmena in 7/8 recall cells and 8/8 touched-token precision cells; GitNexus cold-index/impact pilot is directional with small N and documented caveats.

### Historical Python lab benchmarks (archived harnesses)

These results come from older archived lab harnesses (primarily Python and `colmena-workflow`) and are not pooled with the six-repo 2026-12-17 validation above. Historical lab ablations and negative results remain in [`BENCHMARKS.md`](BENCHMARKS.md):

- **Level 2 (Impact Ranking vs. `grep_top8`, walk-forward):** Statistically significant Recall@8 gains across all 3 real Python codebases (`colmena-workflow` MRR `0.428`, `lob-core` MRR `0.248`, `lob_navigator` MRR `0.206`), with significant MRR gains on `colmena-workflow` and `lob-core` (`lob_navigator` MRR CI is borderline), including standard `src/` layout support. Production `rank_file_impact` achieves micro-F1 `0.2033` on the archived Level-2 harness (passing its pre-registered `0.15` KPI gate), while raw unranked 1-hop traversal is preserved at `0.1392` for complete traceability. On master CI does not run benchmark gates; see `BENCHMARKS.md` and the historical lab archive.
- **System Efficiency (Phase 1, clean commit `ea5ee0f`, 235 files):** exact node/relation parity across cold LadybugDB, restored incremental, and Blue-Green; file/hunk query p95 `25.1/0.30 ms`, incremental p95 `581 ms`, all KPIs passing.
- **Coverage Drift (Phase 2, reproducible 0/10/20/40-commit replay):** source-bound coverage manifests, explicit denominators and file-cluster CIs. At 40 commits, file/hunk selection both detect `26/26` faults; hunk improves reduction `88.9% -> 94.4%` while recall falls `86.17% -> 51.06%`, so file-level remains the broader CI option.
- **Mutation Testing (Phase 3, frozen AST-mutant populations):** the initial 150-mutant population scored `0.327` (`49` killed, verdict `INSUFFICIENT_POWER`). A reviewed 240-mutant population with decision-operator quotas scored `0.4208`, then **`0.5333`** (`128` killed, non-exception kills `104`) after boundary-semantics assertions were added - verdict `FAIL`, because the pre-registered `>=0.70` score gate is still unmet. File kill recall stays at `1.0`; hunk recall fell `0.891 -> 0.719` because the new test file is not yet in the line-coverage data, and hunk remains unpromoted as a CI gate. The 21 verified kills from the second assertion pass project to `~0.62` (`149/240`); this is an **estimate from verified kills, not a measured score**, and the verdict remains `FAIL` until the full frozen population is re-run. The stale coverage artifact is a documented follow-up (`BENCHMARKS.md` / `ADR-004`) because refreshing it would change the frozen manifest hash and invalidate the population.
- **Test Selection (`select_tests`, historical Python dynamic-coverage lab, N = 27 injected-fault baseline):** **91.7% mean suite reduction** (`~5.7 / 69` test files) with **88.9% fault detection** (`24/24 = 100%` for faults with in-process tests). Reduction adapts to coupling: the observed reduction is `91.7%` on modular `colmena-workflow` vs. `34.8%` on tightly coupled `encode/httpx` (100% fault detection), reported as **observed adaptive behavior**, not a separately tuned mechanism.
- **Level 3 End-to-End (`baseline_grep_full_pytest` vs. `Colmena`):** **6.8x faster wall-clock** (`139.9s` vs `949.6s`), **10.3x faster test execution**, **-29.1% tokens**, at identical **87.5% Pass Rate**.
- **Level 4 Longitudinal Memory (`RSPM`, `ADR-002`):** evaluated on 30 live LLM episodes with contract churn against `flat_rag_memory` and left **Experimental/Optional** per pre-registered kill criteria (not shipped in the MVP).

## Storage & Optional Extras

| Extra | Provides | Default |
|---|---|---|
| `storage` | `real_ladybug` persistent graph (`<data-dir>/core.lbug` — `.colmena/` after `init`, else `data/`; Blue-Green `core.active`) | optional |
| `analytics` | `duckdb` optional ontology export (`scripts/build_code_ontology.py`); no SQL MCP tool | optional |
| `polyglot` | `tree-sitter` grammars for optional grammar-backed parsing | optional |
| `memory` | `pydantic` verifiable rule store (`colmena memory`) | optional |
| `bench` | `psutil` shared provenance/sampling helper | optional |
| `dev` | pytest, ruff, mypy, import-linter, real_ladybug, duckdb | development/CI |

The base package never requires `real_ladybug`, `duckdb`, `psutil`, `tree-sitter`, Redis, NATS, or any network service. Optional imports are lazy or guarded so `colmena doctor`, `colmena index` (in-memory fallback), and the curated MCP profile work in a bare Python/minimal environment.

## CI / Development

```bash
pip install -e ".[dev]"
ruff check .
mypy app core infra --config-file pyproject.toml
lint-imports --config .importlinter
python scripts/ci_import_check.py
python -m pytest tests/ -q
```

CI also runs a **clean-install smoke** (`pip install .` with no extras, then `python -m scripts.install_smoke`) on **Ubuntu and Windows** with Python 3.12 and 3.14.

## Documentation & Governance

- [`docs/USAGE.md`](docs/USAGE.md) - installation, CLI reference, MCP setup, workflows, troubleshooting
- [`docs/TOOLS.md`](docs/TOOLS.md) - curated 13 / full 18 MCP tools and review notes
- [`docs/VALIDATION.md`](docs/VALIDATION.md) - measured metrics, methodology, caveats and reproduce commands
- [`docs/PUBLISHING.md`](docs/PUBLISHING.md) - public release checklist (secrets, hygiene, CI, visibility)
- [`BENCHMARKS.md`](BENCHMARKS.md) - historical audited walk-forward ablations, coverage drift, mutation, and negative results
- [`CONTRIBUTING.md`](CONTRIBUTING.md) - dev setup, TDD, and architecture boundaries
- [`SECURITY.md`](SECURITY.md) - read-only query guards, filesystem containment, reporting
- [`docs/adr/`](docs/adr) - Architecture Decision Records (`ADR-001` to `ADR-004`)
- [`.env.example`](.env.example) - safe environment template (no secrets)

## License

[MIT](LICENSE)
