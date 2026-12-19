# Validation Campaign v2 — Pre-Registration

- **Status:** FROZEN before any v2 experiment result is produced. This file is
  committed first; experiment JSON lands only in later commits.
- **Date:** 2026-12-18
- **Product commit at registration:** `02cc391` (v0.4.0, `main`)
- **Headline version under audit:** 0.4.0
- **Random seed (all sampling / bootstrap):** `20261218`
- **Claim taxonomy (mandatory in every deliverable):**
  - `[measured, N=…, CI]` — statistically powered experiment with raw JSON in
    `docs/validation/v2/`.
  - `[pilot, N=…]` — small-N run; no powered claim may be derived from it.
  - `[design claim]` — architectural intent, not evidence.
  - `internal consistency` — Colmena checked against its own indexed graph.
    This is never stated as external truth.

## 0. Non-negotiable invariants

1. Install base stays exactly `pydantic` + `structlog` (6 installed packages
   including transitive deps). No new runtime dependency in any v2 PR.
   Oracles and measurement tools (SCIP, tree-sitter, testmon, Aider,
   @sdsrs/code-graph) live only in dev/bench extras or external isolated
   installs and are never imported by `app/`, `core/`, or `infra/`.
2. Read-only / local-first posture; MCP wire compatibility; ruff + mypy +
   import-linter + pytest green in every PR.
3. Gates below do not move after results are seen. A gate change requires a
   new dated pre-registration revision explaining why, committed before the
   affected experiment is (re-)run, and both verdicts reported.
4. FAILs are reported with the same detail as PASSes. No optimisation for
   flattering numbers, no cherry-picking of repos/commits/tasks after seeing
   outcomes. Every deviation is appended to
   `docs/validation/v2/DEVIATIONS.md` with date, reason, and affected
   experiments.
5. Every experiment emits: raw JSON in `docs/validation/v2/`, an environment
   record, source commit SHAs, a reproduction command, and the claim label
   above. Numbers without `N` and a raw-JSON link must not appear in
   README/docs.

## 1. Environment at registration (recorded, re-recorded per run)

| Item | Value |
|---|---|
| OS | Windows NT 10.0.26300.0 (PowerShell 5.1) |
| CPU / RAM | AMD Ryzen 9 5900X (12 cores) / 32 GiB |
| Python (harness host) | 3.14.4 (`C:\Users\Fabrizio\AppData\Local\Programs\Python\Python314`) |
| Product CI matrix | Linux + Windows, Python 3.12 (tests); 3.12/3.13/3.14 (clean-install smoke) |
| Go | go1.26.1 windows/amd64 |
| Node / npm | v22.22.1 |
| Rust | cargo 1.95.0, rustc 1.95.0 |
| Base install at registration | 0.4.0 editable; `pydantic 2.14.4`, `structlog 26.1.0` |
| WSL2 / Docker | available (`wsl`, Docker engine shim present); Linux-only oracles run under WSL2 and the fact is recorded per experiment |

Per-run JSON must additionally record: OS, Python, CPU model, RAM, Colmena
commit, oracle name + exact version, target repo URL + commit SHA, dirty-tree
flag, and wall-clock timestamps.

## 2. Repo and commit selection rule (no cherry-picking)

Named target repos are fixed here. For each repo:

- Clone a full clone (no shallow grafting for walk-forward experiments).
- Pin revision = most recent release tag with tagger/commit date
  `<= 2026-12-18`; if the repo has no such tag, pin the default-branch commit
  current on 2026-12-18. The resolved SHA is written into the experiment
  manifest **before** any measurement on that repo. Tag/branch existence is
  checked mechanically (`git tag --sort=-creatordate`), never by results.
- Eligible commits for walk-forward / RTS screening, in chronological order:
  non-merge commits touching ≥1 source file (product extensions per scanner)
  and, for RTS, ≥1 test file. The first 20 eligible commits of each repo are
  burn-in/history and are never evaluated. Where more than N commits are
  eligible and N must be subsampled, selection is
  `random.Random(20261218).sample(sorted_eligible_by_sha_date, N)` — i.e.
  seeded, outcome-blind, and reproducible from the recorded SHA list.
- Exclusions are mechanical and pre-registered only: empty diff, generated /
  vendored paths, docs-only, binary-only, commits whose parent does not build
  or whose candidate tests do not fail on the parent (RTS confirmation rule,
  §E2). Excluded items are counted and listed in raw JSON; the screening
  funnel (screened → eligible → confirmed) is always reported.

