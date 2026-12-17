# ADR-004: Deterministic Mutation Testing for Test Selection

- **Status:** Accepted (historical policy; mutation harnesses/manifests/workflows archived in the historical `lab/experiments` archive)
- **Date:** 2026-12-14
- **Applies to:** archived `scripts/mutation_mutator.py`, `scripts/benchmark_mutation_testing.py`, `benchmarks/mutation_manifest.json`

> **MVP note:** on `master` CI only runs lint, tests, and clean-install smoke; the PR/weekly mutation workflow placement described below belongs to the archived `lab/experiments` state. See the resolution note in the "Frozen population blocks..." section for the post-MVP fix.

## Context

The existing `RuntimeError` fault-injection benchmark measures crash detection, not mutation score. It cannot answer whether file-level or hunk-level selection preserves semantic fault detection across boolean decisions, boundaries, arithmetic, constants, and conditional expressions. A reproducible mutation benchmark is required before hunk selection can be treated as more than a suite-reduction heuristic.

## Decision

Use a **native stdlib AST mutator** with a frozen, source-hashed population. No LLM, network service, external mutation framework, or production dependency is required.

### Source-preserving mutation

- Candidates are expression nodes inside function/method bodies.
- Only the candidate expression is re-rendered with `ast.unparse`; the whole module is never rewritten.
- Source ranges use UTF-8 byte offsets, preserving all other bytes and original line numbers.
- Module/class-level expressions, decorators, annotations, defaults, docstrings, exports, `raise`, `assert`, and import-time-only configuration are excluded.
- Operators include boolean and/or/not, comparison boundaries/equality/identity/membership, arithmetic signs/scaling, boolean/int/finite-float constants, and conditional-expression branch swaps.
- Each candidate has a stable fingerprint from population version, file hash, operator, source range, original text, and replacement text.

### Frozen population

`benchmarks/mutation_manifest.json` is authoritative:

- 150 mutants across at least 20 source files.
- Maximum 8 mutants per file and 20% per operator.
- 100 mutants on statements with observed line contexts and 50 on statements without exact contexts.
- Population selected deterministically by SHA-256 ordering before any mutant is executed.
- Every source file and the coverage artifact are hashed. A mismatch produces `STALE_POPULATION`; CI never silently refreshes the population.
- A refresh is an explicit reviewed change and resets result history.

### Oracle and accounting

- Run the pristine suite twice and require identical failing/skipping JUnit node sets.
- Use canonical JUnit identities normalized to repository-relative test files, including parametrized tests and collection errors.
- The mutation oracle ignores the known recursive benchmark-harness tests and the ignored migration test; ignored files are recorded in every report and are not production regressions.
- `new_failures = mutant_failures - baseline_failures`; baseline failures never count as kills.
- Full suite is the kill oracle.
- Statuses are `killed`, `survived`, `invalid`, and `timeout`. Invalid/timeout are reported and excluded from mutation-score denominators; survivors remain in the denominator.
- Exception-only kills are reported separately from assertion/non-exception kills.
- File and hunk outcomes are projected from selected test files and checked by deterministic direct-execution audits. Any projection/execution disagreement fails acceptance.

### Statistics

- Paired arms: full, file-level observed+static, and hunk-level observed+static.
- Bootstrap resamples **source files as clusters**, including every mutant in each sampled file.
- Full/file/hunk scores and deltas use identical sampled clusters.
- Report mutant-weighted and file-macro intervals, suite reduction, fallback rates, invalid/timeout counts, and operator/file breakdowns.

## Pre-registered acceptance policy

The manifest carries the machine-readable policy. The initial thresholds are:

| Gate | Threshold |
|---|---:|
| Full-suite killed mutants | ≥100 |
| Source-file clusters | ≥20 |
| Scorable mutants | ≥145 |
| Full mutation score | ≥0.70 |
| Invalid / timeout mutants | ≤1 each |
| Non-exception kills | ≥70 |
| File kill recall | ≥0.95 |
| Hunk kill recall | ≥0.90 |
| Hunk score deficit vs file | ≤0.05 |
| Hunk reduction gain | ≥5 pp |
| Hunk-minus-file lower 95% CI | ≥−0.05 |
| Projection audit mismatches | 0 |

If full-suite kills are below 100, the verdict is `INSUFFICIENT_POWER`, not a pass. Other failed gates produce `FAIL`. Smoke runs are explicitly labelled and cannot satisfy canonical acceptance.

## Recorded 2026-12-14 canonical outcome

The first frozen population was executed completely and cleanly: **150 mutants, 0 invalid, 0 timeout, 26 file clusters**. The aggregate verdict is **`INSUFFICIENT_POWER`**:

- Full-suite killed: **49/150**
- Full mutation score: **0.3267**
- Non-exception kills: **39**
- File kill recall: **1.0**
- Hunk kill recall: **0.857**
- Hunk reduction gain: **+7.57 pp**
- Audit mismatches: **0**

This is not a pass and the population was not enlarged after seeing outcomes. The initial population fixed constant-heavy candidates that mostly survive; a new reviewed population refresh is required before any promotion decision.

**2026-12-15 refresh:** after the incremental reindex optimization, `infra/code_intel/incremental_indexer.py` changed, so the 2026-12-14 population became stale by source-hash policy. The manifest was explicitly refreshed against same-revision coverage and re-verified. The refreshed population was then executed fully: 150/150, 0 invalid, 0 timeout, audit mismatches 0, but verdict remains `INSUFFICIENT_POWER` (`49/150` killed, score `0.3267`; hunk kill recall `0.878`, hunk reduction gain `+3.15 pp`). Thresholds were not moved after seeing outcomes.

## Population v2 mandate (2026-12-15)

The v1/v2 first pass showed insufficient mutation power despite clean accounting. A reviewed v2 population was defined before execution:

- Total population: **240 mutants**
- Source-file clusters: at least 20
- Maximum mutants per file: 15
- Line-coverage strata: **210 observed covered**, **50 exact-uncovered**
- Decision-bearing operators are the majority:
  `BOOL_NOT_DROP` 28, `CMP_BOUNDARY` 30, `CMP_EQUALITY` 30, `BOOL_AND_OR` 25, `CMP_MEMBERSHIP` 15, `CMP_IDENTITY` 12, `IFEXP_SWAP` 10
- Arithmetic and constant operators remain mixed in:
  `ARITH_SIGN` 25, `ARITH_SCALE` 25, `CONST_INT` 20, `CONST_BOOL` 10, `CONST_FLOAT` 10
- Acceptance thresholds remain unchanged and still require at least 100 full-suite kills.

This population is versioned as `benchmarks/mutation_manifest_v2.json` and is selected before execution.

### Recorded v2 outcome (commit `c66edbc`)

The reviewed 240-mutant population was executed completely: **240/240, 0 invalid, 0 timeout, 26 file clusters, audit mismatches 0**.

- Full-suite killed: **101/240** (gate `≥100` **PASS**)
- Full mutation score: **0.4208** (gate `≥0.70` **FAIL**)
- Non-exception kills: **82** (gate `≥70` **PASS**)
- File kill recall: **1.000** (**PASS**)
- Hunk kill recall: **0.891** (gate `≥0.90` **FAIL**)
- Hunk reduction gain: **+3.11 pp** (gate `≥5 pp` **FAIL**)
- Hunk-minus-file lower 95% CI: **−0.0819** (gate `≥−0.05` **FAIL**)

Aggregate verdict: **`FAIL`** (not `INSUFFICIENT_POWER`, because the kill-count gate is now met). Thresholds were not moved after seeing outcomes.

