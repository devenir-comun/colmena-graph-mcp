# Colmena Workflow — Usage Guide

This guide covers installation, CLI commands, the MCP server, workspace files,
and troubleshooting for local or CI use.

## Requirements

- Python **3.12+** (CI covers 3.12 and 3.14 on Linux and Windows).
- Base runtime dependencies are only `mcp` and `structlog`.
- No external services, LLM keys, vector database, Redis, NATS, or network
  access are required for the core.

## Install

### Base install (minimal, in-memory)

```bash
python -m pip install .
# or editable for development:
python -m pip install -e .
```

The base package builds the ontology in memory. Optional persistence and
analysis extras are lazy-loaded:

```bash
python -m pip install -e ".[storage,analytics,memory,dev]"
# all extras: storage, analytics, polyglot, memory, bench, dev
python -m pip install -e ".[all]"
```

| Extra | Adds | Use |
|---|---|---|
| `storage` | `real_ladybug` | Persistent graph (`core.lbug`), Blue-Green swaps, Cypher queries |
| `analytics` | `duckdb` | Optional DuckDB ontology export (`scripts/build_code_ontology.py`); no SQL MCP tool |
| `polyglot` | `tree-sitter` grammars | Optional grammar-backed parsing paths |
| `memory` | `pydantic` | Optional verifiable rule store (`colmena memory`) |
| `bench` | `psutil` | Windows/Linux process sampling in benchmark harnesses |
| `dev` | pytest, ruff, mypy, import-linter, storage, analytics | Development and CI checks |

> Use the virtualenv/interpreters's `python -m pip`, and invoke `colmena` from
> the same environment (or `python -m scripts.colmena_cli`). If an older
> global `colmena` installation exists, reinstall this checkout in the active
> environment before testing.

### Editable local development (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[all]"
colmena --help
colmena doctor --path .
```

### Editable local development (Linux/macOS)

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[all]"
colmena --help
colmena doctor --path .
```

## Quick Start

```bash
colmena init --path /path/to/repo     # creates .colmena/config.json
colmena index --path /path/to/repo    # builds + persists graph if [storage] is installed
colmena doctor --path /path/to/repo   # checks deps, index freshness, source count
colmena stats --path /path/to/repo
colmena search build_ontology --path /path/to/repo
colmena impact build_ontology --path /path/to/repo
colmena audit --path /path/to/repo --format md
```

Without `[storage]`, `colmena index` still succeeds: it builds the in-memory
graph, writes index metadata, and prints the install hint. `colmena doctor`
reports `FRESH`, `STALE`, or `NOT INDEXED` based on git `HEAD`, newest source
mtime, and the source-tree signature. Re-run `colmena index` after changes, or
run `colmena index` from a post-commit hook.

## Workspace files

`colmena init` creates `<repo>/.colmena/`. If `.colmena/` does not exist,
commands fall back to `<repo>/data/`.

| Path | Meaning |
|---|---|
| `.colmena/config.json` | target repository + schema metadata |
| `.colmena/index_meta.json` | git HEAD, source signature, newest mtime, timestamp |
| `.colmena/core.active` / `core_v*.lbug` | active persistent LadybugDB snapshot (optional storage) |
| `.colmena/coverage_contexts.json` | dynamic per-test coverage contexts (optional) |
| `.colmena/coverage_contexts.manifest.json` | coverage generation provenance/mode/mtime/hash |
| `.colmena/profiles.json` | optional boundary profiles (`colmena profile`) |
| `.colmena/memory/rules.json` | optional verifiable rule store (`colmena memory`) |
| `.colmena/mcp.opencode.json` | generated OpenCode MCP config (`colmena mcp install --client opencode --write`) |
| `.mcp.json` | generated/merged Claude Code MCP config (`colmena mcp install --client claude --write`) |

All runtime files under `.colmena/`, `data/*.lbug`, `data/*.duckdb`, and
coverage context artifacts are gitignored; never commit them.

## CLI reference

Run `colmena <command> --help` for full options.