Target repos per experiment:

| Exp. | Repos (fixed) |
|---|---|
| E1 | TS: `colinhacks/zod`, `trpc/trpc`, `axios/axios`, `preactjs/preact`; Go: `gin-gonic/gin`, `go-chi/chi`; Rust: `tokio-rs/axum`, `clap-rs/clap`; Python: `pallets/click`, `Textualize/rich` |
| E2 | `gin-gonic/gin`, `colinhacks/zod`, `pallets/click`, `tokio-rs/axum`; testmon replica: `pallets/click`, `Textualize/rich`; `encode/httpx` only if its upstream baseline suite passes unmodified |
| E3 | 4 repos drawn from {click, zod, gin, axum, rich, chi} — fixed in the task manifest (§E3) before any model call |
| E4 | click, zod, gin, trpc, fastapi, axum, axios, rich (8) |
| E5 | click, zod, gin, trpc, fastapi, axum (6) |
| E7 | hand-labelled corpus per scanner language (§E7); no external repos |
| E10 | claims sampled from E1 repos (TS + Go + Rust + Python), see §E10 |
| E8 | synthetic deterministic corpora at 1k/10k/50k files + click as real-repo anchor |

## 3. Statistics (global rules)

- Paired bootstrap, **10,000 resamples**, seed `20261218`, 95% percentile CIs.
- Cluster unit = the sampling unit that makes observations dependent:
  commit (E2/E4/E5), source file (E1/E7), task (E3, seeds nested in task).
- Primary metric + gate are named per experiment; everything else is
  secondary/exploratory and labelled as such. Within an experiment family,
  secondary comparisons use Holm correction when a PASS/FAIL verdict is
  attached to them.
- "Powered" requires the pre-registered N to be met. Below N the result is
  `[pilot]` regardless of effect size. INSUFFICIENT_POWER is a verdict, not
  a pass.
- All arms run on the same machine, same Colmena commit, same pinned target
  SHAs. Absolute timings are never compared across machines.

## 4. Experiments

### E1 — Call-graph external truth, multi-language (P0)

- **Oracle:** SCIP (or the language's LSP/type-aware index where SCIP is
  unavailable — availability recorded per repo) produced by the upstream
  toolchain in an isolated env. Colmena edges are never part of the oracle.
- **Unit:** mapped call edges `(caller qualified name, callee qualified name)`
  that both systems can name. Report per language: edge precision and recall,
  split intra-file vs cross-file; ghost-caller rate (Colmena callers with no
  oracle counterpart for that callee); file-cluster bootstrap CIs.
- **H-pre:** *If TS cross-file precision < 60%, scoped TS resolution by
  imports/types is implemented and E1 is re-run.*
- **Gate G1 (conditional fix):** scoped resolution must improve TS cross-file
  precision by ≥15pp with ≤5pp recall loss (same repos, same oracle). If the
  trigger does not fire, no resolver change is merged under this campaign.
- **Minimum N:** 4 TS + 2 Go + 2 Rust + 2 Python repos above; every repo
  reported even if its oracle build fails (FAILURE recorded, not dropped).

### E2 — Regression test selection (RTS) with statistical power (P0)

- **Protocol:** revert-the-fix. Historical `fix`-type commits touching source
  + tests are reverted onto their parent; a bug is *confirmed* only if ≥1
  test from the fix commit fails on the reverted parent and the same test
  passes at the fix commit. Selection is then scored against those tests.
- **N:** attempt ≥50 confirmed bugs per repo × {gin, zod, click, axum},
  screening at most 400 candidate commits per repo (funnel always reported).
  Depth curve `max_depth = 1..5`, graph-only arm; coverage-context arm only
  where the shipped product has a coverage adapter (Python/pytest today —
  extending coverage contexts to Go/TS/Rust is out of scope unless a separate
  pre-registration says so). Paired CIs clustered by commit.
- **Primary:** changed-test recall at the shipped default depth.
- **Gate G2 / decision rule:** *if recall@default < 0.80 in ≥2 repos, either
  change the default depth or implement an adaptive policy (depth 2, escalate
  on low confidence) — and measure the shipped policy itself, not just the
  curve.* Any policy merged must be re-run through this same protocol.
- **testmon replica:** pytest-testmon on click + rich with the identical
  confirmed-commit set where feasible; httpx only if its unmodified baseline
  suite passes in the pinned env (the historic baseline failure is re-checked,
  not assumed).

### E3 — Agentic multi-hop E2E, decisive experiment (P0)

