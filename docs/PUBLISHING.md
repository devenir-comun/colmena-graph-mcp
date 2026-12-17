# Release & Publishing Checklist

Use this checklist before tagging a release or changing repository visibility.
This repository starts from a clean initial history; never import old private
archives, branches, tags, or local artifacts into it.

## 1. Repository hygiene

- [ ] `git status --short --branch` is clean and `main` is pushed.
- [ ] `.env`, `.env.local`, and other local secrets are untracked and ignored
      (`.env.*` is ignored; only `.env.example` is tracked).
- [ ] Runtime artifacts are untracked/ignored: `.colmena/`, `data/*.lbug`,
      `coverage_contexts*.json`, `benchmark-results/`, caches.
- [ ] No private workstation paths or usernames in tracked files, including
      `.json` reports. The CI public-hygiene check scans code, docs and JSON.
- [ ] `git log --all -- .env` returns empty and `git log --all --oneline` shows
      only the clean public history.
- [ ] No secrets were ever committed in this repository. If a local secret was
      exposed elsewhere, rotate/revoke it; do not rewrite or import old history.

## 2. Verification

Run the same checks as CI on the release commit:

```bash
ruff check .
mypy app core infra --config-file pyproject.toml
lint-imports --config .importlinter
python scripts/ci_import_check.py
python -m pytest tests/ -q --tb=short
```

Clean-install smoke from a built artifact (no optional extras):

```bash
python -m venv /tmp/colmena-clean
/tmp/colmena-clean/bin/pip install dist/*.whl
cd /tmp && /tmp/colmena-clean/bin/python -m scripts.install_smoke
```

Verify MCP handshakes expose exactly **14 curated** tools by default and
**19 full** tools with `--full` / `COLMENA_MCP_FULL=1`, and that the curated
profile works without `[storage]` or optional extras.

## 3. Version and release commit

- [ ] `pyproject.toml` version matches the release tag (next release is
      `v0.4.0`; `v0.2.1`-`v0.3.0` were previous `colmena-graph-mcp` releases and
      `v0.2.0` was consumed by the legacy `colmena-mcp` distribution ? do not
      move or reuse those tags).
- [ ] `README.md`, `CHANGELOG.md`, `docs/VALIDATION.md`, and
      `docs/validation/*.json` reflect the release commit and test/CI numbers.
- [ ] `.github/workflows/ci.yml` is green on `main` for Linux/Windows and
      Python 3.12/3.13/3.14.
- [ ] GitHub Actions `release.yml` is enabled on `v*.*.*` tags.

## 4. PyPI Trusted Publishing (OIDC)

Before pushing the first release tag, configure the **pending trusted
publisher** on PyPI for project `colmena-graph-mcp`:

- Owner: the GitHub organization hosting this repository (`devenir-comun`)
- Repository: `colmena-graph-mcp`
- Workflow filename: `release.yml`
- Environment name: `pypi`

Create the GitHub `pypi` environment with protection rules for `main`/tags.
No PyPI API token is stored in GitHub Secrets; the workflow uses
`id-token: write` and `pypa/gh-action-pypi-publish`.

## 5. Publish

```bash
git tag -a v0.4.0 -m "v0.4.0 - route tracing, output budgets, semantic extra, snapshots"
git push origin v0.4.0
```

The release workflow builds the wheel/sdist, runs `twine check`, installs the
wheel into a clean venv and runs the install smoke from outside the checkout,
publishes to PyPI, and creates the GitHub Release with the built artifacts.

After the workflow succeeds:

- [ ] `python -m pip install colmena-graph-mcp==0.4.0` works in a clean venv.
- [ ] `colmena --help`, `colmena doctor --path <repo>`, and
      `colmena mcp install --path <repo> --client opencode` work from the wheel.
- [ ] Verify the PyPI page links to the new repository and Apache-2.0
      license.

## 6. Repository settings after launch

- [ ] Recommended visibility: public (only after the release commit and CI are
      green; the project history is clean from the start).
- [ ] Branch protection on `main` (require CI checks, no force pushes).
- [ ] Enable secret scanning, push protection, Dependabot alerts/security
      updates, Private Vulnerability Reporting, and issue templates.
- [ ] Keep any old private archive repository separate, private, and
      restricted; never link it from release artifacts or transfer its history
      into this repository.
