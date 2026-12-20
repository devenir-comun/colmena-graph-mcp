# Colmena Graph MCP

[![CI](https://github.com/devenir-comun/colmena-graph-mcp/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/devenir-comun/colmena-graph-mcp/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![PyPI](https://img.shields.io/pypi/v/colmena-graph-mcp)](https://pypi.org/project/colmena-graph-mcp/)
[![Glama](https://glama.ai/mcp/servers/devenir-comun/colmena-graph-mcp/badges/score.svg)](https://glama.ai/mcp/servers/devenir-comun/colmena-graph-mcp)

**If your agent routinely needs multi-file blast-radius, test-selection, or PR-risk answers in Python, TypeScript, Go, Rust, Java, Kotlin, C#, or C++, Colmena gives it those answers from a local structural graph — no LLM calls, no telemetry, no network.**

Colmena indexes a repository into a reconstructible graph (Python AST; comment/string-masked regex scanners for the other languages) plus imports, calls, and git co-change, then answers impact, context-packing, test-selection, and PR-risk questions over MCP stdio. Base install is only `pydantic` + `structlog` (6 packages including transitive deps).

> **Call graph is heuristic.** Cross-file call resolution is name-based with ghost callers; measured precision varies by language and repo (see the validity envelope below). Treat callers as candidates, not proof.

<!-- mcp-name: io.github.devenir-comun/colmena-graph-mcp -->

<p align="center">
  <img src="docs/assets/colmena-mcp-hero.jpg" alt="Colmena Graph MCP — Local Code Intelligence for AI Agents by devenir-comun" width="100%">
</p>

## When to use — and when not to

- **Use it for:** multi-file blast radius (`impact_analysis`), token-budgeted graph context (`pack_context`), graph-based test selection (`select_tests`), PR risk / co-change (`pr_risk_report`), and claim audits (`verify_claim`) across eight languages.
- **Skip MCP overhead for:** "where is file X?" or single-file lookups — native `grep`/glob/read tools are faster and cheaper. Measured on trivial lookups, adding Colmena's schemas cost ~4× tokens vs native tools alone `[measured, N=10 tasks, docs/validation/llm_e2e_lookup10_2026-12-17.json]`.
- **No LLM required:** indexing, queries, ranking, packing, audit, and test selection are deterministic and run locally.

## Validity envelope by language

Call-edge precision/recall vs SCIP/LSP oracles `[measured, N=10 pinned repos, docs/validation/v2/e1_powered.json]`; symbol extraction on an adversarial hand-labelled corpus `[measured, N=408 files, docs/validation/v2/e7_results.json]`. Pooled per language; per-repo variance is large (see JSON).

| Language | Parser | Call edges intra P/R | Call edges cross P/R | Extraction P/R (E7) |
|---|---|---|---|---|
| Python | AST | 0.65 / 0.50 | 0.27 / 0.63 | 1.00 / 1.00 |
| TypeScript/JS | regex scanners | 0.82 / 0.79 | 0.48 / 0.69 | 0.96 / 1.00 |
| Go | regex scanners | 0.89 / 0.92 | 0.53 / 0.78 | 1.00 / 0.95 |
| Rust | regex scanners | — split unreliable (oracle artefact) — | all: 0.15 / 0.68 | 1.00 / 0.95 |
| Java / Kotlin / C# / C++ | regex scanners | not measured vs oracle | not measured vs oracle | 0.95–1.00 / 0.95–1.00 |

Known scanner edges: Go generic receivers (`*Box[T].Get`), C# namespace-block methods, Java abstract methods, Rust trait-impl ordering, record/sealed class forms (E7 misses, documented in the JSON).

## Quick Start

```bash
pip install colmena-graph-mcp   # or: uv tool install colmena-graph-mcp
colmena init --path /path/to/repo
colmena index --path /path/to/repo
colmena doctor --path /path/to/repo   # verify install + index freshness
colmena mcp install --path /path/to/repo --client opencode --write
```

Requirements: Python `>=3.12`. The server speaks MCP over stdio; `--full` / `COLMENA_MCP_FULL=1` adds 5 LadybugDB-backed tools (requires the `[storage]` extra). Base-only `colmena index` also writes a portable `<data-dir>/graph.snapshot.json.gz` snapshot. Docker: `docker build -t colmena-graph-mcp . && docker run --rm -i -v /path/to/repo:/workspace colmena-graph-mcp`.

Typical agent workflow: `get_system_health` → `search_code` / `trace_route` → `explain_symbol` → `impact_analysis` → `pack_context` → `select_tests` / `pr_risk_report` → `verify_claim`. JSON tools accept `compact: true` and `max_tokens` to bound output cost.

## Tools (14 curated / 19 full)

Discover: `search_code`, `read_file`, `explain_symbol`, `get_code_stats`, `get_system_health`, `trace_route`. Impact: `impact_analysis`, `impact_analysis_batch`, `pack_context`. Safe change: `select_tests`, `pr_risk_report`, `verify_claim`. Audit: `find_coverage_blindspots`, `find_hidden_coupling`. `--full` adds `find_circular_dependencies`, `query_code_graph`, `find_hot_functions`, `find_high_coupling_modules`, `get_dependency_chain`. Full inventory, inputs, and safety notes: [`docs/TOOLS.md`](docs/TOOLS.md).

## Benchmarks — headline results

Claim labels: `[measured, N=…, CI]` powered · `[pilot, N=…]` small-N · `[design claim]` intent. Every number links its raw JSON. Full methodology and history: [`docs/VALIDATION.md`](docs/VALIDATION.md), [`BENCHMARKS.md`](BENCHMARKS.md).

| Check | Result |
|---|---|
| External call-graph truth (SCIP, N=10 repos) | TS cross-file precision **0.48** pooled (zod 0.50, trpc 0.51); Go cross 0.53; Python pooled 0.27 (click 0.04, rich 0.68) `[measured, N=10 repos, docs/validation/v2/e1_powered.json]` |
| Impact ranking walk-forward (8 repos, ~95 commits each) | Colmena ≥ PageRank MRR in 8/8 repos (significant in 5/8); **BM25 beats Colmena MRR on gin/fastapi/axum** `[measured, N=8 repos, docs/validation/v2/e4_ranking_ablation.json]` |
| `pack_context` vs Aider RepoMap (6 repos × ~24 commits) | Colmena recall + touched-token precision higher at nearly all budgets 1k–8k; a trivial seed+imports baseline beats Colmena on precision `[measured, N=6 repos, docs/validation/v2/e5_pack_context.json]` |
| `verify_claim` vs external truth (SCIP labels) | **77%** correct (100 claims, leaf-name targets, the documented form) `[measured, N=100 claims, docs/validation/v2/e10_verify_claim_external.json]` |
| Agentic epistemic pilot (freshness drills) | Colmena freshness handling 67% vs native 29% on stale-edit drills `[pilot parcial N=177 registros de 1.152 planeados, cancelado por reinicio del server, docs/validation/v2/e3c_partial_177_summary.json]` |
| Parser extraction (adversarial corpus) | Leaf P/R 0.95–1.00 across 8 languages `[measured, N=408 files, docs/validation/v2/e7_results.json]` |
| Field audit on a foreign codebase (lob-core, 574 files) | 22/22 tool surfaces OK after 1 fix; live freshness drill + snapshot tamper detection verified `[measured, docs/validation/v2/LOBCORE_AUDIT.md]` |
| Regression test selection (revert-the-fix) | gin: 10/10 confirmed bugs caught at depth ≥1 with ~74% suite reduction `[pilot, N=10, docs/validation/v2/e2_rts_pilot.json]` |
| Footprint | 6 base packages; `tools/list` schemas 4,710 tokens curated (14 tools) `[measured, N=1 measurement, docs/validation/mcp_tools_tokens_2026-12-17.json]` |

Pending at time of writing: E8 scale (1k/10k/50k, capped-Docker harness ready) — numbers land here only when measured. E3c agentic run stopped at a partial pilot (see table); its token-saving gate was retired by owner correction in favour of epistemic axes (knowledge × history, freshness, dynamics).

## Known limits & negative results

- **Scoped TS resolution did not pass its gate.** Imports-scoped variants gained +14pp cross-file precision at neutral recall (pooled TS, N=4 repos), short of the pre-registered +15pp; not merged. The resolver still falls back to repo-wide name matching, which produces ghost callers (E1 sampling: e.g. click test helpers bound across files). `[measured, N=4 repos, docs/validation/v2/e1_powered.json]`
- **Ranking:** PageRank beats Colmena on Recall@8 in trpc at powered N (N=95 commits); BM25 beats Colmena MRR significantly on gin/fastapi/axum (N=8 repos). A Colmena+PageRank hybrid did not pass its holdout gate → not merged. `[measured, N=8 repos, docs/validation/v2/e4_ranking_ablation.json]`
- **`pack_context` precision:** the trivial seed+direct-imports baseline beats Colmena's touched-token precision on every repo/budget (N=6 repos). Colmena's advantage is recall at low budgets and neighbour relevance, not precision. `[measured, N=6 repos, docs/validation/v2/e5_pack_context.json]`
- **`verify_claim` resolution gap:** qualified targets (`Context.GetInt16`) usually fail to resolve — `_search_nodes`/`symbol_exists` match leaf names only (E10 diagnostic arm 5/26, N=26 claims). Use leaf symbol names. `[measured, N=26 claims, docs/validation/v2/e10_verify_claim_external.json]`
- **Mutation testing:** frozen-population score **0.5333** vs pre-registered gate **0.70** → `FAIL` (ADR-004, N=240 mutants). Hunk-level selection is not promoted; file-level lost zero kills in every recorded run. `[measured, N=240 mutants, docs/validation/v2/e6_mutation_postmortem.md]`
- **Zod RTS at default depth (historic):** 5/12 confirmed bugs at `max_depth=2`; depth 4 reaches 12/12 at much lower reduction. `[pilot, docs/VALIDATION.md §2.2]`
- **Pilots are pilots:** RepoMap head-to-head historic runs, GitNexus/Serena/codebase-memory comparisons, and the E2 gin/click RTS numbers above are small-N; E2 powered runs for zod/axum and the pytest-testmon replica are not yet measured.
- **RSPM:** archived experimental/optional per ADR-002 (not shipped).

## Optional extras

Base install ships only the two runtime dependencies; extras are opt-in and never imported by the base server: `storage` (LadybugDB persistence, `--full` tools), `semantic` (local `fastembed` embeddings), `bench` (benchmark harnesses), `dev` (tests/lint). Install: `python -m pip install -e ".[all]"` from a source checkout.

## Security & trust

Local-first and read-only by default; no required network calls or LLM keys. Repository path containment (`realpath`), symlink/junction skips, a read-only Cypher guard, hard-disabled external diff/textconv drivers **and** hostile-repo `core.fsmonitor` overrides in git helpers, NTFS ADS-aware secret policy in `read_file`, and size-capped snapshot loading. Details: [`REVIEW.md`](REVIEW.md), [`docs/validation/v2/e9_redteam.md`](docs/validation/v2/e9_redteam.md), [`SECURITY.md`](SECURITY.md).

## Documentation

- [`docs/USAGE.md`](docs/USAGE.md) — CLI and MCP setup guide
- [`docs/TOOLS.md`](docs/TOOLS.md) — 14/19 tool inventory and safety notes
- [`docs/VALIDATION.md`](docs/VALIDATION.md) — measured results, methodology, limitations
- [`docs/validation/v2/`](docs/validation/v2/) — v2 raw JSON, pre-registration, deviations
- [`BENCHMARKS.md`](BENCHMARKS.md) — benchmark history and ablations
- [`REVIEW.md`](REVIEW.md) — Phase-1 security/correctness review
- [`SYNTHESIS.md`](SYNTHESIS.md) — campaign synthesis: what survived, what broke, validity envelope
- [`docs/validation/v2/LOBCORE_AUDIT.md`](docs/validation/v2/LOBCORE_AUDIT.md) — live functional audit on lob-core
- [`CONTRIBUTING.md`](CONTRIBUTING.md) · [`CHANGELOG.md`](CHANGELOG.md) · [`docs/adr/`](docs/adr/)

## License

[Apache-2.0](LICENSE) © 2026 devenir-comun contributors.