- **Tasks:** 60 total — 48 multi-hop (16 blast-radius, 16 test-selection for
  a given diff, 16 PR-risk/co-change) across 4 fixed repos + 12 trivial
  single-file lookup controls. Ground truth is deterministic (from git
  history / confirmed-bug protocol / oracle graph), labelled and committed
  in a task manifest **before** the first model call; labelling code must not
  call Colmena's own impact/ranking functions.
- **Arms:** (A) native client tools only; (B) native + Colmena curated
  profile; (C) native + `@sdsrs/code-graph` (its published default toolset,
  version pinned in the manifest). Same system prompt skeleton, same native
  tools, same turn/token caps across arms; only the extra MCP server differs.
- **Model protocol (frozen in the task manifest before any call):** provider,
  exact model id + version/snapshot, temperature (minimum available, 0 if
  supported), seeds ≥3 per task per arm, max turns, max output tokens.
  Minimum executions: 60 tasks × 3 arms × 3 seeds = 540.
- **Metrics:** task success vs ground truth (primary), total tokens
  (input+output, provider-reported where available), turns, wall-time.
  Paired CIs clustered by task.
- **H-pre / Gate G3:** *Colmena (arm B) reduces total tokens ≥30% and turns
  ≥25% vs arm A on multi-hop tasks, with success non-inferior within a 10pp
  margin.* The trivial-lookup control is expected to reproduce the historic
  negative result (MCP schema overhead ≈4× tokens) and is reported as such.
- **Cost:** E3 (and the optional E5 downstream sub-arm) are the only
  experiments allowed API spend. Provider, per-run token counts, and total
  estimated cost are recorded in raw JSON. If no usable key/budget exists at
  run time, E3 is recorded as `BLOCKED_NO_BUDGET` with the manifest intact —
  it is not replaced by a proxy and not silently dropped.

### E4 — Ranking ablation, walk-forward (P1)

- **N:** ≥100 eligible evaluated commits × 8 repos (§2). Walk-forward: rank
  against history strictly before each commit; burn-in per §2.
- **Arms:** Colmena fused ranking vs PageRank vs BM25 vs degree.
- **Metrics:** MRR, Recall@{4,8,16}, nDCG@8; paired bootstrap by commit.
  The historic `trpc` PageRank Recall@8 anomaly is investigated as a
  pre-declared exploratory diagnostic (edge-type composition), reported
  either way.
- **Gate G4:** a hybrid (e.g. Colmena+PageRank) may merge only if it beats
  the Colmena arm on MRR with CI excluding 0 **on holdout repos** (last 2 of
  the 8 alphabetically: fastapi, trpc) that were not used to design it, and
  does not lose >2pp Recall@8 anywhere. Dev-set wins alone never merge.

### E5 — `pack_context` budgets and guard sweep (P1)

- **N:** ≥25 commits × 6 repos; budgets {1k, 2k, 4k, 8k} tokens.
- **Baselines:** Aider RepoMap (pinned version, isolated install) and
  seed-file + its direct imports (trivial baseline).
- **Metrics:** symbol recall, touched-token precision, file precision,
  token-count accuracy (|reported − actual| / actual), neighbour share.
- **Guard sweep:** `min_neighbor_relative_score` ∈ {0.05, 0.10, 0.12, 0.15,
  0.20, 0.25} on identical graphs; the shipped default changes only if a
  neighbouring value dominates 0.12 on recall and token precision jointly
  (CIs reported).
- **Downstream success:** reusing the packed context inside E3-style tasks is
  a separately budgeted sub-arm of E3, not a local proxy. If not funded, this
  item is reported `NOT_RUN` in SYNTHESIS.

### E6 — Mutation-gate post-mortem (P2)

- **Constraint:** the historic gate (`0.5333` measured vs `0.70` gate,
  ADR-004) is **not** relaxed, redefined, or re-run with a friendlier
  population under this campaign.
- **Inputs:** per-mutant outcomes from the frozen population if recoverable;
  otherwise the recorded operator tables (BENCHMARKS.md / ADR-004) plus a
  survivor classification written from those tables. Missing per-mutant raw
  JSON in this checkout is itself a reported finding, not papered over.
- **Output:** survivors by operator class; quantified contribution of
  (a) equivalent mutants, (b) assertion gaps, (c) hunk-granularity misses
  (file recall vs hunk recall delta on the same population); a costed path
  to 0.70 (tests to write, with per-operator expected kills) **or** an
  explicit recommendation to withdraw the hunk-promotion claim. No new
  mutation score is published unless the full frozen protocol is re-run
  end-to-end (harness currently absent from this checkout — see
  DEVIATIONS.md if that blocks execution).

