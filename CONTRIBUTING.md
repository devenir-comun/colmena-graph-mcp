# Contributing to Colmena MCP

Thank you for contributing to **Colmena MCP**, the local deterministic code-intelligence MCP server. The MVP favors a small, installable core over laboratory breadth: base runtime dependencies are only `pydantic` and `structlog`; external storage and benchmark/test tooling are optional extras.

## Local Setup

```bash
python -m venv .venv
# Activate your virtualenv, then:
pip install -e ".[dev]"          # tests + lint + optional storage for LadybugDB tests
colmena init --path .
colmena index --path .
colmena doctor --path .
python -m pytest tests/ -q
```

## Architecture Rules (Enforced in CI)

- **Base install stays minimal:** `pydantic>=2.12.0` and `structlog>=24.1.0` only. The MCP stdio runtime (`app/mcp_runtime.py`) uses only the standard library + pydantic; `mcp` is a dev/bench client dependency and must not be imported by the server. Optional imports (`real_ladybug`, `psutil`; `fastembed` only behind `[semantic]`) must be guarded or lazy; `python scripts/ci_import_check.py` must pass in a bare install.
- `core/` is pure domain: it **must never** import `infra` or `app` (enforced by [`.importlinter`](.importlinter)).
- `infra/` **must never** import `app`.
- **MCP profile:** the default toolset is the curated 14-tool profile in `app/mcp_server_full.py`; `--full` / `COLMENA_MCP_FULL=1` opts into the extended 19-tool surface. Keep curated tools base-install safe (no storage dependency). Do not add default tools casually — every default tool costs agent selection accuracy.
- **Benchmarks and experiments** (mutation/coverage/scale/e2e harnesses, RSPM, platform experiments) are preserved in the historical lab archive (not shipped in this product tree). Keep their evidence documented in `BENCHMARKS.md` and `docs/adr/`.

## Verification Checklist Before Opening a PR

Run the same core checks as [`.github/workflows/ci.yml`](.github/workflows/ci.yml):

```bash
ruff check .
mypy app core infra --config-file pyproject.toml
lint-imports --config .importlinter
python scripts/ci_import_check.py
python -m pytest tests/ -q --tb=short
```

CI also runs a UTF-8 validation and a public-hygiene check for private workstation paths; keep new files clean.

Clean-install smoke test (matches the CI matrix: Linux + Windows, Python 3.12 and 3.14):

```bash
python -m venv .venv-clean
# activate it (Windows: .venv-clean\Scripts\activate), then:
pip install .
python -m scripts.ci_import_check
cd <a temp dir outside the checkout> && python -m scripts.install_smoke
```

## Development Conventions

- **TDD:** write a failing test before implementing a fix or feature.
- **Conventional Commits:** use `feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`.
- **No private paths or secrets:** never commit `.env`, `.lbug` runtime files, or absolute workstation paths.
- **Document architectural decisions:** significant storage, protocol, or benchmark-policy changes belong in `docs/adr/`.
- **Index freshness:** `colmena index` writes `<data-dir>/index_meta.json` (`.colmena/` after `init`, else `data/`); changes to index layout should keep `colmena doctor` staleness detection accurate (git `HEAD`, source mtime and source-tree signature).
