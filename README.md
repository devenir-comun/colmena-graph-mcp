# Colmena Graph MCP

[![CI](https://github.com/devenir-comun/colmena-graph-mcp/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/devenir-comun/colmena-graph-mcp/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![PyPI](https://img.shields.io/pypi/v/colmena-graph-mcp)](https://pypi.org/project/colmena-graph-mcp/)
[![Glama](https://glama.ai/mcp/servers/devenir-comun/colmena-graph-mcp/badges/score.svg)](https://glama.ai/mcp/servers/devenir-comun/colmena-graph-mcp)

**Local, deterministic, $0-LLM code intelligence MCP server for coding agents** — Python, TypeScript/JavaScript, Go, Rust, C/C++, Java, Kotlin, and C#.

Colmena indexes a repository into a reconstructible structural graph (Python AST; comment/string-masked regex scanners for the other languages) + imports + calls + git co-change, then answers blast-radius, context-packing, PR-risk, and test-selection questions locally. No LLM calls, no telemetry, no external services required by the base install.

<!-- mcp-name: io.github.devenir-comun/colmena-graph-mcp -->

<p align="center">
  <img src="docs/assets/colmena-mcp-hero.jpg" alt="Colmena Graph MCP — Local Code Intelligence for AI Agents by devenir-comun" width="100%">
</p>

## Architecture

![Colmena MCP architecture](docs/assets/colmena-architecture.jpg)

Structural parsers cover Python (built-in `ast`), TypeScript/JavaScript, Go, Rust, C/C++, Java, Kotlin, and C# (regex-based scanners over comment/string-masked source - not full ASTs). `[storage]` optionally adds LadybugDB persistence and Blue-Green snapshots. The default install runs fully in memory with zero required external services.

0.4.0 adds: curated `trace_route` (FastAPI/OpenAPI route → handler → callers → downstream), uniform `compact`/`max_tokens` output budgets on JSON tools, portable gzip graph snapshots (`colmena snapshot`), and an optional `[semantic]` extra for local `fastembed` semantic/hybrid search.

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
- `--full` / `COLMENA_MCP_FULL=1` exposes the 19-tool full profile (requires
  `[storage]` for the 5 LadybugDB-backed tools).
- Base-only `colmena index` also writes a portable `<data-dir>/graph.snapshot.json.gz`
  snapshot (inspect/share with `colmena snapshot`; the server loads it when fresh).
- `[semantic]` is optional: it adds local embeddings for `search_code` semantic/hybrid modes.
- From a source checkout: `python -m pip install -e ".[dev]"` (or `"./all"`).

Requirements: Python `>=3.12` (full test suite on Linux/Windows 3.12; clean-install smoke matrix on Linux/Windows 3.12, 3.13 and 3.14). Base runtime dependencies are only `pydantic` and `structlog` (6 dependency packages installed including transitive deps; no MCP SDK HTTP/OAuth stack).

### Docker

```bash
docker build -t colmena-graph-mcp .
docker run --rm -i -v /path/to/repo:/workspace colmena-graph-mcp
```

The image uses the base runtime only (no LadybugDB); pass
`--build-arg EXTRAS=storage` to include the optional persistence extra.
Mount the target repository at `/workspace` or set `COLMENA_TARGET_REPO`.

### Typical agent workflow

1. **Orient:** `get_system_health` → `get_code_stats` → `search_code`; use `trace_route` for HTTP endpoints.
2. **Understand impact:** `explain_symbol` → `impact_analysis` / `impact_analysis_batch`.
3. **Gather context:** `pack_context(seed_file, token_budget=3000)`.
4. **Choose tests:** `select_tests(changed_files, use_git_diff=True)`; generate coverage contexts for dynamic precision.
5. **Guard a PR:** `pr_risk_report(changed_files, use_git_diff=True)`.
6. **Audit architecture/tests:** `find_hidden_coupling`, `find_coverage_blindspots`, `verify_claim`.
7. **Control output cost:** JSON tools accept `compact: true` and `max_tokens` to bound responses without cutting JSON.

### When to use Colmena (and when not to)

- **Use it for:** multi-file blast radius, token-budgeted graph context, graph + coverage test selection, PR risk/co-change analysis, claim verification and architecture/test audit across eight languages.
- **Skip MCP overhead for:** "where is file X?" or single-file symbol lookup — native `grep`/glob/read tools are faster and cheaper. Our Step-5 LLM smoke (earlier 13-tool profile) showed that on trivial file lookups, adding the schema increased tokens ~4–6× (3-task smoke 6×; 10-task follow-up 4×) and elapsed time vs native tools alone.
- **No LLM required:** indexing, graph queries, impact/ranking, context packing, audit and test selection are deterministic and run locally.

## Curated MCP Tools (14 default / 19 full)

| Phase | Tool | What it does |
|---|---|---|
| Discover | `search_code` | Search functions, classes, and files by name/docstring. |
| Discover | `read_file` | Read repository-contained files (symlink/traversal safe). |
| Discover | `explain_symbol` | Definition, callers, callees, modules, ADR references. |
| Discover | `get_code_stats` | Node/edge/module/file totals. |
| Discover | `get_system_health` | Server, index, storage, coverage and optional-dep status. |
| Discover | `trace_route` | Trace an HTTP route (FastAPI/OpenAPI) to its handler, callers and downstream calls. |
| Impact | `impact_analysis` | Tiered blast radius: L1 direct, L2 transitive, L3 hot/fragile. |
| Impact | `impact_analysis_batch` | Batched blast radius for multiple symbols. |
| Context | `pack_context` | Seed file + signature skeleton of ranked neighbors within a token budget. |
| Safe change | `select_tests` | Ranked minimal regression tests (graph + optional per-test coverage contexts). |
| Safe change | `pr_risk_report` | Risk level/score, impacted files, co-change candidates, required tests. |
| Safe change | `verify_claim` | Deterministic evidence audit for caller/importer/symbol/profile claims. |
| Audit | `find_coverage_blindspots` | High-fan-in/churn files lacking in-process coverage. |
| Audit | `find_hidden_coupling` | Git co-change pairs with no AST edge. |

**`--full` adds (LadybugDB `[storage]`):** `find_circular_dependencies`, `query_code_graph`, `find_hot_functions`, `find_high_coupling_modules`, `get_dependency_chain`.

All 14 curated tools work in a base install without `[storage]` or optional extras. Basic grep/glob/directory-tree helpers are intentionally left to the client's native tools. See [`docs/TOOLS.md`](docs/TOOLS.md) for the full inventory and safety notes.

## Benchmarks (honest summary)

Raw results, methodology, reproduce commands and caveats live in [`docs/VALIDATION.md`](docs/VALIDATION.md) and [`BENCHMARKS.md`](BENCHMARKS.md); machine-readable JSON is in [`docs/validation/`](docs/validation/). The headline in-repo numbers reproduce in one command from a source checkout (needs the `bench` extra for `tiktoken`):

```bash
pip install -e ".[storage,bench]"
python scripts/bench_quick.py --repo click=/path/to/full-clone-of-click
```

| Check | Result |
|---|---|
| Correctness | **299 passed** Windows CI; **298 passed, 1 skipped** Linux CI (Windows-junction-only test); local Windows without symlink support 296 passed, 3 skipped; ruff/mypy/import-linter clean |
| Runtime footprint | Base dependency tree: **6 packages** (`pydantic`, `structlog` + 4 transitive) vs 29 dependency packages with the previous full MCP SDK stack (30 installed including the project); no cryptography/HTTP/OAuth deps |
| MCP context cost | `tools/list` schemas in 0.4.0 (adds `trace_route` + `compact`/`max_tokens`): **4,710 tokens curated** (14 tools, 21.1 KB) vs **6,183 tokens full** (19 tools, 27.7 KB) with `cl100k_base` (Python 3.14; 0.3.0 was 3,378/4,476; @sdsrs/code-graph 7 tools = 2,131 tokens) |
| @sdsrs/code-graph 0.205.0 head-to-head (click/zod/gin/axum) | Competitor: ~2-3.5x faster cold index, AST-scoped call precision, 2,131 schema tokens (7 tools) vs Colmena 4,710 (14 tools). Colmena: ~46-76x smaller snapshot artifact (103-185 KB vs 4.7-13.8 MB SQLite), faster MCP impact query round-trips in sample (1.4-3.5 ms vs 1.9-8.9 ms), much larger test-selection reduction (e.g. axum 53-95% vs ~1.5%; zod ~88% vs ~3%, but zod changed-test recall 0.56 vs 1.0); see §3.9 |
| Memory (optional LadybugDB bulk index) | click peak RSS **133.5 MB** (was 545?561 MB); 133?166 MB end-to-end across six repos with a 64 MiB pool + 1 writer thread |
| Serena 2.1 (LSP MCP) pilot | click project index 4.3 s, 427.6 MB peak RSS, 5.0 MB cache; MCP startup 1.5 s, 3 tools / 952 `cl100k` tokens (REPL interface) |
| codebase-memory-mcp 0.13.0 (WSL2/Linux) | click cold index 2.11 s, 27.5 MB peak RSS, 2.57 MiB index; 17-tool schema 6,364 `cl100k` tokens; Windows wrapper still fails (`could not load saved runtime settings`) |
| pytest-testmon (`click`, 10 commits) | 43.5% mean suite reduction, 100% changed-test-file recall on the 9 commits that changed tests; no `httpx` run (upstream baseline failures) |
| SCIP call-edge ground truth (`zod` pilot) | **67.0%** of mapped call edges corroborated by SCIP type-aware references (96.1% same-file, 54.2% cross-file); 82.7% SCIP call-reference recall — call graph is heuristic |
| LLM E2E lookup smoke (NVIDIA Step-5 preview) | 10 file-lookup tasks on `click`: baseline 10/10, 2,140 mean tokens, 64 s; MCP arm 10/10, 8,536 mean tokens (~4?), 88 s ? schema/extra turn overhead dominated on trivial lookup |
| Impact ranking vs PageRank | Six repos, **N ≥ 35** evaluated commits each: Colmena wins or ties MRR in **6/6** (significant gains in zod, gin, fastapi) |
| `pack_context` vs Aider `RepoMap` | Pilot (5 commits × 4 repos, 2k/4k): Colmena recall higher in **7/8** cells, touched-token precision higher in **8/8** |
| GitNexus 1.6.12 | Cold index + impact pilot measured on click/zod/gin/fastapi; directional Colmena advantage in 3/4 with far fewer output tokens; small-N caveats documented |
| Multi-language RTS | Gin **12/12**; Zod **5/12** at default `max_depth=2` (6/12 at depth 3; 12/12 at depth 4 with 35.3% reduction) |
| Audit | 0 dead-symbol alerts across click/zod/gin/fastapi |
| `verify_claim` | **48/48** internal-consistency checks against the indexed graph (not an external ground-truth or graph-blind-spot test) |

### Known Limits & Negative Results

- **PageRank nuance:** on `trpc`, PageRank has significantly higher Recall@8 than Colmena; MRR is not worse. No PageRank hybrid was merged.
- **Zod RTS at default depth:** only 5/12 confirmed bugs hit at `max_depth=2`; depth 3 only reaches 6/12, while `max_depth=4` reaches 12/12 but with much lower suite reduction (35.3% vs 89.5%).
- **Call graph is heuristic:** the SCIP `zod` pilot found 67.0% of mapped call edges corroborated (96.1% same-file, 54.2% cross-file); name collisions create false callers. `impact_analysis` callers are candidates, and `verify_claim` checks consistency against the indexed graph — not independent semantic truth.
- **Mutation testing:** historical frozen-population score **0.5333** vs pre-registered gate **0.70** → verdict `FAIL`; hunk-level recall remains unpromoted.
- **`pack_context`:** improves touched-token precision but file-level precision is low; it is a discovery/context tool, not a change oracle.
- **Pilots are pilots:** RepoMap (5 commits/repo), GitNexus impact (1–2 commits/repo), Serena (single repo `click`), SCIP (single TS repo `zod`), codebase-memory-mcp (single repo `click`, Linux/WSL), and pytest-testmon (10 recent `click` commits) are small, non-statistically-powered samples; GitNexus FTS was unavailable on Windows and 1.6.3 crashed natively.
- **Peak RSS:** in-memory ontology building peaks around ~74 MB on `click`; the optional LadybugDB bulk index now peaks at **133.5 MB** end-to-end on `click` and 133–166 MB across six repos (previously 545–561 MB) after bounding the buffer pool to 64 MiB with one writer thread; post-index resident memory is ~83 MB.
- **Still pending / limited:** pytest-testmon was measured on `click` only (the `httpx` baseline suite failed under the pinned deps used here); codebase-memory-mcp works on Linux/WSL but its Windows wrapper still fails before tool execution (`could not load saved runtime settings`); LLM E2E is only a file-lookup smoke (10 tasks: both arms 10/10, MCP ~4? tokens), not a SWE-bench pass-rate claim; cross-file TypeScript call resolution needs import/type scoping.
- **RSPM:** archived experimental/optional per `ADR-002` (not shipped in MVP).

## Optional Extras

Base install ships only the two runtime dependencies (`pydantic`, `structlog`); extras are opt-in.

| Extra | What it adds |
|---|---|
| `storage` | `real_ladybug` persistent graph, Blue-Green snapshots, `--full` graph tools |
| `semantic` | `fastembed` local embeddings for `search_code` semantic/hybrid modes; downloads a model on first use; not in base |
| `bench` | MCP client (`mcp`), `psutil` process sampling and `tiktoken` token counting for benchmark harnesses |
| `dev` | MCP client, pytest, ruff, mypy, import-linter, `psutil`, `real_ladybug` (LadybugDB tests) |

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