### E7 — Adversarial parser corpus (P1)

- **Corpus:** ~50 hand-labelled files per scanner language (Python, TS/JS,
  Go, Rust, C/C++, Java, Kotlin, C#) covering decorators, generics, macros,
  raw strings, JSX, nested block comments, template literals, regex
  literals, char-vs-lifetime literals. Expected symbols/calls labelled by
  hand **before** running Colmena; tree-sitter (dev extra only) is the
  comparison oracle, human labels are ground truth on disagreements.
- **Output:** per-language extraction precision/recall = the README
  "validity envelope" table. Corpus is adversarial by design: results bound
  where the scanners break, they are not unbiased field estimates.

### E8 — Scale (P2)

- **Corpora:** deterministic synthetic trees at ~1k / 10k / 50k files
  (generator + seed committed, labelled synthetic) + click as real anchor.
- **Metrics:** cold index time, incremental index time, peak RSS, snapshot
  size, p50/p95 query latency (≥30 samples/query class).
- **Gate G8 (improvement attempt):** profile the historic 2–3.5× cold-index
  gap vs @sdsrs/code-graph; attempt ≥2× cold-index speedup with **zero** new
  runtime deps. The attempt merges only if graph parity (canonical relation
  sets vs current builder on the same trees) is exact and E1/E2 spot checks
  do not regress. A failed attempt is documented, not hidden.

### E9 — Security red-team (P2, surfaces from Phase 1 REVIEW)

- **Surfaces:** symlink/junction escape, `read_file` secret-policy bypass
  (case, Unicode normalisation, Windows ADS `file:stream`, trailing dots/
  spaces), Cypher guard injection under `--full`, `graph.snapshot.json.gz`
  poisoning (stale, truncated, malicious schema, path traversal inside
  snapshot), hostile git repo helpers (malicious `.git/config` hooks,
  textconv/external-diff drivers, crafted paths), JSON-RPC frame fuzzing
  (malformed, oversized, concurrent), scanner masking escapes.
- **Protocol:** each surface gets at least one concrete PoC attempt script
  + a regression test for every confirmed bug. Clean results are reported
  per surface ("attempted, resisted") — absence of a PoC is not claimed as
  proof of safety.

### E10 — `verify_claim` vs external truth (P1)

- **N:** 100 claims sampled by seeded RNG from E1 repos (25 per language
  family), stratified by claim type (has/no callers, has/no importers,
  symbol exists, transitive variants). Labels come from the SCIP/LSP oracle
  built for E1, **never** from Colmena's indexed graph.
- **Output:** external precision/recall per claim type + oracle coverage
  (claims the oracle itself could not decide, reported separately).
  The historic 48/48 internal-consistency result stays labelled
  `internal consistency` everywhere it is cited.

## 5. Phase gate summary

| Gate | Trigger / criterion | Consequence |
|---|---|---|
| G1 | TS cross-file precision < 60% (E1) | Implement scoped TS resolution; merge only on ≥+15pp precision, ≤5pp recall loss, re-measured |
| G2 | RTS recall@default < 0.80 in ≥2 repos (E2) | Change default depth or ship measured adaptive policy |
| G3 | E3 tokens −30%, turns −25%, success non-inferior (10pp) | Determines the headline multi-hop claim; failure → claim withdrawn/downgraded |
| G4 | Hybrid wins on holdout per §E4 | Only then may a hybrid ranking merge |
| G8 | ≥2× cold-index speedup, parity exact (E8) | Only then may the optimisation merge |

## 6. Deliverables and order

1. This pre-registration (committed first).
2. Phase 1 `REVIEW.md` + regression tests (bugfixes only, no behaviour
   "improvements" in this phase).
3. Raw JSON per experiment in `docs/validation/v2/` + reproduction commands.
4. `SYNTHESIS.md`: what survived, what broke, validity envelope per
   language, product changes each citing its gate or bug+test.
5. README/docs rewrite **strictly after** SYNTHESIS, claiming only what the
   JSON above supports, with the editorial policy in the campaign brief
   (conditional first sentence, When/When-NOT before Quick Start, claim
   taxonomy with N + raw-JSON links, ≤7-row headline table, negative results
   expanded, mojibake/count inconsistencies fixed).

## 7. Amendments

Amendments are appended below this line with date + reason. None exist at
registration time.