Interpretation recorded for future work: raising the decision-operator quota improved power where the suite can assert behaviour, but the `≥0.70` score gate was still missed by ~0.28, and the hunk selector failed both noninferiority gates. The next step is assertion work on the surviving strata (notably `CMP_BOUNDARY`, 3/30) plus hunk-selector fallback reduction, not a threshold change.

### Assertion-gap pass (2026-12-15)

Rather than redesign the population again, the exact-boundary survivors were attacked with assertions:

- `tests/unit/test_boundary_semantics.py` pins one boundary contract per test (`>` vs `>=`, `<` vs `<=`, inclusive limits, window edges, measured elapsed time) across 15 modules.
- `scripts/verify_test_kills_mutants.py` applies one frozen mutant to the working tree, runs one pytest node, restores the file byte-exactly, and records whether that exact mutant was killed. The restore is verified and line endings are preserved.
- Verified outcome: **23 of 24** target mutants are killed by the new tests. The one survivor (`ci_bridge.py:43`) is an equivalent mutant, because `get_git_state()` swallows the `IndexError` the mutation causes and the fallback timestamp is identical.
- Acceptance thresholds were not touched, and no test was written against a specific mutant's mutation text.

The kill oracle is unchanged: the same full pytest run with the same baseline subtraction, now including the new tests. A full population re-run is required before any new mutation score is reported.

### Oracle-strengthened outcome (commit `ffcadd2`)

The frozen 240-mutant population was re-executed with the strengthened oracle. Complete and clean: **240/240, 0 invalid, 0 timeout, audit mismatches 0**.

| Metric | v2 | v3 (strengthened) |
|---|---:|---:|
| Full-suite killed | 101/240 | **128/240** |
| Full mutation score | 0.4208 | **0.5333** |
| Non-exception kills | 82 | **104** |
| File kill recall | 1.000 | **1.000** |
| Hunk kill recall | 0.891 | **0.719** |
| Hunk-minus-file lower CI | −0.0819 | **−0.2133** |

Aggregate verdict: **`FAIL`**. The score gate (`≥0.70`) is still unmet, and every hunk gate also fails. Thresholds were not moved.

Two findings recorded for future work:

1. **Assertion work moves the score.** All 27 new kills came from `test_boundary_semantics.py`; none regressed. `CMP_BOUNDARY` went from 0.100 to 0.700, the largest single-operator movement in the run.
2. **A new test file is invisible to hunk selection until coverage is regenerated.** The file selector caught 27/27 new kills via the AST import graph, but hunk caught only 2/27 because `data/coverage_contexts.json` predates the new test file. Regenerating it changes the manifest coverage hash and invalidates the frozen population, so this is a policy decision: either regenerate coverage and rebuild the population as a new version, or accept that hunk numbers lag new tests. It is **not** acceptable to regenerate silently and compare against the old run.

### Second assertion pass (2026-12-16)

The 112 survivors left after the strengthened oracle were triaged by operator into reachable gaps and equivalent mutants. `tests/unit/test_operator_semantics.py` adds 47 tests; the verifier confirms **21 of 21 targeted mutants are killed**.

Two mutants are recorded as practically equivalent rather than unproven:

- `coverage_analyzer.py:70` boolean chain: a single-keyword prose line only advances the table by one row, and the real header row is then dropped by the `int()` parse guard, so the parsed file set is identical.
- `coverage_analyzer.py:84` dash check: unreachable, because a dash in the `Miss` column fails `int(parts[2])` first.

Until a full re-run is executed, these verified kills are *evidence of expected improvement*, not a measured score. Reporting them as one would repeat the mistake this benchmark exists to catch.

### Environment bindings discovered while restoring the working tree (2026-12-16)

The frozen population binds to the working tree in two byte-exact ways that are easy to mistake for data drift:

1. **Per-file source hashes are raw-byte SHA-256.** When population v2 was frozen, 4 of its 26 source files were present on disk with CRLF line endings while the git blobs are LF; the manifest pins the bytes it was built from. Restoring the tree from git therefore trips `source hash mismatch` even though the git content is identical. The population is *not* stale: the worktree must carry the byte variant the manifest froze (repo-local `core.autocrlf=true` reproduces it, and `git add --renormalize` keeps status clean). Line endings are not content drift and must not trigger a re-version of the population.
2. **The coverage snapshot is pinned by an absolute workstation path** (`<repo>\data\coverage_contexts.json` on the original workstation), so `--verify-only` could never resolve it on another machine, and regenerating coverage at HEAD would deliberately produce different bytes. The resolution is an explicit `--coverage-path` override that relocates *the same bytes*: the hash still binds, content that does not match the manifest is still rejected. The frozen snapshot is committed at `benchmarks/mutation_coverage_v2.json.gz` so any machine can reproduce the exact verify. Symmetrically, `scripts/restore_frozen_source_bytes.py` re-materializes the pinned byte variant of every source file from the manifest (6 of 27 are pinned CRLF; LF-only checkouts such as CI run it before any verify), and any file that does not match in *any* line-ending variant counts as real content drift and fails.

## Frozen population blocks otherwise-correct fixes (2026-12-16)

A real, root-caused defect in `infra/code_intel/incremental_indexer.py`
(order-dependent call resolution; full evidence in [BENCHMARKS.md](../../BENCHMARKS.md))
could not be fixed in the same working session, because that file is one of the 27
sources pinned by SHA-256 inside frozen population `175a2c35…`. Any edit makes
`--verify-only` fail with `source hash mismatch`.

The recorded rule, applied rather than assumed: **a correct fix to a pinned source
file is still not a licence to edit that file.** The frozen population is the thing
that makes every published score comparable, so the only acceptable sequence is:

1. Declare the re-version *before* rebuilding (same discipline as `V2_OPERATOR_QUOTAS`).
2. Rebuild the population from the fixed tree with the same declared quotas.
3. Publish the new `population_sha256` and state explicitly that v2/v3 scores are no
   longer directly comparable to it.
4. Only then land the fix and re-run.

This is why the fix is documented and deferred rather than pushed through, and why
the invariant lock in `tests/test_phase1_graph_parity.py` ships instead.

**Resolution update (2026-12-16, post-MVP packaging):** the fix has since landed on
`master` (`343445e`, with the same-transaction local-node lookup fix in `infra/code_intel/incremental_indexer.py`).
The bug-catcher regression tests live in `tests/test_incremental_indexer_parity.py`
and `tests/test_phase1_graph_parity.py` remains part of the archived `lab/experiments`
tree. The frozen population was not modified; it remains valid against its preserved
lab sources.

## CI placement

- **PR:** verify the frozen manifest and source/coverage hashes against the committed frozen snapshot; run unit/integration tests, not the full mutation suite.
- **Weekly/manual:** run the full frozen population (150 mutants for `mutation_manifest.json`, 240 for `mutation_manifest_v2.json`) as 20 parallel matrix shards with direct-execution audits, aggregate with `--require-complete`, and upload the report, manifest, and frozen coverage snapshot.
- **Publication policy:** CI fails on *incomplete or errored evidence* (a shard missing, a baseline that is not deterministic, an aggregate that cannot complete). A `FAIL` mutation-score verdict is **published as an artifact, never hidden and never a build gate**: the score is evidence about test strength, and breaking the build on a known low score would train everyone to route around the job.
- The runner may execute full pytest with `pytest-xdist` (`--pytest-workers`) without changing the JUnit oracle or the JUnit-node failure semantics. Report which pytest worker setting was used.
- The runner supports resumable interleaved shards and append-only JSONL progress (also mirrored to stdout so long runs stay observable); only the aggregate of every unique ID in the frozen manifest can evaluate canonical acceptance. Partial shard reports are labelled incomplete and never claim PASS.
