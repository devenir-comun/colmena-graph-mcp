# Public Release Checklist

Use this checklist before changing repository visibility or tagging a release.

## 1. Local secrets and environment

- [ ] Confirm `.env` is **not tracked** and never commit it (`.gitignore` already
      excludes `.env`, `.env.local`, `data/*.lbug`, `data/*.duckdb`, coverage artifacts).
- [ ] If a local `.env` ever contained real tokens/keys (Telegram bot token,
      Gemini/NVIDIA API keys, etc.), **rotate/revoke those credentials** and
      replace `.env` contents with placeholders; use [`.env.example`](../.env.example)
      as the safe template.
- [ ] Check secrets in git history and branches before making the repository
      public:
      ```bash
      git log --all -- .env .env.local
      git grep -nE "API_KEY|TOKEN|SECRET|PASSWORD|BEGIN .*PRIVATE KEY" $(git rev-list --all) -- . ':!*.lock' 2>/dev/null | head
      ```
- [ ] Remove/rotate any credentials configured in local agent settings outside
      this repo (for example `~/.config/opencode/opencode.json` provider keys).
      Do not copy those files into the repository or docs.

## 1b. CRITICAL — existing git history contains `.env`

A Judgment Day audit found `.env` objects in historical commits (for example
`e8caf11`, `b75e90d`, `6ed5c3f`) reachable from `master`/some branches/tags,
even though `.env` is absent from the current tree. Treat those credentials as
exposed and rotate/revoke them. Before changing visibility, choose one:

- create a fresh orphan/public repository from the sanitized current tree
  (simplest: no old commits, blobs, branches or tags; if a historical tag is
  wanted, recreate it deliberately on the clean history), or
- rewrite history with a reviewed filter (e.g. `git filter-repo --path .env
  --invert-paths`) across **all** refs and force-push, accepting that every
  commit/tag SHA changes — including `v0.1.0-python-mvp` — which requires
  explicit user approval. Also remove/sanitize any WIP remote branch such as
  `prune/code-intel-slim`.

Do not make the existing remote public until this is resolved and
`git log --all -- .env` returns empty. Review remote branches such as
`prune/code-intel-slim` before publishing as well.

## 2. Repository cleanliness

- [ ] `git status --short --branch` is clean and all intended commits are pushed.
- [ ] Runtime artifacts are untracked/ignored: `.colmena/`, `data/*.lbug`,
      `data/*.duckdb`, `*.egg-info/`, `build/`, `.mypy_cache/`, `.ruff_cache/`.
- [ ] No private workstation paths or usernames in tracked docs/code:
      ```bash
      python - <<'PY'
      import pathlib, re
      pat = re.compile(r"[A-Za-z]:\\Users\\|/Users/[A-Za-z0-9_.-]+/|D:[\\/]+colmena-workflow")
      hits = []
      for p in pathlib.Path('.').rglob('*'):
          if p.is_file() and p.suffix in {'.py', '.md', '.yml', '.yaml', '.toml', '.json'}:
              if any(part in {'.git', '.venv', 'build', 'data', 'dist'} for part in p.parts):
                  continue
              if pat.search(p.read_text(encoding='utf-8', errors='ignore')):
                  hits.append(str(p))
      print("PRIVATE PATH HITS:", hits)
      raise SystemExit(1 if hits else 0)
      PY
      ```
- [ ] Review all branches/tags before changing visibility. GitHub makes every
      branch/tag visible when a repo becomes public. Keep experimental branches
      (`lab/experiments`) only if they are safe and intended to be public.
- [ ] Historical tag `v0.1.0-python-mvp`: its SHA stays unchanged **only** with
      the orphan-repo option; with a full history rewrite it is expected to
      receive a new SHA. Create any new release tag only after the docs/README
      commit and final CI are green.

## 3. Metadata and docs

- [ ] `pyproject.toml`: name/version/description/README/license/classifiers and
      optional extras (`storage`, `analytics`, `polyglot`, `memory`, `bench`,
      `dev`, `all`) match the docs.
- [ ] `README.md` links to `docs/USAGE.md`, `docs/TOOLS.md`,
      `docs/VALIDATION.md`, `docs/PUBLISHING.md`, `BENCHMARKS.md`,
      `CONTRIBUTING.md`, `SECURITY.md`, license and ADRs.
- [ ] `docs/TOOLS.md`: curated 13 / full 18 inventory matches
      `app/mcp_server_full.py`, `tests/test_mcp_profile.py`, and
      `scripts/install_smoke.py`.
- [ ] `docs/VALIDATION.md` reflects the current engine commit and notes sample
      sizes/caveats.
- [ ] `LICENSE` (MIT), `SECURITY.md`, `CONTRIBUTING.md` present.
- [ ] Optional: add repository description/topics on GitHub, e.g.
      `code-intelligence`, `mcp`, `static-analysis`, `test-selection`.

## 4. Verification before publishing

Run in a clean environment, matching CI:

```bash
python -m pip install -e ".[dev]"
ruff check .
mypy app core infra --config-file pyproject.toml
lint-imports --config .importlinter
python scripts/ci_import_check.py
python -m pytest tests/ -q --tb=short
```

Clean base install smoke (no optional extras, from outside the checkout):

```bash
python -m venv .venv-clean
# activate the venv, then:
python -m pip install .
cd /tmp   # or any directory outside the checkout
python -m scripts.ci_import_check
python -m scripts.install_smoke
```

- [ ] GitHub CI is green on the release commit: `lint`, `test`, and
      `install-smoke` matrix (Ubuntu/Windows × Python 3.12/3.14).
- [ ] Verify the installed CLI in the target environment:
      `colmena --help`, `colmena doctor --path <repo>`,
      `colmena mcp install --path <repo> --write`.
- [ ] Verify MCP handshake in your client (curated 13 and optional `--full` 18).
- [ ] Local machine check: `python -m pip show colmena-workflow` points to this
      checkout (editable) or the intended release version; stale global/other
      `colmena` installations are removed/uninstalled.

## 5. Publishing

- [ ] Review `git diff` of the release commit; push master; watch CI.
- [ ] Create a new tag/release after CI succeeds (do not reuse or move
      `v0.1.0-python-mvp` unless explicitly intended).
- [ ] Change GitHub visibility to public only after branch/tag and secret review.
- [ ] Recommended GitHub settings after public: secret scanning, Dependabot
      alerts, branch protection for `master`.
