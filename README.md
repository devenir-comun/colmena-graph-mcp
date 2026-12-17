# Colmena Graph MCP

[![CI](https://github.com/devenir-comun/colmena-mcp/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/devenir-comun/colmena-mcp/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![PyPI](https://img.shields.io/pypi/v/colmena-graph-mcp)](https://pypi.org/project/colmena-graph-mcp/)

**Local, deterministic, $0-LLM code intelligence MCP server for coding agents** — Python, TypeScript/JavaScript, Go, Rust, C/C++, Java, Kotlin, and C#.

Colmena indexes a repository into a reconstructible structural graph (Python AST; comment/string-masked regex scanners for the other languages) + imports + calls + git co-change, then answers blast-radius, context-packing, PR-risk, and test-selection questions locally. No LLM calls, no telemetry, no external services required by the base install.

<!-- mcp-name: io.github.devenir-comun/colmena-graph-mcp -->

<p align="center">
  <img src="docs/assets/colmena-mcp-hero.jpg" alt="Colmena Graph MCP — Local Code Intelligence for AI Agents by devenir-comun" width="100%">
</p>

## Architecture

![Colmena MCP architecture](docs/assets/colmena-architecture.jpg)

Structural parsers cover Python (built-in `ast`), TypeScript/JavaScript, Go, Rust, C/C++, Java, Kotlin, and C# (regex-based scanners over comment/string-masked source — not full ASTs; the `[polyglot]` tree-sitter grammars are not wired into the default dispatch). `[storage]` optionally adds LadybugDB persistence and Blue-Green snapshots. The default install runs fully in memory with zero required external services.

## Quick Start

```bash
pip install colmena-graph-mcp   # or: uv tool install colmena-graph-mcp
colmena init --path /path/to/repo
colmena index --path /path/to/repo
colmena mcp install --path /path/to/repo --client opencode --write
```

- `mcp install` prints the client config; `--write` merges it into the
  file the client actually reads (OpenCode: `opencode.json` →
  `mcp.servers.colmena`; Claude Code: `.mcp.json` → `mcpServers.colmena`).
  The emitted command is the stable `colmena-graph-mcp` entry point (or `uvx`
  when running under `uvx`), never a cache interpreter path.
- `--full` / `COLMENA_MCP_FULL=1` exposes the 18-tool full profile (requires
  `[storage]` for the 5 LadybugDB-backed tools).
- From a source checkout: `python -m pip install -e ".[dev]"` (or `"./all"`).

Requirements: Python `>=3.12` (CI covers Linux and Windows on 3.12, 3.13, 3.14).

### Typical agent workflow

1. **Orient:** `get_system_health` → `get_code_stats` → `search_code`.
2. **Understand impact:** `explain_symbol` → `impact_analysis` / `impact_analysis_batch`.
3. **Gather context:** `pack_context(seed_file, token_budget=3000)`.
4. **Choose tests:** `select_tests(changed_files, use_git_diff=True)`; generate coverage contexts for dynamic precision.
5. **Guard a PR:** `pr_risk_report(changed_files, use_git_diff=True)`.
6. **Audit architecture/tests:** `find_hidden_coupling`, `find_coverage_blindspots`, `verify_claim`.

### When to use Colmena (and when not to)

- **Use it for:** multi-file blast radius, token-budgeted graph context, graph + coverage test selection, PR risk/co-change analysis, claim verification and architecture/test audit across eight languages.
- **Skip MCP overhead for:** "where is file X?" or single-file symbol lookup — native `grep`/glob/read tools are faster and cheaper. Our Step-5 LLM smoke showed that on trivial file lookups, adding the 13-tool schema increased tokens ~6× and elapsed time vs native tools alone.
- **No LLM required:** indexing, graph queries, impact/ranking, context packing, audit and test selection are deterministic and run locally.

## Curated MCP Tools (13 default / 18 full)

| Phase | Tool | What it does |
|---|---|---|
| Discover | `search_code` | Search functions, classes, and files by name/docstring. |
| Discover | `read_file` | Read repository-contained files (symlink/traversal safe). |
| Discover | `explain_symbol` | Definition, callers, callees, modules, ADR references. |
| Discover | `get_code_stats` | Node/edge/module/file totals. |
| Discover | `get_system_health` | Server, index, storage, coverage and optional-dep status. |
| Impact | `impact_analysis` | Tiered blast radius: L1 direct, L2 transitive, L3 hot/fragile. |
| Impact | `impact_analysis_batch` | Batched blast radius for multiple symbols. |
| Context | `pack_context` | Seed file + signature skeleton of ranked neighbors within a token budget. |
| Safe change | `select_tests` | Ranked minimal regression tests (graph + optional per-test coverage contexts). |
| Safe change | `pr_risk_report` | Risk level/score, impacted files, co-change candidates, required tests. |
| Safe change | `verify_claim` | Deterministic evidence audit for caller/importer/symbol/profile claims. |
| Audit | `find_coverage_blindspots` | High-fan-in/churn files lacking in-process coverage. |
| Audit | `find_hidden_coupling` | Git co-change pairs with no AST edge. |

**`--full` adds (LadybugDB `[storage]`):** `find_circular_dependencies`, `query_code_graph`, `find_hot_functions`, `find_high_coupling_modules`, `get_dependency_chain`.

All 13 curated tools work in a base install without `[storage]` or `[analytics]`. Basic grep/glob/directory-tree helpers are intentionally left to the client's native tools. See [`docs/TOOLS.md`](docs/TOOLS.md) for the full inventory and safety notes.

## Benchmarks (honest summary)

Raw results, methodology, reproduce commands and caveats live in [`docs/VALIDATION.md`](docs/VALIDATION.md) and [`BENCHMARKS.md`](BENCHMARKS.md); machine-readable JSON is in [`docs/validation/`](docs/validation/). The headline in-repo numbers reproduce in one command from a source checkout (needs the `bench` extra for `tiktoken`):

```bash
pip install -e ".[storage,bench]"
python scripts/bench_quick.py --repo click=/path/to/full-clone-of-click
```

| Check | Result |
|---|---|
| Correctness | **260 passed, 3 skipped** Windows; **263 passed** Linux CI (skips are symlink tests on Windows); ruff/mypy/import-linter clean |
| MCP context cost | `tools/list` schemas: **1,708 tokens curated** (13 tools, 7.7 KB) vs **2,204 tokens full** (18 tools, 10.0 KB) with `cl100k_base` (Python 3.12; 1,692/2,188 on 3.13 — serialization varies slightly by interpreter/SDK) |
| Serena 2.1 (LSP MCP) pilot | click project index 4.3 s, 427.6 MB peak RSS, 5.0 MB cache; MCP startup 1.5 s, 3 tools / 952 `cl100k` tokens (REPL interface) |
| codebase-memory-mcp | Windows native CLI/MCP attempt blocked: `could not load saved runtime settings` (0.13.0 and 0.12.1); no benchmark claim made |
| LLM E2E smoke (NVIDIA Step-5 preview) | 3 file-lookup tasks on `click`: baseline 3/3, 1,565 mean tokens, 35 s; MCP arm 3/3, 9,420 mean tokens, 87 s ? schema/agent overhead dominated on trivial tasks |
| Impact ranking vs PageRank | Six repos, **N ≥ 35** evaluated commits each: Colmena wins or ties MRR in **6/6** (significant gains in zod, gin, fastapi) |
| `pack_context` vs Aider `RepoMap` | Pilot (5 commits × 4 repos, 2k/4k): Colmena recall higher in **7/8** cells, touched-token precision higher in **8/8** |
| GitNexus 1.6.12 | Cold index + impact pilot measured on click/zod/gin/fastapi; directional Colmena advantage in 3/4 with far fewer output tokens; small-N caveats documented |
| Multi-language RTS | Gin **12/12**, Zod **5/12** at default `max_depth=2` (100% at `max_depth=4` with lower reduction) |
| Audit | 0 dead-symbol alerts across click/zod/gin/fastapi |
| `verify_claim` | **48/48** internal-consistency checks against the indexed graph (not an external ground-truth or graph-blind-spot test) |

### Known Limits & Negative Results

- **PageRank nuance:** on `trpc`, PageRank has significantly higher Recall@8 than Colmena; MRR is not worse. No PageRank hybrid was merged.
- **Zod RTS at default depth:** only 5/12 confirmed bugs hit at `max_depth=2`; `max_depth=4` reaches 12/12 but with much lower suite reduction.
- **Mutation testing:** historical frozen-population score **0.5333** vs pre-registered gate **0.70** → verdict `FAIL`; hunk-level recall remains unpromoted.
- **`pack_context`:** improves touched-token precision but file-level precision is low; it is a discovery/context tool, not a change oracle.
- **Pilots are pilots:** RepoMap (5 commits/repo), GitNexus impact (1–2 commits/repo) and Serena (single repo `click`) are small, non-statistically-powered samples; GitNexus FTS was unavailable on Windows and 1.6.3 crashed natively.
- **Peak RSS nuance:** in-memory ontology building peaks around ~74 MB on `click`; the ~545 MB cold-index peak is a transient working-set spike during the optional LadybugDB bulk insert (post-index resident ~83 MB), and reducing it is an open optimization.
- **Pending baselines:** pytest-testmon click/httpx run is not executed yet (`scripts/benchmark_testmon.py` included); Serena pilot is measured on click only (Python/LSP); codebase-memory-mcp failed natively on Windows before command execution (`could not load saved runtime settings`); SCIP ground-truth and Zod RTS/RSS follow-ups remain open. LLM E2E is only a smoke on 3 trivial file-lookup tasks; it is not a SWE-bench pass-rate claim.
- **RSPM:** archived experimental/optional per `ADR-002` (not shipped in MVP).

## Optional Extras

| Extra | What it adds |
|---|---|
| `storage` | `real_ladybug` persistent graph, Blue-Green snapshots, `--full` graph tools |
| `analytics` | `duckdb` optional ontology export via `scripts/build_code_ontology.py` (no SQL MCP tool) |
| `polyglot` | optional tree-sitter grammars |
| `memory` | optional verifiable rule store (`colmena memory`) |
| `bench` | `psutil` process sampling for benchmark harnesses |
| `dev` | pytest, ruff, mypy, import-linter, storage, analytics |

```bash
python -m pip install -e ".[all]"
```

## Security & Trust

- Local-first and read-only by default; no required network calls or LLM keys.
- Repository path containment (`realpath`), symlink skips, read-only Cypher guard, and hard-disabled external diff/textconv drivers in git helpers.
- Report vulnerabilities privately via GitHub Private Vulnerability Reporting; see [`SECURITY.md`](SECURITY.md).

## Documentation

- [`docs/USAGE.md`](docs/USAGE.md) — full CLI and MCP setup guide
- [`docs/TOOLS.md`](docs/TOOLS.md) — 13/18 tool inventory and safety notes
- [`docs/VALIDATION.md`](docs/VALIDATION.md) — measured results and limitations
- [`BENCHMARKS.md`](BENCHMARKS.md) — benchmark methodology, ablations and historical negative results
- [`docs/PUBLISHING.md`](docs/PUBLISHING.md) — release/PyPI publishing checklist
- [`CONTRIBUTING.md`](CONTRIBUTING.md) — development setup, architecture rules and PR checklist
- [`CHANGELOG.md`](CHANGELOG.md) — release notes
- [`docs/adr/`](docs/adr/) — architecture decision records
- [`docs/BRANDING.md`](docs/BRANDING.md) — brand assets, palette, typography and usage notes

## License

[Apache-2.0](LICENSE) © 2026 devenir-comun contributors.