| Command | What it does |
|---|---|
| `colmena init [--path P]` | Create `.colmena/` workspace / config |
| `colmena index [--path P]` | Build ontology, persist LadybugDB when available, write freshness metadata |
| `colmena build-ontology [--path P]` | Build AST/import/call ontology in memory |
| `colmena search <query> [--limit N] [--path P]` | Search functions, classes, files (JSON output) |
| `colmena impact <symbol> [--path P]` | Blast radius (direct, transitive, hot/fragile) |
| `colmena stats [--path P]` | Node/edge/module counts |
| `colmena doctor [--path P]` | Installation, optional deps, index freshness, source count |
| `colmena health [--path P]` | Core import/guard/target health check |
| `colmena run-tests [test_path] [--path P]` | Run pytest with structured output (requires dev deps) |
| `colmena coverage [--threshold N] [--path P]` | Coverage analysis (requires dev deps) |
| `colmena coverage-contexts [--path P] [--source DIR]... [--out FILE] [--mode fast\|safe] [--pytest-arg ARG]... [--strict-pytest]` | Generate compact per-test line coverage contexts + manifest for `select_tests` |
| `colmena coverage-drift [--path P] [--json] [--min-commits N] [--min-changed-files N] [--min-changed-hunks N]` | Inspect drift between manifest and git history |
| `colmena coverage-refresh [--path P] [--mode fast\|safe] [--background] [--force]` | Refresh stale coverage contexts when drift thresholds are crossed |
| `colmena profile [--path P] [--profile fastapi\|openapi\|event-bus]... [--persist] [--json]` | Extract cross-language boundary profiles (routes, channels, schemas) |
| `colmena audit [--path P] [--format md\|json]` | Dead symbols, hidden coupling, blindspots, dead files |
| `colmena memory ingest\|lookup\|apply\|prune\|list ...` | Optional verifiable rule store (requires `[memory]`) |
| `colmena serve [--path P] [--full]` | Start MCP stdio server |
| `colmena mcp install [--path P] [--full] [--client opencode\|claude] [--write]` | Print/write MCP client config |

### Audit

```bash
colmena audit --path /path/to/repo --format md --max-symbols 15
colmena audit --path /path/to/repo --format json > audit.json
```

The audit excludes docs/docs_src/examples/example/bench/testdata/benchmarks/scripts/archive trees by default,
recognizes common entry decorators, exported APIs, callbacks/referenced
functions and overloaded methods, and reports dead symbols + implicit coupling
from git history. A quiet report is intentionally conservative: "not reported"
does not prove every symbol is alive under reflection/dynamic dispatch.

### Dynamic test coverage contexts

```bash
colmena coverage-contexts --path /path/to/repo --mode safe
colmena coverage-drift --path /path/to/repo
colmena coverage-refresh --path /path/to/repo --force
```

`fast` mode uses a targeted subset and marks contexts partial; `safe` runs the
full target suite. Manifest metadata tells `select_tests`/`pr_risk_report` whether
coverage is `fresh`, `partial`, `stale`, or `missing`. Without fresh contexts,
selection falls back to static imports + call graph + convention. Hunk-level
selection (`changed_lines` / `use_git_diff=True`) is the precise mode;
`granularity="enclosing_symbol"` widens to any test covering the enclosing
function/method. `COLMENA_AUTO_COVERAGE_REFRESH=1` enables background fast
refresh when tools see missing/stale coverage.

### Profiles and memory (optional)

```bash
# Boundary profiles: FastAPI routes, OpenAPI schemas, event-bus channels
colmena profile --path /path/to/repo --profile fastapi --profile openapi --persist --json

# Verifiable rule store (requires [memory])
colmena memory list --path /path/to/repo
```

`colmena memory ingest --input rule.json` accepts a JSON object with
`rule_text`, `failure`, optional `scope`/`rule_id`; `lookup`, `apply`, `prune`
and `list` manage stored rules under `.colmena/memory/`.

## MCP integration

### Generated config

```bash
colmena mcp install --path /path/to/repo --client opencode --write
cat /path/to/repo/.colmena/mcp.opencode.json

colmena mcp install --path /path/to/repo --client claude --write
cat /path/to/repo/.mcp.json
# also: --full to expose all 18 tools
```

`--client opencode` (default) prints the OpenCode config using the active Python
interpreter, `-P`, `-m app.mcp_server_full`, `cwd` set to the target repository,
and `COLMENA_TARGET_REPO`:

```json
{
  "mcp": {
    "colmena": {
      "type": "local",
      "command": ["python", "-P", "-m", "app.mcp_server_full"],
      "cwd": "/path/to/repo",
      "environment": {
        "COLMENA_TARGET_REPO": "/path/to/repo"
      }
    }
  }
}
```

