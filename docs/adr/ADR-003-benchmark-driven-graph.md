# ADR-003: Benchmark-Driven Code Graph Evolution (3-Level Framework)

- **Status:** Accepted (historical benchmark-governance record; harnesses archived in the historical `lab/experiments` archive)
- **Date:** 2026-12-06
- **Updated:** 2026-12-13 (canonical graph parity and system-efficiency contract)

> **MVP note:** on `master` only lint, unit/integration tests, and clean-install smoke run in CI. The benchmark/parity smoke, nightly system-efficiency, and coverage-drift jobs described below are archived in the historical `lab/experiments` archive, together with scripts/manifests/tests referenced by historical paths.

## Context
Code graphs can easily become decorative complexity unless every added node type, edge type, or memory layer proves measurable value. A code graph is justified for three concrete jobs:
1. **Precise blast radius** (structural callers/importers vs. fuzzy RAG similarity).
2. **Context filtering** (returning 5 relevant symbols instead of 200).
3. **Verification / auditing** (checking agent claims against deterministic AST facts).

Performance claims are not sufficient: full in-memory, full LadybugDB, incremental LadybugDB, and Blue-Green representations must also preserve the same canonical graph semantics.

## Decision
Adopt a **3-Level Benchmark Framework** where every graph or memory change must be measured objectively:

- **Level 1 (Retrieval / System Efficiency):** Latency, token budget, top-k symbol accuracy, resource usage, and canonical graph parity. `scripts/benchmark_system_efficiency.py` measures fresh-process ontology builds, fresh LadybugDB indexing, file/hunk test-selection queries, incremental reindex, and full-active-DB Blue-Green publication.
- **Level 2 (Task / Blast Radius Precision & Recall vs. Real `git log`):** Automated by `scripts/benchmark_blast_radius.py` (archived in the historical `lab/experiments` archive). Measures how well the graph predicts actual co-changed Python files across historical commits using walk-forward evaluation.
- **Level 3 (Learning Over Time — for Experimental RSPM):** Measures retry-loop reduction, time-to-fix, and non-repetition of errors before vs after sleep cycles.

Walk-forward ablations apply to Level-2 ranking. Fault injection, mutation testing, coverage drift, and repeated-snapshot timing use their own explicitly documented protocols; they are not relabelled as walk-forward experiments.

## Canonical Graph Contract

1. **Qualified symbol identity:** function and class IDs include their lexical `qualname` (`Class.method`, `outer.inner`). Async functions are indexed. Same-named methods or nested functions in one file must not collapse into one node.
2. **Relation-set semantics:** relations are unique `(from, to, type)` triples. `FUNCTION_CALLS` is a set, not a multiset of call sites. The legacy Ladybug `call_count` property remains at its default value and is not interpreted as measured multiplicity.
3. **Required persistence:** `IMPORTS_FILE`, `FUNCTION_CALLS`, separate `CONTAINS_FUNCTION`/`CONTAINS_CLASS`, `BELONGS_TO_MODULE`, and `DEPENDS_ON` are compared as exact sets, not only counts.
4. **Incremental correctness:** reindex must restore incoming calls/imports and resolve candidates through the same deterministic lexical/local and same-module policy as the full builder.
5. **Blue-Green correctness:** every published copy starts from the full active baseline and must preserve canonical parity after the intended mutation.
6. **No performance promotion without parity:** a faster persisted or incremental path is not an equivalent replacement for `build_ontology()` while canonical parity fails or is unmeasured.

## CI and Evidence Policy

- **Pull requests:** run a small system-efficiency smoke and gate report schema plus cold, post-incremental, and Blue-Green canonical parity. Tiny smokes are not used to publish meaningful p95/p99 estimates.
- **Nightly / manual benchmark:** generate same-revision coverage contexts, run file/hunk query workloads with adequate repeats, enforce KPI thresholds, and upload raw reports plus coverage artifacts.
- **Nightly coverage drift:** regenerate a historical baseline in a detached worktree, run the 0/10/20/40-commit mapping proxy plus a real 0/40 selection smoke, validate provenance and baseline accounting, and upload reports and the coverage manifest.
- Every published baseline must identify its source commit, dirty/diff state, source-tree hash, dependency versions, process/database/cache semantics, sample counts, and measurement-contract version.
- Negative ablations must not add complexity. Historical or exploratory figures must be labelled and must not be merged with canonical results from different snapshots or measurement contracts.

## Recorded Baseline & Progress (Level 2 — historical, 17 real multi-file commits)

| Iteration | Change | Micro Recall | Macro Recall | Macro Precision | Micro F1 | Commit Hit Rate |
|---|---|---|---|---|---|---|
| **v1 (Baseline)** | Call graph only (`FUNCTION_CALLS`) | `4.36%` | `3.66%` | `7.71%` | `6.75%` | `17.65%` |
| **v2 (`b99b89d`)** | Added `IMPORTS_FILE` + `analyze_file_impact` | **`23.24%`** | **`21.73%`** | **`13.50%`** | **`15.83%`** | **`47.06%`** |

The executable Level-2 regression floor remains in `tests/test_fire_suite_e2e.py` (`micro_recall >= 0.15`, `commit_hit_rate >= 0.35`). The CI KPI gate also enforces `BLAST_RADIUS_1HOP_F1 >= 0.15` through `scripts/benchmark_blast_radius.py`.

## Target Status and Next Measurable Work

- **Completed:** qualified function/class identities, async indexing, canonical relation sets, `IMPORTS_FILE` persistence, exact cold/incremental/Blue-Green parity, and full-active-DB Blue-Green telemetry.
- **Completed — Benchmark #2:** reproducible coverage-drift replay with explicit denominators, source-bound coverage manifests, file-cluster confidence intervals, and actual selected-suite execution. The canonical proxy rejects the previous 15–20-commit refresh rule; freshness is driven by commit age and changed-file/hunk volume. End-to-end hunk selection preserves detection but trades away bug-revealing test recall, so file-level remains the broader CI option.
- **Open — Benchmark #3:** deterministic native-AST mutation testing with a frozen manifest, baseline subtraction, complete accounting, file-cluster bootstrap, and at least 100 killed mutants.
- **Open — Scale:** pinned 200/1,000/5,000-file matrix using the same measurement contract, with realistic source-complexity metadata.
- **Open — Identity portability:** current IDs still include absolute snapshot paths. Cross-snapshot portable IDs require a separate migration and paired ranking ablation; current parity is enforced within the same snapshot root.
