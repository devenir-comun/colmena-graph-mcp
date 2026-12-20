# E6 — Mutation-gate post-mortem (0.5333 vs 0.70)

- **Experiment:** E6 (P2) per `PREREGISTRATION-v2.md`. Gate **unchanged**:
  full-suite mutation score ≥ 0.70 (ADR-004). This post-mortem does not
  relax, redefine, or re-run the gate.
- **Inputs:** recorded operator tables and verdicts in `BENCHMARKS.md`
  (§ Mutation Testing Benchmark #3) and `docs/adr/ADR-004`. Per-mutant raw
  JSON (`benchmarks/mutation_manifest_v2.json`, `mutation-testing-v3.json`)
  and the harness (`scripts/benchmark_mutation_testing.py`) are **absent
  from this product checkout** (BENCHMARKS.md reproducibility note) — that
  absence is itself recorded here as a limitation: survivor-level
  classification is by operator (the finest granularity the surviving
  record supports), not per-mutant.
- **Claim label:** analysis of recorded measurements `[measured, N=240
  mutants, frozen population v2, commit ffcadd2]`; no new mutation run.

## Where the survivors are (v3, last full measured run: 128/240 = 0.5333)

| Operator | Killed | Survivors | v3 score |
|---|---:|---:|---:|
| `ARITH_SIGN` | 8/25 | **17** | 0.320 |
| `BOOL_AND_OR` | 11/25 | **14** | 0.440 |
| `CMP_EQUALITY` | 17/30 | **13** | 0.567 |
| `CONST_INT` | 7/20 | **13** | 0.350 |
| `BOOL_NOT_DROP` | 18/28 | 10 | 0.643 |
| `CMP_BOUNDARY` | 21/30 | 9 | 0.700 |
| `ARITH_SCALE` | 16/25 | 9 | 0.640 |
| `CONST_BOOL` | 3/10 | 7 | 0.300 |
| `CMP_IDENTITY` | 6/12 | 6 | 0.500 |
| `CONST_FLOAT` | 4/10 | 6 | 0.400 |
| `CMP_MEMBERSHIP` | 10/15 | 5 | 0.667 |
| `IFEXP_SWAP` | 6/10 | 4 | 0.600 |

The published operator table sums to 127 kills vs the recorded total of
128 (one kill unattributed in the delta table) — immaterial to every
conclusion below, noted for record hygiene. Survivors: 112–113.

## Classification of survivors

1. **Equivalent / unreachable mutants — at least 3 documented, not the
   bottleneck.** `ci_bridge.py:43` (`len(parts) > 2` guard is redundant
   given the swallowing `try/except`), `coverage_analyzer.py:70`
   (boolean-chain mutation produces an identical file set via the
   `int()` parse guard), `coverage_analyzer.py:84` (dash check
   unreachable, earlier `int()` fails first). Ceiling effect:
   (240−3)/240 ≈ 0.99 — equivalents do not explain a 0.5333.
2. **Assertion gaps — the dominant class.** Pass 1 targeted 24 boundary
   mutants → 23 killed (CMP_BOUNDARY 0.100 → 0.700). Pass 2 targeted 21
   mutants across 14 modules → 21/21 killed by new tests
   (`test_operator_semantics.py`, 47 tests), each verified against its
   exact frozen mutant. Targeted assertion work has a ~95%+ hit rate in
   this population; the remaining survivors concentrate exactly where
   nobody has written the pinning assertion yet (ARITH_SIGN 17,
   BOOL_AND_OR 14, CMP_EQUALITY 13, CONST_INT 13 = 54 of ~112).
3. **Population-mix effects are second-order.** The v2 quota redesign
   (decision-bearing operators) plus pass 1 moved the score
   0.3267 → 0.4208 → 0.5333 without touching thresholds. Remaining
   strata are constant-heavy (`CONST_*` = 26 survivors) where mutants
   often change values no assertion observes.

## Is hunk granularity the bottleneck?

Two separate effects, quantified in the record:

- **Granularity at fresh coverage (v2 run):** hunk kill recall 0.891 vs
  file 1.000 — hunk missed 11 of 101 kills with current coverage, while
  gaining only +3.11pp reduction (gate: ≥0.90 recall, ≥+5pp gain,
  lower CI ≥ −0.05; all failed). So yes, at the margin granularity
  itself costs ~11% of kills for ~3pp reduction.
- **Freshness (v3 run):** hunk recall collapsed to 0.719 because the
  27 new pass-1 kills came from a test file absent from the stale
  `coverage_contexts.json` — file selection caught 27/27 via the AST
  import graph, hunk caught 2/27. A new test file is *structurally
  invisible* to line-coverage selection until contexts are regenerated,
  while file selection sees it immediately. Freshness decay therefore
  dominates granularity whenever tests are added between coverage
  regenerations — which is precisely when hunk is being evaluated.

Conclusion: hunk-level selection is not promotable on this evidence
(recall gate fails even with fresh coverage; reduction gain is small;
freshness coupling is structural). This matches the recorded ADR-004
position ("not promoted as a standalone CI gate"). **Recommendation:
withdraw any hunk-superiority claim and reconsider `granularity="hunk"`
as the shipped default in `select_tests`** (file level loses zero kills
in every recorded run) — decision for SYNTHESIS, with the E2 powered
RTS run as additional evidence.

## Quantified path to 0.70 (or why the claim stays withdrawn)

- Measured: 128/240 = 0.5333 (gate 0.70, 95% CI [0.453, 0.616]).
- Pass-2 verified kills (+21, individually verified, **not** yet a
  measured score): projected 149/240 ≈ 0.62 after a full re-run.
- Gap to gate: 168 kills needed → **+19 more kills** beyond pass 2,
  from ~88 reachable survivors (112 − 21 pass-2 − ≥3 equivalents).
  At the observed ~95% targeted-hit rate, that is ~20 further targeted
  mutants ≈ 45–55 new pinning tests aimed at ARITH_SIGN / BOOL_AND_OR /
  CMP_EQUALITY / CONST_INT survivors (one assertion group per operator
  stratum, mirroring passes 1–2).
- Prerequisites that currently block any honest re-measurement:
  (a) the mutation harness and frozen manifests are absent from this
  checkout (lab archive); (b) the frozen population binds by source
  hash to the lab-era tree — re-running against v0.4 sources requires
  the ADR-004 re-version sequence (declare, rebuild, republish hash,
  accept non-comparability), not a silent refresh; (c) equivalent-mutant
  triage for the remaining strata is incomplete (3 documented).

**Verdict:** the 0.5333 FAIL stands as the measured score; reaching
0.70 is an estimated ~20-target assertion programme **plus** harness
restoration and a population re-version — not a threshold adjustment.
Until that programme is executed and re-measured, the mutation claim
remains `FAIL` and hunk selection remains unpromoted.