`--client claude` prints a Claude Code `.mcp.json`-compatible entry using
`{"mcpServers": {"colmena": {"command": "<python>", "args": ["-P", "-m",
"app.mcp_server_full"], "env": {"COLMENA_TARGET_REPO": "/path/to/repo"}}}}`.
With `--write`, OpenCode writes `.colmena/mcp.opencode.json` and Claude writes
or safely merges `colmena` into `.mcp.json` without removing other servers.

Some clients wrap MCP servers under `{"mcp": {"servers": {"colmena": { ... }}}}`
or expect `.mcp.json` at the project root; use the matching `--client` format.
Keep `COLMENA_TARGET_REPO` (and `cwd` for OpenCode) pointing at the target repo.
Do not set `PYTHONPATH` to the target repo: `-P` plus an installed Colmena
package prevents a repository's own `app/`, `core/`, `infra/` or `scripts/`
packages from shadowing Colmena.

### Manual stdio run

```bash
colmena serve --path /path/to/repo            # curated 13-tool profile
colmena serve --path /path/to/repo --full     # all 18 tools
colmena-mcp                                    # equivalent entrypoint; respects env/cwd
```

Environment variables:

| Variable | Effect |
|---|---|
| `COLMENA_TARGET_REPO` | Repository served by the MCP server (default: process cwd) |
| `COLMENA_MCP_FULL` | `1`/`true`/`yes`/`on` exposes all 18 tools |
| `COLMENA_AUTO_COVERAGE_REFRESH` | `1` allows background fast coverage refresh on missing/stale contexts |
| `COLMENA_BENCH_CACHE` | Cache directory for `scripts/benchmark_e2e.py` |

See [`TOOLS.md`](TOOLS.md) for the curated 13 tools and full 18-tool inventory.

## Typical agent workflows

1. **Orient:** `get_system_health` -> `get_code_stats` -> `search_code`.
2. **Understand impact:** `explain_symbol` -> `impact_analysis` / `impact_analysis_batch`.
3. **Gather context:** `pack_context(seed_file, token_budget=3000)`.
4. **Choose tests:** `select_tests(changed_files, use_git_diff=True)`; generate coverage contexts for precision.
5. **Guard a PR:** `pr_risk_report(changed_files, use_git_diff=True)`; inspect `probable_cochanges`, `suggested_cochanges`, `required_tests`, `coverage`.
6. **Verify claims:** `verify_claim(claim_type, target)` before relying on an agent claim about callers/imports/endpoints/channels.

CLI equivalents: `colmena search`, `colmena impact`, `colmena audit`, and
`colmena coverage-contexts`.

## Verification and smoke tests

```bash
python scripts/ci_import_check.py
ruff check .
mypy app core infra --config-file pyproject.toml
lint-imports --config .importlinter
python -m pytest tests/ -q
python -m scripts.install_smoke
```

`python -m scripts.install_smoke` creates a temporary target repo outside the
checkout and exercises CLI init/index/doctor, staleness detection, `mcp install`,
and real MCP stdio handshakes for both the curated (13) and full (18) profiles.
It is intended to run after installing the package, ideally in a clean venv.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `colmena` shows old commands or wrong package | Reinstall this checkout in the active Python: `python -m pip install -e ".[all]"`; check `python -m pip show colmena-workflow` and use the same interpreter/venv. |
| `ModuleNotFoundError: app` when starting MCP | Install Colmena in the interpreter used by the client and reference its Python path; use `-P` and `COLMENA_TARGET_REPO`, not cwd `PYTHONPATH` tricks. |
| `doctor` says `Index: NOT INDEXED` | Run `colmena index --path <repo>`. |
| `doctor` says `Index: STALE` | Source files changed after indexing; re-run `colmena index --path <repo>`. |
| `select_tests` says coverage `missing`/`stale` | Run `colmena coverage-contexts --path <repo>` or `colmena coverage-refresh --path <repo> --force`. |
| `storage`/`analytics` optional warnings | Install the relevant extra: `python -m pip install -e ".[storage,analytics]"`; the base profile works without them. |
| MCP server still reports an old commit after edits | Restart/reload the MCP server process in your client; check `get_system_health.server_commit`. |

For a public release checklist see [`PUBLISHING.md`](PUBLISHING.md); for
measured validation numbers see [`VALIDATION.md`](VALIDATION.md).
